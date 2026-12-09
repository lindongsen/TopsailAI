"""Reap the driver's own analysis sessions after the driver process exits.

The analysis agent runs inside the driver process, so every analysis session
owner record carries the driver's own PID. ``SessionActivityProbe.can_clean()``
authorizes deletion only after a fresh ``STOPPED`` observation, which can never
hold while the driver is alive. Deleting from the driver's own ``finally`` block
or from a plain ``atexit`` handler is therefore refused every single time.

This module keeps the guard untouched and moves the deletion to a detached child
process that outlives the driver. The child waits for the driver PID to
disappear, so the observation is ``STOPPED`` and the existing authorization path
approves the deletion.

Author: DawsonLin
"""

import argparse
import atexit
import json
import logging
import os
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

logger = logging.getLogger(__name__)

REAPER_ENABLED_ENV = "TOPSAILAI_SESSION_DRIVER_REAPER_ENABLED"
REAPER_TIMEOUT_ENV = "TOPSAILAI_SESSION_DRIVER_REAPER_TIMEOUT"
REAPER_POLL_ENV = "TOPSAILAI_SESSION_DRIVER_REAPER_POLL_INTERVAL"
REAPER_LOG_MAX_BYTES_ENV = "TOPSAILAI_SESSION_DRIVER_REAPER_LOG_MAX_BYTES"
REAPER_LOG_MAX_BACKUPS_ENV = "TOPSAILAI_SESSION_DRIVER_REAPER_LOG_MAX_BACKUPS"

DEFAULT_TIMEOUT = 300
DEFAULT_POLL_INTERVAL = 0.5
DEFAULT_LOG_MAX_BYTES = 1024 * 1024
DEFAULT_LOG_MAX_BACKUPS = 3
REAPER_LOG_NAME = "session_agent_driver_reaper.log"

_TRACKED = set()
_TRACKED_LOCK = threading.Lock()
_REGISTERED = False


def _read_int_env(name, default):
    """Read a positive integer environment variable with a safe fallback."""
    try:
        value = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _read_float_env(name, default):
    """Read a positive float environment variable with a safe fallback."""
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def track_session(session_id):
    """Remember one analysis session so the exit reaper can delete it later.

    Tracking is skipped when the reaper is disabled, so a disabled reaper can
    never leave a pending spawn behind at interpreter exit.
    """
    if not isinstance(session_id, str) or not session_id:
        return
    if not _is_enabled():
        return
    with _TRACKED_LOCK:
        _TRACKED.add(session_id)


def tracked_sessions():
    """Return the analysis sessions tracked by this process as a sorted tuple."""
    with _TRACKED_LOCK:
        return tuple(sorted(_TRACKED))


def _is_enabled():
    """Return whether the exit reaper may spawn a child process."""
    return os.environ.get(REAPER_ENABLED_ENV, "1").strip().lower() not in (
        "0", "false", "no", "off",
    )


def register_exit_reaper():
    """Register the exit handler once per process."""
    global _REGISTERED
    with _TRACKED_LOCK:
        if _REGISTERED:
            return
        _REGISTERED = True
    atexit.register(_spawn_reaper)


def _resolve_module_path() -> Path:
    """Return this module's own path without trusting the working directory.

    An absolute ``__file__`` is authoritative and is used first, because a
    module imported by another program (a test runner, for example) has an
    unrelated ``sys.argv[0]``. A compiled module embeds a *relative*
    ``__file__``, which resolves against the current working directory, so in
    that case ``sys.argv[0]`` — the absolute path the launcher execs — is the
    only trustworthy anchor.
    """
    module_file = globals().get("__file__")
    if module_file:
        candidate = Path(module_file)
        if candidate.is_absolute():
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = None
            if resolved is not None and resolved.is_file():
                return resolved
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0:
        try:
            resolved = Path(argv0).resolve()
        except OSError:
            resolved = None
        if resolved is not None and resolved.is_file():
            return resolved
    if module_file:
        return Path(module_file).resolve()
    return Path.cwd() / "driver_reaper.py"


def _runtime_is_compiled() -> bool:
    """Return whether this process runs as a compiled binary.

    A compiled installation exposes its own binary through ``sys.executable``
    instead of a Python interpreter, so the reaper cannot be started as a
    separate script file and must be dispatched through that binary.
    """
    executable = getattr(sys, "executable", "") or ""
    return bool(executable) and not Path(executable).name.lower().startswith("python")


def build_reaper_command(parent_pid, home, session_ids):
    """Build the detached reaper command line for one parent process.

    A source run starts the reaper module with the interpreter. A compiled run
    has no interpreter and no standalone reaper file, so it re-enters the same
    binary with ``--reaper`` and lets the entry dispatch to this module.
    """
    payload = [
        "--parent-pid", str(parent_pid),
        "--home", str(home),
        "--sessions", json.dumps(list(session_ids)),
    ]
    if _runtime_is_compiled():
        return [sys.executable, "--reaper"] + payload
    return [sys.executable, str(_resolve_module_path())] + payload


def _child_environment(home):
    """Return the child environment with the resolved home exported.

    The reaper is disabled in the child so a reaper can never spawn another one.
    """
    environment = dict(os.environ)
    environment["TOPSAILAI_HOME"] = str(home)
    environment[REAPER_ENABLED_ENV] = "0"
    return environment


def _spawn_reaper():
    """Spawn one detached reaper for the sessions tracked by this process."""
    if not _is_enabled():
        logger.info("session reaper disabled by %s", REAPER_ENABLED_ENV)
        return
    session_ids = tracked_sessions()
    if not session_ids:
        return
    home = os.environ.get("TOPSAILAI_HOME", "")
    if not home:
        logger.warning("cannot spawn session reaper: TOPSAILAI_HOME is unset")
        return
    # Make the value absolute here: the child imports the framework, which
    # re-reads TOPSAILAI_HOME, so a relative value would be resolved twice.
    # Symbolic links stay unresolved so the spelling matches the folder
    # constants and the home recorded in the database.
    home = os.path.abspath(os.path.expanduser(home))
    command = build_reaper_command(os.getpid(), home, session_ids)
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=_child_environment(home),
        )
    except Exception as error:  # noqa: BLE001 - exit must never fail on cleanup
        logger.warning("cannot spawn session reaper: %s", error)
        return
    logger.info(
        "spawned session reaper pid=%s for %d analysis session(s)",
        process.pid, len(session_ids),
    )


def _pid_alive(pid):
    """Return whether *pid* is alive using a signal-zero probe."""
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def wait_for_parent_exit(parent_pid, timeout, poll_interval, observer=None):
    """Return True once the parent PID is gone, False when the wait times out."""
    observe = observer or _pid_alive
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not observe(parent_pid):
            return True
        time.sleep(poll_interval)
    return not observe(parent_pid)


def _owner_pattern():
    """Return the framework owner-record pattern, or None when unavailable.

    The pattern is the framework's single authoritative definition of an owner
    record. Reusing it avoids a second suffix list that would silently drift.
    """
    try:
        from topsailai.context.session_activity import _OWNER_PATTERN
    except Exception as error:  # noqa: BLE001 - fail closed and preserve files
        logger.warning("cannot load the owner record pattern: %s", error)
        return None
    return _OWNER_PATTERN


def find_owner_records(task_dir, session_id):
    """Return every owner record on disk that belongs to *session_id*."""
    pattern = _owner_pattern()
    if pattern is None:
        return []
    directory = Path(task_dir)
    try:
        entries = sorted(directory.iterdir())
    except OSError as error:
        logger.warning("cannot list task directory %s: %s", directory, error)
        return []
    records = []
    for entry in entries:
        match = pattern.fullmatch(entry.name)
        if match is None or match.group(1) != session_id:
            continue
        records.append(entry)
    return records


def _deletion_order(records):
    """Order owner records so the authorization evidence is deleted last.

    ``SessionActivityProbe`` authorizes cleanup only from a complete ``meta``
    record, and ``_delete_owner_records`` re-checks that authorization before
    every deletion. Deleting ``meta`` first would therefore make every later
    check fail and leave the remaining records on disk forever. The sort is
    stable, so the alphabetical order inside each group is preserved.
    """
    return sorted(records, key=lambda path: path.name.endswith(".session.meta"))


def _delete_owner_records(task_dir, session_id, probe):
    """Delete every owner record, keeping the authorization evidence last.

    Returns:
        tuple: ``(deleted, preserved)`` paths. ``preserved`` holds every record
        that survived, including the ones skipped after an unauthorized check,
        so a caller can report what actually happened.
    """
    records = _deletion_order(find_owner_records(task_dir, session_id))
    deleted = []
    preserved = []
    for index, path in enumerate(records):
        if not probe.can_clean(session_id):
            logger.warning("preserved owner record %s: cleanup not authorized", path)
            preserved.extend(records[index:])
            break
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as error:
            logger.error("cannot delete owner record %s: %s", path, error)
            preserved.append(path)
            continue
        logger.info("deleted owner record %s", path)
        deleted.append(path)
    return deleted, preserved


def _delete_session_row(session_id):
    """Delete the database row; return True when no row remains."""
    from topsailai.context import ctx_manager

    manager = ctx_manager.get_session_manager()
    if manager is None:
        logger.warning("cannot delete session %s: session manager unavailable", session_id)
        return False
    if not manager.exists_session(session_id):
        logger.info("session %s already absent from the database", session_id)
        return True
    if manager.delete_session(session_id):
        logger.info("deleted session row %s", session_id)
        return True
    logger.warning("preserved session row %s: deletion not authorized", session_id)
    return False


def reap_sessions(parent_pid, session_ids, home, timeout=DEFAULT_TIMEOUT,
                  poll_interval=DEFAULT_POLL_INTERVAL, observer=None, report=None):
    """Wait for the parent to exit, then delete each tracked session.

    Args:
        report: Optional mutable mapping that receives the honest outcome:
            ``reaped`` sessions, ``partial`` sessions whose database row was
            deleted but whose files were preserved, ``deleted_files`` and
            ``preserved_files`` counts. The return value stays a list of fully
            reaped session ids so existing callers keep their contract.

    Returns:
        list: Session ids whose database row and every owner record are gone.
    """
    # Make the home absolute before any framework import: importing topsailai
    # re-reads TOPSAILAI_HOME and a relative value would be resolved twice.
    # Symbolic links stay unresolved so the spelling matches the folder
    # constants and the home recorded in the database.
    home = Path(os.path.abspath(os.path.expanduser(str(home))))
    if not wait_for_parent_exit(parent_pid, timeout, poll_interval, observer):
        logger.warning(
            "parent %s still alive after %ss; preserving %d analysis session(s)",
            parent_pid, timeout, len(session_ids),
        )
        return []
    from topsailai.context.session_activity import SessionActivityProbe

    task_dir = home / "workspace" / "task"
    probe = SessionActivityProbe((task_dir,))
    reaped = []
    partial = []
    deleted_files = 0
    preserved_files = 0
    for session_id in session_ids:
        if not probe.can_clean(session_id):
            logger.warning("preserved session %s: cleanup not authorized", session_id)
            continue
        if not _delete_session_row(session_id):
            continue
        deleted, preserved = _delete_owner_records(task_dir, session_id, probe)
        deleted_files += len(deleted)
        preserved_files += len(preserved)
        if preserved:
            # The row is gone but files remain, so this session is not reaped.
            # Reporting it as reaped is what hid the original defect.
            logger.warning(
                "partially reaped session %s: deleted %d file(s), preserved %d file(s)",
                session_id, len(deleted), len(preserved),
            )
            partial.append(session_id)
            continue
        reaped.append(session_id)
    if report is not None:
        report["reaped"] = list(reaped)
        report["partial"] = list(partial)
        report["deleted_files"] = deleted_files
        report["preserved_files"] = preserved_files
    return reaped


def _configure_child_logging(home):
    """Attach a bounded file handler so the orphaned child can report."""
    log_dir = Path(home) / "log"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_dir / REAPER_LOG_NAME,
            maxBytes=_read_int_env(REAPER_LOG_MAX_BYTES_ENV, DEFAULT_LOG_MAX_BYTES),
            backupCount=_read_int_env(REAPER_LOG_MAX_BACKUPS_ENV, DEFAULT_LOG_MAX_BACKUPS),
            encoding="utf-8",
        )
    except OSError as error:
        logging.basicConfig(level=logging.INFO)
        logger.warning("cannot open the reaper log in %s: %s", log_dir, error)
        return
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def _ensure_project_paths():
    """Make the framework importable when this module runs as a child process."""
    script_dir = _resolve_module_path().parent
    for path in (script_dir.parent.parent.parent, script_dir.parent.parent,
                 script_dir.parent.parent / "cli", script_dir):
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)


def _parse_session_ids(payload):
    """Return validated session ids, or None when the payload is malformed."""
    try:
        session_ids = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(session_ids, list):
        return None
    if not all(isinstance(item, str) and item for item in session_ids):
        return None
    return session_ids


def main(argv=None):
    """Run the detached reaper for one parent process."""
    parser = argparse.ArgumentParser(
        prog="driver_reaper",
        description="Delete analysis sessions after their owning driver exits.",
    )
    parser.add_argument("--parent-pid", type=int, required=True,
                        help="PID of the driver process that spawned this reaper")
    parser.add_argument("--home", required=True,
                        help="TOPSAILAI_HOME that owns the session records")
    parser.add_argument("--sessions", required=True,
                        help="JSON array of analysis session ids to delete")
    args = parser.parse_args(argv)

    session_ids = _parse_session_ids(args.sessions)
    if session_ids is None:
        print("error: --sessions must be a JSON array of session ids", file=sys.stderr)
        return 2

    # Make the home absolute once, before any framework import can re-read
    # TOPSAILAI_HOME. Symbolic links stay unresolved so the spelling matches
    # the folder constants and the home recorded in the database.
    home = Path(os.path.abspath(os.path.expanduser(args.home)))
    _configure_child_logging(home)
    _ensure_project_paths()
    timeout = _read_int_env(REAPER_TIMEOUT_ENV, DEFAULT_TIMEOUT)
    poll_interval = _read_float_env(REAPER_POLL_ENV, DEFAULT_POLL_INTERVAL)
    report = {}
    reaped = reap_sessions(args.parent_pid, session_ids, home,
                           timeout, poll_interval, report=report)
    # Report files, not attempts. A run that deleted the metadata and preserved
    # the statistics used to print full success, which hid the residue defect.
    logger.info(
        "session reaper finished: reaped=%d of %d, partial=%d, "
        "deleted_files=%d, preserved_files=%d",
        len(reaped), len(session_ids), len(report.get("partial", ())),
        report.get("deleted_files", 0), report.get("preserved_files", 0),
    )
    if report.get("preserved_files"):
        logger.warning(
            "session reaper preserved %d file(s); cleanup is incomplete",
            report["preserved_files"],
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
