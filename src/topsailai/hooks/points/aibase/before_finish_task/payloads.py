"""Detached metadata for the Agent-loop turn-completion Hook Point. Author: DawsonLin."""


def build_payload(*, final_answer):
    """Build bounded metadata without exposing the final answer text."""
    text = final_answer if isinstance(final_answer, str) else ""
    return {
        "final_answer_present": bool(text),
        "final_answer_length": len(text),
    }


__all__ = ["build_payload"]
