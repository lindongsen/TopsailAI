"""Unit coverage for the deterministic BDD transport fixture."""

import json
import urllib.request

import pytest

from tests.bdd.support.mock_llm_server import (
    MessageExpectation,
    MockResponse,
    MockScript,
    RequestExpectation,
    start_mock_server,
    tool_call,
)


def test_mock_server_returns_scripted_response_and_captures_request():
    """The fixture exposes an OpenAI-compatible response and request trace."""
    script = MockScript([
        MockResponse(content="hello ok", wire_content="topsailai.final_answer\nhello ok")
    ], expectations=[RequestExpectation((MessageExpectation("user", "hello"),), "hello")])
    server, thread = start_mock_server(script)
    try:
        request = urllib.request.Request(
            f"{server.base_url}/chat/completions",
            data=json.dumps({"model": "bdd-manager", "messages": [{"role": "user", "content": "hello"}]}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request) as response:
            payload = json.load(response)
        assert payload["choices"][0]["message"]["content"] == "topsailai.final_answer\nhello ok"
        assert script.snapshot()[0]["model"] == "bdd-manager"
        script.assert_valid()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


def test_mock_server_tool_call_is_openai_native():
    """Delegation scripts retain the native function-call envelope."""
    call = tool_call("ds-dev", "reply member ok")
    assert json.loads(call["function"]["arguments"]) == {"member_id": "ds-dev", "task": "reply member ok"}
    assert call["type"] == "function"


def test_mock_script_rejects_requests_after_bound():
    """Unexpected requests fail rather than silently falling back."""
    script = MockScript([], max_requests=1)
    with pytest.raises(AssertionError, match="unexpected mock request"):
        script.next({"messages": []})


def test_mock_script_rejects_duplicate_message_with_exact_diagnostic():
    """A duplicated message is reported as an integrity violation."""
    script = MockScript(
        [MockResponse(content="ok")],
        expectations=[RequestExpectation((MessageExpectation("user", "hello"),), "duplicate")],
    )
    with pytest.raises(AssertionError, match="expected sequence.*actual sequence.*duplication or data loss"):
        script.next({"messages": [
            {"role": "user", "content": "hello"},
            {"role": "user", "content": "hello"},
        ]})
    assert script.violations


def test_mock_script_rejects_missing_or_reordered_message():
    """Missing and out-of-order messages cannot pass a scenario."""
    script = MockScript(
        [MockResponse(content="ok")],
        expectations=[RequestExpectation((
            MessageExpectation("user", "hello"),
            MessageExpectation("assistant", "hello ok"),
        ), "ordered")],
    )
    with pytest.raises(AssertionError, match="expected sequence.*actual sequence"):
        script.next({"messages": [{"role": "assistant", "content": "hello ok"}]})
    assert "ordering or content mismatch" in script.violations[0] or "duplication or data loss" in script.violations[0]


def test_mock_script_rejects_equal_length_reordered_messages():
    """An equal-length permutation is rejected as an ordering violation."""
    script = MockScript(
        [MockResponse(content="ok")],
        expectations=[RequestExpectation((
            MessageExpectation("user", "hello"),
            MessageExpectation("assistant", "hello ok"),
        ), "equal-length-order")],
    )
    with pytest.raises(AssertionError, match="ordering or content mismatch"):
        script.next({"messages": [
            {"role": "assistant", "content": "hello ok"},
            {"role": "user", "content": "hello"},
        ]})
    assert "expected sequence" in script.violations[0]
    assert "actual sequence" in script.violations[0]
