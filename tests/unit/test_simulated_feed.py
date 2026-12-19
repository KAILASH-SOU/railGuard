"""Unit tests for SimulatedFeed determinism and GTFS-RT parser."""

from __future__ import annotations

from datetime import timedelta

from tests.conftest import BASE_TIME

from fogmode.adapters.gtfs_rt_feed import parse_gtfs_rt_entities
from fogmode.adapters.simulated_feed import FogProfile, SimulatedFeed


def test_simulated_feed_is_deterministic_with_same_seed() -> None:
    feed_a = SimulatedFeed(seed=123)
    feed_b = SimulatedFeed(seed=123)
    profile = FogProfile(dropout_prob=0.35, lag_minutes=2.0, reorder_prob=0.25, duplicate_prob=0.2, delay_minutes=6.0)
    feed_a.configure_train("EX101#2026-12-19", profile)
    feed_b.configure_train("EX101#2026-12-19", profile)

    for minute in range(10):
        t = BASE_TIME + timedelta(minutes=minute)
        obs_a = feed_a.fetch_updates({"EX101#2026-12-19"}, t)
        obs_b = feed_b.fetch_updates({"EX101#2026-12-19"}, t)
        assert obs_a == obs_b


def test_simulated_feed_dropout_returns_empty() -> None:
    feed = SimulatedFeed(seed=1)
    feed.configure_train("EX101#2026-12-19", FogProfile(dropout_prob=1.0))
    assert feed.fetch_updates({"EX101#2026-12-19"}, BASE_TIME) == []


def test_gtfs_rt_parser_converts_trip_updates() -> None:
    payload = {
        "header": {"timestamp": int(BASE_TIME.timestamp())},
        "entity": [
            {
                "id": "1",
                "trip_update": {
                    "trip": {"route_id": "EX101", "start_date": "20261219"},
                    "timestamp": int(BASE_TIME.timestamp()),
                    "delay": 420,
                    "stop_time_update": [{"arrival": {"delay": 420}}, {"arrival": {"delay": 420}}],
                },
            }
        ],
    }
    obs = parse_gtfs_rt_entities(payload, {"EX101#2026-12-19"})
    assert len(obs) == 1
    assert obs[0].delay_minutes == 7.0
    assert obs[0].stops_remaining == 2
