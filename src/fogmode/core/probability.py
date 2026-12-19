"""Pure probability math for Fog Mode.

Zero external dependencies: Python's `math.erf` provides full IEEE-754 double
precision (~15 significant digits) for the standard normal CDF.
"""

from __future__ import annotations

import math

from fogmode.config import EngineConfig

_SQRT2 = math.sqrt(2.0)


def normal_cdf(z: float) -> float:
    """Standard normal cumulative distribution function Phi(z) = P(Z <= z).

    Uses math.erf directly so there is no scipy/numpy dependency inside Lambda.
    """
    return 0.5 * (1.0 + math.erf(z / _SQRT2))


def compute_leg_sd(
    base_sd: float,
    stop_rate: float,
    stale_rate: float,
    stops_remaining: int,
    stale_minutes: float,
    max_stale_minutes: float,
    contradiction_extra_sd: float = 0.0,
) -> float:
    """Compute arrival/departure standard deviation (minutes) from independent noise sources.

    Variance decomposition (random-walk intuition):
      Var(leg) = base_sd^2
               + stop_rate^2  * stops_remaining
               + stale_rate^2 * min(stale_minutes, max_stale_minutes)
               + contradiction_extra_sd^2
    Because independent variances add, SD grows with sqrt(time stale).
    """
    clamped_stops = max(0, stops_remaining)
    clamped_stale = min(max(0.0, stale_minutes), max_stale_minutes)
    variance = (
        base_sd**2
        + (stop_rate**2) * clamped_stops
        + (stale_rate**2) * clamped_stale
        + contradiction_extra_sd**2
    )
    return math.sqrt(variance)


def compute_transfer_distribution(
    config: EngineConfig,
    profile: str,
    pace: str,
    platform_announced: bool,
) -> tuple[float, float]:
    """Return (mean_minutes, sd_minutes) for changing platforms.

    If the arriving platform is not yet announced, both mean walking time and
    variance increase because the traveller cannot pre-position near the exit.
    """
    dist = config.get_transfer_distribution(profile, pace)
    if platform_announced:
        return dist.mean_minutes, dist.sd_minutes
    mean = dist.mean_minutes + config.unannounced_platform_extra_mean_min
    variance = dist.sd_minutes**2 + config.unannounced_platform_extra_sd_min**2
    return mean, math.sqrt(variance)


def combine_slack_distribution(
    mean_leg1_arrival_min: float,
    sd_leg1: float,
    mean_transfer_min: float,
    sd_transfer: float,
    mean_leg2_departure_min: float,
    sd_leg2: float,
) -> tuple[float, float]:
    """Combine independent normal components into slack S = D2 - (A1 + T).

    Means subtract/add directly:
      mu_S = mu_D2 - (mu_A1 + mu_T)
    Independent variances always ADD (even when subtracting D2 - A1):
      Var(D2 - A1 - T) = Var(D2) + Var(A1) + Var(T)
      sd_S = sqrt(sd_1^2 + sd_T^2 + sd_2^2)
    """
    mean_slack = mean_leg2_departure_min - (mean_leg1_arrival_min + mean_transfer_min)
    variance_slack = sd_leg1**2 + sd_transfer**2 + sd_leg2**2
    return mean_slack, math.sqrt(variance_slack)


def probability_miss(mean_slack_min: float, sd_slack_min: float) -> float:
    """Probability that the connection is missed: P(S < 0) = Phi(-mu_S / sd_S).

    Handles the degenerate sd == 0 case cleanly so tests and deterministic runs
    never divide by zero.
    """
    if sd_slack_min < 0:
        raise ValueError("sd_slack_min cannot be negative")
    if sd_slack_min == 0.0:
        if mean_slack_min < 0.0:
            return 1.0
        if mean_slack_min > 0.0:
            return 0.0
        return 0.5
    z = -mean_slack_min / sd_slack_min
    p = normal_cdf(z)
    # Guard against tiny floating-point overshoot outside [0, 1].
    return min(1.0, max(0.0, p))


def bayes_alert_threshold(cost_ratio_miss_to_false: float) -> float:
    """Threshold where E[loss of silent miss] == E[loss of false alarm].

    p * C_miss > (1 - p) * C_false   <=>   p > 1 / (1 + C_miss / C_false)
    """
    if cost_ratio_miss_to_false <= 0:
        raise ValueError("cost_ratio_miss_to_false must be positive")
    return 1.0 / (1.0 + cost_ratio_miss_to_false)
