"""Unit tests for the runtime stop subcommand.

Author: DawsonLin

The command must reuse the workspace-kill evidence chain, so these tests pin the
contract that matters: a PID is signalled only when it is a verified live
instance of the requested session, and every refusal is classified instead of
being reported as a successful stop.
"""

import json
import os
import signal

import pytest

from cli_topsailai.runtime_cli import RuntimeUsageError, build_parser, normalize
from cli_topsailai.runtime_stop import RuntimeStopRequest, run_stop
from cli_topsailai.workspace_kill_cli import KillTarget, WorkspaceKillError


SESSION = "stop-sess"


def _row(pid, *, session_id=SESSION, is_task=False, filename=None):
    """Build one discovered row with the filename that proves its ownership."""
    if filename is None:
        if is_task:
            filename = f"{session_id}.{pid}.t1.task.stdout"
        else:
            filename = f"{session_id}.{pid}.session.stdout"
    return {
        "session_id": session_id,
        "pid": pid,
        "is_task": is_task,
        "filename": filename,
        "path": f"/tmp/task/{filename}",
    }


def _identity(pid):
    """Return a stable start token so the target binds to one instance."""
    return (pid, 1000 + pid)


def _run(rows, pid, *, session_id=SESSION, json_mode=True, sender=None,
         identity_probe=_identity, absence_probe=lambda pid: True,
         relation_probe=lambda pid, path: True, capsys=None):
    """Invoke run_stop with every seam replaced by a deterministic fake."""
    sent = []

    def default_sender(target, sig):
        sent.append((target.pid, sig))
        return "pidfd"

    code = run_stop(
        session_id, pid, "/tmp/home", json_mode,
        discover=lambda task_dir: rows,
        identity_probe=identity_probe,
        absence_probe=absence_probe,
        relation_probe=relation_probe,
        bound_signal_sender=sender or default_sender,
    )
    return code, sent


def test_stop_signals_the_requested_task_agent(capsys):
    """A task agent PID is signalled even though it writes only .task.stdout."""
    rows = [_row(200, is_task=False), _row(300, is_task=True)]
    code, sent = _run(rows, 300, capsys=capsys)
    assert code == 0
    assert sent == [(300, signal.SIGTERM)]
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True
    assert receipt["action"] == "stop"
    assert receipt["pid"] == 300
    assert receipt["delivery_state"] == "signal_sent"
    assert receipt["response"]["binding"] == "pidfd"
    assert receipt["response"]["exit_confirmed"] is False


def test_stop_signals_the_manager(capsys):
    """The session process is reachable through the same selector."""
    rows = [_row(200), _row(300, is_task=True)]
    code, sent = _run(rows, 200, capsys=capsys)
    assert code == 0
    assert sent == [(200, signal.SIGTERM)]


def test_stop_rejects_a_pid_of_another_session(capsys):
    """A live PID of a different session is a mismatch, never a signal."""
    rows = [_row(200, session_id="other-sess")]
    code, sent = _run(rows, 200, capsys=capsys)
    assert code == 3
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "target_not_alive"
    assert receipt["delivery_state"] == "not_delivered"


def test_stop_rejects_a_dead_pid(capsys):
    """A PID that no live instance carries is reported as a mismatch."""
    rows = [_row(200)]
    code, sent = _run(rows, 999, capsys=capsys)
    assert code == 3
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "pid_mismatch"
    assert receipt["message"] == (
        "The requested PID is not a live instance of this session"
    )


def test_stop_never_signals_its_own_process(capsys):
    """The caller's own PID is not a signal-eligible target."""
    rows = [_row(os.getpid())]
    code, sent = _run(rows, os.getpid(), capsys=capsys)
    assert code == 3
    assert sent == []


def test_stop_rejects_an_unverifiable_identity(capsys):
    """An instance whose identity cannot be proven is refused, not signalled."""
    rows = [_row(200)]
    code, sent = _run(
        rows, 200, capsys=capsys,
        identity_probe=lambda pid: None,
        absence_probe=lambda pid: False,
    )
    assert code == 3
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "target_identity_unavailable"


def test_stop_rejects_a_process_that_lost_its_file(capsys):
    """A process that no longer holds its stdout file is not the instance."""
    rows = [_row(200)]
    code, sent = _run(rows, 200, capsys=capsys,
                      relation_probe=lambda pid, path: False)
    assert code == 3
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "target_identity_unavailable"


def test_stop_reports_the_weaker_binding(capsys):
    """A fallback sender must not be reported as a pidfd guarantee."""
    rows = [_row(200)]
    code, sent = _run(rows, 200, capsys=capsys,
                      sender=lambda target, sig: "identity_recheck")
    assert code == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["response"]["binding"] == "identity_recheck"
    assert "residual PID-reuse race" in receipt["message"]


def test_stop_reports_a_changed_target(capsys):
    """A target that changed before delivery is a classified refusal."""
    rows = [_row(200)]

    def sender(target, sig):
        raise WorkspaceKillError("target_changed")

    code, _ = _run(rows, 200, capsys=capsys, sender=sender)
    assert code == 3
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "target_changed"


def test_stop_reports_an_unsupported_platform(capsys):
    """A capability gap exits 5 so a retry is not attempted blindly."""
    rows = [_row(200)]

    def sender(target, sig):
        raise WorkspaceKillError("safe_signal_unsupported")

    code, _ = _run(rows, 200, capsys=capsys, sender=sender)
    assert code == 5
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "safe_signal_unsupported"


def test_stop_reports_a_delivery_failure(capsys):
    """An OS error during delivery exits 4 and never claims success."""
    rows = [_row(200)]

    def sender(target, sig):
        raise OSError("boom")

    code, _ = _run(rows, 200, capsys=capsys, sender=sender)
    assert code == 4
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "signal_failed"
    assert receipt["ok"] is False


def test_stop_rejects_an_invalid_session(capsys):
    """An identifier that cannot name a process is a usage error."""
    code, sent = _run([], 200, session_id="../escape", capsys=capsys)
    assert code == 2
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "usage_error"


def test_stop_text_mode_success(capsys):
    """Text mode names the PID, generation and binding without claiming exit."""
    rows = [_row(200)]
    code, sent = _run(rows, 200, json_mode=False, capsys=capsys)
    assert code == 0
    out = capsys.readouterr().out
    assert "PID=200" in out
    assert "binding=pidfd" in out
    assert "exit is not confirmed" in out


def test_stop_text_mode_failure(capsys):
    """Text mode reports the classified message on stderr."""
    rows = [_row(200)]
    code, _ = _run(rows, 999, json_mode=False, capsys=capsys)
    assert code == 3
    err = capsys.readouterr().err
    assert "Cannot stop session" in err
    assert "not a live instance" in err


@pytest.mark.parametrize("argv", [
    ["stop", "-s", SESSION, "-p", "1"],
])
def test_normalize_accepts_stop(argv):
    """The parser produces a stop request for the two selectors."""
    request = normalize(build_parser().parse_intermixed_args(argv))
    assert isinstance(request, RuntimeStopRequest)
    assert request.session_id == SESSION
    assert request.pid == 1


@pytest.mark.parametrize("argv", [
    ["stop", "-s", SESSION],
    ["stop", "-p", "1"],
    ["stop", "-s", SESSION, "-p", "1", "-m", "hi"],
    ["stop", "-s", SESSION, "-p", "1", "--timeout", "3"],
    ["stop", "-s", SESSION, "-p", "1", "--is-task"],
    ["stop", "-s", SESSION, "-p", "1", "-n", "5"],
    ["stop", "-s", SESSION, "-p", "1", "--stdin"],
    ["stop", "-s", SESSION, "-p", "1", "extra"],
])
def test_normalize_rejects_stop_extras(argv):
    """Every option that belongs to another action is rejected, not ignored."""
    with pytest.raises(RuntimeUsageError):
        normalize(build_parser().parse_intermixed_args(argv))


def test_stop_reuses_the_shared_candidate_collector():
    """The PID selector must not carry a second copy of the evidence chain."""
    from cli_topsailai import workspace_kill_cli

    assert hasattr(workspace_kill_cli, "_collect_candidates")
    assert hasattr(workspace_kill_cli, "_resolve_target_by_pid")
    # The generation path still exists and still selects by generation.
    assert hasattr(workspace_kill_cli, "_resolve_target")


def _run_graceful(rows, pid, *, session_id=SESSION, json_mode=True,
                  enrich=None, collect=None, deliverer=None, sender=None):
    """Invoke run_stop in graceful mode with every seam replaced by a fake."""
    sent = []

    def default_sender(target, sig):
        sent.append((target.pid, sig))
        return "pidfd"

    def default_enrich(items, home):
        for item in items:
            item["workspace_status"] = "input"

    def default_collect(items):
        return {item["filename"]: {"status": "idle", "error_code": None,
                                   "message": None} for item in items}

    code = run_stop(
        session_id, pid, "/tmp/home", json_mode, graceful=True,
        discover=lambda task_dir: rows,
        identity_probe=_identity,
        absence_probe=lambda pid: True,
        relation_probe=lambda pid, path: True,
        bound_signal_sender=sender or default_sender,
        graceful_enrich=enrich or default_enrich,
        graceful_collect=collect or default_collect,
        graceful_deliverer=deliverer,
    )
    return code, sent


def test_graceful_stop_delivers_exit_without_signalling(capsys):
    """A cooperative stop writes /exit and never sends a signal."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True, error_code=None, bytes_written=6))
    rows = [_row(200), _row(300, is_task=True)]
    code, sent = _run_graceful(rows, 300, deliverer=deliverer)
    assert code == 0
    # A graceful request must never signal, because the caller asked the agent
    # to leave on its own.
    assert sent == []
    deliverer.assert_called_once()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True
    assert receipt["action"] == "stop"
    assert receipt["delivery_state"] == "pipe_written"
    assert receipt["response"]["graceful"] is True
    assert receipt["response"]["message"] == "/exit"
    assert receipt["response"]["exit_confirmed"] is False
    assert receipt["response"]["session_status"] == "idle"
    assert receipt["response"]["agent_status"] == "input"


def test_graceful_stop_addresses_the_task_stdout_kind(capsys):
    """A member is delivered to as a task agent, not as a session process.

    The transport cannot find a task agent while it looks for the session kind,
    so the kind the evidence came from must reach the deliverer.
    """
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True, error_code=None, bytes_written=6))
    rows = [_row(200), _row(300, is_task=True)]
    _run_graceful(rows, 300, deliverer=deliverer)
    assert deliverer.call_args.kwargs["is_task"] is True


def test_graceful_stop_addresses_the_session_stdout_kind(capsys):
    """A manager is delivered to as a session process."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True, error_code=None, bytes_written=6))
    rows = [_row(200), _row(300, is_task=True)]
    _run_graceful(rows, 200, deliverer=deliverer)
    assert deliverer.call_args.kwargs["is_task"] is False


def test_graceful_stop_refuses_a_busy_session(capsys):
    """A processing lock refuses, because a task currently holds the session."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True))
    rows = [_row(200)]
    code, sent = _run_graceful(
        rows, 200, deliverer=deliverer,
        collect=lambda items: {item["filename"]: {"status": "processing",
                                                  "error_code": None,
                                                  "message": None}
                               for item in items},
    )
    assert code == 3
    assert sent == []
    deliverer.assert_not_called()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "graceful_session_busy"


def test_graceful_stop_refuses_an_agent_not_waiting(capsys):
    """A running agent refuses, because a delivered line would not be consumed."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True))
    rows = [_row(200)]

    def enrich(items, home):
        for item in items:
            item["workspace_status"] = "running"

    code, sent = _run_graceful(rows, 200, enrich=enrich, deliverer=deliverer)
    assert code == 3
    assert sent == []
    deliverer.assert_not_called()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "graceful_agent_not_waiting"


def test_graceful_stop_reports_a_delivery_failure(capsys):
    """A failed write is exit 4 and never a success receipt."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=False, error_code="endpoint_missing"))
    rows = [_row(200)]
    code, sent = _run_graceful(rows, 200, deliverer=deliverer)
    assert code == 4
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["error_code"] == "graceful_delivery_failed"
    assert "endpoint_missing" in receipt["message"]


def test_graceful_stop_rejects_an_unknown_pid_before_observation(capsys):
    """A PID that no live instance carries is rejected before any state read."""
    from unittest.mock import Mock

    enrich = Mock()
    collect = Mock()
    deliverer = Mock()
    rows = [_row(200)]
    code, sent = _run_graceful(rows, 999, enrich=enrich, collect=collect,
                               deliverer=deliverer)
    assert code == 3
    assert sent == []
    enrich.assert_not_called()
    collect.assert_not_called()
    deliverer.assert_not_called()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "pid_mismatch"


def test_normalize_accepts_graceful_for_stop():
    """The flag is a stop modifier and reaches the request."""
    request = normalize(build_parser().parse_intermixed_args(
        ["stop", "-s", SESSION, "-p", "1", "--graceful"]))
    assert isinstance(request, RuntimeStopRequest)
    assert request.graceful is True


def test_normalize_defaults_graceful_to_false():
    """Without the flag the request keeps its SIGTERM contract."""
    request = normalize(build_parser().parse_intermixed_args(
        ["stop", "-s", SESSION, "-p", "1"]))
    assert request.graceful is False


@pytest.mark.parametrize("argv", [
    ["send", "-s", SESSION, "-p", "1", "-m", "hi", "--graceful"],
    ["btw", "-s", SESSION, "-p", "1", "-m", "hi", "--graceful"],
    ["control", "heartbeat", "-s", SESSION, "-p", "1", "--graceful"],
    ["logs", "-s", SESSION, "-p", "1", "--graceful"],
    ["info", "-s", SESSION, "-p", "1", "--graceful"],
])
def test_normalize_rejects_graceful_outside_stop(argv):
    """A stop modifier passed to another action is rejected, not ignored."""
    with pytest.raises(RuntimeUsageError):
        normalize(build_parser().parse_intermixed_args(argv))
