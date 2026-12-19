"""Deterministic, seeded SimulatedFeed with injectable fog anomalies.

Supports:
- dropouts (missing updates)
- observation lag (stale `observed_at` timestamps)
- out-of-order / duplicate delivery
- cancellations
- unannounced / last-minute platform changes
- realistic alternative train catalog (including next-day fallback)
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fogmode.domain.models import ServiceCandidate, TrainObservation, ensure_utc


@dataclass
class FogProfile:
    """Injectable feed quality and incident controls for one train or demo."""

    dropout_prob: float = 0.0
    lag_minutes: float = 0.0
    reorder_prob: float = 0.0
    duplicate_prob: float = 0.0
    delay_minutes: float = 0.0
    stops_remaining: int = 3
    platform: str | None = None
    platform_announced: bool = False
    cancelled: bool = False


@dataclass
class SimulatedFeed:
    """Deterministic `FeedPort` implementation for testing, evals, and demos."""

    seed: int = 42
    fog_by_train: dict[str, FogProfile] = field(default_factory=dict)
    default_fog: FogProfile = field(default_factory=FogProfile)
    custom_candidates: dict[tuple[str, str], list[ServiceCandidate]] = field(default_factory=dict)
    _rng: random.Random = field(init=False, repr=False)
    _history: dict[str, list[TrainObservation]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def configure_train(self, train_key: str, profile: FogProfile) -> None:
        """Override fog and delay parameters for a specific `trainId#serviceDate`."""
        self.fog_by_train[train_key] = profile

    def register_candidates(
        self,
        origin_station: str,
        destination_station: str,
        candidates: list[ServiceCandidate],
    ) -> None:
        """Register explicit replacement train candidates for a corridor."""
        key = (origin_station.strip().lower(), destination_station.strip().lower())
        self.custom_candidates[key] = list(candidates)

    def fetch_updates(self, train_keys: set[str], now: datetime) -> list[TrainObservation]:
        eval_time = ensure_utc(now)
        results: list[TrainObservation] = []

        for train_key in sorted(train_keys):
            fog = self.fog_by_train.get(train_key, self.default_fog)
            if self._rng.random() < fog.dropout_prob:
                continue

            parts = train_key.split("#", 1)
            train_id = parts[0]
            service_date = parts[1] if len(parts) > 1 else eval_time.strftime("%Y-%m-%d")
            observed_at = eval_time - timedelta(minutes=max(0.0, fog.lag_minutes))

            obs = TrainObservation(
                train_id=train_id,
                service_date=service_date,
                observed_at=observed_at,
                delay_minutes=fog.delay_minutes,
                stops_remaining=max(0, fog.stops_remaining),
                platform=fog.platform,
                platform_announced=fog.platform_announced,
                cancelled=fog.cancelled,
                source="simulated",
            )

            history = self._history.setdefault(train_key, [])
            if history and self._rng.random() < fog.reorder_prob:
                # Re-emit an older historical observation to test conditional-write defense.
                results.append(history[self._rng.randrange(len(history))])
            else:
                results.append(obs)

            if self._rng.random() < fog.duplicate_prob:
                results.append(obs)

            history.append(obs)
            if len(history) > 10:
                history.pop(0)

        return results

    def list_candidates(
        self,
        origin_station: str,
        destination_station: str,
        service_date: str,
        after_time: datetime,
    ) -> list[ServiceCandidate]:
        key = (origin_station.strip().lower(), destination_station.strip().lower())
        if key in self.custom_candidates:
            return list(self.custom_candidates[key])

        # Generate deterministic realistic regional departures every 35 minutes
        # until 23:15 UTC, plus first departures tomorrow at 05:20 and 06:00 UTC.
        anchor = ensure_utc(after_time)
        base_day = datetime.fromisoformat(service_date).replace(tzinfo=UTC)
        end_of_service = base_day + timedelta(hours=23, minutes=15)

        candidates: list[ServiceCandidate] = []
        cursor = anchor + timedelta(minutes=18)
        idx = 1
        while cursor <= end_of_service and idx <= 4:
            candidates.append(
                ServiceCandidate(
                    train_id=f"ALT-{100 + idx}",
                    origin=origin_station,
                    destination=destination_station,
                    scheduled_departure=cursor,
                    scheduled_arrival=cursor + timedelta(minutes=34),
                    platform=str(2 + (idx % 4)),
                    delay_minutes=0.0,
                    cancelled=False,
                    is_next_day=False,
                )
            )
            cursor += timedelta(minutes=35)
            idx += 1

        next_day = base_day + timedelta(days=1)
        for num, (hour, minute, plat) in enumerate([(5, 20, "1"), (6, 0, "3")], start=1):
            dep = next_day + timedelta(hours=hour, minutes=minute)
            candidates.append(
                ServiceCandidate(
                    train_id=f"NEXTDAY-{num}",
                    origin=origin_station,
                    destination=destination_station,
                    scheduled_departure=dep,
                    scheduled_arrival=dep + timedelta(minutes=36),
                    platform=plat,
                    delay_minutes=0.0,
                    cancelled=False,
                    is_next_day=True,
                )
            )
        return candidates
