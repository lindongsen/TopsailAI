"""Small lock-external tracker for trailing event counts."""

from __future__ import annotations

from collections import deque
from typing import Hashable, Optional


class TrailingWindow:
    """Count timestamped events inside one fixed trailing time window.

    Callers must hold their own lock while using an instance. This keeps the
    window atomic with the cumulative counters it accompanies without adding a
    second lock or changing lock ordering.
    """

    def __init__(self, seconds: float = 300.0) -> None:
        """Initialize an empty window with the supplied duration in seconds."""
        self._seconds = float(seconds)
        self._events = deque()

    def _discard_expired(self, now: float) -> None:
        """Discard events at or before the trailing-window cutoff."""
        cutoff = now - self._seconds
        while self._events and self._events[0][0] <= cutoff:
            self._events.popleft()

    def record(self, now: float, key: Optional[Hashable] = None) -> int:
        """Record one event and return the current trailing count."""
        self._discard_expired(now)
        self._events.append((now, key))
        return len(self._events)

    def count(self, now: float) -> int:
        """Prune expired events and return the current trailing count."""
        self._discard_expired(now)
        return len(self._events)

    def discard_key(self, key: Hashable, now: float) -> int:
        """Discard current events carrying ``key`` and return the new count."""
        self._discard_expired(now)
        self._events = deque(
            event for event in self._events if event[1] != key
        )
        return len(self._events)

    def clear(self) -> None:
        """Discard every event in the window."""
        self._events.clear()
