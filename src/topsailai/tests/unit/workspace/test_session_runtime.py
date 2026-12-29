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
        "turn_started_at": None,
        "current_turn_seconds": 0.0,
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


def test_active_turn_publishes_start_and_elapsed_seconds(monkeypatch):
    """Report the current turn start and its running time while a turn is active."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(1.5)
    snapshot = tracker.snapshot()

    assert snapshot["turn_started_at"] == "2026-12-28T00:00:00.000"
    assert snapshot["current_turn_seconds"] == 1.5
    assert snapshot["state"] == "running"


def test_turn_marker_is_cleared_when_the_turn_finishes(monkeypatch):
    """Clear the turn marker once the turn settles so an idle session reports none."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(2.0)
    snapshot = tracker.turn_finished()

    assert snapshot["turn_started_at"] is None
    assert snapshot["current_turn_seconds"] == 0.0
    assert snapshot["turn_count"] == 1


def test_waiting_input_clears_the_turn_marker(monkeypatch):
    """Report no active turn while the session waits for the next human input."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(1.0)
    tracker.turn_finished()
    tracker.enter_waiting_input()
    fake_time.advance(3.0)
    snapshot = tracker.snapshot()

    assert snapshot["turn_started_at"] is None
    assert snapshot["current_turn_seconds"] == 0.0
    assert snapshot["state"] == "waiting_input"


def test_leaving_waiting_input_starts_a_new_turn(monkeypatch):
    """Start a fresh turn marker when work resumes after an input wait."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(1.0)
    tracker.turn_finished()
    tracker.enter_waiting_input()
    fake_time.advance(4.0)
    tracker.leave_waiting_input()
    fake_time.advance(0.5)
    snapshot = tracker.snapshot()

    assert snapshot["turn_started_at"] == "2026-12-28T00:00:05.000"
    assert snapshot["current_turn_seconds"] == 0.5
    assert snapshot["state"] == "running"


def test_resume_active_starts_a_turn_without_a_prior_start(monkeypatch):
    """Start the first turn when work resumes before any input boundary."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.resume_active()
    fake_time.advance(0.75)
    snapshot = tracker.snapshot()

    assert snapshot["turn_started_at"] == "2026-12-28T00:00:00.000"
    assert snapshot["current_turn_seconds"] == 0.75
    assert snapshot["state"] == "running"


def test_finish_clears_the_turn_marker(monkeypatch):
    """Report no active turn after the session reaches a terminal state."""
    tracker, fake_time, writes = _tracker(monkeypatch)

    tracker.start()
    fake_time.advance(1.0)
    snapshot = tracker.finish("interrupted")

    assert snapshot["turn_started_at"] is None
    assert snapshot["current_turn_seconds"] == 0.0
    assert snapshot["state"] == "interrupted"
