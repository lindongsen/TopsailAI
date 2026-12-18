"""Verify the read-only LLM request statistics handler.

Author: DawsonLin
"""

import json
from types import SimpleNamespace

from topsailai.context.llm_request_stat import LLMRequestStat
from topsailai.workspace.control_channel.handler import ControlHandlerRegistry
from topsailai.workspace.control_channel.protocol import (
    ControlContext,
    ControlRequest,
    encode_response,
)
from topsailai.workspace.control_handlers import register_control_handlers
from topsailai.workspace.control_handlers.llm_request_stats import (
    AgentStatsHandler, LLMRequestStatsHandler,
)


def _request():
    """Build a request for the new read-only action."""
    return ControlRequest("stats-001", "get_llm_request_stats")


def test_action_name():
    """Expose the read-only wire action name."""
    assert LLMRequestStatsHandler().action == "get_llm_request_stats"


def test_available_snapshot_fields():
    """Return the tracker snapshot once a request has been tracked."""
    tracker = LLMRequestStat(clock=lambda: 100.0)
    ticket = tracker.start_request()
    tracker.finish_request(ticket, timestamp=102.0)
    agent = SimpleNamespace(llm_request_stat=tracker)
    context = ControlContext(agent_chat=SimpleNamespace(ai_agent=agent))

    response = LLMRequestStatsHandler().handle(_request(), context)

    assert response.status == "ok"
    assert response.error is None
    result = response.result
    assert result["state"] == "available"
    assert result["total_requests"] == 1
    assert result["requests_per_minute"] == 1
    assert result["request_successes"] == 0
    assert result["request_failures"] == 0
    assert result["request_failures_5m"] == 0
    assert result["content_mistakes"] == 0
    assert result["content_mistakes_5m"] == 0
    assert result["request_duration_p95_sec"] == 2.0
    assert json.loads(encode_response(response))["result"] == result


def test_available_through_context_ai_agent():
    """Resolve the agent from ControlContext.ai_agent as well."""
    tracker = LLMRequestStat(clock=lambda: 50.0)
    tracker.record_request()
    agent = SimpleNamespace(llm_request_stat=tracker)
    context = ControlContext(ai_agent=agent)

    response = LLMRequestStatsHandler().handle(_request(), context)

    assert response.status == "ok"
    assert response.result["state"] == "available"
    assert response.result["total_requests"] == 1


def test_unavailable_without_tracker():
    """Report an explicit unavailable state instead of zeroed metrics."""
    agent = SimpleNamespace(llm_request_stat=None)
    context = ControlContext(agent_chat=SimpleNamespace(ai_agent=agent))

    response = LLMRequestStatsHandler().handle(_request(), context)

    assert response.status == "ok"
    assert response.error is None
    assert response.result == {
        "state": "unavailable",
        "reason": "no_request_stat_tracker",
    }


def test_unavailable_without_agent():
    """Report unavailable when no agent is reachable at all."""
    response = LLMRequestStatsHandler().handle(_request(), ControlContext())

    assert response.status == "ok"
    assert response.result == {"state": "unavailable", "reason": "no_active_agent"}


def test_rejects_payload():
    """Reject an unexpected payload before reading any statistics."""
    response = LLMRequestStatsHandler().handle(
        ControlRequest("stats-bad", "get_llm_request_stats", {"window": 10}),
        ControlContext(),
    )

    assert response.status == "error"
    assert response.error == "invalid_payload"
    assert response.result is None


def test_auto_discovery_registers_action():
    """The new action is registered by package auto-discovery."""
    registry = ControlHandlerRegistry()
    register_control_handlers(registry)
    assert "get_llm_request_stats" in registry.list_actions()


def test_complete_action_has_four_nonduplicated_blocks():
    """One complete response publishes each statistic exactly once."""
    request_tracker = LLMRequestStat(clock=lambda: 100.0)
    request_tracker.record_request()
    request_tracker.record_request_failure()
    request_tracker.record_content_mistake()
    token = SimpleNamespace(get_token_stat_info=lambda: {"total_usage_tokens": 90})
    tool = SimpleNamespace(get_tool_stat_info=lambda: {
        "total_calls": 3, "tool_call_failures_5m": 2,
    })
    runtime = SimpleNamespace(token_stat=token, tool_stat=tool)
    agent = SimpleNamespace(runtime=runtime, llm_request_stat=request_tracker)
    binding = SimpleNamespace(turn_snapshot=lambda: {
        "total_count": 1, "failure_count": 0,
        "back_count": 0, "interrupt_count": 0,
    })
    chat = SimpleNamespace(ai_agent=agent, _stats_binding=binding)
    response = AgentStatsHandler().handle(
        ControlRequest("all-stats", "get_agent_stats"),
        ControlContext(agent_chat=chat),
    )
    assert response.status == "ok"
    assert set(response.result) == {
        "token_stat", "tool_stat", "llm_request_stat", "turn_stat",
    }
    assert "agent_stats" not in response.result
    assert response.result["token_stat"]["total_usage_tokens"] == 90
    assert response.result["tool_stat"]["total_calls"] == 3
    assert response.result["tool_stat"]["tool_call_failures_5m"] == 2
    assert response.result["llm_request_stat"]["total_requests"] == 1
    assert response.result["llm_request_stat"]["request_failures_5m"] == 1
    assert response.result["llm_request_stat"]["content_mistakes"] == 1
    assert response.result["llm_request_stat"]["content_mistakes_5m"] == 1
    assert response.result["turn_stat"]["total_count"] == 1


def test_complete_action_reports_independent_unavailable_blocks():
    """A missing tracker never hides the other process-owned statistics."""
    runtime = SimpleNamespace(
        token_stat=None,
        tool_stat=SimpleNamespace(get_tool_stat_info=lambda: {"total_calls": 2}),
    )
    agent = SimpleNamespace(runtime=runtime, llm_request_stat=None)
    response = AgentStatsHandler().handle(
        ControlRequest("partial-stats", "get_agent_stats"),
        ControlContext(ai_agent=agent),
    )
    assert response.result["token_stat"]["reason"] == "no_token_stat_tracker"
    assert response.result["tool_stat"]["state"] == "available"
    assert response.result["llm_request_stat"]["reason"] == "no_request_stat_tracker"
    assert response.result["turn_stat"]["reason"] == "no_turn_stat_binding"


def test_complete_action_is_discovered_and_rejects_payload():
    """The complete action is public and remains read-only."""
    registry = ControlHandlerRegistry()
    register_control_handlers(registry)
    assert "get_agent_stats" in registry.list_actions()
    response = AgentStatsHandler().handle(
        ControlRequest("bad-all-stats", "get_agent_stats", {"window": 1}),
        ControlContext(),
    )
    assert response.status == "error"
    assert response.error == "invalid_payload"
