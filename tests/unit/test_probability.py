"""Unit tests verifying exact analytical probability derivations."""

from __future__ import annotations

import math

import pytest

from fogmode.config import DEFAULT_CONFIG
from fogmode.core.probability import (
    bayes_alert_threshold,
    combine_slack_distribution,
    compute_leg_sd,
    compute_transfer_distribution,
    normal_cdf,
    probability_miss,
)


def test_normal_cdf_reference_values() -> None:
    assert normal_cdf(0.0) == pytest.approx(0.5, abs=1e-12)
    assert normal_cdf(1.959963984540054) == pytest.approx(0.975, abs=1e-9)
    assert normal_cdf(-1.959963984540054) == pytest.approx(0.025, abs=1e-9)
    assert normal_cdf(1.0) - normal_cdf(-1.0) == pytest.approx(0.6826894921, abs=1e-9)


def test_variances_add_even_when_subtracting_means() -> None:
    # A1 ~ N(10, 3^2), T ~ N(5, 4^2), D2 ~ N(20, 0^2)
    # mean slack = 20 - (10 + 5) = 5; sd slack = sqrt(9 + 16 + 0) = 5
    mean_s, sd_s = combine_slack_distribution(
        mean_leg1_arrival_min=10.0,
        sd_leg1=3.0,
        mean_transfer_min=5.0,
        sd_transfer=4.0,
        mean_leg2_departure_min=20.0,
        sd_leg2=0.0,
    )
    assert mean_s == pytest.approx(5.0)
    assert sd_s == pytest.approx(5.0)
    # P(S < 0) = Phi(-5 / 5) = Phi(-1) ~ 0.158655
    assert probability_miss(mean_s, sd_s) == pytest.approx(0.15865525, abs=1e-6)


def test_probability_miss_zero_sd_boundary() -> None:
    assert probability_miss(2.0, 0.0) == 0.0
    assert probability_miss(-0.1, 0.0) == 1.0
    assert probability_miss(0.0, 0.0) == 0.5
    with pytest.raises(ValueError):
        probability_miss(1.0, -1.0)


def test_leg_sd_grows_with_stops_and_staleness_and_caps() -> None:
    fresh = compute_leg_sd(0.8, 0.75, 0.85, stops_remaining=0, stale_minutes=0.0, max_stale_minutes=45.0)
    stale_10 = compute_leg_sd(0.8, 0.75, 0.85, stops_remaining=4, stale_minutes=10.0, max_stale_minutes=45.0)
    stale_45 = compute_leg_sd(0.8, 0.75, 0.85, stops_remaining=4, stale_minutes=45.0, max_stale_minutes=45.0)
    stale_90 = compute_leg_sd(0.8, 0.75, 0.85, stops_remaining=4, stale_minutes=90.0, max_stale_minutes=45.0)
    assert fresh == pytest.approx(0.8)
    assert stale_10 > fresh
    assert stale_45 > stale_10
    assert stale_90 == pytest.approx(stale_45)


def test_unannounced_platform_adds_mean_and_variance() -> None:
    m_ann, sd_ann = compute_transfer_distribution(DEFAULT_CONFIG, "different_platform", "normal", True)
    m_un, sd_un = compute_transfer_distribution(DEFAULT_CONFIG, "different_platform", "normal", False)
    assert m_un == pytest.approx(m_ann + DEFAULT_CONFIG.unannounced_platform_extra_mean_min)
    assert sd_un == pytest.approx(
        math.sqrt(sd_ann**2 + DEFAULT_CONFIG.unannounced_platform_extra_sd_min**2)
    )


def test_bayes_threshold_matches_expected_loss_crossover() -> None:
    ratio = 3.0
    t = bayes_alert_threshold(ratio)
    assert t == pytest.approx(0.25)
    # At threshold, p * C_miss == (1 - p) * C_false
    assert t * ratio == pytest.approx((1.0 - t) * 1.0)
    with pytest.raises(ValueError):
        bayes_alert_threshold(0.0)
