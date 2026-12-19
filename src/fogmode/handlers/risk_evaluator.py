"""risk_evaluator Lambda — triggered by DynamoDB Stream and 1-min stale-data timer."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from fogmode.adapters.aws.dynamo import (
    DynamoTrainStatusRepo,
    DynamoTripRepo,
    DynamoTripWatchRepo,
)
from fogmode.adapters.aws.eventbridge import EventBridgePublisher
from fogmode.adapters.aws.telemetry import emit_metric, log_json
from fogmode.adapters.simulated_feed import SimulatedFeed
from fogmode.config import DEFAULT_CONFIG, EngineConfig
from fogmode.core.service import evaluate_stale_sweep, evaluate_train_update
from fogmode.domain.models import RiskAssessment
from fogmode.ports import (
    EventPublisher,
    FeedPort,
    TrainStatusRepository,
    TripRepository,
    TripWatchRepository,
)


def _extract_train_keys_from_stream(event: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for record in event.get("Records", []):
        if record.get("eventName") not in ("INSERT", "MODIFY"):
            continue
        new_image = record.get("dynamodb", {}).get("NewImage", {})
        train_key_attr = new_image.get("trainKey")
        if isinstance(train_key_attr, dict) and "S" in train_key_attr:
            keys.append(str(train_key_attr["S"]))
    return list(dict.fromkeys(keys))


def handle_risk_evaluation(
    event: dict[str, Any],
    trip_repo: TripRepository,
    status_repo: TrainStatusRepository,
    watch_repo: TripWatchRepository,
    feed: FeedPort,
    event_publisher: EventPublisher,
    now: datetime | None = None,
    config: EngineConfig = DEFAULT_CONFIG,
) -> dict[str, Any]:
    eval_time = now or datetime.now(UTC)
    assessments: list[RiskAssessment] = []

    if "Records" in event:
        train_keys = _extract_train_keys_from_stream(event)
        mode = "stream"
        for train_key in train_keys:
            assessments.extend(
                evaluate_train_update(
                    train_key=train_key,
                    watch_repo=watch_repo,
                    trip_repo=trip_repo,
                    status_repo=status_repo,
                    feed=feed,
                    event_publisher=event_publisher,
                    now=eval_time,
                    config=config,
                )
            )
    else:
        mode = "stale_sweep"
        assessments = evaluate_stale_sweep(
            trip_repo=trip_repo,
            status_repo=status_repo,
            feed=feed,
            event_publisher=event_publisher,
            now=eval_time,
            config=config,
        )

    max_stale = max(
        (max(a.leg1_stale_minutes, a.leg2_stale_minutes) for a in assessments),
        default=0.0,
    )
    alerts_emitted = sum(
        (1 if a.should_emit_risk_alert else 0) + (1 if a.should_emit_data_lost_notice else 0)
        for a in assessments
    )
    log_json(
        "risk_evaluator.completed",
        mode=mode,
        evaluations=len(assessments),
        alerts_emitted=alerts_emitted,
        max_stale_minutes=round(max_stale, 2),
    )
    emit_metric("RiskEvaluations", len(assessments), service="risk_evaluator")
    emit_metric("RiskEventsPublished", alerts_emitted, service="risk_evaluator")
    emit_metric("DataStalenessMinutes", max_stale, unit="None", service="risk_evaluator")
    return {
        "mode": mode,
        "evaluations": len(assessments),
        "alerts_emitted": alerts_emitted,
    }


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:  # noqa: ARG001
    import boto3

    dynamodb = boto3.resource("dynamodb")
    events_client = boto3.client("events")
    trip_repo = DynamoTripRepo(dynamodb.Table(os.environ["TRIPS_TABLE"]))
    status_repo = DynamoTrainStatusRepo(dynamodb.Table(os.environ["TRAIN_STATUS_TABLE"]))
    watch_repo = DynamoTripWatchRepo(dynamodb.Table(os.environ["TRIP_WATCH_TABLE"]))
    publisher = EventBridgePublisher(events_client, os.environ["EVENT_BUS_NAME"])
    feed = SimulatedFeed(seed=int(os.environ.get("SIMULATOR_SEED", "42")))
    return handle_risk_evaluation(event, trip_repo, status_repo, watch_repo, feed, publisher)
