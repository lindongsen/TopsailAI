"""Acceptance steps that assert on the real on-disk events file.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-11-13
Purpose: Verify the production file backend records every real event source
"""

import json

import pytest
from pytest_bdd import given, parsers, then, when

from tests.bdd.event_source_file_extended_harness import ExtendedEventSourceHarness
from tests.bdd.event_source_file_harness import EventSourceFileHarness


@pytest.fixture
def events_file_state(bdd_tmp_path, monkeypatch):
    """Own one harness, its events file, and its mock provider."""
    harness = EventSourceFileHarness(monkeypatch, bdd_tmp_path)
    try:
        yield harness
    finally:
        harness.close()


@given("an events file owned by this scenario", target_fixture="events_file_state")
def events_file_owned(events_file_state):
    """Use the default enabled harness."""
    return events_file_state


@given(
    "an events file owned by this scenario with events disabled",
    target_fixture="events_file_state",
)
def events_file_disabled(bdd_tmp_path, monkeypatch):
    """Use a harness whose event recording is switched off."""
    harness = EventSourceFileHarness(monkeypatch, bdd_tmp_path, enabled=False)
    try:
        yield harness
    finally:
        harness.close()


@when("a real LLM request completes successfully")
def real_llm_request(events_file_state):
    """Drive the real OpenAI-compatible client against the mock provider."""
    events_file_state.send_llm_request()


@when(parsers.parse('a real LLM request is stopped by "{exception_type}"'))
def real_llm_request_interrupted(events_file_state, exception_type):
    """Drive the real chat lifecycle until its interrupt checkpoint raises."""
    events_file_state.interrupt_llm_request(exception_type)


@when("a real tool call executes successfully")
def real_tool_call(events_file_state):
    """Drive the real decorated tool entry point."""
    events_file_state.execute_tool()


@when("a real approval request is approved by the human")
def real_approval(events_file_state):
    """Drive the real approval ASK branch and approve it from another thread."""
    events_file_state.approve_tool()


@then(parsers.parse('the events file holds exactly one "{event_type}" record'))
def exactly_one_record(events_file_state, event_type):
    """Assert the file holds exactly one record of the requested type."""
    records = events_file_state.of_type(event_type)
    assert len(records) == 1, [
        (record["event_type"], record["payload"]) for record in events_file_state.events()
    ]


@then(parsers.parse('the events file holds exactly two "{event_type}" records'))
def exactly_two_records(events_file_state, event_type):
    """Assert the file holds exactly two records of the requested type."""
    records = events_file_state.of_type(event_type)
    assert len(records) == 2, [
        (record["event_type"], record["payload"]) for record in events_file_state.events()
    ]


@then(parsers.parse('the events file holds exactly four "{event_type}" records'))
def exactly_four_records(events_file_state, event_type):
    """Assert the file holds exactly four records of the requested type."""
    records = events_file_state.of_type(event_type)
    assert len(records) == 4, [
        (record["event_type"], record["payload"]) for record in events_file_state.events()
    ]


@then("both LLM request records share one operation id")
def llm_operation_ids_match(events_file_state):
    """Assert the start and end records belong to the same logical request."""
    start = events_file_state.of_type("llm.request.start")[0]["payload"]
    end = events_file_state.of_type("llm.request.end")[0]["payload"]
    assert start["operation_id"] == end["operation_id"]
    assert start["operation_id"]


@then(parsers.parse('the LLM request end record reports outcome "{outcome}"'))
def llm_end_outcome(events_file_state, outcome):
    """Assert the terminal outcome category written to disk."""
    end = events_file_state.of_type("llm.request.end")[0]["payload"]
    assert end["outcome"] == outcome, end


@then(parsers.parse('the LLM request end record reports error category "{category}"'))
def llm_end_error_category(events_file_state, category):
    """Assert the terminal record names the exception that ended the request."""
    end = events_file_state.of_type("llm.request.end")[0]["payload"]
    assert end["error_category"] == category, end


@then("the LLM request end record reports zero attempts")
def llm_end_zero_attempts(events_file_state):
    """Assert no provider request was sent before the interrupt fired."""
    end = events_file_state.of_type("llm.request.end")[0]["payload"]
    assert end["attempt_count"] == 0, end


@then("the tool call end record reports success")
def tool_call_success(events_file_state):
    """Assert the tool result was recorded as a success."""
    end = events_file_state.of_type("tool_call.end")[0]["payload"]
    assert end["success"] is True, end
    assert end["tool_name"] == "bdd_tool", end


@then("both approval records share one instance id")
def approval_instance_ids_match(events_file_state):
    """Assert the request and decision records can be paired."""
    request = events_file_state.of_type("tool_approval.request")[0]["payload"]
    decision = events_file_state.of_type("tool_approval.decision")[0]["payload"]
    assert request["instance_id"] == decision["instance_id"]
    assert request["instance_id"] == events_file_state.approval_instance_id


@then(parsers.parse('the approval decision record reports status "{status}"'))
def approval_decision_status(events_file_state, status):
    """Assert the recorded decision is the human's real answer."""
    decision = events_file_state.of_type("tool_approval.decision")[0]["payload"]
    assert decision["status"] == status, decision


@when("a real approval request is denied by the human")
def real_approval_denied(events_file_state):
    """Drive the real approval ASK branch and deny it from another thread."""
    events_file_state.deny_tool()


@then("the denied call record reports the refused tool arguments")
def denied_record_reports_arguments(events_file_state):
    """Assert the refused arguments survive in the events file.

    A denied call never reaches ``record_tool_call_events``, so this record is
    the only durable place the arguments can appear.
    """
    denied = events_file_state.of_type("tool_call.denied")[0]["payload"]
    assert denied["args"] == {"path": events_file_state.tool_argument}, denied
    assert denied["tool_name"] == "bdd_danger_tool", denied


@then("the denied call record joins the approval records by instance id")
def denied_record_joins_approval(events_file_state):
    """Assert one instance id links the refusal to its request and decision."""
    denied = events_file_state.of_type("tool_call.denied")[0]["payload"]
    request = events_file_state.of_type("tool_approval.request")[0]["payload"]
    decision = events_file_state.of_type("tool_approval.decision")[0]["payload"]
    assert denied["instance_id"] == request["instance_id"] == decision["instance_id"]
    assert denied["instance_id"] == events_file_state.approval_instance_id


@then("the denied call record carries no call id")
def denied_record_has_no_call_id(events_file_state):
    """Assert the refusal carries no call_id.

    A refused call produces neither ``tool_call.start`` nor ``tool_call.end``,
    so a generated identifier would pair with nothing.
    """
    denied = events_file_state.of_type("tool_call.denied")[0]["payload"]
    assert "call_id" not in denied, denied


@then(parsers.parse('the denied call record attributes the refusal to "{decision_by}"'))
def denied_record_decision_by(events_file_state, decision_by):
    """Assert the record names who refused the call."""
    denied = events_file_state.of_type("tool_call.denied")[0]["payload"]
    assert denied["decision_by"] == decision_by, denied


@then("the denied call wrote no tool call start or end record")
def denied_call_wrote_no_start_or_end(events_file_state):
    """Assert a refused call never produces the executed-call records."""
    assert events_file_state.of_type("tool_call.start") == []
    assert events_file_state.of_type("tool_call.end") == []


@then("no LLM request record contains the prompt text")
def llm_records_exclude_prompt(events_file_state):
    """Assert prompt text never reaches the operational event file."""
    records = [
        record
        for record in events_file_state.events()
        if record["event_type"].startswith("llm.request.")
    ]
    assert records
    for record in records:
        assert events_file_state.prompt_text not in json.dumps(record, ensure_ascii=False)


@then("no approval record contains the tool argument")
def approval_records_exclude_arguments(events_file_state):
    """Assert tool arguments never reach the approval event records."""
    records = [
        record
        for record in events_file_state.events()
        if record["event_type"].startswith("tool_approval.")
    ]
    assert records
    for record in records:
        assert events_file_state.tool_argument not in json.dumps(record, ensure_ascii=False)


@then("no events file was written")
def no_events_file(events_file_state):
    """Assert a disabled collector writes nothing to disk."""
    events_file_state.flush()
    assert not events_file_state.events_path.exists()


@given(
    "an events file owned by this scenario with raw response events enabled",
    target_fixture="events_file_state",
)
def events_file_raw_enabled(bdd_tmp_path, monkeypatch):
    """Use a harness that records raw LLM response events."""
    harness = ExtendedEventSourceHarness(
        monkeypatch, bdd_tmp_path, response_events_enabled=True
    )
    try:
        yield harness
    finally:
        harness.close()


@given(
    "an events file owned by this scenario with raw response events enabled and streaming",
    target_fixture="events_file_state",
)
def events_file_raw_enabled_streaming(bdd_tmp_path, monkeypatch):
    """Use a harness that records a streaming raw LLM response event.

    The raw provider object is requested explicitly so the scenario proves the
    streaming payload shape, not the switch default. The mock provider needs
    chunks to answer a streaming request, so the reply is supplied as one chunk.
    """
    harness = ExtendedEventSourceHarness(
        monkeypatch,
        bdd_tmp_path,
        response_events_enabled=True,
        include_raw=True,
        stream_chunks=("bdd reply",),
    )
    try:
        yield harness
    finally:
        harness.close()


@given(
    "an events file owned by this scenario with raw response events enabled and the raw object requested",
    target_fixture="events_file_state",
)
def events_file_raw_enabled_non_streaming(bdd_tmp_path, monkeypatch):
    """Use a harness that records a non-streaming raw LLM response event.

    This is the control for the streaming scenario: the same switch is on, so
    the only difference is the transport, which is what decides whether the raw
    provider object is recorded.
    """
    harness = ExtendedEventSourceHarness(
        monkeypatch,
        bdd_tmp_path,
        response_events_enabled=True,
        include_raw=True,
    )
    try:
        yield harness
    finally:
        harness.close()


@given(
    "an events file owned by this scenario with a repeated tool-call warning rule",
    target_fixture="events_file_state",
)
def events_file_tool_warning(bdd_tmp_path, monkeypatch):
    """Use a harness with one rule that warns after the first repeat."""
    rules = json.dumps(
        [
            {
                "tool_call": "bdd_tool",
                "max_calls": 1,
                "window_seconds": 60,
                "warning": "repeated {tool_call} count={count}",
            }
        ]
    )
    harness = ExtendedEventSourceHarness(
        monkeypatch, bdd_tmp_path, tool_warning_rules=rules
    )
    try:
        yield harness
    finally:
        harness.close()


@given(
    "an events file owned by this scenario with thought line-pattern detection enabled",
    target_fixture="events_file_state",
)
def events_file_thought_pattern(bdd_tmp_path, monkeypatch):
    """Use a harness with one enabled thought line-pattern rule."""
    rules = json.dumps(
        [
            {
                "pattern": "TODO",
                "line_ratio": 0.5,
                "min_lines": 2,
                "warning": "abnormal thought lines",
            }
        ]
    )
    harness = ExtendedEventSourceHarness(
        monkeypatch,
        bdd_tmp_path,
        thought_pattern_enabled=True,
        thought_pattern_rules=rules,
    )
    try:
        yield harness
    finally:
        harness.close()


@when("the same real tool call executes twice")
def real_tool_call_twice(events_file_state):
    """Drive the real decorated tool entry point twice under one agent."""
    events_file_state.execute_tool_repeatedly(2)


@when("a real thought evaluation matches the configured pattern")
def real_thought_evaluation(events_file_state):
    """Drive the real thought line-pattern evaluation."""
    events_file_state.evaluate_thought("TODO one\nTODO two\nTODO three")


@then("the raw response record reports the reply content")
def raw_response_content(events_file_state):
    """Assert the recorded response carries the provider reply text."""
    record = events_file_state.of_type("llm.response.raw")[0]["payload"]
    assert record["content"] == "bdd reply", record
    assert record["model"] == "bdd-event-model", record


@then("the raw response record omits the raw provider object")
def raw_response_omits_raw(events_file_state):
    """Assert the raw provider object is excluded when the switch is off."""
    record = events_file_state.of_type("llm.response.raw")[0]["payload"]
    assert "raw_response" not in record, record


@then("the streaming raw response record reports the reply content")
def streaming_raw_response_content(events_file_state):
    """Assert the streaming record still carries the reply text and tool calls.

    The streaming payload must keep every field that is not the duplicated raw
    object, so this pins the surviving content rather than only the omission.
    """
    record = events_file_state.of_type("llm.response.raw")[0]["payload"]
    assert record["is_stream"] is True, record
    assert record["content"] == "bdd reply", record
    assert record["model"] == "bdd-event-model", record
    assert "tool_calls" in record, record


@then("the streaming raw response record omits the raw provider object")
def streaming_raw_response_omits_raw(events_file_state):
    """Assert a streaming record never duplicates its own sibling fields.

    The raw provider object is requested by the scenario, so its absence here
    is caused by the streaming transport and not by the switch being off.
    """
    record = events_file_state.of_type("llm.response.raw")[0]["payload"]
    assert "raw_response" not in record, record


@then("the non-streaming raw response record keeps the raw provider object")
def non_streaming_raw_response_keeps_raw(events_file_state):
    """Assert a non-streaming record still carries the provider object.

    Non-streaming responses hold id, choices and usage that no sibling field
    reproduces, so this is the control that proves the omission is scoped to
    streaming only.
    """
    record = events_file_state.of_type("llm.response.raw")[0]["payload"]
    assert record["is_stream"] is False, record
    assert "raw_response" in record, record
    assert record["raw_response"], record


@then("the tool call start record reports the tool arguments")
def tool_call_start_reports_args(events_file_state):
    """Assert the start record is the single owner of the tool arguments."""
    start = events_file_state.of_type("tool_call.start")[0]["payload"]
    assert start["args"] == {"path": events_file_state.tool_argument}, start


@then("the tool call end record omits the tool arguments")
def tool_call_end_omits_args(events_file_state):
    """Assert the end record does not repeat the arguments the start owns."""
    end = events_file_state.of_type("tool_call.end")[0]["payload"]
    assert "args" not in end, end


@then("both tool call records share one call id")
def tool_call_records_share_call_id(events_file_state):
    """Assert the start and end records of one call carry the same call id."""
    start = events_file_state.of_type("tool_call.start")[0]["payload"]
    end = events_file_state.of_type("tool_call.end")[0]["payload"]
    assert start["call_id"] == end["call_id"], (start, end)
    assert start["call_id"], start


@when("a real tool call executes another real tool call")
def real_nested_tool_call(events_file_state):
    """Drive a real tool call whose body invokes a second real tool call."""
    events_file_state.execute_nested_tool()


@then("every tool call end record pairs with its own start record")
def every_end_pairs_with_its_start(events_file_state):
    """Assert each end record finds the start record that owns its arguments.

    The records interleave for nested calls, so this pairing can only succeed
    through the call id and never through record position.
    """
    starts = {
        record["payload"]["call_id"]: record["payload"]
        for record in events_file_state.of_type("tool_call.start")
    }
    ends = events_file_state.of_type("tool_call.end")
    assert ends, "no tool call end record was written"
    for record in ends:
        payload = record["payload"]
        assert payload["call_id"] in starts, payload
        assert starts[payload["call_id"]]["tool_name"] == payload["tool_name"], payload


@then("the nested tool call records interleave so position cannot pair them")
def nested_records_interleave(events_file_state):
    """Assert the outer end record is not preceded by its own start record."""
    records = [
        record
        for record in events_file_state.events()
        if record["event_type"].startswith("tool_call.")
    ]
    order = [(record["event_type"], record["payload"]["tool_name"]) for record in records]
    assert order == [
        ("tool_call.start", "bdd_outer_tool"),
        ("tool_call.start", "bdd_inner_tool"),
        ("tool_call.end", "bdd_inner_tool"),
        ("tool_call.end", "bdd_outer_tool"),
    ], order
    outer_end = records[3]
    preceding = records[2]
    assert preceding["event_type"] == "tool_call.end", preceding
    assert preceding["payload"]["call_id"] != outer_end["payload"]["call_id"]


@then("the nested tool call start records carry their own arguments")
def nested_start_records_carry_own_args(events_file_state):
    """Assert each nested start record owns the arguments of its own call."""
    starts = {
        record["payload"]["tool_name"]: record["payload"]
        for record in events_file_state.of_type("tool_call.start")
    }
    assert starts["bdd_outer_tool"]["args"] == {"label": "L1"}, starts
    assert starts["bdd_inner_tool"]["args"] == {"depth": "L1"}, starts


@when("several real tool calls execute at the same time")
def real_concurrent_tool_calls(events_file_state):
    """Drive several real tool calls from separate threads at once."""
    events_file_state.execute_concurrent_tools(4)


@then("no tool call record pairs with a record from another call")
def no_cross_paired_tool_calls(events_file_state):
    """Assert concurrent calls keep their own arguments and results.

    Every thread shares one collector, so a positional or name-based pairing
    would confuse two calls that happen to run at the same moment.
    """
    starts = {
        record["payload"]["call_id"]: record["payload"]
        for record in events_file_state.of_type("tool_call.start")
    }
    ends = events_file_state.of_type("tool_call.end")
    assert len(starts) == events_file_state.concurrent_tool_count, starts
    assert len(ends) == events_file_state.concurrent_tool_count, ends
    for record in ends:
        payload = record["payload"]
        start = starts[payload["call_id"]]
        assert start["tool_name"] == payload["tool_name"], (start, payload)
        index = payload["tool_name"].rsplit("_", 1)[1]
        assert start["args"] == {
            "path": f"{events_file_state.tool_argument}-{index}"
        }, start


@then("the tool-call warning record reports the tool name and count")
def tool_warning_fields(events_file_state):
    """Assert the warning names the tool and the observed call count."""
    record = events_file_state.of_type("tool_call.warning")[0]["payload"]
    assert record["tool_call"] == "bdd_tool", record
    assert record["count"] == 2, record
    assert record["max_calls"] == 1, record


@then("the thought warning record reports the matched pattern")
def thought_warning_fields(events_file_state):
    """Assert the warning names the pattern that fired."""
    record = events_file_state.of_type("thought.line_pattern.warning")[0]["payload"]
    assert record["patterns"] == ["TODO"], record
    assert record["step_type"] == "thought", record
    assert record["hit_count"] == 1, record


@given(
    "an events file owned by this scenario with summary observation enabled",
    target_fixture="events_file_state",
)
def events_file_summary_enabled(bdd_tmp_path, monkeypatch):
    """Use a harness that can run a real summary cycle and record its hooks."""
    harness = ExtendedEventSourceHarness(
        monkeypatch,
        bdd_tmp_path,
        summary_events_enabled=True,
        stream_chunks=("bdd summary reply",),
    )
    try:
        yield harness
    finally:
        harness.close()


@given(
    "an events file owned by this scenario with summary observation enabled but events disabled",
    target_fixture="events_file_state",
)
def events_file_summary_enabled_events_disabled(bdd_tmp_path, monkeypatch):
    """Use the summary harness with event recording switched off."""
    harness = ExtendedEventSourceHarness(
        monkeypatch,
        bdd_tmp_path,
        enabled=False,
        summary_events_enabled=True,
        stream_chunks=("bdd summary reply",),
    )
    try:
        yield harness
    finally:
        harness.close()


@when("a real summary cycle completes")
def real_summary_cycle(events_file_state):
    """Drive one real User2Agent summary through the real Hook Points."""
    events_file_state.run_summary()


@then("the summary observation records report the before and success outcomes")
def summary_observation_outcomes(events_file_state):
    """Assert the two checkpoints report the generation and application outcomes."""
    records = events_file_state.of_type("summary.hook.observed")
    outcomes = [record["payload"]["outcome"] for record in records]
    assert outcomes == ["before", "success"], outcomes
    points = [record["payload"]["point_name"] for record in records]
    assert points == [
        "hook__context__before__summary_generate_user2agent",
        "hook__context__after__summary_apply_user2agent",
    ], points


@then("the summary observation records share one operation id")
def summary_observation_operation_id(events_file_state):
    """Assert both checkpoints belong to the same summary operation."""
    records = events_file_state.of_type("summary.hook.observed")
    operation_ids = {record["payload"]["operation_id"] for record in records}
    assert len(operation_ids) == 1, operation_ids


@then("the summary observation records come from the summary observer")
def summary_observation_source(events_file_state):
    """Assert the bundled summary observer produced the records."""
    records = events_file_state.of_type("summary.hook.observed")
    sources = {record.get("source") for record in records}
    assert sources == {"hooks.summary_events_observer"}, sources


@then("the summary observation payload carries only metadata")
def summary_observation_metadata_only(events_file_state):
    """Assert the payload is bounded metadata and never carries prompt text."""
    records = events_file_state.of_type("summary.hook.observed")
    for record in records:
        payload = record["payload"]
        assert set(payload) == {
            "schema_version",
            "operation_id",
            "point_name",
            "outcome",
        }, payload
        text = json.dumps(payload)
        assert "bdd summary context" not in text, text
        assert "bdd latest user request" not in text, text
