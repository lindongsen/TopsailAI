"""Named final provider-request before Hook Point. Author: DawsonLin."""

import logging
import sys

from topsailai.hooks.points.llm.before_request.point import NAME, POINT

logger = logging.getLogger(__name__)


def hook__llm__before__request():
    """Dispatch immediately before the provider request and isolate ordinary failures."""
    try:
        from topsailai.hooks import invoke_hook_point

        return invoke_hook_point(NAME)
    except Exception as error:
        try:
            logger.error(
                "LLM request observation failed point=%s category=%s",
                NAME,
                type(error).__name__,
                exc_info=False,
            )
        except Exception:
            try:
                sys.__stderr__.write("LLM request Hook diagnostic sink failed\n")
            except Exception:
                return "diagnostic_unavailable"
        return None


__all__ = ["NAME", "POINT", "hook__llm__before__request"]
