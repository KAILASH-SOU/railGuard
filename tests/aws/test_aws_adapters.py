"""Moto tests verifying DynamoDB conditional writes, reverse index, TTL, EventBridge, and SNS."""

from __future__ import annotations

import json
from datetime import timedelta

import boto3
from moto import mock_aws
from tests.conftest import BASE_TIME

from fogmode.adapters.aws.dynamo import (
    DynamoAlertRepo,
    DynamoTrainStatusRepo,
    DynamoTripRepo,
    DynamoTripWatchRepo,
)
from fogmode.adapters.aws.eventbridge import EVENT_DETAIL_TYPE, EVENT_SOURCE, EventBridgePublisher
from fogmode.adapters.aws.sns import SnsNotificationPublisher
from fogmode.domain.models import (
    AlertKind,
    AlertRecord,
    RiskChangedEvent,
    RiskExplanation,
    RiskLevel,
    TrainObservation,
    Trip,
)

REGION = "us-east-1"


def _create_tables() -> tuple[object, object, object, object, object]:
    ddb = boto3.resource("dynamodb", region_name=REGION)
    client = boto3.client("dynamodb", region_name=REGION)
    trips = ddb.create_table(
        TableName="Trips",
        KeySchema=[{"AttributeName": "tripId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "tripId", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    status = ddb.create_table(
        TableName="TrainStatus",
        KeySchema=[{"AttributeName": "trainKey", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "trainKey", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    watch = ddb.create_table(
        TableName="TripWatch",
        KeySchema=[
            {"AttributeName": "trainKey", "KeyType": "HASH"},
            {"AttributeName": "tripId", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "trainKey", "AttributeType": "S"},
            {"AttributeName": "tripId", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    alerts = ddb.create_table(
        TableName="Alerts",
        KeySchema=[
            {"AttributeName": "tripId", "KeyType": "HASH"},
            {"AttributeName": "alertTimestamp", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "tripId", "AttributeType": "S"},
            {"AttributeName": "alertTimestamp", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    return trips, status, watch, alerts, client


@mock_aws
def test_conditional_write_rejects_older_and_duplicate_observations() -> None:
    _, status_table, _, _, _ = _create_tables()
    repo = DynamoTrainStatusRepo(status_table)

    obs_t10 = TrainObservation("EX101", "2026-12-19", BASE_TIME + timedelta(minutes=10), 6.0, 2)
    obs_t05 = TrainObservation("EX101", "2026-12-19", BASE_TIME + timedelta(minutes=5), 1.0, 3)
    obs_t12 = TrainObservation("EX101", "2026-12-19", BASE_TIME + timedelta(minutes=12), 8.0, 1)

    assert repo.put_if_newer(obs_t10) is True
    assert repo.put_if_newer(obs_t05) is False  # out-of-order rejected
    assert repo.put_if_newer(obs_t10) is False  # duplicate rejected
    assert repo.put_if_newer(obs_t12) is True   # newer accepted

    latest = repo.get_latest("EX101#2026-12-19")
    assert latest is not None
    assert latest.delay_minutes == 8.0
    assert latest.stops_remaining == 1


@mock_aws
def test_trip_watch_reverse_index_and_ttl_fields(sample_trip: Trip) -> None:
    trips_table, _, watch_table, _, _ = _create_tables()
    trip_repo = DynamoTripRepo(trips_table)
    watch_repo = DynamoTripWatchRepo(watch_table)

    trip_repo.save_trip(sample_trip)
    raw = trips_table.get_item(Key={"tripId": sample_trip.trip_id})["Item"]
    assert "expiresAt" in raw

    watch_repo.add_watch(sample_trip.leg1_key, sample_trip.trip_id, leg=1)
    watch_repo.add_watch(sample_trip.leg2_key, sample_trip.trip_id, leg=2)
    assert watch_repo.find_trip_ids_for_train(sample_trip.leg1_key) == [sample_trip.trip_id]

    watch_repo.remove_watches_for_trip(sample_trip.trip_id, [sample_trip.leg1_key, sample_trip.leg2_key])
    assert watch_repo.find_trip_ids_for_train(sample_trip.leg1_key) == []


@mock_aws
def test_alert_repo_atomic_idempotency() -> None:
    _, _, _, alerts_table, client = _create_tables()
    repo = DynamoAlertRepo(alerts_table, client)
    alert = AlertRecord(
        trip_id="trip-1",
        created_at=BASE_TIME,
        idempotency_key="trip-1:AT_RISK:1",
        alert_kind=AlertKind.RISK_LEVEL,
        level=RiskLevel.AT_RISK,
        probability_miss=0.45,
        reason="At risk",
        numbers="Slack +1.0",
        freshness="0 min ago",
        what_would_change="Delay recovers",
    )
    assert repo.put_idempotent(alert) is True
    assert repo.put_idempotent(alert) is False  # duplicate dropped atomically
    listed = repo.list_alerts("trip-1")
    assert len(listed) == 1
    assert listed[0].idempotency_key == "trip-1:AT_RISK:1"


@mock_aws
def test_eventbridge_and_sns_filter_policy() -> None:
    events = boto3.client("events", region_name=REGION)
    events.create_event_bus(Name="fogmode-bus")
    publisher = EventBridgePublisher(events, "fogmode-bus")
    ev = RiskChangedEvent(
        event_id="e1",
        trip_id="trip-1",
        alert_kind=AlertKind.RISK_LEVEL,
        level=RiskLevel.AT_RISK,
        previous_level=RiskLevel.WATCH,
        probability_miss=0.5,
        mean_slack_minutes=0.5,
        sd_slack_minutes=2.5,
        occurred_at=BASE_TIME,
        explanation=RiskExplanation("s", "n", "f", "w"),
        alternatives=(),
        no_service_today=False,
        email="u@example.com",
        idempotency_key="trip-1:AT_RISK:1",
        is_escalation=True,
    )
    publisher.publish_risk_changed(ev)
    assert EVENT_SOURCE == "fogmode.risk"
    assert EVENT_DETAIL_TYPE == "RiskChanged"

    sns = boto3.client("sns", region_name=REGION)
    topic_arn = sns.create_topic(Name="fogmode-alerts")["TopicArn"]
    notifier = SnsNotificationPublisher(sns, topic_arn)
    sub_arn = notifier.ensure_email_subscription("trip-1", "u@example.com")
    attrs = sns.get_subscription_attributes(SubscriptionArn=sub_arn)["Attributes"]
    assert json.loads(attrs["FilterPolicy"]) == {"tripId": ["trip-1"]}

    alert = AlertRecord(
        trip_id="trip-1",
        created_at=BASE_TIME,
        idempotency_key="trip-1:AT_RISK:1",
        alert_kind=AlertKind.RISK_LEVEL,
        level=RiskLevel.AT_RISK,
        probability_miss=0.5,
        reason="s",
        numbers="n",
        freshness="f",
        what_would_change="w",
    )
    notifier.publish_alert(alert, "u@example.com")
