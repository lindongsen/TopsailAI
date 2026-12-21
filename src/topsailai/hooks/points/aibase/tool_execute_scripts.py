"""Environment bridge for operator-configured tool-execute Hook scripts.

Author: DawsonLin

A Script child receives no argv and its stdin is closed, so the environment is
the only channel from a tool-execute Hook Point to an operator Script. This
helper turns one already-bounded payload into the environment values that the
bundled ``run_hook_scripts`` Modules hand to ``hook_tool.call_hook_scripts``.

Redaction and truncation belong to ``tool_execute_payloads``: every value here
is serialized from the payload the builder already masked and bounded, so the
bridge never sees the live argument objects and cannot leak a credential the
builder replaced with ``***``. ``hook_tool.call_hook_scripts`` owns the single
byte budget for every value it hands to a child process.
"""

import json

from topsailai.logger.log_chat import logger

TOOL_NAME_ENV = "TOPSAILAI_TOOL_NAME"
ARGUMENT_COUNT_ENV = "TOPSAILAI_TOOL_ARGUMENT_COUNT"
ARGUMENT_VALUES_ENV = "TOPSAILAI_TOOL_ARGUMENT_VALUES"
DURATION_ENV = "TOPSAILAI_TOOL_DURATION_SEC"
ERROR_CATEGORY_ENV = "TOPSAILAI_TOOL_ERROR_CATEGORY"


def build_script_env(payload):
    """Return the environment values for one tool-execute payload."""
    env = {
        TOOL_NAME_ENV: _text(payload.get("tool_name")),
        ARGUMENT_COUNT_ENV: _text(payload.get("argument_count")),
        ARGUMENT_VALUES_ENV: _encoded(payload.get("argument_values")),
    }
    duration = payload.get("duration_sec")
    if type(duration) in (int, float):
        env[DURATION_ENV] = _text(duration)
    category = payload.get("error_category")
    if type(category) is str and category:
        env[ERROR_CATEGORY_ENV] = category
    return env


def _text(value):
    """Render one scalar payload field as an environment string."""
    if value is None:
        return ""
    if type(value) is str:
        return value
    if type(value) in (int, float):
        return str(value)
    return ""


def _encoded(value):
    """Serialize one already-sanitized mapping without raising."""
    if type(value) is not dict:
        return "{}"
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except Exception:
        logger.warning("tool_execute_script_env_encode_failed", exc_info=True)
        return "{}"


__all__ = [
    "build_script_env",
    "TOOL_NAME_ENV",
    "ARGUMENT_COUNT_ENV",
    "ARGUMENT_VALUES_ENV",
    "DURATION_ENV",
    "ERROR_CATEGORY_ENV",
]
