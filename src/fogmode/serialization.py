"""Canonical JSON serialization shared by DynamoDB, EventBridge, and API handlers."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fogmode.domain.models import (
    AlertKind,
    AlertRecord,
    AlternativeService,
    LegSchedule,
    RiskAssessment,
    RiskChangedEvent,
    RiskExplanation,
    RiskLevel,
    RiskState,
    TrainObservation,
    TransferProfile,
    Trip,
    WalkingPace,
    ensure_utc,
)


def dt_to_iso(dt: datetime) -> str:
    return ensure_utc(dt).isoformat()


def iso_to_dt(value: str) -> datetime:
    return ensure_utc(datetime.fromisoformat(value))


def risk_state_to_dict(state: RiskState) -> dict[str, Any]:
    return {
        "level": state.level.value,
        "consecutive_above_at_risk": state.consecutive_above_at_risk,
        "consecutive_above_watch": state.consecutive_above_watch,
        "stale_notice_sent": state.stale_notice_sent,
        "last_alert_at": dt_to_iso(state.last_alert_at) if state.last_alert_at else None,
        "last_alert_level": state.last_alert_level.value if state.last_alert_level else None,
        "last_leg1_delay_min": state.last_leg1_delay_min,
        "last_leg2_delay_min": state.last_leg2_delay_min,
        "state_transition_count": state.state_transition_count,
    }


def risk_state_from_dict(data: dict[str, Any]) -> RiskState:
    last_alert_at = data.get("last_alert_at")
    last_alert_level = data.get("last_alert_level")
    return RiskState(
        level=RiskLevel(str(data.get("level", RiskLevel.SAFE.value))),
        consecutive_above_at_risk=int(data.get("consecutive_above_at_risk", 0)),
        consecutive_above_watch=int(data.get("consecutive_above_watch", 0)),
        stale_notice_sent=bool(data.get("stale_notice_sent", False)),
        last_alert_at=iso_to_dt(str(last_alert_at)) if last_alert_at else None,
        last_alert_level=RiskLevel(str(last_alert_level)) if last_alert_level else None,
        last_leg1_delay_min=(
            float(data["last_leg1_delay_min"])
            if data.get("last_leg1_delay_min") is not None
            else None
        ),
        last_leg2_delay_min=(
            float(data["last_leg2_delay_min"])
            if data.get("last_leg2_delay_min") is not None
            else None
        ),
        state_transition_count=int(data.get("state_transition_count", 0)),
    )


def leg_to_dict(leg: LegSchedule) -> dict[str, Any]:
    return {
        "train_id": leg.train_id,
        "origin": leg.origin,
        "destination": leg.destination,
        "scheduled_departure": dt_to_iso(leg.scheduled_departure),
        "scheduled_arrival": dt_to_iso(leg.scheduled_arrival),
        "scheduled_platform": leg.scheduled_platform,
        "total_stops": leg.total_stops,
    }


def leg_from_dict(data: dict[str, Any]) -> LegSchedule:
    return LegSchedule(
        train_id=str(data["train_id"]),
        origin=str(data["origin"]),
        destination=str(data["destination"]),
        scheduled_departure=iso_to_dt(str(data["scheduled_departure"])),
        scheduled_arrival=iso_to_dt(str(data["scheduled_arrival"])),
        scheduled_platform=str(data["scheduled_platform"]) if data.get("scheduled_platform") else None,
        total_stops=int(data.get("total_stops", 4)),
    )


def trip_to_dict(trip: Trip) -> dict[str, Any]:
    return {
        "trip_id": trip.trip_id,
        "service_date": trip.service_date,
        "leg1": leg_to_dict(trip.leg1),
        "leg2": leg_to_dict(trip.leg2),
        "transfer_profile": trip.transfer_profile.value,
        "walking_pace": trip.walking_pace.value,
        "email": trip.email,
        "active": trip.active,
        "created_at": dt_to_iso(trip.created_at),
        "risk_state": risk_state_to_dict(trip.risk_state),
    }


def trip_from_dict(data: dict[str, Any]) -> Trip:
    return Trip(
        trip_id=str(data["trip_id"]),
        service_date=str(data["service_date"]),
        leg1=leg_from_dict(data["leg1"]),
        leg2=leg_from_dict(data["leg2"]),
        transfer_profile=TransferProfile(str(data["transfer_profile"])),
        walking_pace=WalkingPace(str(data["walking_pace"])),
        email=str(data["email"]),
        active=bool(data.get("active", True)),
        created_at=iso_to_dt(str(data["created_at"])),
        risk_state=risk_state_from_dict(data.get("risk_state", {})),
    )


def observation_to_dict(obs: TrainObservation) -> dict[str, Any]:
    return {
        "train_id": obs.train_id,
        "service_date": obs.service_date,
        "observed_at": dt_to_iso(obs.observed_at),
        "delay_minutes": obs.delay_minutes,
        "stops_remaining": obs.stops_remaining,
        "platform": obs.platform,
        "platform_announced": obs.platform_announced,
        "cancelled": obs.cancelled,
        "source": obs.source,
    }


def observation_from_dict(data: dict[str, Any]) -> TrainObservation:
    return TrainObservation(
        train_id=str(data["train_id"]),
        service_date=str(data["service_date"]),
        observed_at=iso_to_dt(str(data["observed_at"])),
        delay_minutes=float(data["delay_minutes"]),
        stops_remaining=int(data["stops_remaining"]),
        platform=str(data["platform"]) if data.get("platform") else None,
        platform_announced=bool(data.get("platform_announced", False)),
        cancelled=bool(data.get("cancelled", False)),
        source=str(data.get("source", "simulated")),
    )


def alternative_to_dict(alt: AlternativeService) -> dict[str, Any]:
    return {
        "train_id": alt.train_id,
        "departure_time": dt_to_iso(alt.departure_time),
        "arrival_time": dt_to_iso(alt.arrival_time),
        "platform": alt.platform,
        "minutes_later_than_plan": alt.minutes_later_than_plan,
        "is_next_day": alt.is_next_day,
    }


def alternative_from_dict(data: dict[str, Any]) -> AlternativeService:
    return AlternativeService(
        train_id=str(data["train_id"]),
        departure_time=iso_to_dt(str(data["departure_time"])),
        arrival_time=iso_to_dt(str(data["arrival_time"])),
        platform=str(data["platform"]),
        minutes_later_than_plan=float(data["minutes_later_than_plan"]),
        is_next_day=bool(data.get("is_next_day", False)),
    )


def explanation_to_dict(exp: RiskExplanation) -> dict[str, Any]:
    return {
        "summary": exp.summary,
        "numbers": exp.numbers,
        "freshness": exp.freshness,
        "what_would_change": exp.what_would_change,
    }


def explanation_from_dict(data: dict[str, Any]) -> RiskExplanation:
    return RiskExplanation(
        summary=str(data["summary"]),
        numbers=str(data["numbers"]),
        freshness=str(data["freshness"]),
        what_would_change=str(data["what_would_change"]),
    )


def risk_event_to_dict(event: RiskChangedEvent) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "trip_id": event.trip_id,
        "alert_kind": event.alert_kind.value,
        "level": event.level.value,
        "previous_level": event.previous_level.value,
        "probability_miss": event.probability_miss,
        "mean_slack_minutes": event.mean_slack_minutes,
        "sd_slack_minutes": event.sd_slack_minutes,
        "occurred_at": dt_to_iso(event.occurred_at),
        "explanation": explanation_to_dict(event.explanation),
        "alternatives": [alternative_to_dict(a) for a in event.alternatives],
        "no_service_today": event.no_service_today,
        "email": event.email,
        "idempotency_key": event.idempotency_key,
        "is_escalation": event.is_escalation,
    }


def risk_event_from_dict(data: dict[str, Any]) -> RiskChangedEvent:
    return RiskChangedEvent(
        event_id=str(data["event_id"]),
        trip_id=str(data["trip_id"]),
        alert_kind=AlertKind(str(data["alert_kind"])),
        level=RiskLevel(str(data["level"])),
        previous_level=RiskLevel(str(data["previous_level"])),
        probability_miss=float(data["probability_miss"]),
        mean_slack_minutes=float(data["mean_slack_minutes"]),
        sd_slack_minutes=float(data["sd_slack_minutes"]),
        occurred_at=iso_to_dt(str(data["occurred_at"])),
        explanation=explanation_from_dict(data["explanation"]),
        alternatives=tuple(alternative_from_dict(a) for a in data.get("alternatives", [])),
        no_service_today=bool(data.get("no_service_today", False)),
        email=str(data["email"]),
        idempotency_key=str(data["idempotency_key"]),
        is_escalation=bool(data.get("is_escalation", False)),
    )


def alert_to_dict(alert: AlertRecord) -> dict[str, Any]:
    return {
        "trip_id": alert.trip_id,
        "created_at": dt_to_iso(alert.created_at),
        "idempotency_key": alert.idempotency_key,
        "alert_kind": alert.alert_kind.value,
        "level": alert.level.value,
        "probability_miss": round(alert.probability_miss, 4),
        "reason": alert.reason,
        "numbers": alert.numbers,
        "freshness": alert.freshness,
        "what_would_change": alert.what_would_change,
        "alternatives": [alternative_to_dict(a) for a in alert.alternatives],
        "no_service_today": alert.no_service_today,
    }


def alert_from_dict(data: dict[str, Any]) -> AlertRecord:
    return AlertRecord(
        trip_id=str(data["trip_id"]),
        created_at=iso_to_dt(str(data["created_at"])),
        idempotency_key=str(data["idempotency_key"]),
        alert_kind=AlertKind(str(data["alert_kind"])),
        level=RiskLevel(str(data["level"])),
        probability_miss=float(data["probability_miss"]),
        reason=str(data["reason"]),
        numbers=str(data["numbers"]),
        freshness=str(data["freshness"]),
        what_would_change=str(data["what_would_change"]),
        alternatives=tuple(alternative_from_dict(a) for a in data.get("alternatives", [])),
        no_service_today=bool(data.get("no_service_today", False)),
    )


def assessment_to_dict(a: RiskAssessment) -> dict[str, Any]:
    return {
        "trip_id": a.trip_id,
        "evaluated_at": dt_to_iso(a.evaluated_at),
        "level": a.level.value,
        "previous_level": a.previous_level.value,
        "probability_miss": round(a.probability_miss, 4),
        "mean_slack_minutes": a.mean_slack_minutes,
        "sd_slack_minutes": a.sd_slack_minutes,
        "leg1_expected_arrival": dt_to_iso(a.leg1_expected_arrival),
        "leg2_expected_departure": dt_to_iso(a.leg2_expected_departure),
        "transfer_mean_minutes": a.transfer_mean_minutes,
        "transfer_sd_minutes": a.transfer_sd_minutes,
        "leg1_stale_minutes": a.leg1_stale_minutes,
        "leg2_stale_minutes": a.leg2_stale_minutes,
        "leg1_sd_minutes": a.leg1_sd_minutes,
        "leg2_sd_minutes": a.leg2_sd_minutes,
        "latest_useful_alert_at": dt_to_iso(a.latest_useful_alert_at),
        "urgency_triggered": a.urgency_triggered,
        "stale_fallback_triggered": a.stale_fallback_triggered,
        "cancelled": a.cancelled,
        "threshold_used": a.threshold_used,
        "explanation": explanation_to_dict(a.explanation),
        "alternatives": [alternative_to_dict(alt) for alt in a.alternatives],
        "no_service_today": a.no_service_today,
        "should_emit_risk_alert": a.should_emit_risk_alert,
        "should_emit_data_lost_notice": a.should_emit_data_lost_notice,
    }
