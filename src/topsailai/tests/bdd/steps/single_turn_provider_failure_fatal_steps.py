"""BDD steps for the turn-budget rule at the User2Agent boundary. Author: DawsonLin.

Every scenario drives the real ``AgentChat`` turn loop and the real turn-error
policy. Only the collaborators outside the behavior under test are replaced: the
provider call, the runtime input channel, and the session metadata store. The
failures are real exception instances, so the policy classifies them exactly as
production does.

The scenarios assert the rule the operator depends on: a request failure abandons
the turn only while another turn can follow, so a single-turn run reports the
failure instead of prompting for input it can never use. A content verdict is
exempt, because a fresh message can steer the next attempt even when the budget
is spent.
"""

import sqlite3
from unittest.mock import MagicMock, patch

import pytest
from pytest_bdd import given, then, when
from sqlalchemy.exc import OperationalError
from topsailai.ai_base.exception import HardInterruptError, LLMRetryExhaustedError
from topsailai.ai_base.llm_control.exception import (
    LLMProviderTimeoutError,
    LLMRequestTimeoutError,
    LLMSevereRepetitionError,
)
from topsailai.workspace.agent.agent_shell_base import AgentChat

ABANDONED_ANSWER = "failed due to abort by Human"


def _sqlite_error(code: int, message: str = "synthetic") -> OperationalError:
    """Build an OperationalError carrying a real SQLite primary result code."""
    orig = sqlite3.OperationalError(message)
    orig.sqlite_errorcode = code
    return OperationalError("stmt", {}, orig)


@pytest.fixture
def bdd_state():
    """Carry one scenario's observable outcome."""
    return {}


@pytest.fixture
def bdd_chat():
    """Build a real AgentChat whose collaborators outside the behavior are isolated."""
    hook_instruction = MagicMock()
    ctx_rt_aiagent = MagicMock()
    ctx_rt_instruction = MagicMock()
    ai_agent = MagicMock()
    ai_agent.agent_type = "react"
    ai_agent.agent_name = "bdd-turn-budget-agent"
    ai_agent.hooks_after_init_prompt = []
    ai_agent.hooks_after_new_session = []
    ai_agent.hooks_pre_chat = []
    ai_agent.messages = []
    ctx_runtime_data = MagicMock()
    ctx_runtime_data.session_id = "bdd-turn-budget-session"
    ctx_runtime_data.session_data = None
    ctx_rt_aiagent.ai_agent = ai_agent
    ctx_rt_aiagent.ctx_runtime_data = ctx_runtime_data

    with (
        patch("topsailai.workspace.agent.hooks.base.init.get_hooks", return_value=[]),
        patch("topsailai.workspace.agent.agent_chat_base.set_ai_agent"),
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


def _run_patches(*, runtime_input=None, input_message_mock=None):
    """Return patches that isolate one AgentChat execution.

    ``input_message_mock`` is injected rather than created here so a scenario can
    assert how many times the loop asked for a message. A loop that ends because
    its turn budget is spent must never prompt, and only the caller holds the
    double that can prove it.
    """
    env_values = {
        "TOPSAILAI_INTERACTIVE_MODE": True,
        "TOPSAILAI_NEED_SYMBOL_FOR_ANSWER": False,
        "TOPSAILAI_ENABLE_SESSION_LOCK": False,
        "TOPSAILAI_PRINT_TOOL_STAT": False,
    }
    if input_message_mock is None:
        input_message_mock = MagicMock(side_effect=EOFError())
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
            "topsailai.workspace.agent.agent_shell_base.get_agent_step_call",
            return_value=MagicMock(),
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.update_session_meta_status",
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_yes",
            return_value=False,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.thread_tool.is_main_thread",
            return_value=True,
        ),
        patch(
            "topsailai.workspace.agent.agent_shell_base.input_message",
            input_message_mock,
        ),
    )


def _execute(chat, *, times, runtime_input):
    """Run one AgentChat turn with the isolated patch set applied.

    A fatal failure is captured rather than propagated so a scenario can assert
    that the failure stayed fatal without aborting the test runner. The input
    channel double is returned with the outcome because a scenario that ends the
    loop must prove it never prompted for a message it could not use.
    """
    input_message_mock = MagicMock(side_effect=EOFError())
    patches = _run_patches(
        runtime_input=runtime_input,
        input_message_mock=input_message_mock,
    )
    with (
        patches[0], patches[1], patches[2], patches[3],
        patches[4], patches[5], patches[6], patches[7],
        patches[8],
    ):
        try:
            result = chat._run(
                message="request the provider cannot serve",
                times=times,
                need_interactive=True,
            )
            raised = None
        except BaseException as error:  # noqa: BLE001 - the outcome is the assertion
            result = None
            raised = error
    return {
        "result": result,
        "raised": raised,
        "input_message": input_message_mock,
    }


def _arm(chat, error, *, times):
    """Arm the provider call with the given error and record the turn budget."""
    chat.ai_agent.run.side_effect = error
    return times


@given("a single-turn interactive session whose provider times out")
def single_turn_provider_timeout(bdd_chat, bdd_state):
    """Arm a provider timeout on a single-turn interactive session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat, LLMProviderTimeoutError("first byte timeout"), times=1
    )


@given("a single-turn interactive session whose timeout retries are exhausted")
def single_turn_exhausted_timeout(bdd_chat, bdd_state):
    """Arm a retry-exhaustion wrapper whose underlying cause is a timeout."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        LLMRetryExhaustedError(
            attempts=18,
            manual_cycle_count=0,
            last_error=LLMProviderTimeoutError("first byte timeout"),
            retry_reason="timeout",
        ),
        times=1,
    )


@given("a single-turn interactive session whose request budget is spent")
def single_turn_request_budget(bdd_chat, bdd_state):
    """Arm an expired request budget on a single-turn interactive session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        LLMRequestTimeoutError("request exceeded its wall-clock budget"),
        times=1,
    )


@given("an unlimited-turn interactive session whose provider times out")
def unlimited_turn_provider_timeout(bdd_chat, bdd_state):
    """Arm a provider timeout on an unlimited-turn interactive session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat, LLMProviderTimeoutError("first byte timeout"), times=0
    )


@given("a single-turn interactive session whose response repeats severely")
def single_turn_repetition(bdd_chat, bdd_state):
    """Arm a severe-repetition verdict on a single-turn interactive session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        LLMSevereRepetitionError("severe repetition detected 2 consecutive times"),
        times=1,
    )


@given("a single-turn interactive session whose database write fails")
def single_turn_database_failure(bdd_chat, bdd_state):
    """Arm a real SQLite disk-full failure on a single-turn session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        _sqlite_error(13, "database or disk is full"),
        times=1,
    )


@given("an unlimited-turn interactive session whose database write fails")
def unlimited_turn_database_failure(bdd_chat, bdd_state):
    """Arm a real SQLite disk-full failure on an unlimited-turn session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        _sqlite_error(13, "database or disk is full"),
        times=0,
    )


@when("the failing turn is executed")
def execute_failing_turn(bdd_state):
    """Execute one turn that fails at the provider boundary."""
    bdd_state["outcome"] = _execute(
        bdd_state["chat"],
        times=bdd_state["times"],
        runtime_input=MagicMock(),
    )


@then("the failure stays fatal for the turn boundary")
def failure_stays_fatal(bdd_state):
    """A spent turn budget must propagate the failure instead of prompting again."""
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is not None, (
        "a spent turn budget must keep the failure fatal, but the turn returned "
        f"{outcome['result']!r}"
    )
    assert isinstance(
        outcome["raised"],
        (
            LLMProviderTimeoutError,
            LLMRequestTimeoutError,
            LLMRetryExhaustedError,
        ),
    ), f"unexpected fatal error type: {type(outcome['raised']).__name__}"


@then("the turn is abandoned and the input prompt returns")
def turn_abandoned(bdd_state):
    """A recoverable failure must hand control back to the input channel."""
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is None, (
        "the turn must be abandoned instead of propagating the failure: "
        f"{outcome['raised']!r}"
    )
    assert outcome["result"] == ABANDONED_ANSWER


@then("the database failure stays fatal for the turn boundary")
def database_failure_stays_fatal(bdd_state):
    """A spent turn budget must propagate a database failure instead of prompting."""
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is not None, (
        "a spent turn budget must keep the database failure fatal, but the turn "
        f"returned {outcome['result']!r}"
    )
    assert isinstance(outcome["raised"], OperationalError), (
        "unexpected fatal error type: "
        f"{type(outcome['raised']).__name__}"
    )


@given("a single-turn interactive session whose provider is hard interrupted")
def single_turn_hard_interrupt(bdd_chat, bdd_state):
    """Arm a hard interrupt on a single-turn interactive session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        HardInterruptError("Hard interrupt requested via control channel"),
        times=1,
    )


@given("an unlimited-turn interactive session whose provider is hard interrupted")
def unlimited_turn_hard_interrupt(bdd_chat, bdd_state):
    """Arm a hard interrupt on an unlimited-turn interactive session."""
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = _arm(
        bdd_chat,
        HardInterruptError("Hard interrupt requested via control channel"),
        times=0,
    )


@when("the hard interrupted turn is executed")
def execute_hard_interrupted_turn(bdd_state):
    """Execute one turn that the control channel hard interrupts."""
    bdd_state["outcome"] = _execute(
        bdd_state["chat"],
        times=bdd_state["times"],
        runtime_input=MagicMock(),
    )


@then("the loop ends without prompting for another message")
def loop_ends_without_prompting(bdd_state):
    """A spent turn budget must end the loop instead of asking for a message.

    The interrupt is not a failure of the request, so it never raises. What
    distinguishes a spent budget is that the loop has nowhere to return to: it
    must break immediately and leave the input channel untouched. Prompting here
    would ask the operator for a message the run can never use.
    """
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is None, (
        "a hard interrupt must not propagate as an exception: "
        f"{outcome['raised']!r}"
    )
    assert outcome["result"] == "", (
        f"a hard interrupted turn has no answer, got {outcome['result']!r}"
    )
    assert outcome["input_message"].call_count == 0, (
        "a spent turn budget must end the loop without prompting, but the input "
        f"channel was read {outcome['input_message'].call_count} time(s)"
    )


@then("the loop resumes and prompts for another message")
def loop_resumes_and_prompts(bdd_state):
    """A remaining turn budget must hand control back to the input channel.

    This is the negative control for the scenario above: the same interrupt with
    a budget left must prompt, which proves the assertion observes the budget
    rather than the interrupt itself.
    """
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is None, (
        "a hard interrupt must not propagate as an exception: "
        f"{outcome['raised']!r}"
    )
    assert outcome["input_message"].call_count == 1, (
        "a remaining turn budget must prompt for the resume message, but the "
        f"input channel was read {outcome['input_message'].call_count} time(s)"
    )


def _execute_capturing_policy(chat, *, times, runtime_input, input_messages):
    """Run one AgentChat turn loop and capture every retry policy it builds.

    The retry policy decides whether the exhaustion menu offers "Back to chat",
    which is a user-visible choice. Capturing the policies proves what the
    operator would actually be offered, instead of asserting on a helper.
    """
    captured_policies = []

    def capture_step_call(*, kwargs, agent_type):
        captured_policies.append(kwargs["llm_retry_policy"])
        return MagicMock()

    input_message_mock = MagicMock(side_effect=input_messages)
    patches = _run_patches(
        runtime_input=runtime_input,
        input_message_mock=input_message_mock,
    )
    with (
        patches[0], patches[1], patches[2], patches[3],
        patches[4], patches[5], patches[6], patches[7],
        patches[8],
        patch(
            "topsailai.workspace.agent.agent_shell_base.get_agent_step_call",
            side_effect=capture_step_call,
        ),
    ):
        try:
            result = chat._run(
                message="request the provider cannot serve",
                times=times,
                need_interactive=True,
            )
            raised = None
        except BaseException as error:  # noqa: BLE001 - the outcome is the assertion
            result = None
            raised = error
    return {
        "result": result,
        "raised": raised,
        "input_message": input_message_mock,
        "policies": captured_policies,
    }


@given("a finite interactive session with turn budget remaining")
def finite_session_with_budget(bdd_chat, bdd_state):
    """Arm a three-turn interactive run whose first turn still has budget."""
    bdd_chat.ai_agent.run.return_value = "answer"
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = 3
    bdd_state["runtime_input"] = MagicMock()
    bdd_state["input_messages"] = ("second turn", "third turn")


@given("a finite interactive session on its final turn")
def finite_session_on_final_turn(bdd_chat, bdd_state):
    """Arm a two-turn interactive run so the second turn has no budget left."""
    bdd_chat.ai_agent.run.return_value = "answer"
    bdd_state["chat"] = bdd_chat
    bdd_state["times"] = 2
    bdd_state["runtime_input"] = MagicMock()
    bdd_state["input_messages"] = ("second turn",)


@when("the interactive turns are executed")
def execute_interactive_turns(bdd_state):
    """Run the loop and record every retry policy it built."""
    bdd_state["outcome"] = _execute_capturing_policy(
        bdd_state["chat"],
        times=bdd_state["times"],
        runtime_input=bdd_state["runtime_input"],
        input_messages=bdd_state["input_messages"],
    )


@then("the exhaustion menu offers Back to chat while budget remains")
def menu_offers_back_with_budget(bdd_state):
    """A turn with budget left must let the operator return to the conversation.

    This is the behaviour the Human authorized: in interactive mode, a run that
    still has turn budget may end the turn and go back to chat.
    """
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is None, (
        f"a completed turn must not raise: {outcome['raised']!r}"
    )
    policies = outcome["policies"]
    assert policies, "the loop never built a retry policy"
    assert policies[0].allow_back_to_chat is True, (
        "a turn with budget remaining must offer Back to chat, but the policy "
        f"reported allow_back_to_chat={policies[0].allow_back_to_chat}"
    )


@then("the exhaustion menu omits Back to chat on the final turn")
def menu_omits_back_on_final_turn(bdd_state):
    """A spent budget must not offer a choice that cannot be honoured.

    This is the negative control for the scenario above: the same run shape must
    change its answer as the budget is consumed, which proves the assertion
    observes the budget rather than the run shape.
    """
    outcome = bdd_state["outcome"]
    assert outcome["raised"] is None, (
        f"a completed turn must not raise: {outcome['raised']!r}"
    )
    policies = outcome["policies"]
    assert len(policies) == 2, (
        f"a two-turn run must build two policies, built {len(policies)}"
    )
    assert policies[0].allow_back_to_chat is True, (
        "the first turn of a two-turn run still has budget and must offer Back"
    )
    assert policies[1].allow_back_to_chat is False, (
        "the final turn has no budget left and must omit Back to chat, but the "
        f"policy reported allow_back_to_chat={policies[1].allow_back_to_chat}"
    )
