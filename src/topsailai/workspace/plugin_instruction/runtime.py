"""Read-only Instructions for the current Agent's public Runtime Data."""

from __future__ import annotations

import re
from typing import Any

from topsailai.workspace.plugin_instruction.base import arguments
from topsailai.workspace.plugin_instruction.base.cache import get_ai_agent


_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
_DISPLAY_VALUE_FIELDS = (
    "phase",
    "failed_attempts",
    "next_retry_number",
    "threshold",
    "last_error_category",
    "dropped_total",
    "delivered_total",
)
_MAX_DISPLAY_VALUE_LENGTH = 120
_NO_RUNTIME = "No active Agent runtime."


def _get_runtime_data_store():
    """Return the current Agent's Runtime Data Store when available."""
    agent = get_ai_agent()
    runtime = getattr(agent, "runtime", None) if agent is not None else None
    return getattr(runtime, "runtime_data", None) if runtime is not None else None


def _valid_key(key: Any) -> bool:
    """Return whether a value is one exact namespaced runtime-state key."""
    return isinstance(key, str) and _KEY_PATTERN.fullmatch(key) is not None


def _display_label(field: str) -> str:
    """Convert one approved payload field to a human-readable label."""
    return field.replace("_", " ").capitalize()


def _display_value(value: Any) -> str:
    """Render one approved scalar value within a fixed character bound."""
    text = str(value).replace("\r", " ").replace("\n", " ")
    if len(text) > _MAX_DISPLAY_VALUE_LENGTH:
        return text[:_MAX_DISPLAY_VALUE_LENGTH] + "..."
    return text


def _format_value(value: Any) -> list[str]:
    """Render only approved diagnostic fields from one public payload."""
    if not isinstance(value, dict):
        return []
    return [
        f"  {_display_label(field)}: {_display_value(value[field])}"
        for field in _DISPLAY_VALUE_FIELDS
        if field in value and isinstance(value[field], (str, int, float, bool))
    ]


def _format_active(snapshot) -> list[str]:
    """Format one detached active snapshot without internal ownership data."""
    lines = [snapshot.key, f"  Revision: {snapshot.revision}"]
    lines.extend(_format_value(snapshot.value))
    lines.append(f"  Updated at ms: {snapshot.updated_at_ms}")
    return lines


def _format_history(snapshot) -> list[str]:
    """Format one detached settled snapshot without internal ownership data."""
    lines = [snapshot.key, f"  Outcome: {_display_value(snapshot.outcome)}"]
    lines.extend(_format_value(snapshot.value))
    lines.extend((
        f"  Revision: {snapshot.revision}",
        f"  Settled at ms: {snapshot.settled_at_ms}",
    ))
    return lines


_JSON_PARAM = arguments.JSON_PARAM
_USAGE_UNKNOWN_PARAMETER = arguments.USAGE_UNKNOWN_PARAMETER
_USAGE_TOO_MANY_ARGUMENTS = arguments.USAGE_TOO_MANY_ARGUMENTS
_USAGE_MISSING_KEY = arguments.USAGE_MISSING_KEY


_json_dump = arguments.json_dump
_error_response = arguments.error_response


def _invalid_key(json_enabled: bool) -> str:
    """Render the invalid-key contract in the requested output format."""
    if json_enabled:
        return _json_dump({"ok": False, "error": "invalid_key"})
    return "Invalid runtime state key."


def _no_runtime(json_enabled: bool) -> str:
    """Render the no-Agent contract in the requested output format."""
    if json_enabled:
        return _json_dump({"ok": False, "error": "no_runtime"})
    return _NO_RUNTIME


def _not_found(key: str, json_enabled: bool) -> str:
    """Render the not-found contract without disclosing private state."""
    if json_enabled:
        return _json_dump({"ok": False, "error": "not_found", "key": key})
    return f"Runtime state not found: {key}"


def _public_value(value: Any) -> dict:
    """Return only approved diagnostic fields from one public payload."""
    if not isinstance(value, dict):
        return {}
    return {
        field: value[field]
        for field in _DISPLAY_VALUE_FIELDS
        if field in value and isinstance(value[field], (str, int, float, bool))
    }


def _active_entry(snapshot) -> dict:
    """Build one active JSON entry without internal ownership data."""
    return {
        "key": snapshot.key,
        "revision": snapshot.revision,
        "updated_at_ms": snapshot.updated_at_ms,
        "value": _public_value(snapshot.value),
    }


def _history_entry(snapshot) -> dict:
    """Build one settled JSON entry without internal ownership data."""
    return {
        "key": snapshot.key,
        "outcome": snapshot.outcome,
        "revision": snapshot.revision,
        "settled_at_ms": snapshot.settled_at_ms,
        "value": _public_value(snapshot.value),
    }


def _normalize_arguments(
    args: tuple,
    kwargs: dict,
    *,
    allow_key: bool,
    key_required: bool,
) -> tuple[str | None, bool, str | None]:
    """Resolve the optional key and the `json` flag from either argument form.

    Returns:
        A `(key, json_enabled, error)` triple. `error` is a stable token when the
        arguments are unusable, and `None` otherwise.
    """
    segments, error = arguments.split_named_parameters(args, kwargs)
    if error:
        return None, False, error

    # Resolve the output format first so every later error uses that format.
    json_enabled = arguments.resolve_json_flag(segments)

    key = None
    positional = []
    for name, value in segments:
        if name == _JSON_PARAM:
            continue
        if name is None:
            positional.append(value)
        elif name == "key" and allow_key:
            key = value
        else:
            return None, json_enabled, _USAGE_UNKNOWN_PARAMETER

    if positional:
        if key is not None or not allow_key or len(positional) > 1:
            return None, json_enabled, _USAGE_TOO_MANY_ARGUMENTS
        key = positional[0]

    if key_required and key is None:
        return None, json_enabled, _USAGE_MISSING_KEY
    return key, json_enabled, None


def show_runtime(*args, **kwargs) -> str:
    """Show all active public Runtime Data for the current Agent."""
    _, json_enabled, error = _normalize_arguments(
        args, kwargs, allow_key=False, key_required=False,
    )
    if error:
        return _error_response(error, "Usage: /runtime [json=1]", json_enabled)
    store = _get_runtime_data_store()
    if store is None:
        return _no_runtime(json_enabled)
    snapshots = store.snapshot(public_only=True)
    if json_enabled:
        return _json_dump({
            "ok": True,
            "active": [_active_entry(snapshot) for snapshot in snapshots],
        })
    if not snapshots:
        return "No active runtime states."
    lines = ["Active runtime states:"]
    for snapshot in snapshots:
        lines.extend(("", *_format_active(snapshot)))
    return "\n".join(lines)


def get_runtime(*args, **kwargs) -> str:
    """Show one active public Runtime Data state by exact key."""
    key, json_enabled, error = _normalize_arguments(
        args, kwargs, allow_key=True, key_required=True,
    )
    if error:
        return _error_response(
            error, "Usage: /runtime.get <key> [json=1]", json_enabled,
        )
    if not _valid_key(key):
        return _invalid_key(json_enabled)
    store = _get_runtime_data_store()
    if store is None:
        return _no_runtime(json_enabled)
    snapshot = store.get(key, public_only=True)
    if snapshot is None:
        return _not_found(key, json_enabled)
    if json_enabled:
        return _json_dump({"ok": True, "active": _active_entry(snapshot)})
    return "\n".join(_format_active(snapshot))


def show_runtime_history(*args, **kwargs) -> str:
    """Show bounded public Runtime Data history, optionally by exact key."""
    key, json_enabled, error = _normalize_arguments(
        args, kwargs, allow_key=True, key_required=False,
    )
    if error:
        return _error_response(
            error, "Usage: /runtime.history [key] [json=1]", json_enabled,
        )
    if key is not None and not _valid_key(key):
        return _invalid_key(json_enabled)
    store = _get_runtime_data_store()
    if store is None:
        return _no_runtime(json_enabled)
    snapshots = store.history(key, public_only=True)
    if json_enabled:
        return _json_dump({
            "ok": True,
            "history": [_history_entry(snapshot) for snapshot in snapshots],
        })
    if not snapshots:
        return "No runtime state history."
    lines = ["Runtime state history:"]
    for snapshot in snapshots:
        lines.extend(("", *_format_history(snapshot)))
    return "\n".join(lines)


_STATIC_DATA_USAGE = "Usage: /runtime.static-data [json=1]"


def _count_items(value: Any) -> int:
    """Return the length of a directly readable collection, or `0`."""
    if value is None:
        return 0
    try:
        return len(value)
    except TypeError:
        return 0


def _read_attr(obj: Any, name: str, default: Any = None) -> Any:
    """Read one plain attribute without invoking any computation."""
    if obj is None:
        return default
    value = getattr(obj, name, default)
    return default if value is None else value


def _format_count(value: Any) -> str:
    """Render one directly read numeric fact without assuming its type."""
    if isinstance(value, bool) or not isinstance(value, int):
        return str(value)
    return f"{value:,}"


def _static_data_payload(ctx_runtime_data=None) -> dict | None:
    """Build the directly readable fact set exactly once.

    Plain attributes, collection lengths, and the process-owned session timing
    snapshot are allowed here. Token counting, watermark classification and every
    other expensive derived value belong to `/agent.tokens`.

    Returns:
        The shared payload, or `None` when no Agent is bound.
    """
    agent = getattr(ctx_runtime_data, "ai_agent", None) or get_ai_agent()
    if not agent:
        return None

    session_id = _read_attr(ctx_runtime_data, "session_id", "")
    llm_model = _read_attr(agent, "llm_model")
    tool_stat = _read_attr(_read_attr(agent, "runtime"), "tool_stat")
    session_runtime = _read_attr(ctx_runtime_data, "session_runtime")
    runtime_snapshot = session_runtime.snapshot() if session_runtime is not None else {
        "started_at": None,
        "active_seconds": 0.0,
        "waiting_seconds": 0.0,
        "state": "not_started",
        "turn_count": 0,
        "turn_started_at": None,
        "current_turn_seconds": 0.0,
    }

    return {
        "ok": True,
        "session": {
            "id": session_id,
            "ephemeral": not session_id,
            "runtime": {
                field: runtime_snapshot[field]
                for field in (
                    "started_at", "active_seconds", "waiting_seconds",
                    "state", "turn_count", "turn_started_at",
                    "current_turn_seconds",
                )
            },
        },
        "model": {
            "name": _read_attr(llm_model, "model_name", "unavailable"),
            "max_tokens": _read_attr(llm_model, "max_tokens", 0),
        },
        "agent2llm": {"messages": _count_items(_read_attr(agent, "messages"))},
        "user2agent": {
            "messages": _count_items(_read_attr(ctx_runtime_data, "messages")),
        },
        "tools": {"available": _count_items(_read_attr(agent, "available_tools"))},
        "tool_calls": {"total": _read_attr(tool_stat, "total_calls", 0)},
    }


def _format_static_data(payload: dict) -> str:
    """Render the shared static-data payload as human-readable text."""
    session = payload["session"]
    model = payload["model"]
    lines = [
        f"Session: {session['id'] or '(ephemeral/unsaved session)'}",
        f"Session runtime state: {session['runtime']['state']}",
        f"Session active seconds: {session['runtime']['active_seconds']}",
        f"Session waiting seconds: {session['runtime']['waiting_seconds']}",
        f"Session turn count: {session['runtime']['turn_count']}",
        f"Session turn started at: {session['runtime']['turn_started_at'] or '(no active turn)'}",
        f"Session current turn seconds: {session['runtime']['current_turn_seconds']}",
        f"Model: {model['name']}",
        f"Model maximum tokens: {_format_count(model['max_tokens'])}",
        "",
        "Agent2LLM:",
        f"  Messages: {payload['agent2llm']['messages']}",
        "",
        "User2Agent:",
        f"  Messages: {payload['user2agent']['messages']}",
        "",
        "Tools:",
        f"  Available: {payload['tools']['available']}",
        f"  Total calls: {payload['tool_calls']['total']}",
    ]
    return "\n".join(lines)


def static_data(ctx_runtime_data=None, *args, **kwargs) -> str:
    """Report directly readable facts without computing any derived value.

    Usage::

        /runtime.static-data
        /runtime.static-data json=1

    The text and JSON renderings both consume `_static_data_payload()`, so the
    two formats cannot disagree and no fact is derived twice.
    """
    _, json_enabled, error = _normalize_arguments(
        args, kwargs, allow_key=False, key_required=False,
    )
    if error:
        return _error_response(error, _STATIC_DATA_USAGE, json_enabled)
    payload = _static_data_payload(ctx_runtime_data)
    if payload is None:
        return _no_runtime(json_enabled)
    if json_enabled:
        return _json_dump(payload)
    return _format_static_data(payload)


INSTRUCTIONS = {
    "runtime": show_runtime,
    "get": get_runtime,
    "history": show_runtime_history,
}
