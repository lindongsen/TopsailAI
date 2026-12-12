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
    describe_caller,
)
from topsailai.workspace.control_handlers.interrupt import _validate_target

logger = logging.getLogger(__name__)


class StopHandler(ControlHandler):
    """Terminate the responding agent process.

    The exit is forced, so no cleanup runs: the session metadata keeps
    ``running`` with ``end_ts: null`` and the control socket file is left on
    disk. That is deliberate. An abnormal exit must preserve the on-disk scene
    instead of rewriting state, so the recorded ``running`` status remains the
    truthful evidence that the process did not finalize.

    The request carries no confirmation key. Reaching this handler is the
    authorization: the control socket is a privileged local channel, and the
    human-facing confirmation belongs to the surface a person operates.
    ``topsailai_send_control`` therefore previews by default and sends only with
    ``--yes``, so an operator is asked before the request is written. A direct
    socket caller has already decided to address this endpoint, and requiring it
    to repeat that decision inside the payload would add a second, weaker gate
    without adding a decision.

    The payload must still be empty. Any key is rejected instead of ignored, so a
    caller cannot believe a value such as a delay or a message was honoured when
    the process simply exits.
    """

    @property
    def action(self) -> str:
        return "stop"

    def _reject(self, request_id: str, error: str) -> ControlResponse:
        """Return a stable rejection without touching the runtime context."""
        return ControlResponse(
            request_id=request_id,
            status="error",
            error=error,
        )

    def _validate_payload(self, payload: dict) -> None:
        """Reject any payload key, because this action accepts no parameters.

        Raises:
            ValueError: when the payload carries any key, so the caller can map
                it to a stable rejection token instead of guessing the intent.
        """
        if payload:
            raise ValueError("invalid_payload")

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        """End the responding process after the correlated response is sent."""
        try:
            self._validate_payload(request.payload)
        except ValueError:
            return self._reject(request.request_id, "invalid_payload")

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
            "stop requested for session=%s pid=%s caller=%s; the process exits "
            "after the response is sent and no cleanup runs",
            session_id,
            pid,
            describe_caller(context),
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
