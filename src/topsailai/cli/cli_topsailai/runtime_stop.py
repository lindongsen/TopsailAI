"""Stop one exact agent process selected by session identity and PID.

Author: DawsonLin

``topsailai runtime stop`` performs the same termination ``workspace kill``
performs, but selects the target with the two selectors the runtime scope
already uses: a session identity and a PID. The evidence chain is not
reimplemented here. Candidate collection, identity verification, pidfd binding
and the classified failure vocabulary all come from ``workspace_kill_cli``, so
the two commands cannot disagree about which process is authorized or how a
signal is delivered.

The PID is matched only among verified candidates of the requested session. A
session and its task child share one session identity, so a PID alone does not
prove which session the caller meant; a PID that belongs to another session is
reported as ``pid_mismatch`` instead of being signalled.
"""

from __future__ import annotations

import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from cli_topsailai.agent_launch_process import _process_identity
from cli_topsailai.log_files import discover_log_files, is_process_holding_file
from cli_topsailai.runtime_target import _valid_session
from cli_topsailai.workspace_kill_cli import (
    WorkspaceKillError,
    _kill_error_message,
    _kill_failure_exit_code,
    _resolve_target_by_pid,
    _signal_bound,
)
from cli_topsailai.workspace_receipt import emit_failure, emit_receipt, new_receipt

#: Task subdirectory holding session stdout files and control sockets.
TASK_SUBDIR = "workspace/task"


@dataclass(frozen=True)
class RuntimeStopRequest:
    """Describe one termination request for an exact agent instance.

    Both selectors are required: the session identity proves which session the
    caller meant and the PID selects which of its agents to stop. A session may
    run several agents, so neither selector alone names one process.
    """

    session_id: str
    pid: int


def _success_message(binding_name: str) -> str:
    """State the guarantee actually obtained, never a stronger one."""
    if binding_name == "pidfd":
        return ("SIGTERM submitted through a pidfd bound to the verified "
                "process instance; exit is not confirmed")
    return ("SIGTERM submitted after re-verifying the process identity; "
            "a residual PID-reuse race remains and exit is not confirmed")


def run_stop(
    session_id: str,
    pid: int,
    home: str,
    json_mode: bool,
    *,
    discover: Callable[[str], list] = discover_log_files,
    identity_probe: Callable = _process_identity,
    absence_probe: Optional[Callable] = None,
    relation_probe: Callable = is_process_holding_file,
    bound_signal_sender: Callable = _signal_bound,
) -> int:
    """Signal one verified agent instance and return the command exit status.

    Args:
        session_id: Display session identity the caller named.
        pid: Exact PID to stop, which must belong to that session.
        home: Absolute ``TOPSAILAI_HOME`` directory.
        json_mode: Emit one JSON receipt instead of a text line.
        discover: Discovery seam, defaulting to the shared log-file scan.
        identity_probe: Process start-token probe used to bind the instance.
        absence_probe: Probe that distinguishes "gone" from "unverifiable".
        relation_probe: Probe that proves the process still holds its file.
        bound_signal_sender: Signal delivery seam, pidfd preferred.

    Returns:
        ``0`` when the signal was submitted, ``2`` for an invalid identifier,
        ``3`` when the target was rejected, ``4`` when delivery failed, or ``5``
        when the platform cannot signal a verified instance safely.
    """
    if not _valid_session(session_id):
        if json_mode:
            emit_failure("stop", 2, "usage_error", "Invalid session identifier",
                         session_id=session_id, pid=pid)
        else:
            print("[ERROR] Invalid session identifier", file=sys.stderr)
        return 2

    target = None
    binding = None
    try:
        task_dir = str(Path(home).resolve() / TASK_SUBDIR)
        rows = discover(task_dir)
        if absence_probe is None:
            from cli_topsailai.agent_launch_process import _process_absent
            absence_probe = _process_absent
        target = _resolve_target_by_pid(
            session_id, pid, rows,
            identity_probe=identity_probe, absence_probe=absence_probe,
            relation_probe=relation_probe,
        )
        binding = bound_signal_sender(target, signal.SIGTERM)
    except WorkspaceKillError as error:
        error_code = str(error)
        exit_code = _kill_failure_exit_code(error_code)
        message = _kill_error_message(error_code)
        if json_mode:
            emit_failure("stop", exit_code, error_code, message,
                         session_id=session_id,
                         pid=target.pid if target is not None else pid)
        else:
            print(f"[ERROR] Cannot stop session {session_id}: {message}",
                  file=sys.stderr)
        return exit_code
    except OSError as error:
        detail = f"{type(error).__name__}: {error}"
        if json_mode:
            emit_failure("stop", 4, "signal_failed", detail,
                         session_id=session_id,
                         pid=target.pid if target is not None else pid)
        else:
            print(f"[ERROR] Cannot stop session {session_id}: {detail}",
                  file=sys.stderr)
        return 4

    # A sender seam may return a non-string value; only a real binding name is
    # reported, so the receipt never claims a guarantee it did not obtain.
    binding_name = binding if isinstance(binding, str) else "unknown"
    message = _success_message(binding_name)
    if json_mode:
        receipt = new_receipt("stop", session_id=session_id, pid=target.pid)
        receipt.update(
            ok=True, exit_code=0, delivery_state="signal_sent",
            message=message,
            response={
                "signal": "SIGTERM", "signal_number": int(signal.SIGTERM),
                "generation": target.generation, "exit_confirmed": False,
                "binding": binding_name,
            },
        )
        emit_receipt(receipt)
        return 0
    print(
        f"[INFO] SIGTERM sent to session={session_id}, PID={target.pid}, "
        f"generation={target.generation}, binding={binding_name}; "
        f"process exit is not confirmed."
    )
    return 0
