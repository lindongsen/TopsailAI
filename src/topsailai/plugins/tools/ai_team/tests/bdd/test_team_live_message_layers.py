"""Message-layer acceptance tests driven by a scripted mock LLM.

These scenarios assert the two observable message layers of a team session: the
live agent messages and the persisted context history. They need a real CLI, a
real member launcher, and a real SQLite history, but the model itself is a
loopback fixture, so the assertions are deterministic and no provider is
contacted.
"""

from __future__ import annotations

import json
import re

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.support.message_layer_cli import MEMBER_MODEL, MessageLayerSession

scenarios("features/team_live_message_layers.feature")


def _agent_messages(output: str) -> list[dict]:
    """Decode the newest JSON report and verify its exact footer count."""
    report = output.rsplit("/agent.messages", 1)[-1]
    footer = re.search(r"TotalCount:\s*(\d+)", report)
    assert footer, "latest report has no TotalCount footer"
    payload = report[:footer.start()].rsplit("---", 1)[0].strip()
    messages = json.loads(payload)
    assert isinstance(messages, list)
    assert len(messages) == int(footer.group(1))
    return messages


def _history(output: str) -> list[tuple[str, str]]:
    """Parse only the latest history report with sequential numbered headers."""
    report = output.rsplit("Show history messages", 1)[-1]
    report = report.split(">>> Your Turn", 1)[0]
    headers = list(re.finditer(r"#(\d+) - Role: ([A-Z]+)[^\n]*\n=+\n", report))
    assert [int(h.group(1)) for h in headers] == list(range(1, len(headers) + 1))
    return [(h.group(2).lower(), report[h.end():headers[i + 1].start()
            if i + 1 < len(headers) else len(report)].strip())
            for i, h in enumerate(headers)]


def _text(message: dict) -> str:
    """Normalize report content for semantic marker assertions."""
    content = message.get("content", "")
    return content if isinstance(content, str) else json.dumps(content)


def _inspect(conversation: dict, command: str) -> str:
    """Execute a slash command and retain its latest report."""
    marker = "TotalCount" if command == "/agent.messages" else "Show history messages"
    output = conversation["cli"].send(command, expected=marker)
    conversation["last_output"] = output
    return output


def _direct(conversation: dict) -> None:
    """Complete and strictly inspect the direct baseline exchange."""
    submit_multiline(conversation, "I am doing a test, you just respond TEST-OK: test1")
    _inspect(conversation, "/agent.messages")
    agent_messages_direct(conversation)
    _inspect(conversation, "/ctx.history")
    history_direct(conversation)


@pytest.fixture(scope="session")
def message_layer_session_factory(tmp_path_factory):
    """Own every scenario's server and CLI, releasing each even on failure."""
    sessions: list[MessageLayerSession] = []

    def create() -> MessageLayerSession:
        """Start one isolated session under its own temporary directory."""
        run_dir = tmp_path_factory.mktemp("message-layer")
        session = MessageLayerSession(run_dir)
        sessions.append(session)
        session.start()
        return session

    try:
        yield create
    finally:
        for session in sessions:
            session.stop()


@given("an isolated team_test session using the scripted mock LLM",
       target_fixture="live_conversation")
def live_conversation_fixture(message_layer_session_factory):
    """Provide one scenario-owned session backed by the mock LLM."""
    session = message_layer_session_factory()
    return {"cli": session.cli, "session": session}


@given("I have completed and inspected the direct answer exchange")
def complete_direct_exchange(live_conversation):
    """Prepare the direct exchange in this scenario's fresh session."""
    _direct(live_conversation)


@given("I have completed and inspected the first delegated exchange")
def complete_first_delegation(live_conversation):
    """Prepare and verify both layers before measuring second-delegation growth."""
    _direct(live_conversation)
    submit_multiline(live_conversation, "call subagent to response TEST-OK: test2")
    member_executed(live_conversation, "TEST-OK: test2")
    _inspect(live_conversation, "/agent.messages")
    delegation_agent_messages(live_conversation)
    _inspect(live_conversation, "/ctx.history")
    delegation_history(live_conversation)
    live_conversation["history_before"] = len(_history(live_conversation["last_output"]))


@when(parsers.parse('I submit "{message}" and terminate with EOF'))
def submit_multiline(live_conversation, message):
    """Submit a business turn and wait for completion rather than input echo."""
    live_conversation["last_output"] = live_conversation["cli"].send(
        message, multiline=True,
    )


@when(parsers.parse('I run "{command}"'))
def run_command(live_conversation, command):
    """Run the requested inspection against the actual CLI."""
    _inspect(live_conversation, command)


@then(parsers.parse('the manager replies "{expected}"'))
def manager_reply(live_conversation, expected):
    """Verify an assistant message rather than the echoed input."""
    messages = _agent_messages(_inspect(live_conversation, "/agent.messages"))
    assert messages[-1]["role"] == "assistant"
    assert expected in _text(messages[-1])


@then("the live agent messages contain the Human Context observation, the task, and the final answer")
def agent_messages_direct(live_conversation):
    """Require the startup observation and one ordered direct exchange."""
    messages = _agent_messages(live_conversation["last_output"])
    business = [m for m in messages if m.get("role") != "system"]
    assert [m["role"] for m in business] == ["user", "user", "assistant"]
    assert "Human Context" in _text(business[0])
    assert "TEST-OK: test1" in _text(business[1])
    assert "TEST-OK: test1" in _text(business[2])


@then("the session history contains the observation, the task, and the final answer in order")
def history_direct(live_conversation):
    """Assert the exact persisted direct-turn count and ordered contents."""
    history = _history(live_conversation["last_output"])
    assert [role for role, _ in history] == ["user", "user", "assistant"]
    assert "Human Context" in history[0][1]
    assert all("TEST-OK: test1" in text for _, text in history[1:])


@then(parsers.parse('the member ds-dev executes through its real launcher and replies "{expected}"'))
def member_executed(live_conversation, expected):
    """Require a ds-dev tool invocation, a real member request, and a reply."""
    messages = _agent_messages(_inspect(live_conversation, "/agent.messages"))
    calls = [c for m in messages for c in (m.get("tool_calls") or [])]
    assert any("call_agent" in str(c) and '"member_id":"ds-dev"' in str(c).replace(" ", "")
               for c in calls)
    assert any(item.get("model") == MEMBER_MODEL
               for item in live_conversation["session"].script.snapshot()), \
        "the member launcher never reached the mock LLM"
    results = [m for m in messages if m.get("role") == "tool"]
    assert any(expected in _text(m) for m in results)
    assert messages[-1]["role"] == "assistant" and expected in _text(messages[-1])


@then("the delegation action, tool call, and observation are visible in order")
def delegation_agent_messages(live_conversation):
    """Check declaration-before-result pairing and final response order."""
    messages = _agent_messages(live_conversation["last_output"])
    result_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    assert result_indices, "delegation has no tool observation"
    for i in result_indices:
        call_id = messages[i]["tool_call_id"]
        assert any((c.get("id") == call_id if isinstance(c, dict) else
                    f"id='{call_id}'" in c) for m in messages[:i]
                   for c in (m.get("tool_calls") or []))
    assert result_indices[-1] < len(messages) - 1
    assert messages[-1]["role"] == "assistant"
    assert "TEST-OK: test2" in _text(messages[-1])


@then("the manager task, member dispatch, member result, and manager final answer are visible in order")
def delegation_history(live_conversation):
    """Assert the exact four-message persisted delegation suffix."""
    history = _history(live_conversation["last_output"])
    assert len(history) == 7, f"expected observation plus 2 direct and 4 delegated messages: {history!r}"
    suffix = history[-4:]
    assert [r for r, _ in suffix] == ["user", "user", "assistant", "assistant"]
    assert all("TEST-OK: test2" in text for _, text in suffix)
    assert "ds-dev" in suffix[1][1]


@then(parsers.parse('the member ds-dev replies "{expected}"'))
def member_reply(live_conversation, expected):
    """Check actual second-delegation member execution and reply."""
    member_executed(live_conversation, expected)


@then('"/ctx.history" grows by exactly four messages')
def history_growth(live_conversation):
    """Query fresh history and compare with the inspected baseline."""
    after = len(_history(_inspect(live_conversation, "/ctx.history")))
    before = live_conversation["history_before"]
    assert after - before == 4, f"history grew by {after - before}, expected 4"
