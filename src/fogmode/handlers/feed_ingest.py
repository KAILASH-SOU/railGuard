"""feed_ingest Lambda — pulls FeedPort every minute and writes newer TrainStatus rows."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

from fogmode.adapters.aws.dynamo import DynamoTrainStatusRepo, DynamoTripRepo
from fogmode.adapters.aws.telemetry import emit_metric, log_json
from fogmode.adapters.simulated_feed import SimulatedFeed
from fogmode.core.service import ingest_feed_updates
from fogmode.ports import FeedPort, TrainStatusRepository, TripRepository


def handle_ingest(
    trip_repo: TripRepository,
    status_repo: TrainStatusRepository,
    feed: FeedPort,
    now: datetime | None = None,
) -> dict[str, int]:
    eval_time = now or datetime.now(UTC)
    stats = ingest_feed_updates(trip_repo, status_repo, feed, eval_time)
    log_json(
        "feed_ingest.completed",
        watched_trains=stats["watched_trains"],
        fetched=stats["fetched"],
        stored=stats["stored"],
        rejected_stale=stats["rejected_stale"],
    )
    emit_metric("FeedUpdatesFetched", stats["fetched"], service="feed_ingest")
    emit_metric("FeedUpdatesStored", stats["stored"], service="feed_ingest")
    emit_metric("FeedUpdatesRejectedStale", stats["rejected_stale"], service="feed_ingest")
    return stats


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:  # noqa: ARG001
    import boto3

    dynamodb = boto3.resource("dynamodb")
    trip_repo = DynamoTripRepo(dynamodb.Table(os.environ["TRIPS_TABLE"]))
    status_repo = DynamoTrainStatusRepo(dynamodb.Table(os.environ["TRAIN_STATUS_TABLE"]))
    seed = int(os.environ.get("SIMULATOR_SEED", "42"))
    feed = SimulatedFeed(seed=seed)
    return handle_ingest(trip_repo, status_repo, feed)
