"""One authoritative process-liveness probe for every CLI status path.

The CLI previously carried several independent probes: ``os.kill(pid, 0)``,
``/proc/<pid>`` existence, and a newest-file-only scan. They disagreed on
zombies, on reused PIDs and on non-positive PIDs, so the same session could be
reported as running by one command and idle by another.

This module is the single place that answers "does this process exist". It is
three-state on purpose: an unverifiable process must be reported as ``UNKNOWN``
so each caller can apply its own policy instead of silently treating an
unanswerable question as absence.

The Linux process table is the authority. ``/proc`` parsing is reused from
:mod:`cli_topsailai.agent_launch_process` rather than copied, because that
module already owns the zombie and absence proofs.
"""

from __future__ import annotations

import errno
import os
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional

from cli_topsailai.agent_launch_process import (
    _proc_available,
    _process_absent,
    _process_state,
)
from cli_topsailai.log_files import _get_pid_from_stdout_path, _parse_stdout_filename
from cli_topsailai.paths import get_topsailai_home

#: Process state letter reported by the OS for an exited, unreaped process.
_ZOMBIE_STATE = "Z"


class ProcessState(Enum):
    """Outcome of a process-existence probe."""

    ALIVE = "alive"
    DEAD = "dead"
    UNKNOWN = "unknown"


def _valid_pid(pid: object) -> bool:
    """Return whether *pid* is a usable positive process identifier.

    ``bool`` is rejected explicitly because it is an ``int`` subclass, and
    non-positive values are rejected because ``os.kill(0, sig)`` addresses the
    caller's process group while ``os.kill(-1, sig)`` addresses every process
    the caller may signal. Neither is a probe of one process.
    """
    if isinstance(pid, bool):
        return False
    if not isinstance(pid, int):
        return False
    return pid > 0


def pid_state(pid: object) -> ProcessState:
    """Classify one PID as ``ALIVE``, ``DEAD`` or ``UNKNOWN``.

    A zombie is ``DEAD``: it has already terminated and only its exit status is
    pending, so it must never keep a session looking alive. When the process
    table cannot answer, the result is ``UNKNOWN`` so callers fail closed.
    """
    if not _valid_pid(pid):
        return ProcessState.UNKNOWN
    if not _proc_available():
        return _portable_pid_state(pid)
    if _process_absent(pid):
        return ProcessState.DEAD
    state = _process_state(pid)
    if state is None:
        # The entry existed a moment ago but is now unreadable: the process
        # exited between the two reads, so absence is the honest answer.
        return ProcessState.DEAD if _process_absent(pid) else ProcessState.UNKNOWN
    if state == _ZOMBIE_STATE:
        return ProcessState.DEAD
    return ProcessState.ALIVE


def _portable_pid_state(pid: int) -> ProcessState:
    """Classify a PID on a host without a readable ``/proc`` process table.

    ``kill(pid, 0)`` performs the permission and existence check without
    delivering a signal. A permission refusal proves the process exists, while
    an unexplained failure stays ``UNKNOWN``.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return ProcessState.DEAD
    except PermissionError:
        return ProcessState.ALIVE
    except OSError:
        return ProcessState.UNKNOWN
    return ProcessState.ALIVE


def is_pid_alive(pid: object) -> bool:
    """Return whether *pid* is a live, non-zombie process."""
    return pid_state(pid) is ProcessState.ALIVE


#: On-disk identity of a temporary session. ``log_files`` parses
#: ``topsailai.{pid}.session.stdout`` as ``None``, while the display layer uses
#: the literal sentinel ``topsailai``. Both name the same session.
_TEMP_SESSION_ID = "topsailai"


def _matches_session(parsed_session_id: Optional[str], session_id: str) -> bool:
    """Return whether a parsed filename identity names *session_id*.

    The display layer and the storage layer use different identifiers for a
    temporary session, so the display sentinel is translated to the on-disk
    identity before comparing.
    """
    if parsed_session_id == session_id:
        return True
    if session_id == _TEMP_SESSION_ID and parsed_session_id is None:
        return True
    return False


def _session_stdout_candidates(task_dir: str, session_id: str) -> List[str]:
    """Return every session stdout file belonging to *session_id*.

    Every candidate is returned because a newer dead file must not hide an
    older live process for the same session.
    """
    candidates: List[str] = []
    try:
        entries = os.listdir(task_dir)
    except FileNotFoundError:
        return []
    for entry in entries:
        if not entry.endswith(".session.stdout"):
            continue
        parsed_session_id, _pid = _parse_stdout_filename(entry)
        if _matches_session(parsed_session_id, session_id):
            candidates.append(os.path.join(task_dir, entry))
    return candidates


#: Bounded budget for one control-channel heartbeat. A healthy endpoint answers
#: in about 10-15 ms, so this only bounds a busy or wedged handler.
HEARTBEAT_TIMEOUT_SECONDS = 3.0


def _connection_refused(error: Exception) -> bool:
    """Return whether *error* was caused by a refused connection.

    The control transport re-raises with the original ``OSError`` as its
    cause, so the errno survives classification and no locale-dependent
    message text is inspected.
    """
    cause = error.__cause__
    return getattr(cause, "errno", None) == errno.ECONNREFUSED

@dataclass(frozen=True)
class HeartbeatObservation:
    """One control-channel liveness answer and its kernel peer PID."""

    alive: Optional[bool]
    peer_pid: Optional[int] = None


def observe_socket_heartbeat(
    session_id: str, pid: object, *, home: Optional[str] = None,
    timeout: float = HEARTBEAT_TIMEOUT_SECONDS,
) -> HeartbeatObservation:
    """Probe one session control socket and retain its kernel peer identity."""
    if not session_id or not _valid_pid(pid):
        return HeartbeatObservation(None)
    base = home or get_topsailai_home()
    socket_path = os.path.join(
        base, "workspace", "task", f"{session_id}.{pid}.session.sock"
    )
    if not os.path.exists(socket_path):
        return HeartbeatObservation(None)
    from cli_topsailai.runtime_control import ControlDeliveryError, send_to_control

    try:
        result = send_to_control(socket_path, "heartbeat", {}, timeout=timeout)
    except ControlDeliveryError as error:
        # A refused connection proves the listener is gone. The transport
        # classifies by errno, so this check never depends on locale text.
        if _connection_refused(error):
            return HeartbeatObservation(False)
        return HeartbeatObservation(None)
    # A correlated ok response proves liveness. ``peer_pid`` is kernel-reported
    # when supported and already mapped into this caller's PID namespace.
    peer_pid = getattr(result, "peer_pid", None)
    if type(peer_pid) is not int or peer_pid <= 0:
        peer_pid = None
    return HeartbeatObservation(True, peer_pid)


def socket_heartbeat_alive(
    session_id: str, pid: object, *, home: Optional[str] = None,
    timeout: float = HEARTBEAT_TIMEOUT_SECONDS,
) -> Optional[bool]:
    """Return the established three-state heartbeat liveness answer.

    The structured peer identity stays available through
    :func:`observe_socket_heartbeat`; this compatibility wrapper preserves the
    boolean contract used by cleanup and status callers.
    """
    return observe_socket_heartbeat(
        session_id, pid, home=home, timeout=timeout).alive


def _candidate_liveness(session_id: str, pid: Optional[int], base: str) -> str:
    """Classify one stdout candidate as ``live``, ``dead`` or ``unknown``.

    The control channel answers for its own process, so a successful heartbeat
    is the strongest available proof of a live session; the process table is
    the fallback for a session whose channel is absent or unresponsive.
    """
    if socket_heartbeat_alive(session_id, pid, home=base) is True:
        return "live"
    state = pid_state(pid)
    if state is ProcessState.ALIVE:
        return "live"
    if state is ProcessState.UNKNOWN:
        return "unknown"
    return "dead"


def session_liveness(session_id: str, *, home: Optional[str] = None) -> str:
    """Return ``live``, ``idle`` or ``unknown`` for one session identity.

    A single live candidate proves the session is running. An unverifiable
    candidate makes the answer ``unknown`` so a caller that is about to resume
    or signal the session fails closed instead of assuming it is idle.
    """
    if not session_id:
        return "unknown"
    base = home or get_topsailai_home()
    task_dir = os.path.join(base, "workspace", "task")
    try:
        candidates = _session_stdout_candidates(task_dir, session_id)
    except OSError:
        return "unknown"
    if not candidates:
        return "idle"
    unknown = False
    for path in candidates:
        pid = _get_pid_from_stdout_path(path)
        state = _candidate_liveness(session_id, pid, base)
        if state == "live":
            return "live"
        if state == "unknown":
            unknown = True
    return "unknown" if unknown else "idle"


def live_session_pid(session_id: str, *, home: Optional[str] = None) -> Optional[int]:
    """Return the PID that proves *session_id* is live, or ``None``.

    The PID is resolved with exactly the same rule as :func:`session_liveness`,
    so a caller that reports a session as running queries the process that
    produced that answer instead of guessing from the newest stdout file. A
    session that is idle or unverifiable yields ``None``, because neither state
    names a process worth contacting.
    """
    if not session_id:
        return None
    base = home or get_topsailai_home()
    task_dir = os.path.join(base, "workspace", "task")
    try:
        candidates = _session_stdout_candidates(task_dir, session_id)
    except OSError:
        return None
    for path in candidates:
        pid = _get_pid_from_stdout_path(path)
        if _candidate_liveness(session_id, pid, base) == "live":
            return pid
    return None
