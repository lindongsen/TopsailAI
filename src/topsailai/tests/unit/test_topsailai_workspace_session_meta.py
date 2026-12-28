'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-07-30
  Purpose: Unit tests for workspace/session_meta.py.
'''

import json
import logging
import os
import socket
import tempfile
import time

import pytest
from unittest.mock import MagicMock, Mock

from topsailai.utils import qos_tool
from topsailai.workspace import session_meta
from topsailai.workspace.folder_constants import FOLDER_WORKSPACE_TASK

# ``sun_path`` in ``sockaddr_un`` is 108 bytes including the terminating NUL, so
# a usable AF_UNIX path is at most 107 bytes. The limit is expressed in bytes
# because a multi-byte character consumes more than one byte of ``sun_path``.
_MAX_SUN_PATH_BYTES = 107
# A short, TMPDIR-independent root for tests that must bind a real AF_UNIX
# socket. ``tempfile.mkdtemp`` honours ``TMPDIR``, so relying on the default
# temporary root would let an inherited long ``TMPDIR`` push the socket path
# over the kernel limit.
_SHORT_TEMP_ROOT = "/tmp"


@pytest.fixture(autouse=True)
def _isolate_meta_files(monkeypatch, tmp_path):
    """Redirect session metadata files into a temporary directory."""
    monkeypatch.setattr(session_meta, "FOLDER_WORKSPACE_TASK", str(tmp_path))
    yield


def _read_meta(path):
    with open(path, "r", encoding="utf-8") as fd:
        return json.load(fd)


def test_get_session_meta_path_with_session_id():
    path = session_meta.get_session_meta_path("abc")
    assert path.endswith(".session.meta")
    assert f"abc.{os.getpid()}.session.meta" in path


def test_get_session_meta_path_without_session_id(monkeypatch):
    monkeypatch.delenv("SESSION_ID", raising=False)
    monkeypatch.delenv("TOPSAILAI_SESSION_ID", raising=False)
    path = session_meta.get_session_meta_path()
    assert path.endswith(f"topsailai.{os.getpid()}.session.meta")


def test_create_session_meta_writes_correct_json():
    class FakeLLM:
        model_name = "fake-model"

    class FakeAgent:
        agent_name = "FakeAgent"
        agent_type = "react"
        agent_role = "worker"
        llm_model = FakeLLM()

    path = session_meta.create_session_meta("s-001", FakeAgent())
    assert path is not None
    assert os.path.exists(path)

    meta = _read_meta(path)
    assert meta["version"] == 1
    assert meta["session_id"] == "s-001"
    assert meta["pid"] == os.getpid()
    assert meta["hostname"] == socket.gethostname()
    assert meta["status"] == "running"
    assert meta["end_ts"] is None
    assert meta["agent_name"] == "FakeAgent"
    assert meta["agent_type"] == "react"
    assert meta["agent_role"] == "worker"
    assert meta["model_name"] == "fake-model"
    assert "files" in meta
    assert "events" in meta["files"]
    assert "stdout" in meta["files"]
    assert "feature_flags" in meta


_TOOL_SELECTION_KEYS = (
    "TOPSAILAI_ENABLED_TOOLS",
    "TOPSAILAI_DISABLED_TOOLS",
    "TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS",
    "TOPSAILAI_PLUGIN_TOOLS",
    "TOPSAILAI_PLUGIN_SKILLS",
    "TOPSAILAI_PLUGIN_INSTRUCTIONS",
)


def test_create_session_meta_records_tool_selection_verbatim(monkeypatch):
    """The configured tool and plugin selection is stored exactly as given."""
    configured = {
        "TOPSAILAI_ENABLED_TOOLS": "cmd_tool;file_tool",
        "TOPSAILAI_DISABLED_TOOLS": "ssh_tool",
        "TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS": "agent_tool;human_tool",
        "TOPSAILAI_PLUGIN_TOOLS": "plugins.tools",
        "TOPSAILAI_PLUGIN_SKILLS": "/skills/a;/skills/b",
        "TOPSAILAI_PLUGIN_INSTRUCTIONS": "plugins.instructions",
    }
    for key, value in configured.items():
        monkeypatch.setenv(key, value)

    path = session_meta.create_session_meta("s-tool-selection")
    flags = _read_meta(path)["feature_flags"]

    for key, value in configured.items():
        assert flags[key] == value


def test_create_session_meta_records_unset_tool_selection_as_empty(monkeypatch):
    """An unset selection variable is recorded as an empty string, not a default."""
    for key in _TOOL_SELECTION_KEYS:
        monkeypatch.delenv(key, raising=False)

    path = session_meta.create_session_meta("s-tool-selection-unset")
    flags = _read_meta(path)["feature_flags"]

    for key in _TOOL_SELECTION_KEYS:
        assert flags[key] == ""


def test_create_session_meta_keeps_boolean_flags_boolean(monkeypatch):
    """Adding string selection entries must not change the boolean flag types."""
    monkeypatch.setenv("TOPSAILAI_ENABLED_TOOLS", "cmd_tool")
    monkeypatch.setenv("TOPSAILAI_INPUT_PIPE_ENABLED", "1")

    path = session_meta.create_session_meta("s-tool-selection-types")
    flags = _read_meta(path)["feature_flags"]

    assert flags["TOPSAILAI_INPUT_PIPE_ENABLED"] is True
    assert flags["TOPSAILAI_ENABLE_SESSION_TEE_OUT"] is True
    assert flags["TOPSAILAI_ENABLE_SESSION_LOCK"] is False
    assert flags["TOPSAILAI_ENABLED_TOOLS"] == "cmd_tool"


def test_create_session_meta_records_instance_scoped_exclusion_separately(monkeypatch):
    """The per-agent exclusion is recorded independently of the process-wide one.

    ``TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS`` removes tools from a single
    agent instance, while ``TOPSAILAI_DISABLED_TOOLS`` removes them from the
    process-wide registry. Recording only one of them would make a session
    whose tools were narrowed by the instance-scoped variable look identical
    to a session that was never narrowed at all.
    """
    monkeypatch.setenv("TOPSAILAI_DISABLED_TOOLS", "ssh_tool")
    monkeypatch.setenv("TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS", "agent_tool;human_tool")

    path = session_meta.create_session_meta("s-tool-selection-instance")
    flags = _read_meta(path)["feature_flags"]

    assert flags["TOPSAILAI_DISABLED_TOOLS"] == "ssh_tool"
    assert flags["TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS"] == "agent_tool;human_tool"


def test_create_session_meta_without_agent():
    path = session_meta.create_session_meta("s-002")
    assert path is not None
    meta = _read_meta(path)
    assert meta["session_id"] == "s-002"
    assert meta["agent_name"] == ""
    assert meta["model_name"] == ""


def test_create_session_meta_hostname_resolution_failure_is_best_effort(monkeypatch, caplog):
    monkeypatch.setattr(session_meta.socket, "gethostname", Mock(side_effect=OSError("hostname unavailable")))

    path = session_meta.create_session_meta("s-hostname-error")

    assert path is not None
    assert _read_meta(path)["hostname"] == ""
    matching = [record for record in caplog.records if "hostname unavailable" in record.getMessage()]
    assert len(matching) == 1
    assert matching[0].exc_info
    assert matching[0].exc_info[0] is OSError
    assert matching[0].exc_info[1] is not None
    assert matching[0].exc_info[2] is not None


def test_create_session_meta_empty_hostname_is_best_effort(monkeypatch, caplog):
    monkeypatch.setattr(session_meta.socket, "gethostname", Mock(return_value=""))

    path = session_meta.create_session_meta("s-hostname-empty")

    assert path is not None
    assert _read_meta(path)["hostname"] == ""
    assert "Hostname resolution returned an empty value" in caplog.text


def test_create_session_meta_whitespace_hostname_is_best_effort(monkeypatch, caplog):
    monkeypatch.setattr(session_meta.socket, "gethostname", Mock(return_value=" \t\n"))

    path = session_meta.create_session_meta("s-hostname-whitespace")

    assert path is not None
    assert _read_meta(path)["hostname"] == ""
    assert "Hostname resolution returned an empty value" in caplog.text


def test_create_session_meta_preserves_hostname_and_filename(monkeypatch):
    hostname = "主机名-" + ("x" * 128)
    monkeypatch.setattr(session_meta.socket, "gethostname", Mock(return_value=hostname))

    path = session_meta.create_session_meta("s-hostname-unicode")

    assert path.endswith(f"s-hostname-unicode.{os.getpid()}.session.meta")
    assert hostname not in os.path.basename(path)
    assert _read_meta(path)["hostname"] == hostname


def test_update_session_meta_status():
    session_meta.create_session_meta("s-003")
    session_meta.update_session_meta_status("completed", "s-003")

    path = session_meta.get_session_meta_path("s-003")
    meta = _read_meta(path)
    assert meta["status"] == "completed"
    assert meta["end_ts"] is not None


def test_update_session_meta_field():
    session_meta.create_session_meta("s-004")
    session_meta.update_session_meta_field("model_name", "new-model", "s-004")

    path = session_meta.get_session_meta_path("s-004")
    meta = _read_meta(path)
    assert meta["model_name"] == "new-model"


def test_update_session_meta_field_missing_file_is_best_effort(tmp_path):
    session_meta.update_session_meta_field("model_name", "x", "nonexistent-session")


def test_cleanup_removes_old_files(monkeypatch):
    # Create files with old and recent mtimes
    old_path = session_meta.get_session_meta_path("old")
    recent_path = session_meta.get_session_meta_path("recent")

    session_meta.create_session_meta("old")
    session_meta.create_session_meta("recent")

    old_time = time.time() - 10 * 86400
    os.utime(old_path, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(activity_probe=MagicMock(can_clean=MagicMock(return_value=True)))

    assert not os.path.exists(old_path)
    assert os.path.exists(recent_path)


def test_cleanup_enforces_max_count(monkeypatch):
    paths = []
    for i in range(5):
        session_meta.create_session_meta(f"max-{i}")
        path = session_meta.get_session_meta_path(f"max-{i}")
        # stagger mtimes so sort order is deterministic
        os.utime(path, (time.time() - i, time.time() - i))
        paths.append(path)

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "0")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "2")

    session_meta.cleanup_session_meta_files(activity_probe=MagicMock(can_clean=MagicMock(return_value=True)))

    remaining = [p for p in paths if os.path.exists(p)]
    assert len(remaining) == 2
    # newest files survive
    assert remaining == paths[:2]


def test_atomic_write_is_atomic(tmp_path):
    path = str(tmp_path / "atomic.meta")
    session_meta._atomic_write(path, {"key": "value"})
    assert _read_meta(path)["key"] == "value"


def test_finalize_on_exit_marks_interrupted():
    path = session_meta.create_session_meta("s-atexit")
    session_meta._finalize_on_exit(path)

    meta = _read_meta(path)
    assert meta["status"] == "interrupted"
    assert meta["end_ts"] is not None


def test_finalize_on_exit_does_not_overwrite_completed():
    path = session_meta.create_session_meta("s-atexit-done")
    session_meta.update_session_meta_status("completed", "s-atexit-done")
    session_meta._finalize_on_exit(path)

    meta = _read_meta(path)
    assert meta["status"] == "completed"


def test_create_session_meta_best_effort_on_failure(monkeypatch, tmp_path):
    # Simulate a write failure by making _atomic_write raise.
    def _failing_atomic_write(path, data):
        raise OSError("simulated write failure")

    monkeypatch.setattr(session_meta, "_atomic_write", _failing_atomic_write)
    result = session_meta.create_session_meta("s-fail")
    assert result is None


def test_safe_session_meta_decorator_suppresses_exceptions(caplog):
    @session_meta.safe_session_meta
    def _failing_func():
        raise RuntimeError("intentional failure")

    result = _failing_func()
    assert result is None
    assert "intentional failure" in caplog.text
    assert "_failing_func" in caplog.text


def test_safe_session_meta_decorator_returns_value():
    @session_meta.safe_session_meta
    def _success_func():
        return "ok"

    assert _success_func() == "ok"

def test_atomic_write_removes_partial_tmp_on_failure(monkeypatch, tmp_path):
    """A failed atomic write must not leave a stale .tmp residue behind."""
    path = str(tmp_path / "atomic-fail.meta")
    tmp_path_file = path + ".tmp"

    # Simulate ENOSPC: the temp file is created but the write fails.
    def _failing_fsync(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", _failing_fsync)

    session_meta._atomic_write(path, {"key": "value"})

    assert not os.path.exists(tmp_path_file)
    assert not os.path.exists(path)


def test_atomic_write_removes_partial_tmp_when_replace_fails(monkeypatch, tmp_path):
    """A failure during os.replace must also clean up the temp file."""
    path = str(tmp_path / "atomic-replace-fail.meta")
    tmp_path_file = path + ".tmp"

    def _failing_replace(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", _failing_replace)

    session_meta._atomic_write(path, {"key": "value"})

    assert not os.path.exists(tmp_path_file)
    assert not os.path.exists(path)


def test_cleanup_preserves_uncertain_tmp_files(monkeypatch):
    """Incomplete ownership evidence must be retained regardless of age."""
    session_meta.create_session_meta("tmp-orphan")
    tmp_path = session_meta.get_session_meta_path("tmp-orphan") + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fd:
        fd.write("{partial")

    old_time = time.time() - 10 * 86400
    os.utime(tmp_path, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files()

    assert os.path.exists(tmp_path)


def test_cleanup_keeps_recent_tmp_files(monkeypatch):
    """Recent orphaned *.session.meta.tmp files are not pruned."""
    session_meta.create_session_meta("tmp-recent")
    tmp_path = session_meta.get_session_meta_path("tmp-recent") + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fd:
        fd.write("{partial")

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files()

    assert os.path.exists(tmp_path)


def test_cleanup_batches_session_observations(monkeypatch):
    """Cleanup asks the production probe for all candidate sessions at once."""
    paths = []
    for session_id in ("batch-a", "batch-b"):
        path = session_meta.create_session_meta(session_id)
        old_time = time.time() - 10 * 86400
        os.utime(path, (old_time, old_time))
        paths.append(path)

    class BatchProbe(session_meta.SessionActivityProbe):
        """Record the batch request while returning controlled observations."""

        def __init__(self):
            self.calls = []

        def observe_many(self, session_ids, home=None):
            self.calls.append(session_ids)
            states = {
                "batch-a": session_meta.ActivityState.STOPPED,
                "batch-b": session_meta.ActivityState.RUNNING,
            }
            return {
                session_id: MagicMock(state=states[session_id])
                for session_id in session_ids
            }

    probe = BatchProbe()
    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(activity_probe=probe)

    assert probe.calls == [("batch-a", "batch-b")]
    assert not os.path.exists(paths[0])
    assert os.path.exists(paths[1])


def test_cleanup_observes_retention_and_count_candidates_once(monkeypatch):
    """Combined retention and count policies share one batch authorization."""
    now = time.time()
    for index, session_id in enumerate(("old", "excess", "kept")):
        path = session_meta.create_session_meta(session_id)
        age_days = 10 if session_id == "old" else 0
        timestamp = now - (age_days * 86400) + index
        os.utime(path, (timestamp, timestamp))

    class BatchProbe(session_meta.SessionActivityProbe):
        """Record the single authorization batch and stop every owner."""

        def __init__(self):
            self.calls = []

        def observe_many(self, session_ids, home=None):
            self.calls.append(session_ids)
            return {
                session_id: MagicMock(state=session_meta.ActivityState.STOPPED)
                for session_id in session_ids
            }

    probe = BatchProbe()
    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "1")

    session_meta.cleanup_session_meta_files(activity_probe=probe)

    assert probe.calls == [("excess", "old")]
    assert not os.path.exists(session_meta.get_session_meta_path("old"))
    assert not os.path.exists(session_meta.get_session_meta_path("excess"))
    assert os.path.exists(session_meta.get_session_meta_path("kept"))


def test_cleanup_preserves_metadata_replaced_after_observation(monkeypatch):
    """A target identity change after authorization prevents its deletion."""
    path = session_meta.create_session_meta("replaced")
    old_time = time.time() - 10 * 86400
    os.utime(path, (old_time, old_time))
    probe = MagicMock(can_clean=MagicMock(return_value=True))
    original = session_meta._cleanable_sessions

    def replace_after_observation(paths, activity_probe):
        """Replace the authorized target before deletion revalidation."""
        decisions = original(paths, activity_probe)
        replacement = path + ".replacement"
        with open(replacement, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"session_id": "replaced", "pid": os.getpid()}))
        os.replace(replacement, path)
        return decisions

    monkeypatch.setattr(session_meta, "_cleanable_sessions", replace_after_observation)
    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(activity_probe=probe)

    assert os.path.exists(path)


@pytest.mark.parametrize(
    ("elapsed", "expected_logs"),
    ((4.999, 0), (5.0, 0), (5.001, 1)),
)
def test_cleanup_logs_critical_only_above_five_seconds(
    monkeypatch, caplog, elapsed, expected_logs
):
    """Slow cleanup emits one actionable CRITICAL log above the boundary."""
    clock = iter((100.0, 100.0 + elapsed))
    monkeypatch.setattr(qos_tool.time, "perf_counter", lambda: next(clock))
    caplog.set_level("CRITICAL", logger=session_meta.logger.name)

    session_meta.cleanup_session_meta_files()

    records = [
        record
        for record in caplog.records
        if record.name == session_meta.logger.name
        and record.levelname == "CRITICAL"
    ]
    assert len(records) == expected_logs
    if expected_logs:
        message = records[0].getMessage()
        assert "Session metadata cleanup exceeded startup latency threshold" in message
        assert "elapsed: 5.001s" in message
        assert "threshold: 5s" in message


def test_create_session_meta_writes_category(caplog):
    """Creation stores a valid session category without an error log."""
    path = session_meta.create_session_meta("s-category", category="agent")
    assert _read_meta(path)["category"] == "agent"
    assert not [record for record in caplog.records if record.levelno == logging.ERROR]


def test_create_session_meta_category_defaults_to_empty():
    """Creation defaults the session category to an empty string."""
    path = session_meta.create_session_meta("s-category-default")
    assert _read_meta(path)["category"] == ""


@pytest.mark.parametrize("category", ["Agent", "chat x", "chat-x", "聊天", "agent\n"])
def test_create_session_meta_rejects_invalid_category(caplog, category):
    """Invalid categories are empty and logged with their original value."""
    path = session_meta.create_session_meta("s-category-invalid", category=category)
    assert _read_meta(path)["category"] == ""
    records = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(records) == 1
    assert repr(category)[1:-1] in records[0].getMessage()


def test_legacy_meta_without_category_is_not_backfilled():
    """Updating legacy metadata does not add the optional category field."""
    path = session_meta.get_session_meta_path("s-category-legacy")
    legacy = {"status": "running", "session_name": ""}
    with open(path, "w", encoding="utf-8") as fd:
        json.dump(legacy, fd)

    session_meta.update_session_meta_field("session_name", "renamed", "s-category-legacy")
    session_meta.update_session_meta_status("completed", "s-category-legacy")

    result = _read_meta(path)
    assert result.get("category", "") == ""
    assert "category" not in result


def test_legacy_meta_read_does_not_modify_bytes():
    """Reading legacy metadata without category leaves its bytes unchanged."""
    path = session_meta.get_session_meta_path("s-category-read-only")
    with open(path, "wb") as fd:
        fd.write(b'{"status":"running","session_name":""}')
    before = open(path, "rb").read()

    result = session_meta._read_meta(path)

    assert result.get("category", "") == ""
    assert "category" not in result
    assert open(path, "rb").read() == before


def test_category_survives_name_and_end_updates():
    """Name and terminal updates preserve the creation category."""
    path = session_meta.create_session_meta("s-category-updates", category="agent")
    session_meta.update_session_meta_field("session_name", "renamed", "s-category-updates")
    session_meta.update_session_meta_status("completed", "s-category-updates")
    result = _read_meta(path)
    assert result["category"] == "agent"


def _write_artifact(meta_path, suffix, content="artifact"):
    """Create one diagnostic artifact next to a session metadata file."""
    base = meta_path[: -len(f".{session_meta.META_EXTENSION}")]
    path = f"{base}.{suffix}"
    with open(path, "w", encoding="utf-8") as fd:
        fd.write(content)
    return path


def test_cleanup_removes_artifacts_with_authorized_metadata(monkeypatch):
    """An authorized removal reclaims the metadata and its diagnostic artifacts."""
    path = session_meta.create_session_meta("artifact-owner")
    stdout_path = _write_artifact(path, "stdout")
    events_path = _write_artifact(path, "events")
    old_time = time.time() - 10 * 86400
    for target in (path, stdout_path, events_path):
        os.utime(target, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(
        activity_probe=MagicMock(can_clean=MagicMock(return_value=True))
    )

    assert not os.path.exists(path)
    assert not os.path.exists(stdout_path)
    assert not os.path.exists(events_path)


def test_cleanup_retains_artifacts_of_running_session(monkeypatch):
    """A session that is still running keeps its metadata and artifacts."""
    path = session_meta.create_session_meta("artifact-running")
    stdout_path = _write_artifact(path, "stdout")
    events_path = _write_artifact(path, "events")
    old_time = time.time() - 10 * 86400
    for target in (path, stdout_path, events_path):
        os.utime(target, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(
        activity_probe=MagicMock(can_clean=MagicMock(return_value=False))
    )

    assert os.path.exists(path)
    assert os.path.exists(stdout_path)
    assert os.path.exists(events_path)


def test_cleanup_retains_artifacts_when_metadata_identity_changed(monkeypatch):
    """A replaced metadata file must not authorize artifact removal."""
    path = session_meta.create_session_meta("artifact-replaced")
    stdout_path = _write_artifact(path, "stdout")
    old_time = time.time() - 10 * 86400
    for target in (path, stdout_path):
        os.utime(target, (old_time, old_time))
    probe = MagicMock(can_clean=MagicMock(return_value=True))
    original = session_meta._cleanable_sessions

    def replace_after_observation(paths, activity_probe):
        """Replace the authorized target before deletion revalidation."""
        decisions = original(paths, activity_probe)
        replacement = path + ".replacement"
        with open(replacement, "w", encoding="utf-8") as stream:
            stream.write(json.dumps({"session_id": "artifact-replaced", "pid": os.getpid()}))
        os.replace(replacement, path)
        return decisions

    monkeypatch.setattr(session_meta, "_cleanable_sessions", replace_after_observation)
    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(activity_probe=probe)

    assert os.path.exists(path)
    assert os.path.exists(stdout_path)


def test_remove_session_artifacts_skips_symlink_and_directory(tmp_path):
    """Only regular files are reclaimed; a symlink or directory is left alone."""
    path = session_meta.create_session_meta("artifact-shapes")
    base = path[: -len(f".{session_meta.META_EXTENSION}")]
    target = tmp_path / "outside.txt"
    target.write_text("outside", encoding="utf-8")
    link_path = f"{base}.stdout"
    os.symlink(str(target), link_path)
    dir_path = f"{base}.events"
    os.mkdir(dir_path)

    removed = session_meta._remove_session_artifacts(path)

    assert removed == []
    assert os.path.islink(link_path)
    assert target.read_text(encoding="utf-8") == "outside"
    assert os.path.isdir(dir_path)


def test_remove_session_artifacts_is_idempotent_for_missing_files():
    """A missing artifact is not an error and nothing is reported as removed."""
    path = session_meta.create_session_meta("artifact-missing")

    assert session_meta._remove_session_artifacts(path) == []


def test_cleanup_reclaims_stats_with_authorized_metadata(monkeypatch):
    """Stats is an owner record, so it must be reclaimed with its metadata."""
    path = session_meta.create_session_meta("artifact-stats")
    stats_path = _write_artifact(path, "stats.jsonl")
    old_time = time.time() - 10 * 86400
    for target in (path, stats_path):
        os.utime(target, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(
        activity_probe=MagicMock(can_clean=MagicMock(return_value=True))
    )

    assert not os.path.exists(path)
    assert not os.path.exists(stats_path)


def test_stats_removal_leaves_no_orphan_owner_record():
    """Removing metadata and stats together must not create an orphan PID."""
    from topsailai.workspace.folder_constants import FOLDER_WORKSPACE_TASK

    path = session_meta.create_session_meta("artifact-no-orphan")
    stats_path = _write_artifact(path, "stats.jsonl")

    session_meta._remove_session_artifacts(path)
    os.remove(path)

    assert not os.path.exists(stats_path)
    leftovers = [
        name for name in os.listdir(FOLDER_WORKSPACE_TASK)
        if name.startswith("artifact-no-orphan.")
    ]
    assert leftovers == []


def test_stats_artifact_is_declared_for_reclamation():
    """The artifact inventory must name stats so cleanup cannot leave it behind."""
    assert "stats.jsonl" in session_meta.ARTIFACT_SUFFIXES


def _write_owner_record(session_id, pid, suffix, age_days=30, content="record"):
    """Create one owner record with a controlled modification time."""
    path = os.path.join(
        session_meta.FOLDER_WORKSPACE_TASK, f"{session_id}.{pid}.session.{suffix}"
    )
    with open(path, "w", encoding="utf-8") as fd:
        fd.write(content)
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def _stopped_probe():
    """Return a probe that authorizes every session."""
    return MagicMock(can_clean=MagicMock(return_value=True))


def test_orphan_cleanup_removes_expired_stats_without_metadata():
    """A session whose metadata is gone still has its expired stats reclaimed."""
    stats_path = _write_owner_record("orphan-stats", 4242, "stats.jsonl")

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert removed == [stats_path]
    assert not os.path.exists(stats_path)


def test_orphan_cleanup_preserves_fresh_record_during_startup_window():
    """A session writes stats before metadata, so a fresh record is not an orphan."""
    fresh_path = _write_owner_record("orphan-fresh", 4243, "stats.jsonl", age_days=0)

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert removed == []
    assert os.path.exists(fresh_path)


def test_orphan_cleanup_skips_session_that_still_owns_metadata():
    """A session with metadata belongs to the metadata cleanup, not to this one."""
    meta_path = session_meta.create_session_meta("orphan-with-meta")
    stats_path = _write_owner_record("orphan-with-meta", 4244, "stats.jsonl")
    old_time = time.time() - 30 * 86400
    os.utime(meta_path, (old_time, old_time))

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert removed == []
    assert os.path.exists(meta_path)
    assert os.path.exists(stats_path)


def test_orphan_cleanup_retains_records_of_unauthorized_session():
    """A session the probe refuses to authorize keeps every record."""
    stats_path = _write_owner_record("orphan-running", 4245, "stats.jsonl")
    probe = MagicMock(can_clean=MagicMock(return_value=False))

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=probe, retention_days=7
    )

    assert removed == []
    assert os.path.exists(stats_path)


def test_orphan_cleanup_retains_socket_endpoint(monkeypatch):
    """A socket endpoint is owned by its channel, so cleanup never removes it.

    The endpoint is bound in a short dedicated directory because ``sun_path``
    is limited to 107 bytes: a runner basetemp can exceed that on its own, and
    the failure would then be an environment limit rather than the cleanup
    behaviour under test. The module folder is still redirected to that same
    directory, so the real inventory scan and the real socket stay inside the
    assertion boundary.

    The directory is created under ``/tmp`` explicitly rather than through the
    default temporary root, because ``tempfile.mkdtemp`` honours ``TMPDIR`` and
    an inherited long ``TMPDIR`` would reintroduce the same path-length coupling
    this test is meant to avoid. The measured length is asserted so a future
    layout change reports the real cause instead of a kernel-level ``OSError``.
    """
    short_dir = tempfile.mkdtemp(prefix="sm-", dir=_SHORT_TEMP_ROOT)
    monkeypatch.setattr(session_meta, "FOLDER_WORKSPACE_TASK", short_dir)
    sock_path = os.path.join(short_dir, "orphan-socket.4246.session.sock")
    sock_path_bytes = len(sock_path.encode("utf-8"))
    assert sock_path_bytes <= _MAX_SUN_PATH_BYTES, (
        f"socket path is {sock_path_bytes} bytes, over the AF_UNIX limit of "
        f"{_MAX_SUN_PATH_BYTES}: {sock_path}"
    )
    endpoint = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bound = False
    try:
        endpoint.bind(sock_path)
        bound = True
        old_time = time.time() - 30 * 86400
        os.utime(sock_path, (old_time, old_time))

        removed = session_meta.cleanup_orphan_session_files(
            activity_probe=_stopped_probe(), retention_days=7
        )

        assert removed == []
        assert os.path.exists(sock_path)
    finally:
        endpoint.close()
        # Only unlink a path this test actually created; otherwise a failed
        # bind would be masked by a FileNotFoundError from the cleanup itself.
        if bound:
            os.unlink(sock_path)
        os.rmdir(short_dir)


def test_orphan_cleanup_is_disabled_by_zero_retention():
    """A zero retention disables the cleanup instead of deleting everything."""
    stats_path = _write_owner_record("orphan-disabled", 4247, "stats.jsonl")

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=0
    )

    assert removed == []
    assert os.path.exists(stats_path)


def test_orphan_cleanup_retains_symlink_and_its_target(tmp_path):
    """A symlink is not a regular owner record and its target is never touched."""
    target = tmp_path / "outside.txt"
    target.write_text("outside", encoding="utf-8")
    link_path = os.path.join(
        session_meta.FOLDER_WORKSPACE_TASK, "orphan-link.4248.session.stats.jsonl"
    )
    os.symlink(str(target), link_path)
    old_time = time.time() - 30 * 86400
    os.utime(link_path, (old_time, old_time), follow_symlinks=False)

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert removed == []
    assert os.path.islink(link_path)
    assert target.read_text(encoding="utf-8") == "outside"


def test_orphan_cleanup_ignores_names_outside_the_owner_pattern():
    """A name the framework does not produce is never a cleanup candidate."""
    stray_path = os.path.join(
        session_meta.FOLDER_WORKSPACE_TASK, "orphan-stray.session.unknown"
    )
    with open(stray_path, "w", encoding="utf-8") as fd:
        fd.write("stray")
    old_time = time.time() - 30 * 86400
    os.utime(stray_path, (old_time, old_time))

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert removed == []
    assert os.path.exists(stray_path)


def test_orphan_cleanup_retains_record_replaced_after_observation(monkeypatch):
    """A record rewritten after the inventory pass must not be deleted."""
    stats_path = _write_owner_record("orphan-replaced", 4249, "stats.jsonl")
    original = session_meta._cleanable_session_ids

    def replace_after_observation(session_ids, activity_probe):
        """Rewrite the candidate before deletion revalidation."""
        decisions = original(session_ids, activity_probe)
        with open(stats_path, "w", encoding="utf-8") as fd:
            fd.write("rewritten")
        return decisions

    monkeypatch.setattr(
        session_meta, "_cleanable_session_ids", replace_after_observation
    )

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert removed == []
    assert os.path.exists(stats_path)


def test_orphan_cleanup_observes_all_sessions_in_one_batch():
    """Every orphan session is observed once, not once per record."""
    for index in range(3):
        _write_owner_record(f"orphan-batch-{index}", 4300 + index, "stats.jsonl")
        _write_owner_record(f"orphan-batch-{index}", 4300 + index, "events")

    class BatchProbe:
        """Record batch calls and authorize every session."""

        def __init__(self):
            self.calls = []

        def observe_many(self, session_ids, home=None):
            """Return a stopped observation for each requested session."""
            self.calls.append(tuple(session_ids))
            return {
                session_id: MagicMock(state=session_meta.ActivityState.STOPPED)
                for session_id in session_ids
            }

        def can_clean(self, session_id):
            """Fail the test if per-session observation is used."""
            raise AssertionError("per-session observation must not be used")

    probe = BatchProbe()
    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=probe, retention_days=7
    )

    assert len(probe.calls) == 1
    assert len(probe.calls[0]) == 3
    assert len(removed) == 6


def test_orphan_cleanup_removes_every_expired_record_of_one_session():
    """All expired owner records of an orphan session are reclaimed together."""
    stats_path = _write_owner_record("orphan-multi", 4400, "stats.jsonl")
    events_path = _write_owner_record("orphan-multi", 4400, "events")
    flag_path = _write_owner_record("orphan-multi", 4400, "agent2llm_interrupt.flag")

    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    )

    assert sorted(removed) == sorted([stats_path, events_path, flag_path])
    for path in (stats_path, events_path, flag_path):
        assert not os.path.exists(path)


def test_orphan_cleanup_returns_empty_when_directory_has_no_orphan():
    """An empty task directory is not an error and reports nothing removed."""
    assert session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe(), retention_days=7
    ) == []


def test_orphan_cleanup_uses_configured_retention(monkeypatch):
    """The configured retention days decide whether a record is expired."""
    stats_path = _write_owner_record("orphan-config", 4500, "stats.jsonl", age_days=3)
    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")

    assert session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe()
    ) == []
    assert os.path.exists(stats_path)

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "1")
    removed = session_meta.cleanup_orphan_session_files(
        activity_probe=_stopped_probe()
    )

    assert removed == [stats_path]
    assert not os.path.exists(stats_path)


def _write_task_artifact(session_id, pid, suffix, age_days=30):
    """Create one task artifact sharing the metadata owner prefix."""
    path = os.path.join(
        session_meta.FOLDER_WORKSPACE_TASK,
        f"{session_id}.{pid}.topsailai.1700000000.123456{suffix}",
    )
    with open(path, "w", encoding="utf-8") as fd:
        fd.write("artifact")
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_cleanup_reclaims_task_artifacts_with_the_metadata(monkeypatch):
    """Task artifacts share the owner prefix, so they expire with the metadata."""
    meta_path = session_meta.create_session_meta("task-reclaim")
    pid = os.getpid()
    task_path = _write_task_artifact("task-reclaim", pid, ".task")
    stdout_path = _write_task_artifact("task-reclaim", pid, ".task.stdout")
    old_time = time.time() - 10 * 86400
    os.utime(meta_path, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(activity_probe=_stopped_probe())

    assert not os.path.exists(meta_path)
    assert not os.path.exists(task_path)
    assert not os.path.exists(stdout_path)


def test_cleanup_preserves_task_artifacts_of_another_pid(monkeypatch):
    """Only the removed metadata's own owner prefix is reclaimed."""
    meta_path = session_meta.create_session_meta("task-shared")
    own_pid = os.getpid()
    foreign_pid = own_pid + 1
    foreign_path = _write_task_artifact("task-shared", foreign_pid, ".task.stdout")
    old_time = time.time() - 10 * 86400
    os.utime(meta_path, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(activity_probe=_stopped_probe())

    assert not os.path.exists(meta_path)
    assert os.path.exists(foreign_path)


def test_cleanup_preserves_task_artifacts_when_metadata_is_unauthorized(monkeypatch):
    """An unauthorized session keeps both its metadata and its task artifacts."""
    meta_path = session_meta.create_session_meta("task-unauthorized")
    pid = os.getpid()
    stdout_path = _write_task_artifact("task-unauthorized", pid, ".task.stdout")
    old_time = time.time() - 10 * 86400
    os.utime(meta_path, (old_time, old_time))

    monkeypatch.setenv("TOPSAILAI_SESSION_META_RETENTION_DAYS", "7")
    monkeypatch.setenv("TOPSAILAI_SESSION_META_MAX_COUNT", "0")

    session_meta.cleanup_session_meta_files(
        activity_probe=MagicMock(can_clean=MagicMock(return_value=False))
    )

    assert os.path.exists(meta_path)
    assert os.path.exists(stdout_path)


def test_owner_prefix_rejects_unexpected_metadata_names():
    """An unexpected name must not produce a prefix that matches other files."""
    assert session_meta._owner_prefix_from_meta("/tmp/abc.123.session.meta") == "abc.123."
    assert session_meta._owner_prefix_from_meta("/tmp/bad.meta") is None
    assert session_meta._owner_prefix_from_meta("/tmp/x.1.session.meta.tmp") is None


def test_create_session_meta_initializes_runtime_fields():
    """New metadata exposes additive runtime fields with explicit units."""
    path = session_meta.create_session_meta("s-runtime-new")

    meta = _read_meta(path)
    assert meta["started_at"] is None
    assert meta["ended_at"] is None
    assert meta["wall_seconds"] == 0.0
    assert meta["active_seconds"] == 0.0
    assert meta["waiting_seconds"] == 0.0
    assert meta["turn_count"] == 0


def test_legacy_session_meta_without_runtime_fields_still_loads():
    """Read an old metadata shape without migrating or rejecting it."""
    path = session_meta.get_session_meta_path("s-runtime-legacy")
    legacy = {"version": 1, "session_id": "s-runtime-legacy", "status": "running"}
    session_meta._atomic_write(path, legacy)

    assert session_meta._read_meta(path) == legacy
    assert session_meta.read_session_meta_status("s-runtime-legacy") == "running"
    assert _read_meta(path) == legacy


def test_terminal_status_merges_final_runtime_values():
    """Write terminal state and final runtime values in one metadata transaction."""
    session_meta.create_session_meta("s-runtime-finished")
    runtime = {
        "started_at": "2026-12-28T00:00:00",
        "ended_at": "2026-12-28T00:00:07",
        "wall_seconds": 7.0,
        "active_seconds": 3.0,
        "waiting_seconds": 4.0,
        "turn_count": 2,
        "state": "completed",
    }

    session_meta.update_session_meta_status(
        "completed", "s-runtime-finished", runtime=runtime,
    )

    meta = _read_meta(session_meta.get_session_meta_path("s-runtime-finished"))
    assert meta["status"] == "completed"
    for field in session_meta._RUNTIME_FIELDS:
        assert meta[field] == runtime[field]
