"""Amazon SNS notification publisher with per-trip subscription filter policies.

One SNS topic handles all trips. Each traveller's email subscription carries a
`FilterPolicy` matching only their `tripId` message attribute—keeping setup
simple and honoring Open/Closed (new channels = new subscriber, zero code edits).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fogmode.core.service import format_alert_message
from fogmode.domain.models import AlertKind, AlertRecord


@dataclass
class SnsNotificationPublisher:
    """Publishes alert emails via a single filtered SNS topic."""

    client: Any
    topic_arn: str

    def publish_alert(self, alert: AlertRecord, email: str) -> None:  # noqa: ARG002
        subject_tag = "DATA LOST" if alert.alert_kind == AlertKind.DATA_LOST else alert.level.value
        # SNS email subjects must be <= 100 ASCII characters.
        subject = f"Fog Mode [{subject_tag}]: Trip {alert.trip_id}"[:100]
        body = format_alert_message(alert)
        self.client.publish(
            TopicArn=self.topic_arn,
            Subject=subject,
            Message=body,
            MessageAttributes={
                "tripId": {"DataType": "String", "StringValue": alert.trip_id},
                "level": {"DataType": "String", "StringValue": alert.level.value},
                "alertKind": {"DataType": "String", "StringValue": alert.alert_kind.value},
            },
        )

    def ensure_email_subscription(self, trip_id: str, email: str) -> str:
        resp = self.client.subscribe(
            TopicArn=self.topic_arn,
            Protocol="email",
            Endpoint=email,
            Attributes={"FilterPolicy": json.dumps({"tripId": [trip_id]})},
            ReturnSubscriptionArn=True,
        )
        return str(resp.get("SubscriptionArn", "pending confirmation"))

    def remove_trip_subscriptions(self, trip_id: str) -> None:
        # Filter-policy scan is safe for prototype scale; skips pending confirmations cleanly.
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"TopicArn": self.topic_arn}
            if token:
                kwargs["NextToken"] = token
            resp = self.client.list_subscriptions_by_topic(**kwargs)
            for sub in resp.get("Subscriptions", []):
                arn = str(sub.get("SubscriptionArn", ""))
                if not arn.startswith("arn:"):
                    continue
                attrs = self.client.get_subscription_attributes(SubscriptionArn=arn).get(
                    "Attributes", {}
                )
                raw_policy = attrs.get("FilterPolicy")
                if not raw_policy:
                    continue
                policy = json.loads(raw_policy)
                if policy.get("tripId") == [trip_id]:
                    self.client.unsubscribe(SubscriptionArn=arn)
            token = resp.get("NextToken")
            if not token:
                break
