#!/usr/bin/env python3
"""
Session Agent Driver: periodically check a target session and drive it.

The script enters a polling loop and checks the target session status:

- ``input``: the session process is alive and holds its session pipe (waiting
  for input). The script starts an analysis agent (times=1) that inspects the
  session context and either injects suggested input via the ``inject_input``
  plugin tool or requests exit via the ``exit_process`` plugin tool.
- ``running``: the session process is alive but not waiting for input. The
  script waits for the next poll.
- ``idle``: the session process has exited. The script exits its loop.

When ``inject_input`` fails, the tool raises ``AgentEndProcess`` so the
analysis agent shuts down completely and the script continues polling.

Author: DawsonLin
"""

import argparse
import logging
import os
import signal
import string
import sys
import time
import threading
import uuid
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)


def _resolve_script_path() -> Path:
    """Return this script's own path without trusting the working directory.

    An absolute ``__file__`` is authoritative and is used first, because a
    module imported by another program (a test runner, for example) has an
    unrelated ``sys.argv[0]``. A compiled entry embeds a *relative*
    ``__file__``, which resolves against the current working directory and
    yields wrong package roots whenever the launcher starts the driver from
    another directory, so in that case ``sys.argv[0]`` — the absolute path the
    launcher execs — is the only trustworthy anchor.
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
    return Path.cwd() / "session_agent_driver"


_SCRIPT_PATH = _resolve_script_path()
SCRIPT_DIR = _SCRIPT_PATH.parent
SCRIPT_ENV_FILE = SCRIPT_DIR / (_SCRIPT_PATH.stem + ".env")
PROMPT_TEMPLATE_FILE = SCRIPT_DIR / "prompts" / "analysis_prompt.md"

POLL_INTERVAL_ENV = "TOPSAILAI_SESSION_DRIVER_POLL_INTERVAL"
TIMEOUT_ENV = "TOPSAILAI_SESSION_DRIVER_TIMEOUT"
TASK_GOAL_ENV = "TOPSAILAI_SESSION_DRIVER_TASK_GOAL"
SESSION_ID_ENV = "TOPSAILAI_SESSION_ID"
PLUGIN_TOOLS_ENV = "TOPSAILAI_PLUGIN_TOOLS"
PLUGIN_SKILLS_ENV = "TOPSAILAI_PLUGIN_SKILLS"
PROJECT_WORKSPACE_ENV = "TOPSAILAI_PROJECT_WORKSPACE"
PROJECT_FOLDER_ENV = "TOPSAILAI_PROJECT_FOLDER"
PWD_ENV = "TOPSAILAI_PWD"
DEFAULT_POLL_INTERVAL = 5
DEFAULT_TIMEOUT = 120
LOG_TAIL_LINES = 100
MESSAGES_SUMMARY_MAX_CHARS = 8000
MESSAGES_SUMMARY_MAX_ITEMS = 20
ANALYSIS_SESSION_PREFIX = "sad-"

DEFAULT_PROMPT = """# Session Analysis Task

You are the analysis agent of the Session Agent Driver. Inspect the target
session and decide what input it needs.

## Core Goal

The Session Agent Driver exists to replace the human operator: whenever the
target session is waiting for input, you must make the "correct" decision or
reply on the human's behalf. "Correct" means the input you inject must be the
best possible answer for the target session's current state and task goal, not
merely a plausible one. Judge the session context, the task goal, and the
session messages carefully before acting, and never inject input that would
mislead or regress the target session.

## Target Session Information
- session_id: $session_id
- pid: $pid
- status: $status
- project_workspace: $project_workspace
- created_at: $created_at

## Task Goal
$task_goal

## Session Messages Summary
$messages_summary

## Session Process and Task Records
$processes_summary

## Session Log Tail
$log_tail

## Instructions
1. If the session is waiting for input and needs more input to make progress,
   call inject_input with the suggested input content and the exact input-owner PID.
   Review all task records; a child finishing does not mean the session is complete.
2. If the session has achieved its final goal and no further input is needed,
   call exit_process.
3. If the session is still running (not waiting for input), do nothing and
   report the current state.
4. Do not call agent_tool or start any nested agent.
5. Keep your final answer concise: state what you decided and why.
"""


def _load_script_env(env_file: Path = SCRIPT_ENV_FILE) -> None:
    """Load the script-specific dotenv file without overriding process values."""
    if not env_file.is_file():
        return
    try:
        load_dotenv(env_file, override=False)
    except Exception as error:  # noqa: BLE001 - a broken env file must not kill the script
        logger.warning("failed to load script environment file %s: %s", env_file, error)


def _configure_noninteractive_agent() -> None:
    """Disable interaction and preserve additional configured tool exclusions."""
    os.environ["TOPSAILAI_INTERACTIVE_MODE"] = "0"
    os.environ["TOPSAILAI_PRINT_ENABLED"] = "1"
    name = "TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS"
    excluded = [item.strip() for item in os.environ.get(name, "").split(";")]
    excluded = [item for item in excluded if item]
    for tool in ("agent_tool", "human_tool", "file_tool"):
        if tool not in excluded:
            excluded.append(tool)
    os.environ[name] = ";".join(excluded)


def _configure_file_tools() -> None:
    """Replace writable file tools without changing other tool selections."""
    enabled = os.environ.get("TOPSAILAI_ENABLED_TOOLS") or os.environ.get("ENABLED_TOOLS") or "+"
    disabled = os.environ.get("TOPSAILAI_DISABLED_TOOLS") or os.environ.get("DISABLED_TOOLS") or ""
    mandatory = ("file_readonly_tool", "inject_input", "exit_process")
    exclusions = [item.strip() for item in disabled.replace(",", ";").split(";")
                  if item.strip()]
    conflicts = [name for name in mandatory
                 if any(name.startswith(item) for item in exclusions)]
    if conflicts:
        raise ValueError("Required driver tools are disabled: " + ", ".join(conflicts))
    os.environ["TOPSAILAI_ENABLED_TOOLS"] = enabled + ";" + ";".join(mandatory)
    os.environ["TOPSAILAI_DISABLED_TOOLS"] = disabled + ";file_tool"


def _configure_plugin_tools() -> None:
    """Append mandatory driver plugins without replacing configured packages."""
    configured = []
    for name in (PLUGIN_TOOLS_ENV, "PLUGIN_TOOLS"):
        items = os.environ.get(name, "").replace(",", ";").split(";")
        configured.extend(item.strip() for item in items if item.strip())
    configured.append("plugins.tools")
    os.environ[PLUGIN_TOOLS_ENV] = ";".join(dict.fromkeys(configured))


def _configure_plugin_skills() -> None:
    """Preserve external skill directories and append mandatory local skills."""
    configured = os.environ.get(PLUGIN_SKILLS_ENV, "")
    directories = [item.strip() for item in configured.replace(",", ";").split(";")
                   if item.strip()]
    directories.append(str(SCRIPT_DIR / "plugins" / "skills"))
    os.environ[PLUGIN_SKILLS_ENV] = ";".join(dict.fromkeys(directories))


_load_script_env()
_configure_noninteractive_agent()
_configure_file_tools()

# P1: plugin tools and skills MUST be configured before importing topsailai,
# because tools/base/__init__.py runs expand_plugin_tools() at import time.
_configure_plugin_tools()
_configure_plugin_skills()

SRC_DIR = str(SCRIPT_DIR.parent.parent.parent)  # /TopsailAI/src/
PROJECT_DIR = str(SCRIPT_DIR.parent.parent)  # /TopsailAI/src/topsailai/
CLI_DIR = str(SCRIPT_DIR.parent.parent / "cli")  # /TopsailAI/src/topsailai/cli/
for _path in (SRC_DIR, PROJECT_DIR, CLI_DIR, str(SCRIPT_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from topsailai.context import ctx_manager  # noqa: E402
from topsailai.workspace.agent_shell import get_agent_chat  # noqa: E402
from topsailai.ai_base.constants import SESSION_CATEGORY_AGENT_DRIVER  # noqa: E402
from ai_base.agent_types.exception import AgentEndProcess  # noqa: E402
from cli_topsailai.log_files import discover_log_files, is_session_pipe_open  # noqa: E402
from cli_topsailai.paths import get_topsailai_home  # noqa: E402
from cli_topsailai.runtime_logs import resolve_log_target, read_log_tail  # noqa: E402
from plugins.tools import exit_process, inject_input  # noqa: E402
from driver_runtime import DriverRuntime  # noqa: E402
from driver_reaper import register_exit_reaper, track_session  # noqa: E402
from driver_targets import observe_records, task_log_target  # noqa: E402
from topsailai.workspace.folder_constants import TOPSAILAI_HOME  # noqa: E402


class _AnalysisTimeout(Exception):
    """Raised when a single analysis run exceeds the configured timeout."""


def _timeout_handler(signum, frame):  # noqa: ARG001 - signal handler signature
    """Raise the analysis timeout from the SIGALRM handler."""
    raise _AnalysisTimeout("analysis agent timed out")


def _read_int_env(name: str, default: int) -> int:
    """Read an integer environment variable with a safe fallback."""
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _task_dir() -> Path:
    """Return the task directory where session pipes and logs live."""
    return Path(get_topsailai_home()) / "workspace" / "task"


def _is_pid_alive(pid) -> bool:
    """Return whether the process with *pid* is alive (signal zero probe)."""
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


def _session_records(session_id: str) -> list:
    """Return all log records for the target session (ctime ascending)."""
    try:
        log_files = discover_log_files(str(_task_dir()))
    except Exception as error:  # noqa: BLE001
        logger.error("failed to discover log files: %s", error, exc_info=True)
        raise
    return [
        item for item in log_files
        if item.get("session_id") == session_id
    ]


def _session_snapshot(session_id: str):
    """Observe every matching process without inheriting parent pipe status."""
    return observe_records(_session_records(session_id), _is_pid_alive, is_session_pipe_open)


def _current_record(session_id: str):
    """Prefer an input owner, retaining living children when the parent exits."""
    rows, status = _session_snapshot(session_id)
    candidates = [row for row in rows if row["status"] == status and status != "idle"]
    return max(candidates, key=lambda row: row.get("ctime", 0), default=None)


def check_session_status(session_id: str) -> str:
    """Aggregate own-pipe input, then any living process, then idle."""
    return _session_snapshot(session_id)[1]


def format_messages_summary(messages) -> str:
    """Format recent session messages into a bounded text summary."""
    if not messages:
        return "(no messages)"
    lines = []
    for message in messages[-MESSAGES_SUMMARY_MAX_ITEMS:]:
        role = message.get("role", "?")
        content = message.get("content", "")
        if isinstance(content, str):
            content = content.replace("\n", " ")[:500]
        lines.append(f"[{role}] {content}")
    summary = "\n".join(lines)
    if len(summary) > MESSAGES_SUMMARY_MAX_CHARS:
        summary = summary[:MESSAGES_SUMMARY_MAX_CHARS] + "\n...(truncated)"
    return summary


def _stored_project_workspace(session_id: str) -> str:
    """Return the target session's stored project workspace, or an empty string."""
    try:
        manager = ctx_manager.get_session_manager()
        if manager:
            rows = manager.list_sessions(sessions=[session_id], limit=1)
            if rows and rows[0].project_workspace:
                return rows[0].project_workspace
    except Exception as error:  # noqa: BLE001
        logger.warning("failed to read stored project workspace for %s: %s", session_id, error)
    return ""


def resolve_project_workspace(session_id: str) -> str:
    """Resolve the target session's project workspace, falling back to the environment."""
    return _stored_project_workspace(session_id) or os.environ.get(PROJECT_WORKSPACE_ENV, "")


def resolve_effective_project_workspace(session_id: str) -> str:
    """Resolve the workspace the analysis agent must run in.

    The stored session value wins. An empty stored value falls back to the
    framework-captured startup directory (``TOPSAILAI_PWD``) and finally to the
    current working directory, so the agent never runs without a workspace.
    """
    stored = _stored_project_workspace(session_id)
    if stored:
        return stored
    return os.environ.get(PWD_ENV) or os.getcwd()


def apply_project_workspace(session_id: str) -> dict:
    """Export the target session's workspace to this process environment.

    The analysis agent runs inside the driver process, so the framework readers
    (system prompt, skill discovery, workspace lock, project history) only see
    the target workspace when the variable is set here. The skill prompt is
    rebuilt only when the value changes, because skill discovery scans the
    workspace at import time and would otherwise stay stale.

    Args:
        session_id: Target session whose stored workspace must be applied.

    Returns:
        dict: Previous values of the touched variables, suitable for
        ``restore_project_workspace``. A ``None`` value means the variable was
        unset before the call.
    """
    workspace = resolve_effective_project_workspace(session_id)
    previous = {name: os.environ.get(name) for name in (PROJECT_WORKSPACE_ENV, PROJECT_FOLDER_ENV)}
    if previous[PROJECT_WORKSPACE_ENV] == workspace:
        return previous
    os.environ[PROJECT_WORKSPACE_ENV] = workspace
    os.environ[PROJECT_FOLDER_ENV] = workspace
    logger.info("analysis agent project workspace set to %s for session %s", workspace, session_id)
    try:
        from topsailai.tools import skill_tool

        skill_tool.reload()
    except Exception as error:  # noqa: BLE001 - a stale skill prompt must not abort the run
        logger.warning("failed to reload skill prompt for workspace %s: %s", workspace, error)
    return previous


def restore_project_workspace(previous: dict) -> None:
    """Restore the project workspace variables captured by ``apply_project_workspace``."""
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def get_session_info(session_id: str) -> dict | None:
    """Collect session information through topsailai; None on failure (P13)."""
    rows, status = _session_snapshot(session_id)
    candidates = [row for row in rows if row["status"] == status and status != "idle"]
    record = max(candidates, key=lambda row: row.get("ctime", 0), default=None)
    if record is None:
        logger.info("session %s has no living process", session_id)
        return None
    pid = record.get("pid")
    log_tail = "(log unavailable)"
    try:
        target = (task_log_target(_task_dir(), record) if record.get("is_task")
                  else resolve_log_target(_task_dir(), session_id=session_id, pid=pid))
        tail = read_log_tail(target, count=LOG_TAIL_LINES)
        log_tail = "\n".join(tail.lines)[:MESSAGES_SUMMARY_MAX_CHARS]
    except Exception as error:  # noqa: BLE001
        log_tail = f"(log unavailable: {error})"

    messages_summary = "(messages unavailable)"
    try:
        manager = ctx_manager.get_session_manager()
        messages = manager.retrieve_messages(session_id)
        messages_summary = format_messages_summary(messages)
    except Exception as error:  # noqa: BLE001
        logger.warning("failed to retrieve messages for %s: %s", session_id, error)

    summaries = [
        f"pid={row.get('pid')} is_task={bool(row.get('is_task'))} "
        f"status={row['status']} log={row.get('filename', '')}"
        for row in rows
    ]
    logs = []
    remaining = MESSAGES_SUMMARY_MAX_CHARS
    for row in rows:
        if row["status"] == "idle" or remaining <= 0:
            continue
        try:
            target = (task_log_target(_task_dir(), row) if row.get("is_task")
                      else resolve_log_target(_task_dir(), session_id=session_id, pid=row["pid"]))
            text = "\n".join(read_log_tail(target, count=20, budget=65536).lines)
        except Exception as error:
            logger.warning("failed to read process log session=%s pid=%s: %s",
                           session_id, row.get("pid"), error, exc_info=True)
            text = "(process log unavailable)"
        text = (f"--- pid={row['pid']} log={row.get('filename', '')} ---\n" + text)[:remaining]
        logs.append(text)
        remaining -= len(text) + 1
    summaries.extend(logs)
    if remaining <= 0:
        summaries.append("...(process logs truncated; all record statuses listed above)")

    return {
        "processes_summary": "\n".join(summaries),
        "session_id": session_id,
        "pid": pid,
        "status": status,
        "project_workspace": resolve_project_workspace(session_id),
        "created_at": record.get("ctime", ""),
        "task_goal": os.environ.get(
            TASK_GOAL_ENV, "Drive the target session to completion."
        ),
        "messages_summary": messages_summary,
        "log_tail": log_tail,
    }


def render_analysis_prompt(session_info: dict) -> str:
    """Render the prompt template with session info (string.Template, P12)."""
    template_text = DEFAULT_PROMPT
    try:
        if PROMPT_TEMPLATE_FILE.is_file():
            template_text = PROMPT_TEMPLATE_FILE.read_text(encoding="utf-8")
    except Exception as error:  # noqa: BLE001
        logger.warning("failed to read prompt template %s: %s", PROMPT_TEMPLATE_FILE, error)
    try:
        return string.Template(template_text).safe_substitute(**session_info)
    except Exception as error:  # noqa: BLE001
        logger.warning("failed to render prompt template: %s", error)
        return string.Template(DEFAULT_PROMPT).safe_substitute(**session_info)


def cleanup_analysis_session(session_id: str) -> None:
    """Delete the analysis session data (P8: data lifecycle management)."""
    try:
        manager = ctx_manager.get_session_manager()
        if manager is None:
            logger.warning(
                "cannot verify whether analysis session %s is absent: session manager unavailable",
                session_id,
            )
            return
        if not manager.exists_session(session_id):
            logger.info("analysis session %s already absent", session_id)
            return
        if manager.delete_session(session_id):
            logger.info("cleaned analysis session %s", session_id)
        else:
            logger.warning("analysis session %s retained: deletion not authorized", session_id)
    except Exception as error:  # noqa: BLE001
        logger.warning("failed to clean analysis session %s: %s", session_id, error)


_ANALYSIS_LOCK = threading.Lock()


def run_analysis_agent(session_id: str) -> None:
    """Admit only one analysis lifecycle, including construction and cleanup."""
    if not _ANALYSIS_LOCK.acquire(blocking=False):
        logger.info("analysis already active; skip session %s", session_id)
        return
    try:
        _run_analysis_agent(session_id)
    finally:
        _ANALYSIS_LOCK.release()


def _request_analysis_interrupt(analysis_session_id):
    """Use the framework handler with an explicit analysis session identity."""
    from topsailai.workspace.control_channel.protocol import ControlContext, ControlRequest
    from topsailai.workspace.control_handlers.interrupt import HardInterruptHandler

    result = HardInterruptHandler().handle(
        ControlRequest(uuid.uuid4().hex, "hard_interrupt"),
        ControlContext(session_id=analysis_session_id, pid=os.getpid(),
                       task_folder=str(_task_dir())),
    )
    if result.status != "ok":
        raise RuntimeError(f"analysis interrupt failed: {result.error}")
    logger.info("analysis interrupted because input owner changed: %s", analysis_session_id)


def _clear_analysis_interrupt(analysis_session_id):
    """Remove only this lifecycle's unconsumed interrupt marker."""
    from topsailai.workspace.folder_utils import get_interrupt_flag_path

    path = Path(get_interrupt_flag_path(str(_task_dir()), analysis_session_id, os.getpid()))
    try:
        path.unlink()
        logger.info("deleted analysis interrupt marker %s", path)
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("failed to delete analysis interrupt marker %s", path, exc_info=True)


def _run_analysis_agent(session_id: str) -> None:
    """Start the analysis agent (times=1) to drive the target session."""
    # P9: re-check the status right before starting the analysis agent.
    if check_session_status(session_id) != "input":
        logger.info("session %s is no longer input, skip analysis", session_id)
        return
    session_info = get_session_info(session_id)
    if session_info is None:
        return
    if session_info["status"] != "input":
        return
    prompt = render_analysis_prompt(session_info)
    analysis_session_id = ANALYSIS_SESSION_PREFIX + uuid.uuid4().hex[:12]
    # The analysis agent runs in this process, so this session's owner record
    # carries our own PID and the in-process cleanup below can never be
    # authorized. Track it so the exit reaper can delete it after we are gone.
    track_session(analysis_session_id)
    timeout = _read_int_env(TIMEOUT_ENV, DEFAULT_TIMEOUT)
    logger.info(
        "starting analysis agent %s for session %s (status=%s)",
        analysis_session_id, session_id, session_info["status"],
    )
    monitor = None
    previous_workspace = {}
    exit_process.set_exit_guard(lambda: not any(
        row.get("is_task") and row["status"] != "idle"
        for row in _session_snapshot(session_id)[0]
    ))
    try:
        # The analysis agent runs in this process, so the target session's
        # workspace must be exported before the agent is constructed.
        previous_workspace = apply_project_workspace(session_id)
        # P15: isolate the driver argv from the analysis agent. get_message()
        # reads sys.argv[1:] and would otherwise prepend the driver CLI args
        # (e.g. "-s <session> --poll-interval 5") to the analysis prompt.
        saved_argv = sys.argv
        sys.argv = [saved_argv[0]]
        try:
            agent_chat = get_agent_chat(
                session_id=analysis_session_id,
                message=prompt,
                disabled_tools=["agent_tool", "human_tool", "file_tool"],
                need_project_workspace_lock=False,  # P2: avoid lock contention
                session_category=SESSION_CATEGORY_AGENT_DRIVER,
                need_input_message=False,
            )
            old_handler = signal.signal(signal.SIGALRM, _timeout_handler)
            signal.alarm(timeout)
            try:
                from driver_monitor import InputMonitor

                if session_info.get("pid") is not None and "created_at" in session_info:
                    monitor = InputMonitor(
                        lambda: _session_snapshot(session_id), session_info,
                        lambda: _request_analysis_interrupt(analysis_session_id),
                    )
                    inject_input.set_input_guard(
                        lambda target, pid: target == session_id and monitor.allows_send(pid),
                        monitor.mark_delivered,
                    )
                    monitor.start()
                agent_chat.run(times=1, need_interactive=False)
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old_handler)
        finally:
            sys.argv = saved_argv
    except AgentEndProcess as error:
        # P14: injection failed -> analysis agent aborted; keep polling.
        logger.warning("analysis agent aborted: %s", error)
    except _AnalysisTimeout as error:
        logger.error("analysis agent timed out: %s", error)
    except Exception as error:  # noqa: BLE001 - P7: never crash the loop
        logger.error("analysis agent failed: %s", error)
    finally:
        if monitor is not None:
            monitor.close()
        inject_input.set_input_guard(None)
        _clear_analysis_interrupt(analysis_session_id)
        exit_process.set_exit_guard(None)
        restore_project_workspace(previous_workspace)
        cleanup_analysis_session(analysis_session_id)


def _parse_args(argv=None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        prog="session_agent_driver",
        description="Periodically check a target session and drive it with input.",
    )
    parser.add_argument(
        "-s", "--session", dest="session_id",
        help="target session id (or set %s)" % SESSION_ID_ENV,
    )
    parser.add_argument(
        "--poll-interval", type=int, default=None,
        help="poll interval in seconds (default: %s)" % DEFAULT_POLL_INTERVAL,
    )
    parser.add_argument(
        "--timeout", type=int, default=None,
        help="single analysis timeout in seconds (default: %s)" % DEFAULT_TIMEOUT,
    )
    return parser.parse_args(argv)


def _dispatch_reaper(argv):
    """Run the detached reaper when the entry is re-entered with ``--reaper``.

    A compiled installation has no interpreter and no standalone reaper file,
    so the reaper child re-enters this same binary. Returns the reaper exit
    code, or None when this invocation is not a reaper dispatch.
    """
    if "--reaper" not in argv:
        return None
    remaining = [item for item in argv if item != "--reaper"]
    from driver_reaper import main as reaper_main
    return reaper_main(remaining)


def main(argv=None, *, record_directory=None) -> int:
    """Run the session agent driver polling loop."""
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    reaper_code = _dispatch_reaper(effective_argv)
    if reaper_code is not None:
        return reaper_code
    args = _parse_args(effective_argv)
    session_id = args.session_id or os.environ.get(SESSION_ID_ENV)
    if not session_id:
        print(
            "error: target session id is required (--session or %s)" % SESSION_ID_ENV,
            file=sys.stderr,
        )
        return 2

    poll_interval = args.poll_interval
    if poll_interval is None:
        poll_interval = _read_int_env(POLL_INTERVAL_ENV, DEFAULT_POLL_INTERVAL)
    if poll_interval <= 0:
        poll_interval = DEFAULT_POLL_INTERVAL

    directory = record_directory or Path(TOPSAILAI_HOME) / "workspace" / "task" / "session_agent_driver"
    max_bytes = _read_int_env("TOPSAILAI_SESSION_DRIVER_LOG_MAX_BYTES", 10 * 1024 * 1024)
    backups = _read_int_env("TOPSAILAI_SESSION_DRIVER_LOG_MAX_BACKUPS", 5)
    # Register before the polling loop so every exit path, including a signal
    # or an unhandled error, still hands the tracked sessions to the reaper.
    register_exit_reaper()
    # The driver process itself must carry the target session's workspace so
    # every framework reader sees it from startup, not only during a run.
    previous_workspace = apply_project_workspace(session_id)
    try:
        with DriverRuntime(directory, session_id, poll_interval, logger,
                           max_bytes=max_bytes, backups=backups) as runtime:
            old_int = signal.getsignal(signal.SIGINT)
            old_term = signal.getsignal(signal.SIGTERM)
            try:
                return _poll_session(session_id, poll_interval, runtime)
            finally:
                signal.signal(signal.SIGINT, old_int)
                signal.signal(signal.SIGTERM, old_term)
    finally:
        restore_project_workspace(previous_workspace)


def _poll_session(session_id, poll_interval, runtime) -> int:
    """Poll the target while publishing driver lifecycle observations."""
    exit_process.reset_exit_flag()
    logger.info(
        "session agent driver started: session=%s poll_interval=%ss",
        session_id, poll_interval,
    )

    def _on_signal(signum, frame):  # noqa: ARG001
        """Exit gracefully on SIGINT/SIGTERM."""
        runtime.set_stop_reason("signal:" + str(signum))
        logger.info("received signal %s, exiting", signum)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    while not exit_process.is_exit_requested():
        try:
            status = check_session_status(session_id)
            runtime.update_target(status)
            logger.info("session %s status: %s", session_id, status)
            if status == "idle":
                runtime.set_stop_reason("target_exited")
                logger.info("session %s is idle (process exited), driver exits", session_id)
                break
            if status == "input":
                run_analysis_agent(session_id)
            else:
                logger.debug("session %s is running, waiting", session_id)
        except SystemExit:
            raise
        except Exception as error:  # noqa: BLE001 - P7: keep the loop alive
            logger.error("polling loop error: %s", error)
        time.sleep(poll_interval)

    if exit_process.is_exit_requested():
        runtime.set_stop_reason("exit_requested")
    logger.info("session agent driver exiting")
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    sys.exit(main())
