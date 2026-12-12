"""
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-08-13
  Purpose: Ask user for decision when task is blocked.
"""

import json
import math
import os
import sys
import threading
import time
from datetime import datetime
from typing import Callable

from topsailai.logger import logger
from topsailai.utils import env_tool, thread_local_tool
from topsailai.context.ctx_safe import truncate_text




# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------

def _parse_integer_seconds(value) -> int:
    """Parse a finite integer-second value without truncating fractions."""
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer timeout")
    timeout = float(value)
    if not math.isfinite(timeout) or not timeout.is_integer():
        raise ValueError("timeout must be a finite integer number of seconds")
    return int(timeout)


def _get_default_timeout() -> int | None:
    """Return default timeout from TOPSAILAI_HUMAN_DECISION_TIMEOUT.

    0 or unset means infinite (only honored with interactive TTY).
    """
    value = os.getenv("TOPSAILAI_HUMAN_DECISION_TIMEOUT", "0")
    try:
        timeout = _parse_integer_seconds(value)
        return timeout if timeout > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


_MAX_ANSWER_LENGTH_DEFAULT = 30000
_MAX_ANSWER_LENGTH_FALLBACK = 8000


def _get_max_answer_length() -> int:
    """Return max answer length from TOPSAILAI_HUMAN_DECISION_MAX_ANSWER_LENGTH.

    An unusable value (non-numeric, non-positive, or empty) falls back to one
    documented constant so the truncation cap never depends on how the value
    happened to be malformed.
    """
    value = os.getenv(
        "TOPSAILAI_HUMAN_DECISION_MAX_ANSWER_LENGTH", str(_MAX_ANSWER_LENGTH_DEFAULT)
    )
    try:
        n = int(value)
    except (TypeError, ValueError):
        return _MAX_ANSWER_LENGTH_FALLBACK
    return n if n > 0 else _MAX_ANSWER_LENGTH_FALLBACK


def _get_prompt_template() -> str:
    """Return custom prompt template from TOPSAILAI_HUMAN_DECISION_PROMPT_TEMPLATE."""
    return os.getenv("TOPSAILAI_HUMAN_DECISION_PROMPT_TEMPLATE", "").strip()


# ---------------------------------------------------------------------------
# Input resolution
# ---------------------------------------------------------------------------

def _resolve_input_funcs():
    """Resolve input functions in priority order.

    Returns:
        tuple[Callable|None, Callable|None]: (with_timeout_func, plain_func)
    """
    with_timeout = thread_local_tool.get_agent_runtime_input_with_timeout()
    plain = thread_local_tool.get_agent_runtime_input()
    return with_timeout, plain


def _has_usable_input_source(with_timeout, plain) -> bool:
    """Check whether any usable input source exists."""
    if with_timeout or plain:
        return True
    if not env_tool.is_interactive_mode():
        return False
    try:
        return sys.stdin.isatty()
    except Exception:
        return False


def _is_sub_agent_context() -> bool:
    """Detect sub-agent / deep-recursion context via agent depth counter."""
    depth = thread_local_tool.get_thread_var(thread_local_tool.KEY_AGENT_DEEP, 0) or 0
    return depth > 1


def _read_with_timeout(read_fn, timeout, *args):
    """Run ``read_fn`` in a daemon thread and enforce a deadline.

    Returns the reader result, or ``None`` when the deadline expires.
    When ``timeout`` is falsy (None or <= 0), reads synchronously without limit.
    Exceptions raised by ``read_fn`` propagate to the caller.
    """
    if timeout is None or timeout <= 0:
        return read_fn(*args)

    box = {}

    def runner():
        try:
            box["value"] = read_fn(*args)
        except BaseException as exc:  # pragma: no cover - defensive
            box["error"] = exc

    t = threading.Thread(target=runner, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return None
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ---------------------------------------------------------------------------
# Prompt rendering
# ---------------------------------------------------------------------------

def _render_options(options: list[str]) -> str:
    """Render the numbered option menu with 1-based labels."""
    lines = []
    for i, opt in enumerate(options, start=1):
        lines.append(f"  {i}) {opt}")
    return "\n".join(lines)


def _build_prompt(
    question: str,
    options: list[str] | None,
    default: str | None,
) -> str:
    """Build the full prompt string shown to the user."""
    template = _get_prompt_template()
    display_options = list(options or [])
    opts_text = _render_options(display_options) if display_options else ""

    if template:
        try:
            rendered = template.format(
                question=question,
                options=opts_text,
                default=default or "",
            )
        except (KeyError, IndexError, ValueError, AttributeError) as exc:
            # A malformed template must not escape as an exception: the tool
            # contract is to degrade, and the Human would otherwise never see
            # the question at all. Fall through to the built-in rendering.
            logger.warning(
                "[human_tool] Ignoring unusable TOPSAILAI_HUMAN_DECISION_PROMPT_TEMPLATE "
                "(%s: %s); falling back to built-in rendering.",
                type(exc).__name__,
                exc,
            )
        else:
            if rendered.strip():
                return rendered.strip()
            logger.warning(
                "[human_tool] TOPSAILAI_HUMAN_DECISION_PROMPT_TEMPLATE rendered an empty "
                "prompt; falling back to built-in rendering."
            )

    header = f"\n[Blocked Task] {question}"
    parts = [header]
    if opts_text:
        parts.append("Options:")
        parts.append(opts_text)
    suffix = ""
    if default:
        suffix = f" (default: {default})"
    if display_options:
        choice_hint = f"Enter your choice [1..{len(display_options)}] or your own opinion"
        parts.append(f"{choice_hint}, or type '/cancel' to abort{suffix}: ")
    else:
        parts.append(f"Your answer (type '/cancel' to abort){suffix}: ")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Answer normalization & validation
# ---------------------------------------------------------------------------

_CANCEL_WORDS = {"/cancel"}


def _normalize_answer(raw: str) -> str:
    """Strip whitespace and normalize newlines."""
    return raw.strip().rstrip("\n")


def _match_option(answer: str, options: list[str]) -> int:
    """Try to match an answer against provided options.

    Returns the 1-based option number on match, -1 otherwise.
    """
    if not options:
        return -1
    try:
        idx = int(answer)
        if 1 <= idx <= len(options):
            return idx
    except (ValueError, TypeError):
        pass
    lower = answer.lower()
    for i, opt in enumerate(options, start=1):
        if opt.lower() == lower:
            return i
    return -1


def _validate_and_resolve(
    raw: str,
    options: list[str] | None,
    default: str | None,
) -> tuple[str, int]:
    """Resolve an answer while preserving optional option matching.

    Returns:
        tuple[str, int]: (answer, option_index) where ``option_index`` is the
        1-based option number, or ``-1`` when no option matched.
    """
    answer = _normalize_answer(raw)
    if not answer and default:
        return default, -1
    if options:
        idx = _match_option(answer, options)
        if idx >= 1:
            return options[idx - 1], idx
    return answer, -1


# ---------------------------------------------------------------------------
# Core ask function
# ---------------------------------------------------------------------------


def _resolve_timeout_seconds(value: int | str | None) -> tuple[int | None, str | None]:
    """Resolve finite integer seconds or return its validation reason."""
    if value is None:
        return _get_default_timeout(), None
    if isinstance(value, str) and not value.strip():
        return None, "invalid_timeout_seconds"
    try:
        timeout = _parse_integer_seconds(value)
    except (TypeError, ValueError, OverflowError):
        return None, "invalid_timeout_seconds"
    return (timeout if timeout > 0 else None), None


def _resolve_options(value: list[str] | str | None) -> tuple[list[str] | None, str | None]:
    """Resolve an option list, also accepting a JSON-array string, or its failure reason.

    Returns:
        tuple[list[str] | None, str | None]: (options, reason); ``None`` options mean not provided.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None, "invalid_options"
    if not isinstance(value, list) or not all(isinstance(option, str) for option in value):
        return None, "invalid_options"
    return value, None


def _validate_request(
    question: str,
    options: list[str] | str | None,
    timeout_seconds: int | str | None,
    default: str | None,
) -> tuple[str | None, list[str] | None, int | None]:
    """Validate arguments and return reason plus normalized runtime values."""
    if not isinstance(question, str) or not question.strip():
        return "invalid_question", None, None
    effective_options, reason = _resolve_options(options)
    if reason is not None:
        return reason, None, None
    if default is not None and not isinstance(default, str):
        return "invalid_default", None, None
    effective_timeout, reason = _resolve_timeout_seconds(timeout_seconds)
    if reason is not None:
        return reason, None, None
    return None, effective_options, effective_timeout


def ask_decision(
    question: str,
    options: list[str] | None = None,
    timeout_seconds: int | str | None = None,
    default: str | None = None,
) -> dict:
    """Ask the user for a decision when the current task is blocked.

    Args:
        question: Required. The blocking question presented to the user.
        options: Optional predefined choices, as a list or a JSON-array string; the user may pick a 1-based option number or matching text, and custom free-text answers are always accepted.
        timeout_seconds: Integer seconds to wait; a value <= 0 waits indefinitely.
        default: Fallback answer used on timeout/no-input/cancellation.

    Returns:
        dict: Always a dictionary, never an exception. Keys are ``status``,
        ``answer``, ``option_index``, ``elapsed``, and ``asked_at``; an invalid
        request also carries ``reason``.

    Status values:
        ``answered``: The user replied; ``answer`` holds the reply and
        ``option_index`` is the matched 1-based option number or ``-1``.
        ``timeout``: No reply within the allowed window; ``answer`` holds
        ``default``.
        ``cancelled``: The user aborted with Ctrl+C, EOF, or ``/cancel``;
        ``answer`` holds ``default``.
        ``unavailable``: No usable input channel, or a nested sub-agent cannot
        prompt; ``answer`` holds ``default``.
        ``invalid_request``: An argument is invalid; ``answer`` holds
        ``default`` and ``reason`` names the invalid argument. Correct the
        arguments before retrying.
    """
    start = time.time()
    asked_at = datetime.fromtimestamp(start).isoformat(timespec="seconds")

    def build_result(status, answer=None, option_index=-1, reason=None):
        elapsed = int(time.time() - start)
        result = {
            "status": status,
            "answer": answer,
            "option_index": option_index,
            "elapsed": elapsed,
            "asked_at": asked_at,
        }
        if reason is not None:
            result["reason"] = reason
        return result

    invalid_reason, options, timeout_seconds = _validate_request(
        question, options, timeout_seconds, default
    )
    if invalid_reason is not None:
        return build_result("invalid_request", default, -1, invalid_reason)
    # Build the prompt before the degradation guards so that a decision the
    # Human can never see is still recorded on stdout. The Human decision for
    # this change is to echo it verbatim with a plain print(): print_info() is
    # gated by is_print_enabled(), which is false in the non-interactive case
    # that reaches these guards.
    prompt = _build_prompt(question, options, default)

    # Sub-agent guard: do not prompt nested agents.
    if _is_sub_agent_context():
        logger.info("[human_tool] Skipping ask_decision in sub-agent context.")
        print(prompt, flush=True)
        return build_result("unavailable", default, -1)

    # Non-interactive / no-stdin degradation.
    with_timeout, plain = _resolve_input_funcs()
    if not _has_usable_input_source(with_timeout, plain):
        logger.info("[human_tool] No usable input source; returning unavailable.")
        print(prompt, flush=True)
        return build_result("unavailable", default, -1)

    # Announce the decision prompt before reading the answer. A decision is the
    # one state where the agent is already blocked and has no other way to reach
    # the Human, so an operator notice must fire here exactly as it does for a
    # complete message and a confirmation. The call sits after both guards so a
    # sub-agent or a missing input source never announces a prompt nobody can
    # see. Only Exception is caught: invoke_hook_point restores control signals
    # as BaseException subclasses, and swallowing those would break a hard
    # interrupt or a requested retry. The prompt is not truncated here because
    # hook_tool.call_hook_scripts owns the single byte budget for every value it
    # hands to a child process.
    try:
        from topsailai.hooks.points.workspace.before_input_decision import (
            hook__workspace__before__input_decision,
        )

        hook__workspace__before__input_decision(tips=prompt)
    except Exception:
        logger.warning("[human_tool] before_input_decision hook failed", exc_info=True)

    # Try reading input through available channels.
    while True:
        raw_answer = None
        status = "answered"
        try:
            if with_timeout:
                raw_answer = with_timeout(prompt, timeout_seconds)
            elif plain:
                raw_answer = _read_with_timeout(plain, timeout_seconds, prompt)
            else:
                raw_answer = _read_with_timeout(input, timeout_seconds, prompt)
        except KeyboardInterrupt:
            status = "cancelled"
        except EOFError:
            status = "cancelled"
        except TimeoutError:
            status = "timeout"

        if status != "answered":
            return build_result(status, default, -1)

        if raw_answer is None:
            return build_result("timeout", default, -1)

        ans_raw = _normalize_answer(str(raw_answer))
        if not ans_raw:
            continue
        if ans_raw.lower() in _CANCEL_WORDS:
            return build_result("cancelled", default, -1)
        break

    final_answer, opt_idx = _validate_and_resolve(ans_raw, options, default)

    # Truncate long answers.
    max_len = _get_max_answer_length()
    if final_answer and len(final_answer) > max_len:
        final_answer = truncate_text(final_answer, max_len)

    return build_result("answered", final_answer, opt_idx)


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

PROMPT = """
## human_tool (ask_decision)

Use this tool when the current task becomes **blocked** and you need a
structured human decision to continue. Typical situations:

- Ambiguous requirements that must be clarified before proceeding.
- Missing authorization for a risky operation.
- Multiple mutually-exclusive branches where only one can proceed.
- Confirmation required before committing a destructive action.
"""

TOOLS = dict(
    ask_decision=ask_decision,
)

FLAG_TOOL_ENABLED = env_tool.is_interactive_mode()
