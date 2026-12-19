"""Repository ports for Trips, TrainStatus, TripWatch, and Alerts (ISP + DIP)."""

from __future__ import annotations

from typing import Protocol

from fogmode.domain.models import AlertRecord, RiskState, TrainObservation, Trip


class TripRepository(Protocol):
    def save_trip(self, trip: Trip) -> None: ...
    def get_trip(self, trip_id: str) -> Trip | None: ...
    def delete_trip(self, trip_id: str) -> bool: ...
    def list_active_trips(self) -> list[Trip]: ...
    def update_risk_state(self, trip_id: str, risk_state: RiskState) -> None: ...


class TrainStatusRepository(Protocol):
    def put_if_newer(self, observation: TrainObservation) -> bool:
        """Persist observation only if newer than the stored observedAt.

        Returns True if the write succeeded, False if rejected as stale/duplicate.
        """
        ...

    def get_latest(self, train_key: str) -> TrainObservation | None: ...


class TripWatchRepository(Protocol):
    def add_watch(self, train_key: str, trip_id: str, leg: int) -> None: ...
    def remove_watches_for_trip(self, trip_id: str, train_keys: list[str]) -> None: ...
    def find_trip_ids_for_train(self, train_key: str) -> list[str]: ...


class AlertRepository(Protocol):
    def put_idempotent(self, alert: AlertRecord) -> bool:
        """Atomically store alert iff `idempotency_key` has not been recorded for this trip.

        Returns True if stored for the first time, False if duplicate.
        """
        ...

    def list_alerts(self, trip_id: str) -> list[AlertRecord]: ...
