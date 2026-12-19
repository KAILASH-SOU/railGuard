"""Property-based invariant tests using Hypothesis."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from fogmode.core.engine import evaluate_trip
from fogmode.domain.models import (
    LegSchedule,
    TrainObservation,
    TransferProfile,
    Trip,
    WalkingPace,
)

BASE = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def _make_trip(gap_minutes: float = 12.0) -> Trip:
    return Trip(
        trip_id="prop-trip",
        service_date="2026-12-19",
        leg1=LegSchedule("EX101", "A", "B", BASE, BASE + timedelta(minutes=30), "4", total_stops=4),
        leg2=LegSchedule("BR202", "B", "C", BASE + timedelta(minutes=30 + gap_minutes), BASE + timedelta(minutes=65 + gap_minutes), "9", total_stops=3),
        transfer_profile=TransferProfile.DIFFERENT_PLATFORM,
        walking_pace=WalkingPace.NORMAL,
        email="p@example.com",
        created_at=BASE,
    )


@settings(max_examples=120)
@given(
    d1=st.floats(min_value=-5.0, max_value=30.0, allow_nan=False, allow_infinity=False),
    delta=st.floats(min_value=0.0, max_value=20.0, allow_nan=False, allow_infinity=False),
    stops=st.integers(min_value=0, max_value=10),
    stale=st.floats(min_value=0.0, max_value=40.0, allow_nan=False, allow_infinity=False),
)
def test_more_leg1_delay_never_lowers_miss_probability(
    d1: float, delta: float, stops: int, stale: float
) -> None:
    trip = _make_trip()
    now = BASE + timedelta(minutes=stale)
    obs_low = TrainObservation("EX101", "2026-12-19", BASE, d1, stops, "4", True)
    obs_high = TrainObservation("EX101", "2026-12-19", BASE, d1 + delta, stops, "4", True)
    leg2 = TrainObservation("BR202", "2026-12-19", now, 0.0, 2, "9", True)

    low_res = evaluate_trip(trip, obs_low, leg2, [], now)
    high_res = evaluate_trip(trip, obs_high, leg2, [], now)
    assert high_res.probability_miss >= low_res.probability_miss - 1e-12
    assert 0.0 <= low_res.probability_miss <= 1.0
    assert 0.0 <= high_res.probability_miss <= 1.0


@settings(max_examples=120)
@given(
    delay=st.floats(min_value=-5.0, max_value=30.0, allow_nan=False, allow_infinity=False),
    stale1=st.floats(min_value=0.0, max_value=40.0, allow_nan=False, allow_infinity=False),
    extra_stale=st.floats(min_value=0.0, max_value=40.0, allow_nan=False, allow_infinity=False),
    stops=st.integers(min_value=0, max_value=10),
)
def test_more_staleness_never_lowers_uncertainty(
    delay: float, stale1: float, extra_stale: float, stops: int
) -> None:
    trip = _make_trip()
    obs1 = TrainObservation("EX101", "2026-12-19", BASE, delay, stops, "4", True)
    obs2 = TrainObservation("BR202", "2026-12-19", BASE, 0.0, 2, "9", True)

    res_early = evaluate_trip(trip, obs1, obs2, [], BASE + timedelta(minutes=stale1))
    res_late = evaluate_trip(trip, obs1, obs2, [], BASE + timedelta(minutes=stale1 + extra_stale))
    assert res_late.sd_slack_minutes >= res_early.sd_slack_minutes - 1e-9
    assert res_late.leg1_sd_minutes >= res_early.leg1_sd_minutes - 1e-9


@settings(max_examples=80)
@given(
    delay1=st.floats(min_value=0.0, max_value=25.0, allow_nan=False, allow_infinity=False),
    delay2=st.floats(min_value=0.0, max_value=15.0, allow_nan=False, allow_infinity=False),
    stale=st.floats(min_value=0.0, max_value=20.0, allow_nan=False, allow_infinity=False),
)
def test_evaluation_is_strictly_deterministic(delay1: float, delay2: float, stale: float) -> None:
    trip = _make_trip()
    now = BASE + timedelta(minutes=stale)
    obs1 = TrainObservation("EX101", "2026-12-19", BASE, delay1, 3, "4", False)
    obs2 = TrainObservation("BR202", "2026-12-19", BASE, delay2, 2, "9", True)

    first = evaluate_trip(trip, obs1, obs2, [], now)
    second = evaluate_trip(trip, obs1, obs2, [], now)
    assert first == second
