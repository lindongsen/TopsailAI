"""Non-interactive termination of one exact workspace session.

Author: DawsonLin
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import sys
from typing import Callable, Optional

from cli_topsailai.agent_launch_process import _process_identity
from cli_topsailai.log_files import discover_log_files, is_process_holding_file
from cli_topsailai.paths import get_topsailai_home
from cli_topsailai.runtime_target import _valid_session
from cli_topsailai.workspace_hostname import _row_owns_filename
from cli_topsailai.workspace_receipt import (
    emit_failure,
    emit_receipt,
    json_requested,
    new_receipt,
)


class WorkspaceKillError(ValueError):
    """Classify an exact workspace kill target failure."""


@dataclass(frozen=True)
class KillTarget:
    """Bind one session row to an immutable operating-system process identity."""

    pid: int
    generation: int
    identity: tuple[int, int]
    #: The discovered row's filename, which is the key the lock-state collector
    #: answers under. It defaults to an empty string so a caller that only needs
    #: the signal path can construct a target without it.
    filename: str = ""


class _UniqueSession(argparse.Action):
    """Reject conflicting repeated session selectors."""

    def __call__(self, parser, namespace, value, option_string=None):
        """Store one literal session ID and reject a conflicting repeat."""
        current = getattr(namespace, self.dest, None)
        if current is not None and current != value:
            raise argparse.ArgumentError(self, "conflicting session values")
        setattr(namespace, self.dest, value)


class _UniqueGeneration(argparse.Action):
    """Accept one strict positive process-generation selector."""

    def __call__(self, parser, namespace, value, option_string=None):
        """Parse one generation and reject conflicts or nonpositive values."""
        try:
            generation = int(value)
        except (TypeError, ValueError) as error:
            raise argparse.ArgumentError(self, "generation must be a positive integer") from error
        if str(generation) != str(value) or generation <= 0:
            raise argparse.ArgumentError(self, "generation must be a positive integer")
        current = getattr(namespace, self.dest, None)
        if current is not None and current != generation:
            raise argparse.ArgumentError(self, "conflicting generation values")
        setattr(namespace, self.dest, generation)


class _UniquePid(argparse.Action):
    """Accept one strict positive PID selector.

    The value is parsed exactly like a generation, because both are positive
    integers naming one process instance. A non-canonical spelling such as
    ``"007"`` or ``"1.0"`` is rejected rather than silently coerced, so the
    selector a caller typed is the selector that is matched.
    """

    def __call__(self, parser, namespace, value, option_string=None):
        """Parse one PID and reject conflicts or nonpositive values."""
        try:
            pid = int(value)
        except (TypeError, ValueError) as error:
            raise argparse.ArgumentError(self, "pid must be a positive integer") from error
        if str(pid) != str(value) or pid <= 0:
            raise argparse.ArgumentError(self, "pid must be a positive integer")
        current = getattr(namespace, self.dest, None)
        if current is not None and current != pid:
            raise argparse.ArgumentError(self, "conflicting pid values")
        setattr(namespace, self.dest, pid)


def build_parser() -> argparse.ArgumentParser:
    """Build the strict non-interactive workspace kill parser."""
    parser = argparse.ArgumentParser(
        prog="topsailai workspace kill",
        description=(
            "Send SIGTERM to one exact verified workspace process instance, or "
            "ask that instance to exit gracefully with --graceful."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "session_id",
        action=_UniqueSession,
        help="exact persisted session ID",
    )
    # The two selectors name the same thing — one verified process instance of
    # this session — so exactly one of them is required. They are mutually
    # exclusive because accepting both would leave the authorization ambiguous:
    # a PID and a generation that disagree must never be resolved by precedence.
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument(
        "-g", "--generation", action=_UniqueGeneration,
        help="exact process generation reported by workspace JSON",
    )
    selector.add_argument(
        "-p", "--pid", action=_UniquePid,
        help=(
            "exact PID of one verified instance of this session. Use this "
            "instead of --generation when several processes of the session "
            "started within the same clock tick and therefore share one "
            "generation, because a PID still names exactly one process"
        ),
    )
    parser.add_argument(
        "--graceful",
        action="store_true",
        help=(
            "try /exit first when the session lock is 'idle' and the agent is "
            "waiting for input. If the gate refuses or FIFO delivery fails, "
            "fall back to the verified SIGTERM action. A successful /exit write "
            "does not confirm that the agent exited."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit one JSON receipt on stdout, including failures",
    )
    return parser


def _valid_pid(pid) -> bool:
    """Return whether a discovered PID is a signal-eligible integer value."""
    return type(pid) is int and 1 < pid <= 2147483647 and pid != os.getpid()


def _collect_candidates(
    session_id: str,
    rows: list[dict],
    *,
    identity_probe: Callable[[int], Optional[tuple[int, int]]] = _process_identity,
    absence_probe: Callable[[int], bool],
    relation_probe: Callable[[int, str], bool] = is_process_holding_file,
) -> tuple[list[KillTarget], bool]:
    """Collect every live instance of one session with its immutable identity.

    A session may run several agents at once: the manager writes
    ``{session}.{pid}.session.stdout`` while each task agent writes
    ``{session}.{pid}[.{task_id}].task.stdout``, and all of them share one
    session ID. Every candidate therefore carries the process start token, so a
    caller can select one instance by an exact value instead of guessing among
    siblings.

    Returns:
        The candidates in discovery order and whether any row could not be
        verified. The flag separates "no live instance exists" from "an instance
        exists but its identity could not be proven", because the caller's next
        action differs.
    """
    candidates: list[KillTarget] = []
    uncertain = False
    for row in rows:
        pid = row.get("pid")
        # The row's own filename is the ownership evidence, and the shared
        # helper already encodes both stdout conventions, so a task agent is
        # authorized by the same rule as a session process instead of a second
        # copy of it.
        if row.get("session_id") != session_id or not _row_owns_filename(row):
            continue
        if not _valid_pid(pid):
            uncertain = True
            continue
        identity = identity_probe(pid)
        path = row.get("path")
        if identity is None:
            if not absence_probe(pid):
                uncertain = True
            continue
        if not isinstance(path, str):
            uncertain = True
            continue
        if not relation_probe(pid, path):
            uncertain = True
            continue
        candidates.append(KillTarget(pid, identity[1], identity, row["filename"]))
    return candidates, uncertain


def _resolve_target(
    session_id: str,
    expected_generation: int,
    rows: list[dict],
    *,
    identity_probe: Callable[[int], Optional[tuple[int, int]]] = _process_identity,
    absence_probe: Callable[[int], bool],
    relation_probe: Callable[[int, str], bool] = is_process_holding_file,
) -> KillTarget:
    """Select one live original instance and require its expected generation.

    The generation is the process start token in clock ticks, so processes
    started within the same tick share one generation. A manager and the
    members it spawns in the same instant therefore collide, and this selector
    refuses that set as ``multiple_live_instances`` instead of guessing. A
    caller that must distinguish such siblings selects by PID instead, which
    names exactly one process. Candidates are still collected in full, so a
    request that matches no live instance is reported as a generation mismatch
    rather than as a missing target.
    """
    candidates, uncertain = _collect_candidates(
        session_id, rows, identity_probe=identity_probe,
        absence_probe=absence_probe, relation_probe=relation_probe,
    )
    matching = [item for item in candidates if item.generation == expected_generation]
    if len(matching) > 1:
        raise WorkspaceKillError("multiple_live_instances")
    if matching:
        return matching[0]
    if candidates:
        raise WorkspaceKillError("generation_mismatch")
    category = "target_identity_unavailable" if uncertain else "target_not_alive"
    raise WorkspaceKillError(category)


def _resolve_target_by_pid(
    session_id: str,
    expected_pid: int,
    rows: list[dict],
    *,
    identity_probe: Callable[[int], Optional[tuple[int, int]]] = _process_identity,
    absence_probe: Callable[[int], bool],
    relation_probe: Callable[[int, str], bool] = is_process_holding_file,
) -> KillTarget:
    """Select one live instance by its exact PID inside one session.

    The PID is the selector a runtime scope already carries, so it is matched
    against the same verified candidates the generation path uses: the row must
    own its filename, the process must be alive, and it must still hold that
    exact file. A PID that belongs to another session is reported as a mismatch
    instead of being signalled, because a session and its task child share one
    session ID and a PID alone does not prove which session the caller meant.
    """
    candidates, uncertain = _collect_candidates(
        session_id, rows, identity_probe=identity_probe,
        absence_probe=absence_probe, relation_probe=relation_probe,
    )
    matching = [item for item in candidates if item.pid == expected_pid]
    if len(matching) > 1:
        raise WorkspaceKillError("multiple_live_instances")
    if matching:
        return matching[0]
    if candidates:
        raise WorkspaceKillError("pid_mismatch")
    category = "target_identity_unavailable" if uncertain else "target_not_alive"
    raise WorkspaceKillError(category)


def _signal_bound(target: KillTarget, sig: int) -> str:
    """Deliver one signal to the verified instance and report the binding used.

    A pidfd binds the exact process instance atomically, so it is always
    preferred. When the running interpreter does not expose the pidfd bindings,
    the identity is re-verified immediately before ``os.kill``, which keeps a
    documented residual race but is still stronger than the interactive ``/kill``
    path that ships today. The returned binding name lets the receipt state which
    guarantee was actually obtained instead of implying the stronger one.
    """
    pidfd_open = getattr(os, "pidfd_open", None)
    pidfd_send = getattr(signal, "pidfd_send_signal", None)
    if pidfd_open is not None and pidfd_send is not None:
        try:
            descriptor = pidfd_open(target.pid)
        except ProcessLookupError as error:
            raise WorkspaceKillError("target_changed") from error
        except OSError as error:
            raise WorkspaceKillError("target_identity_unavailable") from error
        try:
            if _process_identity(target.pid) != target.identity:
                raise WorkspaceKillError("target_changed")
            try:
                pidfd_send(descriptor, sig)
            except ProcessLookupError as error:
                raise WorkspaceKillError("target_changed") from error
        finally:
            os.close(descriptor)
        return "pidfd"
    kill = getattr(os, "kill", None)
    if kill is None:
        raise WorkspaceKillError("safe_signal_unsupported")
    if _process_identity(target.pid) != target.identity:
        raise WorkspaceKillError("target_changed")
    try:
        kill(target.pid, sig)
    except ProcessLookupError as error:
        raise WorkspaceKillError("target_changed") from error
    return "identity_recheck"


# One human-readable message per classified failure. The message must state what
# actually failed, because a fixed message sends the investigation to the wrong
# layer: a capability gap is not a target-selection failure.
_KILL_ERROR_MESSAGES = {
    "multiple_live_instances":
        "Multiple live process instances match this session; none is selected",
    "target_identity_unavailable":
        "The process identity of the session target could not be verified",
    "target_not_alive":
        "No live process instance holds this session's stdout file",
    "generation_mismatch":
        "The live process generation differs from the requested generation",
    "pid_mismatch":
        "The requested PID is not a live instance of this session",
    "target_changed":
        "The process instance changed before the signal was delivered",
    "safe_signal_unsupported":
        "This platform cannot deliver a signal to a verified process instance",
    # Graceful refusals. Each names the precondition that failed, because the
    # caller's next action differs: a busy session must wait for its task, while
    # an unobservable state must be retried or investigated.
    "graceful_session_busy":
        "The session lock is held by a task, so a graceful exit is refused",
    "graceful_agent_not_waiting":
        "The agent is not waiting for input, so a graceful exit is refused",
    "graceful_status_unavailable":
        "A required state could not be observed, so a graceful exit is refused",
    "graceful_delivery_failed":
        "The exit message could not be delivered to the agent input pipe",
}


def _kill_error_message(error_code: str) -> str:
    """Derive the failure message from the classified error code."""
    return _KILL_ERROR_MESSAGES.get(
        error_code, f"Termination failed: {error_code}"
    )


def _kill_failure_exit_code(error_code: str) -> int:
    """Separate an environment capability gap from a target rejection.

    Exit ``3`` means the target or a precondition was rejected, so a caller may
    retry with a fresh generation or after the session becomes free. Exit ``5``
    means the environment cannot signal safely at all, so retrying the same
    command can never succeed. Exit ``4`` means the action was authorized but its
    delivery failed.
    """
    if error_code == "safe_signal_unsupported":
        return 5
    if error_code == "graceful_delivery_failed":
        return 4
    return 3


def _row_for_target(rows: list[dict], target: KillTarget) -> dict:
    """Return the exact discovered row the target was resolved from.

    The lock-state collector answers under the row's filename, so the gate needs
    the same row object rather than a reconstruction. A missing row is a
    programming error, not a user error, because the target was built from one of
    these rows.
    """
    for row in rows:
        if row.get("filename") == target.filename:
            return row
    raise WorkspaceKillError("target_identity_unavailable")


def _graceful_failure(error_code: str, message: str, target, json_mode: bool,
                      session_id: str) -> int:
    """Report one graceful refusal or delivery failure without claiming exit."""
    exit_code = _kill_failure_exit_code(error_code)
    if json_mode:
        emit_failure("kill", exit_code, error_code, message,
                     session_id=session_id,
                     pid=target.pid if target is not None else None)
    else:
        print(f"[ERROR] Cannot gracefully stop session {session_id}: {message}",
              file=sys.stderr)
    return exit_code


def run_workspace_kill_cli(
    argv, *, home_resolver=None, discover=discover_log_files,
    identity_probe=_process_identity, absence_probe=None,
    relation_probe=is_process_holding_file, bound_signal_sender=_signal_bound,
    graceful_enrich=None, graceful_collect=None, graceful_deliverer=None,
) -> int:
    """Resolve one exact process instance, then signal it or ask it to exit.

    The instance is selected by exactly one of two selectors: ``--generation``
    or ``--pid``. Both are matched against the same verified candidates, so the
    authorization evidence is identical and only the matching key differs. The
    default action is SIGTERM. ``--graceful`` attempts ``/exit`` when both
    preconditions hold and falls back to verified SIGTERM on failure.
    """
    json_mode = json_requested(argv)
    try:
        args = build_parser().parse_args(list(argv))
        json_mode = args.json
    except SystemExit as error:
        code = int(error.code)
        if json_mode and code != 0:
            emit_failure("kill", code, "usage_error", "Invalid kill arguments")
        return code
    if not _valid_session(args.session_id):
        if json_mode:
            emit_failure("kill", 2, "usage_error", "Invalid session identifier",
                         session_id=args.session_id)
        else:
            print("[ERROR] Invalid session identifier", file=sys.stderr)
        return 2

    target = None
    binding = None
    try:
        home = Path((home_resolver or get_topsailai_home)()).resolve()
        rows = discover(str(home / "workspace" / "task"))
        if absence_probe is None:
            from cli_topsailai.agent_launch_process import _process_absent
            absence_probe = _process_absent
        # Both selectors name one verified instance of this session, so the
        # resolution differs only in the matching key. Candidate collection,
        # identity verification and the file-ownership relation are shared, so
        # a PID request is authorized by exactly the same evidence a generation
        # request is.
        if args.pid is not None:
            target = _resolve_target_by_pid(
                args.session_id, args.pid, rows,
                identity_probe=identity_probe, absence_probe=absence_probe,
                relation_probe=relation_probe,
            )
        else:
            target = _resolve_target(
                args.session_id, args.generation, rows,
                identity_probe=identity_probe, absence_probe=absence_probe,
                relation_probe=relation_probe,
            )
        if args.graceful:
            graceful_code, graceful_failure = _run_graceful(
                args, target, rows, str(home), json_mode,
                enrich=graceful_enrich, collect=graceful_collect,
                deliverer=graceful_deliverer, report_failure=False,
            )
            if graceful_code == 0:
                return 0
            return _run_signal_fallback(
                args, target, bound_signal_sender, json_mode, graceful_failure,
            )
        binding = bound_signal_sender(target, signal.SIGTERM)
    except WorkspaceKillError as error:
        error_code = str(error)
        exit_code = _kill_failure_exit_code(error_code)
        message = _kill_error_message(error_code)
        if json_mode:
            emit_failure("kill", exit_code, error_code, message,
                         session_id=args.session_id,
                         pid=target.pid if target is not None else None)
        else:
            print(f"[ERROR] Cannot terminate session {args.session_id}: {message}",
                  file=sys.stderr)
        return exit_code
    except OSError as error:
        if json_mode:
            emit_failure("kill", 4, "signal_failed",
                         f"{type(error).__name__}: {error}",
                         session_id=args.session_id,
                         pid=target.pid if target is not None else None)
        else:
            print(
                f"[ERROR] Cannot terminate session {args.session_id}: "
                f"{type(error).__name__}: {error}", file=sys.stderr,
            )
        return 4

    # A sender seam may return a non-string value; only a real binding name is
    # reported, so the receipt never claims a guarantee it did not obtain.
    binding_name = binding if isinstance(binding, str) else "unknown"
    if binding_name == "pidfd":
        message = ("SIGTERM submitted through a pidfd bound to the verified "
                   "process instance; exit is not confirmed")
    else:
        message = ("SIGTERM submitted after re-verifying the process identity; "
                   "a residual PID-reuse race remains and exit is not confirmed")
    if json_mode:
        receipt = new_receipt("kill", session_id=args.session_id, pid=target.pid)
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
        f"[INFO] SIGTERM sent to session={args.session_id}, PID={target.pid}, "
        f"generation={target.generation}, binding={binding_name}; "
        f"process exit is not confirmed."
    )
    return 0


def _run_signal_fallback(args, target, sender, json_mode, graceful_failure):
    """Send SIGTERM after the graceful precondition or delivery failed."""
    try:
        binding = sender(target, signal.SIGTERM)
    except (WorkspaceKillError, OSError) as error:
        code = str(error) if isinstance(error, WorkspaceKillError) else "signal_failed"
        message = _kill_error_message(code) if isinstance(error, WorkspaceKillError) else f"{type(error).__name__}: {error}"
        exit_code = _kill_failure_exit_code(code) if isinstance(error, WorkspaceKillError) else 4
        if json_mode:
            emit_failure("kill", exit_code, code, message, session_id=args.session_id, pid=target.pid)
        else:
            print(f"[ERROR] SIGTERM fallback failed: {message}", file=sys.stderr)
        return exit_code
    name = binding if isinstance(binding, str) else "unknown"
    message = "SIGTERM submitted after graceful refusal or delivery failure; exit is not confirmed"
    if json_mode:
        receipt = new_receipt("kill", session_id=args.session_id, pid=target.pid)
        receipt.update(ok=True, exit_code=0, delivery_state="signal_sent", message=message,
            response={"signal": "SIGTERM", "signal_number": int(signal.SIGTERM),
                "generation": target.generation, "exit_confirmed": False, "binding": name,
                "graceful_fallback": graceful_failure})
        emit_receipt(receipt)
    else:
        print(f"[INFO] {message} (PID={target.pid}, binding={name})")
    return 0


def _run_graceful(args, target: KillTarget, rows: list[dict], home: str,
                  json_mode: bool, *, enrich=None, collect=None,
                  deliverer=None, report_failure=True):
    """Observe both preconditions, then deliver ``/exit`` through the pipe.

    The ``/exit`` message is delivered only when both states are observed to
    hold. The integrated stop flow captures refusals and delivery failures for
    its verified SIGTERM fallback.

    The seams replace only the two collectors, never the gate itself. A seam that
    replaced the whole gate would let a test (or a future caller) skip the
    precondition check while still reporting a successful delivery, which is the
    one failure this command must never have.
    """
    from cli_topsailai.workspace_kill_graceful import (
        GracefulRefusal,
        deliver_graceful_exit,
        observe_graceful_states,
    )

    session_id = args.session_id
    try:
        row = _row_for_target(rows, target)
        states = observe_graceful_states(row, home, enrich=enrich, collect=collect)
    except GracefulRefusal as refusal:
        failure = {
            "error_code": refusal.error_code, "message": refusal.message,
            "exit_code": _kill_failure_exit_code(refusal.error_code),
        }
        return (_graceful_failure(
            failure["error_code"], failure["message"], target, json_mode, session_id,
        ) if report_failure else (failure["exit_code"], failure))
    except WorkspaceKillError as error:
        failure = {
            "error_code": str(error), "message": _kill_error_message(str(error)),
            "exit_code": _kill_failure_exit_code(str(error)),
        }
        return (_graceful_failure(
            failure["error_code"], failure["message"], target, json_mode,
            session_id,
        ) if report_failure else (failure["exit_code"], failure))

    task_dir = str(Path(home) / "workspace" / "task")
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
        failure = {
            "error_code": "graceful_delivery_failed",
            "message": f"{type(error).__name__}: {error}", "exit_code": 4,
        }
        return (_graceful_failure(
            failure["error_code"], failure["message"], target, json_mode, session_id,
        ) if report_failure else (failure["exit_code"], failure))
    if not getattr(result, "ok", False):
        detail = getattr(result, "error_code", None) or "delivery_failed"
        failure = {
            "error_code": "graceful_delivery_failed",
            "message": f"The exit message was not delivered ({detail})", "exit_code": 4,
        }
        return (_graceful_failure(
            failure["error_code"], failure["message"], target, json_mode,
            session_id,
        ) if report_failure else (failure["exit_code"], failure))

    message = ("The /exit message was written to the agent input pipe after "
               "confirming an idle session lock and an agent waiting for input; "
               "agent exit is not confirmed")
    if json_mode:
        receipt = new_receipt("kill", session_id=session_id, pid=target.pid)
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
        return (0, None) if not report_failure else 0
    print(
        f"[INFO] /exit delivered to session={session_id}, PID={target.pid}, "
        f"generation={target.generation}, session_status="
        f"{states['session_status']}, agent_status={states['agent_status']}; "
        f"agent exit is not confirmed."
    )
    return (0, None) if not report_failure else 0
