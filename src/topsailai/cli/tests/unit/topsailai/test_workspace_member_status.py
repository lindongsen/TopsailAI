"""Pin that a member row's status comes from its own process, never its manager.

Author: DawsonLin

A session pipe is created lazily by the input reader, so a live member that has
not reached its input wait owns no pipe file at all. A task row's
``session_pid`` is its parent manager, so a status probe that consults that
field reports a working member as ``input`` whenever its manager waits. These
tests assert the composed display path, because ``is_session_pipe_open`` itself
behaves as designed in both the broken and the fixed implementation.
"""

import os
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

from cli_topsailai import formatting, session_driver


@pytest.fixture
def isolated(monkeypatch):
    """Isolate driver observation from the real host."""
    monkeypatch.setattr(session_driver, "observe_driver", Mock(return_value=None))


def _wait_alive(pid, timeout=5.0):
    """Wait until *pid* is visible in the process table."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.isdir(os.path.join(os.sep, "proc", str(pid))):
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def manager_holding_pipe(tmp_path):
    """Create a manager that holds its own session pipe, as a waiting agent does.

    The FIFO is opened non-blocking for reading, which is the state the input
    reader holds while it waits, so ``is_process_holding_file`` sees the
    descriptor in ``/proc/<pid>/fd``.
    """
    session_id = "wa-member-status"
    manager_pid = os.getpid()
    pipe_path = tmp_path / f"{session_id}.{manager_pid}.session.pipe"
    os.mkfifo(pipe_path)
    fd = os.open(pipe_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        yield session_id, manager_pid, str(pipe_path)
    finally:
        os.close(fd)


@pytest.fixture
def live_member():
    """Start a live child that owns no session pipe, as a working member does."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert _wait_alive(child.pid), "member process never appeared"
        yield child.pid
    finally:
        child.kill()
        child.wait()


def _member_row(tmp_path, session_id, manager_pid, member_pid):
    """Build the task row discovery produces for a member process."""
    stdout_path = tmp_path / f"{session_id}.{member_pid}.task.stdout"
    stdout_path.write_text("")
    return {
        "filename": stdout_path.name,
        "path": str(stdout_path),
        "session_id": session_id,
        "pid": member_pid,
        "session_pid": manager_pid,
        "is_task": True,
        "ctime": time.time(),
    }


def test_member_is_running_while_manager_waits(
        isolated, tmp_path, manager_holding_pipe, live_member):
    """A live member with no pipe of its own must not inherit ``input``."""
    session_id, manager_pid, _pipe = manager_holding_pipe
    row = _member_row(tmp_path, session_id, manager_pid, live_member)

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert row["workspace_status"] == "running"


def test_manager_row_still_reports_input(
        isolated, tmp_path, manager_holding_pipe):
    """The fix must not stop a genuinely waiting manager from reporting ``input``."""
    session_id, manager_pid, pipe_path = manager_holding_pipe
    row = {
        "filename": os.path.basename(pipe_path),
        "path": pipe_path,
        "session_id": session_id,
        "pid": manager_pid,
        "session_pid": manager_pid,
        "is_task": False,
        "ctime": time.time(),
    }

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert row["workspace_status"] == "input"


def test_status_probe_is_asked_about_the_rows_own_pid(
        isolated, tmp_path, manager_holding_pipe, live_member, monkeypatch):
    """The probe must receive the row's own PID as its session PID."""
    session_id, manager_pid, _pipe = manager_holding_pipe
    row = _member_row(tmp_path, session_id, manager_pid, live_member)
    probed = []
    real_probe = formatting.is_session_pipe_open

    def recording_probe(file_info):
        probed.append(file_info.get("session_pid"))
        return real_probe(file_info)

    monkeypatch.setattr(formatting, "is_session_pipe_open", recording_probe)

    formatting.enrich_workspace_rows([row], str(tmp_path))

    assert probed == [live_member], (
        "the status probe must be asked about the row's own PID, "
        f"not its parent; probed {probed}"
    )
