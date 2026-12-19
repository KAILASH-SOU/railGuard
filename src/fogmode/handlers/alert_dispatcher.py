"""alert_dispatcher Lambda — triggered by EventBridge RiskChanged rule.

Enforces atomic idempotency in `Alerts` and publishes to SNS with per-trip
message attributes so only that trip's email subscriber receives the message.
"""

from __future__ import annotations

import os
from typing import Any

from fogmode.adapters.aws.dynamo import DynamoAlertRepo
from fogmode.adapters.aws.sns import SnsNotificationPublisher
from fogmode.adapters.aws.telemetry import emit_metric, log_json
from fogmode.core.service import dispatch_risk_event
from fogmode.ports import AlertRepository, NotificationPublisher
from fogmode.serialization import risk_event_from_dict


def handle_dispatch(
    event: dict[str, Any],
    alert_repo: AlertRepository,
    notifier: NotificationPublisher,
) -> dict[str, Any]:
    detail = event.get("detail")
    if not isinstance(detail, dict):
        raise ValueError("EventBridge event missing dict 'detail'")
    risk_event = risk_event_from_dict(detail)
    delivered = dispatch_risk_event(risk_event, alert_repo, notifier)
    log_json(
        "alert_dispatcher.completed",
        trip_id=risk_event.trip_id,
        level=risk_event.level.value,
        alert_kind=risk_event.alert_kind.value,
        idempotency_key=risk_event.idempotency_key,
        delivered=delivered,
    )
    emit_metric("AlertsSent" if delivered else "AlertsDeduplicated", 1, service="alert_dispatcher")
    return {"trip_id": risk_event.trip_id, "delivered": delivered}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:  # noqa: ARG001
    import boto3

    dynamodb = boto3.resource("dynamodb")
    dynamodb_client = boto3.client("dynamodb")
    sns_client = boto3.client("sns")
    alert_repo = DynamoAlertRepo(dynamodb.Table(os.environ["ALERTS_TABLE"]), dynamodb_client)
    notifier = SnsNotificationPublisher(sns_client, os.environ["SNS_TOPIC_ARN"])
    return handle_dispatch(event, alert_repo, notifier)
