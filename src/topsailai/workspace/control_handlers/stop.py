"""
Stop control handler for the Agent runtime.

The control plane delivers intent and the channel owns the exit. This handler
only decides that the request is a valid stop and marks the response with
``terminate_process``; the server ends the process after the correlated response
frame has been written, because a caller that never receives the frame cannot
tell a successful stop from a transport failure.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-07
Purpose: Provide the control-channel action that terminates the agent process
"""

from __future__ import annotations

import logging
import os

from topsailai.workspace.control_channel.handler import ControlHandler
from topsailai.workspace.control_channel.protocol import (
    ControlContext,
    ControlRequest,
    ControlResponse,
)
from topsailai.workspace.control_handlers.interrupt import _validate_target

logger = logging.getLogger(__name__)


class StopHandler(ControlHandler):
    """Terminate the responding agent process immediately.

    The exit is forced, so no cleanup runs: the session metadata keeps
    ``running`` with ``end_ts: null`` and the control socket file is left on
    disk. That is deliberate. An abnormal exit must preserve the on-disk scene
    instead of rewriting state, so the recorded ``running`` status remains the
    truthful evidence that the process did not finalize.

    The payload must be empty. Accepting a message or a delay would let a caller
    believe a value was honoured when the process simply exits, so an unexpected
    payload is rejected instead of ignored.
    """

    @property
    def action(self) -> str:
        return "stop"

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        """Accept a stop request and mark the response for post-send exit."""
        if request.payload:
            return ControlResponse(
                request_id=request.request_id,
                status="error",
                error="invalid_payload",
            )

        validated = _validate_target(context)
        if isinstance(validated, ControlResponse):
            return ControlResponse(
                request_id=request.request_id,
                status=validated.status,
                result=validated.result,
                error=validated.error,
            )

        session_id, pid, _task_folder = validated
        logger.warning(
            "stop requested for session=%s pid=%s; the process exits after the "
            "response is sent and no cleanup runs",
            session_id,
            pid,
        )
        return ControlResponse(
            request_id=request.request_id,
            status="ok",
            result={
                "action": self.action,
                "session_id": session_id,
                "pid": pid,
                "state": "stop_requested",
                "message": (
                    "stop accepted; the process exits immediately after this "
                    "response and no cleanup runs"
                ),
            },
            terminate_process=True,
        )
