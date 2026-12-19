"""Domain-specific exceptions raised by the Fog Mode core."""

from __future__ import annotations


class FogModeError(Exception):
    """Base exception for all domain errors."""


class ValidationError(FogModeError):
    """Raised when caller input violates domain invariants."""


class NotFoundError(FogModeError):
    """Raised when a requested trip or resource does not exist."""


class FeedError(FogModeError):
    """Raised when an external rail feed cannot be fetched or parsed."""
