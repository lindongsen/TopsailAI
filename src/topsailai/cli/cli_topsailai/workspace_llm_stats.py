"""Collect live per-agent LLM request statistics for workspace rows.

Author: DawsonLin
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List

from cli_topsailai import workspace_runtime

DEFAULT_MAX_WORKERS = 20
DEFAULT_TIMEOUT = 2.0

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
    """Build one explicit unavailable snapshot without inventing metrics."""
    return {"state": "unavailable", "reason": reason,
            "pid": pid, "is_task": is_task}


def _collect_one(row: Dict[str, Any], task_dir: str, timeout: float,
                 sender, pid: int | None, is_task: bool) -> Dict[str, Any]:
    """Query the exact process that owns one workspace row."""
    from cli_topsailai.runtime_control import ControlDeliveryError, build_socket_path

    session_id = workspace_runtime._file_session_id(row.get("session_id"))
    if session_id is None or pid is None:
        return _failure("unsupported_row", pid, is_task)
    socket_path = build_socket_path(task_dir, session_id, str(pid))
    if not workspace_runtime._is_socket(socket_path):
        return _failure("endpoint_missing", pid, is_task)
    try:
        result = sender(
            socket_path, "get_llm_request_stats", {}, timeout=timeout,
        )
    except ControlDeliveryError as exc:
        state = _STATE_BY_ERROR_CODE.get(exc.error_code, "unavailable")
        snapshot = _failure(exc.error_code, pid, is_task)
        snapshot["state"] = state
        return snapshot
    except Exception:
        return _failure("internal_error", pid, is_task)
    response = getattr(result, "response", None)
    payload = response.get("result") if isinstance(response, dict) else None
    if not isinstance(payload, dict) or payload.get("state") not in (
            "available", "unavailable"):
        return _failure("invalid_payload", pid, is_task)
    snapshot = dict(payload)
    snapshot["pid"] = pid
    snapshot["is_task"] = is_task
    return snapshot


def collect_workspace_llm_request_stats(
    rows: List[Dict[str, Any]],
    task_dir: str,
    *,
    max_workers: int = DEFAULT_MAX_WORKERS,
    timeout: float = DEFAULT_TIMEOUT,
    sender=None,
) -> Dict[str, Dict[str, Any]]:
    """Collect one bounded live LLM snapshot for each listed process."""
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
                snapshot = future.result()
            except Exception:
                snapshot = _failure("internal_error", pid, is_task)
            for row in grouped_rows:
                filename = row.get("filename")
                if isinstance(filename, str) and filename:
                    collected[filename] = dict(snapshot)
    return collected
