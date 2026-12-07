"""BDD steps for waking an idle input wait on a pending injected message.

Author: DawsonLin

Every scenario drives the real ``AgentChat`` turn loop, the real ``AgentRun``
ReAct agent, the real file-backed Agent2LLM message source, the real
``input_message`` -> ``input_one_line`` -> ``input_from_pipe`` chain over a real
FIFO, and a real OpenAI-compatible provider over HTTP/SSE.

Only the collaborators outside the behavior under test are replaced: the
session metadata store, the session lock, the terminal title, the input history
file, and the workspace Hook Point. The status pipe is handed to the test by
patching ``os.pipe``, which is how a test acts as the terminal helper and
reports a typing state at an exact moment without spawning a real terminal.

The payload is written *inside* the input wait, not before the run. A payload
written earlier would be consumed by turn 1 and leave nothing pending at the
boundary, which is the exact distinction these scenarios must observe.

The typing scenario writes the status byte before the wait starts and the typed
line afterwards, so the wakeup decision is exercised while the human is
mid-line. The typed line is written to the FIFO and the writer closes, which is
what a real terminal helper does when the human presses Enter.
"""

import io
import json
import os
import threading
import time
from contextlib import nullcontext, suppress
from unittest.mock import MagicMock, patch

import pytest
from pytest_bdd import given, then, when

from tests.mock.llm_mock_server import MockServerConfig, create_server
from topsailai.ai_base.agent2llm_message_source import set_agent2llm_message_source
from topsailai.ai_base.agent_base import AgentRun
from topsailai.utils import input_tool as utils_input_tool
from topsailai.workspace import input_tool as workspace_input_tool
from topsailai.workspace.agent.agent_shell_base import AgentChat
from topsailai.workspace.agent.runtime_message_sources.file import (
    FileAgent2LLMMessageSource,
    write_message,
)

AUTO_CONTINUE_FLAG = "TOPSAILAI_AUTO_CONTINUE_ON_INJECT_MESSAGE"
INJECTED_SENTINEL = "BTW-SENTINEL-XYZ"
TYPED_LINE = "HUMAN-TYPED-LINE"
FIRST_REQUEST = "first request"


@pytest.fixture
def idle_wakeup_ctx(monkeypatch, tmp_path):
    """Own one loopback provider, one real agent, one FIFO, and one status pipe."""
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
        name="bdd-idle-wakeup-server",
        daemon=True,
    )
    thread.start()

    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    values = {
        "OPENAI_API_BASE": base_url,
        "OPENAI_BASE_URL": base_url,
        "OPENAI_API_KEY": "mock-idle-wakeup",
        "OPENAI_MODEL": "topsailai-idle-wakeup",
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
        "TOPSAILAI_INPUT_PIPE_ENABLED": "1",
        "TOPSAILAI_INPUT_PIPE_TIMEOUT": "",
        "DEBUG": "0",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)

    inject_path = str(tmp_path / "inject.jsonl")
    source = FileAgent2LLMMessageSource(inject_path)
    set_agent2llm_message_source(source)

    agent = AgentRun(
        system_prompt="You are the idle-wakeup acceptance agent.",
        tools={},
        agent_name="BDDIdleWakeup",
    )
    agent.agent_type = "react"

    ctx_runtime_data = MagicMock()
    ctx_runtime_data.session_id = "bdd-idle-wakeup-session"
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
        "pipe_path": str(tmp_path / "input.pipe"),
        # The status pipe is created inside input_from_pipe and closed in its
        # finally block, so a test cannot hold one pair for the whole run. Each
        # call gets a fresh pair and the byte to pre-load is decided here.
        "status_byte": None,
        # A second status byte written after a delay, so a scenario can model a
        # human who starts typing and then deletes the line. Without it the
        # "typing stops" transition could only be unit-tested.
        "status_later": None,
        "status_later_delay": 0.3,
        "status_fds": [],
        "times": 0,
        "need_interactive": True,
        "arrival": "idle",
        "result": None,
        "turn_count": 0,
        "input_reads": [],
        "wakeups": 0,
        "delivered": [],
        "callback_installed": [],
        "callback_after_run": "unset",
        "typed_writer": None,
        "blocked": None,
    }
    try:
        yield state
    finally:
        set_agent2llm_message_source(None)
        try:
            agent.close()
        except Exception:
            pass
        for fd in state["status_fds"]:
            with suppress(OSError):
                os.close(fd)
        server.shutdown()
        try:
            server.stop_handlers(timeout=5)
        finally:
            server.server_close()
            thread.join(timeout=5)
            assert not thread.is_alive(), "idle-wakeup provider thread leaked"


def _write_typed_line_later(pipe_path, content, delay):
    """Write one line to the FIFO and close it, as a terminal helper does."""

    def writer():
        time.sleep(delay)
        with open(pipe_path, "wb") as fifo:
            fifo.write(content)

    thread = threading.Thread(target=writer, name="bdd-typed-line", daemon=True)
    thread.start()
    return thread


# ``utils_input_tool.os`` is the ``os`` module itself, so patching its ``pipe``
# attribute replaces ``os.pipe`` for the whole process, including this helper.
# The real function is captured here so the factory cannot call itself.
_REAL_PIPE = os.pipe


def _new_status_pipe():
    """Create a status pipe pre-loaded with the scenario's typing byte.

    The byte is written before the wait starts, because the helper reports its
    state on its own tick rather than on demand. Writing it here reproduces
    "the human was already typing when the wait began".
    """
    read_fd, write_fd = _REAL_PIPE()
    utils_input_tool._set_nonblocking(read_fd)
    state = _new_status_pipe.state
    state["status_fds"].extend((read_fd, write_fd))
    if state["status_byte"] is not None:
        os.write(write_fd, state["status_byte"])
    if state["status_later"] is not None:
        later = state["status_later"]
        delay = state["status_later_delay"]

        def report_later():
            """Report the next typing state after the scenario's delay."""
            time.sleep(delay)
            with suppress(OSError):
                os.write(write_fd, later)

        threading.Thread(
            target=report_later, name="bdd-status-later", daemon=True
        ).start()
    return read_fd, write_fd


def _run_session(state):
    """Execute one AgentChat run and capture the observable outcome."""
    chat = state["chat"]
    agent = state["agent"]
    inject_path = state["inject_path"]
    arrival = state["arrival"]
    pipe_path = state["pipe_path"]

    _new_status_pipe.state = state

    real_run = agent.run
    # The entry point is the same public ``input_message`` on every tree. The
    # wakeup callback travels in a context variable, so this harness reads it
    # from there instead of from a keyword argument. A tree that predates the
    # feature has no accessor, and then no callback is ever installed, which is
    # exactly the behaviour the pristine control must observe.
    real_input_message = workspace_input_tool.input_message
    read_idle_wakeup = getattr(workspace_input_tool, "_IDLE_WAKEUP", None)
    turn_counter = {"count": 0}
    input_reads = []
    wakeups = []
    delivered = []
    callback_installed = []

    def current_on_idle():
        """Return the callback installed for this context, or ``None``."""
        if read_idle_wakeup is None:
            return None
        installed = read_idle_wakeup.get()
        return installed[0] if installed else None

    def run_turn(step_call, user_input):
        turn_counter["count"] += 1
        result = real_run(step_call, user_input)
        if arrival == "busy" and turn_counter["count"] == 1:
            # The payload arrives while this turn is still in progress, so the
            # boundary check that follows is the one that must notice it. It is
            # written after the request so turn 1 cannot consume it, which is
            # what makes this the Stage 1 path rather than the idle wakeup.
            write_message(inject_path, INJECTED_SENTINEL)
        return result

    def input_message_with_arrival(*args, **kwargs):
        """Act as the outside world while the session sits at the input wait.

        Only the first wait is scripted. Every later wait ends the channel, so
        the run terminates instead of injecting a fresh payload forever: a
        second payload would wake the wait again and the loop would never stop.
        """
        input_reads.append(turn_counter["count"])
        callback_installed.append(current_on_idle() is not None)

        if arrival == "busy":
            # The payload was written during the turn, so the boundary either
            # consumed it or left it pending. Either way this wait must end the
            # session instead of injecting a second payload.
            raise EOFError()

        if len(input_reads) > 1:
            raise EOFError()

        if arrival == "typing":
            # The helper reports "typing" through the status pipe, which the
            # os.pipe patch pre-loads, and the human presses Enter a moment
            # later.
            state["typed_writer"] = _write_typed_line_later(
                pipe_path, (TYPED_LINE + "\n").encode(), delay=0.4
            )
        # The payload arrives while the session is already waiting, so the
        # boundary check above has already run and found nothing.
        write_message(inject_path, INJECTED_SENTINEL)

        if current_on_idle() is None:
            # No wakeup callback is installed, so the wait must block. Blocking
            # is the behavior under test, so it is observed rather than assumed:
            # the real chain runs in a worker and the test records whether it
            # returned. The worker is then released by writing a line, so it
            # ends instead of leaking a blocked thread.
            outcome = {}

            def waiter():
                try:
                    outcome["value"] = real_input_message(*args, **kwargs)
                except BaseException as exc:  # recorded, not raised here
                    outcome["error"] = exc

            worker = threading.Thread(
                target=waiter, name="bdd-blocking-wait", daemon=True
            )
            worker.start()
            worker.join(timeout=0.6)
            state["blocked"] = worker.is_alive()
            if worker.is_alive():
                with open(pipe_path, "wb") as fifo:
                    fifo.write(b"RELEASE\n")
                worker.join(timeout=2.0)
            raise EOFError()

        try:
            message = real_input_message(*args, **kwargs)
        except utils_input_tool.InputWakeup:
            wakeups.append(turn_counter["count"])
            raise
        delivered.append(message)
        return message

    agent.run = run_turn

    # The turn boundary calls the single public ``input_message`` on every
    # tree, so one patch target covers both the current tree and the pristine
    # control.
    with (
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_message",
            side_effect=input_message_with_arrival,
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
        # The real input chain reads the pipe path and the timeout from
        # env_tool, so only those lookups and the side effects outside the
        # behavior under test are replaced.
        patch.object(
            workspace_input_tool, "_build_pipe_path", return_value=pipe_path
        ),
        patch.object(workspace_input_tool, "register_cleanup_file"),
        patch.object(workspace_input_tool, "unregister_cleanup_file"),
        patch.object(workspace_input_tool, "_append_input_history_jsonl"),
        patch.object(workspace_input_tool, "hook_message", return_value=False),
        patch(
            "topsailai.hooks.points.workspace.before_input_message."
            "hook__workspace__before__input_message"
        ),
        # Hand a fresh status pipe to each call so the test can act as the
        # terminal helper. Reusing one pair would fail: input_from_pipe closes
        # both descriptors in its finally block, so the next call would read a
        # closed descriptor.
        patch.object(utils_input_tool.os, "pipe", side_effect=_new_status_pipe),
    ):
        state["result"] = chat._run(
            message=FIRST_REQUEST,
            times=state["times"],
            need_interactive=state["need_interactive"],
        )

    state["turn_count"] = turn_counter["count"]
    state["input_reads"] = input_reads
    state["wakeups"] = wakeups
    state["delivered"] = delivered
    state["callback_installed"] = callback_installed
    # A callback that outlives its wait would wake a later wait in the same
    # context for a payload this boundary already handled, so the leak is
    # observed here rather than assumed absent.
    if read_idle_wakeup is not None:
        leftover = read_idle_wakeup.get()
        state["callback_after_run"] = leftover[0] if leftover else None


def _request_bodies(state):
    """Return the request bodies the client actually sent."""
    return state["server"].request_body_capture.state()["request_bodies"]


def _messages_of(record):
    """Return the serialized messages of one captured request."""
    return json.dumps(record["body"]["messages"])


@given("an interactive session with auto-continue enabled and pipe input")
def session_enabled(idle_wakeup_ctx, monkeypatch):
    """Enable the feature on an unlimited-turn interactive session."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "1")
    idle_wakeup_ctx["times"] = 0


@given("an interactive session with auto-continue disabled and pipe input")
def session_disabled(idle_wakeup_ctx, monkeypatch):
    """Leave the feature at its default so the original behaviour is observed."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "0")
    idle_wakeup_ctx["times"] = 0


@given("the session is idle at the input wait after the first turn")
def idle_at_wait(idle_wakeup_ctx):
    """The payload will arrive after the boundary check has already run."""
    idle_wakeup_ctx["arrival"] = "idle"
    idle_wakeup_ctx["status_byte"] = b"0"


@given("the human is typing a line at the terminal")
def human_typing(idle_wakeup_ctx):
    """The helper will report a typing state before the wait starts."""
    idle_wakeup_ctx["arrival"] = "typing"
    idle_wakeup_ctx["status_byte"] = b"1"


@when("an injected message arrives while the session is idle")
def arrives_while_idle(idle_wakeup_ctx):
    """Drive the real turn loop until it stops."""
    _run_session(idle_wakeup_ctx)


@when("an injected message arrives while the human is typing")
def arrives_while_typing(idle_wakeup_ctx):
    """Drive the real turn loop until it stops."""
    _run_session(idle_wakeup_ctx)


@then("the idle wait hands control back without any human input")
def wait_hands_back(idle_wakeup_ctx):
    """The wait must be woken by the payload, not by a typed line."""
    # Every turn boundary installs its own callback, so the list has one entry
    # per wait. What matters is that each wait had one and that only the first
    # one woke.
    assert idle_wakeup_ctx["callback_installed"], (
        "the turn boundary must install a wakeup callback, but it installed "
        f"{idle_wakeup_ctx['callback_installed']}"
    )
    assert all(idle_wakeup_ctx["callback_installed"]), (
        "every turn boundary must install a wakeup callback, but it installed "
        f"{idle_wakeup_ctx['callback_installed']}"
    )
    assert idle_wakeup_ctx["wakeups"] == [1], (
        "the idle wait must hand control back once, but it woke "
        f"{idle_wakeup_ctx['wakeups']} time(s)"
    )
    assert idle_wakeup_ctx["delivered"] == [], (
        "no human input was typed, so nothing may be delivered, but the wait "
        f"returned {idle_wakeup_ctx['delivered']}"
    )


@then("the session starts a second turn without waiting for input")
def starts_second_turn(idle_wakeup_ctx):
    """The loop must continue on its own instead of blocking after turn one."""
    assert idle_wakeup_ctx["turn_count"] == 2, (
        "a pending injected message must start a second turn, but the agent ran "
        f"{idle_wakeup_ctx['turn_count']} turn(s)"
    )


@then("the second request carries the injected message")
def second_request_carries(idle_wakeup_ctx):
    """The injected payload must reach the provider on the wire."""
    bodies = _request_bodies(idle_wakeup_ctx)
    assert len(bodies) == 2, f"expected 2 provider requests, got {len(bodies)}"
    assert INJECTED_SENTINEL in _messages_of(bodies[1]), (
        "the second request must carry the injected message; body was "
        f"{_messages_of(bodies[1])}"
    )


@then("the idle wait does not hand control back")
def wait_does_not_hand_back(idle_wakeup_ctx):
    """A suppressed or disabled wakeup must leave the wait untouched."""
    assert idle_wakeup_ctx["wakeups"] == [], (
        "the idle wait must not hand control back, but it woke "
        f"{idle_wakeup_ctx['wakeups']} time(s)"
    )


@then("the typed line is delivered as the next message")
def typed_line_delivered(idle_wakeup_ctx):
    """The human's line must arrive intact instead of being interrupted."""
    assert idle_wakeup_ctx["delivered"] == [TYPED_LINE], (
        "the typed line must be delivered unchanged, but the wait returned "
        f"{idle_wakeup_ctx['delivered']}"
    )


@then("the second request carries both the typed line and the injected message")
def second_request_carries_both(idle_wakeup_ctx):
    """The typed line starts the turn and the payload is injected into it."""
    bodies = _request_bodies(idle_wakeup_ctx)
    assert len(bodies) == 2, f"expected 2 provider requests, got {len(bodies)}"
    second = _messages_of(bodies[1])
    assert TYPED_LINE in second, (
        f"the second request must carry the typed line; body was {second}"
    )
    assert INJECTED_SENTINEL in second, (
        f"the second request must carry the injected message; body was {second}"
    )


@then("the session waits for input after the first turn")
def waits_for_input(idle_wakeup_ctx):
    """Without the feature the session must block after the first turn."""
    assert idle_wakeup_ctx["turn_count"] == 1, (
        "the session must not continue on its own, but the agent ran "
        f"{idle_wakeup_ctx['turn_count']} turn(s)"
    )
    assert idle_wakeup_ctx["input_reads"] == [1], (
        "the session must wait for input right after the first turn; input was "
        f"read while these turns were running: {idle_wakeup_ctx['input_reads']}"
    )
    assert not any(idle_wakeup_ctx["callback_installed"]), (
        "the feature is off, so the boundary must install no wakeup callback, "
        f"but it installed {idle_wakeup_ctx['callback_installed']}"
    )
    assert idle_wakeup_ctx["blocked"] is True, (
        "the feature is off, so the wait must block on the input channel even "
        "though a payload is waiting, but it returned on its own"
    )


@given("an interactive session with auto-continue enabled and a single-turn budget")
def session_enabled_single_turn(idle_wakeup_ctx, monkeypatch):
    """Enable the feature on a run that may take exactly one turn."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "1")
    idle_wakeup_ctx["times"] = 1


@given("a non-interactive session with auto-continue enabled and pipe input")
def session_non_interactive(idle_wakeup_ctx, monkeypatch):
    """Enable the feature on a caller that cannot wait for a human."""
    monkeypatch.setenv(AUTO_CONTINUE_FLAG, "1")
    idle_wakeup_ctx["times"] = 0
    idle_wakeup_ctx["need_interactive"] = False


@given("the human starts typing and then deletes the line")
def human_typing_then_stops(idle_wakeup_ctx):
    """The helper reports typing, then reports idle once the line is cleared."""
    idle_wakeup_ctx["arrival"] = "typing_stop"
    idle_wakeup_ctx["status_byte"] = b"1"
    idle_wakeup_ctx["status_later"] = b"0"
    idle_wakeup_ctx["status_later_delay"] = 0.3


@when("an injected message arrives while the agent is working")
def arrives_while_working(idle_wakeup_ctx):
    """The payload lands during the turn, so the boundary check must see it."""
    idle_wakeup_ctx["arrival"] = "busy"
    idle_wakeup_ctx["status_byte"] = b"0"
    _run_session(idle_wakeup_ctx)


@then("no idle wakeup was needed")
def no_wakeup_needed(idle_wakeup_ctx):
    """The boundary check must handle the payload before any wait starts."""
    assert idle_wakeup_ctx["wakeups"] == [], (
        "the boundary check must start the next turn before the wait begins, "
        f"but the wait woke {idle_wakeup_ctx['wakeups']} time(s)"
    )


@then("the session ends after the first turn")
def ends_after_first_turn(idle_wakeup_ctx):
    """A spent budget must end the run instead of starting another turn."""
    assert idle_wakeup_ctx["turn_count"] == 1, (
        "a single-turn budget must end the run after one turn, but the agent "
        f"ran {idle_wakeup_ctx['turn_count']} turn(s)"
    )
    assert idle_wakeup_ctx["wakeups"] == [], (
        "a spent budget must not wake the wait, but it woke "
        f"{idle_wakeup_ctx['wakeups']} time(s)"
    )


@then("the payload stays pending on disk")
def payload_stays_pending(idle_wakeup_ctx):
    """An unhandled payload must survive for the next session to pick up."""
    with io.open(idle_wakeup_ctx["inject_path"], encoding="utf-8") as handle:
        content = handle.read()
    assert INJECTED_SENTINEL in content, (
        "the payload must stay pending on disk, but the file held "
        f"{content!r}"
    )


@then("no wakeup callback outlives the wait that installed it")
def no_callback_leaks(idle_wakeup_ctx):
    """The callback must be reset when its wait ends."""
    leftover = idle_wakeup_ctx["callback_after_run"]
    assert leftover is None, (
        "the wakeup callback must not outlive its wait, but the context still "
        f"held {leftover!r} after the run ended"
    )
