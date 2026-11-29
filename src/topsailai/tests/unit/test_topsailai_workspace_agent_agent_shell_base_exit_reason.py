"""Unit tests for the User2Agent loop exit-reason log record.

The loop can end for reasons that mean very different things to an operator: a
spent turn budget is a normal completion, a human abort is a decision, a
terminal failure is a defect, a closed input channel is an environment
condition, and a lost database write is a durability failure. Reporting only a
turn count made all of them indistinguishable in the log, and the record was
emitted only for unlimited runs, so a single-turn or finite-turn run left no
trace at all.

Every exit must therefore record its reason at the decision point that broke
the loop, and the final record must be emitted for every run regardless of the
turn budget.
"""

import logging
import sqlite3
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import OperationalError

from topsailai.ai_base.exception import HardInterruptError, HeavyTaskError
from topsailai.workspace.agent.agent_shell_base import AgentChat

EXIT_MESSAGE = "agent loop run is exiting"


def _sqlite_error(code: int, message: str = "synthetic") -> OperationalError:
    """Build an OperationalError carrying a real SQLite primary result code."""
    orig = sqlite3.OperationalError(message)
    orig.sqlite_errorcode = code
    return OperationalError("stmt", {}, orig)


@pytest.fixture
def agent_chat():
    """Build an AgentChat with isolated runtime collaborators."""
    hook_instruction = MagicMock()
    ctx_rt_aiagent = MagicMock()
    ctx_rt_instruction = MagicMock()
    ai_agent = MagicMock()
    ai_agent.agent_type = "react"
    ai_agent.agent_name = "exit-reason-agent"
    ai_agent.hooks_after_init_prompt = []
    ai_agent.hooks_after_new_session = []
    ai_agent.hooks_pre_chat = []
    ai_agent.messages = []
    ctx_runtime_data = MagicMock()
    ctx_runtime_data.session_id = "exit-reason-session"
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


def _run_patches(*, input_side_effect=None, get_message_side_effect=None):
    """Return patches that isolate one AgentChat execution."""
    env_values = {
        "TOPSAILAI_INTERACTIVE_MODE": True,
        "TOPSAILAI_NEED_SYMBOL_FOR_ANSWER": False,
        "TOPSAILAI_ENABLE_SESSION_LOCK": False,
        "TOPSAILAI_PRINT_TOOL_STAT": False,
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
            side_effect=get_message_side_effect,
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
        patches[4], patches[5], patches[6], patches[7], patches[8], patches[9],
    ):
        return agent_chat._run(**kwargs)


def _exit_records(caplog):
    """Return the exit-reason log messages captured during one run."""
    return [
        record.getMessage()
        for record in caplog.records
        if EXIT_MESSAGE in record.getMessage()
    ]


# --------------------------------------------------------------------------
# A. The record is emitted for every turn budget, not only unlimited runs
# --------------------------------------------------------------------------

def test_unlimited_run_reports_the_exit_reason(agent_chat, caplog):
    """An unlimited run must report why it ended."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches(input_side_effect=EOFError())

    _run_with_patches(
        agent_chat, patches, message="request", times=0, need_interactive=True,
    )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[input channel closed]" in records[0]
    assert "times=[0]" in records[0]


def test_single_turn_run_reports_the_exit_reason(agent_chat, caplog):
    """A single-turn run must report its exit instead of staying silent."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches()

    _run_with_patches(
        agent_chat, patches, message="request", times=1, need_interactive=True,
    )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[turn budget spent]" in records[0]
    assert "current_count=[1]" in records[0]
    assert "times=[1]" in records[0]


def test_finite_turn_run_reports_the_exit_reason(agent_chat, caplog):
    """A finite multi-turn run must report its exit as well."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(return_value="done")
    patches = _run_patches()

    _run_with_patches(
        agent_chat, patches, message="request", times=2, need_interactive=True,
    )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[turn budget spent]" in records[0]
    assert "times=[2]" in records[0]


# --------------------------------------------------------------------------
# B. Each exit path reports its own distinct reason
# --------------------------------------------------------------------------

def test_terminal_failure_reports_the_exception_type(agent_chat, caplog):
    """A terminal failure must name the exception that ended the run."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(side_effect=HeavyTaskError("too heavy"))
    patches = _run_patches()

    _run_with_patches(
        agent_chat, patches, message="request", times=0, need_interactive=True,
    )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[terminal failure [HeavyTaskError]]" in records[0]


def test_hard_interrupt_without_budget_reports_the_interrupt(agent_chat, caplog):
    """A hard interrupt that ends the run must not look like a spent budget."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(side_effect=HardInterruptError("stop"))
    patches = _run_patches()

    _run_with_patches(
        agent_chat, patches, message="request", times=1, need_interactive=True,
    )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[hard interrupt with no turn budget left]" in records[0]


def test_closed_channel_while_resuming_reports_the_resume_prompt(agent_chat, caplog):
    """A closed channel at the resume prompt must be distinguishable."""
    caplog.set_level(logging.INFO)
    agent_chat.interrupted = True
    agent_chat._clear_interrupt_state = MagicMock()
    patches = _run_patches(input_side_effect=EOFError())

    _run_with_patches(
        agent_chat, patches, message="request", times=0, need_interactive=True,
    )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[input channel closed while resuming]" in records[0]


def test_database_failure_termination_reports_the_lost_write(agent_chat, caplog):
    """A lost write that ends the run must be reported as a durability failure."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run.side_effect = _sqlite_error(
        13, "database or disk is full"
    )
    patches = _run_patches()

    with patch("os._exit"):
        _run_with_patches(
            agent_chat, patches,
            message="failed request", times=1, need_interactive=False,
        )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[database write failure terminated the run]" in records[0]


def test_human_abort_reports_the_abort(agent_chat, caplog):
    """A human abort must not be reported as a spent turn budget."""
    caplog.set_level(logging.INFO)
    agent_chat.ai_agent.run = MagicMock(side_effect=KeyboardInterrupt())
    patches = _run_patches()

    with patch(
        "topsailai.workspace.agent.agent_shell_base.input_yes",
        return_value=False,
    ):
        _run_with_patches(
            agent_chat, patches, message="request", times=0, need_interactive=True,
        )

    records = _exit_records(caplog)
    assert len(records) == 1
    assert "reason=[human abort]" in records[0]


# --------------------------------------------------------------------------
# C. The record is emitted exactly once and never for an early return
# --------------------------------------------------------------------------

def test_closed_channel_before_the_first_message_keeps_its_own_record(
    agent_chat, caplog
):
    """The pre-loop early return must not also emit the loop-exit record."""
    caplog.set_level(logging.INFO)
    patches = _run_patches(get_message_side_effect=EOFError())

    result = _run_with_patches(
        agent_chat, patches, message=None, times=0, need_interactive=True,
    )

    assert result == ""
    records = _exit_records(caplog)
    assert records == ["agent loop run is exiting: input channel closed"]
    # The loop never started, so no reason was recorded and no turn ran.
    agent_chat.ai_agent.run.assert_not_called()


def test_every_reason_is_distinct(agent_chat, caplog):
    """Two different exits must never collapse into the same reason text."""
    caplog.set_level(logging.INFO)

    agent_chat.ai_agent.run = MagicMock(return_value="done")
    _run_with_patches(
        agent_chat, _run_patches(),
        message="request", times=1, need_interactive=True,
    )
    budget_reason = _exit_records(caplog)[0]

    caplog.clear()
    agent_chat.ai_agent.run = MagicMock(side_effect=HeavyTaskError("too heavy"))
    _run_with_patches(
        agent_chat, _run_patches(),
        message="request", times=1, need_interactive=True,
    )
    failure_reason = _exit_records(caplog)[0]

    assert budget_reason != failure_reason
    assert "turn budget spent" in budget_reason
    assert "terminal failure" in failure_reason
