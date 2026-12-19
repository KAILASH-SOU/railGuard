"""Narrow port interfaces separating core logic from AWS infrastructure."""

from fogmode.ports.events import EventPublisher
from fogmode.ports.feed import FeedPort
from fogmode.ports.notifications import NotificationPublisher
from fogmode.ports.repositories import (
    AlertRepository,
    TrainStatusRepository,
    TripRepository,
    TripWatchRepository,
)

__all__ = [
    "AlertRepository",
    "EventPublisher",
    "FeedPort",
    "NotificationPublisher",
    "TrainStatusRepository",
    "TripRepository",
    "TripWatchRepository",
]
