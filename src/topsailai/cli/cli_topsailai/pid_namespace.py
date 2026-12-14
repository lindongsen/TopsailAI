"""Resolve a namespace-local PID to the caller-visible session owner.

Author: DawsonLin

The control socket is the primary identity authority. On Linux, ``SO_PEERCRED``
reports the server PID already mapped into this caller's PID namespace, so the
same code works from the host and from inside the agent's container without a
process-table scan. Platforms without peer credentials retain the verified
``NSpid`` fallback: a candidate must hold the evidence file, and the session
must already have answered the heartbeat.
"""

from typing import List, Optional
import os


def resolve_namespace_host_pid(
        namespace_pid: int, session_id: Optional[str], evidence_path: str,
) -> Optional[int]:
    """Return the caller-visible PID proven to own this session's evidence.

    First accept the recorded PID when it owns the evidence in this namespace;
    this is the normal host process and same-container case. Otherwise a
    kernel-reported peer PID is authoritative and is never corrected by a
    process-table guess. ``NSpid`` scanning is used only when peer credentials
    are unavailable after a successful heartbeat. Return ``None`` whenever the
    identity cannot be proved.
    """
    if not isinstance(session_id, str) or not session_id:
        return None
    if type(namespace_pid) is not int or namespace_pid <= 0:
        return None
    from cli_topsailai.log_files import is_process_holding_file
    from cli_topsailai.process_liveness import observe_socket_heartbeat

    if is_process_holding_file(namespace_pid, evidence_path):
        return namespace_pid
    heartbeat = observe_socket_heartbeat(session_id, namespace_pid)
    if heartbeat.alive is not True:
        return None
    if heartbeat.peer_pid is not None:
        if is_process_holding_file(heartbeat.peer_pid, evidence_path):
            return heartbeat.peer_pid
        return None
    for candidate in namespace_pid_candidates(namespace_pid):
        if is_process_holding_file(candidate, evidence_path):
            return candidate
    return None


def namespace_pid_candidates(namespace_pid: int) -> List[int]:
    """Return host PIDs whose ``NSpid`` chain ends at *namespace_pid*.

    ``NSpid`` lists the PID as seen from each namespace level, outermost first,
    so the last field is the innermost value. A process outside any nested
    namespace reports a single field and is therefore only a candidate when it
    equals the recorded number itself.
    """
    candidates: List[int] = []
    try:
        entries = os.listdir(os.sep + "proc")
    except OSError:
        return candidates
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(os.sep, "proc", entry, "status"),
                      encoding="utf-8") as handle:
                for line in handle:
                    if not line.startswith("NSpid:"):
                        continue
                    fields = line.split()
                    if len(fields) > 1 and fields[-1] == str(namespace_pid):
                        candidates.append(int(entry))
                    break
        except OSError:
            continue
    return candidates