"""Verify the stop handler accepts only an empty payload and marks the exit.

Author: DawsonLin
"""
import json
import os

import pytest

from topsailai.workspace.control_channel.handler import ControlHandlerRegistry
from topsailai.workspace.control_channel.protocol import (
    ControlContext, ControlRequest, encode_response,
)
from topsailai.workspace.control_handlers import register_control_handlers
from topsailai.workspace.control_handlers.stop import StopHandler


def _context():
    """Return a fully resolved context so validation cannot mask the payload rule."""
    return ControlContext(session_id="session-example", pid=4321, task_folder="/tmp/tasks")


def test_action():
    """Expose the stop wire action without constructor arguments."""
    assert StopHandler().action == "stop"


def test_empty_payload_requests_termination():
    """Accept an empty payload and mark the response for the post-send exit."""
    response = StopHandler().handle(ControlRequest("stop-001", "stop"), _context())
    assert response.request_id == "stop-001"
    assert response.status == "ok"
    assert response.error is None
    assert response.terminate_process is True
    assert response.result == {
        "action": "stop",
        "session_id": "session-example",
        "pid": 4321,
        "state": "stop_requested",
        "message": (
            "stop accepted; the process exits immediately after this "
            "response and no cleanup runs"
        ),
    }


@pytest.mark.parametrize("payload", [
    {"message": "please"}, {"timeout_seconds": 5}, {"reason": ""}, {"extra": False},
])
def test_nonempty_payload_is_rejected(payload):
    """Reject any payload so a caller cannot believe a value was honoured."""
    response = StopHandler().handle(
        ControlRequest("stop-bad", "stop", payload), _context(),
    )
    assert response.status == "error"
    assert response.error == "invalid_payload"
    assert response.terminate_process is False


def test_payload_is_rejected_before_context_access():
    """Reject a payload without touching the runtime context."""
    response = StopHandler().handle(
        ControlRequest("stop-bad", "stop", {"extra": True}), object(),
    )
    assert response.error == "invalid_payload"
    assert response.terminate_process is False


@pytest.mark.parametrize("context", [
    ControlContext(session_id="", pid=4321, task_folder="/tmp/tasks"),
    ControlContext(session_id="s", pid=None, task_folder="/tmp/tasks"),
    ControlContext(session_id="s", pid=4321, task_folder=""),
])
def test_unresolved_target_falls_back_to_process_defaults(context):
    """Resolve an absent target the same way hard_interrupt does.

    Every resolver falls back to a process default, so a stop request never
    fails for a missing selector. The resolved identity is reported back so the
    caller can see which process was actually targeted.
    """
    response = StopHandler().handle(ControlRequest("stop-target", "stop"), context)
    assert response.status == "ok"
    assert response.terminate_process is True
    assert response.result["session_id"]
    assert response.result["pid"] == (context.pid if context.pid is not None else os.getpid())


def test_terminate_flag_never_reaches_the_wire():
    """Keep the internal exit instruction out of the client contract."""
    response = StopHandler().handle(ControlRequest("stop-002", "stop"), _context())
    wire = encode_response(response)
    assert wire.endswith(b"\n")
    document = json.loads(wire)
    assert "terminate_process" not in document
    assert document["status"] == "ok"
    assert document["result"]["state"] == "stop_requested"


def test_registered_by_automatic_discovery():
    """Register the handler through package discovery, not manual wiring."""
    registry = ControlHandlerRegistry()
    register_control_handlers(registry)
    response = registry.handle(ControlRequest("stop-003", "stop"), _context())
    assert response.status == "ok"
    assert response.terminate_process is True
