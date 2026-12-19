"""Shared fixtures for Fog Mode unit, property, AWS, and E2E tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from fogmode.domain.models import (
    LegSchedule,
    TransferProfile,
    Trip,
    WalkingPace,
)

BASE_TIME = datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


@pytest.fixture
def sample_trip() -> Trip:
    """Two-leg commuter trip with a 12-minute scheduled transfer at Central."""
    return Trip(
        trip_id="trip-demo-1",
        service_date="2026-12-19",
        leg1=LegSchedule(
            train_id="EX101",
            origin="Westgate",
            destination="Central",
            scheduled_departure=BASE_TIME,
            scheduled_arrival=BASE_TIME + timedelta(minutes=30),
            scheduled_platform="4",
            total_stops=4,
        ),
        leg2=LegSchedule(
            train_id="BR202",
            origin="Central",
            destination="Homeford",
            scheduled_departure=BASE_TIME + timedelta(minutes=42),
            scheduled_arrival=BASE_TIME + timedelta(minutes=75),
            scheduled_platform="9",
            total_stops=3,
        ),
        transfer_profile=TransferProfile.DIFFERENT_PLATFORM,
        walking_pace=WalkingPace.NORMAL,
        email="traveller@example.com",
        created_at=BASE_TIME,
    )
