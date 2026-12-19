"""Core uncertainty-aware risk engine and Schmitt-trigger alert policy.

Pure Python with zero AWS imports. Every tunable comes from `EngineConfig`.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fogmode.config import DEFAULT_CONFIG, EngineConfig
from fogmode.core.alternatives import select_alternatives
from fogmode.core.probability import (
    combine_slack_distribution,
    compute_leg_sd,
    compute_transfer_distribution,
    probability_miss,
)
from fogmode.domain.models import (
    AlternativeService,
    RiskAssessment,
    RiskExplanation,
    RiskLevel,
    RiskState,
    ServiceCandidate,
    TrainObservation,
    Trip,
    ensure_utc,
)

_LEVEL_RANK: dict[RiskLevel, int] = {
    RiskLevel.SAFE: 0,
    RiskLevel.WATCH: 1,
    RiskLevel.AT_RISK: 2,
    RiskLevel.BROKEN: 3,
}


def _stale_minutes(obs: TrainObservation | None, trip_created: datetime, now: datetime) -> float:
    reference = obs.observed_at if obs is not None else trip_created
    return max(0.0, (now - reference).total_seconds() / 60.0)


def _contradiction_penalty(
    current_delay: float,
    previous_delay: float | None,
    cancelled: bool,
    config: EngineConfig,
) -> float:
    """Widen SD temporarily when a fresh report jumps sharply without cancellation."""
    if cancelled or previous_delay is None:
        return 0.0
    if abs(current_delay - previous_delay) >= config.contradiction_jump_minutes:
        return config.contradiction_extra_sd_min
    return 0.0


def _build_explanation(
    level: RiskLevel,
    p_miss: float,
    mean_slack: float,
    sd_slack: float,
    transfer_mean: float,
    transfer_sd: float,
    leg1_delay: float,
    leg2_delay: float,
    leg1_stale: float,
    leg2_stale: float,
    leg1_platform_announced: bool,
    leg1_cancelled: bool,
    leg2_cancelled: bool,
    urgency_triggered: bool,
    stale_fallback_triggered: bool,
    threshold: float,
    config: EngineConfig,
) -> RiskExplanation:
    if leg1_cancelled or leg2_cancelled:
        which = "Leg 1 and Leg 2" if (leg1_cancelled and leg2_cancelled) else (
            "Leg 1" if leg1_cancelled else "Leg 2"
        )
        summary = f"Connection broken: {which} is cancelled."
        what_would_change = "Only a replacement train or rescheduled service can recover this trip."
    elif level == RiskLevel.BROKEN:
        summary = (
            f"Connection effectively lost ({p_miss * 100:.0f}% miss chance, "
            f"{mean_slack:.1f} min expected slack)."
        )
        what_would_change = (
            f"Leg 1 recovering more than {abs(mean_slack) + transfer_sd:.1f} min "
            "or Leg 2 being held/delayed further."
        )
    elif level == RiskLevel.AT_RISK:
        urgency_note = " (latest useful alert window reached)" if urgency_triggered else ""
        summary = (
            f"Connection at risk{urgency_note}: {p_miss * 100:.0f}% chance of missing "
            f"(threshold {threshold * 100:.0f}%)."
        )
        exit_pct = config.at_risk_exit_threshold * 100
        what_would_change = (
            f"Fresh data showing miss risk falling below {exit_pct:.0f}% "
            "(e.g., Leg 1 recovering delay, Leg 2 delayed, or arrival platform confirmed)."
        )
    elif level == RiskLevel.WATCH:
        summary = (
            f"Early heads-up: {p_miss * 100:.0f}% miss chance — worth keeping an eye on."
        )
        what_would_change = (
            f"Crossing {threshold * 100:.0f}% for {config.debounce_confirm_count} checks "
            f"escalates to AT_RISK; dropping below {config.watch_exit_threshold * 100:.0f}% returns to SAFE."
        )
    else:
        summary = f"On track: only {p_miss * 100:.0f}% chance of missing your connection."
        what_would_change = (
            f"Risk rising above {config.watch_threshold * 100:.0f}% triggers WATCH, "
            f"or above {threshold * 100:.0f}% escalates to AT_RISK."
        )

    plat_note = "platform confirmed" if leg1_platform_announced else "platform unannounced (+spread)"
    numbers = (
        f"Leg 1 delay {leg1_delay:+.1f} min | Leg 2 delay {leg2_delay:+.1f} min | "
        f"Transfer {transfer_mean:.1f} ± {transfer_sd:.1f} min ({plat_note}) | "
        f"Slack {mean_slack:+.1f} ± {sd_slack:.1f} min | P(miss) = {p_miss * 100:.1f}%"
    )
    stale_note = " — live data lost, using timetable with growing uncertainty" if stale_fallback_triggered else ""
    freshness = (
        f"Leg 1 last update {leg1_stale:.1f} min ago; "
        f"Leg 2 last update {leg2_stale:.1f} min ago{stale_note}."
    )
    return RiskExplanation(
        summary=summary,
        numbers=numbers,
        freshness=freshness,
        what_would_change=what_would_change,
    )


def _decide_next_level(
    prev: RiskState,
    p_miss: float,
    mean_slack: float,
    cancelled: bool,
    urgency_triggered: bool,
    is_fresh_evaluation: bool,
    config: EngineConfig,
) -> tuple[RiskLevel, int, int]:
    """Apply Schmitt-trigger hysteresis + debounce + cancellation/urgency short-circuits.

    Returns `(next_level, next_consecutive_at_risk, next_consecutive_watch)`.
    """
    at_risk_entry = config.at_risk_threshold
    at_risk_exit = config.at_risk_exit_threshold
    watch_entry = config.watch_threshold
    watch_exit = config.watch_exit_threshold

    if cancelled:
        return RiskLevel.BROKEN, max(prev.consecutive_above_at_risk, config.debounce_confirm_count), 0

    if p_miss >= config.broken_probability_threshold or mean_slack <= -config.broken_negative_slack_minutes:
        return RiskLevel.BROKEN, max(prev.consecutive_above_at_risk, config.debounce_confirm_count), 0

    # Update consecutive confirmation counter on fresh evaluations (or inside the urgency
    # window so stale-feed trips still escalate when the latest useful moment arrives).
    if p_miss >= at_risk_entry:
        consec_at_risk = prev.consecutive_above_at_risk + (
            1 if (is_fresh_evaluation or urgency_triggered) else 0
        )
    else:
        consec_at_risk = 0

    consec_watch = prev.consecutive_above_watch + 1 if p_miss >= watch_entry else 0

    # Immediate escalation bypasses debounce if probability is overwhelming or we are
    # inside the latest-useful-alert urgency window.
    immediate_at_risk = p_miss >= config.immediate_at_risk_probability
    urgent_at_risk = urgency_triggered and p_miss >= config.urgent_probability_floor

    if prev.level == RiskLevel.BROKEN:
        if p_miss >= at_risk_exit:
            return RiskLevel.AT_RISK if p_miss < config.broken_probability_threshold else RiskLevel.BROKEN, consec_at_risk, consec_watch
        return (RiskLevel.WATCH if p_miss >= watch_exit else RiskLevel.SAFE), 0, consec_watch

    if prev.level == RiskLevel.AT_RISK:
        # Hysteresis: stay AT_RISK until P(miss) falls strictly below the LOWER threshold.
        if p_miss >= at_risk_exit:
            return RiskLevel.AT_RISK, consec_at_risk, consec_watch
        if p_miss >= watch_exit:
            return RiskLevel.WATCH, 0, consec_watch
        return RiskLevel.SAFE, 0, 0

    # Currently SAFE or WATCH: check escalation to AT_RISK.
    if immediate_at_risk or urgent_at_risk or consec_at_risk >= config.debounce_confirm_count:
        return RiskLevel.AT_RISK, consec_at_risk, consec_watch

    if prev.level == RiskLevel.WATCH:
        if p_miss < watch_exit:
            return RiskLevel.SAFE, consec_at_risk, 0
        return RiskLevel.WATCH, consec_at_risk, consec_watch

    # Currently SAFE: enter WATCH softly once above watch_entry.
    if p_miss >= watch_entry:
        return RiskLevel.WATCH, consec_at_risk, consec_watch
    return RiskLevel.SAFE, 0, 0


def _cooldown_allows_emit(
    prev: RiskState,
    new_level: RiskLevel,
    now: datetime,
    config: EngineConfig,
) -> bool:
    """Allow immediate escalations; rate-limit same-level or noisy repeat alerts."""
    if new_level == prev.level:
        return False
    if new_level == RiskLevel.SAFE:
        return False
    if _LEVEL_RANK[new_level] > _LEVEL_RANK[prev.level]:
        # Always notify immediately when risk worsens (SAFE->WATCH->AT_RISK->BROKEN).
        return True
    if prev.last_alert_at is None:
        return True
    elapsed_min = (now - prev.last_alert_at).total_seconds() / 60.0
    return elapsed_min >= config.min_alert_cooldown_minutes


def evaluate_trip(
    trip: Trip,
    leg1_obs: TrainObservation | None,
    leg2_obs: TrainObservation | None,
    candidates: list[ServiceCandidate],
    now: datetime,
    config: EngineConfig = DEFAULT_CONFIG,
    is_fresh_evaluation: bool = True,
) -> RiskAssessment:
    """Evaluate missed-connection risk for a single trip at `now`.

    Deterministic pure function: identical inputs always produce identical outputs.
    """
    eval_time = ensure_utc(now)
    prev = trip.risk_state

    leg1_delay = leg1_obs.delay_minutes if leg1_obs is not None else 0.0
    leg2_delay = leg2_obs.delay_minutes if leg2_obs is not None else 0.0
    leg1_stops = leg1_obs.stops_remaining if leg1_obs is not None else trip.leg1.total_stops
    leg2_stops = leg2_obs.stops_remaining if leg2_obs is not None else trip.leg2.total_stops
    leg1_cancelled = leg1_obs.cancelled if leg1_obs is not None else False
    leg2_cancelled = leg2_obs.cancelled if leg2_obs is not None else False
    cancelled = leg1_cancelled or leg2_cancelled
    leg1_plat_announced = (
        leg1_obs.platform_announced
        if leg1_obs is not None
        else (trip.leg1.scheduled_platform is not None)
    )

    leg1_stale = _stale_minutes(leg1_obs, trip.created_at, eval_time)
    leg2_stale = _stale_minutes(leg2_obs, trip.created_at, eval_time)

    # Detect contradictory jumps against previously recorded observation delay.
    leg1_contra = _contradiction_penalty(leg1_delay, prev.last_leg1_delay_min, leg1_cancelled, config)
    leg2_contra = _contradiction_penalty(leg2_delay, prev.last_leg2_delay_min, leg2_cancelled, config)

    # Standard deviations grow with remaining stops and time since last update.
    leg1_sd = compute_leg_sd(
        base_sd=config.base_arrival_sd_min,
        stop_rate=config.stop_sd_per_sqrt_stop_leg1,
        stale_rate=config.stale_sd_per_sqrt_min_leg1,
        stops_remaining=leg1_stops,
        stale_minutes=leg1_stale,
        max_stale_minutes=config.max_stale_minutes_for_growth,
        contradiction_extra_sd=leg1_contra,
    )
    leg2_sd = compute_leg_sd(
        base_sd=config.base_departure_sd_min,
        stop_rate=config.stop_sd_per_sqrt_stop_leg2,
        stale_rate=config.stale_sd_per_sqrt_min_leg2,
        stops_remaining=leg2_stops,
        stale_minutes=leg2_stale,
        max_stale_minutes=config.max_stale_minutes_for_growth,
        contradiction_extra_sd=leg2_contra,
    )
    transfer_mean, transfer_sd = compute_transfer_distribution(
        config=config,
        profile=trip.transfer_profile.value,
        pace=trip.walking_pace.value,
        platform_announced=leg1_plat_announced,
    )

    # Express expected arrival/departure relative to scheduled Leg 1 arrival so numbers stay small.
    leg1_expected_arrival = trip.leg1.scheduled_arrival + timedelta(minutes=leg1_delay)
    leg2_expected_departure = trip.leg2.scheduled_departure + timedelta(minutes=leg2_delay)
    scheduled_transfer_gap_min = (
        trip.leg2.scheduled_departure - trip.leg1.scheduled_arrival
    ).total_seconds() / 60.0

    mean_slack, sd_slack = combine_slack_distribution(
        mean_leg1_arrival_min=leg1_delay,
        sd_leg1=leg1_sd,
        mean_transfer_min=transfer_mean,
        sd_transfer=transfer_sd,
        mean_leg2_departure_min=scheduled_transfer_gap_min + leg2_delay,
        sd_leg2=leg2_sd,
    )

    p_miss = 1.0 if cancelled else probability_miss(mean_slack, sd_slack)

    # Latest-useful-alert rule: last moment traveller can still change plans before arriving.
    latest_useful_alert_at = leg1_expected_arrival - timedelta(minutes=config.decision_lead_minutes)
    urgency_start = latest_useful_alert_at - timedelta(minutes=config.urgency_window_minutes)
    urgency_triggered = eval_time >= urgency_start and eval_time <= leg1_expected_arrival

    new_level, next_consec_at_risk, next_consec_watch = _decide_next_level(
        prev=prev,
        p_miss=p_miss,
        mean_slack=mean_slack,
        cancelled=cancelled,
        urgency_triggered=urgency_triggered,
        is_fresh_evaluation=is_fresh_evaluation,
        config=config,
    )

    stale_fallback_triggered = max(leg1_stale, leg2_stale) >= config.stale_fallback_minutes
    should_emit_data_lost = stale_fallback_triggered and not prev.stale_notice_sent
    # Reset stale_notice_sent if both feeds become fresh again so a future outage notifies once.
    next_stale_notice_sent = prev.stale_notice_sent or should_emit_data_lost
    if not stale_fallback_triggered:
        next_stale_notice_sent = False

    should_emit_risk = _cooldown_allows_emit(prev, new_level, eval_time, config)
    transition_count = prev.state_transition_count + (1 if new_level != prev.level else 0)
    idempotency_key: str | None = None
    if should_emit_risk:
        idempotency_key = f"{trip.trip_id}:{new_level.value}:{transition_count}"

    next_state = RiskState(
        level=new_level,
        consecutive_above_at_risk=next_consec_at_risk,
        consecutive_above_watch=next_consec_watch,
        stale_notice_sent=next_stale_notice_sent,
        last_alert_at=eval_time if should_emit_risk else prev.last_alert_at,
        last_alert_level=new_level if should_emit_risk else prev.last_alert_level,
        last_leg1_delay_min=leg1_delay if leg1_obs is not None else prev.last_leg1_delay_min,
        last_leg2_delay_min=leg2_delay if leg2_obs is not None else prev.last_leg2_delay_min,
        state_transition_count=transition_count,
    )

    # Always compute alternatives for AT_RISK/BROKEN (and preview them so UI stays rich).
    alternatives: tuple[AlternativeService, ...] = ()
    no_service_today = False
    if candidates and new_level in (RiskLevel.WATCH, RiskLevel.AT_RISK, RiskLevel.BROKEN):
        alternatives, no_service_today = select_alternatives(
            candidates=candidates,
            original_leg2_id=trip.leg2.train_id,
            original_leg2_arrival=trip.leg2.scheduled_arrival,
            leg1_expected_arrival=leg1_expected_arrival,
            transfer_mean_min=transfer_mean,
            safety_margin_min=config.alternative_safety_margin_min,
        )

    explanation = _build_explanation(
        level=new_level,
        p_miss=p_miss,
        mean_slack=mean_slack,
        sd_slack=sd_slack,
        transfer_mean=transfer_mean,
        transfer_sd=transfer_sd,
        leg1_delay=leg1_delay,
        leg2_delay=leg2_delay,
        leg1_stale=leg1_stale,
        leg2_stale=leg2_stale,
        leg1_platform_announced=leg1_plat_announced,
        leg1_cancelled=leg1_cancelled,
        leg2_cancelled=leg2_cancelled,
        urgency_triggered=urgency_triggered,
        stale_fallback_triggered=stale_fallback_triggered,
        threshold=config.at_risk_threshold,
        config=config,
    )

    return RiskAssessment(
        trip_id=trip.trip_id,
        evaluated_at=eval_time,
        level=new_level,
        previous_level=prev.level,
        probability_miss=p_miss,
        mean_slack_minutes=round(mean_slack, 2),
        sd_slack_minutes=round(sd_slack, 2),
        leg1_expected_arrival=leg1_expected_arrival,
        leg2_expected_departure=leg2_expected_departure,
        transfer_mean_minutes=round(transfer_mean, 2),
        transfer_sd_minutes=round(transfer_sd, 2),
        leg1_stale_minutes=round(leg1_stale, 2),
        leg2_stale_minutes=round(leg2_stale, 2),
        leg1_sd_minutes=round(leg1_sd, 2),
        leg2_sd_minutes=round(leg2_sd, 2),
        latest_useful_alert_at=latest_useful_alert_at,
        urgency_triggered=urgency_triggered,
        stale_fallback_triggered=stale_fallback_triggered,
        cancelled=cancelled,
        threshold_used=round(config.at_risk_threshold, 4),
        explanation=explanation,
        alternatives=alternatives,
        no_service_today=no_service_today,
        next_risk_state=next_state,
        should_emit_risk_alert=should_emit_risk,
        should_emit_data_lost_notice=should_emit_data_lost,
        idempotency_key=idempotency_key,
    )


def level_rank(level: RiskLevel) -> int:
    """Return ordinal severity of a RiskLevel for escalation checks."""
    return _LEVEL_RANK[level]
