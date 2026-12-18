"""Normalized runtime operations, exact fixture targets and delivery evidence."""

import importlib.util
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from cli_topsailai import runtime_operations as operations
from cli_topsailai.runtime_target import ProcessState
from cli_topsailai.runtime_pipe import PipeDeliveryError, PipeDeliveryResult
from cli_topsailai.runtime_control import ControlDeliveryError, ControlDeliveryResult


@pytest.fixture
def target(tmp_path):
    """Create only fixture-owned session evidence and portable endpoints."""
    (tmp_path / "session.x.123.session.stdout").touch()
    return tmp_path


def execute(request, target, **kwargs):
    """Inject a harmless probe, never inspecting or messaging real sessions."""
    kwargs.setdefault("process_probe", lambda pid: ProcessState.ALIVE)
    kwargs.setdefault("session_id", "session.x")
    return operations.execute_runtime_request(request, target, **kwargs)


@pytest.mark.parametrize("runtime_request", [
    None, operations.RuntimeRequest("/send", "x"), operations.RuntimeRequest([]),
    operations.RuntimeRequest("send"), operations.RuntimeRequest("btw", " \n"),
    operations.RuntimeRequest("btw", 42), operations.RuntimeRequest("btw", "\ud800"),
    operations.RuntimeRequest("send", "a" * (operations.MESSAGE_LIMIT + 1)),
    operations.RuntimeRequest("btw", "中" * (operations.MESSAGE_LIMIT // 3 + 1)),
    operations.RuntimeRequest("send", "x\nEOF\nx"),
    operations.RuntimeRequest("send", "x", control_action="test"),
    operations.RuntimeRequest("btw", "x", payload={}),
    operations.RuntimeRequest("control", "x", "test"),
    operations.RuntimeRequest("control", control_action=42),
    operations.RuntimeRequest("control", control_action=""),
    operations.RuntimeRequest("control", control_action="unknown"),
    operations.RuntimeRequest("control", control_action="test", payload=[]),
    operations.RuntimeRequest("control", control_action="test", payload={"x": object()}),
    operations.RuntimeRequest("control", control_action="test", payload={"x": float("nan")}),
    operations.RuntimeRequest("control", control_action="test", payload={"x": "\ud800"}),
    operations.RuntimeRequest("control", control_action="call_instruction", payload={}),
    operations.RuntimeRequest("control", control_action="call_instruction", payload={"instruction": 1}),
    operations.RuntimeRequest("control", control_action="call_instruction", payload={"instruction": " "}),
])
def test_invalid_before_directory(runtime_request, tmp_path, monkeypatch):
    """Invalid content must never enumerate a target directory or deliver."""
    resolver = Mock(side_effect=AssertionError("must not enumerate"))
    monkeypatch.setattr(operations.runtime_target, "resolve_runtime_target", resolver)
    result = operations.execute_runtime_request(runtime_request, tmp_path,
                                               control_actions=lambda: ["test", "call_instruction"])
    assert not result.ok and result.exit_code == 2
    assert result.error_code == "usage_error" and not result.delivery_unknown
    resolver.assert_not_called()


@pytest.mark.parametrize("timeout", [0, -1, True, "1", None, float("inf"), float("nan")])
def test_invalid_timeout(timeout, target):
    """Every action requires a finite positive numeric budget."""
    result = execute(operations.RuntimeRequest("btw", "x", timeout=timeout), target)
    assert result.exit_code == 2



@pytest.mark.parametrize("action", ["send", "btw", "control"])
@pytest.mark.parametrize("timeout", [10**400, -(10**400)], ids=["positive-overflow", "negative-overflow"])
def test_oversized_timeout_before_any_side_effect(action, timeout, tmp_path, monkeypatch):
    """Unrepresentable budgets fail before resolution, registration or delivery."""
    resolver = Mock(side_effect=AssertionError("must not resolve"))
    actions = Mock(side_effect=AssertionError("must not register"))
    pipe_sender, control_sender, writer = Mock(), Mock(), Mock()
    monkeypatch.setattr(operations.runtime_target, "resolve_runtime_target", resolver)
    monkeypatch.setattr(operations.runtime_control, "get_control_actions", actions)
    runtime_request = operations.RuntimeRequest(
        action, "x" if action != "control" else None,
        "test" if action == "control" else None, timeout=timeout)
    result = operations.execute_runtime_request(
        runtime_request, tmp_path, pipe_sender=pipe_sender,
        control_sender=control_sender, injection_writer=writer)
    assert not result.ok and result.exit_code == 2 and result.error_code == "usage_error"
    assert not result.delivery_unknown and result.delivery_state == "not_delivered"
    for dependency in (resolver, actions, pipe_sender, control_sender, writer):
        dependency.assert_not_called()


@pytest.mark.parametrize("timeout", [1, 1.5])
def test_ordinary_timeout_supported(timeout, target):
    """Representable positive integer and float budgets still authorize dispatch."""
    writer = Mock(return_value=True)
    result = execute(operations.RuntimeRequest("btw", "x", timeout=timeout),
                     target, injection_writer=writer)
    assert result.ok and result.delivery_state == "injection_queued"
    assert writer.call_count == 1


def test_messages_and_lazy_control(target, monkeypatch, capsys):
    """Btw preserves text and never registers control or emits output."""
    actions = Mock(side_effect=AssertionError("control must stay lazy"))
    writer = Mock(return_value=True)
    monkeypatch.setattr(operations.runtime_control, "get_control_actions", actions)
    message = " \n中 '$HOME' EOF\n "
    result = execute(operations.RuntimeRequest("btw", message), target, injection_writer=writer)
    writer.assert_called_once_with(str(target / "session.x.123.session.agent2llm_inject_messages.jsonl"), message)
    assert result.ok and result.delivery_state == "injection_queued"
    assert result.session_id == "session.x" and result.pid == 123
    assert not (target / "session.x.123.session.agent2llm_inject_messages.jsonl").exists()
    actions.assert_not_called()
    assert capsys.readouterr() == ("", "")


def test_boundary_message(target):
    """The exact UTF-8 budget is accepted without normalizing content."""
    message = "a" * operations.MESSAGE_LIMIT
    writer = Mock(return_value=True)
    assert execute(operations.RuntimeRequest("btw", message), target, injection_writer=writer).ok
    assert writer.call_args.args[1] == message


def test_send_exact_once(target, monkeypatch):
    """FIFO operation preserves message and calls one exact sender."""
    import os
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO unsupported")
    path = target / "session.x.123.session.pipe"
    os.mkfifo(path)
    sender = Mock(return_value=PipeDeliveryResult(12))
    monkeypatch.setattr(operations.runtime_control, "get_control_actions",
                        Mock(side_effect=AssertionError("no control")))
    # The channel decision is observed, not assumed, so pinning the FIFO
    # transport means pinning the observation that makes it usable: the agent
    # holds its own input pipe. Injecting the probe keeps the test hermetic
    # instead of depending on whether pid 123 happens to exist on this host.
    result = execute(operations.RuntimeRequest("send", " 你好\n", timeout=2), target,
                     pipe_sender=sender, pipe_probe=lambda pid, pipe: True,
                     lock_query=lambda session_id: {"status": "idle"})
    sender.assert_called_once_with(path, " 你好\n", timeout=2)
    assert result.ok and result.bytes_written == 12 and result.delivery_state == "pipe_written"
    assert result.response == {"channel": "pipe", "channel_reason": "pipe_waiting",
                               "session_status": "idle"}


@pytest.fixture
def control_endpoint(target):
    """Bind a fixture UDS without a receiving session or background process."""
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("UDS unsupported")
    path = target / "fixture.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    try:
        yield path
    finally:
        sock.close()


def control(request, target, endpoint, sender):
    """Inject a public path authority and one structured sender."""
    builder = Mock(return_value=str(endpoint))
    result = execute(request, target, control_actions=lambda: ["get_session_messages", "test", "call_instruction"],
                     socket_path_builder=builder, control_sender=sender)
    builder.assert_called_once_with(str(target), "session.x", "123")
    return result


@pytest.mark.parametrize("payload", [{}, {"session_id": ""}, {"session_id": None}, {"session_id": "other"}])
def test_control_payload_defaults(payload, target, control_endpoint):
    """Default only absent keys and detach nested mutable values."""
    payload = dict(payload, nested={"items": [1]})
    original = repr(payload)
    sender = Mock(return_value=ControlDeliveryResult("id", {"status": "ok"}))
    result = control(operations.RuntimeRequest("control", control_action="get_session_messages", payload=payload),
                     target, control_endpoint, sender)
    sent = sender.call_args.args[2]
    assert sent["session_id"] == payload.get("session_id", "session.x")
    sent["nested"]["items"].append(2)
    assert repr(payload) == original
    assert sender.call_count == 1 and result.ok
    assert result.request_id == "id" and result.response == {"status": "ok"}
    assert result.delivery_state == "control_acknowledged"


@pytest.mark.parametrize("action,payload", [("test", None), ("call_instruction", {"instruction": "go"})])
def test_control_valid(action, payload, target, control_endpoint):
    """Default payload and explicit instruction use the same structured dispatch."""
    sender = Mock(return_value=ControlDeliveryResult("r", {"status": "ok"}))
    assert control(operations.RuntimeRequest("control", control_action=action, payload=payload),
                   target, control_endpoint, sender).ok


@pytest.mark.parametrize("error", [
    ControlDeliveryError("secret", "timeout", 5, "r", True),
    ControlDeliveryError("secret", "control_rejected", 6, "r", True, {"status": "error"}),
    ControlDeliveryError("secret", "invalid_response", 6, "r", True),
    ControlDeliveryError("secret", "permission_denied", 4, "r", False),
])
def test_control_failure_evidence(error, target, control_endpoint, capsys):
    """Preserve errors and uncertainty without retry or leaking diagnostics."""
    sender = Mock(side_effect=error)
    result = control(operations.RuntimeRequest("control", control_action="test"), target, control_endpoint, sender)
    assert not result.ok and result.exit_code == error.exit_code
    assert result.request_id == "r" and result.response == error.response
    assert result.delivery_unknown == error.delivery_unknown and result.cause is error
    assert result.error_code == error.error_code and "secret" not in result.message
    assert sender.call_count == 1 and capsys.readouterr() == ("", "")


def test_partial_pipe(target, monkeypatch):
    """Partial writes retain evidence across the operation boundary."""
    monkeypatch.setattr(operations.runtime_target, "validate_runtime_endpoint", lambda t, **kw: kw["endpoint_path"])
    error = PipeDeliveryError("timeout", "secret", bytes_written=17)
    sender = Mock(side_effect=error)
    result = execute(operations.RuntimeRequest("send", "x"), target, pipe_sender=sender,
                     pipe_probe=lambda pid, pipe: True,
                     lock_query=lambda session_id: {"status": "idle"})
    assert result.bytes_written == 17 and result.delivery_unknown
    assert result.delivery_state == "delivery_unknown" and result.cause is error
    assert result.exit_code == 5 and sender.call_count == 1
    assert result.exit_code == 5 and sender.call_count == 1


@pytest.mark.parametrize("outcome", [False, RuntimeError("secret"),
    ControlDeliveryError("secret", "invalid_response", 6)])
def test_writer_failure(outcome, target):
    """Writer false and ordinary exceptions may already have appended data."""
    writer = Mock(side_effect=outcome) if isinstance(outcome, Exception) else Mock(return_value=outcome)
    result = execute(operations.RuntimeRequest("btw", "x"), target, injection_writer=writer)
    assert result.exit_code == 5 and result.error_code == "injection_failed"
    assert result.delivery_unknown and result.delivery_state == "delivery_unknown"
    assert "secret" not in result.message and writer.call_count == 1


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt(), SystemExit(9)])
@pytest.mark.parametrize("action", ["send", "btw", "control"])
def test_host_interrupt(interrupt, action, target, control_endpoint, monkeypatch):
    """Host cancellation is never converted to a regular failure result."""
    monkeypatch.setattr(operations.runtime_target, "validate_runtime_endpoint", lambda t, **kw: kw["endpoint_path"])
    sender = Mock(side_effect=interrupt)
    kwargs = {"pipe_sender": sender, "injection_writer": sender, "control_sender": sender,
              "socket_path_builder": lambda *args: str(control_endpoint), "control_actions": lambda: ["test"]}
    request = operations.RuntimeRequest(action, "x" if action != "control" else None,
                                        "test" if action == "control" else None)
    with pytest.raises(type(interrupt)) as caught:
        execute(request, target, **kwargs)
    assert caught.value is interrupt and sender.call_count == 1


@pytest.mark.parametrize("scenario,code", [("ambiguous", "ambiguous_target"), ("mismatch", "target_mismatch"),
                                          ("exited", "stale_target"), ("endpoint", "endpoint_invalid")])
def test_no_fallback(scenario, code, target):
    """Target changes and invalid endpoints never authorize a different target."""
    writer = Mock(return_value=True)
    probe = Mock(return_value=ProcessState.ALIVE)
    kwargs = {}
    if scenario == "ambiguous":
        (target / "session.x.124.session.stdout").touch()
    elif scenario == "mismatch":
        kwargs["session_id"] = "other"
        kwargs["pid"] = 123
    elif scenario == "exited":
        probe.side_effect = [ProcessState.ALIVE, ProcessState.DEAD]
    else:
        (target / "session.x.123.session.agent2llm_inject_messages.jsonl").symlink_to(target / "missing")
    result = execute(operations.RuntimeRequest("btw", "x"), target, injection_writer=writer,
                     process_probe=probe, **kwargs)
    assert result.error_code == code and result.exit_code in (3, 4)
    writer.assert_not_called()


def test_endpoint_change_after_resolution(target):
    """A replacement observed during revalidation is rejected without writing."""
    writer = Mock()
    path = target / "session.x.123.session.agent2llm_inject_messages.jsonl"
    def probe(pid):
        """Install an invalid destination on the revalidation observation."""
        if probe.calls:
            path.mkdir()
        probe.calls += 1
        return ProcessState.ALIVE
    probe.calls = 0
    result = execute(operations.RuntimeRequest("btw", "x"), target, process_probe=probe, injection_writer=writer)
    assert result.error_code == "endpoint_invalid" and probe.calls == 2
    writer.assert_not_called()


def test_lazy_import_and_writer(monkeypatch):
    """Module load does not import injection; adapter invokes only its public writer."""
    name = "topsailai.workspace.agent.runtime_message_sources.file"
    before = sys.modules.get(name)
    spec = importlib.util.spec_from_file_location("isolated_operations", operations.__file__)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    assert sys.modules.get(name) is before
    writer = Mock(return_value=True)
    monkeypatch.setitem(sys.modules, name, SimpleNamespace(write_message=writer))
    assert module.write_injection("/fixture/path", "x")
    writer.assert_called_once_with("/fixture/path", "x")


@pytest.mark.parametrize("log_request", [operations.RuntimeRequest("logs", lines=True),
    operations.RuntimeRequest("logs"), operations.RuntimeRequest("logs", lines=0),
    operations.RuntimeRequest("logs", lines=10001), operations.RuntimeRequest("logs", "x", lines=20),
    operations.RuntimeRequest("logs", payload={}, lines=20),
    operations.RuntimeRequest("logs", control_action="x", lines=20),
    operations.RuntimeRequest("logs", timeout=1, lines=20),
    operations.RuntimeRequest("logs", lines=20, is_task=1),
    operations.RuntimeRequest("send", "x", lines=20),
    operations.RuntimeRequest("send", "x", is_task=True)])
def test_logs_invalid_before_discovery(log_request, tmp_path, monkeypatch):
    """Python callers cannot bypass count or cross-action validation."""
    resolver = Mock(side_effect=AssertionError("no discovery"))
    monkeypatch.setattr(operations.runtime_logs, "resolve_log_target", resolver)
    assert operations.execute_runtime_request(log_request, tmp_path).exit_code == 2
    resolver.assert_not_called()


def test_logs_delivery_isolation(target, monkeypatch):
    """Offline logs never probe processes, register handlers or deliver."""
    (target / "session.x.123.session.stdout").write_bytes(b"a\nb\nc\n")
    live = Mock(side_effect=AssertionError("no live resolution"))
    monkeypatch.setattr(operations.runtime_target, "resolve_runtime_target", live)
    side_effect = Mock(side_effect=AssertionError("no delivery"))
    result = operations.execute_runtime_request(operations.RuntimeRequest("logs", lines=2), target,
        session_id="session.x", process_probe=side_effect, control_actions=side_effect,
        pipe_sender=side_effect, control_sender=side_effect, injection_writer=side_effect)
    assert result.ok and result.delivery_state == "log_read"
    assert result.response["lines"] == ["b", "c"]
    assert result.bytes_written is None and result.request_id is None
    assert not result.delivery_unknown
    live.assert_not_called()
    side_effect.assert_not_called()


def test_task_log_selector_reaches_discovery(target, monkeypatch):
    """Snapshot execution forwards the normalized task-log discriminator."""
    resolver = Mock(wraps=operations.runtime_logs.resolve_log_target)
    monkeypatch.setattr(operations.runtime_logs, "resolve_log_target", resolver)
    task_path = target / "sessionx.456.work.task.stdout"
    task_path.write_text("task\n")
    result = operations.execute_runtime_request(
        operations.RuntimeRequest("logs", lines=20, is_task=True), target,
        session_id="sessionx", pid=456)
    assert result.ok and result.response["lines"] == ["task"]
    assert resolver.call_args.kwargs["is_task"] is True


@pytest.mark.parametrize("code,exit_code", [("permission_denied", 4), ("log_read_failed", 5),
                                           ("log_changed", 5)])
def test_logs_error_envelope(target, monkeypatch, code, exit_code):
    """Local read failures expose safe classified results without partial data."""
    error = operations.runtime_logs.RuntimeLogError(code, "Safe failure")
    monkeypatch.setattr(operations.runtime_logs, "read_log_tail", Mock(side_effect=error))
    result = operations.execute_runtime_request(operations.RuntimeRequest("logs", lines=20),
                                               target, session_id="session.x")
    assert not result.ok and result.exit_code == exit_code and result.error_code == code
    assert result.response is None and result.delivery_state == "not_delivered"
    assert result.session_id == "session.x" and result.pid == 123
# --- send channel selection -------------------------------------------------
#
# ``send`` has two transports and now chooses between them from the observed
# target. These cases pin the choice, the published evidence, and the fact that
# no other action can be rerouted by the same policy.


def send_case(target, *, held, status, **kwargs):
    """Run one ``send`` with the observation pinned and both senders injected."""
    sender = Mock(return_value=PipeDeliveryResult(4))
    writer = Mock(return_value=True)
    result = execute(operations.RuntimeRequest("send", "x", **kwargs), target,
                     pipe_sender=sender, injection_writer=writer,
                     pipe_probe=probe_holding(held), lock_query=lock_state(status))
    return result, sender, writer


def probe_holding(held):
    """Build a descriptor probe that always answers *held*."""
    return lambda pid, pipe: held


def lock_state(status):
    """Build a lock query that always answers *status*."""
    return lambda session_id: {"status": status}


def test_busy_agent_is_delivered_through_the_injection_file(target):
    """An agent that holds no pipe reads the durable queue, not the FIFO."""
    result, sender, writer = send_case(target, held=False, status="idle")
    assert result.ok and result.delivery_state == "injection_queued"
    writer.assert_called_once_with(
        str(target / "session.x.123.session.agent2llm_inject_messages.jsonl"), "x")
    sender.assert_not_called()
    assert result.response == {"channel": "injection", "channel_reason": "pipe_not_held",
                               "session_status": None}


def test_waiting_agent_is_delivered_through_the_fifo(target):
    """An agent that holds its pipe consumes the FIFO."""
    # The endpoint custody check requires a real FIFO, which is also the state
    # the descriptor probe reports as "held".
    import os
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO unsupported")
    os.mkfifo(target / "session.x.123.session.pipe")
    result, sender, writer = send_case(target, held=True, status="idle")
    assert result.ok and result.delivery_state == "pipe_written"
    sender.assert_called_once()
    writer.assert_not_called()
    assert result.response == {"channel": "pipe", "channel_reason": "pipe_waiting",
                               "session_status": "idle"}


def test_held_pipe_with_processing_session_uses_the_injection_file(target):
    """A running task keeps its input; the message waits in the queue."""
    result, sender, writer = send_case(target, held=True, status="processing")
    assert result.ok and result.delivery_state == "injection_queued"
    writer.assert_called_once()
    sender.assert_not_called()
    assert result.response["channel_reason"] == "lock_processing"


def test_forced_pipe_ignores_the_observation(target):
    """``--pipe`` selects the FIFO without observing anything."""
    import os
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO unsupported")
    os.mkfifo(target / "session.x.123.session.pipe")
    probe = Mock(side_effect=AssertionError("must not observe"))
    query = Mock(side_effect=AssertionError("must not observe"))
    sender = Mock(return_value=PipeDeliveryResult(4))
    result = execute(operations.RuntimeRequest("send", "x", channel="pipe"), target,
                     pipe_sender=sender, pipe_probe=probe, lock_query=query)
    assert result.ok and result.delivery_state == "pipe_written"
    assert result.response == {"channel": "pipe", "channel_reason": "forced_pipe",
                               "session_status": None}
    probe.assert_not_called()
    query.assert_not_called()


def test_forced_pipe_is_rejected_for_every_other_action(target):
    """Only ``send`` has two transports, so only it accepts a policy."""
    for action in ("btw", "control", "logs"):
        request = (operations.RuntimeRequest("control", control_action="test")
                   if action == "control" else
                   operations.RuntimeRequest(action, "x" if action != "logs" else None,
                                             lines=20 if action == "logs" else None))
        request.channel = "pipe"
        result = operations.execute_runtime_request(request, target)
        assert not result.ok and result.exit_code == 2, action
        assert result.error_code == "usage_error", action


def test_unknown_channel_is_rejected_before_resolution(target, monkeypatch):
    """An unusable policy fails before a target is resolved or a file listed."""
    resolver = Mock(side_effect=AssertionError("must not resolve"))
    monkeypatch.setattr(operations.runtime_target, "resolve_runtime_target", resolver)
    result = operations.execute_runtime_request(
        operations.RuntimeRequest("send", "x", channel="carrier-pigeon"), target)
    assert not result.ok and result.exit_code == 2
    assert result.error_code == "usage_error" and not result.delivery_unknown
    resolver.assert_not_called()


def test_injection_failure_stays_uncertain(target):
    """A writer that may already have appended is never reported as clean."""
    writer = Mock(return_value=False)
    result = execute(operations.RuntimeRequest("send", "x"), target,
                     injection_writer=writer, pipe_probe=probe_holding(False))
    assert not result.ok and result.delivery_unknown
    assert result.error_code == "injection_failed" and result.delivery_state == "delivery_unknown"


def test_btw_never_observes_the_target(target):
    """``btw`` names its transport, so it must not pay for a decision."""
    probe = Mock(side_effect=AssertionError("must not observe"))
    writer = Mock(return_value=True)
    result = execute(operations.RuntimeRequest("btw", "x"), target,
                     injection_writer=writer, pipe_probe=probe)
    assert result.ok and result.delivery_state == "injection_queued"
    # The transport is named by the action itself, so the published decision
    # states that fact instead of leaving the caller to infer it.
    assert result.response == {"channel": "injection", "channel_reason": "forced_btw",
                               "session_status": None}
    probe.assert_not_called()


def test_default_channel_is_auto():
    """The request default is the observed policy, not a forced transport."""
    from cli_topsailai import runtime_channel
    assert operations.RuntimeRequest("send", "x").channel == runtime_channel.CHANNEL_AUTO

class TestControlAutomaticTargetDiscovery:
    """Control alone may discover an exact live member endpoint automatically."""

    @staticmethod
    def _heartbeat(session_id="session.x", pid=123):
        """Build the public heartbeat response returned by the real handler."""
        return ControlDeliveryResult(
            "heartbeat-id",
            {"request_id": "heartbeat-id", "status": "ok", "result": {
                "alive": True, "session_id": session_id, "pid": pid,
                "hostname": "fixture",
            }},
        )

    def test_task_stdout_is_tried_after_session_stdout_is_absent(self, tmp_path):
        """A member task needs no explicit --is-task selector for control."""
        task_stdout = tmp_path / "sessionx.123.member.task.stdout"
        task_stdout.touch()
        endpoint = tmp_path / "sessionx.123.session.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound:
            bound.bind(str(endpoint))
            sender = Mock(return_value=ControlDeliveryResult("id", {"status": "ok"}))
            result = operations.execute_runtime_request(
                operations.RuntimeRequest("control", control_action="test"),
                tmp_path, session_id="sessionx", pid=123,
                process_probe=lambda _pid: ProcessState.ALIVE,
                control_actions=lambda: ["test"],
                socket_path_builder=lambda *_args: str(endpoint),
                control_sender=sender,
            )
        assert result.ok and result.delivery_state == "control_acknowledged"
        sender.assert_called_once_with(str(endpoint), "test", {}, timeout=5.0)

    def test_exact_socket_is_heartbeated_before_requested_control(self, tmp_path):
        """Socket-only discovery requires matching identity before dispatch."""
        endpoint = tmp_path / "session.x.123.session.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound:
            bound.bind(str(endpoint))
            sender = Mock(side_effect=[
                self._heartbeat(),
                ControlDeliveryResult("action-id", {"status": "ok"}),
            ])
            result = operations.execute_runtime_request(
                operations.RuntimeRequest("control", control_action="test"),
                tmp_path, session_id="session.x", pid=123,
                process_probe=lambda _pid: ProcessState.ALIVE,
                control_actions=lambda: ["test"],
                socket_path_builder=lambda *_args: str(endpoint),
                control_sender=sender,
            )
        assert result.ok and result.request_id == "action-id"
        assert sender.call_args_list == [
            ((str(endpoint), "heartbeat", {}), {"timeout": 5.0}),
            ((str(endpoint), "test", {}), {"timeout": 5.0}),
        ]

    @pytest.mark.parametrize("session_id,pid", [
        ("other", 123), ("session.x", 999),
    ])
    def test_socket_heartbeat_identity_must_match(self, tmp_path, session_id, pid):
        """A live endpoint for another identity cannot authorize the action."""
        endpoint = tmp_path / "session.x.123.session.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound:
            bound.bind(str(endpoint))
            sender = Mock(return_value=self._heartbeat(session_id, pid))
            result = operations.execute_runtime_request(
                operations.RuntimeRequest("control", control_action="test"),
                tmp_path, session_id="session.x", pid=123,
                process_probe=lambda _pid: ProcessState.ALIVE,
                control_actions=lambda: ["test"],
                socket_path_builder=lambda *_args: str(endpoint),
                control_sender=sender,
            )
        assert not result.ok and result.error_code == "stale_target"
        assert result.delivery_state == "not_delivered"
        assert sender.call_count == 1

    def test_socket_probe_requires_both_exact_selectors(self, tmp_path):
        """A broad selector never scans or guesses a socket endpoint."""
        builder = Mock(side_effect=AssertionError("must not construct endpoint"))
        sender = Mock(side_effect=AssertionError("must not contact endpoint"))
        result = operations.execute_runtime_request(
            operations.RuntimeRequest("control", control_action="test"),
            tmp_path, session_id="session.x",
            process_probe=lambda _pid: ProcessState.ALIVE,
            control_actions=lambda: ["test"],
            socket_path_builder=builder,
            control_sender=sender,
        )
        assert not result.ok and result.error_code == "target_not_found"
        builder.assert_not_called()
        sender.assert_not_called()

    def test_stdout_mismatch_does_not_enter_socket_fallback(self, tmp_path):
        """Existing evidence for another session remains a strict mismatch."""
        (tmp_path / "other.123.session.stdout").touch()
        builder = Mock(side_effect=AssertionError("must not construct endpoint"))
        sender = Mock(side_effect=AssertionError("must not contact endpoint"))
        result = operations.execute_runtime_request(
            operations.RuntimeRequest("control", control_action="test"),
            tmp_path, session_id="session.x", pid=123,
            process_probe=lambda _pid: ProcessState.ALIVE,
            control_actions=lambda: ["test"],
            socket_path_builder=builder,
            control_sender=sender,
        )
        assert not result.ok and result.error_code == "target_mismatch"
        builder.assert_not_called()
        sender.assert_not_called()


def test_socket_only_control_rejects_unrelated_kernel_peer(tmp_path):
    """A different kernel peer PID cannot satisfy socket-only discovery."""
    endpoint = tmp_path / "session.x.123.session.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound:
        bound.bind(str(endpoint))
        heartbeat = TestControlAutomaticTargetDiscovery._heartbeat()
        heartbeat = ControlDeliveryResult(
            heartbeat.request_id, heartbeat.response, peer_pid=999)
        sender = Mock(return_value=heartbeat)
        result = operations.execute_runtime_request(
            operations.RuntimeRequest("control", control_action="test"),
            tmp_path, session_id="session.x", pid=123,
            process_probe=lambda _pid: ProcessState.ALIVE,
            control_actions=lambda: ["test"],
            socket_path_builder=lambda *_args: str(endpoint),
            control_sender=sender,
        )
    assert not result.ok and result.error_code == "stale_target"
    assert sender.call_count == 1


def test_socket_only_control_propagates_failed_heartbeat(tmp_path):
    """A stale socket file is not accepted when heartbeat cannot connect."""
    endpoint = tmp_path / "session.x.123.session.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound:
        bound.bind(str(endpoint))
    sender = Mock(side_effect=ControlDeliveryError(
        "connection refused", "transport_error", 5))
    result = operations.execute_runtime_request(
        operations.RuntimeRequest("control", control_action="test"),
        tmp_path, session_id="session.x", pid=123,
        process_probe=lambda _pid: ProcessState.ALIVE,
        control_actions=lambda: ["test"],
        socket_path_builder=lambda *_args: str(endpoint),
        control_sender=sender,
    )
    assert not result.ok and result.error_code == "transport_error"
    assert result.delivery_state == "not_delivered"
    assert sender.call_count == 1


def test_non_control_request_never_uses_socket_only_fallback(tmp_path):
    """Socket probing cannot authorize message delivery actions."""
    endpoint = tmp_path / "session.x.123.session.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound:
        bound.bind(str(endpoint))
        builder = Mock(side_effect=AssertionError("must not construct endpoint"))
        writer = Mock(side_effect=AssertionError("must not write"))
        result = operations.execute_runtime_request(
            operations.RuntimeRequest("btw", "message"),
            tmp_path, session_id="session.x", pid=123,
            process_probe=lambda _pid: ProcessState.ALIVE,
            socket_path_builder=builder,
            injection_writer=writer,
        )
    assert not result.ok and result.error_code == "target_not_found"
    builder.assert_not_called()
    writer.assert_not_called()
