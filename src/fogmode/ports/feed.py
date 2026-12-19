"""Port interface for rail status feeds and alternative timetables (DIP + ISP)."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from fogmode.domain.models import ServiceCandidate, TrainObservation


class FeedPort(Protocol):
    """Supplies live/simulated train status updates and downstream service candidates."""

    def fetch_updates(
        self, train_keys: set[str], now: datetime
    ) -> list[TrainObservation]:
        """Return observations currently visible for the requested train keys.

        Implementations may legitimately omit trains (dropout), emit lagged or
        out-of-order observations, or return duplicates—the core handles all of them.
        """
        ...

    def list_candidates(
        self,
        origin_station: str,
        destination_station: str,
        service_date: str,
        after_time: datetime,
    ) -> list[ServiceCandidate]:
        """Return scheduled/live candidate trains departing `origin_station`
        toward `destination_station`, including the first options tomorrow."""
        ...
