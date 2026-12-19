"""Port for publishing domain events (EventBridge in AWS, list in tests)."""

from __future__ import annotations

from typing import Protocol

from fogmode.domain.models import RiskChangedEvent


class EventPublisher(Protocol):
    def publish_risk_changed(self, event: RiskChangedEvent) -> None:
        """Emit a RiskChangedEvent onto the event bus."""
        ...
