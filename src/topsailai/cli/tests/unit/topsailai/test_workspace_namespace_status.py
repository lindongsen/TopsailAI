"""Pin the workspace status of a session running inside a PID namespace.

Author: DawsonLin

A sandboxed agent records the PID of its own namespace, and on the host that
number can name an unrelated live process. The recorded PID therefore proves
nothing about liveness or about the session pipe, while the caller-visible
owner resolved from the evidence file and the control socket does. These tests
assert the composed display path, because ``is_session_pipe_open`` itself
behaves as designed in both the broken and the fixed implementation.
"""

from unittest.mock import Mock

import pytest

from cli_topsailai import formatting, log_files, session_driver
from cli_topsailai.process_liveness import ProcessState


@pytest.fixture
def isolated(monkeypatch):
    """Isolate driver observation from the real host."""
    monkeypatch.setattr(session_driver, "observe_driver", Mock(return_value=None))


def _row(tmp_path, session_id="wa-sandbox", pid=11, is_task=False):
    """Build the session stdout row discovery produces for a sandboxed agent."""
    stdout_path = tmp_path / f"{session_id}.{pid}.session.stdout"
    stdout_path.write_text("")
    return {
        "filename": stdout_path.name,
        "path": str(stdout_path),
        "session_id": session_id,
        "pid": pid,
        "session_pid": pid,
        "is_task": is_task,
        "ctime": 1700000000.0,
    }


def test_sandbox_row_reports_input_from_resolved_host_pid(
        isolated, tmp_path, monkeypatch):
    """The resolved host PID holding the pipe makes the row INPUT, not RUN.

    The recorded PID is alive on this host (an unrelated kernel thread), so the
    liveness probe alone would report RUN. Only the resolved owner holds the
    session pipe, which is the state that means the agent waits for input.
    """
    row = _row(tmp_path)
    pipe_path = str(tmp_path / "wa-sandbox.11.session.pipe")
    monkeypatch.setattr(formatting, "pid_state", Mock(return_value=ProcessState.ALIVE))
    monkeypatch.setattr(
        formatting, "resolve_namespace_host_pid",
        Mock(return_value=2253467),
    )
    monkeypatch.setattr(
        log_files, "is_process_holding_file",
        Mock(side_effect=lambda pid, path: pid == 2253467 and path == pipe_path),
    )

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert row["workspace_status"] == "input"
    assert row["workspace_pid"] == 2253467
    assert row["workspace_display_pid"] == 11


def test_sandbox_row_stays_running_when_host_pid_is_unproven(
        isolated, tmp_path, monkeypatch):
    """An unprovable namespace identity keeps the recorded PID and RUN."""
    row = _row(tmp_path)
    monkeypatch.setattr(formatting, "pid_state", Mock(return_value=ProcessState.ALIVE))
    monkeypatch.setattr(formatting, "resolve_namespace_host_pid", Mock(return_value=None))
    monkeypatch.setattr(
        log_files, "is_process_holding_file", Mock(return_value=False))

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert row["workspace_status"] == "running"
    assert row["workspace_pid"] == 11
    assert row["workspace_display_pid"] == 11


def test_normal_row_keeps_its_recorded_pid(isolated, tmp_path, monkeypatch):
    """A host process resolves to itself, so its row is unchanged."""
    row = _row(tmp_path, session_id="wa-normal", pid=4242)
    pipe_path = str(tmp_path / "wa-normal.4242.session.pipe")
    monkeypatch.setattr(formatting, "pid_state", Mock(return_value=ProcessState.ALIVE))
    monkeypatch.setattr(
        formatting, "resolve_namespace_host_pid",
        Mock(side_effect=lambda pid, session_id, path: pid),
    )
    monkeypatch.setattr(
        log_files, "is_process_holding_file",
        Mock(side_effect=lambda pid, path: pid == 4242 and path == pipe_path),
    )

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert row["workspace_status"] == "input"
    assert row["workspace_pid"] == 4242
    assert row["workspace_display_pid"] == 4242


def test_dead_row_never_resolves_a_namespace_pid(isolated, tmp_path, monkeypatch):
    """A dead recorded PID stays idle and pays no resolution cost."""
    row = _row(tmp_path)
    resolver = Mock(return_value=2253467)
    monkeypatch.setattr(formatting, "pid_state", Mock(return_value=ProcessState.DEAD))
    monkeypatch.setattr(formatting, "resolve_namespace_host_pid", resolver)

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert row["workspace_status"] == "idle"
    assert row["workspace_pid"] is None
    resolver.assert_not_called()
