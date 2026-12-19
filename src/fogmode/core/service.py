"""Application use-cases orchestrating ports and the pure risk engine.

Lambdas are thin wrappers that instantiate AWS adapters and call these functions.
This keeps 100% of business flow testable with zero AWS mocks.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fogmode.config import DEFAULT_CONFIG, EngineConfig
from fogmode.core.engine import evaluate_trip, level_rank
from fogmode.domain.exceptions import NotFoundError, ValidationError
from fogmode.domain.models import (
    AlertKind,
    AlertRecord,
    RiskAssessment,
    RiskChangedEvent,
    RiskExplanation,
    RiskLevel,
    Trip,
    ensure_utc,
)
from fogmode.ports import (
    AlertRepository,
    EventPublisher,
    FeedPort,
    NotificationPublisher,
    TrainStatusRepository,
    TripRepository,
    TripWatchRepository,
)


def create_trip(
    trip: Trip,
    trip_repo: TripRepository,
    watch_repo: TripWatchRepository,
    notifier: NotificationPublisher | None = None,
) -> Trip:
    """Validate and save a trip, populate reverse-index entries, and subscribe email."""
    if trip.leg1.destination.strip().lower() != trip.leg2.origin.strip().lower():
        raise ValidationError(
            f"Transfer mismatch: leg1 destination ({trip.leg1.destination!r}) "
            f"must match leg2 origin ({trip.leg2.origin!r})."
        )
    if trip.leg2.scheduled_departure <= trip.leg1.scheduled_arrival:
        raise ValidationError("Leg 2 scheduled departure must be after Leg 1 scheduled arrival.")
    if "@" not in trip.email or "." not in trip.email:
        raise ValidationError("A valid alert email address is required.")

    trip_repo.save_trip(trip)
    watch_repo.add_watch(trip.leg1_key, trip.trip_id, leg=1)
    watch_repo.add_watch(trip.leg2_key, trip.trip_id, leg=2)
    if notifier is not None:
        notifier.ensure_email_subscription(trip.trip_id, trip.email)
    return trip


def delete_trip(
    trip_id: str,
    trip_repo: TripRepository,
    watch_repo: TripWatchRepository,
    notifier: NotificationPublisher | None = None,
) -> bool:
    """Delete a trip and clean up its reverse-index watches and subscriptions."""
    trip = trip_repo.get_trip(trip_id)
    if trip is None:
        return False
    watch_repo.remove_watches_for_trip(trip_id, [trip.leg1_key, trip.leg2_key])
    if notifier is not None:
        notifier.remove_trip_subscriptions(trip_id)
    return trip_repo.delete_trip(trip_id)


def ingest_feed_updates(
    trip_repo: TripRepository,
    status_repo: TrainStatusRepository,
    feed: FeedPort,
    now: datetime,
) -> dict[str, int]:
    """Pull updates for all actively watched trains and persist newer ones only."""
    active_trips = trip_repo.list_active_trips()
    train_keys: set[str] = set()
    for trip in active_trips:
        train_keys.add(trip.leg1_key)
        train_keys.add(trip.leg2_key)

    if not train_keys:
        return {"watched_trains": 0, "fetched": 0, "stored": 0, "rejected_stale": 0}

    observations = feed.fetch_updates(train_keys, ensure_utc(now))
    stored = 0
    rejected = 0
    for obs in observations:
        if status_repo.put_if_newer(obs):
            stored += 1
        else:
            rejected += 1

    return {
        "watched_trains": len(train_keys),
        "fetched": len(observations),
        "stored": stored,
        "rejected_stale": rejected,
    }


def evaluate_and_publish_trip(
    trip_id: str,
    trip_repo: TripRepository,
    status_repo: TrainStatusRepository,
    feed: FeedPort,
    event_publisher: EventPublisher,
    now: datetime,
    config: EngineConfig = DEFAULT_CONFIG,
    is_fresh_evaluation: bool = True,
) -> RiskAssessment:
    """Evaluate one trip, persist updated risk state, and publish any RiskChangedEvent."""
    trip = trip_repo.get_trip(trip_id)
    if trip is None:
        raise NotFoundError(f"Trip not found: {trip_id}")

    leg1_obs = status_repo.get_latest(trip.leg1_key)
    leg2_obs = status_repo.get_latest(trip.leg2_key)
    candidates = feed.list_candidates(
        origin_station=trip.transfer_station,
        destination_station=trip.leg2.destination,
        service_date=trip.service_date,
        after_time=trip.leg1.scheduled_arrival,
    )

    assessment = evaluate_trip(
        trip=trip,
        leg1_obs=leg1_obs,
        leg2_obs=leg2_obs,
        candidates=candidates,
        now=now,
        config=config,
        is_fresh_evaluation=is_fresh_evaluation,
    )
    trip_repo.update_risk_state(trip.trip_id, assessment.next_risk_state)

    if assessment.should_emit_risk_alert and assessment.idempotency_key is not None:
        event = RiskChangedEvent(
            event_id=str(uuid.uuid4()),
            trip_id=trip.trip_id,
            alert_kind=AlertKind.RISK_LEVEL,
            level=assessment.level,
            previous_level=assessment.previous_level,
            probability_miss=assessment.probability_miss,
            mean_slack_minutes=assessment.mean_slack_minutes,
            sd_slack_minutes=assessment.sd_slack_minutes,
            occurred_at=assessment.evaluated_at,
            explanation=assessment.explanation,
            alternatives=assessment.alternatives,
            no_service_today=assessment.no_service_today,
            email=trip.email,
            idempotency_key=assessment.idempotency_key,
            is_escalation=level_rank(assessment.level) > level_rank(assessment.previous_level),
        )
        event_publisher.publish_risk_changed(event)

    if assessment.should_emit_data_lost_notice:
        data_lost_event = RiskChangedEvent(
            event_id=str(uuid.uuid4()),
            trip_id=trip.trip_id,
            alert_kind=AlertKind.DATA_LOST,
            level=assessment.level,
            previous_level=assessment.previous_level,
            probability_miss=assessment.probability_miss,
            mean_slack_minutes=assessment.mean_slack_minutes,
            sd_slack_minutes=assessment.sd_slack_minutes,
            occurred_at=assessment.evaluated_at,
            explanation=RiskExplanation(
                summary="Live data lost — falling back to the timetable with growing uncertainty.",
                numbers=assessment.explanation.numbers,
                freshness=assessment.explanation.freshness,
                what_would_change="Receiving a fresh status update for the stalled train(s) restores live tracking.",
            ),
            alternatives=assessment.alternatives,
            no_service_today=assessment.no_service_today,
            email=trip.email,
            idempotency_key=f"{trip.trip_id}:DATA_LOST:{int(max(assessment.leg1_stale_minutes, assessment.leg2_stale_minutes) // config.stale_fallback_minutes)}",
            is_escalation=False,
        )
        event_publisher.publish_risk_changed(data_lost_event)

    return assessment


def dispatch_risk_event(
    event: RiskChangedEvent,
    alert_repo: AlertRepository,
    notifier: NotificationPublisher,
) -> bool:
    """Persist an alert idempotently and publish it via SNS iff newly recorded.

    Returns True when a new alert was delivered, False when deduplicated.
    """
    record = AlertRecord(
        trip_id=event.trip_id,
        created_at=event.occurred_at,
        idempotency_key=event.idempotency_key,
        alert_kind=event.alert_kind,
        level=event.level,
        probability_miss=event.probability_miss,
        reason=event.explanation.summary,
        numbers=event.explanation.numbers,
        freshness=event.explanation.freshness,
        what_would_change=event.explanation.what_would_change,
        alternatives=event.alternatives,
        no_service_today=event.no_service_today,
    )
    is_new = alert_repo.put_idempotent(record)
    if not is_new:
        return False
    notifier.publish_alert(record, event.email)
    return True


def evaluate_train_update(
    train_key: str,
    watch_repo: TripWatchRepository,
    trip_repo: TripRepository,
    status_repo: TrainStatusRepository,
    feed: FeedPort,
    event_publisher: EventPublisher,
    now: datetime,
    config: EngineConfig = DEFAULT_CONFIG,
) -> list[RiskAssessment]:
    """Use the TripWatch reverse index to evaluate all trips watching `train_key`."""
    trip_ids = watch_repo.find_trip_ids_for_train(train_key)
    assessments: list[RiskAssessment] = []
    for trip_id in trip_ids:
        if trip_repo.get_trip(trip_id) is None:
            continue
        assessments.append(
            evaluate_and_publish_trip(
                trip_id=trip_id,
                trip_repo=trip_repo,
                status_repo=status_repo,
                feed=feed,
                event_publisher=event_publisher,
                now=now,
                config=config,
                is_fresh_evaluation=True,
            )
        )
    return assessments


def evaluate_stale_sweep(
    trip_repo: TripRepository,
    status_repo: TrainStatusRepository,
    feed: FeedPort,
    event_publisher: EventPublisher,
    now: datetime,
    config: EngineConfig = DEFAULT_CONFIG,
) -> list[RiskAssessment]:
    """Re-evaluate every active trip on the timer even when zero feed updates arrived."""
    active_trips = trip_repo.list_active_trips()
    assessments: list[RiskAssessment] = []
    for trip in active_trips:
        assessments.append(
            evaluate_and_publish_trip(
                trip_id=trip.trip_id,
                trip_repo=trip_repo,
                status_repo=status_repo,
                feed=feed,
                event_publisher=event_publisher,
                now=now,
                config=config,
                is_fresh_evaluation=False,
            )
        )
    return assessments


def format_alert_message(alert: AlertRecord) -> str:
    """Format a plain-text, human-readable email body for SNS delivery."""
    if alert.alert_kind == AlertKind.DATA_LOST:
        header = f"[FOG MODE — LIVE DATA LOST] Trip {alert.trip_id}"
    else:
        header = f"[FOG MODE — {alert.level.value}] Trip {alert.trip_id}"

    lines = [
        header,
        "",
        f"Summary: {alert.reason}",
        f"Numbers: {alert.numbers}",
        f"Freshness: {alert.freshness}",
        f"What would change this: {alert.what_would_change}",
    ]

    if alert.level in (RiskLevel.AT_RISK, RiskLevel.BROKEN) or alert.alternatives:
        lines.append("")
        if alert.no_service_today:
            lines.append("Next services: No catchable services remain today. First options tomorrow:")
        else:
            lines.append("Next catchable services:")
        if not alert.alternatives:
            lines.append("  - No alternative services found in timetable.")
        for alt in alert.alternatives:
            day_tag = " (+1 day)" if alt.is_next_day else ""
            lines.append(
                f"  - {alt.train_id}: dep {alt.departure_time.strftime('%H:%M')} UTC"
                f"{day_tag} (Plat {alt.platform}) -> arr {alt.arrival_time.strftime('%H:%M')} UTC"
                f" ({alt.minutes_later_than_plan:+.0f} min vs original plan)"
            )

    return "\n".join(lines)
