"""Append-only terminal summaries for AI Core sessions.

Author: DawsonLin
"""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from topsailai.logger import logger
from topsailai.utils.file_tool import ctxm_file_lock
from topsailai.workspace.folder_constants import FOLDER_WORKSPACE_STATS

SUMMARY_FILE_NAME = "sessions.stats.jsonl"


def _non_negative_int(value):
    """Normalize a summary counter without accepting booleans."""
    return value if type(value) is int and value >= 0 else 0


def _summary_endpoint(value):
    """Return a URL endpoint without credentials, query, or fragment."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        parsed = urlsplit(value)
        if not parsed.scheme or not parsed.hostname:
            return ""
        host = parsed.hostname
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port is not None else ""
    except ValueError:
        return ""
    return urlunsplit((parsed.scheme, host + port, parsed.path, "", ""))


def build_session_summary(ctx_runtime_data, ai_agent, runtime_snapshot):
    """Build one terminal summary from runtime, session, and model owners."""
    model = getattr(ai_agent, "llm_model", None)
    model_config = getattr(model, "model_config", {}) or {}
    endpoint = model_config.get("api_base") if isinstance(model_config, dict) else ""
    if not endpoint:
        getter = getattr(model, "get_api_base", None)
        try:
            endpoint = getter("") if callable(getter) else ""
        except Exception:
            logger.warning("Cannot read terminal session endpoint", exc_info=True)
            endpoint = ""
    session_data = getattr(ctx_runtime_data, "session_data", None)
    prompt_tokens = _non_negative_int(getattr(session_data, "total_tokens", 0))
    completion_tokens = _non_negative_int(
        getattr(session_data, "total_completion_tokens", 0)
    )
    record = {
        "session_id": getattr(ctx_runtime_data, "session_id", "") or "",
        "endpoint": _summary_endpoint(endpoint),
        "project_workspace": (
            getattr(session_data, "project_workspace", "") or ""
        ),
        "model_name": getattr(model, "model_name", "") or "",
    }
    for field in (
        "started_at", "ended_at", "wall_seconds", "active_seconds",
        "waiting_seconds", "turn_count",
    ):
        record[field] = runtime_snapshot.get(field)
    record["llm_requests"] = _non_negative_int(
        getattr(session_data, "llm_request_count", 0)
    )
    record["tokens"] = prompt_tokens + completion_tokens
    return record


def summary_path(*, directory=None) -> Path:
    """Return the shared append-only session summary path."""
    root = Path(FOLDER_WORKSPACE_STATS if directory is None else directory)
    if not root.is_absolute():
        raise ValueError("session summary directory must be absolute")
    return root / SUMMARY_FILE_NAME


def append_session_summary(record: dict, *, directory=None) -> Path:
    """Append exactly one framed JSON record without rewriting older lines."""
    if not isinstance(record, dict):
        raise ValueError("session summary record must be an object")
    line = (
        json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")
    path = summary_path(directory=directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with ctxm_file_lock(str(lock_path), mode="a"):
        with path.open("ab", buffering=0) as stream:
            remaining = memoryview(line)
            while remaining:
                written = stream.write(remaining)
                if written is None or written <= 0 or written > len(remaining):
                    raise OSError("invalid session summary short write")
                remaining = remaining[written:]
            os.fsync(stream.fileno())
    return path
