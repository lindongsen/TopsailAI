'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-03-05
  Purpose: hermit
'''

from topsailai.prompt_hub import prompt_tool
from topsailai.ai_base.agent_types.exception import (
    AgentFinalAnswer,
)

ACTION_FINISH_TASK = "await_or_transfer_task"
TOOL_FINISH_TASK = "finish_task"


def await_or_transfer_task(task: str):
    """Request completion of a collaboration stage or transfer to another task.

    Args:
        task: Completed task content.
    """
    raise AgentFinalAnswer(task)


def _final_answer_result(final_answer: str) -> str:
    """Return the caller-visible final answer unchanged."""
    return final_answer


def finish_task_by_agent(final_answer: str = None) -> str:
    """Agent tool that finishes the current turn with a final answer.

    This is the Agent-facing entry point. It is registered as the
    ``finish_task`` tool, so the Agent can call it directly.

    This tool is the only way to end the current turn. Do not emit a bare
    ``final_answer`` step to finish the task.

    Before calling it, confirm the current stage is actually complete: the
    requested work is done, the acceptance conditions are met, and any required
    verification has been run. If anything is still outstanding, keep working
    instead of ending the turn.

    Args:
        final_answer: Final answer returned to the caller. It is required. A
            call without it, or with an empty value, does not finish the turn:
            the tool returns a correction message instead, so the Agent can
            retry with the answer it intended to give.

    Returns:
        The final answer unchanged, or a correction message when the answer is
        missing or empty.
    """
    if not isinstance(final_answer, str) or not final_answer.strip():
        return (
            "finish_task was not completed: the required argument "
            "'final_answer' is missing or empty. Call finish_task again with "
            "the final answer text, or continue working if the task is not "
            "finished yet."
        )
    return _final_answer_result(final_answer)


def finish_task_by_loop(final_answer: str) -> str:
    """Finish a turn when the Agent loop itself decides the turn is complete.

    Internal use only: the Agent loop calls this function directly and it is
    never registered as a tool, so the Agent cannot invoke it. Agent-initiated
    completion must go through ``finish_task_by_agent`` instead.

    The turn-completion Hook Point observes this call before the answer is
    returned. Observation is best effort: the report is ignored and every
    ordinary Hook failure is logged and isolated, so a broken Hook can neither
    rewrite the answer nor block completion. Host control signals still
    propagate unchanged.

    Args:
        final_answer: Final answer returned to the caller.

    Returns:
        The final answer unchanged.
    """
    _observe_finish_task(final_answer)
    return _final_answer_result(final_answer)


def _observe_finish_task(final_answer: str) -> None:
    """Dispatch the turn-completion Hook Point without affecting completion."""
    import logging

    try:
        from topsailai.hooks.points.aibase.before_finish_task import (
            hook__aibase__before__finish_task,
        )
        from topsailai.hooks.points.aibase.before_finish_task.payloads import (
            build_payload,
        )

        hook__aibase__before__finish_task(
            **build_payload(final_answer=final_answer)
        )
    except (
        __import__("topsailai.ai_base.exception", fromlist=["HardInterruptError"]).HardInterruptError,
        __import__("topsailai.ai_base.llm_control.control_runtime", fromlist=["LLMRequestedRetryError"]).LLMRequestedRetryError,
    ):
        raise
    except Exception:
        logging.getLogger(__name__).exception(
            "Finish task Hook observation failed; completion continues"
        )


TOOLS = {}

FLAG_TOOL_ENABLED = False

PROMPT = prompt_tool.read_prompt("work_mode/sop/collaboration.md")
