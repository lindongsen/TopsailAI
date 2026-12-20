"""Detached tool-execution observation metadata. Author: DawsonLin."""

import json
import logging
import math

from topsailai.utils.print_tool import PRINT_STEP_SENSITIVE_ARG_KEYS

logger = logging.getLogger(__name__)

MAX_ARGUMENT_KEYS = 32
MAX_ARGUMENT_VALUES_BYTES = 8192
MAX_VALUE_STRING_CHARS = 512
MAX_VALUE_ITEMS = 32
MAX_VALUE_DEPTH = 3
MASKED_VALUE = "***"
TRUNCATED_VALUE = "<truncated>"


def build_tool_execute_payload(tool_func, args, tool_name):
    """Build detached metadata without invoking any Hook Point."""
    try:
        name = tool_name if tool_name is not None else getattr(tool_func, "__name__", None)
        name = name if type(name) is str else None
        keys = tuple(sorted(key for key in args if type(key) is str)) if type(args) is dict else ()
        return dict(tool_name=name, argument_count=len(args) if type(args) is dict else None,
                    argument_keys=keys, argument_values=_argument_values(args, keys))
    except Exception:
        logger.exception("Tool execution metadata preparation failed")
        return dict(tool_name=None, argument_count=None, argument_keys=(), argument_values={})


def _argument_values(args, keys):
    """Return a bounded, redacted copy of the string-keyed argument values."""
    if type(args) is not dict:
        return {}
    values = {}
    budget = MAX_ARGUMENT_VALUES_BYTES - 2
    for key in keys[:MAX_ARGUMENT_KEYS]:
        overhead = _encoded_size(key) + 2
        value = MASKED_VALUE if _is_sensitive_key(key) else _bounded_value(args[key], MAX_VALUE_DEPTH)
        size = _encoded_size(value)
        if overhead + size > budget:
            value = TRUNCATED_VALUE
            size = _encoded_size(value)
        if overhead + size > budget:
            break
        budget -= overhead + size
        values[key] = value
    return values


def _is_sensitive_key(key):
    """Return True when an argument name looks like it carries credentials."""
    lowered = key.lower()
    return any(word in lowered for word in PRINT_STEP_SENSITIVE_ARG_KEYS)


def _bounded_value(value, depth):
    """Return a JSON-safe copy of one value without formatting arbitrary objects."""
    if value is None or type(value) in (bool, int):
        return value
    if type(value) is float:
        return value if math.isfinite(value) else _type_marker(value)
    if type(value) is str:
        return value if len(value) <= MAX_VALUE_STRING_CHARS else TRUNCATED_VALUE
    if type(value) in (list, tuple):
        if depth <= 0:
            return _type_marker(value)
        items = [_bounded_value(item, depth - 1) for item in value[:MAX_VALUE_ITEMS]]
        if len(value) > MAX_VALUE_ITEMS:
            items.append(TRUNCATED_VALUE)
        return items
    if type(value) is dict:
        if depth <= 0:
            return _type_marker(value)
        keys = sorted(key for key in value if type(key) is str)[:MAX_VALUE_ITEMS]
        return {key: (MASKED_VALUE if _is_sensitive_key(key)
                      else _bounded_value(value[key], depth - 1)) for key in keys}
    return _type_marker(value)


def _type_marker(value):
    """Return a bounded class-name marker without calling str or repr."""
    try:
        name = type(value).__name__
    except Exception:
        return "<object>"
    return f"<{name}>" if type(name) is str and name else "<object>"


def _encoded_size(value):
    """Return the UTF-8 JSON size of one already-sanitized value."""
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                              allow_nan=False).encode("utf-8"))
    except Exception:
        return MAX_ARGUMENT_VALUES_BYTES + 1
