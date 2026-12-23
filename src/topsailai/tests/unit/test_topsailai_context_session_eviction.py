"""Retention gate and age-based session cleanup regressions (author: DawsonLin)."""

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from topsailai.context import session_cleanup
from topsailai.context.session_activity import ActivityObservation, ActivityState, SessionActivityProbe
from topsailai.context.session_cleanup import SessionCleanupManager


def rows(count, home="", category="", days_ago=500, prefix="s"):
    """Build oldest-first storage rows without touching real session history."""
    result = []
    for i in range(count):
        row = SimpleNamespace(session_id=f"{prefix}{i}", topsailai_home=home, category=category)
        row.create_time = datetime.now() - timedelta(days=days_ago)
        result.append(row)
    return result


def _stopped(ids):
    """Return a STOPPED observation for every requested session id."""
    return {sid: ActivityObservation(ActivityState.STOPPED, "stopped") for sid in ids}


def _unknown(ids):
    """Return an UNKNOWN observation for every requested session id."""
    return {sid: ActivityObservation(ActivityState.UNKNOWN, "protected") for sid in ids}


def test_default_constants_define_the_gate_and_retention_age(monkeypatch):
    """The shipped defaults are a 10000 count gate and 367 days."""
    monkeypatch.delenv("TOPSAILAI_SESSION_RETENTION_DAYS", raising=False)
    assert session_cleanup.SESSION_RETENTION_LIMIT == 10000
    assert session_cleanup.SESSION_RETENTION_DAYS == 367
    assert SessionCleanupManager(Mock(), Mock())._retention_days() == 367


def test_retention_days_env_override(monkeypatch):
    """The retention age is readable from the environment, invalid falls back."""
    monkeypatch.setenv("TOPSAILAI_SESSION_RETENTION_DAYS", "3")
    assert SessionCleanupManager(Mock(), Mock())._retention_days() == 3
    monkeypatch.setenv("TOPSAILAI_SESSION_RETENTION_DAYS", "0")
    assert SessionCleanupManager(Mock(), Mock())._retention_days() == 0
    monkeypatch.setenv("TOPSAILAI_SESSION_RETENTION_DAYS", "not-int")
    assert SessionCleanupManager(Mock(), Mock())._retention_days() == 367


@pytest.mark.parametrize("count", [0, 9999, 10000])
def test_at_or_below_gate_does_not_observe(count):
    """No ownership work happens while the counted population is within the gate."""
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = rows(count)
    SessionCleanupManager(storage, probe).evict_sessions("new")
    probe.observe_many.assert_not_called()
    storage.delete_session.assert_not_called()


def test_above_gate_recent_rows_are_not_deleted():
    """Crossing the gate alone never deletes a recent session."""
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = rows(10001, days_ago=0)
    SessionCleanupManager(storage, probe).evict_sessions("new")
    probe.observe_many.assert_not_called()
    storage.delete_session.assert_not_called()


def test_days_zero_disables_automatic_retention(monkeypatch):
    """A zero retention age disables the pass before any listing happens."""
    monkeypatch.setenv("TOPSAILAI_SESSION_RETENTION_DAYS", "0")
    storage, probe = Mock(), Mock()
    SessionCleanupManager(storage, probe).evict_sessions("new")
    storage.list_sessions.assert_not_called()
    probe.observe_many.assert_not_called()


def test_above_gate_only_rows_older_than_the_age_are_candidates(monkeypatch):
    """Old rows above the gate are candidates; recent rows are untouched."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 5)
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = rows(4, days_ago=400) + rows(3, days_ago=1, prefix="r")
    probe.observe_many.side_effect = lambda ids, home: {
        **{sid: ActivityObservation(ActivityState.STOPPED, "stopped") for sid in ids},
    }
    probe.can_clean.return_value = True
    storage.delete_session.return_value = True
    SessionCleanupManager(storage, probe).evict_sessions("new")
    probe.observe_many.assert_called_once_with(["s0", "s1", "s2", "s3"], "")
    assert [call.args[0] for call in storage.delete_session.call_args_list] == [
        "s0", "s1", "s2", "s3",
    ]


def test_env_days_changes_the_age_boundary(monkeypatch):
    """The configured age decides which rows pass the age filter."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 1)
    monkeypatch.setenv("TOPSAILAI_SESSION_RETENTION_DAYS", "10")
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = rows(2, days_ago=20) + rows(1, days_ago=2, prefix="e")
    probe.observe_many.side_effect = lambda ids, home: _stopped(ids)
    probe.can_clean.return_value = True
    storage.delete_session.return_value = True
    SessionCleanupManager(storage, probe).evict_sessions("new")
    probe.observe_many.assert_called_once_with(["s0", "s1"], "")
    assert [call.args[0] for call in storage.delete_session.call_args_list] == ["s0", "s1"]


@pytest.mark.parametrize("state", [ActivityState.RUNNING, ActivityState.UNKNOWN])
def test_protected_old_rows_are_not_deleted(monkeypatch, state):
    """Protected old rows remain when observation is not STOPPED."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 2)
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = rows(4)
    probe.observe_many.return_value = {
        sid: ActivityObservation(state, "protected") for sid in ("s0", "s1", "s2", "s3")
    }
    SessionCleanupManager(storage, probe).evict_sessions("new")
    probe.observe_many.assert_called_once_with(["s0", "s1", "s2", "s3"], "")
    probe.can_clean.assert_not_called()
    storage.delete_session.assert_not_called()


def test_new_session_excluded_and_home_groups_preserved(monkeypatch):
    """A new session cannot be selected even when its timestamp sorts first."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 2)
    storage, probe = Mock(), Mock()
    sessions = rows(4)
    sessions[1].topsailai_home = "home-a"
    sessions[2].topsailai_home = "home-b"
    storage.list_sessions.return_value = sessions
    probe.observe_many.side_effect = lambda ids, home: _unknown(ids)
    SessionCleanupManager(storage, probe).evict_sessions("s0")
    assert probe.observe_many.call_args_list == [
        ((["s1"], "home-a"),), ((["s2"], "home-b"),), ((["s3"], ""),),
    ]
    storage.delete_session.assert_not_called()


@pytest.mark.parametrize("checks, deleted", [([True, True], True), ([True, False], False), ([False], False)])
def test_batch_screening_requires_fresh_rechecks(monkeypatch, checks, deleted):
    """A STOPPED snapshot never bypasses fresh provenance and owner checks."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 1)
    storage, probe = Mock(), Mock()
    sessions = rows(2, prefix="s")
    storage.list_sessions.side_effect = [sessions] + [[sessions[0]]] * len(checks)
    probe.observe_many.return_value = {
        "s0": ActivityObservation(ActivityState.STOPPED, "stopped"),
        "s1": ActivityObservation(ActivityState.UNKNOWN, "protected"),
    }
    probe.can_clean.side_effect = checks
    storage.delete_session.return_value = True
    SessionCleanupManager(storage, probe).evict_sessions("new")
    assert probe.can_clean.call_count == len(checks)
    assert storage.delete_session.called is deleted
    assert storage.list_sessions.call_count == 1 + len(checks)


def test_failed_delete_does_not_expand_candidates(monkeypatch):
    """Storage refusal never admits a newer session to the candidate set."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 1)
    storage, probe = Mock(), Mock()
    sessions = rows(2)
    storage.list_sessions.side_effect = [sessions, [sessions[0]], [sessions[0]]]
    probe.observe_many.return_value = {
        "s0": ActivityObservation(ActivityState.STOPPED, "stopped"),
        "s1": ActivityObservation(ActivityState.UNKNOWN, "protected"),
    }
    probe.can_clean.return_value = True
    storage.delete_session.return_value = False
    SessionCleanupManager(storage, probe).evict_sessions("new")
    storage.delete_session.assert_called_once_with("s0")


def test_protected_backlog_uses_one_inventory(tmp_path, monkeypatch):
    """A protected backlog incurs two listings total, not per session."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 5)
    task = tmp_path / "workspace" / "task"
    task.mkdir(parents=True)
    for i in range(110):
        (task / f"s{i}.123.session.stdout").touch()
    for i in range(1000):
        (task / f"unrelated-{i}").touch()
    process = Mock(return_value=ActivityState.RUNNING)
    probe = SessionActivityProbe((task,), process)
    listings = []
    original = Path.iterdir

    def counted(path):
        """Record inventories without changing the real filesystem probe."""
        listings.append(path)
        return original(path)

    monkeypatch.setattr(Path, "iterdir", counted)
    storage = Mock()
    storage.list_sessions.return_value = rows(10, str(tmp_path))
    SessionCleanupManager(storage, probe).evict_sessions("new")
    assert listings == [task, task]
    assert process.call_count == len(rows(10))
    storage.delete_session.assert_not_called()


def _mixed_rows(driver_count, counted_count, home=""):
    """Build oldest-first rows where the driver backlog sorts before counted rows."""
    driver = rows(driver_count, home, category="agent_driver", prefix="d")
    counted = rows(counted_count, home, prefix="c")
    return driver + counted


@pytest.mark.parametrize("driver_count,counted_count", [(50, 70), (5, 100), (10, 100)])
def test_excluded_category_does_not_consume_the_gate(monkeypatch, driver_count, counted_count):
    """A driver backlog never pushes counted rows past the gate."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 100)
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = _mixed_rows(driver_count, counted_count)
    SessionCleanupManager(storage, probe).evict_sessions("c0")
    probe.observe_many.assert_not_called()
    storage.delete_session.assert_not_called()


def test_excluded_category_is_never_a_candidate(monkeypatch):
    """Older excluded rows are skipped while counted rows above the gate are eligible."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 2)
    storage, probe = Mock(), Mock()
    storage.list_sessions.return_value = _mixed_rows(3, 5)
    probe.observe_many.side_effect = lambda ids, home: _stopped(ids)
    probe.can_clean.return_value = True
    storage.delete_session.return_value = True
    SessionCleanupManager(storage, probe).evict_sessions("c4")
    probe.observe_many.assert_called_once_with(["c0", "c1", "c2", "c3"], "")
    assert [call.args[0] for call in storage.delete_session.call_args_list] == [
        "c0", "c1", "c2", "c3",
    ]


def _real_manager(probe):
    """Compose a real SQLite manager so the gate is exercised end to end."""
    from topsailai.context.session_manager.manager import DefaultSessionManager
    from topsailai.context.session_manager.sql import SessionSQLAlchemy

    return DefaultSessionManager(SessionSQLAlchemy("sqlite:///:memory:"), probe)


def _stopped_probe():
    """Return a probe that authorizes every observed owner as stopped."""
    probe = Mock()
    probe.observe_many.side_effect = lambda ids, home: _stopped(ids)
    probe.can_clean.return_value = True
    return probe


def _create(manager, session_id, category, days_ago):
    """Create one session with an explicit creation time."""
    from topsailai.context.session_manager.__base import SessionData

    data = SessionData(session_id, category=category)
    data.create_time = datetime.now() - timedelta(days=days_ago)
    manager.create_session(data)


def test_real_storage_keeps_sessions_within_the_gate():
    """Counted sessions below the gate are never touched, even when very old."""
    probe = _stopped_probe()
    manager = _real_manager(probe)
    for index in range(70):
        _create(manager, f"c{index}", "", 500)
    remaining = {row.session_id for row in manager.list_sessions()}
    assert len(remaining) == 70
    probe.observe_many.assert_not_called()


def test_real_storage_above_gate_evicts_only_rows_older_than_367_days(monkeypatch):
    """Above the gate, only sessions past the retention age are removed."""
    monkeypatch.setattr(session_cleanup, "SESSION_RETENTION_LIMIT", 3)
    probe = _stopped_probe()
    manager = _real_manager(probe)
    for index in range(2):
        _create(manager, f"old{index}", "", 500)
    for index in range(2):
        _create(manager, f"new{index}", "", 1)
    remaining = {row.session_id for row in manager.list_sessions()}
    assert "old0" not in remaining
    assert "old1" not in remaining
    assert "new0" in remaining
    assert "new1" in remaining
