"""Agent-loop turn-completion Hook Point entry. Author: DawsonLin."""

from topsailai.hooks.points.aibase.before_finish_task.point import NAME, POINT


def hook__aibase__before__finish_task(**payload):
    """Forward detached metadata to the direct-entry executor.

    Observation only: the returned report is ignored and the final answer is
    never rewritten, so a failing Hook cannot change or block completion.
    """
    from topsailai.hooks import invoke_hook_point

    try:
        return invoke_hook_point(NAME, **payload)
    except (
        __import__("topsailai.ai_base.exception", fromlist=["HardInterruptError"]).HardInterruptError,
        __import__("topsailai.ai_base.llm_control.control_runtime", fromlist=["LLMRequestedRetryError"]).LLMRequestedRetryError,
    ):
        raise
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Finish task Hook failed point=%s final_answer_length=%s",
            NAME, payload.get("final_answer_length"),
        )
        return None


__all__ = ["NAME", "POINT", "hook__aibase__before__finish_task"]
