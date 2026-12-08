"""
Server for the control channel module.

Provides a Unix-domain-socket (UDS) server that accepts JSONL control
requests from external processes (e.g. `topsailai_send_control`) and
routes them to registered handlers.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-08-03
Purpose: Control channel server
"""

import atexit
import logging
import os
import socket
import struct
import sys
import threading
from dataclasses import dataclass, replace
from typing import Optional

from topsailai.utils import env_tool
from topsailai.workspace.control_channel.exceptions import ControlProtocolError
from topsailai.workspace.control_channel.handler import ControlHandlerRegistry
from topsailai.workspace.control_channel.protocol import (
    ControlContext,
    ControlResponse,
    decode_request,
    encode_response,
)
from topsailai.workspace.control_channel.transport import (
    create_unix_socket,
    read_jsonl_lines,
    remove_socket_file,
    restrict_socket_permissions,
    send_bytes,
)
from topsailai.workspace.folder_constants import FOLDER_WORKSPACE_TASK
from topsailai.workspace.folder_utils import get_control_socket_path, resolve_session_id_for_files
logger = logging.getLogger(__name__)


DEFAULT_BACKLOG = 128
DEFAULT_TIMEOUT = 30.0

#: Size of the ``struct ucred`` triple (pid, uid, gid) reported by SO_PEERCRED.
_PEERCRED_STRUCT = "3i"


def read_peer_credentials(conn: socket.socket) -> tuple[Optional[int], Optional[int]]:
    """Return the kernel-reported ``(pid, uid)`` of the connected peer.

    The identity comes from the kernel through ``SO_PEERCRED``, never from the
    request payload, because a caller-supplied identity can be forged and would
    make an audit of a destructive action worthless. The value describes the
    process that opened this connection, so it must be read per connection and
    never cached on the shared context.

    Platforms without ``SO_PEERCRED`` (for example macOS or Windows) and any
    socket that cannot report credentials return ``(None, None)``. A missing
    identity is reported as unknown rather than guessed, so a log line never
    claims an attribution the kernel did not provide.

    Args:
        conn: The accepted connection socket.

    Returns:
        A ``(pid, uid)`` tuple, with ``None`` for each value that is unavailable.
    """
    if not hasattr(socket, "SO_PEERCRED"):
        return None, None
    try:
        raw = conn.getsockopt(
            socket.SOL_SOCKET,
            socket.SO_PEERCRED,
            struct.calcsize(_PEERCRED_STRUCT),
        )
        pid, uid, _gid = struct.unpack(_PEERCRED_STRUCT, raw)
    except (OSError, struct.error) as error:
        logger.warning("Failed to read control channel peer credentials: %s", error)
        return None, None
    return pid, uid


def _flush_output_streams() -> None:
    """Flush buffered output and logging handlers before a forced exit.

    Flushing only delivers bytes that were already produced; it never invents
    state. A failure is logged and never blocks the exit, because the caller has
    already committed to terminating the process.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception as error:
            logger.warning("Failed to flush an output stream before exit: %s", error)
    for handler in logging.getLogger().handlers:
        try:
            handler.flush()
        except Exception as error:
            logger.warning("Failed to flush a logging handler before exit: %s", error)


def terminate_process_now() -> None:
    """End the responding process immediately, skipping every cleanup path.

    This is the forced-exit primitive behind the ``stop`` control action. It is
    called only after the correlated response frame has been written, because a
    caller that never receives the frame cannot distinguish a successful stop
    from a transport failure.

    ``os._exit`` is an abnormal termination: ``atexit`` handlers do not run, so
    the session metadata keeps ``running`` with ``end_ts: null`` and the control
    socket file is left on disk. That is deliberate and matches the project rule
    that an abnormal exit must preserve the on-disk scene instead of rewriting
    state. The stale socket is harmless: ``create_unix_socket`` removes an
    existing endpoint before binding, and the activity probe treats a refused
    connection as not alive.
    """
    _flush_output_streams()
    logger.warning("Control channel stop requested; terminating process %s now", os.getpid())
    os._exit(0)


def resolve_socket_path(session_id: Optional[str] = None) -> str:
    """Resolve the default control channel socket path.

    The path follows the session-scoped convention used by other runtime files:
    ``{FOLDER_WORKSPACE_TASK}/{session_id}.{pid}.session.sock``.

    Args:
        session_id: Optional explicit session ID. When omitted or empty, the
            session id is resolved via ``resolve_session_id_for_files``.

    Returns:
        Absolute path for the control socket.
    """
    if not session_id:
        session_id = resolve_session_id_for_files()
    return get_control_socket_path(FOLDER_WORKSPACE_TASK, session_id, os.getpid())

def get_backlog() -> int:
    """Return the configured listen backlog."""
    return env_tool.EnvReaderInstance.get(
        "TOPSAILAI_CONTROL_CHANNEL_BACKLOG",
        default=DEFAULT_BACKLOG,
        formatter=int,
    ) or DEFAULT_BACKLOG


def get_timeout() -> Optional[float]:
    """Return the configured accept timeout in seconds, or None for blocking."""
    value = env_tool.EnvReaderInstance.get(
        "TOPSAILAI_CONTROL_CHANNEL_TIMEOUT",
        default=DEFAULT_TIMEOUT,
        formatter=float,
    )
    if value is None or value <= 0:
        return None
    return value


class ControlServer:
    """Unix Domain Socket server for the runtime control channel.

    Attributes:
        socket_path: Path to the UDS endpoint.
        registry: Handler registry for dispatching requests.
        context: Runtime context passed to handlers.
        backlog: Listen backlog size.
        timeout: Accept timeout in seconds.
    """

    def __init__(
        self,
        socket_path: str,
        registry: ControlHandlerRegistry,
        context: ControlContext,
        backlog: Optional[int] = None,
        timeout: Optional[float] = None,
    ):
        self.socket_path = socket_path
        self.registry = registry
        self.context = context
        self.backlog = backlog if backlog is not None else get_backlog()
        self.timeout = timeout if timeout is not None else get_timeout()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        """Start the control channel server in a background thread."""
        if self._thread is not None and self._thread.is_alive():
            logger.warning("control server already running on %s", self.socket_path)
            return

        self._stop_event.clear()
        self._sock = create_unix_socket(self.socket_path, backlog=self.backlog)
        restrict_socket_permissions(self.socket_path)
        self._sock.settimeout(self.timeout)

        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        atexit.register(self.stop)
        logger.info("control channel listening on %s", self.socket_path)

    def stop(self) -> None:
        """Stop the control channel server and clean up the socket file."""
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as wake_socket:
                    wake_socket.connect(self.socket_path)
            except OSError:
                pass
            try:
                sock.close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5)
            if self._thread.is_alive():
                logger.warning("control server thread did not stop within timeout")
        remove_socket_file(self.socket_path)
        try:
            atexit.unregister(self.stop)
        except Exception:
            pass

    def is_running(self) -> bool:
        """Return True if the server thread is currently running."""
        return self._thread is not None and self._thread.is_alive()

    def _serve(self) -> None:
        """Main accept loop running in the background thread."""
        while not self._stop_event.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            client_thread = threading.Thread(
                target=self._handle_connection,
                args=(conn,),
                daemon=True,
            )
            client_thread.start()

    def _handle_connection(self, conn: socket.socket) -> None:
        """Handle a single client connection until it closes.

        A response may carry ``terminate_process``. The process is ended only
        after the correlated frame was actually written, because a caller that
        never receives the frame cannot tell a successful stop from a transport
        failure. The write side is shut down first so the client observes a clean
        end of stream instead of a reset.

        The caller identity is read once from the kernel for this connection and
        attached to a per-connection copy of the shared context. The shared
        context is never mutated, because it is built once at startup and reused
        by every connection: writing a peer into it would make every later
        request report the identity of whichever caller connected last.
        """
        caller_pid, caller_uid = read_peer_credentials(conn)
        context = replace(self.context, caller_pid=caller_pid, caller_uid=caller_uid)
        with conn:
            while not self._stop_event.is_set():
                try:
                    line = read_jsonl_lines(conn)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if line is None:
                    break
                if not line:
                    continue
                response = self._dispatch(line, context)
                encoded = encode_response(response)
                if not send_bytes(conn, encoded):
                    break
                if response.terminate_process:
                    self._shutdown_write_side(conn)
                    terminate_process_now()

    @staticmethod
    def _shutdown_write_side(conn: socket.socket) -> None:
        """Signal end of stream so the client reads the frame before the exit."""
        try:
            conn.shutdown(socket.SHUT_WR)
        except OSError as error:
            logger.warning("Failed to shut down the control write side: %s", error)

    def _dispatch(self, raw: str, context: Optional[ControlContext] = None) -> ControlResponse:
        """Decode and dispatch a single raw JSONL line.

        Args:
            raw: A single JSONL line received from the client.
            context: The per-connection context carrying the caller identity.
                When omitted, the shared context is used, which reports an
                unknown caller instead of inventing one.

        Returns:
            The handler response for the decoded request.
        """
        if context is None:
            context = self.context
        try:
            request = decode_request(raw)
        except ControlProtocolError as e:
            return ControlResponse(
                request_id=e.request_id,
                status="error",
                error=e.message,
            )
        return self.registry.handle(request, context)


@dataclass
class _ServerEntry:
    """Internal record for a shared ControlServer instance."""

    server: ControlServer
    ref_count: int = 1


# Process-level registry mapping (session_id, pid) to a shared ControlServer.
# This guarantees that only one control server is started per session+pid
# combination inside a single process, even when multiple AgentChat instances
# (e.g. subagents) are created for the same session.
_control_servers: dict[tuple[str, int], _ServerEntry] = {}
_servers_lock = threading.Lock()


def get_or_start_control_server(
    session_id: str,
    pid: int,
    registry: ControlHandlerRegistry,
    context: ControlContext,
    socket_path: Optional[str] = None,
    backlog: Optional[int] = None,
    timeout: Optional[float] = None,
) -> ControlServer:
    """Return an existing ControlServer for (session_id, pid) or create one.

    The server is shared across all callers in the same process that target
    the same session and pid. Reference counting keeps the server alive until
    the last caller releases it.

    Args:
        session_id: Session identifier.
        pid: Process identifier.
        registry: Handler registry for dispatching requests.
        context: Runtime context passed to handlers. The context of the first
            caller is used for the lifetime of the shared server.
        socket_path: Optional explicit socket path. Defaults to the standard
            session-scoped path.
        backlog: Optional listen backlog.
        timeout: Optional accept timeout.

    Returns:
        The shared ControlServer instance.
    """
    key = (session_id, pid)
    with _servers_lock:
        entry = _control_servers.get(key)
        if entry is not None and entry.server.is_running():
            entry.ref_count += 1
            logger.debug(
                "reusing control server for session=%s pid=%s (ref_count=%s)",
                session_id,
                pid,
                entry.ref_count,
            )
            return entry.server

        if socket_path is None:
            socket_path = resolve_socket_path(session_id)

        server = ControlServer(
            socket_path=socket_path,
            registry=registry,
            context=context,
            backlog=backlog,
            timeout=timeout,
        )
        server.start()
        _control_servers[key] = _ServerEntry(server=server, ref_count=1)
        logger.info(
            "started shared control channel server at %s for session=%s pid=%s",
            socket_path,
            session_id,
            pid,
        )
        return server


def release_control_server(
    session_id: str,
    pid: int,
    server: Optional[ControlServer] = None,
) -> None:
    """Release one reference to the shared ControlServer for (session_id, pid).

    When the reference count reaches zero, the server is stopped and the
    socket file is removed.

    Args:
        session_id: Session identifier.
        pid: Process identifier.
        server: Optional server instance to validate against the registry.
    """
    key = (session_id, pid)
    with _servers_lock:
        entry = _control_servers.get(key)
        if entry is None:
            logger.debug(
                "no shared control server to release for session=%s pid=%s",
                session_id,
                pid,
            )
            return
        if server is not None and entry.server is not server:
            logger.warning(
                "release_control_server called with mismatched server for session=%s pid=%s",
                session_id,
                pid,
            )
            return

        entry.ref_count -= 1
        logger.debug(
            "released control server for session=%s pid=%s (ref_count=%s)",
            session_id,
            pid,
            entry.ref_count,
        )
        if entry.ref_count <= 0:
            try:
                entry.server.stop()
            except Exception as e:
                logger.warning("failed to stop shared control server: %s", e)
            _control_servers.pop(key, None)
            logger.info(
                "stopped shared control channel server for session=%s pid=%s",
                session_id,
                pid,
            )
