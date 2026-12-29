"""In-memory timing state for one AI Core session.

Author: DawsonLin
"""

import threading
import time
from datetime import datetime


STATE_NOT_STARTED = "not_started"
STATE_RUNNING = "running"
STATE_WAITING_INPUT = "waiting_input"
STATE_COMPLETED = "completed"
STATE_ERROR = "error"
STATE_INTERRUPTED = "interrupted"
TERMINAL_STATES = {STATE_COMPLETED, STATE_ERROR, STATE_INTERRUPTED}


def _timestamp() -> str:
    """Return the current local timestamp in the session metadata format."""
    return datetime.now().isoformat()


def _seconds(value: float) -> float:
    """Return a stable non-negative duration in seconds."""
    return round(max(0.0, value), 3)


class SessionRuntimeTracker:
    """Accumulate one session's lifecycle durations without per-turn I/O."""

    def __init__(self, session_id: str = "", *, clock=None, timestamp=None):
        """Initialize a tracker that starts when the first input is received."""
        self.session_id = session_id or ""
        self._clock = clock or time.monotonic
        self._timestamp = timestamp or _timestamp
        self._lock = threading.RLock()
        self.started_at = None
        self.ended_at = None
        self.active_seconds = 0.0
        self.waiting_seconds = 0.0
        self.turn_count = 0
        self.turn_started_at = None
        self.state = STATE_NOT_STARTED
        self._started_clock = None
        self._active_since = None
        self._waiting_since = None
        self._turn_started_clock = None

    def bind(self, session_id: str) -> None:
        """Bind the persistent session identity before lifecycle writes begin."""
        with self._lock:
            self.session_id = session_id or ""

    def start(self) -> dict:
        """Start active timing on the first received input and persist the boundary."""
        with self._lock:
            if self.started_at is not None:
                return self._snapshot_locked()
            now = self._clock()
            self.started_at = self._timestamp()
            self._started_clock = now
            self._active_since = now
            self._begin_turn(now)
            self.state = STATE_RUNNING
            snapshot = self._snapshot_locked(now)
        self._flush(snapshot)
        return snapshot

    def turn_finished(self) -> dict:
        """Settle one turn in memory without writing session metadata."""
        with self._lock:
            if self.started_at is None or self.state in TERMINAL_STATES:
                return self._snapshot_locked()
            now = self._clock()
            self._settle_active(now)
            self._end_turn()
            self.turn_count += 1
            return self._snapshot_locked(now)

    def resume_active(self) -> dict:
        """Resume work immediately when no human-input wait is required."""
        with self._lock:
            if self.started_at is None:
                now = self._clock()
                self.started_at = self._timestamp()
                self._started_clock = now
                self._active_since = now
                self._begin_turn(now)
                self.state = STATE_RUNNING
                snapshot = self._snapshot_locked(now)
                should_flush = True
            elif self.state in TERMINAL_STATES:
                return self._snapshot_locked()
            else:
                now = self._clock()
                self._settle_waiting(now)
                self._active_since = now
                self._begin_turn(now)
                self.state = STATE_RUNNING
                snapshot = self._snapshot_locked(now)
                should_flush = False
        if should_flush:
            self._flush(snapshot)
        return snapshot

    def enter_waiting_input(self) -> dict:
        """Enter the input-idle state and persist all accumulated values."""
        with self._lock:
            if self.started_at is None or self.state in TERMINAL_STATES:
                return self._snapshot_locked()
            now = self._clock()
            self._settle_active(now)
            self._end_turn()
            if self._waiting_since is None:
                self._waiting_since = now
            self.state = STATE_WAITING_INPUT
            snapshot = self._snapshot_locked(now)
        self._flush(snapshot)
        return snapshot

    def leave_waiting_input(self) -> dict:
        """Leave the input-idle state, resume active timing, and persist the boundary."""
        with self._lock:
            if self.started_at is None or self.state in TERMINAL_STATES:
                return self._snapshot_locked()
            now = self._clock()
            self._settle_waiting(now)
            self._active_since = now
            self._begin_turn(now)
            self.state = STATE_RUNNING
            snapshot = self._snapshot_locked(now)
        self._flush(snapshot)
        return snapshot

    def finish(self, state: str) -> dict:
        """Finalize the in-memory values for one terminal metadata write."""
        if state not in TERMINAL_STATES:
            raise ValueError("invalid terminal session runtime state")
        with self._lock:
            now = self._clock()
            if self.started_at is not None:
                self._settle_active(now)
                self._settle_waiting(now)
                self._end_turn()
                self.ended_at = self._timestamp()
            self.state = state
            return self._snapshot_locked(now)

    def snapshot(self) -> dict:
        """Return current values, including an unflushed active or waiting interval."""
        with self._lock:
            return self._snapshot_locked(self._clock())

    def _begin_turn(self, now: float) -> None:
        """Mark the start of the current turn while the tracker lock is held."""
        self.turn_started_at = self._timestamp()
        self._turn_started_clock = now

    def _end_turn(self) -> None:
        """Clear the current turn marker while the tracker lock is held."""
        self.turn_started_at = None
        self._turn_started_clock = None

    def _settle_active(self, now: float) -> None:
        """Move the open active interval into its accumulator."""
        if self._active_since is not None:
            self.active_seconds += max(0.0, now - self._active_since)
            self._active_since = None

    def _settle_waiting(self, now: float) -> None:
        """Move the open waiting interval into its accumulator."""
        if self._waiting_since is not None:
            self.waiting_seconds += max(0.0, now - self._waiting_since)
            self._waiting_since = None

    def _snapshot_locked(self, now: float | None = None) -> dict:
        """Build a metadata-compatible snapshot while the tracker lock is held."""
        current = self._clock() if now is None else now
        active = self.active_seconds
        waiting = self.waiting_seconds
        if self._active_since is not None:
            active += max(0.0, current - self._active_since)
        if self._waiting_since is not None:
            waiting += max(0.0, current - self._waiting_since)
        wall = 0.0
        if self._started_clock is not None:
            wall = max(0.0, current - self._started_clock)
        current_turn = 0.0
        if self._turn_started_clock is not None:
            current_turn = max(0.0, current - self._turn_started_clock)
        return {
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "wall_seconds": _seconds(wall),
            "active_seconds": _seconds(active),
            "waiting_seconds": _seconds(waiting),
            "turn_count": self.turn_count,
            "turn_started_at": self.turn_started_at,
            "current_turn_seconds": _seconds(current_turn),
            "state": self.state,
        }

    def _flush(self, snapshot: dict) -> None:
        """Persist one lifecycle boundary without coupling the tracker to storage."""
        if not self.session_id:
            return
        from topsailai.workspace.session_meta import update_session_runtime

        update_session_runtime(snapshot, self.session_id)
