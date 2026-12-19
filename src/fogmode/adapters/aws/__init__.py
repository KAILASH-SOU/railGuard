"""AWS adapter exports."""

from fogmode.adapters.aws.dynamo import (
    DynamoAlertRepo,
    DynamoTrainStatusRepo,
    DynamoTripRepo,
    DynamoTripWatchRepo,
)
from fogmode.adapters.aws.eventbridge import (
    EVENT_DETAIL_TYPE,
    EVENT_SOURCE,
    EventBridgePublisher,
)
from fogmode.adapters.aws.sns import SnsNotificationPublisher
from fogmode.adapters.aws.telemetry import emit_metric, log_json

__all__ = [
    "EVENT_DETAIL_TYPE",
    "EVENT_SOURCE",
    "DynamoAlertRepo",
    "DynamoTrainStatusRepo",
    "DynamoTripRepo",
    "DynamoTripWatchRepo",
    "EventBridgePublisher",
    "SnsNotificationPublisher",
    "emit_metric",
    "log_json",
]
