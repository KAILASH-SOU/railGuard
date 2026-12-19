"""Optional GTFS-Realtime FeedPort adapter (stretch extension).

Reads standard GTFS-Realtime JSON-decoded TripUpdate entities without scraping
any private or unofficial API. To use a live protobuf GTFS-RT endpoint in
production, decode with `google.transit.gtfs_realtime_pb2` into this dict
shape and inject the adapter wherever `FeedPort` is expected.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fogmode.domain.exceptions import FeedError
from fogmode.domain.models import ServiceCandidate, TrainObservation, make_train_key


def parse_gtfs_rt_entities(
    payload: dict[str, Any],
    train_keys: set[str],
    default_source: str = "gtfs_rt",
) -> list[TrainObservation]:
    """Convert a GTFS-RT JSON-shaped FeedMessage dict into TrainObservations."""
    header = payload.get("header")
    if not isinstance(header, dict):
        raise FeedError("GTFS-RT payload missing 'header' object")
    feed_ts = int(header.get("timestamp", 0))
    fallback_time = datetime.fromtimestamp(feed_ts, tz=UTC) if feed_ts > 0 else datetime.now(UTC)

    entities = payload.get("entity", [])
    if not isinstance(entities, list):
        raise FeedError("GTFS-RT payload 'entity' must be a list")

    observations: list[TrainObservation] = []
    for entity in entities:
        trip_update = entity.get("trip_update") if isinstance(entity, dict) else None
        if not isinstance(trip_update, dict):
            continue
        trip_info = trip_update.get("trip", {})
        route_id = str(trip_info.get("route_id") or trip_info.get("trip_id") or "").strip().upper()
        start_date_raw = str(trip_info.get("start_date") or "").strip()
        if len(start_date_raw) == 8 and start_date_raw.isdigit():
            service_date = f"{start_date_raw[:4]}-{start_date_raw[4:6]}-{start_date_raw[6:]}"
        else:
            service_date = start_date_raw or fallback_time.strftime("%Y-%m-%d")

        train_key = make_train_key(route_id, service_date)
        if train_keys and train_key not in train_keys:
            continue

        ts = int(trip_update.get("timestamp", feed_ts))
        observed_at = datetime.fromtimestamp(ts, tz=UTC) if ts > 0 else fallback_time
        cancelled = trip_info.get("schedule_relationship") == "CANCELED"
        delay_sec = float(trip_update.get("delay", 0.0))
        stop_updates = trip_update.get("stop_time_update", [])
        stops_remaining = len(stop_updates) if isinstance(stop_updates, list) else 0

        if delay_sec == 0.0 and stop_updates and isinstance(stop_updates[0], dict):
            arr = stop_updates[0].get("arrival") or {}
            dep = stop_updates[0].get("departure") or {}
            delay_sec = float(arr.get("delay", dep.get("delay", 0.0)))

        observations.append(
            TrainObservation(
                train_id=route_id,
                service_date=service_date,
                observed_at=observed_at,
                delay_minutes=round(delay_sec / 60.0, 2),
                stops_remaining=stops_remaining,
                platform=None,
                platform_announced=False,
                cancelled=cancelled,
                source=default_source,
            )
        )
    return observations


@dataclass
class GtfsRtFeed:
    """Adapter implementing `FeedPort` from a caller-supplied GTFS-RT fetcher."""

    fetch_payload: Callable[[], dict[str, Any]]
    timetable_lookup: Callable[[str, str, str, datetime], list[ServiceCandidate]] | None = None

    def fetch_updates(self, train_keys: set[str], now: datetime) -> list[TrainObservation]:  # noqa: ARG002
        payload = self.fetch_payload()
        return parse_gtfs_rt_entities(payload, train_keys)

    def list_candidates(
        self,
        origin_station: str,
        destination_station: str,
        service_date: str,
        after_time: datetime,
    ) -> list[ServiceCandidate]:
        if self.timetable_lookup is None:
            return []
        return self.timetable_lookup(origin_station, destination_station, service_date, after_time)
