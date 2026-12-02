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


def finish_task_by_agent(final_answer: str) -> str:
    """Agent tool that finishes the current turn with a final answer.

    This is the Agent-facing entry point. It is registered as the
    ``finish_task`` tool, so the Agent can call it directly.

    Args:
        final_answer: Final answer returned to the caller.

    Returns:
        The final answer unchanged.
    """
    return _final_answer_result(final_answer)


def finish_task_by_loop(final_answer: str) -> str:
    """Finish a turn when the Agent loop itself decides the turn is complete.

    Internal use only: the Agent loop calls this function directly and it is
    never registered as a tool, so the Agent cannot invoke it. Agent-initiated
    completion must go through ``finish_task_by_agent`` instead.

    Args:
        final_answer: Final answer returned to the caller.

    Returns:
        The final answer unchanged.
    """
    return _final_answer_result(final_answer)


TOOLS = {}

FLAG_TOOL_ENABLED = False

PROMPT = prompt_tool.read_prompt("work_mode/sop/collaboration.md")
