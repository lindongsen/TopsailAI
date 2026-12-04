"""Unit tests for auto-continue on a pending injected message.

A turn that ends normally blocks on the input channel, so an injected message
(``/ctx.btw``) written while the agent was busy would sit unread until a human
typed something. Stage 1 closes that gap by checking once, at the post-turn
wait, whether a payload is already waiting.

The check must be conservative in every direction:

* the feature flag keeps existing sessions unchanged;
* a non-interactive caller keeps its original single-shot contract;
* a worker thread must never drive the main conversation's loop;
* a finite run must stay finite, so an auto-continued turn consumes one unit of
  the turn budget;
* the probe must be non-destructive, because consuming the payload here would
  remove it before the agent layer could inject and log it;
* the next turn must start with an empty message, because the loop never resets
  ``message`` between turns and keeping the previous value would replay the old
  request.
"""

import logging
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest

from topsailai.workspace.agent.agent_shell_base import (
    AgentChat,
    _should_auto_continue_on_injected_message,
)

AUTO_CONTINUE_FLAG = "TOPSAILAI_AUTO_CONTINUE_ON_INJECT_MESSAGE"


@pytest.fixture
def agent_chat():
    """Build an AgentChat with isolated runtime collaborators."""
    hook_instruction = MagicMock()
    ctx_rt_aiagent = MagicMock()
    ctx_rt_instruction = MagicMock()
    ai_agent = MagicMock()
    ai_agent.agent_type = "react"
    ai_agent.agent_name = "auto-continue-agent"
    ai_agent.hooks_after_init_prompt = []
    ai_agent.hooks_after_new_session = []
    ai_agent.hooks_pre_chat = []
    ai_agent.messages = []
    ctx_runtime_data = MagicMock()
    ctx_runtime_data.session_id = "auto-continue-session"
    ctx_runtime_data.session_data = None
    ctx_rt_aiagent.ai_agent = ai_agent
    ctx_rt_aiagent.ctx_runtime_data = ctx_runtime_data

    with (
        patch(
            "topsailai.workspace.agent.hooks.base.init.get_hooks",
            return_value=[],
        ),
        patch(
            "topsailai.workspace.agent.agent_chat_base.set_ai_agent",
        ),
    ):
        chat = AgentChat(
            hook_instruction=hook_instruction,
            ctx_rt_aiagent=ctx_rt_aiagent,
            ctx_rt_instruction=ctx_rt_instruction,
        )

    chat.interrupted = False
    chat._start_control_server = MagicMock()
    chat._stop_control_server = MagicMock()
    chat.call_hooks_pre_run = MagicMock()
    chat.call_hooks_post_fail_run = MagicMock()
    chat.call_hooks_post_succ_run = MagicMock()
    chat.call_hook_for_final_answer = MagicMock()
    chat.hook_for_answer = MagicMock()
    chat.hook_build_answer = MagicMock(side_effect=lambda answer, **_: answer)
    return chat


def _run_patches(*, input_side_effect=None, auto_continue=False):
    """Return patches that isolate one AgentChat execution."""
    env_values = {
        "TOPSAILAI_INTERACTIVE_MODE": True,
        "TOPSAILAI_NEED_SYMBOL_FOR_ANSWER": False,
        "TOPSAILAI_ENABLE_SESSION_LOCK": False,
        "TOPSAILAI_PRINT_TOOL_STAT": False,
        AUTO_CONTINUE_FLAG: auto_continue,
    }
    return (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            side_effect=lambda key, default: env_values.get(key, default),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.is_debug_mode",
            return_value=False,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.is_need_print",
            return_value=False,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.get_agent_runtime_input",
            return_value=None,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_message",
            side_effect=input_side_effect,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.get_message",
            side_effect=None,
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
            "topsailai.workspace.agent.agent_shell_base.get_agent_step_call",
            return_value=MagicMock(),
        ),
    )


def _run_with_patches(agent_chat, patches, **kwargs):
    """Execute one AgentChat run with the isolated patch set applied."""
    with (
        patches[0], patches[1], patches[2], patches[3],
        patches[4] as input_mock, patches[5],
        patches[6], patches[7], patches[8], patches[9],
    ):
        result = agent_chat._run(**kwargs)
    return result, input_mock


def _pending_source(pending):
    """Build a message source whose pending probe returns ``pending``."""
    source = MagicMock()
    source.has_pending_messages.return_value = pending
    return source


# --------------------------------------------------------------------------
# A. The gate itself: every condition must pass
# --------------------------------------------------------------------------

def test_gate_returns_true_when_every_condition_passes():
    """A pending payload with budget and the flag on must continue."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(True),
        ),
    ):
        assert _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=0, curr_count=1,
        )


def test_gate_is_off_by_default():
    """The feature must not change behaviour unless it is enabled."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            side_effect=lambda key, default: default,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(True),
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=0, curr_count=1,
        )


def test_gate_rejects_non_interactive_runs():
    """A non-interactive caller keeps its single-shot contract."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(True),
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=False, times=0, curr_count=1,
        )


def test_gate_rejects_worker_threads():
    """A worker thread must never drive the main conversation's loop."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=False,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(True),
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=0, curr_count=1,
        )


def test_gate_rejects_a_spent_turn_budget():
    """An auto-continued turn consumes budget, so a finite run stays finite."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(True),
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=1, curr_count=1,
        )


def test_gate_rejects_no_registered_source():
    """Without a registered source there is nothing to inject."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=None,
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=0, curr_count=1,
        )


def test_gate_rejects_nothing_pending():
    """An empty inject file must leave the session waiting for a human."""
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(False),
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=0, curr_count=1,
        )


def test_gate_degrades_when_the_probe_raises():
    """A probe failure must never break the conversation loop."""
    source = MagicMock()
    source.has_pending_messages.side_effect = OSError("synthetic probe failure")

    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=source,
        ),
    ):
        assert not _should_auto_continue_on_injected_message(
            interactive_enabled=True, times=0, curr_count=1,
        )


# --------------------------------------------------------------------------
# B. The loop boundary: continue without reading input
# --------------------------------------------------------------------------

def test_pending_message_starts_the_next_turn_without_reading_input(
    agent_chat, caplog,
):
    """A waiting payload must continue the loop instead of blocking."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError(), auto_continue=True)

    with patch(
        "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
        return_value=_pending_source(True),
    ):
        result, input_mock = _run_with_patches(
            agent_chat, patches, message="request", times=2, need_interactive=True,
        )

    assert result == "done"
    # The budget stops the run after the auto-continued turn, so the input
    # channel is never read.
    input_mock.assert_not_called()
    assert agent_chat.ai_agent.run.call_count == 2


def test_auto_continued_turn_does_not_replay_the_previous_request(agent_chat):
    """The next turn must start empty so the injected payload is the message."""
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError(), auto_continue=True)

    with patch(
        "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
        return_value=_pending_source(True),
    ):
        _run_with_patches(
            agent_chat, patches, message="request", times=2, need_interactive=True,
        )

    first_call, second_call = agent_chat.ai_agent.run.call_args_list
    assert first_call.args[1] == "request"
    assert second_call.args[1] == ""


def test_auto_continue_is_reported_on_all_three_channels(agent_chat, caplog):
    """A turn started without a human message must be visible and auditable."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError(), auto_continue=True)

    with (
        patch(
            "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
            return_value=_pending_source(True),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.print_warning",
        ) as print_mock,
        patch("topsailai.events.record_event") as event_mock,
    ):
        _run_with_patches(
            agent_chat, patches, message="request", times=2, need_interactive=True,
        )

    printed = " ".join(str(call.args[0]) for call in print_mock.call_args_list)
    assert "Injected message detected" in printed

    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "auto-continue on pending injected message" in logged

    event_mock.assert_called_once()
    assert (
        event_mock.call_args.args[0]
        == "workspace.agent.auto_continue_on_injected_message"
    )


def test_disabled_flag_keeps_blocking_on_input(agent_chat):
    """With the flag off the session waits for a human, as before."""
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError(), auto_continue=False)

    with patch(
        "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
        return_value=_pending_source(True),
    ):
        result, input_mock = _run_with_patches(
            agent_chat, patches, message="request", times=0, need_interactive=True,
        )

    assert result == "done"
    input_mock.assert_called_once()
    assert agent_chat.ai_agent.run.call_count == 1


def test_nothing_pending_keeps_blocking_on_input(agent_chat):
    """An empty inject file must not start a turn that injects nothing."""
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError(), auto_continue=True)

    with patch(
        "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
        return_value=_pending_source(False),
    ):
        result, input_mock = _run_with_patches(
            agent_chat, patches, message="request", times=0, need_interactive=True,
        )

    assert result == "done"
    input_mock.assert_called_once()
    assert agent_chat.ai_agent.run.call_count == 1


def test_single_turn_run_never_auto_continues(agent_chat, caplog):
    """A spent budget must win over a pending payload."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError(), auto_continue=True)

    with patch(
        "topsailai.ai_base.agent2llm_message_source.get_agent2llm_message_source",
        return_value=_pending_source(True),
    ):
        _run_with_patches(
            agent_chat, patches, message="request", times=1, need_interactive=True,
        )

    assert agent_chat.ai_agent.run.call_count == 1
    records = [
        record.getMessage()
        for record in caplog.records
        if "agent loop run is exiting" in record.getMessage()
    ]
    assert len(records) == 1
    assert "reason=[turn budget spent]" in records[0]
