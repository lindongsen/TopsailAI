"""Unique BDD steps for tool-call persistence and wire normalization."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import pytest
from pytest_bdd import given, parsers, then, when

from tests.bdd.tool_calls_mock_harness import (
    LEGACY_CALL_ID,
    LEGACY_REPR,
    RESULT_SENTINEL,
    ToolCallsScenario,
)


@pytest.fixture
def tc_norm_ctx(bdd_tmp_path, monkeypatch):
    """Yield one isolated scenario and enforce exact server-thread teardown."""
    context = ToolCallsScenario(bdd_tmp_path, monkeypatch)
    yield context
    context.close()


@given("a tool-calls normalization environment with a private mock LLM server")
def given_tc_norm_env(tc_norm_ctx):
    """Provide a private real-HTTP mock provider and temporary SQLite store."""
    assert tc_norm_ctx.server_owner.thread.is_alive()


@given(parsers.parse('the tool-calls normalization session "{session_id}" is seeded with a structured assistant tool call message and its tool result'))
def given_tc_norm_seed_structured(tc_norm_ctx, session_id: str):
    """Persist an SDK-like structured call and result through public APIs."""
    tc_norm_ctx.seed_structured(session_id)


@given(parsers.parse('the tool-calls normalization session "{session_id}" is seeded with legacy malformed repr tool calls and its tool result'))
def given_tc_norm_seed_legacy(tc_norm_ctx, session_id: str):
    """Persist a faithful pre-fix malformed call and result through public APIs."""
    tc_norm_ctx.seed_legacy(session_id)


@given(parsers.parse('the tool-calls normalization session "{session_id}" is seeded with tool result messages whose call ids are absent or blank'))
def given_tc_norm_seed_results_without_ids(tc_norm_ctx, session_id: str):
    """Persist invalid tool results whose owners cannot be identified."""
    tc_norm_ctx.seed_tool_results_without_ids(session_id)


@given(parsers.parse('the tool-calls normalization session "{session_id}" is seeded with one paired native tool result and two unowned tool results'))
def given_tc_norm_seed_paired_and_unowned(tc_norm_ctx, session_id: str):
    """Persist one valid native pair alongside two unowned tool results."""
    tc_norm_ctx.seed_paired_and_unowned_results(session_id)


@given(parsers.parse('the tool-calls normalization session "{session_id}" is seeded with ordinary non-native conversation messages'))
def given_tc_norm_seed_ordinary(tc_norm_ctx, session_id: str):
    """Persist tool-free traffic whose observation is a textual user message."""
    tc_norm_ctx.seed_ordinary_non_native(session_id)


@given("the non-native tool-calls mode skips both mode-gated earlier cleanup sites")
def given_tc_norm_earlier_sites_skipped(tc_norm_ctx):
    """Assert the gated producer helper and pre-chat hook are inert when disabled."""
    tc_norm_ctx.prove_earlier_sites_skipped_in_non_native_mode()


@given(parsers.parse('the tool-calls normalization replacement hook "{hook_name}" injects malformed tool calls'))
def given_tc_norm_replacement_hook(tc_norm_ctx, hook_name: str):
    """Install a configured replacement hook that records its own execution."""
    tc_norm_ctx.install_replacement_hook(hook_name)


@given(parsers.parse('the tool-calls normalization mock server replies with tool calls to "{tool_names}"'))
def given_tc_norm_server_tool_reply(tc_norm_ctx, tool_names: str):
    """Script one native assistant response containing one or more calls."""
    tc_norm_ctx.script_tool_calls(tool_names)


@given("the tool-calls normalization parallel tool calls mode is enabled")
def given_tc_norm_parallel_mode(tc_norm_ctx):
    """Enable the public parallel-tool configuration for this scenario only."""
    tc_norm_ctx.monkeypatch.setenv("TOPSAILAI_ENABLE_PARALLEL_TOOL_CALLS", "1")


@when(parsers.parse('the tool-calls normalization session "{session_id}" continues the conversation with "{message}"'))
def when_tc_norm_continue(tc_norm_ctx, caplog, session_id: str, message: str):
    """Drive a real provider request while capturing warning-level observations."""
    caplog.set_level(logging.WARNING)
    tc_norm_ctx.continue_conversation(session_id, message)


@when("the native tool-calls incident is produced by the framework, degraded during persistence, and replayed")
def when_tc_norm_reproduce_native_incident(tc_norm_ctx):
    """Drive native production, historical degradation, and native replay."""
    tc_norm_ctx.reproduce_native_incident()


@when("the tool-calls normalization Agent2LLM context is forced through real summarization before the conversation continues")
def when_tc_norm_summarize_and_continue(tc_norm_ctx):
    """Drive a real summary request followed by a rebuilt-context request."""
    tc_norm_ctx.summarize_and_continue("bdd_tc_summarize")


@then("the tool-calls normalization summarization and continuation requests are both observed")
def then_tc_norm_summary_and_continuation_observed(tc_norm_ctx):
    """Assert real summarization rebuilt context before the second request."""
    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    assert tc_norm_ctx.summary_answer
    assert tc_norm_ctx.summary_before_count == 3
    assert tc_norm_ctx.summary_after_count == 1
    assert tc_norm_ctx.summary_agent.messages[0]["content"] == tc_norm_ctx.summary_answer
    state = tc_norm_ctx.state()
    assert state["total_requests"] == 2, state
    assert len(state["request_bodies"]) == 2, state
    assert state["dropped_request_body_count"] == 0, state
    first_messages = state["request_bodies"][0]["body"]["messages"]
    second_messages = state["request_bodies"][1]["body"]["messages"]
    assert "Conversation Analyst and Summarization Specialist" in str(first_messages)
    assert any(
        message.get("content") == "continue after summarization"
        for message in first_messages
    )
    assert any(message.get("role") == "assistant" for message in second_messages)
    assert "continue with the rebuilt context" in str(second_messages)


@then("the native incident assistant call and tool result were produced by the framework")
def then_tc_norm_native_messages_were_framework_produced(tc_norm_ctx):
    """Prove S7 obtained its native pair from AgentRun rather than a seed."""
    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    assert tc_norm_ctx.native_framework_produced
    assert tc_norm_ctx.native_legacy_repr
    assert tc_norm_ctx.result


@then("the native incident requests all include native tool definitions")
def then_tc_norm_native_requests_include_tools(tc_norm_ctx):
    """Assert every provider request ran with explicit native tool schemas."""
    state = tc_norm_ctx.state()
    assert state["request_bodies"], state
    for record in state["request_bodies"]:
        tools = record["body"].get("tools")
        assert isinstance(tools, list) and tools, record
        assert any(tool.get("function", {}).get("name") == "safe_tool" for tool in tools)


@then(parsers.parse("the tool-calls normalization mock server received exactly {count:d} completion requests"))
def then_tc_norm_request_count(tc_norm_ctx, count: int):
    """Assert the provider-side request count, including tool-loop follow-ups."""
    state = tc_norm_ctx.state()
    assert state["total_requests"] == count, state
    assert len(state["request_bodies"]) == count, state


@then("the tool-calls normalization conversation completes without a bad request error")
def then_tc_norm_no_bad_request(tc_norm_ctx):
    """Assert that the real HTTP conversation returned without an exception."""
    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    assert tc_norm_ctx.result


@then("every tool calls array the tool-calls normalization mock server received is a JSON array of objects with id, type and function")
def then_tc_norm_tool_calls_object_shaped(tc_norm_ctx):
    """Assert every captured call is structured and runtime results are paired."""
    arrays = [
        message["tool_calls"]
        for message in tc_norm_ctx.received_messages()
        if "tool_calls" in message
    ]
    assert arrays, "no server-received tool_calls arrays"
    for tool_calls in arrays:
        assert isinstance(tool_calls, list) and tool_calls
        for tool_call in tool_calls:
            assert isinstance(tool_call, dict), tool_call
            assert isinstance(tool_call.get("id"), str) and tool_call["id"]
            assert tool_call.get("type") == "function"
            function = tool_call.get("function")
            assert isinstance(function, dict) and function.get("name")
            assert isinstance(function.get("arguments"), str)
    if tc_norm_ctx.scripted_tool_names:
        expected_ids = {
            f"call_bdd_runtime_{index}"
            for index in range(1, len(tc_norm_ctx.scripted_tool_names) + 1)
        }
        received_ids = {
            message.get("tool_call_id")
            for message in tc_norm_ctx.received_messages()
            if message.get("role") == "tool"
        }
        assert expected_ids <= received_ids, (expected_ids, received_ids)


@then("the tool-calls normalization mock server received no malformed tool calls value")
def then_tc_norm_no_malformed(tc_norm_ctx):
    """Prove malformed input existed or ran, yet did not cross the wire boundary."""
    if tc_norm_ctx.seeded_malformed:
        assert tc_norm_ctx.seeded_malformed
    if tc_norm_ctx.hook_marker is not None:
        injected = tc_norm_ctx.hook_marker.read_text(encoding="utf-8")
        assert injected == LEGACY_REPR
    for message in tc_norm_ctx.received_messages():
        tool_calls: Any = message.get("tool_calls")
        assert not isinstance(tool_calls, str), message
        if isinstance(tool_calls, list):
            assert not any(isinstance(item, str) for item in tool_calls), message
        assert LEGACY_REPR not in str(tool_calls)
        if tc_norm_ctx.native_legacy_repr:
            assert tc_norm_ctx.native_legacy_repr not in str(tool_calls)


@then("the tool-calls normalization mock server received no ownerless tool result message")
def then_tc_norm_no_ownerless_result(tc_norm_ctx):
    """Assert the result lost its malformed owner and was safely dropped."""
    assert tc_norm_ctx.seeded_malformed
    assert not any(
        message.get("role") == "tool"
        and message.get("tool_call_id") == LEGACY_CALL_ID
        for message in tc_norm_ctx.received_messages()
    )


@then("the tool-calls normalization mock server received no tool result message with an absent or blank call id")
def then_tc_norm_no_result_without_id(tc_norm_ctx):
    """Assert the final request boundary removed unidentifiable tool results."""
    tool_messages = [
        message
        for message in tc_norm_ctx.received_messages()
        if message.get("role") == "tool"
    ]
    assert not any(not message.get("tool_call_id") for message in tool_messages)


@then("the native incident mock server received no ownerless tool result message")
def then_tc_norm_native_no_ownerless_result(tc_norm_ctx):
    """Assert S7 never sends the degraded native result without its owner."""
    assert tc_norm_ctx.seeded_malformed
    assert tc_norm_ctx.native_legacy_repr
    assert tc_norm_ctx.native_call_id
    state = tc_norm_ctx.state()
    replay_messages = state["request_bodies"][-1]["body"]["messages"]
    assert not any(
        message.get("role") == "tool"
        and message.get("tool_call_id") == tc_norm_ctx.native_call_id
        for message in replay_messages
    )


@then("the non-native textual observation reaches the provider as a user message with its observation step")
def then_tc_norm_textual_observation_preserved(tc_norm_ctx):
    """Assert a textual ReAct observation is never mistaken for a tool result."""
    from tests.bdd.tool_calls_mock_harness import OBSERVATION_TEXT

    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    observations = [
        message
        for message in tc_norm_ctx.received_messages()
        if message.get("content") == OBSERVATION_TEXT
    ]
    assert len(observations) == 1, observations
    assert observations[0].get("role") == "user", observations[0]
    assert observations[0].get("step_name") == "observation", observations[0]


@then("the tool-calls normalization logs contain the degradation warning with only index and type")
def then_tc_norm_warning_bounded(caplog):
    """Assert one bounded warning exposes only structural diagnostic fields."""
    warnings = [
        record.getMessage()
        for record in caplog.records
        if "strip malformed assistant tool_calls" in record.getMessage()
    ]
    assert len(warnings) == 1, warnings
    assert re.fullmatch(
        r"strip malformed assistant tool_calls: index=\d+ type=str",
        warnings[0],
    ), warnings[0]


@then("the non-native request boundary drops the unowned tool results and keeps the paired result")
def then_tc_norm_non_native_boundary_selective(tc_norm_ctx):
    """Assert the mode-independent boundary is selective rather than blanket-dropping."""
    from tests.bdd.tool_calls_mock_harness import (
        PAIRED_RESULT,
        UNOWNED_BLANK_ID_RESULT,
        UNOWNED_MISSING_ID_RESULT,
    )

    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    tool_contents = [
        message.get("content")
        for message in tc_norm_ctx.received_messages()
        if message.get("role") == "tool"
    ]
    assert PAIRED_RESULT in tool_contents, tool_contents
    assert UNOWNED_MISSING_ID_RESULT not in tool_contents, tool_contents
    assert UNOWNED_BLANK_ID_RESULT not in tool_contents, tool_contents


@then("the non-native wire request carries no tool calls array and no tool result message")
def then_tc_norm_non_native_wire_has_no_tool_data(tc_norm_ctx):
    """Assert the sanitizer neither injects nor leaves any tool construct."""
    messages = tc_norm_ctx.received_messages()
    assert messages, "no server-received messages"
    assert not any("tool_calls" in message for message in messages), messages
    assert not any(
        message.get("role") == "tool" for message in messages
    ), messages


@then("the non-native ordinary conversation reaches the provider unchanged and in order")
def then_tc_norm_non_native_ordinary_untouched(tc_norm_ctx):
    """Assert every seeded non-tool message survives the sanitizer byte-for-byte."""
    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    assert tc_norm_ctx.ordinary_expected
    body = tc_norm_ctx.state()["request_bodies"][-1]["body"]
    persisted = [
        (message.get("role"), message.get("content"))
        for message in body["messages"]
        if message.get("role") != "system"
        and message.get("content") not in (None, "", "continue the task")
    ]
    assert persisted == tc_norm_ctx.ordinary_expected, persisted


@then("the tool-calls normalization logs contain no tool arguments or tool result sentinel")
def then_tc_norm_no_sentinel_leak(caplog):
    """Assert neither harmless sentinel appears anywhere in captured logs."""
    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "ARGS-SENTINEL-XYZ" not in log_text
    assert RESULT_SENTINEL not in log_text


@given("the tool-calls normalization mock server replies with thought final answer and a native tool call")
def given_tc_norm_mixed_native_response(tc_norm_ctx):
    """Script the production incident shape through the real provider boundary."""
    tc_norm_ctx.script_mixed_tool_response()


@given("the tool-calls normalization mock server replies with action final answer and a native tool call")
def given_tc_norm_existing_native_action(tc_norm_ctx):
    """Script an existing action and premature final with one native call."""
    tc_norm_ctx.script_existing_action_with_native_call()


@given("the tool-calls normalization mock server replies with an action and no native tool call")
def given_tc_norm_existing_plain_action(tc_norm_ctx):
    """Script one action response without provider-native tool calls."""
    tc_norm_ctx.script_existing_action_without_native_call()


@given(parsers.parse('the tool-calls normalization session "{session_id}" is seeded with an unexecuted human decision call'))
def given_tc_norm_seed_dangling_human(tc_norm_ctx, session_id: str):
    """Persist a human decision call without creating its tool output."""
    tc_norm_ctx.seed_dangling_human_decision(session_id)


@when(parsers.parse('the tool-calls normalization session "{session_id}" continues with model "{model}"'))
def when_tc_norm_continue_with_model(tc_norm_ctx, session_id: str, model: str):
    """Continue dangling history after selecting a different provider model."""
    tc_norm_ctx.continue_with_model(session_id, "continue after model switch", model)


@when(parsers.parse('the tool-calls normalization session "{session_id}" is recovered and continues'))
def when_tc_norm_recover_session(tc_norm_ctx, session_id: str):
    """Reload persisted dangling history before issuing a real provider request."""
    tc_norm_ctx.recover_session(session_id, "continue after session recovery")


@then("the mixed native response executes its tool before the final answer can end the turn")
def then_tc_norm_mixed_response_executes_tool(tc_norm_ctx):
    """Prove the mixed response caused a follow-up request carrying its tool output."""
    state = tc_norm_ctx.state()
    assert len(state["request_bodies"]) == 2, state
    follow_up = state["request_bodies"][1]["body"]["messages"]
    assert any(message.get("tool_calls") for message in follow_up), follow_up
    assert any(
        message.get("role") == "tool"
        and message.get("tool_call_id") == "call_bdd_runtime_1"
        for message in follow_up
    ), follow_up


@then("the existing action is preserved once while its premature final becomes thought")
def then_tc_norm_existing_native_action_preserved(tc_norm_ctx):
    """Assert the parsed native response has one action and no final step."""
    response = tc_norm_ctx.first_parsed_response
    assert response is not None
    assert [item.get("step_name") for item in response].count("action") == 1, response
    assert not any(
        str(item.get("step_name", "")).startswith("final") for item in response
    ), response
    assert any(item.get("step_name") == "thought" for item in response), response


@then("the existing native action produces one paired tool result before completion")
def then_tc_norm_existing_native_action_paired(tc_norm_ctx):
    """Assert one native declaration and one matching output reach the follow-up."""
    follow_up = tc_norm_ctx.state()["request_bodies"][1]["body"]["messages"]
    declarations = [
        call
        for message in follow_up
        for call in message.get("tool_calls", [])
        if call.get("id") == "call_bdd_runtime_1"
    ]
    results = [
        message
        for message in follow_up
        if message.get("role") == "tool"
        and message.get("tool_call_id") == "call_bdd_runtime_1"
    ]
    assert len(declarations) == 1, follow_up
    assert len(results) == 1, follow_up


@then("the action response without a native tool call remains unchanged")
def then_tc_norm_plain_action_unchanged(tc_norm_ctx):
    """Assert the real provider action returns without mutation or duplication."""
    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    assert json.loads(tc_norm_ctx.result) == [
        {"step_name": "action", "raw_text": "plain action"}
    ]
    body = tc_norm_ctx.state()["request_bodies"][0]["body"]
    assert not any(message.get("tool_calls") for message in body["messages"])


@then("no native final conversion warning is emitted")
def then_tc_norm_no_native_final_warning(caplog):
    """Assert the no-native early return does not report a native conversion."""
    assert not any(
        "because native tool calls must execute first" in record.getMessage()
        for record in caplog.records
    )


@then("the dangling human decision reaches the provider as thought instead of a native tool call")
def then_tc_norm_dangling_human_is_thought(tc_norm_ctx):
    """Assert the call remains readable but cannot violate provider pairing."""
    assert tc_norm_ctx.dangling_call_id
    messages = tc_norm_ctx.state()["request_bodies"][-1]["body"]["messages"]
    matching = [
        message
        for message in messages
        if tc_norm_ctx.dangling_call_id in str(message.get("content"))
    ]
    assert len(matching) == 1, messages
    content = matching[0]["content"]
    assert "topsailai.thought" in content
    assert "human_tool-ask_decision" in content
    assert "tool_calls" not in matching[0]
    assert not any(
        tc_norm_ctx.dangling_call_id in str(message.get("tool_calls"))
        for message in messages
    ), messages


@then(parsers.parse('the selected tool-calls normalization model "{model}" reached the provider'))
def then_tc_norm_selected_model_received(tc_norm_ctx, model: str):
    """Assert the switched model name crossed the real HTTP request boundary."""
    body = tc_norm_ctx.state()["request_bodies"][-1]["body"]
    assert body["model"] == model, body


@when(parsers.parse('the tool-calls normalization session "{session_id}" finishes the turn through the finish tool with "{final_answer}"'))
def when_tc_norm_finish_tool(tc_norm_ctx, session_id: str, final_answer: str):
    """Drive one real native turn whose only call is the finish tool."""
    tc_norm_ctx.run_finish_task_turn(session_id, final_answer)


@then(parsers.parse('the tool-calls normalization turn returns the finish tool answer "{final_answer}"'))
def then_tc_norm_finish_answer(tc_norm_ctx, final_answer: str):
    """Assert the finish tool answer is returned unchanged to the caller."""
    assert tc_norm_ctx.error is None, repr(tc_norm_ctx.error)
    assert tc_norm_ctx.result == final_answer, repr(tc_norm_ctx.result)


@then("the tool-calls normalization turn ended without executing the finish tool as an ordinary action")
def then_tc_norm_finish_not_ordinary_action(tc_norm_ctx):
    """Assert the finish call short-circuited before ordinary tool execution."""
    messages = tc_norm_ctx.received_messages()
    assert not any(
        message.get("role") == "tool"
        and message.get("tool_call_id") == "call_bdd_runtime_1"
        for message in messages
    ), messages


@when(parsers.parse('the tool-calls normalization session "{session_id}" first returns direct answer "{direct_answer}" and then finishes through the finish tool with "{final_answer}"'))
def when_tc_norm_direct_final_then_finish(
    tc_norm_ctx, session_id: str, direct_answer: str, final_answer: str
):
    """Drive a bare final followed by one real native finish-tool call."""
    tc_norm_ctx.run_direct_final_then_finish_task(
        session_id, direct_answer, final_answer
    )


@then(parsers.parse('the second tool-calls normalization request keeps direct answer "{direct_answer}" as thought'))
def then_tc_norm_direct_final_is_thought(tc_norm_ctx, direct_answer: str):
    """Assert the rejected answer remains visible as thought at the HTTP boundary."""
    messages = tc_norm_ctx.state()["request_bodies"][1]["body"]["messages"]
    matching = [
        message
        for message in messages
        if direct_answer in str(message.get("content", ""))
    ]
    assert len(matching) == 1, messages
    assert '"step_name": "thought"' in matching[0]["content"], matching[0]
    assert '"step_name": "final_answer"' not in matching[0]["content"], matching[0]


@then("the second tool-calls normalization request tells the agent to call finish_task")
def then_tc_norm_requests_finish_tool(tc_norm_ctx):
    """Assert the corrective observation reached the provider over real HTTP."""
    messages = tc_norm_ctx.state()["request_bodies"][1]["body"]["messages"]
    corrections = [
        message
        for message in messages
        if "only way to end this turn" in str(message.get("content", ""))
        and "finish_task" in str(message.get("content", ""))
    ]
    assert len(corrections) == 1, messages


@then(parsers.parse('the finish tool answer "{final_answer}" appears once as the final Agent message'))
def then_tc_norm_finish_answer_is_one_final_message(tc_norm_ctx, final_answer: str):
    """Assert finish_task replaces its tool-call message without duplication."""
    messages = tc_norm_ctx.agent.messages
    matching = [
        message
        for message in messages
        if final_answer in str(message.get("content", ""))
    ]
    assert len(matching) == 1, messages
    final_message = matching[0]
    assert final_message.get("role") == "assistant", final_message
    assert not final_message.get("tool_calls"), final_message
    final_steps = [
        step
        for step in json.loads(final_message["content"])
        if step.get("step_name") == "final_answer"
    ]
    assert final_steps == [
        {"step_name": "final_answer", "raw_text": final_answer}
    ], final_message


@when(parsers.parse('the tool-calls normalization session "{session_id}" returns mixed finish content "{content_answer}" and tool answer "{tool_answer}"'))
def when_tc_norm_mixed_finish_with_tool_answer(
    tc_norm_ctx, session_id: str, content_answer: str, tool_answer: str
):
    """Drive mixed finish content with an explicit tool argument."""
    tc_norm_ctx.run_mixed_finish_response(session_id, tool_answer, content_answer)


@when(parsers.parse('the tool-calls normalization session "{session_id}" returns mixed finish content "{content_answer}" and no tool answer'))
def when_tc_norm_mixed_finish_without_tool_answer(
    tc_norm_ctx, session_id: str, content_answer: str
):
    """Drive mixed finish content with a parameterless finish tool call."""
    tc_norm_ctx.run_mixed_finish_response(session_id, None, content_answer)


@then(parsers.parse('the mixed finish message keeps thought "{thought_text}"'))
def then_tc_norm_mixed_finish_keeps_thought(tc_norm_ctx, thought_text: str):
    """Assert existing and demoted final text remains in the merged thought."""
    final_message = tc_norm_ctx.agent.messages[-1]
    steps = json.loads(final_message["content"])
    thoughts = [
        step.get("raw_text", "")
        for step in steps
        if step.get("step_name") == "thought"
    ]
    assert len(thoughts) == 1, final_message
    assert thought_text in thoughts[0], final_message


@when(parsers.parse('the tool-calls normalization session "{session_id}" returns mixed finish content "{content_answer}" longer than tool answer "{tool_answer}"'))
def when_tc_norm_mixed_finish_content_longer(
    tc_norm_ctx, session_id: str, content_answer: str, tool_answer: str
):
    """Drive a mixed finish where the content final is longer than the tool argument."""
    tc_norm_ctx.run_mixed_finish_response(session_id, tool_answer, content_answer)


@when(parsers.parse('the tool-calls normalization session "{session_id}" returns mixed finish content "{content_answer}" equal to tool answer "{tool_answer}"'))
def when_tc_norm_mixed_finish_equal_length(
    tc_norm_ctx, session_id: str, content_answer: str, tool_answer: str
):
    """Drive a mixed finish whose tool argument and content final have equal length.

    The default extra thought and extra final are cleared so the candidate set
    contains only the two equal-length texts; otherwise the default 17-character
    final would win and the tie would never be exercised.
    """
    tc_norm_ctx.run_mixed_finish_response(
        session_id,
        tool_answer,
        content_answer,
        thoughts=(),
        extra_finals=(),
    )


@when(parsers.parse('the tool-calls normalization session "{session_id}" returns an empty finish call and then finishes with "{final_answer}"'))
def when_tc_norm_empty_finish_then_valid(tc_norm_ctx, session_id: str, final_answer: str):
    """Drive an empty finish call followed by a valid one after the correction."""
    tc_norm_ctx.run_empty_finish_then_valid_finish(session_id, final_answer)


@then("the first mixed finish request did not complete the turn")
def then_tc_norm_empty_finish_not_completed(tc_norm_ctx):
    """Assert the empty finish call was rejected and a correction was injected.

    A parameterless finish call carries no usable answer, so it is not converted
    into a final step. It reaches ordinary tool execution, where the tool itself
    returns a correction message as the observation. The second request must
    therefore carry that correction and no final answer step.
    """
    bodies = tc_norm_ctx.state()["request_bodies"]
    assert len(bodies) >= 2, bodies
    second_messages = bodies[1]["body"]["messages"]
    assert not any(
        message.get("role") == "assistant"
        and '"step_name": "final_answer"' in str(message.get("content", ""))
        for message in second_messages
    ), second_messages
    assert any(
        "finish_task was not completed" in str(message.get("content", ""))
        for message in second_messages
    ), second_messages


@then(parsers.parse('the mixed finish message keeps exactly one thought containing "{thought_text}"'))
def then_tc_norm_mixed_finish_single_thought(tc_norm_ctx, thought_text: str):
    """Assert the merged thought is a single step that still carries the given text."""
    final_message = tc_norm_ctx.agent.messages[-1]
    steps = json.loads(final_message["content"])
    thoughts = [
        step.get("raw_text", "")
        for step in steps
        if step.get("step_name") == "thought"
    ]
    assert len(thoughts) == 1, final_message
    assert thought_text in thoughts[0], final_message
