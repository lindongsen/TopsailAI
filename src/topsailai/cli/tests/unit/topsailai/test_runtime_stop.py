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
        graceful_enrich=lambda items, home: [item.__setitem__("workspace_status", "running") for item in items],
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
                  enrich=None, collect=None, deliverer=None, sender=None,
                  strict=True):
    """Invoke run_stop in one stop mode with every seam replaced by a fake."""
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
        session_id, pid, "/tmp/home", json_mode, graceful=strict,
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


def test_default_stop_prefers_graceful_delivery(capsys):
    """Automatic mode uses /exit when both graceful preconditions hold."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True, error_code=None, bytes_written=6))
    rows = [_row(200)]
    code, sent = _run_graceful(
        rows, 200, deliverer=deliverer, strict=False,
    )
    assert code == 0
    assert sent == []
    deliverer.assert_called_once()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["delivery_state"] == "pipe_written"
    assert receipt["response"]["graceful"] is True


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


def test_graceful_stop_refuses_busy_session_without_signalling(capsys):
    """Strict graceful mode returns a busy-session refusal without signalling."""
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


def test_graceful_stop_refuses_nonwaiting_agent_without_signalling(capsys):
    """Strict graceful mode returns a nonwaiting refusal without signalling."""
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


def test_graceful_stop_reports_delivery_failure_without_signalling(capsys):
    """Strict graceful mode returns a failed write without signalling."""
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


def test_normalize_defaults_to_automatic_graceful_first_mode():
    """Without the flag the request uses automatic graceful-first behavior."""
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


# ---------------------------------------------------------------------------
# ``--all``: stop every verified instance of one session
# ---------------------------------------------------------------------------


def _run_all(rows, *, session_id=SESSION, json_mode=True, graceful=False,
             sender=None, identity_probe=_identity,
             absence_probe=lambda pid: True,
             relation_probe=lambda pid, path: True,
             enrich=None, collect=None, deliverer=None):
    """Invoke run_stop in batch mode with every seam replaced by a fake."""
    sent = []

    def default_sender(target, sig):
        sent.append((target.pid, sig))
        return "pidfd"

    def default_enrich(items, home):
        for item in items:
            item["workspace_status"] = "input" if graceful else "running"

    def default_collect(items):
        return {item["filename"]: {"status": "idle", "error_code": None,
                                   "message": None} for item in items}

    code = run_stop(
        session_id, None, "/tmp/home", json_mode, graceful=graceful,
        all_pids=True,
        discover=lambda task_dir: rows,
        identity_probe=identity_probe,
        absence_probe=absence_probe,
        relation_probe=relation_probe,
        bound_signal_sender=sender or default_sender,
        graceful_enrich=enrich or default_enrich,
        graceful_collect=collect or default_collect,
        graceful_deliverer=deliverer,
    )
    return code, sent


def test_all_stops_the_manager_and_every_task_agent(capsys):
    """One invocation stops every verified instance of the session."""
    rows = [_row(200), _row(300, is_task=True), _row(400, is_task=True)]
    code, sent = _run_all(rows)
    assert code == 0
    assert sorted(sent) == [(200, signal.SIGTERM), (300, signal.SIGTERM),
                            (400, signal.SIGTERM)]
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True
    assert receipt["action"] == "stop"
    assert receipt["delivery_state"] == "signal_sent"
    assert receipt["response"]["all"] is True
    assert receipt["response"]["total"] == 3
    assert receipt["response"]["stopped"] == 3
    assert receipt["response"]["failed"] == 0
    assert receipt["response"]["unverified"] is False
    assert [item["pid"] for item in receipt["response"]["targets"]] == [300, 400, 200]


def test_all_stops_task_agents_before_the_session_process(capsys):
    """Task agents go first, because each holds the session lock.

    A task agent holds the lock while it runs, so releasing it first is what
    lets a later graceful stop of the manager pass its own gate.
    """
    rows = [_row(200), _row(300, is_task=True), _row(400, is_task=True)]
    code, sent = _run_all(rows)
    assert code == 0
    assert [pid for pid, _ in sent] == [300, 400, 200]


def test_all_ignores_rows_of_another_session(capsys):
    """A sibling session's live process is never authorized by this session."""
    rows = [_row(200), _row(300, session_id="other-sess")]
    code, sent = _run_all(rows)
    assert code == 0
    assert sent == [(200, signal.SIGTERM)]
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["response"]["total"] == 1


def test_all_reports_no_live_instance(capsys):
    """An empty candidate set is a rejection, never a successful no-op."""
    code, sent = _run_all([])
    assert code == 3
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["error_code"] == "target_not_alive"
    assert receipt["delivery_state"] == "not_delivered"


def test_all_reports_an_unverifiable_instance(capsys):
    """An unprovable identity is reported as uncertain, not as absence."""
    rows = [_row(200)]
    code, sent = _run_all(rows, identity_probe=lambda pid: None,
                          absence_probe=lambda pid: False)
    assert code == 3
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "target_identity_unavailable"


def test_all_marks_a_partial_failure_and_never_exits_zero(capsys):
    """A batch that stopped some instances must not report overall success."""
    rows = [_row(200), _row(300, is_task=True)]

    def sender(target, sig):
        if target.pid == 300:
            raise WorkspaceKillError("target_changed")
        return "pidfd"

    code, sent = _run_all(rows, sender=sender)
    assert code == 3
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["exit_code"] == 3
    assert receipt["delivery_state"] == "partial"
    assert receipt["error_code"] == "partial_failure"
    assert receipt["response"]["stopped"] == 1
    assert receipt["response"]["failed"] == 1
    assert "Stopped 1 of 2" in receipt["message"]


def test_all_reports_the_most_severe_failure_code(capsys):
    """A capability gap is not hidden behind a target rejection."""
    rows = [_row(200), _row(300, is_task=True)]

    def sender(target, sig):
        if target.pid == 300:
            raise WorkspaceKillError("safe_signal_unsupported")
        raise WorkspaceKillError("target_changed")

    code, _ = _run_all(rows, sender=sender)
    assert code == 5
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["exit_code"] == 5


def test_all_reports_the_first_failure_when_every_target_fails(capsys):
    """A total failure names one cause instead of a partial classification."""
    rows = [_row(200), _row(300, is_task=True)]

    def sender(target, sig):
        raise WorkspaceKillError("target_changed")

    code, _ = _run_all(rows, sender=sender)
    assert code == 3
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "target_changed"
    assert receipt["delivery_state"] == "not_delivered"


def test_all_graceful_delivers_exit_to_every_instance(capsys):
    """A batch graceful stop writes /exit and never signals."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True, error_code=None, bytes_written=6))
    rows = [_row(200), _row(300, is_task=True)]
    code, sent = _run_all(rows, graceful=True, deliverer=deliverer)
    assert code == 0
    assert sent == []
    assert deliverer.call_count == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["delivery_state"] == "pipe_written"
    assert receipt["response"]["graceful"] is True
    assert receipt["response"]["stopped"] == 2


def test_all_graceful_addresses_each_rows_own_stdout_kind(capsys):
    """Each target is delivered to the kind its own evidence came from."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True, error_code=None, bytes_written=6))
    rows = [_row(200), _row(300, is_task=True)]
    _run_all(rows, graceful=True, deliverer=deliverer)
    kinds = {call.kwargs["is_task"] for call in deliverer.call_args_list}
    assert kinds == {True, False}


def test_all_graceful_refusal_does_not_signal(capsys):
    """Strict batch mode reports a refused cooperative exit without signalling."""
    from unittest.mock import Mock

    deliverer = Mock(return_value=Mock(ok=True))
    rows = [_row(200)]

    def enrich(items, home):
        for item in items:
            item["workspace_status"] = "running"

    code, sent = _run_all(rows, graceful=True, enrich=enrich, deliverer=deliverer)
    assert code == 3
    assert sent == []
    deliverer.assert_not_called()
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["response"]["targets"][0]["error_code"] == "graceful_agent_not_waiting"


def test_all_mixed_strict_graceful_results_report_partial(capsys):
    """Strict batch state is partial when one target fails and another gets /exit."""
    from unittest.mock import Mock

    deliverer = Mock(side_effect=[Mock(ok=False, error_code="endpoint_missing"),
                                  Mock(ok=True, bytes_written=6)])
    rows = [_row(200), _row(300, is_task=True)]
    code, sent = _run_all(rows, graceful=True, deliverer=deliverer)
    assert code == 4
    assert sent == []
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["delivery_state"] == "partial"
    assert receipt["response"]["targets"][0]["delivery_state"] == "not_delivered"
    assert receipt["response"]["targets"][1]["delivery_state"] == "pipe_written"
    assert receipt["response"]["targets"][0]["error_code"] == "graceful_delivery_failed"


def test_all_text_mode_prints_each_target_and_a_summary(capsys):
    """Text mode names every target, so a partial batch is visible."""
    rows = [_row(200), _row(300, is_task=True)]
    code, _ = _run_all(rows, json_mode=False)
    assert code == 0
    out = capsys.readouterr().out
    assert "PID=200" in out
    assert "PID=300" in out
    assert "Stopped 2 of 2" in out


def test_all_text_mode_reports_a_partial_batch_on_stderr(capsys):
    """A partial batch is an error line, not an informational one."""
    rows = [_row(200), _row(300, is_task=True)]

    def sender(target, sig):
        if target.pid == 300:
            raise WorkspaceKillError("target_changed")
        return "pidfd"

    code, _ = _run_all(rows, json_mode=False, sender=sender)
    assert code == 3
    captured = capsys.readouterr()
    assert "[ERROR]" in captured.err
    assert "Stopped 1 of 2" in captured.err


def test_all_rejects_a_pid_at_the_execution_boundary(capsys):
    """The mutual exclusion is enforced even when normalize is bypassed."""
    rows = [_row(200)]
    code = run_stop(
        SESSION, 200, "/tmp/home", True, all_pids=True,
        discover=lambda task_dir: rows,
        identity_probe=_identity,
        absence_probe=lambda pid: True,
        relation_probe=lambda pid, path: True,
        bound_signal_sender=lambda target, sig: "pidfd",
    )
    assert code == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "usage_error"
    assert "mutually exclusive" in receipt["message"]


def test_normalize_accepts_all_for_stop():
    """``--all`` replaces the PID selector and reaches the request."""
    request = normalize(build_parser().parse_intermixed_args(
        ["stop", "-s", SESSION, "--all"]))
    assert isinstance(request, RuntimeStopRequest)
    assert request.all_pids is True
    assert request.pid is None


def test_normalize_accepts_all_with_graceful():
    """The two stop modifiers compose."""
    request = normalize(build_parser().parse_intermixed_args(
        ["stop", "-s", SESSION, "--all", "--graceful"]))
    assert request.all_pids is True
    assert request.graceful is True


def test_normalize_defaults_all_to_false():
    """A single stop keeps its exact-PID contract."""
    request = normalize(build_parser().parse_intermixed_args(
        ["stop", "-s", SESSION, "-p", "1"]))
    assert request.all_pids is False


@pytest.mark.parametrize("argv", [
    ["stop", "-s", SESSION, "--all", "-p", "1"],
    ["stop", "-s", SESSION, "--all", "--is-task"],
    ["stop", "--all"],
])
def test_normalize_rejects_invalid_all_combinations(argv):
    """A batch forbids a PID, a global kind override, and a missing session."""
    with pytest.raises(RuntimeUsageError):
        normalize(build_parser().parse_intermixed_args(argv))


@pytest.mark.parametrize("argv", [
    ["send", "-s", SESSION, "-p", "1", "-m", "hi", "--all"],
    ["btw", "-s", SESSION, "-p", "1", "-m", "hi", "--all"],
    ["control", "heartbeat", "-s", SESSION, "-p", "1", "--all"],
    ["logs", "-s", SESSION, "-p", "1", "--all"],
    ["info", "-s", SESSION, "-p", "1", "--all"],
])
def test_normalize_rejects_all_outside_stop(argv):
    """A stop selector passed to another action is rejected, not ignored."""
    with pytest.raises(RuntimeUsageError):
        normalize(build_parser().parse_intermixed_args(argv))
