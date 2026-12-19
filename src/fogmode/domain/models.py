"""Immutable domain models for Fog Mode.

Zero AWS imports. Every timestamp is timezone-aware UTC.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class TransferProfile(StrEnum):
    SAME_PLATFORM = "same_platform"
    DIFFERENT_PLATFORM = "different_platform"
    STEP_FREE = "step_free"


class WalkingPace(StrEnum):
    RELAXED = "relaxed"
    NORMAL = "normal"
    FAST = "fast"


class RiskLevel(StrEnum):
    SAFE = "SAFE"
    WATCH = "WATCH"
    AT_RISK = "AT_RISK"
    BROKEN = "BROKEN"


class AlertKind(StrEnum):
    RISK_LEVEL = "RISK_LEVEL"
    DATA_LOST = "DATA_LOST"


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime to UTC, rejecting naive timestamps."""
    if dt.tzinfo is None:
        raise ValueError(f"Naive datetime not allowed (must include tzinfo): {dt!r}")
    return dt.astimezone(UTC)


def make_train_key(train_id: str, service_date: str) -> str:
    """Canonical DynamoDB key combining train identifier and ISO service date."""
    return f"{train_id.strip().upper()}#{service_date.strip()}"


@dataclass(frozen=True, slots=True)
class LegSchedule:
    """Scheduled timetable information for one train leg."""

    train_id: str
    origin: str
    destination: str
    scheduled_departure: datetime
    scheduled_arrival: datetime
    scheduled_platform: str | None = None
    total_stops: int = 4

    def __post_init__(self) -> None:
        object.__setattr__(self, "train_id", self.train_id.strip().upper())
        object.__setattr__(self, "scheduled_departure", ensure_utc(self.scheduled_departure))
        object.__setattr__(self, "scheduled_arrival", ensure_utc(self.scheduled_arrival))
        if self.scheduled_arrival <= self.scheduled_departure:
            raise ValueError("scheduled_arrival must be after scheduled_departure")
        if self.total_stops < 0:
            raise ValueError("total_stops cannot be negative")


@dataclass(frozen=True, slots=True)
class RiskState:
    """Mutable-via-replacement tracking state persisted per trip for hysteresis/debounce."""

    level: RiskLevel = RiskLevel.SAFE
    consecutive_above_at_risk: int = 0
    consecutive_above_watch: int = 0
    stale_notice_sent: bool = False
    last_alert_at: datetime | None = None
    last_alert_level: RiskLevel | None = None
    last_leg1_delay_min: float | None = None
    last_leg2_delay_min: float | None = None
    state_transition_count: int = 0


@dataclass(frozen=True, slots=True)
class Trip:
    """A traveller's two-leg rail journey watched by Fog Mode."""

    trip_id: str
    service_date: str  # YYYY-MM-DD
    leg1: LegSchedule
    leg2: LegSchedule
    transfer_profile: TransferProfile
    walking_pace: WalkingPace
    email: str
    active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    risk_state: RiskState = field(default_factory=RiskState)

    @property
    def leg1_key(self) -> str:
        return make_train_key(self.leg1.train_id, self.service_date)

    @property
    def leg2_key(self) -> str:
        return make_train_key(self.leg2.train_id, self.service_date)

    @property
    def transfer_station(self) -> str:
        return self.leg1.destination


@dataclass(frozen=True, slots=True)
class TrainObservation:
    """Single status report for a train on a given service date."""

    train_id: str
    service_date: str
    observed_at: datetime
    delay_minutes: float
    stops_remaining: int
    platform: str | None = None
    platform_announced: bool = False
    cancelled: bool = False
    source: str = "simulated"

    def __post_init__(self) -> None:
        object.__setattr__(self, "train_id", self.train_id.strip().upper())
        object.__setattr__(self, "observed_at", ensure_utc(self.observed_at))
        if self.stops_remaining < 0:
            raise ValueError("stops_remaining cannot be negative")

    @property
    def train_key(self) -> str:
        return make_train_key(self.train_id, self.service_date)

    @property
    def observed_at_epoch_ms(self) -> int:
        return int(self.observed_at.timestamp() * 1000)


@dataclass(frozen=True, slots=True)
class ServiceCandidate:
    """Candidate replacement train departing the transfer station toward destination."""

    train_id: str
    origin: str
    destination: str
    scheduled_departure: datetime
    scheduled_arrival: datetime
    platform: str
    delay_minutes: float = 0.0
    cancelled: bool = False
    is_next_day: bool = False

    @property
    def expected_departure(self) -> datetime:
        from datetime import timedelta

        return self.scheduled_departure + timedelta(minutes=self.delay_minutes)

    @property
    def expected_arrival(self) -> datetime:
        from datetime import timedelta

        return self.scheduled_arrival + timedelta(minutes=self.delay_minutes)


@dataclass(frozen=True, slots=True)
class AlternativeService:
    """Formatted next-service recommendation included inside AT_RISK/BROKEN alerts."""

    train_id: str
    departure_time: datetime
    arrival_time: datetime
    platform: str
    minutes_later_than_plan: float
    is_next_day: bool


@dataclass(frozen=True, slots=True)
class RiskExplanation:
    """Plain-language audit trail attached to every RiskAssessment and alert."""

    summary: str
    numbers: str
    freshness: str
    what_would_change: str


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    """Complete output of evaluating one trip at `evaluated_at`."""

    trip_id: str
    evaluated_at: datetime
    level: RiskLevel
    previous_level: RiskLevel
    probability_miss: float
    mean_slack_minutes: float
    sd_slack_minutes: float
    leg1_expected_arrival: datetime
    leg2_expected_departure: datetime
    transfer_mean_minutes: float
    transfer_sd_minutes: float
    leg1_stale_minutes: float
    leg2_stale_minutes: float
    leg1_sd_minutes: float
    leg2_sd_minutes: float
    latest_useful_alert_at: datetime
    urgency_triggered: bool
    stale_fallback_triggered: bool
    cancelled: bool
    threshold_used: float
    explanation: RiskExplanation
    alternatives: tuple[AlternativeService, ...]
    no_service_today: bool
    next_risk_state: RiskState
    should_emit_risk_alert: bool
    should_emit_data_lost_notice: bool
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class RiskChangedEvent:
    """Domain event emitted onto EventBridge when a trip requires notification."""

    event_id: str
    trip_id: str
    alert_kind: AlertKind
    level: RiskLevel
    previous_level: RiskLevel
    probability_miss: float
    mean_slack_minutes: float
    sd_slack_minutes: float
    occurred_at: datetime
    explanation: RiskExplanation
    alternatives: tuple[AlternativeService, ...]
    no_service_today: bool
    email: str
    idempotency_key: str
    is_escalation: bool


@dataclass(frozen=True, slots=True)
class AlertRecord:
    """Persisted alert history item for a trip."""

    trip_id: str
    created_at: datetime
    idempotency_key: str
    alert_kind: AlertKind
    level: RiskLevel
    probability_miss: float
    reason: str
    numbers: str
    freshness: str
    what_would_change: str
    alternatives: tuple[AlternativeService, ...] = ()
    no_service_today: bool = False
