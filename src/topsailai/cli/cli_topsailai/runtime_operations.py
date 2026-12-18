"""Execute one normalized runtime operation without CLI or discovery fallbacks.

Author: DawsonLin
"""

from dataclasses import dataclass
import json
import math
from pathlib import Path
import time

from cli_topsailai import (
    log_files, pid_namespace, runtime_channel, runtime_control, runtime_logs,
    runtime_pipe, runtime_target,
)

MESSAGE_LIMIT = 1024 * 1024


@dataclass
class RuntimeRequest:
    """Describe normalized input; mutable payloads are detached at execution."""

    action: str
    message: str | None = None
    control_action: str | None = None
    payload: dict | None = None
    timeout: float = 5.0
    lines: int | None = None
    follow: bool = False
    is_task: bool = False
    #: Which transport ``send`` uses. ``"auto"`` observes the target and picks
    #: between the session FIFO and the agent2llm injection file; ``"pipe"``
    #: forces the FIFO regardless of the observed state. Only ``send`` accepts a
    #: non-default value, because it is the only action with two transports.
    channel: str = runtime_channel.CHANNEL_AUTO

@dataclass(frozen=True)
class ControlSocketTarget:
    """Carry an exact control endpoint proven by a live heartbeat."""

    session_id: str
    pid: int
    task_dir: Path
    endpoint: Path


@dataclass
class RuntimeResult:
    """Report delivery boundaries, not final receiver consumption."""

    ok: bool
    exit_code: int
    action: str
    session_id: str | None = None
    pid: int | None = None
    delivery_state: str = "not_delivered"
    error_code: str | None = None
    message: str = ""
    bytes_written: int | None = None
    request_id: str | None = None
    response: dict | None = None
    delivery_unknown: bool = False
    cause: Exception | None = None


def write_injection(path: str, message: str) -> bool:
    """Load only the public append API; it has no hard timeout guarantee."""
    from topsailai.workspace.agent.runtime_message_sources.file import write_message

    return write_message(path, message)


def _usage() -> runtime_target.RuntimeTargetError:
    """Produce a safe diagnostic without echoing untrusted request content."""
    return runtime_target.RuntimeTargetError("usage_error", "Invalid runtime request")


def _validate(request, control_actions):
    """Validate all request-dependent facts before any target enumeration."""
    if not isinstance(request, RuntimeRequest):
        raise _usage()
    if not isinstance(request.action, str) or request.action not in ("send", "btw", "control", "logs"):
        raise _usage()
    if request.action == "logs":
        if (request.message is not None or request.control_action is not None or
                request.payload is not None or type(request.lines) is not int or
                not 1 <= request.lines <= runtime_logs.MAX_LINES or
                request.timeout != 5.0 or type(request.follow) is not bool or
                type(request.is_task) is not bool):
            raise _usage()
        return None
    if request.lines is not None or request.follow or type(request.is_task) is not bool:
        raise _usage()
    # The channel policy is validated for every non-logs action, not only for
    # ``send``, so an unusable value is rejected before any target is resolved
    # rather than being discovered after a delivery was authorized. Only
    # ``send`` may name a non-default policy, because it is the only action with
    # two transports; a policy on ``btw`` or ``control`` would be silently
    # ignored and would tell its caller a transport was selected.
    if not isinstance(request.channel, str) or request.channel not in runtime_channel.CHANNEL_POLICIES:
        raise _usage()
    if request.action != "send" and request.channel != runtime_channel.CHANNEL_AUTO:
        raise _usage()
    if type(request.timeout) not in (int, float):
        raise _usage()
    try:
        timeout = float(request.timeout)
    except OverflowError as exc:
        raise _usage() from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise _usage()
    if request.action != "control":
        if request.control_action is not None or request.payload is not None:
            raise _usage()
        if not isinstance(request.message, str) or not request.message.strip():
            raise _usage()
        try:
            size = len(request.message.encode("utf-8"))
        except UnicodeError as exc:
            raise _usage() from exc
        if size > MESSAGE_LIMIT:
            raise _usage()
        if request.action == "send":
            runtime_pipe.format_pipe_payload(request.message)
        return None
    if request.message is not None or not isinstance(request.control_action, str):
        raise _usage()
    if request.payload is not None and not isinstance(request.payload, dict):
        raise _usage()
    try:
        encoded = json.dumps(request.payload if request.payload is not None else {},
                             allow_nan=False, ensure_ascii=False)
        encoded.encode("utf-8")
        payload = json.loads(encoded)
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise _usage() from exc
    if request.control_action == "call_instruction":
        instruction = payload.get("instruction")
        if not isinstance(instruction, str) or not instruction.strip():
            raise _usage()
    if not request.control_action or request.control_action not in control_actions():
        raise _usage()
    return payload


def _failure(action, exc, target=None, *, unknown=False, injection=False):
    """Map structured facts and retain the original failure for inspection."""
    uncertain = unknown or getattr(exc, "delivery_unknown", False)
    return RuntimeResult(
        False, 5 if injection else getattr(exc, "exit_code", 5), action,
        target.session_id if target else None, target.pid if target else None,
        "delivery_unknown" if uncertain else "not_delivered",
        "injection_failed" if injection else getattr(exc, "error_code", "transport_error"),
        "Runtime operation failed", getattr(exc, "bytes_written", None),
        getattr(exc, "request_id", None), getattr(exc, "response", None),
        uncertain, exc,
    )


def _endpoint(target, action, socket_path_builder, channel=runtime_channel.CHANNEL_PIPE):
    """Derive only the endpoint belonging to the resolved session and PID.

    ``channel`` selects the transport for ``send``. It is a parameter rather
    than a second function because the endpoint name is derived from the same
    verified session and PID either way, and the custody check must run for
    whichever transport was chosen.
    """
    prefix = f"{target.session_id}.{target.pid}.session"
    if action == "control":
        path = Path(socket_path_builder(str(target.task_dir), target.session_id, str(target.pid)))
        kind = "socket"
    elif action == "send" and channel == runtime_channel.CHANNEL_PIPE:
        path, kind = target.task_dir / f"{prefix}.pipe", "fifo"
    else:
        path = target.task_dir / f"{prefix}.agent2llm_inject_messages.jsonl"
        kind = "injection"
    return runtime_target.validate_runtime_endpoint(target, endpoint_path=path, endpoint_kind=kind)


def _pipe_path(target) -> str:
    """Build the target's own session pipe path from the shared convention.

    The path is built by the same helper the workspace listing uses, so a
    delivery decision can never probe a differently named pipe than the one the
    rest of the project reports as open.
    """
    return log_files._build_pipe_path(str(target.task_dir), target.session_id, target.pid)


def _request_pid_resolver(namespace_resolver):
    """Re-prove one identity and expose only the latest verified PID.

    Initial selection and revalidation must make independent observations so a
    PID reused between them cannot inherit the first answer. The channel choice
    then consumes the result of the immediately preceding revalidation instead
    of starting a third identity race.
    """
    latest = {"pid": None}

    def resolve(pid, session_id, evidence_path):
        """Resolve afresh and retain the result for the channel decision."""
        latest["pid"] = namespace_resolver(pid, session_id, evidence_path)
        return latest["pid"]

    resolve.latest = latest
    return resolve


def _channel_response(decision) -> dict:
    """Publish the transport decision and the facts behind it.

    The decision is published rather than implied, so a caller can tell which
    transport ran and why without guessing from the delivery state alone.
    """
    return {"channel": decision.channel, "channel_reason": decision.reason,
            "session_status": decision.session_status}


def _control_heartbeat_identity(result, session_id, pid) -> bool:
    """Require the endpoint to report the exact requested agent identity."""
    response = getattr(result, "response", None)
    if not isinstance(response, dict) or response.get("status") != "ok":
        return False
    identity = response.get("result")
    if not (
        isinstance(identity, dict)
        and identity.get("alive") is True
        and identity.get("session_id") == session_id
        and identity.get("pid") == pid
    ):
        return False
    peer_pid = getattr(result, "peer_pid", None)
    if peer_pid is None or peer_pid == pid:
        return True
    return peer_pid in pid_namespace.namespace_pid_candidates(pid)


def _resolve_control_target(
    task_dir,
    *,
    session_id,
    pid,
    request,
    process_probe,
    pid_resolver,
):
    """Try session evidence first, then task evidence for implicit selection."""
    try:
        return runtime_target.resolve_runtime_target(
            task_dir, session_id=session_id, pid=pid,
            process_probe=process_probe, is_task=request.is_task,
            pid_resolver=pid_resolver)
    except runtime_target.RuntimeTargetError as exc:
        if exc.error_code != "target_not_found" or request.is_task:
            raise
    return runtime_target.resolve_runtime_target(
        task_dir, session_id=session_id, pid=pid,
        process_probe=process_probe, is_task=True,
        pid_resolver=pid_resolver)


def _probe_exact_control_socket(
    task_dir,
    *,
    session_id,
    pid,
    timeout,
    socket_path_builder,
    control_sender,
):
    """Accept an exact socket-only target only after a matching heartbeat."""
    if session_id is None or pid is None:
        raise runtime_target.RuntimeTargetError(
            "target_not_found", "Exact session and PID are required for socket probing")
    endpoint = runtime_target.validate_exact_control_socket(
        task_dir,
        session_id=session_id,
        pid=pid,
        endpoint_path=Path(socket_path_builder(str(task_dir), session_id, str(pid))),
    )
    target = ControlSocketTarget(session_id, pid, task_dir, endpoint)
    heartbeat = control_sender(str(endpoint), "heartbeat", {}, timeout=timeout)
    if not _control_heartbeat_identity(heartbeat, session_id, pid):
        raise runtime_target.RuntimeTargetError(
            "stale_target", "Control endpoint identity does not match the target")
    return target


def _deliver_injection(action, target, message, injection_writer, endpoint,
                       response=None):
    """Append to the durable queue and report the boundary honestly.

    A writer that raises or returns false may already have appended the
    message, so the result stays uncertain instead of claiming nothing landed.

    ``response`` carries the transport decision for the successful case only.
    A failure keeps its own error document, because a caller that must handle
    the failure needs the error fields rather than a channel description.
    """
    try:
        written = (injection_writer or write_injection)(str(endpoint), message)
    except Exception as exc:
        return _failure(action, exc, target, unknown=True, injection=True)
    if not written:
        return _failure(action, RuntimeError("Injection writer did not confirm append"),
                        target, unknown=True, injection=True)
    return RuntimeResult(True, 0, action, target.session_id, target.pid,
                         "injection_queued", response=response)


def execute_log_follow(
    request: RuntimeRequest,
    task_dir: Path,
    *,
    session_id: str | None = None,
    pid: int | None = None,
    emit=None,
    warn=None,
    poll_interval=runtime_logs.FOLLOW_POLL_INTERVAL,
    sleep=time.sleep,
) -> RuntimeResult:
    """Print the initial tail, then appended records until the host interrupts.

    The target is resolved once and the descriptor is opened once, so a later
    poll can never select another session log. Host interrupts propagate after
    the held unterminated record is emitted exactly once.
    """
    emit = emit or (lambda line: print(line))
    warn = warn or (lambda message: None)
    target = None
    try:
        _validate(request, runtime_control.get_control_actions)
        target = runtime_logs.resolve_log_target(
            task_dir, session_id=session_id, pid=pid, is_task=request.is_task)
        with runtime_logs.LogFollower(target, request.lines, poll_interval=poll_interval,
                                      sleep=sleep) as follower:
            tail = follower.tail
            for line in tail.lines:
                emit(line)
            if tail.scan_limited:
                warn("Log scan limit reached; output is partial")
            try:
                while True:
                    for line in follower.poll():
                        emit(line)
                    follower.wait()
            except KeyboardInterrupt:
                # Emit bytes written since the last poll, then the held record.
                try:
                    for line in follower.poll():
                        emit(line)
                except (runtime_target.RuntimeTargetError, OSError):
                    pass
                for line in follower.flush():
                    emit(line)
                raise
    except (runtime_target.RuntimeTargetError, runtime_pipe.PipeDeliveryError,
            runtime_control.ControlDeliveryError) as exc:
        return _failure("logs", exc, target)


def execute_runtime_request(
    request: RuntimeRequest,
    task_dir: Path,
    *,
    session_id: str | None = None,
    pid: int | None = None,
    process_probe=runtime_target.probe_process,
    pipe_sender=None,
    control_sender=None,
    injection_writer=None,
    control_actions=None,
    socket_path_builder=None,
    pipe_probe=None,
    lock_query=None,
    namespace_resolver=None,
) -> RuntimeResult:
    """Validate, select, revalidate and deliver once; host interrupts propagate.

    Injection may block beyond timeout and pathname checks cannot authenticate
    receivers or eliminate races with a subsequent external writer open.

    ``pipe_probe`` and ``lock_query`` are the seams behind the ``send`` channel
    decision. They are injected here rather than read from the module so a test
    can pin the decision without touching ``/proc`` or spawning a child command.
    """
    target = None
    action = request.action if isinstance(request, RuntimeRequest) and isinstance(request.action, str) else ""
    resolver = namespace_resolver
    if resolver is None and process_probe is runtime_target.probe_process:
        resolver = pid_namespace.resolve_namespace_host_pid
    request_pid_resolver = _request_pid_resolver(resolver) if resolver is not None else None
    try:
        payload = _validate(request, control_actions or runtime_control.get_control_actions)
        if request.action == "logs":
            target = runtime_logs.resolve_log_target(
                task_dir, session_id=session_id, pid=pid, is_task=request.is_task)
            tail = runtime_logs.read_log_tail(target, request.lines)
            return RuntimeResult(True, 0, "logs", target.session_id, target.pid,
                                 "log_read", response=tail.response())
        socket_only = False
        if request.action == "control":
            try:
                target = _resolve_control_target(
                    task_dir, session_id=session_id, pid=pid, request=request,
                    process_probe=process_probe, pid_resolver=request_pid_resolver)
            except runtime_target.RuntimeTargetError as exc:
                if exc.error_code != "target_not_found" or request.is_task:
                    raise
                target = _probe_exact_control_socket(
                    Path(task_dir), session_id=session_id, pid=pid,
                    timeout=request.timeout,
                    socket_path_builder=(socket_path_builder or
                                         runtime_control.build_socket_path),
                    control_sender=(control_sender or runtime_control.send_to_control),
                )
                socket_only = True
        else:
            target = runtime_target.resolve_runtime_target(
                task_dir, session_id=session_id, pid=pid,
                process_probe=process_probe, is_task=request.is_task,
                pid_resolver=request_pid_resolver)
        if request.action == "control" and request.control_action == "get_session_messages":
            payload.setdefault("session_id", target.session_id)
        if not socket_only:
            runtime_target.revalidate_runtime_target(
                target, process_probe=process_probe,
                pid_resolver=request_pid_resolver)
        if request.action == "send":
            # The transport is chosen from the observed target, not assumed. A
            # busy agent holds no descriptor on its own input pipe, so writing
            # to that pipe would leave the message with no reader; the durable
            # injection queue is the transport it will actually read.
            probe_pid = (
                request_pid_resolver.latest["pid"]
                if request_pid_resolver is not None else target.pid)
            decision = (
                runtime_channel.ChannelDecision(runtime_channel.CHANNEL_PIPE,
                                                runtime_channel.REASON_FORCED_PIPE)
                if request.channel == runtime_channel.CHANNEL_PIPE
                else runtime_channel.select_channel(
                    pid=probe_pid, pipe_path=_pipe_path(target),
                    session_id=target.session_id,
                    pipe_probe=pipe_probe or log_files.is_process_holding_file,
                    lock_query=lock_query))
            endpoint = _endpoint(target, request.action,
                                 socket_path_builder or runtime_control.build_socket_path,
                                 channel=decision.channel)
            if decision.channel == runtime_channel.CHANNEL_INJECTION:
                result = _deliver_injection(action, target, request.message,
                                            injection_writer, endpoint)
                if result.ok:
                    result.response = _channel_response(decision)
                return result
            result = (pipe_sender or runtime_pipe.send_to_pipe)(
                endpoint, request.message, timeout=request.timeout)
            return RuntimeResult(True, 0, action, target.session_id, target.pid,
                                 "pipe_written", bytes_written=result.bytes_written,
                                 response=_channel_response(decision))
        endpoint = (target.endpoint if socket_only else _endpoint(
            target, request.action,
            socket_path_builder or runtime_control.build_socket_path))
        if request.action == "control":
            result = (control_sender or runtime_control.send_to_control)(
                str(endpoint), request.control_action, payload, timeout=request.timeout)
            return RuntimeResult(True, 0, action, target.session_id, target.pid,
                                 "control_acknowledged", request_id=result.request_id,
                                 response=result.response, delivery_unknown=result.delivery_unknown)
        return _deliver_injection(action, target, request.message, injection_writer,
                                  endpoint,
                                  response=_channel_response(runtime_channel.ChannelDecision(
                                      runtime_channel.CHANNEL_INJECTION,
                                      runtime_channel.REASON_FORCED_BTW)))
    except (runtime_target.RuntimeTargetError, runtime_pipe.PipeDeliveryError,
            runtime_control.ControlDeliveryError) as exc:
        return _failure(action, exc, target)
