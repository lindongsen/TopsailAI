"""Read-only control actions exposing the active agent's statistics.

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


def _unavailable(reason: str) -> dict:
    """Build one explicit unavailable statistic block."""
    return {"state": "unavailable", "reason": reason}


def _snapshot(tracker: Any, method_name: str, missing_reason: str) -> dict:
    """Read one tracker through its public snapshot method."""
    method = getattr(tracker, method_name, None)
    if not callable(method):
        return _unavailable(missing_reason)
    try:
        value = method()
    except Exception:
        return _unavailable("snapshot_failed")
    if not isinstance(value, dict):
        return _unavailable("invalid_stat_snapshot")
    return {"state": "available", **value}


def llm_request_snapshot(agent: Any) -> dict:
    """Return the active agent's LLM-request snapshot."""
    return _snapshot(
        getattr(agent, "llm_request_stat", None),
        "get_request_stat_info",
        "no_request_stat_tracker",
    )


def token_snapshot(agent: Any) -> dict:
    """Return the active model's token snapshot."""
    runtime = getattr(agent, "runtime", None)
    return _snapshot(
        getattr(runtime, "token_stat", None),
        "get_token_stat_info",
        "no_token_stat_tracker",
    )


def tool_snapshot(agent: Any) -> dict:
    """Return the active agent's tool snapshot."""
    runtime = getattr(agent, "runtime", None)
    return _snapshot(
        getattr(runtime, "tool_stat", None),
        "get_tool_stat_info",
        "no_tool_stat_tracker",
    )


def turn_snapshot(context: ControlContext) -> dict:
    """Return settled-turn counters owned by the current AgentChat binding."""
    agent_chat = getattr(context, "agent_chat", None)
    binding = getattr(agent_chat, "_stats_binding", None)
    snapshot = getattr(binding, "turn_snapshot", None)
    if not callable(snapshot):
        return _unavailable("no_turn_stat_binding")
    try:
        value = snapshot()
    except Exception:
        return _unavailable("snapshot_failed")
    if not isinstance(value, dict):
        return _unavailable("invalid_stat_snapshot")
    return {"state": "available", **value}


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
            result = _unavailable("no_active_agent")
        else:
            result = llm_request_snapshot(agent)
        return ControlResponse(request.request_id, "ok", result=result)


class AgentStatsHandler(ControlHandler):
    """Return all current process-owned statistics in one read-only response."""

    @property
    def action(self) -> str:
        """Expose the complete statistics wire action name."""
        return "get_agent_stats"

    def handle(self, request: ControlRequest, context: ControlContext) -> ControlResponse:
        """Return four non-duplicated statistic blocks for the active agent."""
        if request.payload:
            return ControlResponse(request.request_id, "error", error="invalid_payload")
        agent = _resolve_agent(context)
        if agent is None:
            unavailable = _unavailable("no_active_agent")
            result = {
                "token_stat": dict(unavailable),
                "tool_stat": dict(unavailable),
                "llm_request_stat": dict(unavailable),
                "turn_stat": dict(unavailable),
            }
        else:
            result = {
                "token_stat": token_snapshot(agent),
                "tool_stat": tool_snapshot(agent),
                "llm_request_stat": llm_request_snapshot(agent),
                "turn_stat": turn_snapshot(context),
            }
        return ControlResponse(request.request_id, "ok", result=result)
