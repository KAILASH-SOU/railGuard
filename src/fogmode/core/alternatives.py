"""Next-service alternative finder.

Selects the earliest departures from the transfer station toward the destination
that remain catchable given Leg 1's expected arrival, transfer time, and safety margin.
If no service remains today, explicitly flags `no_service_today=True` and returns
tomorrow's first options.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fogmode.domain.models import AlternativeService, ServiceCandidate, ensure_utc


def select_alternatives(
    candidates: list[ServiceCandidate],
    original_leg2_id: str,
    original_leg2_arrival: datetime,
    leg1_expected_arrival: datetime,
    transfer_mean_min: float,
    safety_margin_min: float,
    max_results: int = 3,
) -> tuple[tuple[AlternativeService, ...], bool]:
    """Return `(alternatives, no_service_today)`.

    A candidate is catchable iff:
      expected_departure >= leg1_expected_arrival + transfer_mean_min + safety_margin_min
    """
    earliest_catchable = ensure_utc(leg1_expected_arrival) + timedelta(
        minutes=transfer_mean_min + safety_margin_min
    )
    orig_arrival = ensure_utc(original_leg2_arrival)
    orig_id = original_leg2_id.strip().upper()

    valid: list[ServiceCandidate] = [
        c
        for c in candidates
        if not c.cancelled
        and c.train_id.strip().upper() != orig_id
        and c.expected_departure >= earliest_catchable
    ]
    valid.sort(key=lambda c: (c.is_next_day, c.expected_departure))

    same_day = [c for c in valid if not c.is_next_day]
    if same_day:
        chosen = same_day[:max_results]
        no_service_today = False
    else:
        next_day = [c for c in valid if c.is_next_day]
        chosen = next_day[:max_results]
        no_service_today = True

    results = tuple(
        AlternativeService(
            train_id=c.train_id.strip().upper(),
            departure_time=c.expected_departure,
            arrival_time=c.expected_arrival,
            platform=c.platform,
            minutes_later_than_plan=round(
                (c.expected_arrival - orig_arrival).total_seconds() / 60.0, 1
            ),
            is_next_day=c.is_next_day,
        )
        for c in chosen
    )
    return results, no_service_today
