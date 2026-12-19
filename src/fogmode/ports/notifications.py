"""Port for delivering traveller notifications (SNS in AWS, sink in tests)."""

from __future__ import annotations

from typing import Protocol

from fogmode.domain.models import AlertRecord


class NotificationPublisher(Protocol):
    def publish_alert(self, alert: AlertRecord, email: str) -> None:
        """Publish an alert message scoped so only the target trip's subscriber receives it."""
        ...

    def ensure_email_subscription(self, trip_id: str, email: str) -> str:
        """Subscribe an email endpoint filtered to `trip_id`. Returns subscription ARN/id."""
        ...

    def remove_trip_subscriptions(self, trip_id: str) -> None:
        """Best-effort cleanup of subscriptions scoped to `trip_id`."""
        ...
