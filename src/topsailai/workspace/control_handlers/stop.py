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
    """Terminate the responding agent process, but only on explicit confirmation.

    The exit is forced, so no cleanup runs: the session metadata keeps
    ``running`` with ``end_ts: null`` and the control socket file is left on
    disk. That is deliberate. An abnormal exit must preserve the on-disk scene
    instead of rewriting state, so the recorded ``running`` status remains the
    truthful evidence that the process did not finalize.

    Because the exit is irreversible and unrecoverable, a request without an
    explicit confirmation is a **dry run**: it reports the target it would end
    and changes nothing. Confirmation is the single payload key ``confirm`` set
    to the boolean ``True``. The guard lives here rather than in the CLI, because
    ``/control.stop`` and any direct socket caller reach this handler without
    passing through the CLI flag.

    Any other payload key is rejected instead of ignored, so a caller cannot
    believe a value such as a delay or a message was honoured when the process
    simply exits. A non-boolean ``confirm`` is rejected too, because a value like
    ``"yes"`` is ambiguous and ambiguity must not authorize a destructive action.
    """

    #: The only payload key this action accepts.
    CONFIRM_KEY = "confirm"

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

    def _confirmed(self, payload: dict) -> bool:
        """Report whether the payload carries an unambiguous confirmation.

        Raises:
            ValueError: when the payload carries an unknown key or a
                non-boolean ``confirm`` value, so the caller can map it to a
                stable rejection token instead of guessing the intent.
        """
        unknown = set(payload) - {self.CONFIRM_KEY}
        if unknown:
            raise ValueError("invalid_payload")
        if self.CONFIRM_KEY not in payload:
            return False
        value = payload[self.CONFIRM_KEY]
        if not isinstance(value, bool):
            raise ValueError("invalid_payload")
        return value

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        """Preview by default; end the process only on explicit confirmation."""
        try:
            confirmed = self._confirmed(request.payload)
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

        if not confirmed:
            logger.warning(
                "stop dry run for session=%s pid=%s caller=%s; nothing was "
                "terminated. Resend with payload {%s: true} to end the process",
                session_id,
                pid,
                describe_caller(context),
                self.CONFIRM_KEY,
            )
            return ControlResponse(
                request_id=request.request_id,
                status="ok",
                result={
                    "action": self.action,
                    "session_id": session_id,
                    "pid": pid,
                    "state": "dry_run",
                    "confirmed": False,
                    "message": (
                        "dry run only; nothing was terminated. Resend with "
                        f"payload {{{self.CONFIRM_KEY}: true}} to end the process"
                    ),
                },
                terminate_process=False,
            )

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
                "confirmed": True,
                "message": (
                    "stop accepted; the process exits immediately after this "
                    "response and no cleanup runs"
                ),
            },
            terminate_process=True,
        )
