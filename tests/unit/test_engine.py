"""Unit tests for the core risk engine policy (hysteresis, debounce, urgency, stale, cancel)."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import BASE_TIME

from fogmode.config import DEFAULT_CONFIG
from fogmode.core.engine import evaluate_trip
from fogmode.domain.models import RiskLevel, RiskState, TrainObservation, Trip


def _obs(
    train_id: str,
    minutes_from_base: float,
    delay: float,
    stops: int = 3,
    announced: bool = True,
    cancelled: bool = False,
) -> TrainObservation:
    return TrainObservation(
        train_id=train_id,
        service_date="2026-12-19",
        observed_at=BASE_TIME + timedelta(minutes=minutes_from_base),
        delay_minutes=delay,
        stops_remaining=stops,
        platform="4",
        platform_announced=announced,
        cancelled=cancelled,
    )


def test_on_time_trip_is_safe_and_silent(sample_trip: Trip) -> None:
    now = BASE_TIME + timedelta(minutes=5)
    res = evaluate_trip(sample_trip, _obs("EX101", 5, 0.0), _obs("BR202", 5, 0.0), [], now)
    assert res.level == RiskLevel.SAFE
    assert res.probability_miss < DEFAULT_CONFIG.watch_threshold
    assert res.should_emit_risk_alert is False
    assert "On track" in res.explanation.summary


def test_debounce_blocks_single_moderate_spike_then_fires_on_second(sample_trip: Trip) -> None:
    # Delay ~6.2 min gives P(miss) above AT_RISK threshold (0.333) but below immediate (0.80).
    t1 = BASE_TIME + timedelta(minutes=5)
    first = evaluate_trip(sample_trip, _obs("EX101", 5, 6.2, stops=2), _obs("BR202", 5, 0.0, stops=2), [], t1)
    assert first.probability_miss >= DEFAULT_CONFIG.at_risk_threshold
    assert first.probability_miss < DEFAULT_CONFIG.immediate_at_risk_probability
    assert first.level == RiskLevel.WATCH  # held back by debounce count = 2

    trip_after_first = Trip(
        trip_id=sample_trip.trip_id,
        service_date=sample_trip.service_date,
        leg1=sample_trip.leg1,
        leg2=sample_trip.leg2,
        transfer_profile=sample_trip.transfer_profile,
        walking_pace=sample_trip.walking_pace,
        email=sample_trip.email,
        created_at=sample_trip.created_at,
        risk_state=first.next_risk_state,
    )
    t2 = BASE_TIME + timedelta(minutes=6)
    second = evaluate_trip(trip_after_first, _obs("EX101", 6, 6.2, stops=2), _obs("BR202", 6, 0.0, stops=2), [], t2)
    assert second.level == RiskLevel.AT_RISK
    assert second.should_emit_risk_alert is True
    assert second.idempotency_key is not None


def test_hysteresis_prevents_flapping_inside_deadband(sample_trip: Trip) -> None:
    # Start already AT_RISK; feed delay giving P(miss) between exit (0.200) and entry (0.333).
    trip = Trip(
        trip_id=sample_trip.trip_id,
        service_date=sample_trip.service_date,
        leg1=sample_trip.leg1,
        leg2=sample_trip.leg2,
        transfer_profile=sample_trip.transfer_profile,
        walking_pace=sample_trip.walking_pace,
        email=sample_trip.email,
        created_at=sample_trip.created_at,
        risk_state=RiskState(level=RiskLevel.AT_RISK, consecutive_above_at_risk=2, last_alert_at=BASE_TIME),
    )
    now = BASE_TIME + timedelta(minutes=8)
    # 5.2 min delay with 1 stop left produces P(miss) ~ 0.25 (inside Schmitt deadband 20.0%..33.3%).
    res = evaluate_trip(trip, _obs("EX101", 8, 5.2, stops=1), _obs("BR202", 8, 0.0, stops=1), [], now)
    assert DEFAULT_CONFIG.at_risk_exit_threshold <= res.probability_miss < DEFAULT_CONFIG.at_risk_threshold
    assert res.level == RiskLevel.AT_RISK
    assert res.should_emit_risk_alert is False


def test_cancellation_immediately_breaks_connection(sample_trip: Trip) -> None:
    now = BASE_TIME + timedelta(minutes=5)
    res = evaluate_trip(sample_trip, _obs("EX101", 5, 0.0, cancelled=True), _obs("BR202", 5, 0.0), [], now)
    assert res.level == RiskLevel.BROKEN
    assert res.probability_miss == 1.0
    assert res.cancelled is True
    assert res.should_emit_risk_alert is True
    assert "cancelled" in res.explanation.summary.lower()


def test_latest_useful_alert_escalates_even_on_first_hit(sample_trip: Trip) -> None:
    # Leg 1 arrives at +30 min; with 5.1 min delay expected arrival = +35.1 min.
    # Latest useful alert = 35.1 - 8 = +27.1 min; urgency starts at +21.1 min.
    now = BASE_TIME + timedelta(minutes=24)
    res = evaluate_trip(sample_trip, _obs("EX101", 24, 5.1, stops=1), _obs("BR202", 24, 0.0, stops=1), [], now)
    assert res.urgency_triggered is True
    assert res.probability_miss >= DEFAULT_CONFIG.urgent_probability_floor
    assert res.level == RiskLevel.AT_RISK
    assert res.should_emit_risk_alert is True


def test_stale_data_emits_one_time_data_lost_notice(sample_trip: Trip) -> None:
    now = BASE_TIME + timedelta(minutes=12)
    stale_obs = _obs("EX101", 0, 1.0, stops=3)
    fresh_leg2 = _obs("BR202", 12, 0.0, stops=2)
    first = evaluate_trip(sample_trip, stale_obs, fresh_leg2, [], now, is_fresh_evaluation=False)
    assert first.stale_fallback_triggered is True
    assert first.should_emit_data_lost_notice is True

    trip_after = Trip(
        trip_id=sample_trip.trip_id,
        service_date=sample_trip.service_date,
        leg1=sample_trip.leg1,
        leg2=sample_trip.leg2,
        transfer_profile=sample_trip.transfer_profile,
        walking_pace=sample_trip.walking_pace,
        email=sample_trip.email,
        created_at=sample_trip.created_at,
        risk_state=first.next_risk_state,
    )
    second = evaluate_trip(trip_after, stale_obs, fresh_leg2, [], now + timedelta(minutes=1), is_fresh_evaluation=False)
    assert second.should_emit_data_lost_notice is False
    assert second.sd_slack_minutes > first.sd_slack_minutes


def test_contradictory_jump_widens_uncertainty(sample_trip: Trip) -> None:
    prev_trip = Trip(
        trip_id=sample_trip.trip_id,
        service_date=sample_trip.service_date,
        leg1=sample_trip.leg1,
        leg2=sample_trip.leg2,
        transfer_profile=sample_trip.transfer_profile,
        walking_pace=sample_trip.walking_pace,
        email=sample_trip.email,
        created_at=sample_trip.created_at,
        risk_state=RiskState(last_leg1_delay_min=0.0),
    )
    now = BASE_TIME + timedelta(minutes=5)
    normal = evaluate_trip(sample_trip, _obs("EX101", 5, 14.0), _obs("BR202", 5, 0.0), [], now)
    jumped = evaluate_trip(prev_trip, _obs("EX101", 5, 14.0), _obs("BR202", 5, 0.0), [], now)
    assert jumped.leg1_sd_minutes > normal.leg1_sd_minutes
