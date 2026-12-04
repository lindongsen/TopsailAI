"""BDD steps for auto-continue on a pending injected message. Author: DawsonLin.

Every scenario drives the real ``AgentChat`` turn loop, the real ``AgentRun``
ReAct agent, the real file-backed Agent2LLM message source, and a real
OpenAI-compatible provider over HTTP/SSE. Only the collaborators outside the
behavior under test are replaced: the runtime input channel, the session
metadata store, the session lock, and the terminal title.

The injected payload is written *during* the first turn, because the first turn
consumes the inject file at its start. A payload written before the run would be
injected into turn 1 and leave nothing pending at the post-turn check, which is
the exact distinction these scenarios must observe.

The input channel records *which turn* was running when it was read, because
"input was read" alone cannot distinguish the two outcomes that matter: a
session that continued on its own and then waited after the second turn, versus
a session that waited immediately after the first turn.

The assertions read the request bodies the client actually sent, so a scenario
cannot pass while the wire payload is wrong.
"""

import json
import threading
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest
from pytest_bdd import given, then, when

from tests.mock.llm_mock_server import MockServerConfig, create_server
from topsailai.ai_base.agent2llm_message_source import set_agent2llm_message_source
from topsailai.ai_base.agent_base import AgentRun
from topsailai.workspace.agent.agent_shell_base import AgentChat
from topsailai.workspace.agent.runtime_message_sources.file import (
    FileAgent2LLMMessageSource,
    write_message,
)

AUTO_CONTINUE_FLAG = "TOPSAILAI_AUTO_CONTINUE_ON_INJECT_MESSAGE"
INJECTED_SENTINEL = "BTW-SENTINEL-XYZ"
FIRST_REQUEST = "first request"


@pytest.fixture
def auto_continue_ctx(monkeypatch, tmp_path):
    """Own one loopback provider, one real agent, and one inject file."""
    reply = json.dumps([{"step_name": "final_answer", "raw_text": "TURN-ANSWER"}])
    server = create_server(
        MockServerConfig(
            port=0,
            reply=reply,
            stream_chunks=(reply,),
            request_body_capacity=8,
        )
    )
    thread = threading.Thread(
        target=server.serve_forever,
        name="bdd-auto-continue-server",
        daemon=True,
    )
    thread.start()

    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    values = {
        "OPENAI_API_BASE": base_url,
        "OPENAI_BASE_URL": base_url,
        "OPENAI_API_KEY": "mock-auto-continue",
        "OPENAI_MODEL": "topsailai-auto-continue",
        "TOPSAILAI_MODEL_SETTINGS": "",
        "TOPSAILAI_INTERACTIVE_MODE": "1",
        "LLM_RESPONSE_STREAM": "0",
        "TOPSAILAI_USE_TOOL_CALLS": "0",
        "TOPSAILAI_USE_TOOL_CALLS_MODEL_PREFIXES": "",
        "TOPSAILAI_LLM_RESPONSE_EVENTS_ENABLED": "0",
        "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT": "0",
        "TOPSAILAI_NEED_SYMBOL_FOR_ANSWER": "0",
        "TOPSAILAI_ENABLE_SESSION_LOCK": "0",
        "TOPSAILAI_PRINT_TOOL_STAT": "0",
        "DEBUG": "0",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)

    inject_path = str(tmp_path / "inject.jsonl")
    source = FileAgent2LLMMessageSource(inject_path)
    set_agent2llm_message_source(source)

    agent = AgentRun(
        system_prompt="You are the auto-continue acceptance agent.",
        tools={},
        agent_name="BDDAutoContinue",
    )
    agent.agent_type = "react"

    ctx_runtime_data = MagicMock()
    ctx_runtime_data.session_id = "bdd-auto-continue-session"
    ctx_runtime_data.session_data = None
    ctx_runtime_data.messages = []
    ctx_rt_aiagent = MagicMock()
    ctx_rt_aiagent.ai_agent = agent
    ctx_rt_aiagent.ctx_runtime_data = ctx_runtime_data

    with (
        patch("topsailai.workspace.agent.hooks.base.init.get_hooks", return_value=[]),
        patch("topsailai.workspace.agent.agent_chat_base.set_ai_agent"),
    ):
        chat = AgentChat(
            hook_instruction=MagicMock(),
            ctx_rt_aiagent=ctx_rt_aiagent,
            ctx_rt_instruction=MagicMock(),
        )
    chat._start_control_server = MagicMock()
    chat._stop_control_server = MagicMock()
    chat.call_hooks_pre_run = MagicMock()
    chat.call_hooks_post_fail_run = MagicMock()
    chat.call_hooks_post_succ_run = MagicMock()
    chat.call_hook_for_final_answer = MagicMock()
    chat.hook_for_answer = MagicMock()
    chat.hook_build_answer = MagicMock(side_effect=lambda answer, **_: answer)

    state = {
        "server": server,
        "agent": agent,
        "chat": chat,
        "inject_path": inject_path,
        "times": 0,
        "inject_during_first_turn": False,
        "result": None,
        "turn_count": 0,
        "input_reads": [],
    }
    try:
        yield state
    finally:
        set_agent2llm_message_source(None)
        try:
            agent.close()
        except Exception:
            pass
        server.shutdown()
        try:
            server.stop_handlers(timeout=5)
        finally:
            server.server_close()
            thread.join(timeout=5)
            assert not thread.is_alive(), "auto-continue provider thread leaked"


def _run_session(state):
    """Execute one AgentChat run and capture the observable outcome."""
    chat = state["chat"]
    agent = state["agent"]
    inject_path = state["inject_path"]
    inject_during_first_turn = state["inject_during_first_turn"]

    real_run = agent.run
    turn_counter = {"count": 0}
    input_reads = []

    def run_and_maybe_inject(step_call, user_input):
        """Run one turn, then write the payload the post-turn check must see."""
        turn_counter["count"] += 1
        result = real_run(step_call, user_input)
        if inject_during_first_turn and turn_counter["count"] == 1:
            write_message(inject_path, INJECTED_SENTINEL)
        return result

    def record_input_read(*args, **kwargs):
        """Record which turn was running when the input channel was read."""
        input_reads.append(turn_counter["count"])
        raise EOFError()

    agent.run = run_and_maybe_inject

    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_message",
            side_effect=record_input_read,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.get_agent_runtime_input",
            return_value=None,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.task_tool.ctxm_process_task",
            side_effect=lambda _task: nullcontext(),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.lock_tool.ctxm_void",
            side_effect=lambda **_: nullcontext({}),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.terminal_title.refresh_terminal_title",
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_yes",
            return_value=False,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.is_need_print",
            return_value=False,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.is_debug_mode",
            return_value=False,
        ),
    ):
        state["result"] = chat._run(
            message=FIRST_REQUEST,
            times=state["times"],
            need_interactive=True,
        )
    state["turn_count"] = turn_counter["count"]
    state["input_reads"] = input_reads


def _request_bodies(state):
    """Return the request bodies the client actually sent."""
    return state["server"].request_body_capture.state()["request_bodies"]


def _messages_of(record):
    """Return the serialized messages of one captured request."""
    return json.dumps(record["body"]["messages"])


@given("an interactive session with auto-continue enabled")
def interactive_session_enabled(auto_continue_ctx, monkeypatch):
    """Enable the feature on an unlimited-turn interactive session."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "1")
    auto_continue_ctx["times"] = 0


@given("an interactive session with auto-continue disabled")
def interactive_session_disabled(auto_continue_ctx, monkeypatch):
    """Leave the feature at its default so the original behaviour is observed."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "0")
    auto_continue_ctx["times"] = 0


@given("an interactive single-turn session with auto-continue enabled")
def interactive_single_turn_enabled(auto_continue_ctx, monkeypatch):
    """Enable the feature on a run whose turn budget is one."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "1")
    auto_continue_ctx["times"] = 1


@given("an injected message arrives while the first turn is running")
def injected_message_arrives(auto_continue_ctx):
    """Mark that the payload must be written during the first turn."""
    auto_continue_ctx["inject_during_first_turn"] = True


@given("no injected message arrives")
def no_injected_message(auto_continue_ctx):
    """Leave the inject file empty for the whole run."""
    auto_continue_ctx["inject_during_first_turn"] = False


@when("the first turn finishes")
def first_turn_finishes(auto_continue_ctx):
    """Drive the real turn loop until it stops."""
    _run_session(auto_continue_ctx)


@then("the session starts a second turn without waiting for input")
def starts_second_turn_without_input(auto_continue_ctx):
    """The loop must continue on its own instead of blocking after turn one."""
    assert auto_continue_ctx["turn_count"] == 2, (
        "a pending injected message must start a second turn, but the agent ran "
        f"{auto_continue_ctx['turn_count']} turn(s)"
    )
    assert 1 not in auto_continue_ctx["input_reads"], (
        "the session must not wait for input after the first turn; input was "
        f"read while these turns were running: {auto_continue_ctx['input_reads']}"
    )


@then("the second request carries the injected message")
def second_request_carries_injected(auto_continue_ctx):
    """The injected payload must reach the provider on the wire."""
    bodies = _request_bodies(auto_continue_ctx)
    assert len(bodies) == 2, f"expected 2 provider requests, got {len(bodies)}"
    assert INJECTED_SENTINEL in _messages_of(bodies[1]), (
        "the second request must carry the injected message; body was "
        f"{_messages_of(bodies[1])}"
    )


@then("the second request does not replay the first request")
def second_request_does_not_replay(auto_continue_ctx):
    """An auto-continued turn must start empty, not resend the old request."""
    bodies = _request_bodies(auto_continue_ctx)
    assert FIRST_REQUEST not in _messages_of(bodies[1]), (
        "the auto-continued turn must not replay the previous request; body was "
        f"{_messages_of(bodies[1])}"
    )


@then("the session waits for input after the first turn")
def waits_for_input_after_first_turn(auto_continue_ctx):
    """Without a pending payload the session must block after the first turn."""
    assert auto_continue_ctx["turn_count"] == 1, (
        "the session must not continue on its own, but the agent ran "
        f"{auto_continue_ctx['turn_count']} turn(s)"
    )
    assert auto_continue_ctx["input_reads"] == [1], (
        "the session must wait for input right after the first turn; input was "
        f"read while these turns were running: {auto_continue_ctx['input_reads']}"
    )


@then("the session ends without waiting for input")
def ends_without_waiting(auto_continue_ctx):
    """A spent budget has no conversation to return to, so it must not prompt."""
    assert auto_continue_ctx["turn_count"] == 1, (
        "a spent turn budget must stop the run after one turn, but the agent ran "
        f"{auto_continue_ctx['turn_count']} turn(s)"
    )
    assert auto_continue_ctx["input_reads"] == [], (
        "a run with no turn budget left must not prompt for input it can never "
        f"use; input was read while these turns were running: "
        f"{auto_continue_ctx['input_reads']}"
    )


@then("only one request reaches the provider")
def only_one_request(auto_continue_ctx):
    """A session that waits for input must not issue a second request."""
    bodies = _request_bodies(auto_continue_ctx)
    assert len(bodies) == 1, f"expected 1 provider request, got {len(bodies)}"
