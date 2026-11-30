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

    ``graceful`` replaces the signal with the ``/exit`` message, which the agent
    consumes on its own input channel. It is a request for cooperation, not a
    termination, so it is refused unless both preconditions are observed.
    """

    session_id: str
    pid: int
    graceful: bool = False


def _success_message(binding_name: str) -> str:
    """State the guarantee actually obtained, never a stronger one."""
    if binding_name == "pidfd":
        return ("SIGTERM submitted through a pidfd bound to the verified "
                "process instance; exit is not confirmed")
    return ("SIGTERM submitted after re-verifying the process identity; "
            "a residual PID-reuse race remains and exit is not confirmed")


def _graceful_failure(error_code: str, message: str, target, json_mode: bool,
                      session_id: str) -> int:
    """Report one graceful refusal or delivery failure without claiming exit."""
    exit_code = _kill_failure_exit_code(error_code)
    if json_mode:
        emit_failure("stop", exit_code, error_code, message,
                     session_id=session_id,
                     pid=target.pid if target is not None else None)
    else:
        print(f"[ERROR] Cannot gracefully stop session {session_id}: {message}",
              file=sys.stderr)
    return exit_code


def _run_graceful_stop(session_id: str, target, rows: list, home: str,
                       json_mode: bool, *, enrich=None, collect=None,
                       deliverer=None) -> int:
    """Observe both preconditions, then deliver ``/exit`` through the pipe.

    Nothing is delivered unless both states are observed to hold. A refusal is
    the answer when either fails, because falling back to SIGTERM would perform
    a destructive action the caller did not authorize.

    The gate and the delivery are the ones ``workspace kill --graceful`` uses, so
    the two commands cannot disagree about when a cooperative exit is safe. Only
    the receipt action differs, because the caller invoked ``stop``.
    """
    from cli_topsailai.workspace_kill_cli import _row_for_target
    from cli_topsailai.workspace_kill_graceful import (
        GracefulRefusal,
        deliver_graceful_exit,
        observe_graceful_states,
    )

    try:
        row = _row_for_target(rows, target)
        states = observe_graceful_states(row, home, enrich=enrich, collect=collect)
    except GracefulRefusal as refusal:
        return _graceful_failure(
            refusal.error_code, refusal.message, target, json_mode, session_id,
        )
    except WorkspaceKillError as error:
        return _graceful_failure(
            str(error), _kill_error_message(str(error)), target, json_mode,
            session_id,
        )

    task_dir = str(Path(home) / TASK_SUBDIR)
    # The row that authorized the target also states which stdout kind names it,
    # so the delivery is addressed to the same kind the evidence came from. A
    # task agent writes only the task kind, and the transport cannot find it
    # while it looks for the session kind.
    is_task = bool(row.get("is_task"))
    try:
        result = (deliverer or deliver_graceful_exit)(
            task_dir, session_id, target.pid, is_task=is_task,
        )
    except Exception as error:
        return _graceful_failure(
            "graceful_delivery_failed",
            f"{type(error).__name__}: {error}", target, json_mode, session_id,
        )
    if not getattr(result, "ok", False):
        detail = getattr(result, "error_code", None) or "delivery_failed"
        return _graceful_failure(
            "graceful_delivery_failed",
            f"The exit message was not delivered ({detail})", target, json_mode,
            session_id,
        )

    message = ("The /exit message was written to the agent input pipe after "
               "confirming an idle session lock and an agent waiting for input; "
               "agent exit is not confirmed")
    if json_mode:
        receipt = new_receipt("stop", session_id=session_id, pid=target.pid)
        receipt.update(
            ok=True, exit_code=0, delivery_state="pipe_written",
            message=message,
            bytes_written=getattr(result, "bytes_written", None),
            response={
                "graceful": True, "message": "/exit",
                "generation": target.generation, "exit_confirmed": False,
                "session_status": states["session_status"],
                "agent_status": states["agent_status"],
            },
        )
        emit_receipt(receipt)
        return 0
    print(
        f"[INFO] /exit delivered to session={session_id}, PID={target.pid}, "
        f"generation={target.generation}, session_status="
        f"{states['session_status']}, agent_status={states['agent_status']}; "
        f"agent exit is not confirmed."
    )
    return 0


def run_stop(
    session_id: str,
    pid: int,
    home: str,
    json_mode: bool,
    *,
    graceful: bool = False,
    discover: Callable[[str], list] = discover_log_files,
    identity_probe: Callable = _process_identity,
    absence_probe: Optional[Callable] = None,
    relation_probe: Callable = is_process_holding_file,
    bound_signal_sender: Callable = _signal_bound,
    graceful_enrich: Optional[Callable] = None,
    graceful_collect: Optional[Callable] = None,
    graceful_deliverer: Optional[Callable] = None,
) -> int:
    """Stop one verified agent instance and return the command exit status.

    The default action is SIGTERM. ``graceful`` replaces the signal with the
    ``/exit`` message, and only after both preconditions are observed to hold.

    Args:
        session_id: Display session identity the caller named.
        pid: Exact PID to stop, which must belong to that session.
        home: Absolute ``TOPSAILAI_HOME`` directory.
        json_mode: Emit one JSON receipt instead of a text line.
        graceful: Ask the agent to exit instead of signalling it.
        discover: Discovery seam, defaulting to the shared log-file scan.
        identity_probe: Process start-token probe used to bind the instance.
        absence_probe: Probe that distinguishes "gone" from "unverifiable".
        relation_probe: Probe that proves the process still holds its file.
        bound_signal_sender: Signal delivery seam, pidfd preferred.
        graceful_enrich: Optional seam replacing the agent-state collector.
        graceful_collect: Optional seam replacing the lock-state collector.
        graceful_deliverer: Optional seam replacing the exit deliverer.

    Returns:
        ``0`` when the action reached its stated boundary, ``2`` for an invalid
        identifier, ``3`` when the target or a precondition was rejected, ``4``
        when delivery failed, or ``5`` when the platform cannot signal a verified
        instance safely.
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
    rows: list = []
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
        # A graceful request never signals, so the sender is not consulted at
        # all. Resolving the target first still applies, because the gate must
        # judge the same verified instance the caller named.
        if not graceful:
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

    if graceful:
        return _run_graceful_stop(
            session_id, target, rows, str(Path(home).resolve()), json_mode,
            enrich=graceful_enrich, collect=graceful_collect,
            deliverer=graceful_deliverer,
        )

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
