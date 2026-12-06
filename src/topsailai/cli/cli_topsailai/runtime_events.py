"""Stream one agent process's event channel through the runtime boundary.

The event channel is a server-push channel: a subscriber connects, sends one
``subscribe`` frame, and then receives ``event`` frames until it unsubscribes or
the link dies. This module owns the client side so that both
``topsailai runtime events`` and ``topsailai_event_subscribe`` share exactly one
implementation.

The channel has no replay: a subscriber receives only events produced after it
subscribes. Follow mode therefore reconnects after a link drop and continues
from the current moment; events produced while the link was down are not
recovered, because the channel is designed to tolerate loss.

Follow mode ends when the target process is gone, not when the socket file
disappears. A graceful shutdown unlinks the socket, but a crash or SIGKILL
leaves a stale file behind, so file existence proves nothing about liveness.
The exit decision reuses the runtime target evidence chain, which rechecks both
the stdout evidence file and the process state.

Author: DawsonLin
"""

from __future__ import annotations

import json
import socket
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from topsailai.events.subscribers.subscriber import matches_event_type
from topsailai.workspace.event_channel.protocol import (
    EventChannelProtocolError,
    decode_frame,
    encode_frame,
)
from topsailai.workspace.folder_utils import get_event_channel_socket_path

from cli_topsailai import runtime_target

DEFAULT_HEARTBEAT_INTERVAL = 10.0
DEFAULT_READ_TIMEOUT = 1.0
DEFAULT_RECONNECT_INTERVAL = 0.5
RECV_CHUNK_SIZE = 65536

#: Exit code for a transport or admission failure, matching the runtime
#: endpoint category so a caller can classify it like any other endpoint error.
TRANSPORT_EXIT_CODE = 4

#: Reasons a single connection stopped.
STOP_LIMIT = "limit"
STOP_CLOSED = "closed"
STOP_REJECTED = "rejected"
STOP_UNREACHABLE = "unreachable"
STOP_TIMEOUT = "timeout"

#: Event types the ``--no-tool-calls`` shorthand excludes. It names the
#: payload kinds explicitly instead of using ``tool_call.*``, because that
#: prefix would also drop ``tool_call.warning``, which is a diagnostic about
#: repeated calls rather than tool output. A caller who asked to hide tool
#: payloads did not ask to hide warnings about them. ``tool_call.denied``
#: belongs here because it carries the refused call's arguments, so it is a
#: payload rather than a diagnostic.
NO_TOOL_CALL_EXCLUSIONS = ("tool_call.start", "tool_call.end", "tool_call.denied")


@dataclass
class RuntimeEventsRequest:
    """Describe one normalized event-stream request.

    Attributes:
        session_id: Session identity the target process belongs to.
        pid: Exact process id; always required, because one session may run
            several agents and each owns its own event socket.
        is_task: Select the task stdout kind as ownership evidence. A team
            member writes only ``.task.stdout``, so it is unreachable without
            this flag.
        event_types: Optional server-side filter patterns such as
            ``tool_call.*``; empty means every event type.
        exclude_event_types: Optional client-side exclusion patterns. The
            server filter cannot express negation, so these are matched after a
            frame is decoded and before it is printed. An excluded event is
            neither printed nor counted, so ``max_events`` counts only what the
            caller actually sees.
        max_events: Stop after this many events; None streams until the link
            ends. Mutually exclusive with ``follow``.
        follow: Reconnect after a link drop and keep streaming until the target
            process exits.
        heartbeat_interval: Seconds between heartbeats, so the server can tell a
            live subscriber from a dead one.
        timeout: Connect budget in seconds.
    """

    session_id: str
    pid: int
    is_task: bool = False
    event_types: Optional[List[str]] = None
    exclude_event_types: Optional[List[str]] = None
    max_events: Optional[int] = None
    follow: bool = False
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL
    timeout: float = 5.0


def generate_subscriber_id() -> str:
    """Return a fresh subscriber id for a new subscription."""
    return f"sub-{uuid.uuid4().hex[:12]}"


def parse_event_types(text: Optional[str]) -> Optional[List[str]]:
    """Split a comma-separated filter list, dropping empty entries.

    Args:
        text: Raw option value, or None when the option was not given.

    Returns:
        The filter patterns, or None when no filter was requested.

    Raises:
        ValueError: When the option was given but names no pattern. A caller
            who passed a filter expected filtering, so treating a malformed
            value as "every type" would silently ignore the request.
    """
    if text is None:
        return None
    patterns = [item.strip() for item in text.split(",") if item.strip()]
    if not patterns:
        raise ValueError("Event filter names no pattern")
    return patterns


def parse_exclude_event_types(text: Optional[str]) -> Optional[List[str]]:
    """Split a comma-separated exclusion list, dropping empty entries.

    The server filter is inclusion-only: ``matches_event_type`` understands
    ``*``, an exact type and a trailing ``.*`` prefix, and has no negation
    form. An exclusion therefore cannot be expressed as a server filter, so it
    is applied by the client after a frame is decoded.

    Args:
        text: Raw option value, or None when the option was not given.

    Returns:
        The exclusion patterns, or None when nothing was excluded.

    Raises:
        ValueError: When the option was given but names no pattern. A caller
            who asked to exclude something expected an exclusion, so treating a
            malformed value as "exclude nothing" would silently ignore the
            request.
    """
    if text is None:
        return None
    patterns = [item.strip() for item in text.split(",") if item.strip()]
    if not patterns:
        raise ValueError("Exclusion filter names no pattern")
    return patterns


def is_excluded(event_type: Optional[str], patterns: Optional[List[str]]) -> bool:
    """Return True when an event type matches any exclusion pattern.

    ``matches_event_type`` treats an empty pattern list as "match everything",
    which is the correct meaning for an inclusion filter and the opposite of
    what an empty exclusion list means. The empty case is therefore handled
    here before delegating, so "exclude nothing" can never become "exclude
    everything".

    Args:
        event_type: Concrete event type from the decoded frame.
        patterns: Exclusion patterns, or None when nothing is excluded.

    Returns:
        True when the event must be dropped before it is printed.
    """
    if not patterns or not event_type:
        return False
    return matches_event_type(event_type, patterns)


def _connect(socket_path: str, read_timeout: float) -> socket.socket:
    """Open one Unix stream connection to the event channel.

    Args:
        socket_path: Absolute socket path.
        read_timeout: Per-read timeout so a silent link cannot block forever.

    Returns:
        The connected socket.

    Raises:
        OSError: When the endpoint is absent or refuses the connection.
    """
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(read_timeout)
    try:
        sock.connect(socket_path)
    except OSError:
        sock.close()
        raise
    return sock


def _read_frame(sock: socket.socket, buffer: bytes) -> Tuple[Optional[dict], bytes]:
    """Read one JSONL frame, returning the frame and the remaining buffer.

    Empty lines are skipped iteratively rather than recursively, so a peer that
    sends many blank lines cannot exhaust the stack.

    Args:
        sock: Connected socket.
        buffer: Bytes already received but not yet consumed.

    Returns:
        The decoded frame and the unconsumed remainder, or ``(None, buffer)``
        when the peer closed the link.
    """
    while True:
        while b"\n" not in buffer:
            chunk = sock.recv(RECV_CHUNK_SIZE)
            if not chunk:
                return None, buffer
            buffer += chunk
        line, _, remainder = buffer.partition(b"\n")
        buffer = remainder
        text = line.decode("utf-8", errors="replace").strip()
        if text:
            return decode_frame(text), buffer


def stream_socket(
    socket_path: str,
    *,
    subscriber_id: str,
    event_types: Optional[List[str]] = None,
    exclude_event_types: Optional[List[str]] = None,
    max_events: Optional[int] = None,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
    read_timeout: float = DEFAULT_READ_TIMEOUT,
    deadline: Optional[float] = None,
    emit: Optional[Callable[[str], None]] = None,
    warn: Optional[Callable[[str], None]] = None,
    connect: Optional[Callable[[str, float], socket.socket]] = None,
) -> Tuple[int, str]:
    """Stream one connection and report why it stopped.

    Args:
        socket_path: Absolute event-channel socket path.
        subscriber_id: Client-generated identity, stable across reconnects.
        event_types: Optional server-side filter patterns.
        exclude_event_types: Optional client-side exclusion patterns, applied
            after a frame is decoded and before it is emitted or counted.
        max_events: Stop after this many emitted events; None streams until the
            link ends.
        heartbeat_interval: Seconds between heartbeats.
        read_timeout: Per-read timeout in seconds.
        deadline: Absolute ``time.monotonic()`` value after which the call
            stops with ``STOP_TIMEOUT``. A bounded call needs it because an
            idle but live target never sends an event and never closes the
            link, so without a deadline the command would hang forever and
            break the one-operation-then-exit contract.
        emit: Receives one JSON line per event.
        warn: Receives human-readable diagnostics.
        connect: Injectable connector, so tests never open a real socket.

    Returns:
        A pair of the number of events emitted and one of ``STOP_LIMIT``,
        ``STOP_CLOSED``, ``STOP_REJECTED``, ``STOP_UNREACHABLE`` or
        ``STOP_TIMEOUT``.
    """
    emit = emit or (lambda line: print(line))
    warn = warn or (lambda message: print(message, file=sys.stderr))
    connect = connect or _connect

    try:
        sock = connect(socket_path, read_timeout)
    except OSError as exc:
        warn(f"cannot connect to {socket_path}: {exc}")
        return 0, STOP_UNREACHABLE

    received = 0
    try:
        fields = {"subscriber_id": subscriber_id}
        if event_types:
            fields["filter"] = {"event_types": list(event_types)}
        sock.sendall(encode_frame("subscribe", **fields))

        buffer = b""
        # ``socket.timeout`` is an ``OSError`` subclass, so a slow confirmation
        # would otherwise be reported as a closed link. Retry it until the
        # deadline instead, because the server may still be registering us.
        while True:
            try:
                confirmation, buffer = _read_frame(sock, buffer)
                break
            except socket.timeout:
                if deadline is not None and time.monotonic() >= deadline:
                    return 0, STOP_TIMEOUT
                continue
        if confirmation is None or confirmation.get("type") != "subscribed":
            message = (confirmation or {}).get("message", "no response")
            warn(f"subscription rejected: {message}")
            return 0, STOP_REJECTED

        seq = 0
        last_heartbeat = time.monotonic()
        while True:
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                # An idle but live target sends nothing and keeps the link
                # open, so a bounded call must stop on its own budget.
                return received, STOP_TIMEOUT
            if now - last_heartbeat >= heartbeat_interval:
                seq += 1
                sock.sendall(encode_frame("heartbeat", seq=seq))
                last_heartbeat = now

            try:
                frame, buffer = _read_frame(sock, buffer)
            except socket.timeout:
                continue
            except (OSError, EventChannelProtocolError) as exc:
                warn(f"link ended: {exc}")
                return received, STOP_CLOSED

            if frame is None:
                return received, STOP_CLOSED

            frame_type = frame.get("type")
            if frame_type == "event":
                event = frame.get("event", {})
                if is_excluded(event.get("event_type"), exclude_event_types):
                    # Drop before emitting and before counting: ``max_events``
                    # promises a number of visible events, so counting a
                    # suppressed one would end the stream having printed fewer
                    # events than the caller asked for.
                    continue
                emit(json.dumps(event, ensure_ascii=False))
                received += 1
                if max_events is not None and received >= max_events:
                    return received, STOP_LIMIT
            elif frame_type == "heartbeat_ack":
                continue
            elif frame_type == "error":
                warn(f"event channel error: {frame.get('message', 'unknown')}")
                return received, STOP_REJECTED
            elif frame_type == "unsubscribed":
                return received, STOP_CLOSED
    except OSError as exc:
        warn(f"link ended: {exc}")
        return received, STOP_CLOSED
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _resolve_socket_path(request: RuntimeEventsRequest, task_dir: Path) -> Tuple[
        runtime_target.RuntimeTarget, str]:
    """Resolve the exact target and its event socket, or raise a target error.

    The socket path is composed from the resolved target rather than from a
    module-level constant, so an explicit home directory is honoured.

    Args:
        request: Normalized request.
        task_dir: Task directory of the active home.

    Returns:
        The resolved target and its absolute event socket path.

    Raises:
        runtime_target.RuntimeTargetError: When the target cannot be proven or
            its socket is absent or of the wrong type.
    """
    target = runtime_target.resolve_runtime_target(
        task_dir, session_id=request.session_id, pid=request.pid,
        is_task=request.is_task)
    socket_path = get_event_channel_socket_path(
        str(target.task_dir), target.session_id, target.pid)
    runtime_target.validate_runtime_endpoint(
        target, endpoint_path=Path(socket_path), endpoint_kind="events_socket")
    return target, socket_path


def run_events(
    request: RuntimeEventsRequest,
    task_dir: Path,
    *,
    emit: Optional[Callable[[str], None]] = None,
    warn: Optional[Callable[[str], None]] = None,
    sleep: Callable[[float], None] = time.sleep,
    subscriber_id: Optional[str] = None,
    connect: Optional[Callable[[str, float], socket.socket]] = None,
) -> int:
    """Stream events for one exact process and return a process exit code.

    Without ``follow`` the call is bounded: it returns when the link ends or the
    event limit is reached. With ``follow`` it reconnects after a link drop and
    returns only when the target process is gone, so an agent that exits ends
    the command.

    Args:
        request: Normalized request.
        task_dir: Task directory of the active home.
        emit: Receives one JSON line per event.
        warn: Receives human-readable diagnostics.
        sleep: Injectable delay, so tests never wait.
        subscriber_id: Explicit identity; generated when omitted.
        connect: Injectable connector, so tests never open a real socket.

    Returns:
        Process exit code: 0 for a normal end, the target error category for a
        resolution failure, and ``TRANSPORT_EXIT_CODE`` for a transport or
        admission failure.
    """
    emit = emit or (lambda line: print(line))
    warn = warn or (lambda message: print(message, file=sys.stderr))
    task_dir = Path(task_dir)

    try:
        target, socket_path = _resolve_socket_path(request, task_dir)
    except runtime_target.RuntimeTargetError as exc:
        warn(f"Runtime events failed: {exc.error_code}")
        return exc.exit_code

    subscriber_id = subscriber_id or generate_subscriber_id()
    # A bounded call carries one deadline for the whole invocation, so a target
    # that stays idle cannot hold the command open. Follow mode has no deadline
    # because its exit condition is the target's death, not a time budget.
    deadline = None if request.follow else time.monotonic() + request.timeout
    while True:
        _, reason = stream_socket(
            socket_path, subscriber_id=subscriber_id,
            event_types=request.event_types,
            exclude_event_types=request.exclude_event_types,
            max_events=request.max_events,
            heartbeat_interval=request.heartbeat_interval,
            deadline=deadline, emit=emit, warn=warn, connect=connect)

        if reason == STOP_LIMIT:
            return 0
        if reason == STOP_REJECTED:
            return TRANSPORT_EXIT_CODE
        if not request.follow:
            # A bounded call ends normally on a closed link or on its own
            # deadline; only an unreachable endpoint is a failure.
            return 0 if reason in (STOP_CLOSED, STOP_TIMEOUT) else TRANSPORT_EXIT_CODE

        # Follow mode: the link ended. Exit when the evidence chain can no
        # longer prove this exact instance, otherwise reconnect and keep
        # streaming from the current moment.
        try:
            runtime_target.revalidate_runtime_target(target)
        except runtime_target.RuntimeTargetError:
            return 0
        sleep(DEFAULT_RECONNECT_INTERVAL)


__all__ = [
    "DEFAULT_HEARTBEAT_INTERVAL",
    "DEFAULT_READ_TIMEOUT",
    "DEFAULT_RECONNECT_INTERVAL",
    "NO_TOOL_CALL_EXCLUSIONS",
    "TRANSPORT_EXIT_CODE",
    "RuntimeEventsRequest",
    "generate_subscriber_id",
    "is_excluded",
    "parse_event_types",
    "parse_exclude_event_types",
    "run_events",
    "STOP_LIMIT",
    "STOP_CLOSED",
    "STOP_REJECTED",
    "STOP_UNREACHABLE",
    "STOP_TIMEOUT",
    "stream_socket",
]
