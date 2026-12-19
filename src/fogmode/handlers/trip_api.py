"""trip_api Lambda (Function URL) — CRUD trips, list alerts, live assessment, simulator controls.

Also serves the self-contained single-page frontend on `GET /` so a single
`sam deploy` produces a working HTTPS demo URL without requiring S3/CloudFront.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fogmode.adapters.aws.dynamo import (
    DynamoAlertRepo,
    DynamoTrainStatusRepo,
    DynamoTripRepo,
    DynamoTripWatchRepo,
)
from fogmode.adapters.aws.eventbridge import EventBridgePublisher
from fogmode.adapters.aws.sns import SnsNotificationPublisher
from fogmode.adapters.aws.telemetry import log_json
from fogmode.adapters.simulated_feed import SimulatedFeed
from fogmode.config import DEFAULT_CONFIG, EngineConfig
from fogmode.core.engine import evaluate_trip
from fogmode.core.service import (
    create_trip,
    delete_trip,
    evaluate_and_publish_trip,
)
from fogmode.domain.exceptions import NotFoundError, ValidationError
from fogmode.domain.models import (
    LegSchedule,
    TrainObservation,
    TransferProfile,
    Trip,
    WalkingPace,
)
from fogmode.ports import (
    AlertRepository,
    EventPublisher,
    FeedPort,
    NotificationPublisher,
    TrainStatusRepository,
    TripRepository,
    TripWatchRepository,
)
from fogmode.serialization import (
    alert_to_dict,
    assessment_to_dict,
    iso_to_dt,
    observation_to_dict,
    trip_to_dict,
)


@dataclass
class ApiDependencies:
    trip_repo: TripRepository
    status_repo: TrainStatusRepository
    watch_repo: TripWatchRepository
    alert_repo: AlertRepository
    feed: FeedPort
    event_publisher: EventPublisher
    notifier: NotificationPublisher
    config: EngineConfig = DEFAULT_CONFIG


def _response(status_code: int, body: Any, content_type: str = "application/json") -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": content_type,
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET,POST,DELETE,OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
        },
        "body": body if isinstance(body, str) else json.dumps(body),
    }


def _find_frontend_html() -> str:
    candidates = [
        Path(__file__).resolve().parents[3] / "frontend" / "index.html",
        Path("/var/task/frontend/index.html"),
        Path.cwd() / "frontend" / "index.html",
    ]
    for path in candidates:
        if path.exists():
            return path.read_text(encoding="utf-8")
    return "<html><body><h1>Fog Mode API running</h1></body></html>"


def _parse_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body") or "{}"
    if isinstance(raw, dict):
        return raw
    parsed = json.loads(str(raw))
    if not isinstance(parsed, dict):
        raise ValidationError("JSON request body must be an object.")
    return parsed


def _parse_leg(data: dict[str, Any], name: str) -> LegSchedule:
    try:
        return LegSchedule(
            train_id=str(data["train_id"]),
            origin=str(data["origin"]),
            destination=str(data["destination"]),
            scheduled_departure=iso_to_dt(str(data["scheduled_departure"])),
            scheduled_arrival=iso_to_dt(str(data["scheduled_arrival"])),
            scheduled_platform=(
                str(data["scheduled_platform"]) if data.get("scheduled_platform") else None
            ),
            total_stops=int(data.get("total_stops", 4)),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ValidationError(f"Invalid {name} payload: {exc}") from exc


def _compute_risk_curve(
    trip: Trip,
    deps: ApiDependencies,
    now: datetime,
    leg1_delay_min: float,
    stale_min: float,
    platform_announced: bool,
    cancelled: bool,
    stops_remaining: int,
) -> list[dict[str, Any]]:
    """Sweep Leg 1 delay from 0..25 min to power the interactive Fog Simulator chart."""
    points: list[dict[str, Any]] = []
    obs_time = now - timedelta(minutes=max(0.0, stale_min))
    leg2_obs = deps.status_repo.get_latest(trip.leg2_key)
    candidates = deps.feed.list_candidates(
        trip.transfer_station, trip.leg2.destination, trip.service_date, trip.leg1.scheduled_arrival
    )
    for d in range(0, 26):
        obs = TrainObservation(
            train_id=trip.leg1.train_id,
            service_date=trip.service_date,
            observed_at=obs_time,
            delay_minutes=float(d),
            stops_remaining=stops_remaining,
            platform=trip.leg1.scheduled_platform or "4",
            platform_announced=platform_announced,
            cancelled=cancelled,
            source="curve",
        )
        # Evaluate statelessly against a fresh SAFE trip copy for a pure probability curve.
        base_trip = Trip(
            trip_id=trip.trip_id,
            service_date=trip.service_date,
            leg1=trip.leg1,
            leg2=trip.leg2,
            transfer_profile=trip.transfer_profile,
            walking_pace=trip.walking_pace,
            email=trip.email,
            created_at=trip.created_at,
        )
        assessment = evaluate_trip(base_trip, obs, leg2_obs, candidates, now, deps.config)
        points.append(
            {
                "delay_minutes": d,
                "probability_miss": round(assessment.probability_miss, 4),
                "mean_slack_minutes": assessment.mean_slack_minutes,
                "sd_slack_minutes": assessment.sd_slack_minutes,
                "selected": abs(d - leg1_delay_min) < 0.5,
            }
        )
    return points


def handle_http_request(
    event: dict[str, Any],
    deps: ApiDependencies,
    now: datetime | None = None,
) -> dict[str, Any]:
    eval_time = now or datetime.now(UTC)
    http_ctx = event.get("requestContext", {}).get("http", {})
    method = str(http_ctx.get("method") or event.get("httpMethod") or "GET").upper()
    path = str(http_ctx.get("path") or event.get("rawPath") or event.get("path") or "/")

    if method == "OPTIONS":
        return _response(204, "")

    try:
        if method == "GET" and path in ("/", "/index.html"):
            return _response(200, _find_frontend_html(), content_type="text/html; charset=utf-8")

        if method == "GET" and path == "/health":
            return _response(
                200,
                {
                    "status": "ok",
                    "at_risk_threshold": round(deps.config.at_risk_threshold, 4),
                    "watch_threshold": deps.config.watch_threshold,
                    "cost_ratio": deps.config.cost_ratio_miss_to_false,
                },
            )

        if method == "POST" and path == "/trips":
            body = _parse_body(event)
            trip_id = str(body.get("trip_id") or f"trip-{uuid.uuid4().hex[:8]}")
            trip_now = iso_to_dt(str(body["now"])) if body.get("now") else eval_time
            trip = Trip(
                trip_id=trip_id,
                service_date=str(body["service_date"]),
                leg1=_parse_leg(body["leg1"], "leg1"),
                leg2=_parse_leg(body["leg2"], "leg2"),
                transfer_profile=TransferProfile(str(body.get("transfer_profile", "different_platform"))),
                walking_pace=WalkingPace(str(body.get("walking_pace", "normal"))),
                email=str(body["email"]),
                created_at=trip_now,
            )
            create_trip(trip, deps.trip_repo, deps.watch_repo, deps.notifier)
            assessment = evaluate_and_publish_trip(
                trip.trip_id,
                deps.trip_repo,
                deps.status_repo,
                deps.feed,
                deps.event_publisher,
                trip_now,
                deps.config,
            )
            log_json("trip_api.created", trip_id=trip.trip_id)
            return _response(
                201,
                {"trip": trip_to_dict(trip), "assessment": assessment_to_dict(assessment)},
            )

        if path.startswith("/trips/"):
            parts = [p for p in path.split("/") if p]
            if len(parts) == 2 and method == "GET":
                trip_id = parts[1]
                found = deps.trip_repo.get_trip(trip_id)
                if found is None:
                    raise NotFoundError(f"Trip not found: {trip_id}")
                leg1_obs = deps.status_repo.get_latest(found.leg1_key)
                leg2_obs = deps.status_repo.get_latest(found.leg2_key)
                candidates = deps.feed.list_candidates(
                    found.transfer_station,
                    found.leg2.destination,
                    found.service_date,
                    found.leg1.scheduled_arrival,
                )
                assessment = evaluate_trip(found, leg1_obs, leg2_obs, candidates, eval_time, deps.config)
                return _response(
                    200,
                    {
                        "trip": trip_to_dict(found),
                        "leg1_status": observation_to_dict(leg1_obs) if leg1_obs else None,
                        "leg2_status": observation_to_dict(leg2_obs) if leg2_obs else None,
                        "assessment": assessment_to_dict(assessment),
                    },
                )

            if len(parts) == 2 and method == "DELETE":
                deleted = delete_trip(parts[1], deps.trip_repo, deps.watch_repo, deps.notifier)
                if not deleted:
                    raise NotFoundError(f"Trip not found: {parts[1]}")
                return _response(200, {"deleted": True, "trip_id": parts[1]})

            if len(parts) == 3 and parts[2] == "alerts" and method == "GET":
                trip_id = parts[1]
                alerts = deps.alert_repo.list_alerts(trip_id)
                return _response(200, {"trip_id": trip_id, "alerts": [alert_to_dict(a) for a in alerts]})

        if method == "POST" and path == "/simulate/push":
            body = _parse_body(event)
            trip_id = str(body["trip_id"])
            sim_trip = deps.trip_repo.get_trip(trip_id)
            if sim_trip is None:
                raise NotFoundError(f"Trip not found: {trip_id}")

            leg = int(body.get("leg", 1))
            schedule = sim_trip.leg1 if leg == 1 else sim_trip.leg2
            stale_minutes = float(body.get("stale_minutes", 0.0))
            sim_now = iso_to_dt(str(body["now"])) if body.get("now") else eval_time
            obs_time = sim_now - timedelta(minutes=max(0.0, stale_minutes))

            stored = True
            if not bool(body.get("dropout", False)):
                obs = TrainObservation(
                    train_id=schedule.train_id,
                    service_date=sim_trip.service_date,
                    observed_at=obs_time,
                    delay_minutes=float(body.get("delay_minutes", 0.0)),
                    stops_remaining=int(body.get("stops_remaining", schedule.total_stops)),
                    platform=str(body.get("platform") or schedule.scheduled_platform or "4"),
                    platform_announced=bool(body.get("platform_announced", False)),
                    cancelled=bool(body.get("cancelled", False)),
                    source="simulator",
                )
                stored = deps.status_repo.put_if_newer(obs)

            assessment = evaluate_and_publish_trip(
                trip_id=sim_trip.trip_id,
                trip_repo=deps.trip_repo,
                status_repo=deps.status_repo,
                feed=deps.feed,
                event_publisher=deps.event_publisher,
                now=sim_now,
                config=deps.config,
                is_fresh_evaluation=stored and not bool(body.get("dropout", False)),
            )
            curve = _compute_risk_curve(
                trip=sim_trip,
                deps=deps,
                now=sim_now,
                leg1_delay_min=float(body.get("delay_minutes", 0.0)) if leg == 1 else 0.0,
                stale_min=stale_minutes,
                platform_announced=bool(body.get("platform_announced", False)),
                cancelled=bool(body.get("cancelled", False)),
                stops_remaining=int(body.get("stops_remaining", sim_trip.leg1.total_stops)),
            )
            return _response(
                200,
                {
                    "stored": stored,
                    "assessment": assessment_to_dict(assessment),
                    "alerts": [alert_to_dict(a) for a in deps.alert_repo.list_alerts(trip_id)],
                    "risk_curve": curve,
                },
            )

        if method == "POST" and path == "/simulate/curve":
            body = _parse_body(event)
            curve_trip = deps.trip_repo.get_trip(str(body["trip_id"]))
            if curve_trip is None:
                raise NotFoundError(f"Trip not found: {body['trip_id']}")
            sim_now = iso_to_dt(str(body["now"])) if body.get("now") else eval_time
            curve = _compute_risk_curve(
                trip=curve_trip,
                deps=deps,
                now=sim_now,
                leg1_delay_min=float(body.get("delay_minutes", 0.0)),
                stale_min=float(body.get("stale_minutes", 0.0)),
                platform_announced=bool(body.get("platform_announced", False)),
                cancelled=bool(body.get("cancelled", False)),
                stops_remaining=int(body.get("stops_remaining", trip.leg1.total_stops)),
            )
            return _response(
                200,
                {
                    "risk_curve": curve,
                    "at_risk_threshold": round(deps.config.at_risk_threshold, 4),
                    "at_risk_exit_threshold": round(deps.config.at_risk_exit_threshold, 4),
                    "watch_threshold": deps.config.watch_threshold,
                },
            )

        return _response(404, {"error": f"Route not found: {method} {path}"})
    except NotFoundError as exc:
        return _response(404, {"error": str(exc)})
    except (ValidationError, KeyError, ValueError) as exc:
        return _response(400, {"error": str(exc)})
    except Exception as exc:  # pragma: no cover - defensive boundary for Function URL
        log_json("trip_api.error", level="ERROR", error=str(exc))
        return _response(500, {"error": "Internal server error"})


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:  # noqa: ARG001
    import boto3

    dynamodb = boto3.resource("dynamodb")
    dynamodb_client = boto3.client("dynamodb")
    events_client = boto3.client("events")
    sns_client = boto3.client("sns")
    deps = ApiDependencies(
        trip_repo=DynamoTripRepo(dynamodb.Table(os.environ["TRIPS_TABLE"])),
        status_repo=DynamoTrainStatusRepo(dynamodb.Table(os.environ["TRAIN_STATUS_TABLE"])),
        watch_repo=DynamoTripWatchRepo(dynamodb.Table(os.environ["TRIP_WATCH_TABLE"])),
        alert_repo=DynamoAlertRepo(dynamodb.Table(os.environ["ALERTS_TABLE"]), dynamodb_client),
        feed=SimulatedFeed(seed=int(os.environ.get("SIMULATOR_SEED", "42"))),
        event_publisher=EventBridgePublisher(events_client, os.environ["EVENT_BUS_NAME"]),
        notifier=SnsNotificationPublisher(sns_client, os.environ["SNS_TOPIC_ARN"]),
    )
    return handle_http_request(event, deps)
