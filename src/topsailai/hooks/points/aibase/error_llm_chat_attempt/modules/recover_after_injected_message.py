"""Request one retry after injecting a recovery message for a failed attempt.

A content verdict such as a severe-repetition loop is not fixed by resending the
identical request, so the request must first be nudged with one additional
message. This Module returns a directive; the business caller decides whether to
adopt it. The category table in the configuration module is the extension point,
so a new LLM failure scenario needs no new Module.
"""

from topsailai.ai_base.llm_control.error_recovery import observe_error
from topsailai.hooks.result_contracts import HookDirective


def main(**payload):
    """Return a retry directive when this error category still has budget."""
    category = payload.get("error_category") or ""
    if not observe_error(payload.get("operation_id") or "", category):
        return None
    return HookDirective(
        inject_message="",
        request_retry=True,
        reason=f"recovery message injected after {category}",
    )


__all__ = ["main"]