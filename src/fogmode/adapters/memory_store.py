"""In-memory adapters for tests, evaluation harness, and local simulator demo.

Implements the exact same port Protocols as the AWS DynamoDB, EventBridge,
and SNS adapters (Liskov Substitution Principle).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fogmode.domain.models import (
    AlertRecord,
    RiskChangedEvent,
    RiskState,
    TrainObservation,
    Trip,
)


@dataclass
class MemoryTripRepo:
    trips: dict[str, Trip] = field(default_factory=dict)

    def save_trip(self, trip: Trip) -> None:
        self.trips[trip.trip_id] = trip

    def get_trip(self, trip_id: str) -> Trip | None:
        return self.trips.get(trip_id)

    def delete_trip(self, trip_id: str) -> bool:
        return self.trips.pop(trip_id, None) is not None

    def list_active_trips(self) -> list[Trip]:
        return [t for t in self.trips.values() if t.active]

    def update_risk_state(self, trip_id: str, risk_state: RiskState) -> None:
        existing = self.trips.get(trip_id)
        if existing is None:
            return
        self.trips[trip_id] = Trip(
            trip_id=existing.trip_id,
            service_date=existing.service_date,
            leg1=existing.leg1,
            leg2=existing.leg2,
            transfer_profile=existing.transfer_profile,
            walking_pace=existing.walking_pace,
            email=existing.email,
            active=existing.active,
            created_at=existing.created_at,
            risk_state=risk_state,
        )


@dataclass
class MemoryTrainStatusRepo:
    statuses: dict[str, TrainObservation] = field(default_factory=dict)

    def put_if_newer(self, observation: TrainObservation) -> bool:
        existing = self.statuses.get(observation.train_key)
        if existing is not None and existing.observed_at_epoch_ms >= observation.observed_at_epoch_ms:
            return False
        self.statuses[observation.train_key] = observation
        return True

    def get_latest(self, train_key: str) -> TrainObservation | None:
        return self.statuses.get(train_key)


@dataclass
class MemoryTripWatchRepo:
    watches: dict[str, dict[str, int]] = field(default_factory=dict)

    def add_watch(self, train_key: str, trip_id: str, leg: int) -> None:
        self.watches.setdefault(train_key, {})[trip_id] = leg

    def remove_watches_for_trip(self, trip_id: str, train_keys: list[str]) -> None:
        for key in train_keys:
            bucket = self.watches.get(key)
            if bucket is not None:
                bucket.pop(trip_id, None)

    def find_trip_ids_for_train(self, train_key: str) -> list[str]:
        return sorted(self.watches.get(train_key, {}).keys())


@dataclass
class MemoryAlertRepo:
    alerts: dict[str, list[AlertRecord]] = field(default_factory=dict)
    seen_keys: set[tuple[str, str]] = field(default_factory=set)

    def put_idempotent(self, alert: AlertRecord) -> bool:
        marker = (alert.trip_id, alert.idempotency_key)
        if marker in self.seen_keys:
            return False
        self.seen_keys.add(marker)
        self.alerts.setdefault(alert.trip_id, []).append(alert)
        return True

    def list_alerts(self, trip_id: str) -> list[AlertRecord]:
        return sorted(
            self.alerts.get(trip_id, []),
            key=lambda a: a.created_at,
            reverse=True,
        )


@dataclass
class MemoryEventPublisher:
    events: list[RiskChangedEvent] = field(default_factory=list)

    def publish_risk_changed(self, event: RiskChangedEvent) -> None:
        self.events.append(event)


@dataclass
class MemoryNotificationPublisher:
    sent: list[tuple[AlertRecord, str]] = field(default_factory=list)
    subscriptions: dict[str, str] = field(default_factory=dict)

    def publish_alert(self, alert: AlertRecord, email: str) -> None:
        self.sent.append((alert, email))

    def ensure_email_subscription(self, trip_id: str, email: str) -> str:
        sub_arn = f"memory:sns:sub:{trip_id}"
        self.subscriptions[trip_id] = email
        return sub_arn

    def remove_trip_subscriptions(self, trip_id: str) -> None:
        self.subscriptions.pop(trip_id, None)
