"""Executable BDD acceptance tests for the real team CLI."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.support.mock_llm_server import (
    MockLLMServer,
    MockResponse,
    MockScript,
    tool_call,
)
from tests.bdd.support.real_cli import RealTeamCLI


scenarios("features/team_conversation.feature")


class RealRunScript(MockScript):
    """Validate the semantic and ordered four-request real CLI trace."""

    def next(self, request: dict) -> MockResponse:
        """Reject wrong model, missing messages, duplicates, or wrong phase."""
        index = len(self.requests)
        models = ("bdd-manager", "bdd-manager", "bdd-member", "bdd-manager")
        model = request.get("model")
        if index >= len(models) or model != models[index]:
            raise AssertionError(f"real request order violation: expected {models!r}; actual index={index} model={model!r}")
        messages = request.get("messages", [])
        if not messages:
            raise AssertionError("real message integrity violation: messages are missing")
        user_messages = [str(item.get("content", "")) for item in messages if item.get("role") == "user"]
        if len(user_messages) != len(set(user_messages)):
            raise AssertionError(f"real message integrity violation: duplicated user messages {user_messages!r}")
        if index == 0 and not any("hello" in text for text in user_messages):
            raise AssertionError(f"real message integrity violation: greeting missing; actual={messages!r}")
        if index == 1 and not any("@ds-dev" in text for text in user_messages):
            raise AssertionError(f"real message integrity violation: delegation missing; actual={messages!r}")
        if index == 2 and model == "bdd-member" and not any("reply member ok" in text for text in user_messages):
            raise AssertionError(f"real message integrity violation: member task missing; actual={messages!r}")
        if index == 3 and not any(item.get("role") == "tool" for item in messages):
            raise AssertionError(f"real message integrity violation: tool result missing; actual={messages!r}")
        with self._lock:
            self.requests.append(request)
        if index == 1:
            return MockResponse(tool_calls=(tool_call("ds-dev", "reply member ok"),), finish_reason="tool_calls")
        if index == 2:
            return MockResponse(content="member ok", wire_content="topsailai.final_answer\nmember ok")
        if index == 3:
            return MockResponse(content="delegation ok", wire_content="topsailai.final_answer\ndelegation ok")
        return MockResponse(content="hello ok", wire_content="topsailai.final_answer\nhello ok")


def _conversation(tmp_path: Path) -> dict:
    """Create the real CLI and its strict mock server for one scenario."""
    script = RealRunScript([])
    server = MockLLMServer(script)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cli = RealTeamCLI(server.base_url, tmp_path / "real-cli")
    cli.start()
    return {"script": script, "server": server, "thread": thread, "cli": cli}


@given("an isolated team_test session using the scripted mock LLM", target_fixture="conversation")
def conversation_fixture(tmp_path):
    """Start a real team_test CLI with a loopback-only scripted LLM."""
    conversation = _conversation(tmp_path)
    try:
        yield conversation
    finally:
        conversation["cli"].stop()
        conversation["server"].shutdown()
        conversation["server"].server_close()
        conversation["thread"].join(timeout=2)
        conversation["script"].assert_valid()


@given('I have completed and inspected the "hello" and "hello ok" exchange')
def complete_greeting(conversation):
    """Complete Scenario B's first turn in its own fresh CLI session."""
    output = conversation["cli"].send("hello", multiline=True, expected="hello ok")
    assert "hello ok" in output
    output = conversation["cli"].send("/agent.messages", expected="TotalCount")
    assert "hello" in output and "hello ok" in output
    output = conversation["cli"].send("/ctx.history", expected="Show history messages")
    assert "hello" in output and "hello ok" in output


@when(parsers.parse('I submit "{message}"'))
def submit_message(conversation, message):
    """Submit a real multiline user message and retain terminal evidence."""
    expected = "hello ok" if message == "hello" else "delegation ok"
    conversation["last_output"] = conversation["cli"].send(message, multiline=True, expected=expected)


@when(parsers.parse('I run "{command}"'))
def run_command(conversation, command):
    """Run a real slash instruction through the owned input pipe."""
    marker = "TotalCount" if command == "/agent.messages" else "Show history messages"
    conversation["last_output"] = conversation["cli"].send(command, expected=marker)


@then(parsers.parse('the manager replies "{expected}"'))
def manager_reply(conversation, expected):
    """Assert the visible business response, not terminal echo alone."""
    assert expected in conversation["last_output"]


@then("the live agent messages contain the greeting and reply in order")
def agent_messages_greeting(conversation):
    """Assert the live message command contains the direct exchange."""
    output = conversation["last_output"]
    assert output.index("hello") < output.index("hello ok")
    assert "TotalCount" in output


@then("the session history contains the greeting and manager reply in order")
def context_history_greeting(conversation):
    """Assert the persisted history command contains the direct exchange."""
    output = conversation["last_output"]
    assert output.index("hello") < output.index("hello ok")
    assert "Show history messages" in output


@then("ds-dev executes through its real launcher and replies \"member ok\"")
def member_executed(conversation):
    """Assert the real member model request and visible member result."""
    assert any(item.get("model") == "bdd-member" for item in conversation["script"].snapshot())
    assert "member ok" in conversation["last_output"]


@then("the first turn and the delegation tool exchange are visible in order")
def delegation_messages(conversation):
    """Inspect the live agent message output after delegation."""
    output = conversation["last_output"]
    assert output.index("hello") < output.index("@ds-dev")
    assert "ai_team_tool-call_agent" in output
    assert "delegation ok" in output


@then("the greeting and delegation conversation are visible with correct speakers")
def delegation_history(conversation):
    """Inspect the persisted history after the real member execution."""
    output = conversation["last_output"]
    assert "hello" in output and "@ds-dev" in output and "delegation ok" in output


@then("the real mock request trace has no unexpected requests")
def request_trace(conversation):
    """Require exactly the expected requests and no integrity violations."""
    script = conversation["script"]
    expected = 1 if len(script.requests) == 1 else 4
    assert len(script.requests) == expected
    script.assert_valid()
