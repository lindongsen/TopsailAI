'''
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-11-29
Purpose: Action implementations for the async AI-team task pool.

The pool submits member-agent tasks in the background and delivers each result
through the Agent2LLM inject file, so the manager agent can keep working while
members run. The public tool entry lives in ``ai_team_tool.operate_task_pool``;
this module holds the heavy per-action logic so that file stays readable.

Env:
@TOPSAILAI_TEAM_ASYNC_MAX_CONCURRENCY: optional, default 4, worker bound;
@TOPSAILAI_TEAM_ASYNC_WAIT_POLL_SECONDS: optional, default 0.2, wait slice;
@TOPSAILAI_TEAM_ASYNC_MAX_RECORDS: optional, default 17, registry cap;
@TOPSAILAI_TEAM_ASYNC_DETAIL_MAX_CHARS: optional, default 8000, detail allowance.
'''

import os
import queue
import threading
import time
from typing import Any

from topsailai.logger import logger
from topsailai.utils import env_tool
from topsailai.utils.thread_local_tool import get_agent_object
from topsailai.tools.tool_utils.parameter import (
    invalid_request,
    resolve_finite_int,
    resolve_json_container,
    resolve_str_param,
)

try:  # loaded as part of the plugin package
    from .ai_team_task_registry import (
        STATE_CANCELLED,
        STATE_DELIVERY_FAILED,
        STATE_FAILED,
        STATE_QUEUED,
        STATE_RUNNING,
        STATE_SUCCEEDED,
        STATE_TIMED_OUT,
        STATE_UNKNOWN,
        TERMINAL_STATES,
        get_registry,
        short_id_from_task_id,
    )
except ImportError:  # loaded as a standalone module from the plugin source folder
    from ai_team_utils.ai_team_task_registry import (
        STATE_CANCELLED,
        STATE_DELIVERY_FAILED,
        STATE_FAILED,
        STATE_QUEUED,
        STATE_RUNNING,
        STATE_SUCCEEDED,
        STATE_TIMED_OUT,
        STATE_UNKNOWN,
        TERMINAL_STATES,
        get_registry,
        short_id_from_task_id,
    )


ASYNC_MAX_CONCURRENCY_ENV = "TOPSAILAI_TEAM_ASYNC_MAX_CONCURRENCY"
ASYNC_WAIT_POLL_SECONDS_ENV = "TOPSAILAI_TEAM_ASYNC_WAIT_POLL_SECONDS"
ASYNC_MAX_RECORDS_ENV = "TOPSAILAI_TEAM_ASYNC_MAX_RECORDS"
ASYNC_DETAIL_MAX_CHARS_ENV = "TOPSAILAI_TEAM_ASYNC_DETAIL_MAX_CHARS"

DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_WAIT_POLL_SECONDS = 0.2
DEFAULT_MAX_RECORDS = 17
DEFAULT_DETAIL_MAX_CHARS = 8000

# The status action pages its listing so one poll cannot flood the context. The
# default limit is above the default record cap, so a normal registry is still
# listed whole; it only bounds the answer once the cap is raised. A limit of
# zero means "no limit", which is the explicit way to ask for every record.
DEFAULT_STATUS_OFFSET = 0
DEFAULT_STATUS_LIMIT = 20
STATUS_LIMIT_UNLIMITED = 0

# The states a caller may filter on, in the order the docstring lists them.
STATUS_FILTER_STATES = (
    STATE_QUEUED,
    STATE_RUNNING,
    STATE_SUCCEEDED,
    STATE_FAILED,
    STATE_TIMED_OUT,
    STATE_CANCELLED,
    STATE_DELIVERY_FAILED,
    STATE_UNKNOWN,
)

# When no state filter is given, live work is listed before finished work so a
# poll shows what still needs attention first. The order inside each group stays
# submission order, oldest first.
STATUS_PRIORITY_STATES = (STATE_RUNNING, STATE_QUEUED)

DELIVERY_MAX_ATTEMPTS = 3
DELIVERY_RETRY_SECONDS = 0.05

# A btw message is added to the member's live context, so it is bounded. The
# allowance matches the detail action's default so one operator message can
# never cost more context than reading a whole task record.
BTW_MAX_CHARS = DEFAULT_DETAIL_MAX_CHARS

# /ctx.btw answers with this prefix once it has appended the message. The
# control handler reports ok whenever the instruction merely ran, so the reply
# text is the only evidence that the message actually entered the context.
BTW_CONFIRMATION_PREFIX = "added 1 user message to Agent2LLM context"

WAKE_MESSAGE = "message"
WAKE_DELIVERY_FAILED = "delivery_failed"

_TASK_ID_LOCK = threading.Lock()
_TASK_ID_COUNTER = 0


def _resolve_executor():
    """Return the member-agent executor from the owning tool module.

    Resolved lazily rather than imported at module level. ``ai_team_tool``
    imports this module to expose the tool entry, so a module-level import in
    the other direction would create a cycle whose outcome depends on which
    module the loader happens to import first.
    """
    try:
        from ..ai_team_tool import _execute_agent
    except ImportError:
        from ai_team_tool import _execute_agent
    return _execute_agent


def _resolve_member_helpers():
    """Return the member-id helpers from the owning tool module."""
    try:
        from ..ai_team_tool import get_member_id, get_member_name
    except ImportError:
        from ai_team_tool import get_member_id, get_member_name
    return get_member_id, get_member_name


def _resolve_min_timeout_seconds() -> float:
    """Return the shared minimum agent timeout from the owning tool module.

    Resolved lazily for the same cycle reason as ``_resolve_executor``. Reusing
    the constant instead of restating 86400 keeps the blocking and async paths
    on one floor, so a caller cannot get a different timeout by choosing a
    different entry point.
    """
    try:
        from ..ai_team_tool import CALL_AGENT_MIN_TIMEOUT_SECONDS
    except ImportError:
        from ai_team_tool import CALL_AGENT_MIN_TIMEOUT_SECONDS
    return CALL_AGENT_MIN_TIMEOUT_SECONDS


def _apply_timeout_floor(timeout: float) -> float:
    """Raise a positive timeout to the shared floor, keeping zero unbounded."""
    # Zero and negative values mean "wait indefinitely" and must stay untouched;
    # only a positive value below the floor is raised. A member agent routinely
    # needs more than a few minutes, so a short caller-supplied bound would stop
    # a healthy run and report a timeout that the operator never intended.
    if timeout <= 0:
        return timeout
    return max(timeout, _resolve_min_timeout_seconds())


def _resolve_cancel_helper():
    """Return the process-group cancel helper from the owning tool module.

    Resolved lazily for the same cycle reason as ``_resolve_executor``, and
    through a resolver so a test can substitute a double without a real process.
    """
    try:
        from ..ai_team_tool import _cancel_agent_process
    except ImportError:
        from ai_team_tool import _cancel_agent_process
    return _cancel_agent_process


def _resolve_member_socket_path():
    """Return the member control-socket resolver from the owning tool module.

    Resolved lazily for the same cycle reason as ``_resolve_executor``. The
    helper lives in the tool module because that is where the member is
    launched and where its process group is published, so the launcher and the
    btw action share one implementation instead of two spellings that could
    drift apart.
    """
    try:
        from ..ai_team_tool import get_member_control_socket_path
    except ImportError:
        from ai_team_tool import get_member_control_socket_path
    return get_member_control_socket_path


def _resolve_control_sender():
    """Return the control-channel sender used to reach a running member.

    Resolved lazily so a test can substitute a double without a live socket,
    and so importing this module never requires the CLI transport.
    """
    from topsailai.cli.cli_topsailai.runtime_control import send_to_control

    return send_to_control


def _resolve_concurrency_limit() -> int:
    """Return the hard concurrency cap declared by the owning tool module."""
    try:
        from ..ai_team_tool import MAX_CONCURRENCY_LIMIT
    except ImportError:
        from ai_team_tool import MAX_CONCURRENCY_LIMIT
    return MAX_CONCURRENCY_LIMIT


def _read_positive_int(name: str, default: int) -> int:
    """Read a positive integer environment value, falling back on invalid input."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("invalid %s=[%s], using default %s", name, raw, default)
        return default
    if value <= 0:
        logger.warning("non-positive %s=[%s], using default %s", name, raw, default)
        return default
    return value


def _read_positive_float(name: str, default: float) -> float:
    """Read a positive float environment value, falling back on invalid input."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("invalid %s=[%s], using default %s", name, raw, default)
        return default
    if value <= 0:
        logger.warning("non-positive %s=[%s], using default %s", name, raw, default)
        return default
    return value


def _is_blank(value: Any) -> bool:
    """Report whether a parameter was omitted or carries no usable value."""
    # An LLM may send None, "", "  ", or an empty list for "no ids". All four
    # mean the same thing to a caller, so they share one predicate instead of
    # each branch inventing its own emptiness test.
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


def _coerce_task_id_value(value: Any) -> str | None:
    """Return one id as text, accepting an integer or a numeric string.

    A short id is a counter, so a caller naturally writes it as a number. The
    tool schema is string-first, but rejecting ``3`` for a value the model
    already understands as an id would fail a reasonable call for no benefit.
    ``bool`` is rejected explicitly because it is an ``int`` subclass and
    ``True`` would otherwise silently mean task 1.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    return None


def _resolve_task_id_list(value: Any, parameter: str) -> tuple[list[str] | None, dict | None]:
    """Resolve a list of ids, accepting integers and numeric strings.

    Mirrors ``resolve_str_list`` for the accepted shapes (a list, one value, or
    a JSON array string) but coerces each item through
    ``_coerce_task_id_value``, so ``[3]`` and ``["3"]`` mean the same thing.
    """
    if isinstance(value, list):
        items = value
    elif isinstance(value, str):
        if not value.strip():
            return None, invalid_request(
                parameter, value, "must be a non-empty string or list"
            )
        if value.lstrip().startswith(("[", "{")):
            items, error = resolve_json_container(value, parameter, list)
            if error:
                return None, error
        else:
            items = [value]
    elif isinstance(value, int) and not isinstance(value, bool):
        items = [value]
    else:
        return None, invalid_request(parameter, value, "must be a list or string")

    resolved = []
    for item in items:
        text = _coerce_task_id_value(item)
        if text is None:
            return None, invalid_request(
                parameter, item, "must be a non-empty string or a number"
            )
        resolved.append(text)
    return resolved, None


def _resolve_task_id_alias(
    registry, raw: Any, parameter: str = "task_id"
) -> tuple[str | None, dict | None]:
    """Resolve one id parameter to a full task id, accepting a short id.

    A full id always wins, so an exact match is never reinterpreted. Otherwise a
    numeric value is looked up as a short id: exactly one match resolves, no
    match is returned unchanged so the caller reports ``unknown``, and more than
    one match is refused. Refusing is the whole point: ``cancel`` signals a
    process group and ``btw`` writes into a live context, so guessing between
    two records would act on work the caller never named.
    """
    text = _coerce_task_id_value(raw)
    if text is None:
        return None, invalid_request(
            parameter, raw, "must be a non-empty string or a number"
        )
    if registry.get(text) is not None:
        return text, None
    if not text.isdigit():
        return text, None

    matches = registry.find_by_short_id(text)
    if not matches:
        return text, None
    if len(matches) > 1:
        return None, invalid_request(
            parameter,
            raw,
            f"short id {text} matches {len(matches)} tasks ({', '.join(matches)}); "
            "pass the full task_id instead",
        )
    return matches[0], None


def _resolve_task_id_aliases(registry, values: list[str]) -> tuple[list[str] | None, dict | None]:
    """Resolve every id in a list before the caller acts on any of them.

    Resolving the whole list first is what keeps a bad alias from producing a
    partial action: a cancel that signalled the first three ids and then hit an
    ambiguous fourth would have stopped work the caller never confirmed.
    """
    resolved = []
    for value in values:
        task_id, error = _resolve_task_id_alias(registry, value, "task_ids")
        if error:
            return None, error
        resolved.append(task_id)
    return resolved, None


def _get_max_concurrency() -> int:
    """Resolve the worker bound, reusing the existing hard safety cap."""
    return min(
        _read_positive_int(ASYNC_MAX_CONCURRENCY_ENV, DEFAULT_MAX_CONCURRENCY),
        _resolve_concurrency_limit(),
    )


def _get_wait_poll_seconds() -> float:
    """Resolve the wait poll slice."""
    return _read_positive_float(ASYNC_WAIT_POLL_SECONDS_ENV, DEFAULT_WAIT_POLL_SECONDS)


def _get_detail_max_chars() -> int:
    """Resolve the per-field truncation allowance for the detail action."""
    return _read_positive_int(ASYNC_DETAIL_MAX_CHARS_ENV, DEFAULT_DETAIL_MAX_CHARS)


def _get_registry():
    """Return the process-scoped registry configured with the current cap."""
    return get_registry(_read_positive_int(ASYNC_MAX_RECORDS_ENV, DEFAULT_MAX_RECORDS))


def _generate_task_id() -> str:
    """Generate a task id in the same format the core task tool produces."""
    # The core generate_task_id() formats the timestamp to whole seconds, so two
    # submissions inside one second collide. The pool keeps that exact format and
    # appends a per-process counter, which makes the id unique without changing
    # the shape any consumer already parses.
    global _TASK_ID_COUNTER
    with _TASK_ID_LOCK:
        _TASK_ID_COUNTER += 1
        counter = _TASK_ID_COUNTER
    from topsailai.utils import time_tool
    from topsailai.workspace.task.task_tool import generate_task_id

    # The timestamp is the compact numeric spelling, so the id stays sortable and
    # free of the colons an ISO form carries. The counter is joined with a hyphen
    # because a dot would read as another id segment.
    stamp = time_tool.get_current_compact_datetime()
    return generate_task_id(f"{stamp}-{counter}")


def _task_id_token(task_id: str) -> str:
    """Return the part of a pool task id that a member process should receive."""
    # A member runs as a different process, so the core generate_task_id() sees a
    # different pid and would prepend its own {session}.{pid}. prefix. Passing the
    # full pool id would therefore nest two prefixes and produce a filename that
    # no longer matches the id the pool reported. Passing only the token keeps the
    # member's own id in the original one-prefix format.
    prefix = f"{env_tool.get_session_id() or 'topsailai'}.{os.getpid()}."
    if task_id.startswith(prefix):
        return task_id[len(prefix):]
    return task_id


def _resolve_inject_path() -> str:
    """Return the Agent2LLM inject file path for this process."""
    # Kept as a separate function so tests can replace the path without touching
    # the real session folder.
    from topsailai.workspace.agent.runtime_message_sources.file import (
        get_default_inject_message_file_path,
    )
    return get_default_inject_message_file_path()


def _inject_file_has_content(path: str) -> bool:
    """Report whether the inject file holds a non-empty payload."""
    # Existence is not the signal. _clear_file() truncates the file rather than
    # deleting it, so after a normal consumption the file still exists at size
    # zero. A wait that polled os.path.exists() would break immediately and
    # forever.
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def _check_hard_interrupt() -> None:
    """Raise HardInterruptError when the control channel requested a stop."""
    # A blocking tool never returns to the loop top, which is the only place the
    # agent checks the interrupt flag, so the wait must check it itself. The flag
    # path is session- and pid-scoped and is owned by the agent, so this delegates
    # to the agent method instead of reimplementing the path.
    agent = get_agent_object()
    if agent is None:
        return
    agent._check_hard_interrupt()


def _deliver_result(task_id: str, member_name: str, state: str, result: str | None, error: str | None) -> bool:
    """Write one completion message to the inject file with bounded retries."""
    # The payload always carries the task id, which makes two byte-identical
    # results differ. Without that, the consumer's duplicate-digest guard would
    # silently drop the second one.
    from topsailai.workspace.agent.runtime_message_sources.file import write_message

    content = {
        "type": "ai_team_task_result",
        "task_id": task_id,
        "member_name": member_name,
        "state": state,
        "result": result,
        "error": error,
    }
    path = _resolve_inject_path()
    for attempt in range(1, DELIVERY_MAX_ATTEMPTS + 1):
        if write_message(path, content):
            return True
        logger.warning(
            "task result delivery failed: task_id=%s attempt=%s/%s path=%s",
            task_id, attempt, DELIVERY_MAX_ATTEMPTS, path,
        )
        if attempt < DELIVERY_MAX_ATTEMPTS:
            time.sleep(DELIVERY_RETRY_SECONDS)
    return False


def _map_execution_state(status: str) -> str:
    """Map an execution status onto a registry terminal state."""
    if status == STATE_SUCCEEDED:
        return STATE_SUCCEEDED
    if status == STATE_TIMED_OUT:
        return STATE_TIMED_OUT
    # A launch that refused to start because the operator cancelled it is a
    # cancel, not a failure; mapping it to failed would report the wrong cause.
    if status == STATE_CANCELLED:
        return STATE_CANCELLED
    return STATE_FAILED


def _run_task(task_id: str, member_id: str, task: str, timeout_seconds: float) -> None:
    """Execute one task, record its outcome, and deliver the completion message."""
    # This runs on a worker thread and never touches agent.messages. The inject
    # file is the only transport, because a direct append would displace the
    # tool-call anchor and make the tool result lose its pairing.
    registry = _get_registry()

    # mark_running is the atomic claim: it refuses a record that is already
    # terminal. That covers both a cancel that arrived while the task was queued
    # and a cancel that finished the record before this worker dequeued it, so a
    # cancelled task can never launch a member.
    if registry.mark_running(task_id) is None:
        logger.info("async task skipped because it was cancelled while queued: task_id=%s", task_id)
        return

    try:
        # The member receives the stripped token so its own id keeps the
        # one-prefix format, while the process is published under the full
        # registry id that an operator cancel looks up.
        execution = _resolve_executor()(
            member_id,
            task,
            timeout_seconds,
            task_id=_task_id_token(task_id),
            registry_key=task_id,
        )
        state = _map_execution_state(execution.status)
        member_name = execution.member_name
        result = execution.result
        error = execution.error
        # A cancelled member exits non-zero, which would otherwise be recorded
        # as a plain failure. The operator's intent wins, so the terminal state
        # reports cancelled and the error explains why the result is missing.
        if registry.cancel_requested(task_id):
            state = STATE_CANCELLED
            result = None
            error = error or "cancelled by operator"
        registry.finish(
            task_id,
            state,
            result=result,
            error=error,
            elapsed_seconds=round(execution.elapsed_seconds, 3),
            exit_code=execution.exit_code,
        )
    except Exception as exc:
        logger.exception("task execution raised: task_id=%s member_id=%s", task_id, member_id)
        state = STATE_FAILED
        member_name = ""
        result = None
        error = f"internal task execution error: {exc}"
        registry.finish(task_id, state, result=None, error=error)

    if not _deliver_result(task_id, member_name, state, result, error):
        registry.mark_delivery_failed(task_id, "completion message could not be delivered")
        registry.signal_delivery_failure()


def _deliver_cancelled(task_id: str, record: dict[str, Any]) -> None:
    """Deliver the completion message for a task the operator already cancelled.

    The caller has already written the terminal cancelled state, so this only
    reports it. Delivery is attempted for a cancelled task too, because a caller
    blocked in wait would otherwise never learn that the task ended.
    """
    registry = _get_registry()
    error = record.get("error") or "cancelled by operator"
    if not _deliver_result(
        task_id,
        record.get("member_name") or record.get("member_id") or "",
        STATE_CANCELLED,
        None,
        error,
    ):
        registry.mark_delivery_failed(task_id, "completion message could not be delivered")
        registry.signal_delivery_failure()


class _WorkerPool:
    """Bounded daemon-thread pool for background task execution."""
    # Daemon threads are deliberate. ThreadPoolExecutor joins its workers at
    # interpreter exit, so a long member run would keep the manager process alive
    # after the session ended. A daemon worker lets the manager exit while the
    # member subprocess, which already runs in its own session, finishes on its
    # own.

    def __init__(self, max_workers: int):
        self._max_workers = max(1, max_workers)
        self._queue: queue.Queue = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def submit(self, task_id: str, member_id: str, task: str, timeout_seconds: float) -> None:
        """Queue one task and start workers on demand."""
        self._queue.put((task_id, member_id, task, timeout_seconds))
        self._ensure_workers()

    def _ensure_workers(self) -> None:
        """Start worker threads up to the configured bound."""
        with self._lock:
            while len(self._threads) < self._max_workers:
                worker = threading.Thread(
                    target=self._work,
                    name=f"ai-team-task-{len(self._threads)}",
                    daemon=True,
                )
                worker.start()
                self._threads.append(worker)

    def _work(self) -> None:
        """Consume queued tasks until the process exits."""
        while True:
            task_id, member_id, task, timeout_seconds = self._queue.get()
            try:
                _run_task(task_id, member_id, task, timeout_seconds)
            except Exception:
                logger.exception("worker failed outside task handling: task_id=%s", task_id)
            finally:
                self._queue.task_done()


_POOL: _WorkerPool | None = None
_POOL_LOCK = threading.Lock()


def _get_pool() -> _WorkerPool:
    """Return the process-scoped worker pool, creating it on first use."""
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = _WorkerPool(_get_max_concurrency())
        return _POOL


def _truncate_text(text: str | None, allowance: int) -> tuple[str | None, bool]:
    """Return a bounded head/tail representation of one text field."""
    # The rule mirrors _truncate_value in tools/jev_tool_utils/context.py: keep a
    # head and a tail, insert ...[truncated]... between them, and fall back to a
    # bare marker when the allowance is too small to split. It is reimplemented
    # here rather than imported because that helper is private to another
    # package, and importing a private name across modules would couple this
    # plugin to an internal detail of the core project.
    if text is None:
        return None, False
    if len(text) <= allowance:
        return text, False
    marker = "...[truncated]..."
    if allowance <= len(marker) + 2:
        return "[truncated]", True
    keep = max((allowance - len(marker)) // 2, 1)
    return f"{text[:keep]}{marker}{text[-keep:]}", True


class TaskSubmitOperator:
    """Submit one or many member tasks and return their ids immediately."""

    ALLOWED_KEYS = frozenset({"requests", "timeout_seconds"})

    def __init__(self, **kwargs: Any):
        self._requests = kwargs.get("requests")
        self._timeout_seconds = kwargs.get("timeout_seconds", 0)

    def run(self) -> dict[str, Any]:
        """Validate the batch, queue every task, and return the ids."""
        requests, error = resolve_json_container(self._requests, "requests", list)
        if error:
            return error
        if not requests:
            return invalid_request("requests", self._requests, "must be a non-empty list")

        timeout, error = resolve_finite_int(self._timeout_seconds, "timeout_seconds")
        if error:
            return error
        if timeout < 0:
            return invalid_request("timeout_seconds", self._timeout_seconds, "must be zero or positive")
        timeout = _apply_timeout_floor(timeout)

        normalized = []
        for index, item in enumerate(requests):
            if not isinstance(item, dict):
                return invalid_request("requests", item, f"item {index} must be an object")
            member_id = item.get("member_id")
            task = item.get("task")
            if not isinstance(member_id, str) or not member_id.strip():
                return invalid_request(
                    f"requests[{index}].member_id",
                    member_id,
                    "must be a non-empty string",
                )
            if not isinstance(task, str) or not task.strip():
                return invalid_request(
                    f"requests[{index}].task",
                    task,
                    "must be a non-empty string",
                )
            item_timeout = item.get("timeout_seconds", timeout)
            item_timeout, error = resolve_finite_int(item_timeout, "timeout_seconds")
            if error:
                return error
            if item_timeout < 0:
                return invalid_request("timeout_seconds", item_timeout, f"item {index} must be zero or positive")
            item_timeout = _apply_timeout_floor(item_timeout)
            normalized.append((member_id.strip(), task.strip(), item_timeout))

        get_member_id, get_member_name = _resolve_member_helpers()
        registry = _get_registry()
        pool = _get_pool()
        submitted = []
        for member_id, task, item_timeout in normalized:
            try:
                resolved_member_id = get_member_id(member_id)
            except Exception:
                # get_member_id raises a message that already names the field,
                # so reusing it here would print "invalid member_id" twice.
                return invalid_request(
                    "member_id",
                    member_id,
                    "is not a member name or a .member file path; "
                    "call action=list_members to see the valid names",
                )
            member_name = get_member_name(resolved_member_id)
            task_id = _generate_task_id()
            registry.create(task_id, resolved_member_id, member_name, task, item_timeout)
            pool.submit(task_id, resolved_member_id, task, item_timeout)
            submitted.append({
                "task_id": task_id,
                "short_id": short_id_from_task_id(task_id),
                "member_name": member_name,
                "state": "queued",
            })

        logger.info("async task pool submitted %s task(s)", len(submitted))
        return {
            "status": "submitted",
            "count": len(submitted),
            "tasks": submitted,
            "next": "call this tool again with action=wait",
        }


class TaskWaitOperator:
    """Block until a new message arrives or a hard interrupt is requested."""
    # The wait observes the inject file and never consumes it. Consumption belongs
    # to the loop's injection step, which runs at the top of the next iteration; a
    # wait that cleared the file would delete the message before the model saw it.
    #
    # timeout_seconds is an optional diagnostic bound, not a production timeout.
    # The contract keeps the wait unbounded by default (C5) because a member task
    # may legitimately run for minutes; the bound exists so a caller can prove the
    # wake path in a test without waiting for a real completion. Omitting it
    # restores the unbounded behaviour.
    #
    # task_ids is accepted and ignored. A caller naturally passes the ids it just
    # submitted, and rejecting them would fail a reasonable call for no benefit.
    # The wake condition stays the inject file, because that is the one transport
    # a task result and an operator /ctx.btw share.

    ALLOWED_KEYS = frozenset({"timeout_seconds", "task_ids"})

    def __init__(self, **kwargs: Any):
        self._timeout_seconds = kwargs.get("timeout_seconds")

    def run(self) -> dict[str, Any]:
        """Poll until a wake condition is observed."""
        registry = _get_registry()
        path = _resolve_inject_path()
        slice_seconds = _get_wait_poll_seconds()
        deadline = None
        if self._timeout_seconds is not None:
            deadline = time.monotonic() + float(self._timeout_seconds)

        while True:
            _check_hard_interrupt()

            if registry.delivery_failure_pending():
                registry.clear_delivery_failure()
                logger.warning("async task wait woke on delivery failure")
                return {
                    "status": "woke",
                    "reason": WAKE_DELIVERY_FAILED,
                    "note": "a task result could not be delivered; use action=status then action=detail",
                }

            if _inject_file_has_content(path):
                return {
                    "status": "woke",
                    "reason": WAKE_MESSAGE,
                    "note": "a new message is waiting; it will be injected at the start of the next turn",
                }

            if deadline is not None and time.monotonic() >= deadline:
                return {
                    "status": "woke",
                    "reason": "deadline",
                    "note": "the wait deadline elapsed without a new message",
                }

            time.sleep(slice_seconds)


def _resolve_status_offset(value: Any) -> tuple[int | None, dict | None]:
    """Resolve the status page offset, defaulting to zero when omitted."""
    if _is_blank(value):
        return DEFAULT_STATUS_OFFSET, None
    offset, error = resolve_finite_int(value, "offset")
    if error:
        return None, error
    if offset < 0:
        return None, invalid_request("offset", value, "must be zero or positive")
    return offset, None


def _resolve_status_limit(value: Any) -> tuple[int | None, dict | None]:
    """Resolve the status page size, defaulting to the documented limit.

    Zero is the explicit "no limit" spelling, so a caller that wants every
    retained record can ask for it instead of guessing a large number.
    """
    if _is_blank(value):
        return DEFAULT_STATUS_LIMIT, None
    limit, error = resolve_finite_int(value, "limit")
    if error:
        return None, error
    if limit < 0:
        return None, invalid_request("limit", value, "must be zero or positive")
    return limit, None


def _resolve_status_state(value: Any) -> tuple[str | None, dict | None]:
    """Resolve the optional state filter, refusing a state that cannot occur."""
    if _is_blank(value):
        return None, None
    if not isinstance(value, str):
        return None, invalid_request(
            "state", value, f"must be one of {', '.join(STATUS_FILTER_STATES)}"
        )
    state = value.strip()
    if state not in STATUS_FILTER_STATES:
        return None, invalid_request(
            "state", value, f"must be one of {', '.join(STATUS_FILTER_STATES)}"
        )
    return state, None


def _prioritise_live_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """List running and queued tasks before finished ones, keeping submission order.

    The registry only guarantees submission order, so the sort is stable and
    each group keeps the oldest-first order a caller already expects. Live work
    is what a poll needs to see first; finished records stay in the answer
    instead of being hidden, so an overview still shows the whole registry.
    """
    live = [task for task in tasks if task.get("state") in STATUS_PRIORITY_STATES]
    rest = [task for task in tasks if task.get("state") not in STATUS_PRIORITY_STATES]
    return live + rest


def _status_listing_note(
    state: str | None, total: int, shown: int, offset: int, limit: int
) -> str:
    """Describe what the listing selected and whether more records exist."""
    parts = ["task_ids was omitted, so retained tasks are listed"]
    if state is None:
        parts.append("running and queued tasks are listed first")
    else:
        parts.append(f"filtered to state={state}")
    parts.append(f"{shown} of {total} shown from offset {offset}")
    remaining = total - offset - shown
    if remaining > 0:
        parts.append(
            f"{remaining} more exist; pass offset={offset + shown} to continue, "
            "or limit=0 to list every match"
        )
    return "; ".join(parts)


class TaskStatusOperator:
    """Report the cheap state projection for many task ids."""

    ALLOWED_KEYS = frozenset({"task_ids", "offset", "limit", "state"})

    def __init__(self, **kwargs: Any):
        self._task_ids = kwargs.get("task_ids")
        self._offset = kwargs.get("offset")
        self._limit = kwargs.get("limit")
        self._state = kwargs.get("state")

    def run(self) -> dict[str, Any]:
        """Return one status projection per requested id, or a page of retained ids."""
        offset, error = _resolve_status_offset(self._offset)
        if error:
            return error
        limit, error = _resolve_status_limit(self._limit)
        if error:
            return error
        state, error = _resolve_status_state(self._state)
        if error:
            return error

        # An omitted or empty task_ids means "list the retained tasks", because
        # a caller that wants an overview has no ids to pass. A non-empty value
        # keeps the explicit-id path, so an unknown id still reports "unknown"
        # instead of being silently dropped from a full listing.
        registry = _get_registry()
        listed = _is_blank(self._task_ids)
        if listed:
            task_ids = registry.all_task_ids()
        else:
            task_ids, error = _resolve_task_id_list(self._task_ids, "task_ids")
            if error:
                return error
            task_ids, error = _resolve_task_id_aliases(registry, task_ids)
            if error:
                return error

        tasks = [registry.status_view(task_id) for task_id in task_ids]
        if state is not None:
            tasks = [task for task in tasks if task.get("state") == state]
        elif listed:
            # Only the listing chooses the order; explicit ids stay in the order
            # the caller named them.
            tasks = _prioritise_live_tasks(tasks)

        total = len(tasks)
        if limit == STATUS_LIMIT_UNLIMITED:
            page = tasks[offset:]
        else:
            page = tasks[offset:offset + limit]
        response: dict[str, Any] = {
            "status": "ok",
            "count": len(page),
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(page) < total,
            "tasks": page,
        }
        if listed:
            response["note"] = _status_listing_note(state, total, len(page), offset, limit)
        return response


class TaskDetailOperator:
    """Return one bounded full task record from the registry."""

    ALLOWED_KEYS = frozenset({"task_id"})

    def __init__(self, **kwargs: Any):
        self._task_id = kwargs.get("task_id")

    def run(self) -> dict[str, Any]:
        """Return the full record with bounded text fields."""
        registry = _get_registry()
        task_id, error = _resolve_task_id_alias(registry, self._task_id)
        if error:
            return error
        record = registry.get(task_id)
        if record is None:
            return {"status": "unknown", "task_id": task_id}

        allowance = _get_detail_max_chars()
        task_text, task_truncated = _truncate_text(record.get("task"), allowance)
        result_text, result_truncated = _truncate_text(record.get("result"), allowance)
        error_text, error_truncated = _truncate_text(record.get("error"), allowance)

        return {
            "status": "ok",
            "task_id": record.get("task_id"),
            "short_id": record.get("short_id"),
            "schema_version": record.get("schema_version"),
            "member_id": record.get("member_id"),
            "member_name": record.get("member_name"),
            "state": record.get("state"),
            "task": task_text,
            "task_truncated": task_truncated,
            "result": result_text,
            "result_truncated": result_truncated,
            "error": error_text,
            "error_truncated": error_truncated,
            "submitted_at": record.get("submitted_at"),
            "started_at": record.get("started_at"),
            "finished_at": record.get("finished_at"),
            "elapsed_seconds": record.get("elapsed_seconds"),
            "exit_code": record.get("exit_code"),
            "extra": record.get("extra") or {},
        }


class TaskListMembersOperator:
    """List the member files a submit call can address."""

    ALLOWED_KEYS = frozenset()

    def __init__(self, **kwargs: Any):
        pass

    def run(self) -> dict[str, Any]:
        """Return every member name discoverable under the team path."""
        team_path = env_tool.EnvReaderInstance.get("TOPSAILAI_TEAM_PATH")
        if not team_path:
            return {
                "status": "ok",
                "count": 0,
                "members": [],
                "note": "TOPSAILAI_TEAM_PATH is not set, so no member folder can be scanned",
            }
        if not os.path.isdir(team_path):
            return {
                "status": "ok",
                "count": 0,
                "members": [],
                "note": f"TOPSAILAI_TEAM_PATH does not exist: {team_path}",
            }

        members = []
        for entry in sorted(os.listdir(team_path)):
            if not entry.endswith(".member"):
                continue
            path = os.path.join(team_path, entry)
            if not os.path.isfile(path):
                continue
            members.append({
                "member_name": entry[: -len(".member")],
                "member_id": path,
            })

        return {
            "status": "ok",
            "count": len(members),
            "members": members,
            "note": "pass member_name as member_id in action=submit",
        }


class TaskCancelOperator:
    """Stop the member process group of one or many tasks."""

    ALLOWED_KEYS = frozenset({"task_ids"})

    def __init__(self, **kwargs: Any):
        self._task_ids = kwargs.get("task_ids")

    def run(self) -> dict[str, Any]:
        """Request cancellation for every named task and report each outcome."""
        # Cancelling everything is deliberately not offered: an omitted
        # task_ids would silently stop unrelated work, so the ids are required.
        if _is_blank(self._task_ids):
            return invalid_request(
                "task_ids", self._task_ids, "must name at least one task id"
            )
        task_ids, error = _resolve_task_id_list(self._task_ids, "task_ids")
        if error:
            return error

        registry = _get_registry()
        # Every id is resolved before the first signal, so an ambiguous alias
        # cannot leave half the list cancelled.
        task_ids, error = _resolve_task_id_aliases(registry, task_ids)
        if error:
            return error
        cancel_process = _resolve_cancel_helper()
        results = []
        for task_id in task_ids:
            record = registry.get(task_id)
            if record is None:
                results.append({"task_id": task_id, "state": "unknown", "outcome": "unknown"})
                continue
            if record.get("state") in TERMINAL_STATES:
                # A finished task is left untouched. Reporting the real state
                # keeps a repeated cancel idempotent instead of rewriting it.
                results.append({
                    "task_id": task_id,
                    "state": record.get("state"),
                    "outcome": "already_finished",
                })
                continue

            if record.get("state") == STATE_QUEUED:
                # No process exists yet, so there is nothing to signal. The
                # transition is atomic, so a worker that claims the task at the
                # same moment wins instead and this reports the real outcome.
                cancelled = registry.cancel_queued(
                    task_id, "cancelled before the member was launched"
                )
                if cancelled is not None:
                    _deliver_cancelled(task_id, cancelled)
                    results.append({
                        "task_id": task_id,
                        "state": cancelled["state"],
                        "outcome": "not_running",
                    })
                    continue
                # The worker claimed it first, so fall through to the signal path.
                record = registry.get(task_id) or record

            # The flag is set before the signal, so the worker can classify the
            # exit as a cancel rather than a failure.
            registry.request_cancel(task_id)
            # One unreachable process must not abort the remaining tasks, so a
            # failure is reported for this id and the loop continues.
            try:
                outcome = cancel_process(task_id)
            except Exception as exc:
                logger.error("cancel failed for task_id=%s: %s", task_id, exc, exc_info=True)
                outcome = "error"
            current = registry.get(task_id) or record
            results.append({
                "task_id": task_id,
                "state": current.get("state"),
                "outcome": outcome,
            })

        logger.info("async task pool cancelled %s task(s)", len(results))
        return {
            "status": "ok",
            "count": len(results),
            "tasks": results,
            "note": "a cancelled task reports state=cancelled after its worker observes the stop",
        }


class TaskBtwOperator:
    """Leave a message for a task whose member is still running."""

    ALLOWED_KEYS = frozenset({"task_id", "message"})

    def __init__(self, **kwargs: Any):
        self._task_id = kwargs.get("task_id")
        self._message = kwargs.get("message")

    def run(self) -> dict[str, Any]:
        """Deliver one message to the running member over its control channel."""
        registry = _get_registry()
        task_id, error = _resolve_task_id_alias(registry, self._task_id)
        if error:
            return error

        message, error = resolve_str_param(self._message, "message")
        if error:
            return error
        if not message.strip():
            return invalid_request("message", self._message, "must be a non-empty string")
        # A btw is injected into the member's context, so an unbounded message
        # would consume the member's budget and could crowd out its own work.
        # Rejecting is explicit; truncating would silently drop the tail of a
        # message the caller believed was delivered whole.
        if len(message) > BTW_MAX_CHARS:
            return invalid_request(
                "message",
                f"<{len(message)} chars>",
                f"must be at most {BTW_MAX_CHARS} characters",
            )

        record = registry.get(task_id)
        if record is None:
            return {
                "status": "unknown",
                "task_id": task_id,
                "note": "the id was never submitted or has been evicted",
            }

        state = record.get("state")
        # Only a running task can receive a message. A queued task has no member
        # process yet, so no control channel exists to reach, and a terminal task
        # has already delivered its result. Both are refused rather than queued
        # for later, because a message sent now would either be lost or arrive
        # after the member stopped listening.
        if state != STATE_RUNNING:
            return {
                "status": "not_running",
                "task_id": task_id,
                "state": state,
                "note": (
                    "a btw message is only accepted while the task is running; "
                    "this task has not started yet"
                    if state == STATE_QUEUED
                    else "a btw message is only accepted while the task is running; "
                    "this task has already finished"
                ),
            }

        # The registry state is not proof of liveness: a member that exited on
        # its own leaves the record running until its worker observes the exit.
        # A message sent to a socket nobody serves would report success for a
        # lost message, so the socket must exist before anything is sent.
        socket_path = _resolve_member_socket_path()(task_id)
        if not socket_path:
            return {
                "status": "not_running",
                "task_id": task_id,
                "state": state,
                "note": (
                    "the member has not published a control channel yet, so the "
                    "message would not be read"
                ),
            }

        # The message is delivered through the member's control channel, which
        # invokes the registered /ctx.btw instruction inside the member process.
        # That instruction appends the text to the member's live ReAct context,
        # so the member sees it on its next turn without waiting for a file to
        # be polled. The call is synchronous and acknowledged, so a returned ok
        # means the message really entered the member's context.
        try:
            delivery = _resolve_control_sender()(
                socket_path,
                "call_instruction",
                {"instruction": "ctx.btw", "args": [message]},
            )
        except Exception as exc:
            return _classify_btw_delivery_failure(task_id, state, socket_path, exc)

        result = delivery.response.get("result")
        # The handler reports ok whenever the instruction ran, but /ctx.btw
        # itself returns a plain string and answers "no active agent, cannot add
        # Agent2LLM message" when the member has no live agent. That is a lost
        # message, so it must not be reported as delivered. The success path
        # always answers with the "added ..." confirmation, so anything else is
        # treated as a refusal rather than trusted as delivery.
        if not isinstance(result, str) or not result.startswith(BTW_CONFIRMATION_PREFIX):
            logger.error(
                "btw not applied by the member: task_id=%s socket=%s result=%r",
                task_id, socket_path, result,
            )
            return {
                "status": "failed",
                "task_id": task_id,
                "reason": f"the member did not add the message to its context: {result}",
            }

        logger.info(
            "btw delivered: task_id=%s chars=%s socket=%s",
            task_id, len(message), socket_path,
        )
        return {
            "status": "ok",
            "task_id": task_id,
            "note": "the message was added to the member's live context",
            "member_response": result,
        }


def _classify_btw_delivery_failure(task_id: str, state: str, socket_path: str, exc: Exception) -> dict[str, Any]:
    """Map one control-channel failure to a btw outcome.

    A rejected request means the member answered and refused, which is a real
    failure. A missing endpoint means the member stopped serving, which is the
    same condition as a task that is no longer running. A timeout is reported as
    uncertain rather than failed, because the request may have been delivered
    before the deadline expired.
    """
    error_code = getattr(exc, "error_code", "")
    response = getattr(exc, "response", None) or {}
    logger.error(
        "btw delivery failed: task_id=%s socket=%s error_code=%s error=%s",
        task_id, socket_path, error_code or "<none>", exc,
    )

    if error_code == "endpoint_missing":
        return {
            "status": "not_running",
            "task_id": task_id,
            "state": state,
            "note": "the member control channel is gone, so the member has already exited",
        }
    if error_code == "control_rejected":
        return {
            "status": "failed",
            "task_id": task_id,
            "reason": response.get("error") or "the member rejected the message",
        }
    if error_code == "timeout":
        return {
            "status": "failed",
            "task_id": task_id,
            "reason": "the member did not acknowledge the message in time, so delivery is uncertain",
        }
    return {
        "status": "failed",
        "task_id": task_id,
        "reason": f"the message could not be delivered over the control channel: {exc}",
    }


OPERATORS = {
    "submit": TaskSubmitOperator,
    "wait": TaskWaitOperator,
    "status": TaskStatusOperator,
    "detail": TaskDetailOperator,
    "cancel": TaskCancelOperator,
    "btw": TaskBtwOperator,
    "list_members": TaskListMembersOperator,
}


def operate_task_pool(action: str, **kwargs: Any) -> dict[str, Any]:
    """Dispatch one action to its operator."""
    # The public tool entry in ai_team_tool delegates here so the dispatch rule
    # has exactly one implementation. Keeping it in this module also lets a test
    # load the operators in isolation without importing the whole tool module and
    # its member-agent machinery.
    operator_cls = OPERATORS.get(action)
    if not operator_cls:
        return invalid_request(
            "action", action, f"must be one of {', '.join(sorted(OPERATORS))}"
        )

    unexpected = sorted(set(kwargs) - operator_cls.ALLOWED_KEYS)
    if unexpected:
        return invalid_request(
            unexpected[0],
            kwargs[unexpected[0]],
            f"is not accepted by action={action}; accepted keys: "
            f"{sorted(operator_cls.ALLOWED_KEYS) or 'none'}",
        )

    return operator_cls(**kwargs).run()
