"""Single source of truth for every tunable parameter in Fog Mode.

Every value here carries a comment explaining *why* it exists and what
physical or decision-theoretic quantity it represents. Final default
thresholds are tuned against `evaluation/results.json`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class TransferDistribution:
    """Mean and standard deviation (minutes) for a station platform change."""

    mean_minutes: float
    sd_minutes: float


def _default_transfer_profiles() -> dict[tuple[str, str], TransferDistribution]:
    # Keyed by (transfer_profile, walking_pace).
    # Mean reflects realistic walking + vertical-circulation + crowd time.
    # SD reflects variability from carriage position, queues, and lifts/stairs.
    return {
        ("same_platform", "relaxed"): TransferDistribution(2.5, 0.8),
        ("same_platform", "normal"): TransferDistribution(1.8, 0.6),
        ("same_platform", "fast"): TransferDistribution(1.2, 0.5),
        ("different_platform", "relaxed"): TransferDistribution(7.5, 2.0),
        ("different_platform", "normal"): TransferDistribution(5.5, 1.5),
        ("different_platform", "fast"): TransferDistribution(3.8, 1.2),
        ("step_free", "relaxed"): TransferDistribution(10.5, 2.8),
        ("step_free", "normal"): TransferDistribution(8.0, 2.2),
        ("step_free", "fast"): TransferDistribution(6.0, 1.8),
    }


@dataclass(frozen=True, slots=True)
class EngineConfig:
    """Tunable parameters for the uncertainty model and alert policy."""

    # --- Uncertainty growth model (minutes) ---
    # Base measurement/rounding uncertainty even right after a fresh report.
    # Why: GPS snapping, dwell-time jitter, and timetable rounding remain ~0.8 min.
    base_arrival_sd_min: float = 0.8
    base_departure_sd_min: float = 0.6

    # Extra SD added per sqrt(remaining stop).
    # Why: Each upcoming stop is an independent chance for boarding/signal delay.
    # Using variance = rate^2 * stops keeps growth physically random-walk-like.
    stop_sd_per_sqrt_stop_leg1: float = 0.75
    stop_sd_per_sqrt_stop_leg2: float = 0.45

    # Extra SD added per sqrt(minute since last fresh observation).
    # Why: In a silent feed ("fog"), drift behaves like a random walk whose
    # variance grows linearly with elapsed time.
    stale_sd_per_sqrt_min_leg1: float = 0.85
    stale_sd_per_sqrt_min_leg2: float = 0.55

    # Penalty when the arriving platform is not yet announced.
    # Why: Traveller cannot position near the right footbridge/lift ahead of time,
    # adding both mean time and variance.
    unannounced_platform_extra_mean_min: float = 2.0
    unannounced_platform_extra_sd_min: float = 1.6

    # Penalty for contradictory/implausible jumps in successive reports.
    # Why: A sudden unexplained jump > 12 min (without cancellation) could be a
    # single corrupt sensor packet; widening SD avoids knee-jerk panic while
    # still letting persistent delays cross the threshold on confirmation.
    contradiction_jump_minutes: float = 12.0
    contradiction_extra_sd_min: float = 2.5

    # Hard upper cap on staleness growth (minutes).
    # Why: Prevents infinite variance explosion when a trip record lingers hours
    # after the scheduled arrival; timetable fallback takes over well before this.
    max_stale_minutes_for_growth: float = 45.0

    # --- Cost-based Bayes decision threshold ---
    # Ratio R = cost_of_silent_miss / cost_of_false_alarm.
    # Tuned from `evaluation/tune.py` (2,000 trips) & verified on `evaluation/harness.py` (4,000 trips).
    # With R = 2.0 -> p_at_risk = 1 / 3.0 = 0.333, exit = 0.200 (cleanly above WATCH = 0.14).
    # Missing hurts 2x as much as an alert check; R = 2.0 slashes missed alerts while
    # cutting false alarms vs fixed-delay and halving alert flapping.
    cost_ratio_miss_to_false: float = 2.0

    # Soft heads-up threshold ("check your app, no need to sprint yet").
    # Why: Lower than AT_RISK so travellers notice building risk early without
    # counting as an actionable false alarm.
    watch_threshold: float = 0.14

    # Hysteresis exit ratio as a fraction of the AT_RISK entry threshold.
    # Why: Schmitt-trigger deadband prevents flapping when P(miss) hovers near
    # the threshold under noisy updates (exit threshold = entry * exit_factor).
    hysteresis_exit_factor: float = 0.60

    # Lower exit threshold to return from WATCH back to SAFE.
    watch_exit_factor: float = 0.65

    # Immediate escalation bypasses debounce when P(miss) is overwhelming.
    # Why: Waiting for a second observation when P(miss) >= 0.80 wastes precious
    # lead time with almost zero risk of a false alarm.
    immediate_at_risk_probability: float = 0.80

    # Probability and negative-slack thresholds for declaring BROKEN (lost connection).
    broken_probability_threshold: float = 0.96
    broken_negative_slack_minutes: float = 4.0

    # --- Debounce (Schmitt trigger confirmation) ---
    # Consecutive evaluations >= AT_RISK threshold required to fire AT_RISK.
    # Why: Filters single noisy/glitchy observations while keeping latency ~1-2 min.
    debounce_confirm_count: int = 2

    # --- Latest-useful-alert rule ---
    # Lead time before Leg 1 expected arrival when the traveller must still be
    # able to act (rebook, change carriage, notify pickup, pick earlier alternate).
    # Why: An alert after you have stepped off the train onto a missed platform is useless.
    decision_lead_minutes: float = 8.0

    # Window before `latest_useful_time` where urgency lowers the bar.
    urgency_window_minutes: float = 6.0

    # Minimum P(miss) inside the urgency window to escalate immediately without
    # waiting for full debounce count.
    # Why: Under imperfect confidence, alerting slightly early beats alerting too late.
    urgent_probability_floor: float = 0.22

    # --- Stale-data fallback notice ---
    # After this many minutes with no fresh update on either leg, emit one
    # "live data lost, falling back to the timetable" notice.
    stale_fallback_minutes: float = 8.0

    # --- Next-service safety margin ---
    # Extra buffer required above mean transfer time when listing catchable
    # alternative departures from the transfer station.
    # Why: You do not want to recommend a replacement train the traveller barely misses.
    alternative_safety_margin_min: float = 3.0

    # --- Alert rate-limiting & TTL ---
    # Minimum gap between repeat non-escalation alerts of the same level.
    min_alert_cooldown_minutes: float = 10.0

    # DynamoDB item TTL in days for automatic zero-cost cleanup after trips finish.
    trip_ttl_days: int = 7
    status_ttl_hours: int = 24
    alert_ttl_days: int = 14

    # Transfer time distributions by (profile, pace).
    transfer_profiles: dict[tuple[str, str], TransferDistribution] = field(
        default_factory=_default_transfer_profiles
    )

    @property
    def at_risk_threshold(self) -> float:
        """Bayes-optimal threshold: alert when P(miss) > 1 / (1 + cost_ratio)."""
        if self.cost_ratio_miss_to_false <= 0:
            raise ValueError("cost_ratio_miss_to_false must be positive")
        return 1.0 / (1.0 + self.cost_ratio_miss_to_false)

    @property
    def at_risk_exit_threshold(self) -> float:
        """Lower Schmitt-trigger threshold to leave AT_RISK back to lower state."""
        return self.at_risk_threshold * self.hysteresis_exit_factor

    @property
    def watch_exit_threshold(self) -> float:
        """Lower Schmitt-trigger threshold to leave WATCH back to SAFE."""
        return self.watch_threshold * self.watch_exit_factor

    def get_transfer_distribution(self, profile: str, pace: str) -> TransferDistribution:
        """Look up transfer time mean & SD for a (profile, pace) pair."""
        try:
            return self.transfer_profiles[(profile, pace)]
        except KeyError as exc:
            raise ValueError(
                f"Unknown transfer configuration: profile={profile!r}, pace={pace!r}"
            ) from exc


DEFAULT_CONFIG = EngineConfig()
