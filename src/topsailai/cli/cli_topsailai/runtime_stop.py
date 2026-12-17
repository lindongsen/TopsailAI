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

``--all`` replaces the PID selector with every verified instance of the session,
which is the only way to stop a manager and its task agents in one invocation.
Every instance is still authorized by the same evidence chain, and the receipt
reports each outcome separately, because one aggregate result would hide the
instances that were not stopped.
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
    _collect_candidates,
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

    A single stop names both selectors: the session identity proves which
    session the caller meant and the PID selects which of its agents to stop. A
    session may run several agents, so neither selector alone names one process.

    ``all_pids`` replaces the PID selector with "every verified instance of this
    session", which is the only way to stop a manager and its task agents in one
    invocation. It is mutually exclusive with ``pid``, because a caller who named
    one process did not ask for the whole session.

    ``graceful`` requests cooperative ``/exit`` delivery when both preconditions
    hold, then falls back to verified SIGTERM if the gate or delivery fails.
    """

    session_id: str
    pid: Optional[int] = None
    graceful: bool = False
    all_pids: bool = False


def _success_message(binding_name: str) -> str:
    """State the guarantee actually obtained, never a stronger one."""
    if binding_name == "pidfd":
        return ("SIGTERM submitted through a pidfd bound to the verified "
                "process instance; exit is not confirmed")
    return ("SIGTERM submitted after re-verifying the process identity; "
            "a residual PID-reuse race remains and exit is not confirmed")


def _outcome(ok: bool, exit_code: int, delivery_state: str, message: str,
             *, error_code: Optional[str] = None,
             bytes_written: Optional[int] = None,
             response: Optional[dict] = None) -> dict:
    """Describe one target's result so every caller formats the same facts."""
    return {
        "ok": ok,
        "exit_code": exit_code,
        "delivery_state": delivery_state,
        "error_code": error_code,
        "message": message,
        "bytes_written": bytes_written,
        "response": response,
    }


def _failure_outcome(error_code: str, message: str) -> dict:
    """Describe a rejected or undelivered target without claiming exit."""
    return _outcome(False, _kill_failure_exit_code(error_code), "not_delivered",
                    message, error_code=error_code)


def _execute_signal(target, bound_signal_sender: Callable) -> dict:
    """Deliver SIGTERM to one verified instance and describe the result."""
    try:
        binding = bound_signal_sender(target, signal.SIGTERM)
    except WorkspaceKillError as error:
        error_code = str(error)
        return _failure_outcome(error_code, _kill_error_message(error_code))
    except OSError as error:
        detail = f"{type(error).__name__}: {error}"
        return _outcome(False, 4, "not_delivered", detail,
                        error_code="signal_failed")
    # A sender seam may return a non-string value; only a real binding name is
    # reported, so the receipt never claims a guarantee it did not obtain.
    binding_name = binding if isinstance(binding, str) else "unknown"
    return _outcome(
        True, 0, "signal_sent", _success_message(binding_name),
        response={
            "signal": "SIGTERM", "signal_number": int(signal.SIGTERM),
            "generation": target.generation, "exit_confirmed": False,
            "binding": binding_name,
        },
    )


def _execute_graceful(session_id: str, target, row: Optional[dict], home: str, *,
                      enrich=None, collect=None, deliverer=None) -> dict:
    """Observe both preconditions, then deliver ``/exit`` through the pipe.

    Nothing is delivered unless both states are observed to hold. Refusals and
    delivery failures are returned to ``run_stop``, which applies the verified
    SIGTERM fallback only after target identity has been established.

    The gate and the delivery are the ones ``workspace kill --graceful`` uses, so
    the two commands cannot disagree about when a cooperative exit is safe.
    """
    from cli_topsailai.workspace_kill_graceful import (
        GracefulRefusal,
        deliver_graceful_exit,
        observe_graceful_states,
    )

    if row is None:
        return _failure_outcome(
            "target_identity_unavailable",
            _kill_error_message("target_identity_unavailable"),
        )
    try:
        states = observe_graceful_states(row, home, enrich=enrich, collect=collect)
    except GracefulRefusal as refusal:
        return _failure_outcome(refusal.error_code, refusal.message)
    except WorkspaceKillError as error:
        error_code = str(error)
        return _failure_outcome(error_code, _kill_error_message(error_code))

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
        return _failure_outcome(
            "graceful_delivery_failed", f"{type(error).__name__}: {error}",
        )
    if not getattr(result, "ok", False):
        detail = getattr(result, "error_code", None) or "delivery_failed"
        return _failure_outcome(
            "graceful_delivery_failed",
            f"The exit message was not delivered ({detail})",
        )

    message = ("The /exit message was written to the agent input pipe after "
               "confirming an idle session lock and an agent waiting for input; "
               "agent exit is not confirmed")
    return _outcome(
        True, 0, "pipe_written", message,
        bytes_written=getattr(result, "bytes_written", None),
        response={
            "graceful": True, "message": "/exit",
            "generation": target.generation, "exit_confirmed": False,
            "session_status": states["session_status"],
            "agent_status": states["agent_status"],
        },
    )


def _rows_by_filename(rows: list) -> dict:
    """Index discovered rows by filename, which is the target's own key."""
    return {row.get("filename"): row for row in rows if row.get("filename")}


def _text_line(session_id: str, target, outcome: dict) -> str:
    """Render one target's text result from the same facts the receipt uses."""
    if not outcome["ok"]:
        return (f"[ERROR] Cannot stop session {session_id}, PID={target.pid}: "
                f"{outcome['message']}")
    response = outcome["response"] or {}
    if response.get("graceful"):
        return (f"[INFO] /exit delivered to session={session_id}, "
                f"PID={target.pid}, generation={target.generation}, "
                f"session_status={response.get('session_status')}, "
                f"agent_status={response.get('agent_status')}; "
                f"agent exit is not confirmed.")
    return (f"[INFO] SIGTERM sent to session={session_id}, PID={target.pid}, "
            f"generation={target.generation}, "
            f"binding={response.get('binding')}; process exit is not confirmed.")


def _emit_single(session_id: str, target, outcome: dict, json_mode: bool) -> int:
    """Publish one target's result and return its exit status."""
    if json_mode:
        receipt = new_receipt("stop", session_id=session_id, pid=target.pid)
        receipt.update(
            ok=outcome["ok"], exit_code=outcome["exit_code"],
            delivery_state=outcome["delivery_state"],
            error_code=outcome["error_code"], message=outcome["message"],
            bytes_written=outcome["bytes_written"],
            response=({**(outcome["response"] or {}),
                       **({"graceful_fallback": outcome["graceful_failure"]}
                          if outcome.get("graceful_failure") else {})}),
        )
        emit_receipt(receipt)
    elif outcome["ok"]:
        print(_text_line(session_id, target, outcome))
    else:
        print(_text_line(session_id, target, outcome), file=sys.stderr)
    return outcome["exit_code"]


def _batch_delivery_state(outcomes: list, graceful: bool) -> str:
    """Name what the batch actually achieved instead of one aggregate claim."""
    succeeded = [item for item in outcomes if item["ok"]]
    if not succeeded:
        return "not_delivered"
    if len(succeeded) != len(outcomes):
        return "partial"
    states = {item["delivery_state"] for item in succeeded}
    if len(states) != 1:
        return "partial"
    return states.pop()


def _batch_exit_code(outcomes: list) -> int:
    """Return zero only when every target reached its stated boundary.

    A batch that stopped some instances and failed others must not exit zero,
    because a caller reading only the status would believe the whole session was
    stopped. The most severe failure code is reported so a capability gap is not
    hidden behind a rejection.
    """
    failures = [item["exit_code"] for item in outcomes if not item["ok"]]
    return max(failures) if failures else 0


def _batch_error_code(outcomes: list) -> Optional[str]:
    """Classify the batch: no error, a partial failure, or the first failure."""
    failures = [item for item in outcomes if not item["ok"]]
    if not failures:
        return None
    if len(failures) != len(outcomes):
        return "partial_failure"
    return failures[0]["error_code"]


def _emit_batch(session_id: str, targets: list, outcomes: list, *,
                graceful: bool, uncertain: bool, json_mode: bool) -> int:
    """Publish every target's result plus one batch summary."""
    exit_code = _batch_exit_code(outcomes)
    delivery_state = _batch_delivery_state(outcomes, graceful)
    error_code = _batch_error_code(outcomes)
    stopped = sum(1 for item in outcomes if item["ok"])
    total = len(outcomes)
    message = (f"Stopped {stopped} of {total} verified instance(s) of session "
               f"{session_id}; exit is not confirmed for any of them")
    if uncertain:
        message += ("; at least one discovered row could not be verified and was "
                    "not signalled")

    if json_mode:
        receipt = new_receipt("stop", session_id=session_id, pid=None)
        receipt.update(
            ok=exit_code == 0, exit_code=exit_code,
            delivery_state=delivery_state, error_code=error_code,
            message=message,
            response={
                "all": True, "graceful": graceful, "total": total,
                "stopped": stopped, "failed": total - stopped,
                "unverified": uncertain,
                "targets": [
                    {
                        "pid": target.pid,
                        "filename": target.filename,
                        "generation": target.generation,
                        "ok": outcome["ok"],
                        "exit_code": outcome["exit_code"],
                        "delivery_state": outcome["delivery_state"],
                        "error_code": outcome["error_code"],
                        "message": outcome["message"],
                        "bytes_written": outcome["bytes_written"],
                        "response": ({**(outcome["response"] or {}),
                                      **({"graceful_fallback": outcome["graceful_failure"]}
                                         if outcome.get("graceful_failure") else {})}),
                    }
                    for target, outcome in zip(targets, outcomes)
                ],
            },
        )
        emit_receipt(receipt)
        return exit_code

    for target, outcome in zip(targets, outcomes):
        stream = sys.stdout if outcome["ok"] else sys.stderr
        print(_text_line(session_id, target, outcome), file=stream)
    summary = f"[INFO] {message}" if exit_code == 0 else f"[ERROR] {message}"
    print(summary, file=sys.stdout if exit_code == 0 else sys.stderr)
    return exit_code


def run_stop(
    session_id: str,
    pid: Optional[int],
    home: str,
    json_mode: bool,
    *,
    graceful: bool = False,
    all_pids: bool = False,
    discover: Callable[[str], list] = discover_log_files,
    identity_probe: Callable = _process_identity,
    absence_probe: Optional[Callable] = None,
    relation_probe: Callable = is_process_holding_file,
    bound_signal_sender: Callable = _signal_bound,
    graceful_enrich: Optional[Callable] = None,
    graceful_collect: Optional[Callable] = None,
    graceful_deliverer: Optional[Callable] = None,
) -> int:
    """Stop verified agent instances and return the command exit status.

    The default action is SIGTERM. ``graceful`` attempts ``/exit`` only after
    both preconditions are observed, then uses verified SIGTERM on failure.
    ``all_pids`` stops every verified instance of the session instead of the one
    named by ``pid``.

    Args:
        session_id: Display session identity the caller named.
        pid: Exact PID to stop, which must belong to that session. Required
            unless ``all_pids`` is set.
        home: Absolute ``TOPSAILAI_HOME`` directory.
        json_mode: Emit one JSON receipt instead of text lines.
        graceful: Try cooperative ``/exit`` delivery before verified SIGTERM fallback.
        all_pids: Stop every verified instance of the session.
        discover: Discovery seam, defaulting to the shared log-file scan.
        identity_probe: Process start-token probe used to bind the instance.
        absence_probe: Probe that distinguishes "gone" from "unverifiable".
        relation_probe: Probe that proves the process still holds its file.
        bound_signal_sender: Signal delivery seam, pidfd preferred.
        graceful_enrich: Optional seam replacing the agent-state collector.
        graceful_collect: Optional seam replacing the lock-state collector.
        graceful_deliverer: Optional seam replacing the exit deliverer.

    Returns:
        ``0`` when every requested action reached its stated boundary, ``2`` for
        an invalid identifier, ``3`` when a target or a precondition was
        rejected, ``4`` when delivery failed, or ``5`` when the platform cannot
        signal a verified instance safely.
    """
    if not _valid_session(session_id):
        if json_mode:
            emit_failure("stop", 2, "usage_error", "Invalid session identifier",
                         session_id=session_id, pid=pid)
        else:
            print("[ERROR] Invalid session identifier", file=sys.stderr)
        return 2
    if all_pids and pid is not None:
        # A caller who named one process did not ask for the whole session, and
        # silently widening the request would signal processes never named.
        if json_mode:
            emit_failure("stop", 2, "usage_error",
                         "A PID and --all are mutually exclusive",
                         session_id=session_id, pid=pid)
        else:
            print("[ERROR] A PID and --all are mutually exclusive",
                  file=sys.stderr)
        return 2

    resolved_home = str(Path(home).resolve())
    try:
        rows = discover(str(Path(resolved_home) / TASK_SUBDIR))
    except OSError as error:
        detail = f"{type(error).__name__}: {error}"
        if json_mode:
            emit_failure("stop", 4, "signal_failed", detail,
                         session_id=session_id, pid=pid)
        else:
            print(f"[ERROR] Cannot stop session {session_id}: {detail}",
                  file=sys.stderr)
        return 4
    if absence_probe is None:
        from cli_topsailai.agent_launch_process import _process_absent
        absence_probe = _process_absent

    if all_pids:
        return _run_stop_all(
            session_id, rows, resolved_home, json_mode,
            graceful=graceful, identity_probe=identity_probe,
            absence_probe=absence_probe, relation_probe=relation_probe,
            bound_signal_sender=bound_signal_sender,
            graceful_enrich=graceful_enrich,
            graceful_collect=graceful_collect,
            graceful_deliverer=graceful_deliverer,
        )

    try:
        target = _resolve_target_by_pid(
            session_id, pid, rows,
            identity_probe=identity_probe, absence_probe=absence_probe,
            relation_probe=relation_probe,
        )
    except WorkspaceKillError as error:
        error_code = str(error)
        exit_code = _kill_failure_exit_code(error_code)
        message = _kill_error_message(error_code)
        if json_mode:
            emit_failure("stop", exit_code, error_code, message,
                         session_id=session_id, pid=pid)
        else:
            print(f"[ERROR] Cannot stop session {session_id}: {message}",
                  file=sys.stderr)
        return exit_code

    row = _rows_by_filename(rows).get(target.filename)
    if graceful:
        outcome = _execute_graceful(
            session_id, target, row, resolved_home, enrich=graceful_enrich,
            collect=graceful_collect, deliverer=graceful_deliverer,
        )
        if not outcome["ok"]:
            graceful_error = {key: outcome[key] for key in
                              ("error_code", "message", "exit_code")}
            outcome = _execute_signal(target, bound_signal_sender)
            outcome["graceful_failure"] = graceful_error
            outcome["message"] = ("SIGTERM fallback after graceful attempt failed: "
                                  f"{graceful_error['message']}; {outcome['message']}")
    else:
        outcome = _execute_signal(target, bound_signal_sender)
    return _emit_single(session_id, target, outcome, json_mode)


def _run_stop_all(session_id: str, rows: list, home: str, json_mode: bool, *,
                  graceful: bool, identity_probe: Callable,
                  absence_probe: Callable, relation_probe: Callable,
                  bound_signal_sender: Callable,
                  graceful_enrich=None, graceful_collect=None,
                  graceful_deliverer=None) -> int:
    """Stop every verified instance of one session and report each outcome.

    Candidates come from the same collector the single-target path uses, so a
    batch cannot authorize a process the single path would reject. Task agents
    are stopped before session processes, because a task agent holds the session
    lock and releasing it first is what lets a later graceful stop of the
    manager pass its own gate.
    """
    try:
        candidates, uncertain = _collect_candidates(
            session_id, rows, identity_probe=identity_probe,
            absence_probe=absence_probe, relation_probe=relation_probe,
        )
    except WorkspaceKillError as error:
        error_code = str(error)
        exit_code = _kill_failure_exit_code(error_code)
        message = _kill_error_message(error_code)
        if json_mode:
            emit_failure("stop", exit_code, error_code, message,
                         session_id=session_id, pid=None)
        else:
            print(f"[ERROR] Cannot stop session {session_id}: {message}",
                  file=sys.stderr)
        return exit_code

    if not candidates:
        error_code = ("target_identity_unavailable" if uncertain
                      else "target_not_alive")
        message = _kill_error_message(error_code)
        if json_mode:
            emit_failure("stop", _kill_failure_exit_code(error_code),
                         error_code, message, session_id=session_id, pid=None)
        else:
            print(f"[ERROR] Cannot stop session {session_id}: {message}",
                  file=sys.stderr)
        return _kill_failure_exit_code(error_code)

    by_filename = _rows_by_filename(rows)
    ordered = sorted(
        candidates,
        key=lambda item: (not bool((by_filename.get(item.filename) or {})
                                   .get("is_task")), item.pid),
    )
    outcomes = []
    for target in ordered:
        row = by_filename.get(target.filename)
        if graceful:
            outcome = _execute_graceful(
                session_id, target, row, home, enrich=graceful_enrich,
                collect=graceful_collect, deliverer=graceful_deliverer,
            )
            if not outcome["ok"]:
                graceful_error = {key: outcome[key] for key in
                                  ("error_code", "message", "exit_code")}
                outcome = _execute_signal(target, bound_signal_sender)
                outcome["graceful_failure"] = graceful_error
                outcome["message"] = (
                    "SIGTERM fallback after graceful attempt failed: "
                    f"{graceful_error['message']}; {outcome['message']}"
                )
            outcomes.append(outcome)
        else:
            outcomes.append(_execute_signal(target, bound_signal_sender))
    return _emit_batch(session_id, ordered, outcomes, graceful=graceful,
                       uncertain=uncertain, json_mode=json_mode)
