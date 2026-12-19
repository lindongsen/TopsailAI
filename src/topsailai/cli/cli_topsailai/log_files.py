"""Log file discovery, filename parsing, and process detection helpers."""

import ctypes
import os
import re
import subprocess
from typing import Callable, List, Optional, Tuple

from cli_topsailai.constants import (
    TEMP_SESSION_ID,
    TEMP_SESSION_MARKER,
    _TEMP_SESSION_ID,
    _TEMP_SESSION_MARKER,
)
from cli_topsailai.process import register_process, unregister_process


# Linux statx constants for retrieving file birth time.
_AT_FDCWD = -100
_STATX_BTIME = 0x00000800


class _StatxTimestamp(ctypes.Structure):
    _fields_ = [
        ("tv_sec", ctypes.c_int64),
        ("tv_nsec", ctypes.c_uint32),
        ("__reserved", ctypes.c_int32),
    ]


class _Statx(ctypes.Structure):
    _fields_ = [
        ("stx_mask", ctypes.c_uint32),
        ("stx_blksize", ctypes.c_uint32),
        ("stx_attributes", ctypes.c_uint64),
        ("stx_nlink", ctypes.c_uint32),
        ("stx_uid", ctypes.c_uint32),
        ("stx_gid", ctypes.c_uint32),
        ("stx_mode", ctypes.c_uint16),
        ("__spare0", ctypes.c_uint16 * 1),
        ("stx_ino", ctypes.c_uint64),
        ("stx_size", ctypes.c_uint64),
        ("stx_blocks", ctypes.c_uint64),
        ("stx_attributes_mask", ctypes.c_uint64),
        ("stx_atime", _StatxTimestamp),
        ("stx_btime", _StatxTimestamp),
        ("stx_ctime", _StatxTimestamp),
        ("stx_mtime", _StatxTimestamp),
        ("stx_rdev_major", ctypes.c_uint32),
        ("stx_rdev_minor", ctypes.c_uint32),
        ("stx_dev_major", ctypes.c_uint32),
        ("stx_dev_minor", ctypes.c_uint32),
        ("__spare2", ctypes.c_uint64 * 14),
    ]


def _get_birth_time(path: str) -> Optional[float]:
    """
    Return the file birth time as a float timestamp, or None if unavailable.

    Priority:
      1. ``os.stat().st_birthtime`` (available on macOS, Windows, some BSDs).
      2. The ``statx`` syscall with ``STATX_BTIME`` (Linux 4.11+).
      3. ``None`` if neither source can provide a birth time.
    """
    try:
        st = os.stat(path)
    except OSError:
        return None

    birth = getattr(st, "st_birthtime", None)
    if birth is not None:
        return float(birth)

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        statx = libc.statx
        statx.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(_Statx),
        ]
        statx.restype = ctypes.c_int
        buf = _Statx()
        rc = statx(_AT_FDCWD, os.fsencode(path), 0, _STATX_BTIME, ctypes.byref(buf))
        if rc == 0 and (buf.stx_mask & _STATX_BTIME):
            return buf.stx_btime.tv_sec + buf.stx_btime.tv_nsec / 1e9
    except (OSError, AttributeError, ctypes.ArgumentError):
        pass

    return None


def _parse_stdout_filename(filename: str) -> Tuple[Optional[str], Optional[int]]:
    """
    Parse a session/task stdout filename.

    Filename conventions:
      - Session stdout: ``{session_id}.{pid}.session.stdout``
        The ``{pid}`` is the session process PID.  When ``{session_id}`` is
        ``topsailai`` the session id is undefined and is displayed as ``(temp)``.
      - Task stdout: ``{session_id}.{pid}[.{other}].task.stdout``
        The ``{pid}`` is the task (child) process PID.  ``{other}`` is an
        optional extra identifier.  ``topsailai`` as ``{session_id}`` means the
        same as for session stdout.

    Backward-compatible legacy formats are also accepted:
      - ``topsailai.{pid}.session.stdout`` / ``topsailai.{pid}.task.stdout``
      - ``{name}.{pid}.stdout`` / ``{name}.{pid}.stderr`` (generic)

    Returns:
        Tuple of (session_id, pid). session_id is None for temp sessions;
        pid is None if the filename does not match the expected format.
    """
    if filename.endswith(".task.stdout"):
        base = filename[: -len(".task.stdout")]
        if not base:
            return None, None
        parts = base.split(".")

        # Standard format: {session_id}.{pid}[.{other...}]
        # or topsailai.{pid}[.{other...}] for temp sessions.
        if len(parts) >= 2:
            try:
                pid = int(parts[1])
            except ValueError:
                return None, None
            session_id = None if parts[0] == "topsailai" else parts[0]
            return session_id, pid

    if filename.endswith((".session.stdout", ".session.stderr")):
        base = filename[: -len(".session.stdout")]
        if not base:
            return None, None

        parts = base.split(".")
        if len(parts) == 2 and parts[0] == "topsailai":
            # topsailai.{pid}.session.stdout
            try:
                return None, int(parts[1])
            except ValueError:
                return None, None

        # {session_id}.{pid}.session.stdout (pid is the last dot-separated part)
        try:
            pid = int(parts[-1])
        except ValueError:
            return None, None
        session_id = ".".join(parts[:-1])
        return session_id, pid

    # Generic .stdout / .stderr files: {name}.{pid}.stdout
    if filename.endswith(".stdout") or filename.endswith(".stderr"):
        base = filename.rsplit(".", 1)[0]
        if not base:
            return None, None
        parts = base.split(".")
        try:
            pid = int(parts[-1])
        except ValueError:
            return None, None
        return None, pid

    return None, None


def parse_stdout_filename(filename: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Parse a session/task stdout filename into string identifiers.

    This is a thin wrapper around :func:`_parse_stdout_filename` that returns
    ``session_id`` and ``pid`` as strings. Temporary sessions (filenames
    starting with ``topsailai.``) are represented by the literal string
    ``"topsailai"`` so callers can build paths without special-casing ``None``.

    Returns:
        Tuple of (session_id, pid). Either value may be ``None`` when the
        filename does not match a known stdout convention.
    """
    session_id, pid = _parse_stdout_filename(filename)
    if session_id is None and pid is not None and filename.startswith("topsailai."):
        session_id = "topsailai"
    return session_id, str(pid) if pid is not None else None


def _get_pid_from_stdout_path(stdout_path: str) -> Optional[int]:
    """
    Extract the session process PID from a stdout file path.

    The stdout filename is created by the session process using its own PID
    (e.g. ``{session_id}.{pid}.session.stdout``).  This is more reliable than
    scanning for processes that currently have the file open, because other
    tools such as ``tail -f`` or stream watchers may also hold the file open
    and appear first in ``lsof`` output.

    Args:
        stdout_path: Absolute path to the session stdout file.

    Returns:
        The PID embedded in the filename, or ``None`` if the filename does
        not follow the expected convention.
    """
    if not stdout_path:
        return None
    filename = os.path.basename(stdout_path)
    _session_id, pid = _parse_stdout_filename(filename)
    return pid


def is_task_stdout_path(stdout_path: Optional[str]) -> bool:
    """Report whether a stdout path is the task kind rather than the session kind.

    The two stdout kinds are one ownership convention with two kinds: a session
    process writes ``{session}.{pid}.session.stdout`` while a task agent runs
    with session tee disabled and writes only ``{session}.{pid}[.{task_id}].task.stdout``.
    A caller that must address the process that wrote the file needs to know
    which kind it holds, so the suffix test lives here once instead of being
    re-spelled at each call site.
    """
    if not stdout_path:
        return False
    return os.path.basename(stdout_path).endswith(".task.stdout")


def _is_temp_session(session_id: Optional[str]) -> bool:
    """Return True if the session_id represents a temporary session."""
    return session_id == "topsailai"


def _display_session_id(session_id: Optional[str], is_task: bool = False) -> str:
    """Return the user-facing label for a session id."""
    if _is_temp_session(session_id):
        label = "(temp)"
    else:
        label = session_id or "-"
    if is_task:
        label = f"(task) {label}"
    return label


# Public alias used by formatting helpers and other modules.
display_session_id = _display_session_id


def discover_log_files(
    task_dir: str,
    on_item: Optional[Callable[[dict], None]] = None,
) -> List[dict]:
    """
    Discover all .stdout and .stderr log files in the task directory.
    Supports .session.stdout, .task.stdout, and generic naming conventions.

    If *on_item* is provided, it is invoked for each discovered file dict
    before the final sorted list is returned.  This lets callers show
    incremental progress while scanning a large task directory.
    """
    log_files = []
    if not os.path.isdir(task_dir):
        return log_files

    for entry in os.listdir(task_dir):
        if not (entry.endswith(".stdout") or entry.endswith(".stderr")):
            continue
        full_path = os.path.join(task_dir, entry)
        if not os.path.isfile(full_path):
            continue

        session_id = None
        pid = None
        is_task = False
        if entry.endswith((".session.stdout", ".session.stderr", ".task.stdout")):
            session_id, pid = _parse_stdout_filename(entry)
            is_task = entry.endswith(".task.stdout")
            # Skip files that do not match the expected naming convention.
            if pid is None:
                continue
            # Temp sessions have no real session id; expose a user-facing label.
            if session_id is None and entry.startswith("topsailai."):
                session_id = "(temp)"
        elif entry.endswith(".stdout") or entry.endswith(".stderr"):
            session_id, pid = _parse_stdout_filename(entry)

        stat_info = os.stat(full_path)
        # Prefer real birth time when available. On Linux this requires the
        # statx syscall; fall back to st_ctime (inode change time) otherwise.
        created = _get_birth_time(full_path)
        if created is None:
            created = stat_info.st_ctime
        file_info = {
            "filename": entry,
            "path": full_path,
            "session_id": session_id,
            "is_task": is_task,
            "pid": pid,
            "size": stat_info.st_size,
            "mtime": stat_info.st_mtime,
            "ctime": created,
        }
        log_files.append(file_info)
        if on_item is not None:
            on_item(file_info)

    session_pids = {
        item["session_id"]: item["pid"]
        for item in log_files
        if not item["is_task"] and item["session_id"] not in (None, "(temp)")
    }
    for item in log_files:
        if item["is_task"]:
            item["session_pid"] = session_pids.get(item["session_id"])
        else:
            item["session_pid"] = item["pid"]

    # Creation time is the primary order. Files created within the same
    # timestamp tick share a ctime, so the filename is the deterministic
    # tiebreaker; without it the result would follow os.listdir order and
    # change between runs.
    log_files.sort(key=lambda x: (x["ctime"], x["filename"]))
    return log_files


class SessionSelectorError(ValueError):
    """Report an unusable session selector before any discovery work."""


def parse_session_selector(value: Optional[str]) -> Optional[List[str]]:
    """Parse a comma-separated session selector into exact session IDs.

    ``None`` means "no filter" and is returned unchanged. An empty or
    whitespace-only value is rejected, because "select nothing" and "select
    everything" are opposite meanings that must never be confused. Whitespace
    around each ID is stripped, empty segments are dropped, duplicates are
    removed while preserving first-seen order, and the on-disk temporary
    identity ``topsailai`` is normalized to the display label ``(temp)`` so
    both spellings select the same rows.

    Args:
        value: Raw selector text, or ``None`` when no selector was given.

    Returns:
        The ordered distinct session IDs, or ``None`` for no filter.

    Raises:
        SessionSelectorError: The value is not a string or names no session.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise SessionSelectorError("session selector must be a string")

    selected: List[str] = []
    seen = set()
    for part in value.split(","):
        session_id = part.strip()
        if not session_id:
            continue
        if session_id == TEMP_SESSION_ID:
            session_id = TEMP_SESSION_MARKER
        if session_id in seen:
            continue
        seen.add(session_id)
        selected.append(session_id)

    if not selected:
        raise SessionSelectorError(
            "session selector must name at least one session ID"
        )
    return selected


def parse_pid_selector(value: Optional[str]) -> Optional[List[int]]:
    """Parse a comma-separated PID selector into exact positive PIDs.

    ``None`` means "no filter" and is returned unchanged. An empty or
    whitespace-only value is rejected for the same reason as the session
    selector: "select nothing" and "select everything" must never be confused.
    Whitespace around each PID is stripped, empty segments are dropped, and
    duplicates are removed while preserving first-seen order. A non-numeric,
    zero or negative PID is rejected, because no process can own such a PID and
    silently ignoring it would widen the inventory instead of narrowing it.

    Args:
        value: Raw selector text, or ``None`` when no selector was given.

    Returns:
        The ordered distinct PIDs, or ``None`` for no filter.

    Raises:
        SessionSelectorError: The value is not a string, names no PID, or
            contains a value that cannot be a process ID.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise SessionSelectorError("pid selector must be a string")

    selected: List[int] = []
    seen = set()
    for part in value.split(","):
        text = part.strip()
        if not text:
            continue
        try:
            pid = int(text)
        except ValueError as error:
            raise SessionSelectorError(
                "pid selector must contain only integers"
            ) from error
        if pid <= 0:
            raise SessionSelectorError("pid selector must be positive")
        if pid in seen:
            continue
        seen.add(pid)
        selected.append(pid)

    if not selected:
        raise SessionSelectorError("pid selector must name at least one PID")
    return selected


def filter_log_files_by_session(
    files: List[dict],
    session_ids: Optional[List[str]],
) -> List[dict]:
    """Keep only the rows belonging to the selected sessions.

    Task rows carry the same ``session_id`` as their parent session row, so a
    session and its tasks stay together. ``None`` means no filter and returns
    the input unchanged. Rows without a session identity (generic log files)
    are excluded whenever a filter is active, because they cannot be selected.

    Args:
        files: Discovered log file records.
        session_ids: Exact session IDs to keep, or ``None`` for no filter.

    Returns:
        The retained records in their original order.
    """
    if session_ids is None:
        return files
    selected = set(session_ids)
    return [item for item in files if item.get("session_id") in selected]


def discover_workspace_log_files(
    task_dir: str,
    on_item: Optional[Callable[[dict], None]] = None,
    *,
    include_completed: bool = False,
    session_ids: Optional[List[str]] = None,
) -> List[dict]:
    """Hide every completed session using exact metadata before display.

    ``include_completed`` is an explicit opt-in used by the ``r all`` command.
    Metadata is read for every retained row before the filter decision, so
    requesting completed rows adds no extra I/O. The ``_workspace_meta_pid``
    and ``_workspace_meta_snapshot`` markers are always attached before the
    drop so hostname and session-name enrichment still work for retained rows.

    ``session_ids`` restricts the result to the named sessions. The restriction
    is applied immediately after discovery, so an unselected row costs no
    session-metadata read and no session-info lookup. Task rows share their
    parent's ``session_id`` and are therefore retained with it, and the
    ambiguity check for a task's parent PID still sees every row of that
    session because the filter never splits one session's rows.
    """
    from cli_topsailai.session_meta import SessionMetaError, read_session_meta

    files = filter_log_files_by_session(discover_log_files(task_dir), session_ids)
    session_candidates = {}
    for item in files:
        if not item.get("is_task"):
            session_candidates.setdefault(item.get("session_id"), set()).add(item.get("pid"))
    home = os.path.dirname(os.path.dirname(task_dir))
    metadata = {}

    def read_meta(session_id: str, pid: int) -> Optional[dict]:
        """Read one exact record once per scan, caching absence as ``None``."""
        key = (session_id, pid)
        if key not in metadata:
            try:
                metadata[key] = read_session_meta(home, session_id, pid).data
            except SessionMetaError:
                metadata[key] = None
        return metadata[key]

    visible = []
    for item in files:
        session_id = item.get("session_id")
        # A row describes the process that wrote its log file, so its own
        # filename PID is the identity its record must match. A task row's
        # ``session_pid`` names the parent session process, which is a different
        # process and therefore a different record.
        pid = item.get("pid")
        item["_workspace_meta_pid"] = pid
        if session_id in (None, "", "(temp)") or type(pid) is not int:
            visible.append(item)
            if on_item is not None:
                on_item(item)
            continue
        # Completion is a session-level fact: a worker that finished must not
        # disappear while the session it belongs to is still running, so a task
        # row is judged by its parent's record. An ambiguous parent is never
        # guessed, because dropping a row on a guess would hide a live worker.
        # The parent record is read first and cached across the session's rows,
        # so a dropped worker costs one shared read instead of its own.
        completion = None
        if item.get("is_task"):
            parent_pid = item.get("session_pid")
            if (len(session_candidates.get(session_id, ())) == 1
                    and type(parent_pid) is int):
                completion = read_meta(session_id, parent_pid)
        else:
            completion = read_meta(session_id, pid)
        if (not include_completed and completion is not None
                and completion.get("status") == "completed"):
            continue
        # The row survives, so its own record is now needed for the hostname,
        # the session-name fallback and the completion marker.
        data = read_meta(session_id, pid)
        item["_workspace_meta_snapshot"] = (home, session_id, pid, data)
        visible.append(item)
        if on_item is not None:
            on_item(item)
    return visible


def get_file_pid(filepath: str) -> Optional[int]:
    """
    Extract the PID associated with a stdout/stderr log file.

    The PID is parsed from the filename itself (e.g.
    ``{session_id}.{pid}.task.stdout``). A filename without a parseable PID has
    no PID: it is never resolved by asking which process currently holds the
    file, because ``tail -f`` and stream watchers also hold it and would be
    reported instead of the session process.
    """
    if not filepath:
        return None

    filename = os.path.basename(filepath)
    _session_id, pid = _parse_stdout_filename(filename)
    return pid


def is_process_holding_file(pid: int, filepath: str) -> bool:
    """Return whether *pid* currently has *filepath* open.

    Linux exposes process descriptors through ``/proc/<pid>/fd``. On systems
    without that interface, fall back to the existing portable best-effort
    file-use check.
    """
    if not pid or not filepath or not os.path.exists(filepath):
        return False

    fd_dir = os.path.join(os.sep, "proc", str(pid), "fd")
    if os.path.isdir(fd_dir):
        expected = os.path.realpath(filepath)
        try:
            for entry in os.listdir(fd_dir):
                try:
                    if os.path.realpath(os.path.join(fd_dir, entry)) == expected:
                        return True
                except OSError:
                    continue
        except OSError:
            return False
        return False

    return is_file_in_use(filepath)


def is_session_pipe_open(file_info: dict) -> bool:
    """Return whether a discovered process holds an existing session pipe.

    The pipe file name carries the recorded PID, while the process holding it
    may be the caller-visible owner resolved across a PID namespace. The
    liveness-gated ``workspace_pid`` names that proven owner, so it is the
    holder probed for the row's own pipe; the recorded PID stays the file key.
    """
    row_pid = file_info.get("pid")
    session_pid = file_info.get("session_pid")
    holder_pid = file_info.get("workspace_pid")
    path = file_info.get("path")
    session_id = file_info.get("session_id")
    if not path or not session_id:
        return False

    task_dir = os.path.dirname(path)
    checked = set()
    for pid in (row_pid, session_pid):
        if not pid or pid in checked:
            continue
        checked.add(pid)
        pipe_path = _build_pipe_path(task_dir, session_id, pid)
        holder = (
            holder_pid
            if pid == row_pid and type(holder_pid) is int and holder_pid > 0
            else pid
        )
        if is_process_holding_file(holder, pipe_path):
            return True
    return False


def _proc_available() -> bool:
    """Return whether this host exposes the Linux ``/proc`` process table."""
    if os.name != "posix":
        return False
    try:
        os.stat("/proc/self/stat")
    except OSError:
        return False
    return True


def _proc_holds_file(filepath: str) -> Optional[bool]:
    """Answer "is *filepath* open" from the process table, or None if unknown.

    Every process descriptor is compared by resolved path, so a holder is found
    without spawning a tool. ``None`` means the process table cannot answer and
    the caller must fall back to a portable check.
    """
    if not _proc_available():
        return None
    expected = os.path.realpath(filepath)
    try:
        pids = os.listdir("/proc")
    except OSError:
        return None
    for entry in pids:
        if not entry.isdigit():
            continue
        fd_dir = os.path.join("/proc", entry, "fd")
        try:
            descriptors = os.listdir(fd_dir)
        except OSError:
            # The process exited, or its descriptors are not readable.
            continue
        for descriptor in descriptors:
            try:
                if os.path.realpath(os.path.join(fd_dir, descriptor)) == expected:
                    return True
            except OSError:
                continue
    return False


def is_file_in_use(filepath: str) -> bool:
    """Return True if any process currently has *filepath* open.

    The Linux process table answers first, because it needs no external tool.
    ``lsof`` and then ``fuser`` are used only when the process table is
    unavailable. If no tool is available or none reports a holder, the file is
    considered not in use. All spawned subprocesses are tracked and cleaned up.
    """
    if not filepath or not os.path.exists(filepath):
        return False

    held = _proc_holds_file(filepath)
    if held is not None:
        return held

    for cmd in (["lsof", "-t", filepath], ["fuser", filepath]):
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            register_process(proc)
            try:
                stdout, _ = proc.communicate(timeout=3)
                if proc.returncode == 0 and stdout.strip():
                    return True
            finally:
                unregister_process(proc)
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=1)
        except Exception:
            pass

    return False


def _find_session_stdout_file(task_dir: str, session_id: str) -> Optional[str]:
    """
    Find the most recent session stdout file for a session.

    Only ``*.session.stdout`` files are considered because they are created
    by the session process using its own PID.  Task stdout files
    (``*.task.stdout``) belong to child task processes and must not be used
    to resolve the session's named pipe.
    """
    if not os.path.isdir(task_dir):
        return None

    candidates = []
    for entry in os.listdir(task_dir):
        if not entry.endswith(".session.stdout"):
            continue
        full_path = os.path.join(task_dir, entry)
        if not os.path.isfile(full_path):
            continue
        sid, _pid = _parse_stdout_filename(entry)
        if sid == session_id or (sid is None and session_id == _TEMP_SESSION_ID):
            try:
                mtime = os.path.getmtime(full_path)
            except OSError:
                continue
            candidates.append((full_path, mtime))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[1], reverse=True)
    return candidates[0][0]


def _build_pipe_path(task_dir: str, session_id: str, pid: int) -> str:
    """Build the named-pipe path for a session and process."""
    if session_id == _TEMP_SESSION_MARKER:
        session_id = _TEMP_SESSION_ID
    return os.path.join(task_dir, f"{session_id}.{pid}.session.pipe")


def _resolve_literal_session_id(arg: str) -> str:
    """Map user-facing '(temp)' back to the internal temporary session ID."""
    if arg == _TEMP_SESSION_MARKER:
        return _TEMP_SESSION_ID
    return arg


def _resolve_session_id_from_arg(
    arg: str, task_dir: str, log_files: List[dict], allow_temp: bool = False
) -> Optional[str]:
    """
    Resolve a session identifier from a command argument.

    Numeric arguments are mapped to the corresponding 1-based entry in the
    file list. Literal session IDs are returned as-is, with '(temp)' mapped
    to the internal temporary session ID.

    By default, temporary sessions are excluded when resolving by numeric
    index to avoid accidentally targeting a transient session. Callers that
    explicitly want to allow this (e.g. /send) can pass allow_temp=True.
    """
    arg = arg.strip()
    if not arg:
        return None
    if arg.isdigit():
        idx = int(arg) - 1
        if idx < 0 or idx >= len(log_files):
            return None
        entry = log_files[idx]
        session_id = entry.get("session_id", "")
        if session_id == _TEMP_SESSION_MARKER:
            if not allow_temp:
                return None
            session_id = _TEMP_SESSION_ID
        return session_id

    session_id = _resolve_literal_session_id(arg)
    return session_id if session_id else None


def _resolve_send_target_from_arg(
    arg: str, log_files: List[dict]
) -> Optional[Tuple[str, Optional[str], Optional[int]]]:
    """
    Resolve a /send argument to a concrete session target.

    Returns a tuple of (session_id, stdout_path, pid). For numeric selections
    the exact stdout file path and the PID recorded in the task list entry are
    returned so that temporary sessions are not confused with each other and
    the caller can prefer the list-recorded PID. For named session IDs the
    stdout path and pid are left None and resolved later.
    """
    arg = arg.strip()
    if not arg:
        return None
    if arg.isdigit():
        idx = int(arg) - 1
        if idx < 0 or idx >= len(log_files):
            return None
        entry = log_files[idx]
        session_id = entry.get("session_id", "")
        if session_id == _TEMP_SESSION_MARKER:
            session_id = _TEMP_SESSION_ID
        return session_id, entry.get("path"), entry.get("pid")

    session_id = _resolve_session_id_from_arg(arg, "", log_files, allow_temp=True)
    return (session_id, None, None) if session_id else None
