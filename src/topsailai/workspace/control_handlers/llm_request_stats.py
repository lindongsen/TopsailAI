"""Read-only control action exposing the active agent's LLM request statistics.

Author: DawsonLin
"""

from __future__ import annotations

from typing import Any

from topsailai.utils.thread_local_tool import get_agent_object
from topsailai.workspace.control_channel.handler import ControlHandler
from topsailai.workspace.control_channel.protocol import ControlContext, ControlRequest, ControlResponse


def _resolve_agent(context: ControlContext) -> Any:
    """Resolve the active agent through the live context, then the thread-local slot."""
    agent_chat = getattr(context, "agent_chat", None)
    agent = getattr(agent_chat, "ai_agent", None) if agent_chat is not None else None
    if agent is None:
        agent = getattr(context, "ai_agent", None)
    if agent is None:
        agent = get_agent_object()
    return agent


class LLMRequestStatsHandler(ControlHandler):
    """Return structured LLM request statistics without changing runtime state."""

    @property
    def action(self) -> str:
        """Expose the read-only wire action name."""
        return "get_llm_request_stats"

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        """Report the tracker snapshot, or an explicit unavailable state."""
        if request.payload:
            return ControlResponse(request.request_id, "error", error="invalid_payload")

        agent = _resolve_agent(context)
        if agent is None:
            return ControlResponse(
                request.request_id,
                "ok",
                result={"state": "unavailable", "reason": "no_active_agent"},
            )

        tracker = getattr(agent, "llm_request_stat", None)
        get_info = getattr(tracker, "get_request_stat_info", None)
        if not callable(get_info):
            return ControlResponse(
                request.request_id,
                "ok",
                result={"state": "unavailable", "reason": "no_request_stat_tracker"},
            )

        snapshot = get_info()
        if not isinstance(snapshot, dict):
            return ControlResponse(
                request.request_id,
                "ok",
                result={"state": "unavailable", "reason": "invalid_stat_snapshot"},
            )
        return ControlResponse(
            request.request_id,
            "ok",
            result={"state": "available", **snapshot},
        )
