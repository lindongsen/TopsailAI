'''
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-11-29
Purpose: Process-scoped task registry for the async AI-team task pool.

The registry is the single source of task detail. It exists because the
original task content is destroyed once a task finishes: ``_execute_agent``
writes it through ``file_tool.ctxm_temp_file``, which deletes the file when the
``with`` block exits, and the Agent2LLM inject file is consumed and truncated by
the agent loop. Without this registry both the original task and its result
would be unrecoverable after the first read.
'''

import copy
import threading
import time
from typing import Any

from topsailai.logger import logger


SCHEMA_VERSION = 1

STATE_QUEUED = "queued"
STATE_RUNNING = "running"
STATE_SUCCEEDED = "succeeded"
STATE_FAILED = "failed"
STATE_TIMED_OUT = "timed_out"
STATE_CANCELLED = "cancelled"
STATE_DELIVERY_FAILED = "delivery_failed"
STATE_UNKNOWN = "unknown"

TERMINAL_STATES = frozenset({
    STATE_SUCCEEDED,
    STATE_FAILED,
    STATE_TIMED_OUT,
    STATE_CANCELLED,
    STATE_DELIVERY_FAILED,
})

DEFAULT_MAX_RECORDS = 17
STATUS_PREVIEW_CHARS = 200


def short_id_from_task_id(task_id: str) -> str | None:
    """Return the trailing counter of a pool task id, or None when it has none.

    A pool id is ``{session}.{pid}.{YYYYMMDDHHMMSS}-{counter}``. The counter is
    monotonic inside one process, so it is the short id a caller can pass back
    instead of the whole string. The derivation reads the last dot segment and
    then the last hyphen segment, so a session id that itself contains a dot
    cannot shift the answer. An id without a numeric tail, such as a hand-made
    test id, has no short id rather than a misleading one.
    """
    tail = task_id.rsplit(".", 1)[-1]
    if "-" not in tail:
        return None
    candidate = tail.rsplit("-", 1)[-1]
    return candidate if candidate.isdigit() else None


class TaskRegistry:
    """Bounded, thread-safe, process-scoped store of task records.

    The record is a plain dict with a documented core schema rather than a
    closed dataclass, so a future field never breaks an existing reader. Every
    read returns a deep copy, so a caller can neither observe a half-updated
    record nor mutate registry state by accident.
    """

    def __init__(self, max_records: int = DEFAULT_MAX_RECORDS):
        self._lock = threading.Lock()
        self._records: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._max_records = max(1, int(max_records))
        self._delivery_failure = threading.Event()

    def create(
        self,
        task_id: str,
        member_id: str,
        member_name: str,
        task: str,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Insert one queued record and return a copy of it."""
        record = {
            "schema_version": SCHEMA_VERSION,
            "task_id": task_id,
            "short_id": short_id_from_task_id(task_id),
            "member_id": member_id,
            "member_name": member_name,
            "task": task,
            "state": STATE_QUEUED,
            "result": None,
            "error": None,
            "submitted_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "elapsed_seconds": None,
            "exit_code": None,
            "timeout_seconds": timeout_seconds,
            "cancel_requested": False,
            "extra": {},
        }
        with self._lock:
            self._records[task_id] = record
            self._order.append(task_id)
            self._evict_locked()
        return copy.deepcopy(record)

    def update(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        """Merge fields into one record and return a copy, or None if absent."""
        with self._lock:
            record = self._records.get(task_id)
            if record is None:
                return None
            record.update(fields)
            return copy.deepcopy(record)

    def mark_running(self, task_id: str) -> dict[str, Any] | None:
        """Record that a worker picked the task up.

        Returns None when the record is already terminal, so a worker that
        dequeues a task cancelled while it was queued cannot resurrect it.
        """
        with self._lock:
            record = self._records.get(task_id)
            if record is None or record.get("state") in TERMINAL_STATES:
                return None
            record.update(state=STATE_RUNNING, started_at=time.time())
            return copy.deepcopy(record)

    def finish(
        self,
        task_id: str,
        state: str,
        result: str | None = None,
        error: str | None = None,
        elapsed_seconds: float | None = None,
        exit_code: int | None = None,
    ) -> dict[str, Any] | None:
        """Record a terminal state for one task."""
        return self.update(
            task_id,
            state=state,
            result=result,
            error=error,
            elapsed_seconds=elapsed_seconds,
            exit_code=exit_code,
            finished_at=time.time(),
        )

    def mark_delivery_failed(self, task_id: str, error: str) -> dict[str, Any] | None:
        """Record that the completion message could not be delivered."""
        return self.update(task_id, state=STATE_DELIVERY_FAILED, error=error)

    def request_cancel(self, task_id: str) -> dict[str, Any] | None:
        """Mark one task as cancel-requested and return a copy of the record.

        The flag is set before the process group is signalled, so a worker that
        observes the kill can tell an operator cancel from a genuine failure.
        A terminal record is returned unchanged, which makes a repeated cancel
        idempotent instead of rewriting a finished outcome.
        """
        with self._lock:
            record = self._records.get(task_id)
            if record is None:
                return None
            if record.get("state") not in TERMINAL_STATES:
                record["cancel_requested"] = True
            return copy.deepcopy(record)

    def cancel_requested(self, task_id: str) -> bool:
        """Report whether an operator asked to cancel one task."""
        with self._lock:
            record = self._records.get(task_id)
            return bool(record and record.get("cancel_requested"))

    def cancel_queued(self, task_id: str, error: str | None = None) -> dict[str, Any] | None:
        """Cancel one task only while it is still queued.

        Returns the updated record when the transition happened, or None when the
        record is absent, already running, or already terminal. The check and the
        write share one lock, so a worker claiming the task and an operator
        cancelling it cannot both succeed; exactly one of them wins.
        """
        with self._lock:
            record = self._records.get(task_id)
            if record is None or record.get("state") != STATE_QUEUED:
                return None
            record.update(
                state=STATE_CANCELLED,
                error=error,
                cancel_requested=True,
                finished_at=time.time(),
            )
            return copy.deepcopy(record)

    def mark_cancelled(self, task_id: str, error: str | None = None) -> dict[str, Any] | None:
        """Record the terminal cancelled state for one task."""
        return self.update(
            task_id,
            state=STATE_CANCELLED,
            error=error,
            finished_at=time.time(),
        )

    def get(self, task_id: str) -> dict[str, Any] | None:
        """Return a copy of one record, or None when the id is unknown."""
        with self._lock:
            record = self._records.get(task_id)
            return copy.deepcopy(record) if record is not None else None

    def find_by_short_id(self, short_id: str) -> list[str]:
        """Return every retained task id whose short id equals ``short_id``.

        The answer is a list, not one id, because the caller must be able to
        tell "no match" from "more than one match". A short id is only unique
        while one counter sequence owns the registry: the counter is a
        module-level variable in the pool module while the records live here, so
        two module objects of the pool module that share this registry each
        count from 1 and can mint the same short id. Returning every match lets
        the caller refuse an ambiguous alias instead of signalling a process
        group that belongs to someone else.
        """
        with self._lock:
            return [
                task_id
                for task_id in self._order
                if (self._records.get(task_id) or {}).get("short_id") == short_id
            ]

    def status_view(self, task_id: str) -> dict[str, Any]:
        """Return the cheap status projection used by the ``status`` action.

        The projection deliberately omits the original task and the full result
        so polling many ids stays cheap. Only a short preview is included.
        """
        record = self.get(task_id)
        if record is None:
            return {"task_id": task_id, "state": STATE_UNKNOWN}
        result = record.get("result")
        preview = None
        if isinstance(result, str) and result:
            preview = result[:STATUS_PREVIEW_CHARS]
            if len(result) > STATUS_PREVIEW_CHARS:
                preview += "..."
        return {
            "task_id": task_id,
            "short_id": record.get("short_id"),
            "state": record.get("state"),
            "member_name": record.get("member_name"),
            "result_preview": preview,
            "error": record.get("error"),
            "elapsed_seconds": record.get("elapsed_seconds"),
        }

    def all_task_ids(self) -> list[str]:
        """Return every retained task id in submission order."""
        # Submission order is the only order the registry guarantees, so a
        # caller that lists everything sees the newest task last.
        with self._lock:
            return list(self._order)

    def signal_delivery_failure(self) -> None:
        """Wake any blocked wait because a completion message was lost."""
        self._delivery_failure.set()

    def delivery_failure_pending(self) -> bool:
        """Report whether an undelivered completion message is pending."""
        return self._delivery_failure.is_set()

    def clear_delivery_failure(self) -> None:
        """Consume the delivery-failure signal after a wait observed it."""
        self._delivery_failure.clear()

    def clear(self) -> None:
        """Drop every record and pending signal.

        This is a lifecycle operation, not a test-only branch: the registry is
        process-scoped, so a caller that wants a clean slate must be able to
        obtain one without restarting the process.
        """
        with self._lock:
            self._records.clear()
            self._order.clear()
        self._delivery_failure.clear()

    def _evict_locked(self) -> None:
        """Evict the oldest terminal records until the cap is satisfied.

        A ``queued`` or ``running`` record is never evicted, because losing it
        would make a live task unqueryable. When every record is still live the
        registry allows a temporary overflow and logs it, which is the safer
        failure: exceeding a soft cap is recoverable, losing a live task is not.
        """
        while len(self._records) > self._max_records:
            victim = None
            for task_id in self._order:
                record = self._records.get(task_id)
                if record is not None and record.get("state") in TERMINAL_STATES:
                    victim = task_id
                    break
            if victim is None:
                logger.warning(
                    "task registry reached its cap [%s] with no terminal record to evict; "
                    "keeping live tasks and allowing temporary overflow",
                    self._max_records,
                )
                return
            self._records.pop(victim, None)
            self._order.remove(victim)
            logger.info("task registry evicted terminal record [%s]", victim)


_REGISTRY: TaskRegistry | None = None
_REGISTRY_LOCK = threading.Lock()


def get_registry(max_records: int | None = None) -> TaskRegistry:
    """Return the process-scoped registry, creating it on first use.

    The cap is supplied by the caller rather than read here, so configuration
    stays at the tool boundary and the registry itself remains pure.
    """
    global _REGISTRY
    with _REGISTRY_LOCK:
        if _REGISTRY is None:
            _REGISTRY = TaskRegistry(
                max_records if max_records is not None else DEFAULT_MAX_RECORDS
            )
        return _REGISTRY


def reset_registry() -> None:
    """Discard the process-scoped registry so the next call rebuilds it.

    Used when the configured cap changes and by tests that need isolation.
    """
    global _REGISTRY
    with _REGISTRY_LOCK:
        if _REGISTRY is not None:
            _REGISTRY.clear()
        _REGISTRY = None
