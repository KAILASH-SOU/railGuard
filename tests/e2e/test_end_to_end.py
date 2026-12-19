"""End-to-end test tracing the full event flow across all 4 Lambda handlers with moto."""

from __future__ import annotations

import json
from datetime import timedelta

import boto3
from moto import mock_aws
from tests.aws.test_aws_adapters import REGION, _create_tables
from tests.conftest import BASE_TIME

from fogmode.adapters.aws.dynamo import (
    DynamoAlertRepo,
    DynamoTrainStatusRepo,
    DynamoTripRepo,
    DynamoTripWatchRepo,
)
from fogmode.adapters.aws.eventbridge import EVENT_DETAIL_TYPE, EVENT_SOURCE
from fogmode.adapters.aws.sns import SnsNotificationPublisher
from fogmode.adapters.simulated_feed import FogProfile, SimulatedFeed
from fogmode.domain.models import RiskChangedEvent
from fogmode.handlers.alert_dispatcher import handle_dispatch
from fogmode.handlers.feed_ingest import handle_ingest
from fogmode.handlers.risk_evaluator import handle_risk_evaluation
from fogmode.handlers.trip_api import ApiDependencies, handle_http_request
from fogmode.serialization import risk_event_to_dict


class _CapturingBus:
    """In-test bridge verifying put_events on moto EventBridge while forwarding to dispatcher."""

    def __init__(self, events_client: object, bus_name: str) -> None:
        self._client = events_client
        self._bus_name = bus_name
        self.published: list[RiskChangedEvent] = []

    def publish_risk_changed(self, event: RiskChangedEvent) -> None:
        self.published.append(event)
        self._client.put_events(  # type: ignore[attr-defined]
            Entries=[
                {
                    "Source": EVENT_SOURCE,
                    "DetailType": EVENT_DETAIL_TYPE,
                    "EventBusName": self._bus_name,
                    "Detail": json.dumps(risk_event_to_dict(event)),
                }
            ]
        )


@mock_aws
def test_full_event_flow_trip_to_alert_and_dedupe() -> None:
    trips_table, status_table, watch_table, alerts_table, ddb_client = _create_tables()
    events_client = boto3.client("events", region_name=REGION)
    events_client.create_event_bus(Name="fogmode-bus")
    sns_client = boto3.client("sns", region_name=REGION)
    topic_arn = sns_client.create_topic(Name="fogmode-alerts")["TopicArn"]

    trip_repo = DynamoTripRepo(trips_table)
    status_repo = DynamoTrainStatusRepo(status_table)
    watch_repo = DynamoTripWatchRepo(watch_table)
    alert_repo = DynamoAlertRepo(alerts_table, ddb_client)
    notifier = SnsNotificationPublisher(sns_client, topic_arn)
    bus = _CapturingBus(events_client, "fogmode-bus")
    feed = SimulatedFeed(seed=7)

    deps = ApiDependencies(
        trip_repo=trip_repo,
        status_repo=status_repo,
        watch_repo=watch_repo,
        alert_repo=alert_repo,
        feed=feed,
        event_publisher=bus,
        notifier=notifier,
    )

    # 1. User creates a trip via trip_api Lambda Function URL.
    create_resp = handle_http_request(
        {
            "requestContext": {"http": {"method": "POST", "path": "/trips"}},
            "body": json.dumps(
                {
                    "trip_id": "trip-e2e",
                    "service_date": "2026-12-19",
                    "email": "rider@example.com",
                    "transfer_profile": "different_platform",
                    "walking_pace": "normal",
                    "leg1": {
                        "train_id": "EX101",
                        "origin": "Westgate",
                        "destination": "Central",
                        "scheduled_departure": BASE_TIME.isoformat(),
                        "scheduled_arrival": (BASE_TIME + timedelta(minutes=30)).isoformat(),
                        "scheduled_platform": "4",
                        "total_stops": 4,
                    },
                    "leg2": {
                        "train_id": "BR202",
                        "origin": "Central",
                        "destination": "Homeford",
                        "scheduled_departure": (BASE_TIME + timedelta(minutes=42)).isoformat(),
                        "scheduled_arrival": (BASE_TIME + timedelta(minutes=75)).isoformat(),
                        "scheduled_platform": "9",
                        "total_stops": 3,
                    },
                }
            ),
        },
        deps,
        now=BASE_TIME,
    )
    assert create_resp["statusCode"] == 201

    # 2. feed_ingest pulls a severe delay on Leg 1 and writes TrainStatus conditionally.
    feed.configure_train(
        "EX101#2026-12-19",
        FogProfile(delay_minutes=10.5, stops_remaining=2, platform="4", platform_announced=True),
    )
    feed.configure_train(
        "BR202#2026-12-19",
        FogProfile(delay_minutes=0.0, stops_remaining=2, platform="9", platform_announced=True),
    )
    ingest_stats = handle_ingest(trip_repo, status_repo, feed, now=BASE_TIME + timedelta(minutes=4))
    assert ingest_stats["stored"] == 2

    # 3. Simulated DynamoDB Stream record invokes risk_evaluator.
    stream_event = {
        "Records": [
            {
                "eventName": "MODIFY",
                "dynamodb": {"NewImage": {"trainKey": {"S": "EX101#2026-12-19"}}},
            }
        ]
    }
    eval_res = handle_risk_evaluation(
        stream_event,
        trip_repo,
        status_repo,
        watch_repo,
        feed,
        bus,
        now=BASE_TIME + timedelta(minutes=4),
    )
    assert eval_res["mode"] == "stream"
    assert eval_res["evaluations"] == 1
    assert eval_res["alerts_emitted"] == 1
    assert len(bus.published) == 1

    # 4. EventBridge triggers alert_dispatcher twice (simulating at-least-once retry).
    eb_event = {"detail": risk_event_to_dict(bus.published[0])}
    first_dispatch = handle_dispatch(eb_event, alert_repo, notifier)
    second_dispatch = handle_dispatch(eb_event, alert_repo, notifier)
    assert first_dispatch["delivered"] is True
    assert second_dispatch["delivered"] is False  # deduplicated atomically

    # 5. GET /trips/trip-e2e/alerts returns exactly one persisted alert with next services.
    alerts_resp = handle_http_request(
        {"requestContext": {"http": {"method": "GET", "path": "/trips/trip-e2e/alerts"}}},
        deps,
        now=BASE_TIME + timedelta(minutes=4),
    )
    assert alerts_resp["statusCode"] == 200
    payload = json.loads(alerts_resp["body"])
    assert len(payload["alerts"]) == 1
    alert = payload["alerts"][0]
    assert alert["level"] in ("AT_RISK", "BROKEN")
    assert len(alert["alternatives"]) >= 1
    assert alert["reason"]
    assert alert["numbers"]
    assert alert["freshness"]
    assert alert["what_would_change"]
