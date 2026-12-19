"""Unit tests for next-service alternative selection and tomorrow fallback."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import BASE_TIME

from fogmode.core.alternatives import select_alternatives
from fogmode.domain.models import ServiceCandidate


def test_selects_earliest_catchable_services_and_skips_too_tight() -> None:
    leg1_arr = BASE_TIME + timedelta(minutes=40)
    orig_arr = BASE_TIME + timedelta(minutes=75)
    candidates = [
        ServiceCandidate("BR202", "Central", "Homeford", BASE_TIME + timedelta(minutes=42), orig_arr, "9"),
        ServiceCandidate("TOO-SOON", "Central", "Homeford", BASE_TIME + timedelta(minutes=45), BASE_TIME + timedelta(minutes=80), "3"),
        ServiceCandidate("CANCELED-1", "Central", "Homeford", BASE_TIME + timedelta(minutes=55), BASE_TIME + timedelta(minutes=90), "2", cancelled=True),
        ServiceCandidate("GOOD-1", "Central", "Homeford", BASE_TIME + timedelta(minutes=52), BASE_TIME + timedelta(minutes=88), "5"),
        ServiceCandidate("GOOD-2", "Central", "Homeford", BASE_TIME + timedelta(minutes=70), BASE_TIME + timedelta(minutes=106), "1"),
    ]
    alts, no_service_today = select_alternatives(
        candidates=candidates,
        original_leg2_id="BR202",
        original_leg2_arrival=orig_arr,
        leg1_expected_arrival=leg1_arr,
        transfer_mean_min=5.5,
        safety_margin_min=3.0,
    )
    assert no_service_today is False
    assert [a.train_id for a in alts] == ["GOOD-1", "GOOD-2"]
    assert alts[0].minutes_later_than_plan == 13.0
    assert alts[0].platform == "5"


def test_falls_back_to_tomorrow_when_none_remain_today() -> None:
    leg1_arr = BASE_TIME + timedelta(hours=5)
    orig_arr = BASE_TIME + timedelta(hours=5, minutes=40)
    candidates = [
        ServiceCandidate("TOMORROW-1", "Central", "Homeford", BASE_TIME + timedelta(hours=11), BASE_TIME + timedelta(hours=11, minutes=35), "1", is_next_day=True),
        ServiceCandidate("TOMORROW-2", "Central", "Homeford", BASE_TIME + timedelta(hours=12), BASE_TIME + timedelta(hours=12, minutes=35), "2", is_next_day=True),
    ]
    alts, no_service_today = select_alternatives(
        candidates=candidates,
        original_leg2_id="BR202",
        original_leg2_arrival=orig_arr,
        leg1_expected_arrival=leg1_arr,
        transfer_mean_min=5.5,
        safety_margin_min=3.0,
    )
    assert no_service_today is True
    assert [a.train_id for a in alts] == ["TOMORROW-1", "TOMORROW-2"]
    assert all(a.is_next_day for a in alts)
