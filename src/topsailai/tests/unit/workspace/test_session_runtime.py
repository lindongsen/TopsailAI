"""Unit tests for per-session runtime accounting.

Author: DawsonLin
"""

from topsailai.workspace.session_runtime import SessionRuntimeTracker


class FakeTime:
    """Provide deterministic monotonic and wall-clock values."""

    def __init__(self):
        """Initialize both clocks at zero."""
        self.value = 0.0

    def advance(self, seconds):
        """Move both clocks forward by the requested duration."""
        self.value += seconds

    def monotonic(self):
        """Return the current monotonic value."""
        return self.value

    def timestamp(self):
        """Return a stable timestamp label for the current value."""
        return f"2026-12-28T00:00:{self.value:06.3f}"


def _tracker(monkeypatch):
    """Build an isolated tracker and capture lifecycle persistence calls."""
    fake_time = FakeTime()
    writes = []
    monkeypatch.setattr(
        "topsailai.workspace.session_meta.update_session_runtime",
        lambda snapshot, session_id: writes.append((session_id, snapshot.copy())),
    )
    tracker = SessionRuntimeTracker(
        "session-1", clock=fake_time.monotonic, timestamp=fake_time.timestamp,
    )
    return tracker, fake_time, writes


def test_completed_session_records_wall_active_and_turn_count(monkeypatch):
    """Count completed work as active time and finalize all required fields."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(2.25)
    tracker.turn_finished()
    snapshot = tracker.finish("completed")

    assert snapshot == {
        "started_at": "2026-12-28T00:00:00.000",
        "ended_at": "2026-12-28T00:00:02.250",
        "wall_seconds": 2.25,
        "active_seconds": 2.25,
        "waiting_seconds": 0.0,
        "turn_count": 1,
        "state": "completed",
    }
    assert len(writes) == 1


def test_waiting_session_excludes_idle_time_from_active(monkeypatch):
    """Persist wait boundaries and keep waiting time out of active time."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(1.0)
    tracker.turn_finished()
    tracker.enter_waiting_input()
    fake_time.advance(4.0)
    tracker.leave_waiting_input()
    fake_time.advance(2.0)
    tracker.turn_finished()
    snapshot = tracker.finish("completed")

    assert snapshot["wall_seconds"] == 7.0
    assert snapshot["active_seconds"] == 3.0
    assert snapshot["waiting_seconds"] == 4.0
    assert snapshot["waiting_seconds"] > 0
    assert snapshot["active_seconds"] < snapshot["wall_seconds"]
    assert snapshot["turn_count"] == 2
    assert len(writes) == 3
