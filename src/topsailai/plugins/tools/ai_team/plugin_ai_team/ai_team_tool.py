'''
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-01-20
Purpose:
Env:
@SESSION_ID: required, string;
@TOPSAILAI_TEAM_PROMPT_CONTENT: required;
'''

import concurrent.futures
import json
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any
from topsailai.logger import logger
from topsailai.utils import (
    thread_tool,
    cmd_tool,
    file_tool,
    print_tool,
    json_tool,
    env_tool,
)
from topsailai.ai_base.agent_types import (
    exception as agent_exception,
)
from topsailai.ai_team.role import (
    get_member_prompt,
)
from topsailai.plugins.tools.ai_team.plugin_ai_team.ai_team_utils.ai_team_task_registry import (
    short_id_from_task_id,
)

# Declaration marker prepended to every member task so the member knows its
# task number without the dispatcher hand-writing it. The marker is the exact
# prefix; idempotency checks for this prefix to avoid double-prepending.
_TASK_DECLARATION_MARKER = "You are the executor of this task; your task number = the trailing number of the task_id you received (e.g. -"
_MANAGER_SETTINGS_ENV_MANIFEST = "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST"


def _prepend_task_declaration(task: str, task_id: str | None) -> str:
    """Prepend the task-number declaration to *task* when *task_id* carries a tail number.

    The declaration tells the member its task number so it can report the same
    identifier the pool recorded. Idempotent: when *task* already starts with
    the declaration marker the text is returned unchanged.
    """
    if not task_id:
        return task
    short_id = short_id_from_task_id(task_id)
    if short_id is None:
        return task
    if task.startswith(_TASK_DECLARATION_MARKER):
        return task
    declaration = f"{_TASK_DECLARATION_MARKER}{short_id})\n\n"
    return declaration + task

def need_session_lock():
    # if manager is already has lock, member no need lock
    if env_tool.EnvReaderInstance.check_bool("TOPSAILAI_ENABLE_SESSION_LOCK"):
        return False
    return True

def need_session_tee_out():
    """ If manager is already has this, member not need this """
    if env_tool.EnvReaderInstance.check_bool("TOPSAILAI_ENABLE_SESSION_TEE_OUT"):
        return False

    # default False
    return False

def team_task_pool_session_message_persist() -> str:
    """Return the task-pool session-message persistence value for a member.

    The manager launcher hardcodes
    ``TOPSAILAI_TEAM_AGENT_SESSION_NEED_SAVE_MESSAGE=1``, so a member would
    otherwise inherit that value and always write its task message and its final
    answer into the session record. This resolves the task-pool switch from the
    manager's own environment and forwards it explicitly, so the member's
    behaviour is decided by the switch rather than by inheritance.

    Returns:
        str: "1" when session-message persistence is enabled (the default),
            "0" when the switch disables it.
    """
    return "1" if env_tool.is_team_task_pool_session_message_persist_enabled() else "0"

def get_env_keys() -> list[str]:
    return env_tool.EnvReaderInstance.get_list_str("TOPSAILAI_TEAM_ENV_KEYS") or []

def get_member_id(member_id:str) -> str:
    """ get a right member id """
    member_id = member_id.strip()
    assert member_id, "null of member_id"

    if os.path.exists(member_id):
        return member_id

    team_path = env_tool.EnvReaderInstance.get("TOPSAILAI_TEAM_PATH")
    if team_path:
        if not member_id.endswith(".member"):
            member_id += ".member"
        member_id = os.path.join(team_path, member_id)
        if os.path.exists(member_id):
            return member_id

    raise Exception(f"invalid member_id: [{member_id}]")

def get_member_name(member_id:str) -> str:
    return os.path.basename(member_id).rsplit('.', 1)[0]

def call_chat(member_ids:list[str]) -> dict:
    """chat to members.

    The content of the reply will be saved in the session, and the tool will not directly return.

    Args:
        member_ids (list[str]):

    Returns:
        dict: key is member_name, value is 'no-answer' or 'answered'.

    You NO NEED actively checking the reply or making a summary.
    """
    env_keys = ["SESSION_ID", "TOPSAILAI_SESSION_ID"] + get_env_keys()
    env_info = {
        "DEBUG": "0",
        "SYSTEM_PROMPT": os.getenv("TOPSAILAI_TEAM_PROMPT_CONTENT"),
    }

    id_name_map = dict()

    result = {} # key is member_name, value is result
    def _exec_cmd(member_id):
        member_name = id_name_map[member_id]
        member_chat = member_id.rsplit('.', 1)[0] + ".chat"
        curr_env_info = env_info.copy()
        curr_env_info["TOPSAILAI_TEAM_MEMBER_NAME"] = member_name
        # extra prompt
        curr_env_info["SYSTEM_PROMPT"] += get_member_prompt(member_name)
        ret = cmd_tool.exec_cmd(
            member_chat,
            env_keys=env_keys,
            env_info=curr_env_info,
            timeout=120,
            need_error_log=True,
        )
        if ret and ret[1]:
            result[member_name] = "answered"
        return

    thrs = []
    for member_id in member_ids:
        member_id = member_id.strip()
        if not member_id:
            continue
        member_id = get_member_id(member_id)
        member_name = get_member_name(member_id)
        id_name_map[member_id] = member_name

        result[member_name] = "no-answer"
        thr = threading.Thread(
            name="call_chat",
            target=_exec_cmd,
            args=(member_id,),
            daemon=True,
        )
        thr.start()
        thrs.append(thr)
    thread_tool.wait_thrs(thrs)

    print_tool.print_step(json_tool.safe_json_dump(result, indent=2), need_format=False)
    raise agent_exception.AgentEndProcess(result)


PARALLEL_ENABLED_ENV = "TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED"
PARALLEL_MAX_CONCURRENCY_ENV = "TOPSAILAI_TEAM_PARALLEL_AGENTS_MAX_CONCURRENCY"
DEFAULT_MAX_CONCURRENCY = 4
MAX_CONCURRENCY_LIMIT = 16
CALL_AGENT_MIN_TIMEOUT_SECONDS = 24 * 60 * 60


@dataclass
class AgentExecutionResult:
    """Represent the terminal result of one member-agent process."""

    member_id: str
    member_name: str
    status: str
    result: str | None
    error: str | None
    elapsed_seconds: float
    exit_code: int | None = None


_ACTIVE_PROCESSES_LOCK = threading.Lock()


class _RunningProcess:
    """One launched member process plus the group id captured at spawn time.

    The group id is captured while the child is still alive because it cannot be
    recovered later: once the child is reaped ``os.getpgid`` raises
    ``ProcessLookupError`` even though the group and its surviving grandchildren
    still exist. Probing at cancel time would therefore declare a live tree dead
    and leave those grandchildren as orphans.
    """

    __slots__ = ("process", "pgid")

    def __init__(self, process: subprocess.Popen, pgid: int | None) -> None:
        self.process = process
        self.pgid = pgid


# Every live invocation, so the timeout and KeyboardInterrupt paths can stop
# everything. Holding the record rather than the bare process keeps the captured
# group id available on those paths too.
_ACTIVE_PROCESSES: set[_RunningProcess] = set()

# Keyed by the registry task id, so an operator cancel can reach the exact
# process group of one invocation.
_RUNNING_PROCESSES: dict[str, _RunningProcess] = {}

CANCEL_GRACE_SECONDS = 2.0
CANCEL_POLL_SECONDS = 0.05


def _capture_pgid(process: subprocess.Popen) -> int | None:
    """Capture the child's group id, but only when the child leads that group.

    ``start_new_session=True`` makes the child a session and group leader, so
    the group id equals its pid. If that ever stops holding, the pid names a
    group this invocation does not own and signalling it would hit unrelated
    processes, so the group path is refused instead of guessed.
    """
    if os.name != "posix":
        return None
    try:
        pgid = os.getpgid(process.pid)
    except ProcessLookupError:
        return None
    return pgid if pgid == process.pid else None


def _register_running_process(task_id: str | None, target: subprocess.Popen | _RunningProcess) -> _RunningProcess:
    """Track one launched process and publish it under its task id.

    A caller that already captured the group id passes the record, so the id is
    not probed a second time after the child may have been reaped.
    """
    record = target if isinstance(target, _RunningProcess) else _RunningProcess(target, _capture_pgid(target))
    with _ACTIVE_PROCESSES_LOCK:
        _ACTIVE_PROCESSES.add(record)
        if task_id:
            _RUNNING_PROCESSES[task_id] = record
    return record


def _unregister_running_process(task_id: str | None, process: subprocess.Popen) -> None:
    """Retire the published process, but only when it is still the same object."""
    # Comparing identity prevents a late unregister from removing a newer
    # process that reused the same task id.
    with _ACTIVE_PROCESSES_LOCK:
        record = next((item for item in _ACTIVE_PROCESSES if item.process is process), None)
        if record is not None:
            _ACTIVE_PROCESSES.discard(record)
        if task_id:
            current = _RUNNING_PROCESSES.get(task_id)
            if current is not None and current.process is process:
                _RUNNING_PROCESSES.pop(task_id, None)


def _tree_alive(process: subprocess.Popen, pgid: int | None) -> bool:
    """Report whether the invocation's process tree still has a live member.

    The direct child exiting is not proof that the tree is empty: a grandchild
    that ignores SIGTERM keeps the group alive after its parent is reaped, and
    signalling only the direct child would leave that grandchild as an orphan.
    """
    if process.poll() is None:
        return True
    if pgid is None:
        # Without a captured group the child is the whole tree.
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        # The group exists but is owned by another user; treat it as alive so
        # the caller still escalates instead of assuming it is gone.
        return True


def _signal_tree(process: subprocess.Popen, pgid: int | None, sig: int) -> None:
    """Send ``sig`` to the invocation's process tree, group first when known."""
    if pgid is not None:
        os.killpg(pgid, sig)
        return
    if sig == signal.SIGKILL:
        process.kill()
    else:
        process.terminate()


def _cancel_agent_process(task_id: str) -> str:
    """Signal the process group of one running member and report what happened.

    The caller owns the process and reaps it through its own ``wait()``, so this
    function only signals. Reaping here would race the owning worker thread,
    which is already blocked in ``wait()`` and holds the waitpid lock.
    """
    with _ACTIVE_PROCESSES_LOCK:
        record = _RUNNING_PROCESSES.get(task_id)
    if record is None:
        return "not_running"
    process, pgid = record.process, record.pgid
    # The child may have exited while a grandchild survives, so the tree is the
    # unit that decides whether anything is still running.
    if not _tree_alive(process, pgid):
        return "already_exited"

    try:
        _signal_tree(process, pgid, signal.SIGTERM)
    except ProcessLookupError:
        return "already_exited"

    # A member that ignores SIGTERM would otherwise keep the worker blocked
    # forever, so escalate to SIGKILL after a bounded grace period. The loop
    # waits for the whole tree, not just the direct child.
    deadline = time.monotonic() + CANCEL_GRACE_SECONDS
    while time.monotonic() < deadline:
        if not _tree_alive(process, pgid):
            return "signalled"
        time.sleep(CANCEL_POLL_SECONDS)

    try:
        _signal_tree(process, pgid, signal.SIGKILL)
    except ProcessLookupError:
        return "signalled"
    return "killed"


def get_member_control_socket_path(task_id: str) -> str | None:
    """Return the control socket of the member process serving one pool task.

    A btw message must reach the member's live agent, so it is delivered over
    the member's control channel rather than written to a file. The socket is
    named ``{session_id}.{pid}.session.sock``, where ``pid`` is the member
    python process. The member runs as ``bash -> uv run -> python``, so the
    manager never learns that pid directly.

    The process group supplies the missing link: the member is launched with
    ``start_new_session=True``, which makes the bash child a group leader, and
    every descendant inherits that group id. A candidate socket is therefore
    the member's own when its pid belongs to the captured group. Matching on
    the group rather than on the newest file keeps the answer exact when
    several pool tasks run at once.

    Returns:
        The absolute socket path, or None when the member published no socket.
    """
    from topsailai.workspace.folder_constants import FOLDER_WORKSPACE_TASK
    from topsailai.workspace.folder_utils import get_control_socket_path

    with _ACTIVE_PROCESSES_LOCK:
        record = _RUNNING_PROCESSES.get(task_id)
    if record is None or record.pgid is None:
        return None

    try:
        entries = os.listdir(FOLDER_WORKSPACE_TASK)
    except OSError as exc:
        logger.warning("control socket discovery failed: task_id=%s error=%s", task_id, exc)
        return None

    for entry in entries:
        if not entry.endswith(".session.sock"):
            continue
        # The name is ``{session_id}.{pid}.session.sock``. The pid is read from
        # the fixed suffix position, and the session id is everything before it,
        # because a session id may itself contain dots.
        parts = entry.split(".")
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[-3])
        except ValueError:
            continue
        if not _pid_in_group(pid, record.pgid):
            continue
        session_id = ".".join(parts[:-3])
        socket_path = get_control_socket_path(FOLDER_WORKSPACE_TASK, session_id, pid)
        if os.path.exists(socket_path):
            return socket_path
    return None


def _pid_in_group(pid: int, pgid: int) -> bool:
    """Report whether one pid belongs to the given process group.

    A socket left behind by an exited member names a pid that no longer exists,
    so a vanished process is not a member of any group and is skipped.
    """
    if os.name != "posix":
        return False
    try:
        return os.getpgid(pid) == pgid
    except (ProcessLookupError, PermissionError):
        return False



def _remove_manager_settings_environment(environment: dict[str, str]) -> None:
    """Remove settings-owned values or reject an invalid ownership manifest."""
    raw_manifest = environment.pop(_MANAGER_SETTINGS_ENV_MANIFEST, None)
    if raw_manifest is None:
        return
    try:
        manifest = json.loads(raw_manifest)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid {_MANAGER_SETTINGS_ENV_MANIFEST}: malformed JSON") from exc
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError(f"invalid {_MANAGER_SETTINGS_ENV_MANIFEST}: unsupported version")
    names = manifest.get("names")
    if not isinstance(names, list) or not all(isinstance(name, str) and name for name in names):
        raise ValueError(f"invalid {_MANAGER_SETTINGS_ENV_MANIFEST}: names must be non-empty strings")
    for name in names:
        environment.pop(name, None)


def _build_agent_environment(member_name: str, sys_prompt_file_path: str, task_file: str, result_file: str, task_id: str | None = None) -> dict[str, str]:
    """Build an isolated child environment for one member-agent invocation."""
    # task_id is optional so every existing caller keeps its behaviour. An async
    # caller supplies it to make the member report the same identifier the pool
    # already recorded, instead of the task temp-file basename.
    environment = os.environ.copy()
    _remove_manager_settings_environment(environment)
    environment.update({
        "PATH": os.environ.get("PATH", ""),
        "TOPSAILAI_ENABLE_SESSION_TEE_OUT": "1" if need_session_tee_out() else "0",
        "TOPSAILAI_ENABLE_SESSION_LOCK": "1" if need_session_lock() else "0",
        "SYSTEM_PROMPT": sys_prompt_file_path,
        "TOPSAILAI_SYSTEM_PROMPT": sys_prompt_file_path,
        "TOPSAILAI_AGENT_NAME": member_name,
        "TOPSAILAI_ENABLED_TOOLS": "",
        "ENABLED_TOOLS": "",
        # Only the recursion guard travels to the member. The manager's own
        # denylist is the manager's policy, not the member's: a member is
        # configured by its own .env, which its launcher sources after this
        # environment is built. Forwarding the whole list made a manager-only
        # exclusion (cmd_tool) silently disable that tool for every member, so
        # a member could neither run a command nor report back over the CLI.
        "TOPSAILAI_DISABLED_TOOLS": "ai_team",
        # Cleared for the same reason: a legacy denylist inherited from the
        # manager would re-disable a tool the member's own .env enables.
        "DISABLED_TOOLS": "",
        "TOPSAILAI_TASK": task_file,
        "TOPSAILAI_TASK_ID": task_id or os.path.basename(task_file),
        "TOPSAILAI_SAVE_RESULT_TO_FILE": result_file,
        # Forwarded explicitly so the member's session-message persistence is
        # decided by the task-pool switch instead of by inheriting the manager's
        # hardcoded TOPSAILAI_TEAM_AGENT_SESSION_NEED_SAVE_MESSAGE=1.
        "TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST":
            team_task_pool_session_message_persist(),
    })
    return environment


def _stop_process(record: _RunningProcess) -> None:
    """Stop and reap only the process tree owned by one invocation."""
    process, pgid = record.process, record.pgid
    # A reaped child does not mean the tree is empty: a grandchild that ignores
    # SIGTERM survives its parent, so the tree decides whether work remains.
    if not _tree_alive(process, pgid):
        return
    try:
        _signal_tree(process, pgid, signal.SIGTERM)
        process.wait(timeout=2)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass
    # The direct child may have exited while the group is still alive, and on a
    # platform without process groups the child itself is the only signal, so
    # escalation is driven by either form of liveness.
    if _tree_alive(process, pgid):
        try:
            _signal_tree(process, pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        # Bounded, because an unkillable child must not hang the worker forever.
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.error("process did not exit after SIGKILL: pid=%s", process.pid)


def _cancel_requested(registry_key: str | None) -> bool:
    """Report whether an operator already cancelled this registry task.

    The pool records the cancel before it signals, so this flag is the only way
    a launch that has not published a process yet can learn that it must not
    start. Without it, a cancel arriving between the registry's running claim
    and the process registration finds nothing to signal, reports not_running,
    and the member runs to completion while the task is later recorded as
    cancelled.
    """
    if not registry_key:
        return False
    try:
        from .ai_team_utils.ai_team_task_pool_ops import _get_registry
    except ImportError:
        from ai_team_utils.ai_team_task_pool_ops import _get_registry
    try:
        return _get_registry().cancel_requested(registry_key)
    except Exception as exc:
        # A registry that cannot answer must not block a launch, but the reason
        # is logged so a silently lost cancel stays diagnosable.
        logger.warning("cancel flag unavailable: registry_key=%s error=%s", registry_key, exc)
        return False


def _execute_agent(member_id: str, task: str, timeout_seconds: float = 0, task_id: str | None = None, registry_key: str | None = None) -> AgentExecutionResult:
    """Execute one member agent and return a structured result."""
    # task_id is optional so every existing caller keeps its behaviour. An async
    # caller supplies it to make the member report the same identifier the pool
    # already recorded, instead of the task temp-file basename.
    #
    # registry_key is the id an operator cancel looks up. It is separate from
    # task_id because the pool hands the member a stripped token while cancel
    # receives the full registry id; publishing under the token would make every
    # cancel report not_running while the member kept running.
    publish_key = registry_key or task_id
    started_at = time.monotonic()
    try:
        resolved_member_id = get_member_id(member_id)
    except Exception as exc:
        return AgentExecutionResult(member_id, member_id.strip(), "invalid_member", None, str(exc), 0.0)

    member_name = get_member_name(resolved_member_id)
    member_agent = resolved_member_id.rsplit('.', 1)[0] + ".agent"
    if not os.path.isfile(member_agent) or not os.access(member_agent, os.X_OK):
        error = f"invalid member agent: [{member_agent}]"
        return AgentExecutionResult(resolved_member_id, member_name, "invalid_member", None, error, time.monotonic() - started_at)

    prompt_content = (os.getenv("TOPSAILAI_TEAM_PROMPT_CONTENT") or "") + get_member_prompt(member_name)
    # Prepend the task-number declaration so the member knows its task number
    # without the dispatcher hand-writing it. Idempotent: already-declared text
    # is returned unchanged.
    task = _prepend_task_declaration(task, task_id)
    with (
        file_tool.ctxm_temp_file(prompt_content) as (sys_prompt_file_path, _),
        file_tool.ctxm_temp_file(task) as (task_file, _),
    ):
        result_file = task_file + ".result"
        try:
            environment = _build_agent_environment(
                member_name, sys_prompt_file_path, task_file, result_file, task_id
            )
        except ValueError as exc:
            logger.error("[call_agent] refusing member environment: member=%s error=%s", member_name, exc)
            return AgentExecutionResult(
                resolved_member_id, member_name, "failed", None, str(exc),
                time.monotonic() - started_at,
            )
        logger.info("[call_agent] launching member: member=%s system_prompt=%s result_file=%s", member_name, sys_prompt_file_path, result_file)
        process = None
        record = None
        try:
            # A cancel that arrived before this launch must not start a member.
            # The registry already holds the flag, but no process exists yet, so
            # the signal path cannot see it.
            if _cancel_requested(registry_key):
                return AgentExecutionResult(
                    resolved_member_id, member_name, "cancelled", None,
                    "cancelled by operator before the member was launched",
                    time.monotonic() - started_at,
                )
            process = subprocess.Popen([member_agent], env=environment, start_new_session=(os.name == "posix"))
            # The group id is captured here, while the child is certainly alive,
            # because it cannot be recovered once the child is reaped.
            record = _RunningProcess(process, _capture_pgid(process))
            _register_running_process(publish_key, record)
            # A cancel that arrived between the check above and this registration
            # found nothing to signal, so the flag is re-read now that the process
            # is reachable and the tree is stopped here instead.
            if _cancel_requested(registry_key):
                _stop_process(record)
                return AgentExecutionResult(
                    resolved_member_id, member_name, "cancelled", None,
                    "cancelled by operator during launch",
                    time.monotonic() - started_at,
                )
            try:
                exit_code = process.wait(timeout=timeout_seconds if timeout_seconds > 0 else None)
            except subprocess.TimeoutExpired:
                _stop_process(record)
                elapsed = time.monotonic() - started_at
                return AgentExecutionResult(resolved_member_id, member_name, "timed_out", None, f"agent timed out after {timeout_seconds:g} seconds", elapsed)

            elapsed = time.monotonic() - started_at
            if not os.path.exists(result_file):
                error = f"Failed: no found result file [{result_file}], [{member_name}] may be suspended or running in the background"
                logger.critical("[call_agent] no result file: member=%s exit_code=%s elapsed=%.2fs result=%s", member_name, exit_code, elapsed, result_file)
                return AgentExecutionResult(resolved_member_id, member_name, "failed", None, error, elapsed, exit_code)
            try:
                with open(result_file, encoding="utf-8") as fd:
                    content = fd.read()
            except OSError as exc:
                return AgentExecutionResult(resolved_member_id, member_name, "failed", None, f"cannot read result file: {exc}", elapsed, exit_code)
            if exit_code != 0:
                return AgentExecutionResult(resolved_member_id, member_name, "failed", content, f"agent exited with code {exit_code}", elapsed, exit_code)
            if not content:
                return AgentExecutionResult(resolved_member_id, member_name, "failed", content, "agent returned an empty result", elapsed, exit_code)
            return AgentExecutionResult(resolved_member_id, member_name, "succeeded", content, None, elapsed, exit_code)
        except OSError as exc:
            return AgentExecutionResult(resolved_member_id, member_name, "failed", None, f"cannot launch agent: {exc}", time.monotonic() - started_at)
        finally:
            if record is not None:
                # Unpublish before stopping, so a concurrent cancel cannot
                # signal a process this invocation is already retiring.
                _unregister_running_process(publish_key, record.process)
                _stop_process(record)
            if os.path.exists(result_file):
                file_tool.delete_file(result_file)


def _normalize_call_agent_timeout(timeout_seconds: float | str) -> tuple[float | None, str | None]:
    """Normalize the single-agent timeout without imposing an upper limit."""
    try:
        timeout = float(timeout_seconds)
        if timeout != timeout or timeout in (float("inf"), float("-inf")):
            raise ValueError
    except (TypeError, ValueError):
        return None, "timeout_seconds must be a finite number"
    if timeout <= 0:
        return 0, None
    return max(timeout, CALL_AGENT_MIN_TIMEOUT_SECONDS), None


def call_agent(member_id: str, task: str, timeout_seconds: float | str = 0) -> str | dict[str, str]:
    """Call one member to execute a task and return its plain-text result.

    Args:
        member_id: Team member identifier or member-file path.
        task: Non-empty task content.
        timeout_seconds: Finite timeout; positive values below 86400 are raised
            to 86400, while zero or negative values wait indefinitely.

    Returns:
        The member's task result, a backward-compatible failure string, or an
        invalid-request result when timeout_seconds is invalid.
    """
    timeout, error = _normalize_call_agent_timeout(timeout_seconds)
    if error:
        return {"status": "invalid_request", "reason": error}
    task = task.strip()
    assert task, "missing task"
    resolved_member_id = get_member_id(member_id)
    execution = _execute_agent(resolved_member_id, task, timeout)
    if execution.result is not None:
        return execution.result
    if execution.error:
        return execution.error
    return f"Failed: internal error [{execution.member_name}]"


def _parse_batch_requests(requests: list[dict[str, Any]] | str) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Parse and validate the batch container and correlation identifiers."""
    if isinstance(requests, str):
        try:
            requests = json.loads(requests)
        except json.JSONDecodeError as exc:
            return None, f"requests is not valid JSON: {exc.msg}"
    if not isinstance(requests, list) or not requests:
        return None, "requests must be a non-empty list"
    explicit_ids = [item.get("request_id") for item in requests if isinstance(item, dict) and "request_id" in item]
    if any(not isinstance(request_id, str) or not request_id.strip() for request_id in explicit_ids):
        return None, "explicit request_id values must be non-empty strings"
    normalized_ids = [request_id.strip() for request_id in explicit_ids]
    if len(normalized_ids) != len(set(normalized_ids)):
        return None, "explicit request_id values must be unique"
    return requests, None


def _get_max_concurrency() -> tuple[int | None, str | None]:
    """Resolve the environment-controlled worker count with a hard safety cap."""
    raw_value = os.getenv(PARALLEL_MAX_CONCURRENCY_ENV, str(DEFAULT_MAX_CONCURRENCY)).strip()
    try:
        value = int(raw_value)
    except ValueError:
        return None, f"{PARALLEL_MAX_CONCURRENCY_ENV} must be a positive integer"
    if value <= 0:
        return None, f"{PARALLEL_MAX_CONCURRENCY_ENV} must be a positive integer"
    return min(value, MAX_CONCURRENCY_LIMIT), None


def _invalid_item(index: int, item: Any) -> dict[str, Any] | None:
    """Return an item-level validation result, or None for a valid item."""
    request_id = str(index)
    member_id = ""
    if isinstance(item, dict):
        request_id = item.get("request_id", request_id)
        member_id = item.get("member_id", "")
    if not isinstance(item, dict):
        reason = "request item must be an object"
    elif not isinstance(member_id, str) or not member_id.strip():
        reason = "member_id must be a non-empty string"
    elif not isinstance(item.get("task"), str) or not item["task"].strip():
        reason = "task must be a non-empty string"
    else:
        return None
    return {"request_id": request_id, "index": index, "member_id": member_id, "member_name": "", "status": "invalid_request", "result": None, "error": reason, "elapsed_seconds": 0.0}


def _run_batch_item(index: int, item: dict[str, Any], default_timeout: float) -> dict[str, Any]:
    """Execute one validated batch item and convert it to the public result shape."""
    timeout, error = _normalize_call_agent_timeout(item.get("timeout_seconds", default_timeout))
    if error:
        return {"request_id": item.get("request_id", str(index)), "index": index, "member_id": item["member_id"], "member_name": "", "status": "invalid_request", "result": None, "error": "timeout_seconds must be a finite non-negative number", "elapsed_seconds": 0.0}
    execution = _execute_agent(item["member_id"].strip(), item["task"].strip(), timeout)
    return {
        "request_id": item.get("request_id", str(index)),
        "index": index,
        "member_id": item["member_id"],
        "member_name": execution.member_name,
        "status": execution.status,
        "result": execution.result,
        "error": execution.error,
        "elapsed_seconds": round(execution.elapsed_seconds, 3),
    }


def _batch_response(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate ordered item results into one batch response."""
    succeeded = sum(result["status"] == "succeeded" for result in results)
    timed_out = sum(result["status"] == "timed_out" for result in results)
    failed = len(results) - succeeded
    status = "completed" if failed == 0 else "completed_with_errors" if succeeded else "failed"
    return {"status": status, "summary": {"total": len(results), "succeeded": succeeded, "failed": failed, "timed_out": timed_out}, "results": results}


def call_agents(requests: list[dict[str, Any]] | str, timeout_seconds: float | str = 0) -> dict[str, Any]:
    """Call multiple members concurrently.

    Args:
        requests: A list or JSON-array string of objects containing member_id, task, optional request_id, and optional timeout_seconds.
        timeout_seconds: Default finite timeout for each request; positive values below 86400 are raised to 86400, while zero or negative values wait indefinitely.

    Environment:
        TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED controls registration.

    Returns:
        An ordered structured batch result.
    """
    if not env_tool.EnvReaderInstance.check_bool(PARALLEL_ENABLED_ENV):
        return {"status": "disabled", "reason": f"parallel agents are disabled; set {PARALLEL_ENABLED_ENV}=1 to enable", "summary": {"total": 0, "succeeded": 0, "failed": 0, "timed_out": 0}, "results": []}
    parsed_requests, error = _parse_batch_requests(requests)
    if error:
        return {"status": "invalid_request", "reason": error, "summary": {"total": 0, "succeeded": 0, "failed": 0, "timed_out": 0}, "results": []}
    max_concurrency, error = _get_max_concurrency()
    if error:
        return {"status": "invalid_request", "reason": error, "summary": {"total": 0, "succeeded": 0, "failed": 0, "timed_out": 0}, "results": []}
    default_timeout, error = _normalize_call_agent_timeout(timeout_seconds)
    if error:
        return {"status": "invalid_request", "reason": "timeout_seconds must be a finite non-negative number", "summary": {"total": 0, "succeeded": 0, "failed": 0, "timed_out": 0}, "results": []}

    results: list[dict[str, Any] | None] = [None] * len(parsed_requests)
    valid_items = []
    for index, item in enumerate(parsed_requests):
        invalid_result = _invalid_item(index, item)
        if invalid_result is not None:
            results[index] = invalid_result
        else:
            valid_items.append((index, item))

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_concurrency, max(1, len(valid_items)))) as executor:
            future_indexes = {executor.submit(_run_batch_item, index, item, default_timeout): index for index, item in valid_items}
            for future in concurrent.futures.as_completed(future_indexes):
                index = future_indexes[future]
                try:
                    results[index] = future.result()
                except Exception as exc:
                    item = parsed_requests[index]
                    results[index] = {"request_id": item.get("request_id", str(index)), "index": index, "member_id": item["member_id"], "member_name": "", "status": "failed", "result": None, "error": f"internal agent execution error: {exc}", "elapsed_seconds": 0.0}
    except KeyboardInterrupt:
        with _ACTIVE_PROCESSES_LOCK:
            active_processes = list(_ACTIVE_PROCESSES)
        for record in active_processes:
            _stop_process(record)
        raise

    return _batch_response([result for result in results if result is not None])


ASYNC_ENABLED_ENV = "TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED"


def operate_task_pool(action: str, **kwargs) -> dict[str, Any]:
    """Run team members asynchronously and collect their results.

    Use this tool when work can run in the background while you keep working.
    Submit tasks, then wait for a message, then read the results.

    Every submit must be followed by a wait. A task result is delivered as an
    injected message at the start of your next turn, never as this tool's
    return value. One wait wakes on one message, so N running tasks need up to
    N waits.

    Actions:
        submit: queue one or many tasks and return their ids immediately.
        wait: block until a new message arrives or a hard interrupt is
            requested. Always call this after submit.
        status: cheap poll of state for many task ids, or a page of retained
            tasks when task_ids is omitted. The page is bounded by limit and
            offset, and can be filtered by state.
        detail: read one task's full record, including the original task
            content and its result.
        cancel: stop the member process group of one or many tasks.
        btw: leave a message for a task that is still running. Only a running
            task accepts one; a queued or finished task is refused.
        list_members: list the member names this tool can submit to.

    Args:
        action (str): one of submit, wait, status, detail, cancel, btw,
            list_members.

        requests (list|str): submit only. A list, or a JSON array string, of
            objects. Each object needs member_id and task, and may set
            timeout_seconds. A single object is rejected; wrap it in a list.
        timeout_seconds (int|float|str): submit and wait. For submit, default timeout in seconds for
            every request that does not set its own. Zero or positive. A
            positive value below 86400 is raised to 86400, matching call_agent,
            because a member agent routinely needs longer than a few minutes;
            zero waits indefinitely.
        For wait, timeout_seconds is an optional bound in seconds. Omit it
            for the normal unbounded wait; fractional seconds are accepted.
            The submit minimum does not apply to wait.
        task_ids (list|str|int): status, cancel, and wait. A list, a JSON array
            string, or one id. Each id may be the full task_id returned by
            submit, or its short_id, written either as a number or as a numeric
            string. For status, omit it, or pass an empty value, to list the
            retained tasks as a page shaped by offset, limit, and state. For
            cancel it is required, because an omitted value would stop
            unrelated work. For wait it is accepted and ignored, so passing the
            ids you just submitted is harmless.
        offset (int): status only. How many matching tasks to skip before the
            page starts. Defaults to 0. Negative values are rejected.
        limit (int): status only. The largest number of tasks the answer may
            carry. Defaults to 20. Zero means no limit, which is how to ask for
            every match. Negative values are rejected.
        state (str): status only. Keep only tasks in this state, one of the
            states listed below. Omitted, every state is listed, with running
            and queued tasks first.
        task_id (str|int): detail and btw. One id returned by submit, or its
            short_id as a number or numeric string.
        message (str): btw only. The text to deliver to the running member. It
            is added to the member's live context over its control channel, so
            the member sees it on its next turn. Keep it short and
            self-contained. Blank text is rejected, and so is text longer than
            8000 characters.

        member_id (str): inside each submit request. A member name such as
            "ds-dev", or a path to a ".member" file. A bare name resolves
            against the team folder. Call action=list_members to see the valid
            names.

    Returns:
        dict: always has "status", one of submitted, woke, ok, unknown, or
        invalid_request.

        submit -> {"status": "submitted", "count": N, "tasks": [{"task_id",
            "short_id", "member_name", "state"}]}. Keep every task_id. short_id
            is the trailing counter of that id and is accepted anywhere an id
            is, so a later call can pass 3 instead of the whole string. A
            short_id is refused when it matches more than one retained task,
            which can happen when two copies of the pool module are loaded in
            one process; pass the full task_id then.
        wait -> {"status": "woke", "reason": R, "note": S}. R is "message"
            when a new message is waiting, "delivery_failed" when a task
            result could not be delivered, or "deadline" when
            timeout_seconds elapsed. On "message" read the injected message
            next turn. On "delivery_failed" call status then detail.
        status -> {"status": "ok", "count": N, "total": T, "offset": O,
            "limit": L, "has_more": B, "tasks": [{"task_id", "short_id",
            "state", "member_name", "result_preview", "error",
            "elapsed_seconds"}]}. count is the number of tasks in this answer,
            total is how many matched before the page was cut, and has_more is
            true when a later page exists. state keeps only that state. When
            task_ids is omitted and state is omitted, running and queued tasks
            come first, each group in submission order, oldest first; explicit
            task_ids keep the order you named. Pass offset to continue, and
            limit=0 for every match. Only the most recent tasks are retained,
            so an older id may report "unknown".
        detail -> {"status": "ok", "task_id", "short_id", "member_id",
            "member_name", "state", "task", "result", "error", "submitted_at",
            "started_at", "finished_at", "elapsed_seconds", "exit_code",
            "extra"} plus "task_truncated", "result_truncated",
            "error_truncated" flags. A truncated field keeps its head and tail
            with "...[truncated]..." in the middle, or becomes the bare text
            "[truncated]" when the field is too small to split. Never treat a
            truncated field as the complete text.
        list_members -> {"status": "ok", "count": N, "members": [{"member_name",
            "member_id"}]}. Pass member_name as member_id in submit.
        cancel -> {"status": "ok", "count": N, "tasks": [{"task_id", "state",
            "outcome"}]}. outcome is "signalled" when the process group got
            SIGTERM and exited, "killed" when it ignored SIGTERM and got
            SIGKILL, "not_running" when no process was published for that id,
            "already_exited" when the process had already ended,
            "already_finished" when the task was already final, "unknown"
            when the id was never submitted or has been evicted, or "error"
            when signalling that one id raised. The whole group is the unit
            that must be gone: a direct child exiting while a grandchild
            survives is escalated to SIGKILL, so no orphan is left behind. A
            cancelled task reports state=cancelled once its worker observes
            the stop, so poll status or wait for the completion message.
        btw -> {"status": "ok", "task_id", "note", "member_response"} when the
            member acknowledged that the message entered its context.
            "not_running" means the task is queued, already finished, or its
            member control channel is gone; the "state" field and the "note"
            say which. "unknown" means the id was never submitted or has been
            evicted. "failed" means the member rejected the request, did not
            add the message, or did not acknowledge in time. A btw is only
            accepted while the task is running, because a message sent to a
            task with no live member would never be read.
        unknown -> {"status": "unknown", "task_id": T}. The id was never
            submitted or has been evicted. This is a normal answer, not a
            failure.
        invalid_request -> {"status": "invalid_request", "reason": S}. Fix the
            named argument and call again.

        state is one of queued, running, succeeded, failed, timed_out,
        cancelled, delivery_failed, unknown. succeeded, failed, timed_out,
        cancelled and delivery_failed are final; queued and running are not.

        submitted_at, started_at and finished_at are Unix timestamps in
        seconds. They are null until that moment happens.

    Examples:
        # See which members exist
        operate_task_pool(action="list_members")

        # Submit two tasks
        operate_task_pool(action="submit", requests=[
            {"member_id": "ds-dev", "task": "review the parser"},
            {"member_id": "ds-dev", "task": "write the changelog"},
        ])

        # Wait for the first result, then read it
        operate_task_pool(action="wait")
        operate_task_pool(action="status", task_ids=["<id>"])
        operate_task_pool(action="detail", task_id="<id>")

        # Stop a task that is no longer needed
        operate_task_pool(action="cancel", task_ids=["<id>"])

        # Leave a note for a task that is still running
        operate_task_pool(action="btw", task_id="<id>", message="also check the empty-input case")
    """
    try:  # loaded as part of the plugin package
        from .ai_team_utils.ai_team_task_pool_ops import operate_task_pool as _dispatch
    except ImportError:  # loaded as a standalone module from the plugin source folder
        from ai_team_utils.ai_team_task_pool_ops import operate_task_pool as _dispatch

    return _dispatch(action, **kwargs)


TOOLS = dict(
    call_chat=call_chat,
    call_agent=call_agent,
    call_agents=call_agents,
)

if env_tool.EnvReaderInstance.check_bool("TOPSAILAI_TEAM_MANAGER_ONLY_AGENT"):
    del TOOLS["call_chat"]

if env_tool.EnvReaderInstance.check_bool(PARALLEL_ENABLED_ENV):
    del TOOLS["call_agent"]
else:
    del TOOLS["call_agents"]

# The async pool is the single launch entry point when it is enabled, so both
# synchronous tools are removed rather than offered beside it. Two launch paths
# would let the model pick the blocking one, which cannot observe the inject
# file and therefore stays deaf to operator messages for the whole member run.
# Registered conditionally rather than guarded by FLAG_TOOL_ENABLED, because a
# module-level flag would disable every tool in this module.
if env_tool.EnvReaderInstance.check_bool(ASYNC_ENABLED_ENV):
    TOOLS.pop("call_agent", None)
    TOOLS.pop("call_agents", None)
    TOOLS["operate_task_pool"] = operate_task_pool
