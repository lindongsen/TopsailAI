"""Tests for exact process-instance workspace termination.

Author: DawsonLin
"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from cli_topsailai import core
from cli_topsailai.workspace_kill_cli import (
    KillTarget,
    WorkspaceKillError,
    _resolve_target,
    _signal_bound,
    run_workspace_kill_cli,
)


@pytest.fixture
def rows(tmp_path):
    """Return one exact ordinary session row with a concrete evidence path."""
    path = tmp_path / "workspace" / "task" / "session-123.1234.session.stdout"
    path.parent.mkdir(parents=True)
    path.write_text("log")
    return [{
        "session_id": "session-123", "pid": 1234, "session_pid": 1234,
        "filename": path.name, "path": str(path), "is_task": False,
    }]


def invoke(tmp_path, rows, sender, argv=None, *, identity_probe=None,
           relation_probe=None):
    """Run the command with isolated discovery and process-identity seams."""
    discover = Mock(return_value=rows)
    kwargs = {
        "home_resolver": lambda: str(tmp_path), "discover": discover,
        "bound_signal_sender": sender,
        "identity_probe": identity_probe or (lambda pid: (pid, 77)),
        "relation_probe": relation_probe or (lambda pid, path: True),
        "absence_probe": lambda pid: False,
    }
    code = run_workspace_kill_cli(
        argv or ["session-123", "--generation", "77"], **kwargs,
    )
    discover.assert_called_once_with(str(Path(tmp_path) / "workspace" / "task"))
    return code


def test_kill_signals_exact_verified_instance(tmp_path, rows):
    """A matching generation and evidence relation authorize one signal."""
    sender = Mock()
    assert invoke(tmp_path, rows, sender) == 0
    target, sig = sender.call_args.args
    # The target now also carries the row filename the lock-state collector
    # answers under, so the assertion states the complete resolved identity.
    assert target == KillTarget(
        1234, 77, (1234, 77), "session-123.1234.session.stdout",
    )
    assert sig == 15


@pytest.mark.parametrize("session_id", ["", ".", "..", "../outside", "a/b", "a\\b", "nul\0id"])
def test_invalid_session_is_rejected_before_discovery(tmp_path, session_id):
    """Invalid identifiers cannot reach discovery or signaling."""
    discover = Mock()
    sender = Mock()
    assert run_workspace_kill_cli(
        [session_id, "-g", "77"], home_resolver=lambda: str(tmp_path),
        discover=discover, bound_signal_sender=sender,
    ) == 2
    discover.assert_not_called()
    sender.assert_not_called()


@pytest.mark.parametrize("argv", [
    ["session-123"], ["session-123", "-g", "0"],
    ["session-123", "-g", "-1"], ["session-123", "-g", "x"],
    ["session-123", "-g", "77", "-g", "78"],
])
def test_generation_is_required_and_strict(tmp_path, argv):
    """A bare PID/session selector never authorizes termination."""
    sender = Mock()
    assert run_workspace_kill_cli(argv, home_resolver=lambda: str(tmp_path),
                                  discover=Mock(), bound_signal_sender=sender) == 2
    sender.assert_not_called()


def test_stale_generation_is_rejected_without_signal(tmp_path, rows):
    """A queued request for an older process generation fails closed."""
    sender = Mock()
    assert invoke(tmp_path, rows, sender,
                  ["session-123", "-g", "76"]) == 3
    sender.assert_not_called()


def test_reused_pid_without_original_evidence_is_rejected(tmp_path, rows):
    """A live process that does not hold the historical stdout is not the owner."""
    sender = Mock()
    assert invoke(tmp_path, rows, sender, relation_probe=lambda pid, path: False) == 3
    sender.assert_not_called()


def test_unavailable_identity_evidence_is_rejected(tmp_path, rows):
    """Unreadable immutable identity evidence is uncertainty, not absence."""
    sender = Mock()
    assert invoke(tmp_path, rows, sender, identity_probe=lambda pid: None) == 3
    sender.assert_not_called()


def test_one_live_instance_among_historical_rows_is_selected(tmp_path, rows):
    """Authoritatively absent historical rows do not make one live run ambiguous."""
    old = dict(rows[0], pid=1233,
               filename="session-123.1233.session.stdout",
               path=str(tmp_path / "workspace/task/session-123.1233.session.stdout"))
    sender = Mock()
    discover = Mock(return_value=[old, rows[0]])
    code = run_workspace_kill_cli(
        ["session-123", "-g", "77"],
        home_resolver=lambda: str(tmp_path), discover=discover,
        identity_probe=lambda pid: (pid, 77) if pid == 1234 else None,
        absence_probe=lambda pid: pid == 1233,
        relation_probe=lambda pid, path: True,
        bound_signal_sender=sender,
    )
    assert code == 0
    assert sender.call_args.args[0].pid == 1234


def test_multiple_verified_live_instances_are_rejected(tmp_path, rows):
    """No newest-row heuristic selects among concurrent live executions."""
    second = dict(rows[0], pid=1235,
                  filename="session-123.1235.session.stdout",
                  path=str(tmp_path / "workspace/task/session-123.1235.session.stdout"))
    sender = Mock()
    assert invoke(tmp_path, [rows[0], second], sender) == 3
    sender.assert_not_called()


def test_signal_bound_revalidates_identity_after_pidfd_open(monkeypatch):
    """An identity change between selection and signaling sends no signal."""
    sent = Mock()
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", lambda pid: 9,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.close", Mock())
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal", sent,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli._process_identity",
                        lambda pid: (pid, 78))
    with pytest.raises(WorkspaceKillError, match="target_changed"):
        _signal_bound(KillTarget(1234, 77, (1234, 77)), 15)
    sent.assert_not_called()


def test_signal_bound_uses_pidfd(monkeypatch):
    """The successful signal is bound to the opened immutable process handle."""
    sent = Mock()
    closed = Mock()
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", lambda pid: 9,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.close", closed)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal", sent,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli._process_identity",
                        lambda pid: (pid, 77))
    _signal_bound(KillTarget(1234, 77, (1234, 77)), 15)
    sent.assert_called_once_with(9, 15)
    closed.assert_called_once_with(9)


def test_core_forwards_workspace_kill_options(monkeypatch):
    """The public dispatcher preserves generation and JSON arguments."""
    called = {}

    def fake(argv):
        called["argv"] = argv
        return 7

    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.run_workspace_kill_cli", fake)
    with pytest.raises(SystemExit) as error:
        core.main(["workspace", "kill", "session-123", "-g", "77", "--json"])
    assert error.value.code == 7
    assert called["argv"] == ["session-123", "-g", "77", "--json"]


def test_public_workspace_kill_help_advertises_contract(capsys):
    """Public help exposes both generation binding and JSON output offline."""
    with pytest.raises(SystemExit) as error:
        core.main(["workspace", "kill", "--help"])
    assert error.value.code == 0
    output = capsys.readouterr().out
    assert "usage: topsailai workspace kill" in output
    assert "--generation" in output and "--json" in output


def test_json_receipt_reports_verified_generation(tmp_path, rows, capsys):
    """A successful receipt identifies the exact generation signaled."""
    sender = Mock()
    code = invoke(tmp_path, rows, sender,
                  ["session-123", "-g", "77", "--json"])
    assert code == 0
    output = capsys.readouterr().out
    assert output.count("\n") == 1
    payload = json.loads(output)
    assert payload["pid"] == 1234
    assert payload["delivery_state"] == "signal_sent"
    assert payload["response"]["generation"] == 77
    assert payload["response"]["exit_confirmed"] is False


def test_json_target_failure_is_one_receipt(tmp_path, rows, capsys):
    """A stale remote selector remains parseable and sends no signal."""
    sender = Mock()
    assert invoke(tmp_path, rows, sender,
                  ["session-123", "-g", "76", "--json"]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "generation_mismatch"
    assert payload["delivery_state"] == "not_delivered"
    sender.assert_not_called()


def test_plain_mode_reports_generation(tmp_path, rows, capsys):
    """Human output identifies the process generation used for authorization."""
    assert invoke(tmp_path, rows, Mock()) == 0
    captured = capsys.readouterr()
    assert "PID=1234, generation=77" in captured.out
    assert captured.err == ""


def test_generation_value_named_json_does_not_enable_json_mode(tmp_path, capsys):
    """An invalid generation value cannot change the requested output format."""
    code = run_workspace_kill_cli(
        ["session-123", "-g", "--json"],
        home_resolver=lambda: str(tmp_path), discover=Mock(),
        bound_signal_sender=Mock(),
    )

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "generation" in captured.err


def test_capability_failure_message_is_derived_from_error_code(tmp_path, rows, capsys):
    """A capability gap must not be reported as a target-selection failure."""
    def unsupported(target, sig):
        raise WorkspaceKillError("safe_signal_unsupported")

    assert invoke(tmp_path, rows, unsupported,
                  ["session-123", "-g", "77", "--json"]) == 5
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "safe_signal_unsupported"
    assert payload["message"] != "No exact verified session target"
    assert "signal" in payload["message"]
    # The target was resolved, so the receipt must not deny its existence.
    assert payload["pid"] == 1234


def test_target_failure_message_names_the_real_reason(tmp_path, rows, capsys):
    """Each classified target rejection states its own cause."""
    assert invoke(tmp_path, rows, Mock(),
                  ["session-123", "-g", "76", "--json"]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "generation_mismatch"
    assert "generation" in payload["message"]
    assert payload["message"] != "No exact verified session target"


def test_plain_mode_capability_failure_uses_the_derived_message(tmp_path, rows, capsys):
    """Human output carries the same derived message as the JSON receipt."""
    def unsupported(target, sig):
        raise WorkspaceKillError("safe_signal_unsupported")

    assert invoke(tmp_path, rows, unsupported) == 5
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "No exact verified session target" not in captured.err
    assert "signal" in captured.err


def test_signal_bound_falls_back_when_interpreter_lacks_pidfd(monkeypatch):
    """A missing interpreter binding degrades instead of failing closed."""
    killed = Mock()
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", None,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal",
                        None, raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.kill", killed)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli._process_identity",
                        lambda pid: (pid, 77))
    assert _signal_bound(KillTarget(1234, 77, (1234, 77)), 15) == "identity_recheck"
    killed.assert_called_once_with(1234, 15)


def test_signal_bound_fallback_revalidates_identity_before_kill(monkeypatch):
    """The degraded path still refuses a process whose identity changed."""
    killed = Mock()
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", None,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal",
                        None, raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.kill", killed)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli._process_identity",
                        lambda pid: (pid, 78))
    with pytest.raises(WorkspaceKillError, match="target_changed"):
        _signal_bound(KillTarget(1234, 77, (1234, 77)), 15)
    killed.assert_not_called()


def test_signal_bound_reports_pidfd_binding(monkeypatch):
    """The preferred path names the stronger binding it actually obtained."""
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", lambda pid: 9,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.close", Mock())
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal",
                        Mock(), raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli._process_identity",
                        lambda pid: (pid, 77))
    assert _signal_bound(KillTarget(1234, 77, (1234, 77)), 15) == "pidfd"


def test_json_receipt_reports_the_binding_used(tmp_path, rows, capsys):
    """The receipt states which guarantee was obtained, not an implied one."""
    assert invoke(tmp_path, rows, lambda target, sig: "identity_recheck",
                  ["session-123", "-g", "77", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["response"]["binding"] == "identity_recheck"
    assert "residual" in payload["message"]


def test_json_receipt_reports_pidfd_binding(tmp_path, rows, capsys):
    """A pidfd delivery is reported as the atomic binding."""
    assert invoke(tmp_path, rows, lambda target, sig: "pidfd",
                  ["session-123", "-g", "77", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["response"]["binding"] == "pidfd"
    assert "pidfd" in payload["message"]


def test_signal_bound_fallback_reports_vanished_process(monkeypatch):
    """A process that exits between the identity check and the kill is reported."""
    def gone(pid, sig):
        raise ProcessLookupError(pid)

    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", None,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal",
                        None, raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.kill", gone)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli._process_identity",
                        lambda pid: (pid, 77))
    with pytest.raises(WorkspaceKillError, match="target_changed"):
        _signal_bound(KillTarget(1234, 77, (1234, 77)), 15)


def test_signal_bound_reports_unsupported_when_no_kill_exists(monkeypatch):
    """An environment with no delivery primitive at all is a capability gap."""
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.pidfd_open", None,
                        raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.signal.pidfd_send_signal",
                        None, raising=False)
    monkeypatch.setattr("cli_topsailai.workspace_kill_cli.os.kill", None)
    with pytest.raises(WorkspaceKillError, match="safe_signal_unsupported"):
        _signal_bound(KillTarget(1234, 77, (1234, 77)), 15)


# --- PID selector -----------------------------------------------------------
#
# The generation is the process start token in clock ticks, so processes that
# start within the same tick share one generation. A manager and the members it
# spawns in the same instant therefore collide, and the generation selector
# refuses that set. The PID selector exists for exactly that case, so the tests
# below pin both halves: the collision is real, and the PID resolves it.


@pytest.fixture
def sibling_rows(tmp_path):
    """Return two live rows of one session that share one process generation.

    This is the shape a team manager and a member it spawns in the same clock
    tick produce: two distinct processes, two distinct stdout files, one shared
    generation.
    """
    task_dir = tmp_path / "workspace" / "task"
    task_dir.mkdir(parents=True)
    manager = task_dir / "session-123.1234.session.stdout"
    member = task_dir / "session-123.5678.session-123.1234.99.task.stdout"
    manager.write_text("log")
    member.write_text("log")
    return [
        {"session_id": "session-123", "pid": 1234, "session_pid": 1234,
         "filename": manager.name, "path": str(manager), "is_task": False},
        {"session_id": "session-123", "pid": 5678, "session_pid": 1234,
         "filename": member.name, "path": str(member), "is_task": True},
    ]


def invoke_pid(tmp_path, rows, sender, argv):
    """Run the command with a shared generation for every live process."""
    discover = Mock(return_value=rows)
    return run_workspace_kill_cli(
        argv, home_resolver=lambda: str(tmp_path), discover=discover,
        bound_signal_sender=sender,
        identity_probe=lambda pid: (pid, 77),
        relation_probe=lambda pid, path: True,
        absence_probe=lambda pid: False,
    )


def test_generation_collision_refuses_the_whole_set(tmp_path, sibling_rows):
    """A shared generation cannot name one process, so nothing is signalled."""
    sender = Mock()
    assert invoke_pid(tmp_path, sibling_rows, sender,
                      ["session-123", "-g", "77"]) == 3
    sender.assert_not_called()


def test_pid_selects_one_of_two_siblings_sharing_a_generation(
        tmp_path, sibling_rows):
    """The PID names exactly one process even when the generation collides."""
    sender = Mock()
    assert invoke_pid(tmp_path, sibling_rows, sender,
                      ["session-123", "-p", "5678"]) == 0
    target, sig = sender.call_args.args
    assert target.pid == 5678
    assert target.generation == 77
    assert target.filename.endswith(".task.stdout")
    assert sig == 15


def test_pid_of_another_session_is_a_mismatch(tmp_path, sibling_rows):
    """A PID that is not a verified instance of this session is refused."""
    sender = Mock()
    assert invoke_pid(tmp_path, sibling_rows, sender,
                      ["session-123", "-p", "9999"]) == 3
    sender.assert_not_called()


def test_pid_receipt_reports_the_selected_instance(tmp_path, sibling_rows,
                                                   capsys):
    """A PID selection reports the PID it signalled and the shared generation."""
    assert invoke_pid(tmp_path, sibling_rows, Mock(),
                      ["session-123", "-p", "5678", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pid"] == 5678
    assert payload["delivery_state"] == "signal_sent"
    assert payload["response"]["generation"] == 77
    assert payload["response"]["exit_confirmed"] is False


def test_pid_and_generation_are_mutually_exclusive(tmp_path, sibling_rows):
    """Two selectors that could disagree are never resolved by precedence."""
    sender = Mock()
    assert invoke_pid(tmp_path, sibling_rows, sender,
                      ["session-123", "-g", "77", "-p", "5678"]) == 2
    sender.assert_not_called()


@pytest.mark.parametrize("argv", [
    ["session-123"],
    ["session-123", "-p", "0"],
    ["session-123", "-p", "-1"],
    ["session-123", "-p", "007"],
    ["session-123", "-p", "1.0"],
    ["session-123", "-p", "x"],
    ["session-123", "-p", "5678", "-p", "5679"],
])
def test_pid_selector_is_required_and_strict(tmp_path, argv):
    """A non-canonical or conflicting PID never reaches discovery."""
    discover = Mock()
    sender = Mock()
    assert run_workspace_kill_cli(
        argv, home_resolver=lambda: str(tmp_path), discover=discover,
        bound_signal_sender=sender,
    ) == 2
    discover.assert_not_called()
    sender.assert_not_called()


def test_pid_value_named_json_does_not_enable_json_mode(tmp_path, capsys):
    """An invalid PID value cannot change the requested output format."""
    code = run_workspace_kill_cli(
        ["session-123", "-p", "--json"],
        home_resolver=lambda: str(tmp_path), discover=Mock(),
        bound_signal_sender=Mock(),
    )
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "pid" in captured.err


def test_public_help_advertises_the_pid_selector(capsys):
    """Help states both selectors and that exactly one is required."""
    with pytest.raises(SystemExit) as error:
        core.main(["workspace", "kill", "--help"])
    assert error.value.code == 0
    output = capsys.readouterr().out
    assert "-p PID" in output or "--pid PID" in output
    assert "-g GENERATION | -p PID" in output
