"""EventBridge custom bus publisher adapter."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fogmode.domain.models import RiskChangedEvent
from fogmode.serialization import risk_event_to_dict

EVENT_SOURCE = "fogmode.risk"
EVENT_DETAIL_TYPE = "RiskChanged"


@dataclass
class EventBridgePublisher:
    """Publishes `RiskChangedEvent` messages onto a custom EventBridge bus."""

    client: Any
    event_bus_name: str

    def publish_risk_changed(self, event: RiskChangedEvent) -> None:
        resp = self.client.put_events(
            Entries=[
                {
                    "Source": EVENT_SOURCE,
                    "DetailType": EVENT_DETAIL_TYPE,
                    "EventBusName": self.event_bus_name,
                    "Detail": json.dumps(risk_event_to_dict(event)),
                }
            ]
        )
        failed = int(resp.get("FailedEntryCount", 0))
        if failed > 0:
            raise RuntimeError(f"EventBridge PutEvents failed ({failed} entries): {resp}")
