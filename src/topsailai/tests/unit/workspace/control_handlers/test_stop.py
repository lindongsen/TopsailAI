"""Verify the stop handler previews by default and exits only on confirmation.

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


def test_empty_payload_is_a_dry_run():
    """Treat a request without confirmation as a preview that changes nothing.

    The exit is irreversible, so the default must be the safe one: report the
    target that would be ended and leave the process running.
    """
    response = StopHandler().handle(ControlRequest("stop-001", "stop"), _context())
    assert response.request_id == "stop-001"
    assert response.status == "ok"
    assert response.error is None
    assert response.terminate_process is False
    assert response.result == {
        "action": "stop",
        "session_id": "session-example",
        "pid": 4321,
        "state": "dry_run",
        "confirmed": False,
        "message": (
            "dry run only; nothing was terminated. Resend with "
            "payload {confirm: true} to end the process"
        ),
    }


def test_confirmed_payload_requests_termination():
    """End the process only when the payload carries an explicit confirmation."""
    response = StopHandler().handle(
        ControlRequest("stop-002", "stop", {"confirm": True}), _context(),
    )
    assert response.status == "ok"
    assert response.error is None
    assert response.terminate_process is True
    assert response.result == {
        "action": "stop",
        "session_id": "session-example",
        "pid": 4321,
        "state": "stop_requested",
        "confirmed": True,
        "message": (
            "stop accepted; the process exits immediately after this "
            "response and no cleanup runs"
        ),
    }


def test_explicit_false_confirmation_is_a_dry_run():
    """Honour an explicit refusal as a preview rather than an error."""
    response = StopHandler().handle(
        ControlRequest("stop-003", "stop", {"confirm": False}), _context(),
    )
    assert response.status == "ok"
    assert response.terminate_process is False
    assert response.result["state"] == "dry_run"


@pytest.mark.parametrize("payload", [
    {"message": "please"},
    {"timeout_seconds": 5},
    {"reason": ""},
    {"extra": False},
    {"confirm": True, "delay": 5},
])
def test_unknown_payload_key_is_rejected(payload):
    """Reject any key other than confirm so no value looks honoured."""
    response = StopHandler().handle(
        ControlRequest("stop-bad", "stop", payload), _context(),
    )
    assert response.status == "error"
    assert response.error == "invalid_payload"
    assert response.terminate_process is False


@pytest.mark.parametrize("value", ["yes", "true", 1, 0, None, [], {}])
def test_non_boolean_confirmation_is_rejected(value):
    """Reject an ambiguous confirmation instead of guessing its intent.

    A truthy string or integer is exactly the kind of value a caller might
    believe was accepted, so ambiguity must not authorize a destructive action.
    """
    response = StopHandler().handle(
        ControlRequest("stop-ambiguous", "stop", {"confirm": value}), _context(),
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
    response = StopHandler().handle(
        ControlRequest("stop-target", "stop", {"confirm": True}), context,
    )
    assert response.status == "ok"
    assert response.terminate_process is True
    assert response.result["session_id"]
    assert response.result["pid"] == (context.pid if context.pid is not None else os.getpid())


def test_dry_run_reports_the_resolved_target():
    """Report the target a dry run would have ended, so the preview is useful."""
    response = StopHandler().handle(ControlRequest("stop-dry", "stop"), _context())
    assert response.result["session_id"] == "session-example"
    assert response.result["pid"] == 4321


def test_terminate_flag_never_reaches_the_wire():
    """Keep the internal exit instruction out of the client contract."""
    response = StopHandler().handle(
        ControlRequest("stop-004", "stop", {"confirm": True}), _context(),
    )
    wire = encode_response(response)
    assert wire.endswith(b"\n")
    document = json.loads(wire)
    assert "terminate_process" not in document
    assert document["status"] == "ok"
    assert document["result"]["state"] == "stop_requested"


def test_dry_run_wire_document_carries_no_exit_instruction():
    """Keep a preview on the wire indistinguishable from any other ok response."""
    response = StopHandler().handle(ControlRequest("stop-005", "stop"), _context())
    document = json.loads(encode_response(response))
    assert "terminate_process" not in document
    assert document["result"]["state"] == "dry_run"


def test_registered_by_automatic_discovery():
    """Register the handler through package discovery, not manual wiring."""
    registry = ControlHandlerRegistry()
    register_control_handlers(registry)
    response = registry.handle(
        ControlRequest("stop-006", "stop", {"confirm": True}), _context(),
    )
    assert response.status == "ok"
    assert response.terminate_process is True


def test_discovery_keeps_the_dry_run_default():
    """Keep the safe default when the request arrives through the registry."""
    registry = ControlHandlerRegistry()
    register_control_handlers(registry)
    response = registry.handle(ControlRequest("stop-007", "stop"), _context())
    assert response.status == "ok"
    assert response.terminate_process is False
