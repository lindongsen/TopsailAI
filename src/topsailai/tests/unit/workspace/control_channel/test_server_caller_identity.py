"""
Unit tests for control channel caller identity.

The control channel must be able to attribute a request to the process that
actually sent it, because a destructive action such as ``stop`` is otherwise
unattributable from the victim's own log. Identity is read from the kernel
through ``SO_PEERCRED`` and must never be taken from the request payload, which
a caller can forge.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-08
Purpose: Test kernel-reported caller identity on the control channel
"""

import json
import logging
import os
import socket
import tempfile
import time

import pytest

from topsailai.workspace.control_channel.handler import ControlHandler, ControlHandlerRegistry
from topsailai.workspace.control_channel.protocol import (
    ControlContext,
    ControlRequest,
    ControlResponse,
    describe_caller,
)
from topsailai.workspace.control_channel.server import (
    ControlServer,
    read_peer_credentials,
)
from topsailai.workspace.control_handlers.stop import StopHandler


class CapturingHandler(ControlHandler):
    """Record the context of every request so a test can inspect the caller."""

    def __init__(self):
        self.contexts = []

    @property
    def action(self) -> str:
        return "capture"

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        self.contexts.append(context)
        return ControlResponse(
            request_id=request.request_id,
            status="ok",
            result={"captured": True},
        )


def _send(socket_path: str, request: dict) -> dict:
    """Send one request over a real UDS connection and return the response."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.connect(socket_path)
        sock.sendall(json.dumps(request).encode("utf-8") + b"\n")
        file_obj = sock.makefile("r")
        try:
            line = file_obj.readline()
        finally:
            file_obj.close()
    assert line
    return json.loads(line.strip())


@pytest.fixture
def socket_path():
    """Provide a temporary socket path that is removed with the directory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        yield os.path.join(tmpdir, "control.sock")


@pytest.fixture
def capturing():
    """Provide a handler that records the context of each request."""
    return CapturingHandler()


@pytest.fixture
def server(socket_path, capturing):
    """Provide a started server whose shared context carries no caller."""
    registry = ControlHandlerRegistry()
    registry.register(capturing)
    srv = ControlServer(
        socket_path=socket_path,
        registry=registry,
        context=ControlContext(session_id="shared-session", pid=os.getpid()),
        backlog=5,
        timeout=0.5,
    )
    srv.start()
    time.sleep(0.1)
    yield srv
    srv.stop()


class TestPeerCredentialReading:
    """Tests for the kernel-reported peer identity."""

    def test_real_connection_reports_the_client_pid(self, socket_path):
        """A real UDS connection must report the connecting process identity."""
        server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server_sock.bind(socket_path)
        server_sock.listen(1)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.connect(socket_path)
            conn, _ = server_sock.accept()
            try:
                pid, uid = read_peer_credentials(conn)
            finally:
                conn.close()
        finally:
            client.close()
            server_sock.close()

        assert pid == os.getpid()
        assert uid == os.getuid()

    def test_missing_so_peercred_reports_unknown(self, socket_path, monkeypatch):
        """A platform without SO_PEERCRED must report unknown, never a guess."""
        monkeypatch.delattr(socket, "SO_PEERCRED", raising=False)

        server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server_sock.bind(socket_path)
        server_sock.listen(1)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.connect(socket_path)
            conn, _ = server_sock.accept()
            try:
                assert read_peer_credentials(conn) == (None, None)
            finally:
                conn.close()
        finally:
            client.close()
            server_sock.close()

    def test_getsockopt_failure_reports_unknown_and_logs(self, socket_path, monkeypatch, caplog):
        """A failing credential read must degrade to unknown and stay diagnosable."""
        class BrokenSocket:
            """Socket double whose credential read always fails."""

            def getsockopt(self, *_args, **_kwargs):
                raise OSError("credential read refused")

        with caplog.at_level(logging.WARNING):
            assert read_peer_credentials(BrokenSocket()) == (None, None)

        assert "Failed to read control channel peer credentials" in caplog.text


class TestCallerIdentityPlumbing:
    """Tests that the server attaches the caller to each connection."""

    def test_handler_receives_the_caller_pid(self, server, socket_path, capturing):
        """The handler must see the identity of the process that connected."""
        _send(socket_path, {"request_id": "r1", "action": "capture"})

        assert len(capturing.contexts) == 1
        assert capturing.contexts[0].caller_pid == os.getpid()
        assert capturing.contexts[0].caller_uid == os.getuid()

    def test_shared_context_is_never_mutated(self, server, socket_path, capturing):
        """Two connections must not leave caller identity on the shared context."""
        _send(socket_path, {"request_id": "r1", "action": "capture"})
        _send(socket_path, {"request_id": "r2", "action": "capture"})

        assert len(capturing.contexts) == 2
        assert server.context.caller_pid is None
        assert server.context.caller_uid is None
        assert server.context.session_id == "shared-session"

    def test_each_connection_gets_its_own_context_object(self, server, socket_path, capturing):
        """Per-connection copies must be distinct objects, not one shared instance."""
        _send(socket_path, {"request_id": "r1", "action": "capture"})
        _send(socket_path, {"request_id": "r2", "action": "capture"})

        first, second = capturing.contexts
        assert first is not second
        assert first is not server.context

    def test_unknown_caller_when_credentials_unavailable(self, socket_path, capturing, monkeypatch):
        """Without SO_PEERCRED the handler must see an unknown caller."""
        monkeypatch.delattr(socket, "SO_PEERCRED", raising=False)
        registry = ControlHandlerRegistry()
        registry.register(capturing)
        srv = ControlServer(
            socket_path=socket_path,
            registry=registry,
            context=ControlContext(session_id="shared-session", pid=os.getpid()),
            backlog=5,
            timeout=0.5,
        )
        srv.start()
        time.sleep(0.1)
        try:
            _send(socket_path, {"request_id": "r1", "action": "capture"})
        finally:
            srv.stop()

        assert capturing.contexts[0].caller_pid is None
        assert capturing.contexts[0].caller_uid is None
        assert describe_caller(capturing.contexts[0]) == "unknown"


class TestDescribeCaller:
    """Tests for the log rendering of the caller identity."""

    def test_unknown_marker_is_explicit(self):
        """An absent identity must render as a visible marker, not an empty string."""
        assert describe_caller(ControlContext()) == "unknown"

    def test_known_identity_renders_pid_and_uid(self):
        """A known identity must render both values."""
        assert describe_caller(ControlContext(caller_pid=123, caller_uid=0)) == "pid=123 uid=0"

    def test_partial_identity_still_renders(self):
        """A partially known identity must not be reported as fully unknown."""
        assert describe_caller(ControlContext(caller_pid=123)) == "pid=123 uid=None"


class TestStopLogsTheCaller:
    """Tests that the stop handler records who asked for the termination."""

    def test_stop_logs_the_caller(self, caplog):
        """An accepted stop must name the caller in the warning it emits."""
        context = ControlContext(
            session_id="victim-session",
            pid=4321,
            task_folder="/tmp/tasks",
            caller_pid=98765,
            caller_uid=1000,
        )
        with caplog.at_level(logging.WARNING):
            response = StopHandler().handle(
                ControlRequest("stop-1", "stop"),
                context,
            )

        assert response.terminate_process is True
        assert "stop requested for session=victim-session pid=4321" in caplog.text
        assert "caller=pid=98765 uid=1000" in caplog.text

    def test_rejected_payload_logs_no_termination(self, caplog):
        """A rejected request must not emit a termination record.

        The warning states that the process exits, so emitting it for a request
        that was refused would make the log claim an exit that never happened.
        """
        context = ControlContext(
            session_id="victim-session",
            pid=4321,
            task_folder="/tmp/tasks",
            caller_pid=98765,
            caller_uid=1000,
        )
        with caplog.at_level(logging.WARNING):
            response = StopHandler().handle(
                ControlRequest("stop-2", "stop", {"confirm": True}),
                context,
            )

        assert response.terminate_process is False
        assert "stop requested" not in caplog.text

    def test_stop_without_caller_identity_logs_unknown(self, caplog):
        """A stop from an unattributable caller must say so instead of omitting it."""
        context = ControlContext(
            session_id="victim-session",
            pid=4321,
            task_folder="/tmp/tasks",
        )
        with caplog.at_level(logging.WARNING):
            StopHandler().handle(
                ControlRequest("stop-3", "stop"),
                context,
            )

        assert "caller=unknown" in caplog.text

    def test_caller_identity_is_not_added_to_the_result_payload(self, caplog):
        """Attribution belongs in the log; the response contract stays unchanged."""
        context = ControlContext(
            session_id="victim-session",
            pid=4321,
            task_folder="/tmp/tasks",
            caller_pid=98765,
            caller_uid=1000,
        )
        with caplog.at_level(logging.WARNING):
            response = StopHandler().handle(
                ControlRequest("stop-4", "stop"),
                context,
            )

        assert "caller_pid" not in response.result
        assert "caller_uid" not in response.result
