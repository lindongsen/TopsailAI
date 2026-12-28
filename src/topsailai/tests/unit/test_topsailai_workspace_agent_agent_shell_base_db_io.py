"""Unit tests for database I/O failure recovery at the User2Agent boundary.

A database write failure must never terminate the process. The conversation, the
session metadata and the diagnostic artifacts all survive, so an interactive
turn is abandoned and the loop waits for the next user message. Non-interactive
callers and worker threads cannot wait for a human, so they end with an explicit
failure answer instead of an uncaught traceback.
"""
import json
import os
import socket
import sqlite3
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import OperationalError

from topsailai.workspace import print_tool, session_meta
from topsailai.workspace.agent.agent_shell_base import (
    AgentChat,
    _resolve_db_io_failure,
)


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
    ai_agent.agent_name = "db-io-agent"
    ai_agent.hooks_after_init_prompt = []
    ai_agent.hooks_after_new_session = []
    ai_agent.hooks_pre_chat = []
    ai_agent.messages = []
    ctx_runtime_data = MagicMock()
    ctx_runtime_data.session_id = "db-io-session"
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

    chat._start_control_server = MagicMock()
    chat._stop_control_server = MagicMock()
    chat.call_hooks_pre_run = MagicMock()
    chat.call_hooks_post_fail_run = MagicMock()
    chat.call_hooks_post_succ_run = MagicMock()
    chat.call_hook_for_final_answer = MagicMock()
    chat.hook_for_answer = MagicMock()
    chat.hook_build_answer = MagicMock(side_effect=lambda answer, **_: answer)
    return chat


def _run_patches(*, runtime_input=None, input_messages=()):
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
            return_value=runtime_input,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_message",
            side_effect=input_messages,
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
    )


def _run_with_patches(agent_chat, patches, *, message, times, need_interactive, **kwargs):
    """Execute one AgentChat run with the isolated patch set applied."""
    with (
        patches[0], patches[1], patches[2], patches[3],
        patches[4] as input_mock, patches[5], patches[6], patches[7],
        patch(
            "topsailai.workspace.agent.agent_shell_base.get_agent_step_call",
            return_value=MagicMock(),
        ),
    ):
        result = agent_chat._run(
            message=message,
            times=times,
            need_interactive=need_interactive,
            **kwargs,
        )
    return result, input_mock


# --------------------------------------------------------------------------
# A. Exception-chain resolution
# --------------------------------------------------------------------------

def test_resolve_returns_direct_io_failure():
    exc = _sqlite_error(5)
    assert _resolve_db_io_failure(exc) is exc


def test_resolve_walks_cause_chain():
    io_error = _sqlite_error(13)
    wrapper = RuntimeError("wrapped")
    wrapper.__cause__ = io_error
    assert _resolve_db_io_failure(wrapper) is io_error


def test_resolve_walks_context_chain():
    io_error = _sqlite_error(5)
    wrapper = RuntimeError("wrapped")
    wrapper.__context__ = io_error
    assert _resolve_db_io_failure(wrapper) is io_error


def test_resolve_returns_none_for_unrelated_error():
    assert _resolve_db_io_failure(ValueError("bad input")) is None


def test_resolve_survives_a_cyclic_chain():
    first = RuntimeError("first")
    second = RuntimeError("second")
    first.__cause__ = second
    second.__cause__ = first
    assert _resolve_db_io_failure(first) is None


# --------------------------------------------------------------------------
# B. Interactive main thread abandons the turn
# --------------------------------------------------------------------------

def test_interactive_io_failure_abandons_turn_and_waits_for_next_message(agent_chat):
    """An interactive database failure must keep the session alive.

    The run uses ``times=0`` because abandoning a turn is only meaningful when
    another turn can follow. A single-turn run has no conversation to return to,
    so its database failure stays fatal and is covered separately.
    """
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = [io_error, "recovered answer"]
    failure_hook = agent_chat.call_hooks_post_fail_run
    success_hook = agent_chat.call_hooks_post_succ_run
    built_turns = []

    def build_message(*, message, curr_count):
        built_turns.append((message, curr_count))
        return message

    patches = _run_patches(
        runtime_input=MagicMock(),
        input_messages=("next request", EOFError()),
    )
    result, input_mock = _run_with_patches(
        agent_chat,
        patches,
        message="failed request",
        times=0,
        need_interactive=True,
        func_build_message=build_message,
    )

    assert result == "recovered answer"
    assert agent_chat.ai_agent.run.call_count == 2
    assert [item.args[1] for item in agent_chat.ai_agent.run.call_args_list] == [
        "failed request",
        "next request",
    ]
    # The abandoned turn must not consume the finite-turn budget.
    assert built_turns == [("failed request", 1), ("next request", 1)]
    # One read for the abandoned turn, one for the completed turn that then
    # meets the closed input channel.
    assert input_mock.call_count == 2
    failure_hook.assert_called_once_with(io_error)
    success_hook.assert_called_once_with()
    assert agent_chat.interrupted is False
    assert agent_chat.last_message == "recovered answer"


def test_single_turn_io_failure_stays_fatal(agent_chat):
    """A database failure with no turn budget left must not be swallowed.

    ``times=1`` has no conversation to return to, so abandoning the turn would
    prompt for input that can never be used and then exit gracefully on EOF.
    The failure must propagate instead, leaving the on-disk scene untouched.
    """
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = io_error
    patches = _run_patches(
        runtime_input=MagicMock(),
        input_messages=(EOFError(),),
    )
    with (
        patch("os._exit") as exit_mock,
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_yes",
            return_value=False,
        ),
    ):
        with pytest.raises(Exception) as raised:
            _run_with_patches(
                agent_chat,
                patches,
                message="failed request",
                times=1,
                need_interactive=True,
            )

    assert _resolve_db_io_failure(raised.value) is not None
    # The turn was never abandoned, so no second turn ran and no input was read.
    assert agent_chat.ai_agent.run.call_count == 1
    exit_mock.assert_not_called()


def test_interactive_io_failure_does_not_terminate_the_process(agent_chat):
    """The failure path must never reach a process-terminating call."""
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = io_error
    patches = _run_patches(
        runtime_input=MagicMock(),
        input_messages=(EOFError(),),
    )
    with (
        patch("os._exit") as exit_mock,
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_yes",
            return_value=False,
        ),
    ):
        result, _ = _run_with_patches(
            agent_chat,
            patches,
            message="failed request",
            times=0,
            need_interactive=True,
        )

    exit_mock.assert_not_called()
    assert result == "failed due to abort by Human"


# --------------------------------------------------------------------------
# C. Non-interactive and worker-thread callers end with a failure answer
# --------------------------------------------------------------------------

def test_non_interactive_io_failure_returns_failure_answer(agent_chat):
    """A non-interactive caller must not receive an uncaught traceback.

    A non-interactive caller cannot wait for a human, so the run ends with an
    explicit failure answer and the process exits non-zero: a lost write must
    never look like success to a script, a CI job or the launcher.
    """
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = io_error
    patches = _run_patches(runtime_input=None, input_messages=())

    with (
        patch("os._exit") as exit_mock,
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
        ) as meta_status,
    ):
        result, input_mock = _run_with_patches(
            agent_chat,
            patches,
            message="failed request",
            times=1,
            need_interactive=False,
        )

    assert "Task terminated" in result
    assert "database or disk is full" in result
    assert agent_chat._terminal_failure is True
    assert agent_chat.last_message == result
    input_mock.assert_not_called()
    agent_chat.call_hooks_post_fail_run.assert_called_once_with(io_error)
    agent_chat.call_hooks_post_succ_run.assert_not_called()
    # The fallback must exit non-zero. It must not rewrite the metadata:
    # ``os._exit`` is an abnormal termination, so the on-disk scene stays
    # exactly as the failure left it.
    exit_mock.assert_called_once_with(1)
    meta_status.assert_not_called()


def test_non_interactive_fallback_flushes_output_before_exit(agent_chat):
    """The fallback must flush both streams so the stdout artifact keeps evidence."""
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = io_error
    patches = _run_patches(runtime_input=None, input_messages=())

    with (
        patch("os._exit"),
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
        ),
        patch("sys.stdout.flush") as stdout_flush,
        patch("sys.stderr.flush") as stderr_flush,
    ):
        _run_with_patches(
            agent_chat,
            patches,
            message="failed request",
            times=1,
            need_interactive=False,
        )

    stdout_flush.assert_called()
    stderr_flush.assert_called()


def test_non_interactive_fallback_never_depends_on_metadata(agent_chat):
    """The fallback must not read or write metadata on its way out.

    An abnormal exit preserves the on-disk scene, so an unavailable metadata
    store cannot block the non-zero exit: the fallback never touches it.
    """
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = io_error
    patches = _run_patches(runtime_input=None, input_messages=())

    with (
        patch("os._exit") as exit_mock,
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
            side_effect=RuntimeError("metadata unavailable"),
        ) as meta_status,
    ):
        _run_with_patches(
            agent_chat,
            patches,
            message="failed request",
            times=1,
            need_interactive=False,
        )

    exit_mock.assert_called_once_with(1)
    meta_status.assert_not_called()


def test_worker_thread_io_failure_returns_failure_answer(agent_chat):
    """A worker thread must never read the main conversation's input."""
    io_error = _sqlite_error(5, "database is locked")
    agent_chat.ai_agent.run.side_effect = io_error
    patches = _run_patches(
        runtime_input=MagicMock(),
        input_messages=("next request",),
    )
    with patch(
        "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
        return_value=False,
    ):
        result, input_mock = _run_with_patches(
            agent_chat,
            patches,
            message="failed request",
            times=1,
            need_interactive=True,
        )

    assert "Task terminated" in result
    assert agent_chat._terminal_failure is True
    input_mock.assert_not_called()


def test_unrelated_exception_still_propagates(agent_chat):
    """A programming defect must keep its original contract."""
    agent_chat.ai_agent.run.side_effect = ValueError("unrelated local defect")
    patches = _run_patches(runtime_input=None, input_messages=())

    with pytest.raises(ValueError):
        _run_with_patches(
            agent_chat,
            patches,
            message="failed request",
            times=1,
            need_interactive=False,
        )

    agent_chat.call_hooks_post_fail_run.assert_not_called()


# --------------------------------------------------------------------------
# D. A failure after the answer exists must not discard it
# --------------------------------------------------------------------------

def test_persistence_failure_keeps_the_answer_and_continues(agent_chat):
    """A lost write must not lose the result or end the process."""
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.return_value = "produced answer"
    agent_chat.ctx_runtime_data.add_session_message.side_effect = io_error
    patches = _run_patches(runtime_input=None, input_messages=())

    result, _ = _run_with_patches(
        agent_chat,
        patches,
        message="request",
        times=1,
        need_interactive=False,
        only_save_final=True,
    )
    assert result == "produced answer"
    assert agent_chat.last_message == "produced answer"
    agent_chat.ctx_runtime_data.add_session_message.assert_called_once()
    # The session reload would fail the same way, so it must be skipped.
    agent_chat.ctx_runtime_data.reset_messages.assert_not_called()
    # The turn did not fully succeed, so the success hook must not run.
    agent_chat.call_hooks_post_succ_run.assert_not_called()


def test_persistence_failure_does_not_raise(agent_chat):
    """The persistence guard must swallow only the database I/O failure."""
    io_error = _sqlite_error(5, "database is locked")
    agent_chat.ai_agent.run.return_value = "produced answer"
    agent_chat.ctx_runtime_data.add_session_message.side_effect = io_error
    patches = _run_patches(runtime_input=None, input_messages=())

    result, _ = _run_with_patches(
        agent_chat,
        patches,
        message="request",
        times=1,
        need_interactive=False,
        only_save_final=True,
    )

    assert result == "produced answer"


def test_persistence_unrelated_exception_still_propagates(agent_chat):
    """Only a database I/O failure is recoverable at the persistence boundary."""
    agent_chat.ai_agent.run.return_value = "produced answer"
    agent_chat.ctx_runtime_data.add_session_message.side_effect = ValueError("defect")
    patches = _run_patches(runtime_input=None, input_messages=())

    with pytest.raises(ValueError):
        _run_with_patches(
            agent_chat,
            patches,
            message="request",
            times=1,
            need_interactive=False,
            only_save_final=True,
        )


# --------------------------------------------------------------------------
# E. Last-resort net in run()
# --------------------------------------------------------------------------

def test_run_returns_failure_answer_for_escaping_io_failure(agent_chat):
    """A database failure escaping _run must not become an uncaught traceback."""
    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat._run = MagicMock(side_effect=io_error)
    runtime_snapshot = {
        "started_at": "2026-12-28T00:00:00",
        "ended_at": "2026-12-28T00:00:01",
        "wall_seconds": 1.0,
        "active_seconds": 1.0,
        "waiting_seconds": 0.0,
        "turn_count": 0,
    }
    agent_chat.ctx_runtime_data.session_runtime.finish.return_value = runtime_snapshot

    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.process_service",
            side_effect=RuntimeError("statistics unavailable"),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
        ) as meta_status,
    ):
        result = agent_chat.run(message="request", times=1)

    assert "Task terminated" in result
    assert "database or disk is full" in result
    assert agent_chat._terminal_failure is True
    assert agent_chat.last_message == result
    meta_status.assert_called_once_with(
        "error", "db-io-session", runtime=runtime_snapshot,
    )


def test_run_still_raises_for_unrelated_escaping_exception(agent_chat):
    """An unrelated failure keeps the original raise contract."""
    agent_chat._run = MagicMock(side_effect=ValueError("defect"))

    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.process_service",
            side_effect=RuntimeError("statistics unavailable"),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
        ),
    ):
        with pytest.raises(ValueError):
            agent_chat.run(message="request", times=1)


# --------------------------------------------------------------------------
# F. A disk-full failure must leave the on-disk artifacts behind
# --------------------------------------------------------------------------

def test_interactive_disk_full_retains_meta_and_stdout_artifacts(
    agent_chat, tmp_path, monkeypatch,
):
    """A disk-full failure must keep the metadata and the stdout artifact.

    The requirement is that the interactive session survives a full disk and
    that the diagnostic artifacts are still on disk afterwards, so an operator
    can reconstruct what happened. The metadata is finalized rather than left
    ``running``: the session recovered and ended normally, which is exactly the
    survival the requirement asks for.
    """
    session_id = "db-io-session"
    pid = os.getpid()
    meta_path = tmp_path / f"{session_id}.{pid}.session.meta"
    meta_path.write_text(json.dumps({
        "session_id": session_id,
        "pid": pid,
        "hostname": socket.gethostname(),
        "status": "running",
        "end_ts": None,
    }))
    stdout_path = tmp_path / f"{session_id}.{pid}.session.stdout"

    monkeypatch.setattr(session_meta, "FOLDER_WORKSPACE_TASK", str(tmp_path))
    monkeypatch.setattr(print_tool, "FOLDER_WORKSPACE_TASK", str(tmp_path))
    monkeypatch.setenv("TOPSAILAI_SESSION_ID", session_id)

    io_error = _sqlite_error(13, "database or disk is full")
    agent_chat.ai_agent.run.side_effect = [io_error, "recovered answer"]

    env_values = {
        "TOPSAILAI_INTERACTIVE_MODE": True,
        "TOPSAILAI_NEED_SYMBOL_FOR_ANSWER": False,
        "TOPSAILAI_ENABLE_SESSION_LOCK": False,
        "TOPSAILAI_PRINT_TOOL_STAT": False,
        "TOPSAILAI_ENABLE_SESSION_TEE_OUT": True,
    }
    with (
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
            return_value=MagicMock(),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_message",
            side_effect=("next request", EOFError()),
        ) as input_mock,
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
        patch(
            "topsailai.workspace.agent.agent_shell_base.process_service",
            side_effect=RuntimeError("statistics unavailable"),
        ),
    ):
        result = agent_chat.run(
            message="failed request", times=0, need_interactive=True,
        )

    # The session survived the failure and reached the next prompt.
    assert result == "recovered answer"
    # One read for the abandoned turn, one for the completed turn that then
    # meets the closed input channel.
    assert input_mock.call_count == 2

    # The metadata file is retained and finalized, not left ``running``.
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text())
    assert meta["status"] == "completed"
    assert meta["end_ts"]

    # The stdout artifact is retained and keeps the diagnostic evidence.
    assert stdout_path.exists()
    stdout_text = stdout_path.read_text()
    assert "Database write failed" in stdout_text
    assert "database or disk is full" in stdout_text
