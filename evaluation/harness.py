"""Evaluation harness comparing Fog Mode against two naive alert baselines.

Simulates thousands of two-leg trips under realistic "fog":
- Random scheduled transfer buffer, transfer profile, and walking pace.
- Random-walk arrival/departure delay drift across remaining stops.
- Random feed dropouts, observation lag, and occasional single-tick sensor glitches.
- Random unannounced platforms (extra mean + variance on transfer).
- Random cancellations (~4% of trips).

Metrics reported per policy:
- False-Alarm Rate (FAR): P(alerted | connection actually made)
- Missed-Alert Rate (MAR): P(never alerted before arrival | connection actually missed)
- Median Lead Time (min): median minutes before actual Leg 1 arrival when first alert fired
  (among true positives)
- Flapping Rate: fraction of trips with >= 2 distinct alert transitions back/forth
- Expected Cost per Trip: weighted loss using `cost_ratio_miss_to_false`
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fogmode.config import DEFAULT_CONFIG, EngineConfig
from fogmode.core.engine import evaluate_trip
from fogmode.domain.models import (
    LegSchedule,
    RiskLevel,
    TrainObservation,
    TransferProfile,
    Trip,
    WalkingPace,
)

BASE_TIME = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)
HORIZON_MINUTES = 30


@dataclass(frozen=True, slots=True)
class PolicyMetrics:
    name: str
    trips: int
    actual_misses: int
    actual_made: int
    false_alarm_rate: float
    missed_alert_rate: float
    median_lead_time_min: float
    avg_alerts_per_trip: float
    flapping_rate: float
    expected_cost_per_trip: float


@dataclass(frozen=True, slots=True)
class SimulatedOutcome:
    trip: Trip
    actual_missed: bool
    actual_leg1_arrival_min: float
    ticks: list[tuple[int, TrainObservation | None, TrainObservation | None]]


def _percentile_median(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2 == 1:
        return s[mid]
    return 0.5 * (s[mid - 1] + s[mid])


def generate_scenarios(
    num_trips: int = 4000,
    seed: int = 2026,
    config: EngineConfig = DEFAULT_CONFIG,
) -> list[SimulatedOutcome]:
    """Generate deterministic synthetic journeys with injected feed fog and ground truth."""
    rng = random.Random(seed)
    profiles = list(TransferProfile)
    paces = list(WalkingPace)
    scenarios: list[SimulatedOutcome] = []

    for i in range(num_trips):
        profile = rng.choice(profiles)
        pace = rng.choice(paces)
        t_dist = config.get_transfer_distribution(profile.value, pace.value)

        # Realistic tight-to-moderate scheduled gap around the mean transfer time.
        gap_min = round(t_dist.mean_minutes + rng.uniform(1.0, 12.0), 1)
        leg1_dur = 30.0
        leg1_cancelled = rng.random() < 0.03
        leg2_cancelled = (not leg1_cancelled) and (rng.random() < 0.01)
        platform_announced = rng.random() < 0.65
        dropout_prob = rng.uniform(0.05, 0.55)
        lag_min = rng.uniform(0.0, 3.0)

        trip = Trip(
            trip_id=f"eval-{i}",
            service_date="2026-12-19",
            leg1=LegSchedule(
                train_id=f"L1-{i}",
                origin="Westgate",
                destination="Central",
                scheduled_departure=BASE_TIME,
                scheduled_arrival=BASE_TIME + timedelta(minutes=leg1_dur),
                scheduled_platform="4" if platform_announced else None,
                total_stops=5,
            ),
            leg2=LegSchedule(
                train_id=f"L2-{i}",
                origin="Central",
                destination="Homeford",
                scheduled_departure=BASE_TIME + timedelta(minutes=leg1_dur + gap_min),
                scheduled_arrival=BASE_TIME + timedelta(minutes=leg1_dur + gap_min + 35.0),
                scheduled_platform="9",
                total_stops=3,
            ),
            transfer_profile=profile,
            walking_pace=pace,
            email="eval@example.com",
            created_at=BASE_TIME,
        )

        # Simulate true underlying random-walk delay paths minute by minute (t=0..30).
        true_d1 = max(0.0, rng.gauss(2.2, 2.8))
        true_d2 = max(0.0, rng.gauss(0.8, 1.3))
        if rng.random() < 0.25:
            # Incident regime: a growing disruption on Leg 1.
            incident_start = rng.randint(2, 18)
            incident_boost = rng.uniform(4.0, 14.0)
        else:
            incident_start = 999
            incident_boost = 0.0

        d1_path: list[float] = []
        d2_path: list[float] = []
        for t in range(HORIZON_MINUTES + 1):
            if t == incident_start:
                true_d1 += incident_boost
            true_d1 = max(-1.0, true_d1 + rng.gauss(0.05, 0.55))
            true_d2 = max(-0.5, true_d2 + rng.gauss(0.0, 0.30))
            d1_path.append(true_d1)
            d2_path.append(true_d2)

        actual_leg1_delay = d1_path[-1] + rng.gauss(0.0, 0.7)
        actual_leg2_delay = d2_path[-1] + rng.gauss(0.0, 0.5)
        actual_transfer_mean = t_dist.mean_minutes + (
            0.0 if platform_announced else config.unannounced_platform_extra_mean_min
        )
        actual_transfer_sd = math.sqrt(
            t_dist.sd_minutes**2
            + (0.0 if platform_announced else config.unannounced_platform_extra_sd_min**2)
        )
        actual_transfer = max(0.5, rng.gauss(actual_transfer_mean, actual_transfer_sd))
        actual_slack = (gap_min + actual_leg2_delay) - (actual_leg1_delay + actual_transfer)
        actual_missed = leg1_cancelled or leg2_cancelled or (actual_slack < 0.0)
        actual_leg1_arrival_min = leg1_dur + max(-1.0, actual_leg1_delay)

        # Build patchy observed feed with dropouts, lag, and occasional single-tick glitches.
        ticks: list[tuple[int, TrainObservation | None, TrainObservation | None]] = []
        last_obs1: TrainObservation | None = None
        last_obs2: TrainObservation | None = None

        for t in range(HORIZON_MINUTES + 1):
            stops1 = max(0, round(5 * (1.0 - t / HORIZON_MINUTES)))
            stops2 = max(0, round(3 * (1.0 - t / HORIZON_MINUTES)))

            if t == 0 or rng.random() >= dropout_prob:
                obs_t = max(0.0, t - lag_min)
                idx = min(HORIZON_MINUTES, round(obs_t))
                glitch = rng.uniform(5.0, 9.0) if rng.random() < 0.04 else 0.0
                # Platform becomes known closer to arrival for some initially unannounced trains.
                announced_now = platform_announced or (t >= 24 and rng.random() < 0.5)
                last_obs1 = TrainObservation(
                    train_id=trip.leg1.train_id,
                    service_date=trip.service_date,
                    observed_at=BASE_TIME + timedelta(minutes=obs_t),
                    delay_minutes=round(d1_path[idx] + glitch, 2),
                    stops_remaining=stops1,
                    platform="4" if announced_now else None,
                    platform_announced=announced_now,
                    cancelled=leg1_cancelled and t >= 6,
                )

            if t == 0 or rng.random() >= dropout_prob * 0.7:
                obs_t = max(0.0, t - lag_min * 0.5)
                idx = min(HORIZON_MINUTES, round(obs_t))
                last_obs2 = TrainObservation(
                    train_id=trip.leg2.train_id,
                    service_date=trip.service_date,
                    observed_at=BASE_TIME + timedelta(minutes=obs_t),
                    delay_minutes=round(d2_path[idx], 2),
                    stops_remaining=stops2,
                    platform="9",
                    platform_announced=True,
                    cancelled=leg2_cancelled and t >= 8,
                )

            ticks.append((t, last_obs1, last_obs2))

        scenarios.append(
            SimulatedOutcome(
                trip=trip,
                actual_missed=actual_missed,
                actual_leg1_arrival_min=actual_leg1_arrival_min,
                ticks=ticks,
            )
        )
    return scenarios


def _summarize(
    name: str,
    scenarios: list[SimulatedOutcome],
    alerted_flags: list[bool],
    first_alert_times: list[float | None],
    alert_counts: list[int],
    flap_flags: list[bool],
    cost_ratio: float,
) -> PolicyMetrics:
    total = len(scenarios)
    actual_misses = sum(1 for s in scenarios if s.actual_missed)
    actual_made = total - actual_misses

    false_alarms = sum(1 for s, a in zip(scenarios, alerted_flags, strict=True) if (not s.actual_missed) and a)
    missed_alerts = sum(1 for s, a in zip(scenarios, alerted_flags, strict=True) if s.actual_missed and (not a))

    lead_times = [
        s.actual_leg1_arrival_min - ft
        for s, a, ft in zip(scenarios, alerted_flags, first_alert_times, strict=True)
        if s.actual_missed and a and ft is not None
    ]

    far = false_alarms / actual_made if actual_made else 0.0
    mar = missed_alerts / actual_misses if actual_misses else 0.0
    expected_cost = (missed_alerts * cost_ratio + false_alarms * 1.0) / total if total else 0.0

    return PolicyMetrics(
        name=name,
        trips=total,
        actual_misses=actual_misses,
        actual_made=actual_made,
        false_alarm_rate=round(far, 4),
        missed_alert_rate=round(mar, 4),
        median_lead_time_min=round(_percentile_median(lead_times), 2),
        avg_alerts_per_trip=round(sum(alert_counts) / total, 3),
        flapping_rate=round(sum(1 for f in flap_flags if f) / total, 4),
        expected_cost_per_trip=round(expected_cost, 4),
    )


def eval_fog_mode(scenarios: list[SimulatedOutcome], config: EngineConfig) -> PolicyMetrics:
    alerted: list[bool] = []
    first_t: list[float | None] = []
    counts: list[int] = []
    flaps: list[bool] = []

    for sc in scenarios:
        trip = sc.trip
        was_alerted = False
        first_time: float | None = None
        emits = 0
        in_action_alert = False
        action_entries = 0
        prev_obs1_time: datetime | None = None

        for t, obs1, obs2 in sc.ticks:
            now = BASE_TIME + timedelta(minutes=t)
            is_fresh = obs1 is not None and obs1.observed_at != prev_obs1_time
            if obs1 is not None:
                prev_obs1_time = obs1.observed_at
            assessment = evaluate_trip(trip, obs1, obs2, [], now, config, is_fresh_evaluation=is_fresh)
            trip = Trip(
                trip_id=trip.trip_id,
                service_date=trip.service_date,
                leg1=trip.leg1,
                leg2=trip.leg2,
                transfer_profile=trip.transfer_profile,
                walking_pace=trip.walking_pace,
                email=trip.email,
                created_at=trip.created_at,
                risk_state=assessment.next_risk_state,
            )
            currently_actionable = assessment.level in (RiskLevel.AT_RISK, RiskLevel.BROKEN)
            if currently_actionable:
                if not was_alerted:
                    was_alerted = True
                    first_time = float(t)
                if not in_action_alert:
                    in_action_alert = True
                    action_entries += 1
                if assessment.should_emit_risk_alert:
                    emits += 1
            else:
                in_action_alert = False

        alerted.append(was_alerted)
        first_t.append(first_time)
        counts.append(emits)
        # True flapping = leaving AT_RISK/BROKEN and re-entering it again later.
        flaps.append(action_entries >= 2)

    return _summarize(
        name="Fog Mode (uncertainty + Schmitt + urgency)",
        scenarios=scenarios,
        alerted_flags=alerted,
        first_alert_times=first_t,
        alert_counts=counts,
        flap_flags=flaps,
        cost_ratio=config.cost_ratio_miss_to_false,
    )


def eval_naive_fixed_delay(
    scenarios: list[SimulatedOutcome],
    delay_threshold_min: float = 5.0,
    cost_ratio: float = DEFAULT_CONFIG.cost_ratio_miss_to_false,
) -> PolicyMetrics:
    alerted: list[bool] = []
    first_t: list[float | None] = []
    counts: list[int] = []
    flaps: list[bool] = []

    for sc in scenarios:
        in_alert = False
        was_alerted = False
        first_time: float | None = None
        emits = 0
        for t, obs1, obs2 in sc.ticks:
            cancelled = (obs1 is not None and obs1.cancelled) or (obs2 is not None and obs2.cancelled)
            cond = cancelled or (obs1 is not None and obs1.delay_minutes > delay_threshold_min)
            if cond and not in_alert:
                in_alert = True
                emits += 1
                if not was_alerted:
                    was_alerted = True
                    first_time = float(t)
            elif not cond and in_alert:
                in_alert = False
        alerted.append(was_alerted)
        first_t.append(first_time)
        counts.append(emits)
        flaps.append(emits >= 2)

    return _summarize(
        name=f"Baseline 1: Fixed delay > {delay_threshold_min:.0f} min",
        scenarios=scenarios,
        alerted_flags=alerted,
        first_alert_times=first_t,
        alert_counts=counts,
        flap_flags=flaps,
        cost_ratio=cost_ratio,
    )


def eval_naive_impossible(
    scenarios: list[SimulatedOutcome],
    config: EngineConfig = DEFAULT_CONFIG,
) -> PolicyMetrics:
    alerted: list[bool] = []
    first_t: list[float | None] = []
    counts: list[int] = []
    flaps: list[bool] = []

    for sc in scenarios:
        t_dist = config.get_transfer_distribution(
            sc.trip.transfer_profile.value, sc.trip.walking_pace.value
        )
        gap_min = (sc.trip.leg2.scheduled_departure - sc.trip.leg1.scheduled_arrival).total_seconds() / 60.0
        in_alert = False
        was_alerted = False
        first_time: float | None = None
        emits = 0
        for t, obs1, obs2 in sc.ticks:
            cancelled = (obs1 is not None and obs1.cancelled) or (obs2 is not None and obs2.cancelled)
            d1 = obs1.delay_minutes if obs1 is not None else 0.0
            d2 = obs2.delay_minutes if obs2 is not None else 0.0
            expected_slack = (gap_min + d2) - (d1 + t_dist.mean_minutes)
            cond = cancelled or expected_slack <= 0.0
            if cond and not in_alert:
                in_alert = True
                emits += 1
                if not was_alerted:
                    was_alerted = True
                    first_time = float(t)
            elif not cond and in_alert:
                in_alert = False
        alerted.append(was_alerted)
        first_t.append(first_time)
        counts.append(emits)
        flaps.append(emits >= 2)

    return _summarize(
        name="Baseline 2: Only when already impossible",
        scenarios=scenarios,
        alerted_flags=alerted,
        first_alert_times=first_t,
        alert_counts=counts,
        flap_flags=flaps,
        cost_ratio=config.cost_ratio_miss_to_false,
    )


def run_benchmark(
    num_trips: int = 4000,
    seed: int = 2026,
    config: EngineConfig = DEFAULT_CONFIG,
    output_path: Path | None = None,
) -> dict[str, Any]:
    scenarios = generate_scenarios(num_trips=num_trips, seed=seed, config=config)
    results = [
        eval_fog_mode(scenarios, config),
        eval_naive_fixed_delay(scenarios, delay_threshold_min=5.0, cost_ratio=config.cost_ratio_miss_to_false),
        eval_naive_impossible(scenarios, config=config),
    ]
    payload: dict[str, Any] = {
        "seed": seed,
        "num_trips": num_trips,
        "config": {
            "cost_ratio_miss_to_false": config.cost_ratio_miss_to_false,
            "at_risk_threshold": round(config.at_risk_threshold, 4),
            "at_risk_exit_threshold": round(config.at_risk_exit_threshold, 4),
            "watch_threshold": config.watch_threshold,
            "debounce_confirm_count": config.debounce_confirm_count,
            "decision_lead_minutes": config.decision_lead_minutes,
            "urgency_window_minutes": config.urgency_window_minutes,
            "urgent_probability_floor": config.urgent_probability_floor,
        },
        "policies": [asdict(r) for r in results],
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    out = Path(__file__).resolve().parent / "results.json"
    payload = run_benchmark(num_trips=4000, seed=2026, config=DEFAULT_CONFIG, output_path=out)
    print(f"Simulated {payload['num_trips']} trips (seed={payload['seed']})")
    print(
        f"{'Policy':<44} {'FAR':>7} {'MAR':>7} {'Lead(m)':>8} {'Flap':>7} {'Cost/Trip':>10}"
    )
    print("-" * 89)
    for p in payload["policies"]:
        print(
            f"{p['name']:<44} "
            f"{p['false_alarm_rate']*100:>6.1f}% "
            f"{p['missed_alert_rate']*100:>6.1f}% "
            f"{p['median_lead_time_min']:>8.1f} "
            f"{p['flapping_rate']*100:>6.1f}% "
            f"{p['expected_cost_per_trip']:>10.4f}"
        )


if __name__ == "__main__":
    main()
