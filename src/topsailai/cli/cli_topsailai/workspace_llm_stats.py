"""Collect live per-agent statistics for workspace rows.

Author: DawsonLin
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

from cli_topsailai import workspace_runtime

DEFAULT_MAX_WORKERS = 20
DEFAULT_TIMEOUT = 2.0
STAT_KEYS = ("token_stat", "tool_stat", "llm_request_stat", "turn_stat")

_STATE_BY_ERROR_CODE = {
    "control_rejected": "unavailable",
    "timeout": "timeout",
    "endpoint_missing": "unavailable",
    "endpoint_invalid": "unavailable",
    "permission_denied": "unavailable",
    "unsupported_transport": "unavailable",
    "transport_error": "unavailable",
    "invalid_response": "unavailable",
}


def _failure(reason: str, pid: int | None, is_task: bool) -> Dict[str, Any]:
    """Build one explicit unavailable statistic block without inventing metrics."""
    return {"state": "unavailable", "reason": reason,
            "pid": pid, "is_task": is_task}


def _failed_bundle(reason: str, pid: int | None, is_task: bool) -> Dict[str, Any]:
    """Build one complete failed response while keeping each field independent."""
    return {key: _failure(reason, pid, is_task) for key in STAT_KEYS}


def _collect_one(row: Dict[str, Any], task_dir: str, timeout: float,
                 sender, pid: int | None, is_task: bool) -> Dict[str, Any]:
    """Query the exact process that owns one workspace row once."""
    from cli_topsailai.runtime_control import ControlDeliveryError, build_socket_path

    session_id = workspace_runtime._file_session_id(row.get("session_id"))
    if session_id is None or pid is None:
        return _failed_bundle("unsupported_row", pid, is_task)
    socket_path = build_socket_path(task_dir, session_id, str(pid))
    if not workspace_runtime._is_socket(socket_path):
        return _failed_bundle("endpoint_missing", pid, is_task)
    try:
        result = sender(socket_path, "get_agent_stats", {}, timeout=timeout)
    except ControlDeliveryError as exc:
        state = _STATE_BY_ERROR_CODE.get(exc.error_code, "unavailable")
        bundle = _failed_bundle(exc.error_code, pid, is_task)
        for snapshot in bundle.values():
            snapshot["state"] = state
        return bundle
    except Exception:
        return _failed_bundle("internal_error", pid, is_task)
    response = getattr(result, "response", None)
    payload = response.get("result") if isinstance(response, dict) else None
    if not isinstance(payload, dict) or set(payload) != set(STAT_KEYS):
        return _failed_bundle("invalid_payload", pid, is_task)
    bundle = {}
    for key in STAT_KEYS:
        value = payload.get(key)
        if not isinstance(value, dict) or value.get("state") not in (
                "available", "unavailable"):
            bundle[key] = _failure("invalid_payload", pid, is_task)
            continue
        bundle[key] = dict(value, pid=pid, is_task=is_task)
    return bundle


def collect_workspace_agent_stats(
    rows: List[Dict[str, Any]],
    task_dir: str,
    *,
    max_workers: int = DEFAULT_MAX_WORKERS,
    timeout: float = DEFAULT_TIMEOUT,
    sender=None,
) -> Dict[str, Dict[str, Any]]:
    """Collect one bounded complete snapshot for each listed process."""
    if not rows:
        return {}
    if sender is None:
        from cli_topsailai.runtime_control import send_to_control

        sender = send_to_control
    owners = {id(row): workspace_runtime._resolve_owner(row, task_dir) for row in rows}
    groups: Dict[tuple[Any, int | None], List[Dict[str, Any]]] = {}
    for row in rows:
        pid, _is_task = owners[id(row)]
        session_id = workspace_runtime._file_session_id(row.get("session_id"))
        groups.setdefault((session_id, pid), []).append(row)
    workers = max(1, min(int(max_workers), len(groups)))
    collected: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for grouped_rows in groups.values():
            representative = grouped_rows[0]
            pid, is_task = owners[id(representative)]
            future = pool.submit(
                _collect_one, representative, task_dir, timeout, sender,
                pid, is_task,
            )
            futures[future] = grouped_rows
        for future, grouped_rows in futures.items():
            representative = grouped_rows[0]
            pid, is_task = owners[id(representative)]
            try:
                bundle = future.result()
            except Exception:
                bundle = _failed_bundle("internal_error", pid, is_task)
            for row in grouped_rows:
                filename = row.get("filename")
                if isinstance(filename, str) and filename:
                    collected[filename] = {
                        key: dict(value) for key, value in bundle.items()
                    }
    return collected


def collect_workspace_llm_request_stats(
    rows: List[Dict[str, Any]], task_dir: str, **kwargs,
) -> Dict[str, Dict[str, Any]]:
    """Return the legacy LLM-only projection from complete per-process calls."""
    bundles = collect_workspace_agent_stats(rows, task_dir, **kwargs)
    return {
        filename: dict(bundle["llm_request_stat"])
        for filename, bundle in bundles.items()
    }
