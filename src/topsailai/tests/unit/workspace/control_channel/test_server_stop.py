"""Verify the control server exits only after the response frame is delivered.

Author: DawsonLin
"""
import json
import logging
import socket
import threading
from unittest.mock import Mock, patch

import pytest

from topsailai.workspace.control_channel import server as server_module
from topsailai.workspace.control_channel.handler import ControlHandler, ControlHandlerRegistry
from topsailai.workspace.control_channel.protocol import (
    ControlContext, ControlRequest, ControlResponse,
)
from topsailai.workspace.control_channel.server import ControlServer


class _Terminated(Exception):
    """Sentinel standing in for the real exit, which never returns."""

class TerminatingHandler(ControlHandler):
    """Test handler that marks its response for a post-send exit."""

    @property
    def action(self) -> str:
        return "terminate"

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        return ControlResponse(
            request_id=request.request_id,
            status="ok",
            result={"state": "stop_requested"},
            terminate_process=True,
        )


class PlainHandler(ControlHandler):
    """Test handler that must never trigger an exit."""

    @property
    def action(self) -> str:
        return "plain"

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        return ControlResponse(request_id=request.request_id, status="ok", result={"ok": True})


@pytest.fixture
def registry():
    reg = ControlHandlerRegistry()
    reg.register(TerminatingHandler())
    reg.register(PlainHandler())
    return reg


@pytest.fixture
def server(registry):
    return ControlServer(
        socket_path="/tmp/unused-control.sock",
        registry=registry,
        context=ControlContext(),
        backlog=5,
        timeout=0.5,
    )


def _request(action: str, request_id: str = "r1") -> bytes:
    return json.dumps({"request_id": request_id, "action": action}).encode("utf-8") + b"\n"


def test_exit_happens_only_after_the_frame_is_readable(server):
    """Deliver the correlated frame first, then terminate the process.

    The exit primitive reads the frame itself, so the assertion observes the
    exact moment of termination instead of racing a reader thread. It raises a
    sentinel because the real ``os._exit`` never returns; letting the fake
    return would resume the connection loop and block on the next read.
    """
    server_conn, client_conn = socket.socketpair()
    client_conn.settimeout(5)
    observed = {}

    def fake_terminate():
        file_obj = client_conn.makefile("r")
        try:
            observed["line"] = file_obj.readline()
        finally:
            file_obj.close()
        raise _Terminated()

    def client():
        client_conn.sendall(_request("terminate"))

    with patch.object(server_module, "terminate_process_now", side_effect=fake_terminate):
        client_thread = threading.Thread(target=client)
        client_thread.start()
        with pytest.raises(_Terminated):
            server._handle_connection(server_conn)
        client_thread.join(timeout=5)

    assert observed["line"]
    document = json.loads(observed["line"])
    assert document["status"] == "ok"
    assert document["result"] == {"state": "stop_requested"}
    assert "terminate_process" not in document
    client_conn.close()


def test_failed_send_does_not_terminate(server):
    """Never exit when the response could not be written."""
    server_conn, client_conn = socket.socketpair()
    terminate = Mock()

    with patch.object(server_module, "send_bytes", return_value=False), \
            patch.object(server_module, "terminate_process_now", terminate):
        client_conn.sendall(_request("terminate"))
        server._handle_connection(server_conn)

    client_conn.close()
    terminate.assert_not_called()


def test_ordinary_response_does_not_terminate(server):
    """Keep every non-stop action on the normal path."""
    server_conn, client_conn = socket.socketpair()
    terminate = Mock()
    received = {}

    def client():
        client_conn.sendall(_request("plain"))
        file_obj = client_conn.makefile("r")
        try:
            received["line"] = file_obj.readline()
        finally:
            file_obj.close()
            client_conn.close()

    with patch.object(server_module, "terminate_process_now", terminate):
        client_thread = threading.Thread(target=client)
        client_thread.start()
        server._handle_connection(server_conn)
        client_thread.join(timeout=5)

    terminate.assert_not_called()
    assert json.loads(received["line"])["result"] == {"ok": True}


def test_terminate_process_now_flushes_before_exiting():
    """Flush buffered output, then leave the process without running cleanup."""
    stdout_flush = Mock()
    stderr_flush = Mock()
    handler = logging.NullHandler()
    handler.flush = Mock()

    with patch.object(server_module.sys, "stdout", Mock(flush=stdout_flush)), \
            patch.object(server_module.sys, "stderr", Mock(flush=stderr_flush)), \
            patch.object(server_module.logging.getLogger(), "handlers", [handler]), \
            patch.object(server_module.os, "_exit") as exit_mock:
        server_module.terminate_process_now()

    stdout_flush.assert_called_once()
    stderr_flush.assert_called_once()
    handler.flush.assert_called_once()
    exit_mock.assert_called_once_with(0)


def test_flush_failure_does_not_block_the_exit():
    """A broken stream must not prevent the committed termination."""
    broken = Mock()
    broken.flush.side_effect = OSError("stream closed")

    with patch.object(server_module.sys, "stdout", broken), \
            patch.object(server_module.sys, "stderr", broken), \
            patch.object(server_module.logging.getLogger(), "handlers", []), \
            patch.object(server_module.os, "_exit") as exit_mock:
        server_module.terminate_process_now()

    exit_mock.assert_called_once_with(0)
