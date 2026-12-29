"""Tests for the async AI-team task pool and its registry."""

import importlib.util
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from topsailai.cli.cli_topsailai.runtime_control import ControlDeliveryError
from topsailai.utils import env_tool


PROJECT_ROOT = Path(__file__).parents[1]
SRC_ROOT = PROJECT_ROOT / "plugin_ai_team"
UTILS_ROOT = SRC_ROOT / "ai_team_utils"
POOL_PATH = UTILS_ROOT / "ai_team_task_pool_ops.py"
REGISTRY_PATH = UTILS_ROOT / "ai_team_task_registry.py"


def _load(name: str, path: Path):
    """Load one plugin module under a unique name."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def registry():
    """Provide an isolated registry module."""
    return _load("ai_team_task_registry_under_test", REGISTRY_PATH)


@pytest.fixture()
def pool(registry, monkeypatch):
    """Provide a pool module wired to an isolated registry and inject file."""
    module = _load("ai_team_task_pool_under_test", POOL_PATH)
    module.get_registry = registry.get_registry
    module.reset_registry = registry.reset_registry
    registry.reset_registry()
    yield module
    registry.reset_registry()


@pytest.fixture()
def inject_file(tmp_path, pool):
    """Point the pool at a private inject file."""
    path = tmp_path / "inject.jsonl"
    pool._resolve_inject_path = lambda: str(path)
    return path


def _success(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
    """Return a successful execution fixture."""
    del task, timeout_seconds, task_id
    return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
        member_id, member_id, "succeeded", f"answer-{member_id}", None, 0.01, 0
    )


def _stub_member(pool, monkeypatch, result_factory=None):
    """Replace member resolution and execution with deterministic doubles.

    The operators resolve these helpers lazily from ``ai_team_tool``, so the
    doubles are installed on the resolver functions rather than on module
    attributes that no longer exist.
    """
    monkeypatch.setattr(
        pool, "_resolve_member_helpers",
        lambda: (lambda member_id: f"/team/{member_id}.member", lambda member_id: Path(member_id).stem),
    )
    monkeypatch.setattr(pool, "_resolve_executor", lambda: result_factory or _success)


def _wait_for(predicate, timeout=5.0):
    """Poll a predicate until it is true or the timeout elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_unknown_action_is_rejected_without_work(pool):
    """An unsupported action returns invalid_request and performs nothing."""
    response = pool.operate_task_pool("delete")

    assert response["status"] == "invalid_request"
    assert "action" in response["reason"]


@pytest.mark.parametrize(
    ("action", "kwargs"),
    [
        ("submit", {"task_id": "abc"}),
        ("wait", {"task_id": "abc"}),
        ("status", {"task_id": "abc"}),
        ("detail", {"requests": []}),
    ],
)
def test_parameter_from_another_action_is_rejected(pool, action, kwargs):
    """A key belonging to a different action is rejected, not silently ignored."""
    response = pool.operate_task_pool(action, **kwargs)

    assert response["status"] == "invalid_request"
    assert "not accepted by action" in response["reason"]


def test_submit_returns_ids_without_blocking(pool, monkeypatch, inject_file):
    """Submit queues two tasks and returns their ids immediately."""
    _stub_member(pool, monkeypatch)

    started = time.monotonic()
    response = pool.operate_task_pool(
        "submit",
        requests=[{"member_id": "one", "task": "work one"}, {"member_id": "two", "task": "work two"}],
    )
    elapsed = time.monotonic() - started

    assert response["status"] == "submitted"
    assert response["count"] == 2
    assert len({task["task_id"] for task in response["tasks"]}) == 2
    assert all(task["state"] == "queued" for task in response["tasks"])
    assert elapsed < 1.0


def test_submit_accepts_json_string_requests(pool, monkeypatch, inject_file):
    """A JSON-array string is accepted because LLM output is string-first."""
    _stub_member(pool, monkeypatch)

    response = pool.operate_task_pool(
        "submit", requests=json.dumps([{"member_id": "one", "task": "work"}])
    )

    assert response["status"] == "submitted"
    assert response["count"] == 1


@pytest.mark.parametrize(
    "requests",
    [
        [],
        "not json",
        [{"member_id": "", "task": "work"}],
        [{"member_id": "one", "task": ""}],
        ["not-an-object"],
    ],
)
def test_submit_rejects_invalid_requests(pool, monkeypatch, inject_file, requests):
    """Malformed batches are rejected before any task is queued."""
    _stub_member(pool, monkeypatch)

    response = pool.operate_task_pool("submit", requests=requests)

    assert response["status"] == "invalid_request"


def test_submit_rejects_unknown_member(pool, monkeypatch, inject_file):
    """An unresolvable member id is rejected instead of queued."""
    def reject(member_id):
        raise Exception(f"invalid member_id: [{member_id}]")

    monkeypatch.setattr(pool, "_resolve_member_helpers", lambda: (reject, lambda member_id: member_id))

    response = pool.operate_task_pool("submit", requests=[{"member_id": "ghost", "task": "work"}])

    assert response["status"] == "invalid_request"


def test_task_ids_are_unique_within_one_second(pool):
    """Ids never collide even when generated back to back."""
    ids = [pool._generate_task_id() for _ in range(200)]

    assert len(set(ids)) == 200


def test_task_id_keeps_the_core_format(pool):
    """The pool id keeps the {session}.{pid}.{timestamp} shape the core produces."""
    task_id = pool._generate_task_id()
    session_id = env_tool.get_session_id() or "topsailai"
    segments = task_id.split(".")

    assert task_id.startswith(f"{session_id}.{os.getpid()}.")
    # The core format is three segments; the pool adds the timestamp and counter
    # as one hyphenated segment so the id stays sortable and unambiguous.
    assert len(segments) == 3
    stamp, counter = segments[2].split("-")
    # The timestamp must be the compact numeric spelling, not an ISO form and not
    # a private microsecond counter. Without this the segment check above also
    # passes for either of those, which are the formats this change removed.
    assert len(stamp) == 14 and stamp.isdigit()
    assert counter.isdigit()


def test_task_id_token_strips_only_the_manager_prefix(pool):
    """A member receives the token, so its own id keeps one prefix, not two."""
    task_id = pool._generate_task_id()
    token = pool._task_id_token(task_id)

    assert token == task_id.split(".", 2)[2]
    assert not token.startswith(f"{env_tool.get_session_id() or 'topsailai'}.")


def test_member_task_id_has_a_single_prefix(pool):
    """The member's own id equals the pool id with the pid segment replaced."""
    from topsailai.workspace.task.task_tool import generate_task_id

    task_id = pool._generate_task_id()
    token = pool._task_id_token(task_id)
    member_id = generate_task_id(token)

    assert member_id.count(env_tool.get_session_id() or "topsailai") == 1
    assert member_id.endswith(token)


def test_executor_receives_the_token_not_the_full_pool_id(pool, monkeypatch, inject_file):
    """The member is handed the token, which is what keeps its id single-prefixed."""
    received = []

    def execute(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        received.append(task_id)
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, "succeeded", "done", None, 0.01, 0
        )

    _stub_member(pool, monkeypatch, execute)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    assert received == [pool._task_id_token(task_id)]
    # Passing the full pool id here is the defect this guards: the member would
    # prepend its own pid and the artifact filename would carry two prefixes.
    assert received[0] != task_id


def test_submit_raises_a_short_batch_timeout_to_the_shared_floor(pool, monkeypatch, inject_file):
    """A positive batch default below one day is raised, matching call_agent.

    A member agent routinely needs longer than a few minutes, so a short bound
    would stop a healthy run and report a timeout the operator never intended.
    Zero stays unbounded and a value above the floor is used as given.
    """
    received = []

    def execute(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        received.append(timeout_seconds)
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, "succeeded", "done", None, 0.01, 0
        )

    _stub_member(pool, monkeypatch, execute)
    submitted = pool.operate_task_pool(
        "submit",
        requests=[
            {"member_id": "one", "task": "short"},
            {"member_id": "two", "task": "unbounded", "timeout_seconds": 0},
            {"member_id": "three", "task": "long", "timeout_seconds": 200000},
        ],
        timeout_seconds=30,
    )
    task_ids = [task["task_id"] for task in submitted["tasks"]]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(
        lambda: all(pool._get_registry().get(i)["state"] == "succeeded" for i in task_ids)
    )

    assert sorted(received) == [0, 86400, 200000]


def test_submit_raises_a_short_per_request_timeout_to_the_shared_floor(pool, monkeypatch, inject_file):
    """A per-request override is raised too, so the floor cannot be bypassed."""
    received = []

    def execute(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        received.append(timeout_seconds)
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, "succeeded", "done", None, 0.01, 0
        )

    _stub_member(pool, monkeypatch, execute)
    submitted = pool.operate_task_pool(
        "submit",
        requests=[{"member_id": "one", "task": "work", "timeout_seconds": 60}],
        timeout_seconds=0,
    )
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    assert received == [86400]


def test_wait_returns_when_a_task_completes(pool, monkeypatch, inject_file):
    """The wait breaks once a completion message reaches the inject file."""
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]

    response = pool.operate_task_pool("wait", timeout_seconds=5)

    assert response["status"] == "woke"
    assert response["reason"] == "message"
    assert _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")


def test_wait_returns_when_an_external_message_arrives(pool, inject_file):
    """A message written by another producer also breaks the wait."""
    def write_later():
        time.sleep(0.05)
        inject_file.write_text('{"role": "user", "content": "hi"}\n', encoding="utf-8")

    threading.Thread(target=write_later, daemon=True).start()

    response = pool.operate_task_pool("wait", timeout_seconds=5)

    assert response["status"] == "woke"
    assert response["reason"] == "message"


def test_wait_does_not_consume_the_message(pool, inject_file):
    """The wait observes the file and leaves the payload for the loop."""
    payload = '{"role": "user", "content": "keep me"}\n'
    inject_file.write_text(payload, encoding="utf-8")

    pool.operate_task_pool("wait", timeout_seconds=5)

    assert inject_file.read_text(encoding="utf-8") == payload


def test_wait_does_not_break_on_a_truncated_empty_file(pool, inject_file):
    """An existing but empty file is not a wake signal.

    The consumer truncates rather than deletes, so existence alone would make
    the wait break immediately and forever.
    """
    inject_file.write_text("", encoding="utf-8")

    response = pool.operate_task_pool("wait", timeout_seconds=0.3)

    assert response["reason"] == "deadline"


def test_wait_does_not_wake_on_a_settled_task(pool, monkeypatch, inject_file):
    """A finished task is not a wake source; only the inject file is.

    The completion message is the signal, and it travels through the inject
    file. Reading the registry instead would wake the caller on a state the
    model has not been told about yet, and would also go deaf to a human
    /ctx.btw that arrives while the named task is still running.
    """
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    assert _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    # The registry reaches its terminal state before the completion message is
    # written, so truncating now would race the delivery and leave content in
    # the file. Wait for the delivery to land, then truncate, so the file is
    # genuinely empty while the registry already reports success.
    assert _wait_for(lambda: inject_file.exists() and inject_file.stat().st_size > 0)
    inject_file.write_text("", encoding="utf-8")

    response = pool.operate_task_pool("wait", task_ids=[task_id], timeout_seconds=0.3)

    assert response["status"] == "woke"
    assert response["reason"] == "deadline"


def test_wait_with_task_ids_still_wakes_on_a_message(pool, monkeypatch, inject_file):
    """task_ids must not narrow the message wake, or a human btw would be lost."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    assert started.wait(5)

    def write_later():
        time.sleep(0.05)
        inject_file.write_text('{"role": "user", "content": "hi"}\n', encoding="utf-8")

    threading.Thread(target=write_later, daemon=True).start()

    # The named task is still running, so the completion wake cannot fire; only
    # the message can. This is the case a human btw produces.
    response = pool.operate_task_pool("wait", task_ids=[task_id], timeout_seconds=5)

    assert response["status"] == "woke"
    assert response["reason"] == "message"
    release.set()


def test_wait_ignores_task_ids_and_keeps_the_message_wake(pool, inject_file):
    """task_ids is tolerated but never consulted, so it cannot change the wake.

    A caller naturally passes the ids it just submitted. Rejecting them would
    fail a reasonable call, and honouring them would add a second wake source
    beside the inject file, which is the one transport a task result and an
    operator /ctx.btw share.
    """
    inject_file.write_text("", encoding="utf-8")

    response = pool.operate_task_pool(
        "wait", task_ids=["evicted-id", "  "], timeout_seconds=0.3
    )

    assert response["status"] == "woke"
    assert response["reason"] == "deadline"
    assert "task_ids" not in response


def test_wait_accepts_task_ids_as_a_json_array_string(pool, inject_file):
    """A JSON array string is tolerated, matching the status and cancel actions."""
    inject_file.write_text("", encoding="utf-8")

    response = pool.operate_task_pool("wait", task_ids='["evicted-id"]', timeout_seconds=0.3)

    assert response["status"] == "woke"
    assert response["reason"] == "deadline"


def test_wait_raises_hard_interrupt(pool, monkeypatch, inject_file):
    """The wait checks the interrupt flag itself because a tool never returns to the loop top."""
    class Agent:
        """Agent double whose interrupt check always fires."""

        def _check_hard_interrupt(self):
            raise RuntimeError("HardInterruptError")

    monkeypatch.setattr(pool, "get_agent_object", lambda: Agent())

    with pytest.raises(RuntimeError, match="HardInterruptError"):
        pool.operate_task_pool("wait", timeout_seconds=5)


def test_wait_tolerates_absent_agent_object(pool, monkeypatch, inject_file):
    """No agent object means no control channel, so the wait keeps polling."""
    monkeypatch.setattr(pool, "get_agent_object", lambda: None)

    response = pool.operate_task_pool("wait", timeout_seconds=0.2)

    assert response["reason"] == "deadline"


def test_wait_breaks_on_delivery_failure(pool, monkeypatch, inject_file):
    """A lost completion message breaks the wait instead of hanging forever."""
    _stub_member(pool, monkeypatch)
    monkeypatch.setattr(pool, "_deliver_result", lambda *args, **kwargs: False)

    pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    response = pool.operate_task_pool("wait", timeout_seconds=5)

    assert response["status"] == "woke"
    assert response["reason"] == "delivery_failed"


def test_delivery_failure_marks_the_record(pool, monkeypatch, inject_file):
    """An undeliverable result is recorded so detail can still recover it."""
    _stub_member(pool, monkeypatch)
    monkeypatch.setattr(pool, "_deliver_result", lambda *args, **kwargs: False)

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)

    record = pool._get_registry().get(task_id)
    assert record["state"] == "delivery_failed"
    assert record["result"] == "answer-/team/one.member"


def test_completion_message_carries_the_task_id(pool, monkeypatch, inject_file):
    """Each completion payload is unique, so the duplicate-digest guard cannot drop it."""
    _stub_member(pool, monkeypatch)

    submitted = pool.operate_task_pool(
        "submit",
        requests=[{"member_id": "one", "task": "same"}, {"member_id": "one", "task": "same"}],
    )
    expected = {task["task_id"] for task in submitted["tasks"]}
    pool.operate_task_pool("wait", timeout_seconds=5)

    def both_delivered():
        if not inject_file.exists():
            return False
        lines = [
            json.loads(line)
            for line in inject_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        payloads = [line["content"] for line in lines if isinstance(line.get("content"), dict)]
        return {payload["task_id"] for payload in payloads} >= expected

    # The wait breaks on the first message, so the second delivery is still in
    # flight when it returns. Poll for both ids instead of assuming one read
    # observes the whole batch.
    assert _wait_for(both_delivered)

    lines = [json.loads(line) for line in inject_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    payloads = [line["content"] for line in lines if isinstance(line.get("content"), dict)]
    delivered = {payload["task_id"] for payload in payloads}

    assert delivered == expected


def test_status_reports_unknown_for_unsubmitted_id(pool):
    """An id that was never submitted is a normal answer, not an error."""
    response = pool.operate_task_pool("status", task_ids=["never-submitted"])

    assert response["status"] == "ok"
    assert response["tasks"][0]["state"] == "unknown"


def test_status_accepts_a_single_id_string(pool):
    """A bare id string is accepted as a one-element list."""
    response = pool.operate_task_pool("status", task_ids="never-submitted")

    assert response["count"] == 1


def test_status_lists_every_retained_task_when_task_ids_is_omitted(pool, monkeypatch, inject_file):
    """Omitting task_ids lists every retained task instead of failing."""
    _stub_member(pool, monkeypatch)
    first = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "first"}])
    second = pool.operate_task_pool("submit", requests=[{"member_id": "two", "task": "second"}])
    expected = [first["tasks"][0]["task_id"], second["tasks"][0]["task_id"]]
    _wait_for(lambda: all(pool._get_registry().get(i)["state"] == "succeeded" for i in expected))

    response = pool.operate_task_pool("status")

    assert response["status"] == "ok"
    assert [task["task_id"] for task in response["tasks"]] == expected
    assert response["count"] == 2


@pytest.mark.parametrize("blank", [None, "", "   ", []])
def test_status_treats_every_blank_spelling_as_list_all(pool, monkeypatch, inject_file, blank):
    """None, empty string, whitespace, and empty list all mean list everything."""
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "only"}])
    task_id = submitted["tasks"][0]["task_id"]
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    response = pool.operate_task_pool("status", task_ids=blank)

    assert response["count"] == 1
    assert response["tasks"][0]["task_id"] == task_id


def test_status_list_all_returns_empty_when_nothing_was_submitted(pool):
    """An empty registry lists zero tasks rather than reporting an error."""
    response = pool.operate_task_pool("status")

    assert response["status"] == "ok"
    assert response["count"] == 0
    assert response["tasks"] == []


def test_status_explicit_unknown_id_still_reports_unknown(pool):
    """An explicit id keeps the unknown path, so list-all does not mask a typo."""
    response = pool.operate_task_pool("status", task_ids=["never-submitted"])

    assert response["count"] == 1
    assert response["tasks"][0]["state"] == "unknown"


def _seed_status_store(pool, registry, states):
    """Install a registry holding one record per state, in the given order."""
    store = registry.TaskRegistry(max_records=len(states) + 5)
    for index, state in enumerate(states):
        task_id = f"task-{index}"
        store.create(task_id, "one", "one", "payload")
        if state == "running":
            store.mark_running(task_id)
        elif state != "queued":
            store.finish(task_id, state, result="done")
    pool._get_registry = lambda: store
    return store


def test_status_defaults_to_offset_zero_and_limit_twenty(pool, registry):
    """An omitted page defaults to offset 0 and limit 20, and says more exist."""
    _seed_status_store(pool, registry, ["succeeded"] * 25)

    response = pool.operate_task_pool("status")

    assert response["status"] == "ok"
    assert response["offset"] == 0
    assert response["limit"] == 20
    assert response["count"] == 20
    assert response["total"] == 25
    assert response["has_more"] is True
    assert "20 of 25" in response["note"]
    assert "5 more exist" in response["note"]


def test_status_offset_and_limit_slice_the_listing(pool, registry):
    """offset skips records and limit bounds the page, with has_more on the tail."""
    _seed_status_store(pool, registry, ["succeeded"] * 25)

    response = pool.operate_task_pool("status", offset=20, limit=20)

    assert response["count"] == 5
    assert response["total"] == 25
    assert response["offset"] == 20
    assert response["has_more"] is False
    assert [task["task_id"] for task in response["tasks"]] == [
        f"task-{index}" for index in range(20, 25)
    ]


def test_status_limit_zero_lists_every_match(pool, registry):
    """limit=0 is the explicit way to ask for every matching record."""
    _seed_status_store(pool, registry, ["succeeded"] * 25)

    response = pool.operate_task_pool("status", limit=0)

    assert response["count"] == 25
    assert response["total"] == 25
    assert response["limit"] == 0
    assert response["has_more"] is False


def test_status_state_filter_keeps_only_that_state(pool, registry):
    """state narrows the listing to one state and reports the filtered total."""
    _seed_status_store(pool, registry, ["succeeded", "running", "failed", "running"])

    response = pool.operate_task_pool("status", state="running")

    assert response["count"] == 2
    assert response["total"] == 2
    assert [task["state"] for task in response["tasks"]] == ["running", "running"]
    assert "filtered to state=running" in response["note"]


def test_status_state_filter_with_no_match_is_empty(pool, registry):
    """A state that matches nothing returns an empty page, not an error."""
    _seed_status_store(pool, registry, ["succeeded", "failed"])

    response = pool.operate_task_pool("status", state="running")

    assert response["status"] == "ok"
    assert response["count"] == 0
    assert response["total"] == 0
    assert response["has_more"] is False


def test_status_lists_running_and_queued_first_when_state_is_omitted(pool, registry):
    """The default listing puts live work first, each group in submission order."""
    _seed_status_store(pool, registry, ["succeeded", "running", "failed", "queued"])

    response = pool.operate_task_pool("status")

    assert [task["task_id"] for task in response["tasks"]] == [
        "task-1", "task-3", "task-0", "task-2"
    ]
    assert "running and queued tasks are listed first" in response["note"]


def test_status_explicit_task_ids_keep_the_named_order(pool, registry):
    """Explicit ids are not re-ordered by state, so the caller's order is kept."""
    _seed_status_store(pool, registry, ["succeeded", "running"])

    response = pool.operate_task_pool("status", task_ids=["task-0", "task-1"])

    assert [task["task_id"] for task in response["tasks"]] == ["task-0", "task-1"]
    assert "note" not in response


@pytest.mark.parametrize(
    ("kwargs", "parameter"),
    [
        ({"offset": -1}, "offset"),
        ({"limit": -1}, "limit"),
        ({"state": "bogus"}, "state"),
        ({"state": 3}, "state"),
    ],
)
def test_status_rejects_an_invalid_page_parameter(pool, kwargs, parameter):
    """A negative page bound or an unknown state is refused, not silently ignored."""
    response = pool.operate_task_pool("status", **kwargs)

    assert response["status"] == "invalid_request"
    assert parameter in response["reason"]

def test_registry_evicts_the_oldest_terminal_record_past_the_cap(registry):
    """The cap keeps the newest records and drops the oldest finished one."""
    store = registry.TaskRegistry(max_records=3)
    for index in range(5):
        store.create(f"task-{index}", "one", "one", "payload")
        store.finish(f"task-{index}", registry.STATE_SUCCEEDED, result="done")

    assert store.all_task_ids() == ["task-2", "task-3", "task-4"]


def test_registry_never_evicts_a_running_record(registry):
    """A live task survives the cap while finished records make room for it."""
    store = registry.TaskRegistry(max_records=2)
    store.create("running", "one", "one", "payload")
    store.mark_running("running")
    for index in range(3):
        store.create(f"done-{index}", "one", "one", "payload")
        store.finish(f"done-{index}", registry.STATE_SUCCEEDED, result="done")

    ids = store.all_task_ids()

    # The cap counts every record, so finished ones are evicted to keep the
    # live task inside the budget instead of letting the live task be dropped.
    assert ids == ["running", "done-2"]


def test_registry_allows_overflow_when_every_record_is_live(registry):
    """The cap is soft: with nothing terminal to evict, the count may exceed it."""
    store = registry.TaskRegistry(max_records=2)
    for index in range(3):
        store.create(f"live-{index}", "one", "one", "payload")
        store.mark_running(f"live-{index}")

    ids = store.all_task_ids()

    # Evicting a live record would strand its worker thread, which still holds
    # the id and would later finish a record the registry no longer knows.
    assert ids == ["live-0", "live-1", "live-2"]


def test_registry_default_cap_is_seventeen(registry):
    """The documented default cap is 17 records."""
    assert registry.DEFAULT_MAX_RECORDS == 17


def test_status_never_returns_full_task_text(pool, registry, monkeypatch, inject_file):
    """Polling stays cheap: no original task and only a short result preview."""
    long_result = "x" * 5000

    def execute(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        del task, timeout_seconds, task_id
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, "succeeded", long_result, None, 0.01, 0
        )

    _stub_member(pool, monkeypatch, execute)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "secret task"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    response = pool.operate_task_pool("status", task_ids=[task_id])
    task = response["tasks"][0]

    assert "task" not in task
    assert len(task["result_preview"]) <= registry.STATUS_PREVIEW_CHARS + 3


def test_detail_returns_original_task_and_result(pool, monkeypatch, inject_file):
    """Detail still works after the temp file and inject file are gone."""
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "original task"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")
    inject_file.unlink()

    response = pool.operate_task_pool("detail", task_id=task_id)

    assert response["status"] == "ok"
    assert response["task"] == "original task"
    assert response["result"] == "answer-/team/one.member"
    assert response["task_truncated"] is False


def test_detail_truncates_oversized_fields(pool, monkeypatch, inject_file):
    """An oversized field is bounded and marked so the model knows it was cut."""
    monkeypatch.setenv(pool.ASYNC_DETAIL_MAX_CHARS_ENV, "100")

    def execute(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        del task, timeout_seconds, task_id
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, "succeeded", "y" * 5000, None, 0.01, 0
        )

    _stub_member(pool, monkeypatch, execute)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "z" * 5000}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    response = pool.operate_task_pool("detail", task_id=task_id)

    assert response["task_truncated"] is True
    assert response["result_truncated"] is True
    assert len(response["task"]) <= 100
    assert len(response["result"]) <= 100
    assert "...[truncated]..." in response["result"]


def test_truncate_text_boundary_uses_the_marker_length(pool):
    """The split threshold is derived from the marker, not a hardcoded number.

    ``len("...[truncated]...")`` is 17, and the guard is
    ``allowance <= len(marker) + 2``, so the split branch starts at an
    allowance of 20. Allowances 18 and 19 must therefore still collapse to the
    bare marker. A hardcoded threshold of 15 moves that boundary down to 17, so
    allowance 18 takes the split branch and produces 19 characters, overflowing
    the allowance it was given.
    """
    marker = "...[truncated]..."
    text = "a" * 200

    for allowance in (0, 5, 17, 18, 19):
        bounded, truncated = pool._truncate_text(text, allowance)
        assert truncated is True
        assert bounded == "[truncated]", (
            f"allowance {allowance} must collapse to the bare marker"
        )

    for allowance in (20, 21, 40, 100):
        bounded, truncated = pool._truncate_text(text, allowance)
        assert truncated is True
        assert marker in bounded, f"allowance {allowance} must split"
        assert len(bounded) <= allowance, f"allowance {allowance} overflowed"

    assert pool._truncate_text(None, 100) == (None, False)
    assert pool._truncate_text("short", 100) == ("short", False)


def test_detail_returns_unknown_for_unsubmitted_id(pool):
    """An unknown id is reported as unknown without raising."""
    response = pool.operate_task_pool("detail", task_id="never-submitted")

    assert response["status"] == "unknown"


@pytest.mark.parametrize("task_id", ["", "   "])
def test_detail_rejects_blank_task_id(pool, task_id):
    """A blank id is a parameter error, not an unknown record."""
    response = pool.operate_task_pool("detail", task_id=task_id)

    assert response["status"] == "invalid_request"


def test_detail_returns_immediately_while_other_tasks_run(pool, monkeypatch, inject_file):
    """Detail never waits, so it works while a slow task is still running."""
    release = threading.Event()

    def slow(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        del task, timeout_seconds, task_id
        release.wait(timeout=5)
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, "succeeded", "done", None, 0.01, 0
        )

    _stub_member(pool, monkeypatch, slow)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "slow work"}])
    task_id = submitted["tasks"][0]["task_id"]

    started = time.monotonic()
    response = pool.operate_task_pool("detail", task_id=task_id)
    elapsed = time.monotonic() - started
    release.set()

    assert response["status"] == "ok"
    assert response["state"] in ("queued", "running")
    assert elapsed < 1.0


def test_registry_read_returns_a_copy(registry):
    """A reader cannot mutate registry state through the returned record."""
    store = registry.TaskRegistry()
    store.create("t1", "/team/one.member", "one", "work")

    record = store.get("t1")
    record["state"] = "tampered"
    record["extra"]["injected"] = True

    assert store.get("t1")["state"] == "queued"
    assert store.get("t1")["extra"] == {}


def test_registry_accepts_unknown_and_missing_keys(registry):
    """An extra key is preserved and a missing newer key does not raise."""
    store = registry.TaskRegistry()
    store.create("t1", "/team/one.member", "one", "work")
    store.update("t1", future_field="value")

    record = store.get("t1")

    assert record["future_field"] == "value"
    assert record["schema_version"] == registry.SCHEMA_VERSION
    assert record.get("not_yet_added") is None


def test_registry_evicts_oldest_terminal_record(registry):
    """Reaching the cap drops the oldest finished record."""
    store = registry.TaskRegistry(max_records=2)
    store.create("t1", "/team/one.member", "one", "work")
    store.finish("t1", registry.STATE_SUCCEEDED, result="done")
    store.create("t2", "/team/one.member", "one", "work")
    store.finish("t2", registry.STATE_SUCCEEDED, result="done")
    store.create("t3", "/team/one.member", "one", "work")

    assert store.get("t1") is None
    assert store.get("t2") is not None
    assert store.get("t3") is not None


def test_registry_never_evicts_a_live_record(registry):
    """A queued or running record survives the cap because losing it strands a live task."""
    store = registry.TaskRegistry(max_records=2)
    store.create("live1", "/team/one.member", "one", "work")
    store.create("live2", "/team/one.member", "one", "work")
    store.create("live3", "/team/one.member", "one", "work")

    assert store.get("live1") is not None
    assert store.get("live2") is not None
    assert store.get("live3") is not None


def test_worker_never_appends_to_agent_messages(pool, monkeypatch, inject_file):
    """The pool transports results through the file, never through agent.messages."""
    class Agent:
        """Agent double that records any attempt to touch its messages."""

        def __init__(self):
            self.messages = []
            self.touched = False

        def _check_hard_interrupt(self):
            return None

    agent = Agent()
    monkeypatch.setattr(pool, "get_agent_object", lambda: agent)
    _stub_member(pool, monkeypatch)

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    assert agent.messages == []


def test_pool_tool_is_registered_only_when_enabled(monkeypatch):
    """The factory tool is exposed only under the async switch."""
    tool_path = SRC_ROOT / "ai_team_tool.py"

    monkeypatch.setenv("TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED", "1")
    enabled = _load("ai_team_tool_pool_enabled", tool_path)
    assert enabled.TOOLS["operate_task_pool"] is enabled.operate_task_pool

    monkeypatch.setenv("TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED", "0")
    disabled = _load("ai_team_tool_pool_disabled", tool_path)
    assert "operate_task_pool" not in disabled.TOOLS


def test_pool_is_the_only_launch_entry_point_when_enabled(monkeypatch):
    """Enabling the pool removes both synchronous launch tools.

    Two launch paths would let the model pick the blocking one, which cannot
    observe the inject file and so stays deaf to operator messages for the
    whole member run.
    """
    tool_path = SRC_ROOT / "ai_team_tool.py"

    for parallel in ("0", "1"):
        monkeypatch.setenv("TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED", "1")
        monkeypatch.setenv("TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED", parallel)
        module = _load(f"ai_team_tool_single_entry_{parallel}", tool_path)

        assert "operate_task_pool" in module.TOOLS
        assert "call_agent" not in module.TOOLS
        assert "call_agents" not in module.TOOLS
        # The functions stay importable for internal compatibility.
        assert callable(module.call_agent)
        assert callable(module.call_agents)


def test_module_name_is_disabled_inside_member_agents():
    """The owning module name must match the ai_team prefix so members cannot recurse."""
    assert (SRC_ROOT / "ai_team_tool.py").stem.startswith("ai_team")
    assert UTILS_ROOT.name.startswith("ai_team")


def test_existing_call_agent_contract_is_unchanged(monkeypatch):
    """The new optional parameter does not alter the single-agent tool."""
    module = _load("ai_team_tool_contract", SRC_ROOT / "ai_team_tool.py")
    monkeypatch.setattr(module, "get_member_id", lambda member_id: f"/team/{member_id}.member")
    monkeypatch.setattr(module, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    def execute(member_id, task, timeout_seconds=0):
        del task, timeout_seconds
        return module.AgentExecutionResult(member_id, member_id, "succeeded", "plain", None, 0.01, 0)

    monkeypatch.setattr(module, "_execute_agent", execute)

    assert module.call_agent("one", "work") == "plain"


def test_build_agent_environment_uses_supplied_task_id(monkeypatch):
    """A supplied id reaches the child environment; omission keeps the basename."""
    module = _load("ai_team_tool_env", SRC_ROOT / "ai_team_tool.py")

    supplied = module._build_agent_environment("one", "/p", "/tmp/topsailai.123", "/tmp/r", "explicit-id")
    default = module._build_agent_environment("one", "/p", "/tmp/topsailai.123", "/tmp/r")

    assert supplied["TOPSAILAI_TASK_ID"] == "explicit-id"
    assert default["TOPSAILAI_TASK_ID"] == "topsailai.123"


def test_build_agent_environment_removes_only_manager_settings(monkeypatch):
    """Manifest-listed values stop while unrelated inherited values pass."""
    module = _load("ai_team_tool_manager_env", SRC_ROOT / "ai_team_tool.py")
    monkeypatch.setenv(
        "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST",
        json.dumps({
            "version": 1,
            "names": ["TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP", "MANAGER_ONLY"],
        }),
    )
    monkeypatch.setenv("TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP", "0")
    monkeypatch.setenv("MANAGER_ONLY", "settings-value")
    monkeypatch.setenv("MEMBER_REQUIRED", "inherited-value")

    environment = module._build_agent_environment(
        "one", "/p", "/tmp/topsailai.123", "/tmp/r"
    )

    assert "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST" not in environment
    assert "TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP" not in environment
    assert "MANAGER_ONLY" not in environment
    assert environment["MEMBER_REQUIRED"] == "inherited-value"


def test_build_agent_environment_keeps_legacy_behavior_without_manifest(monkeypatch):
    """Managers not started by the new launcher keep ordinary inheritance."""
    module = _load("ai_team_tool_legacy_env", SRC_ROOT / "ai_team_tool.py")
    monkeypatch.delenv("TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST", raising=False)
    monkeypatch.setenv("LEGACY_INHERITED", "present")

    environment = module._build_agent_environment(
        "one", "/p", "/tmp/topsailai.123", "/tmp/r"
    )

    assert environment["LEGACY_INHERITED"] == "present"


@pytest.mark.parametrize(
    "manifest",
    [
        "not-json",
        json.dumps({"version": 2, "names": ["SETTING"]}),
        json.dumps({"version": 1, "names": "SETTING"}),
        json.dumps({"version": 1, "names": [""]}),
    ],
)
def test_build_agent_environment_rejects_invalid_manifest(monkeypatch, manifest):
    """Present but invalid ownership metadata fails closed."""
    module = _load("ai_team_tool_invalid_env", SRC_ROOT / "ai_team_tool.py")
    monkeypatch.setenv("TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST", manifest)

    with pytest.raises(ValueError, match="TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST"):
        module._build_agent_environment("one", "/p", "/tmp/topsailai.123", "/tmp/r")


def test_filtered_member_loads_current_dotenv_value(tmp_path, monkeypatch):
    """A fresh member dynamically loads the filtered name from .env.local."""
    module = _load("ai_team_tool_dynamic_env", SRC_ROOT / "ai_team_tool.py")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".env.local").write_text(
        "TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP=dynamic-member-value\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TOPSAILAI_HOME", str(home))
    monkeypatch.setenv(
        "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST",
        json.dumps({
            "version": 1,
            "names": ["TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP"],
        }),
    )
    monkeypatch.setenv("TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP", "0")

    environment = module._build_agent_environment(
        "one", "/p", "/tmp/topsailai.123", "/tmp/r"
    )
    result = subprocess.run(
        [
            os.fspath(Path(os.sys.executable)),
            "-c",
            "import os, topsailai; print(os.environ.get("
            "'TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP', ''))",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
        cwd=PROJECT_ROOT,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "dynamic-member-value"


def test_build_agent_environment_keeps_only_the_recursion_guard(monkeypatch):
    """The manager's denylist is not forwarded; only ai_team is disabled."""
    # A manager-only exclusion such as cmd_tool must not reach the member: the
    # member is configured by its own .env, and forwarding the whole list made
    # every member lose a tool the manager disabled for itself.
    module = _load("ai_team_tool_env_guard", SRC_ROOT / "ai_team_tool.py")
    monkeypatch.setenv("TOPSAILAI_DISABLED_TOOLS", "cmd_tool")
    monkeypatch.setenv("DISABLED_TOOLS", "ssh_tool")

    environment = module._build_agent_environment("one", "/p", "/tmp/topsailai.123", "/tmp/r")

    assert environment["TOPSAILAI_DISABLED_TOOLS"] == "ai_team"
    assert "cmd_tool" not in environment["TOPSAILAI_DISABLED_TOOLS"]
    assert environment["DISABLED_TOOLS"] == ""


def test_build_agent_environment_clears_inherited_denylists(monkeypatch):
    """An empty manager denylist still yields the guard and no legacy value."""
    module = _load("ai_team_tool_env_empty", SRC_ROOT / "ai_team_tool.py")
    monkeypatch.delenv("TOPSAILAI_DISABLED_TOOLS", raising=False)
    monkeypatch.delenv("DISABLED_TOOLS", raising=False)

    environment = module._build_agent_environment("one", "/p", "/tmp/topsailai.123", "/tmp/r")

    assert environment["TOPSAILAI_DISABLED_TOOLS"] == "ai_team"
    assert environment["DISABLED_TOOLS"] == ""
    assert environment["TOPSAILAI_ENABLED_TOOLS"] == ""
    assert environment["ENABLED_TOOLS"] == ""


def test_member_env_can_override_the_plugin_denylist(tmp_path):
    """A member .env sourced after the plugin environment wins, as the launcher does."""
    # The launcher sources <member-id>.env after the plugin built the child
    # environment, so the member file is the last word. This proves the
    # override order the fix relies on, using the real bash sourcing form.
    module = _load("ai_team_tool_env_order", SRC_ROOT / "ai_team_tool.py")
    member_env = tmp_path / "member.env"
    member_env.write_text('TOPSAILAI_DISABLED_TOOLS="ai_team;ssh_tool"\n', encoding="utf-8")
    launcher = tmp_path / "member.agent"
    launcher.write_text(
        "#!/bin/bash\n"
        "set -a\n"
        'source "$1"\n'
        "set +a\n"
        'printf "%s" "${TOPSAILAI_DISABLED_TOOLS}"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o700)

    environment = module._build_agent_environment("one", "/p", "/tmp/topsailai.123", "/tmp/r")
    # Start from the value the plugin really produces, not a hand-made one, so
    # the assertion below proves the member file overrides the plugin's own
    # output rather than a value this test invented.
    assert environment["TOPSAILAI_DISABLED_TOOLS"] == "ai_team"
    result = subprocess.run(
        [str(launcher), str(member_env)],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )

    assert result.returncode == 0
    assert result.stdout == "ai_team;ssh_tool"


def test_list_members_returns_member_names_and_paths(pool, tmp_path, monkeypatch):
    """list_members reports every .member file under the team folder."""
    (tmp_path / "alpha.member").write_text("role", encoding="utf-8")
    (tmp_path / "beta.member").write_text("role", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    (tmp_path / "nested").mkdir()
    monkeypatch.setenv("TOPSAILAI_TEAM_PATH", str(tmp_path))

    result = pool.operate_task_pool("list_members")

    assert result["status"] == "ok"
    assert result["count"] == 2
    names = [item["member_name"] for item in result["members"]]
    assert names == ["alpha", "beta"]
    assert all(item["member_id"].endswith(".member") for item in result["members"])


def test_list_members_reports_an_unset_team_path(pool, monkeypatch):
    """An unset team folder is an empty answer, not an error."""
    monkeypatch.delenv("TOPSAILAI_TEAM_PATH", raising=False)

    result = pool.operate_task_pool("list_members")

    assert result["status"] == "ok"
    assert result["count"] == 0
    assert result["members"] == []
    assert "TOPSAILAI_TEAM_PATH" in result["note"]


def test_list_members_rejects_action_specific_arguments(pool):
    """list_members takes no arguments, so any extra key is rejected."""
    result = pool.operate_task_pool("list_members", task_id="x")

    assert result["status"] == "invalid_request"
    assert "task_id" in result["reason"]


def _stub_cancel(pool, monkeypatch, outcome="signalled", on_cancel=None):
    """Replace the process-group cancel helper with a deterministic double."""
    def cancel(task_id):
        if on_cancel is not None:
            on_cancel(task_id)
        return outcome

    monkeypatch.setattr(pool, "_resolve_cancel_helper", lambda: cancel)


def _blocking_executor(pool, started, release, calls=None, status="failed", error="agent exited with code -15"):
    """Return an executor that blocks until released, like a live member."""
    def execute(member_id, task, timeout_seconds=0, task_id=None, registry_key=None):
        del task, timeout_seconds, task_id
        if calls is not None:
            calls.append(member_id)
        started.set()
        release.wait(5)
        return _load("ai_team_tool_under_test", SRC_ROOT / "ai_team_tool.py").AgentExecutionResult(
            member_id, member_id, status, None, error, 0.01, -15
        )

    return execute


@pytest.mark.parametrize("task_ids", [None, "", "   ", []])
def test_cancel_requires_at_least_one_task_id(pool, task_ids):
    """Cancelling everything is not offered, so a blank value is rejected."""
    response = pool.operate_task_pool("cancel", task_ids=task_ids)

    assert response["status"] == "invalid_request"
    assert "task_ids" in response["reason"]


def test_cancel_accepts_an_integer_task_id(pool, monkeypatch, inject_file):
    """A short id is a counter, so an integer is accepted instead of rejected."""
    _stub_member(pool, monkeypatch)
    _stub_cancel(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task = submitted["tasks"][0]

    response = pool.operate_task_pool("cancel", task_ids=[int(task["short_id"])])

    assert response["status"] == "ok"
    assert response["tasks"][0]["task_id"] == task["task_id"]


def test_cancel_rejects_a_boolean_task_id(pool):
    """bool is an int subclass, so True must not silently mean task 1."""
    response = pool.operate_task_pool("cancel", task_ids=[True])

    assert response["status"] == "invalid_request"
    assert "task_ids" in response["reason"]


def test_submit_returns_a_short_id_for_every_task(pool, monkeypatch, inject_file):
    """The short id is returned so a caller never has to parse the full id."""
    _stub_member(pool, monkeypatch)

    response = pool.operate_task_pool(
        "submit",
        requests=[{"member_id": "one", "task": "first"}, {"member_id": "two", "task": "second"}],
    )

    short_ids = [task["short_id"] for task in response["tasks"]]
    assert all(short_id is not None and short_id.isdigit() for short_id in short_ids)
    assert len(set(short_ids)) == 2


def test_status_resolves_a_short_id_string_and_integer(pool, monkeypatch, inject_file):
    """A numeric string and an integer both resolve to the same full id."""
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task = submitted["tasks"][0]
    _wait_for(lambda: pool._get_registry().get(task["task_id"])["state"] == "succeeded")

    as_string = pool.operate_task_pool("status", task_ids=[task["short_id"]])
    as_integer = pool.operate_task_pool("status", task_ids=[int(task["short_id"])])

    assert as_string["tasks"][0]["task_id"] == task["task_id"]
    assert as_integer["tasks"][0]["task_id"] == task["task_id"]
    assert as_integer["tasks"][0]["short_id"] == task["short_id"]


def test_detail_resolves_a_short_id(pool, monkeypatch, inject_file):
    """detail accepts the short id and still reports the full id."""
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task = submitted["tasks"][0]
    _wait_for(lambda: pool._get_registry().get(task["task_id"])["state"] == "succeeded")

    response = pool.operate_task_pool("detail", task_id=int(task["short_id"]))

    assert response["status"] == "ok"
    assert response["task_id"] == task["task_id"]
    assert response["short_id"] == task["short_id"]


def test_btw_resolves_a_short_id(pool, monkeypatch):
    """btw resolves the short id, so a queued task reports not_running, not unknown."""
    _stub_member(pool, monkeypatch)
    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task = submitted["tasks"][0]

    response = pool.operate_task_pool("btw", task_id=int(task["short_id"]), message="hello")

    assert response["status"] == "not_running"
    assert response["task_id"] == task["task_id"]


def test_unknown_short_id_reports_unknown(pool):
    """A short id with no match keeps the normal unknown answer."""
    response = pool.operate_task_pool("status", task_ids=[987654])

    assert response["status"] == "ok"
    assert response["tasks"][0]["state"] == "unknown"


def test_ambiguous_short_id_is_rejected_before_any_signal(pool, monkeypatch):
    """Two records sharing a short id are refused, and nothing is cancelled.

    The counter is a module-level variable in the pool module while the records
    live in the registry, so two module objects of the pool module that share
    one registry each count from 1 and can mint the same short id. Guessing
    would signal a process group the caller never named.
    """
    store = pool._get_registry()
    store.create("a.1.20261201120000-1", "one", "one", "first")
    store.create("b.2.20261201120001-1", "two", "two", "second")
    signalled = []
    _stub_cancel(pool, monkeypatch, on_cancel=signalled.append)

    response = pool.operate_task_pool("cancel", task_ids=[1])

    assert response["status"] == "invalid_request"
    assert "matches 2 tasks" in response["reason"]
    assert signalled == []
    assert store.get("a.1.20261201120000-1")["state"] == "queued"
    assert store.get("b.2.20261201120001-1")["state"] == "queued"


def test_full_task_id_wins_over_a_short_id_lookup(pool, monkeypatch):
    """An exact id is never reinterpreted, even when its tail is ambiguous."""
    store = pool._get_registry()
    store.create("a.1.20261201120000-1", "one", "one", "first")
    store.create("b.2.20261201120001-1", "two", "two", "second")

    response = pool.operate_task_pool("status", task_ids=["b.2.20261201120001-1"])

    assert response["status"] == "ok"
    assert response["tasks"][0]["task_id"] == "b.2.20261201120001-1"


def test_cancel_rejects_action_specific_arguments(pool):
    """cancel takes task_ids only, so a singular task_id is rejected."""
    result = pool.operate_task_pool("cancel", task_id="x")

    assert result["status"] == "invalid_request"
    assert "task_id" in result["reason"]


def test_cancel_reports_unknown_and_already_finished(pool, monkeypatch, inject_file):
    """An unknown id and a finished task are reported without being rewritten."""
    _stub_member(pool, monkeypatch)
    _stub_cancel(pool, monkeypatch)

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    assert _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    response = pool.operate_task_pool("cancel", task_ids=[task_id, "never-submitted"])

    outcomes = {item["task_id"]: item["outcome"] for item in response["tasks"]}
    assert outcomes[task_id] == "already_finished"
    assert outcomes["never-submitted"] == "unknown"
    # A finished task keeps its real outcome, which makes a repeated cancel safe.
    assert pool._get_registry().get(task_id)["state"] == "succeeded"


def test_cancel_stops_a_running_task_and_records_cancelled(pool, monkeypatch, inject_file):
    """A cancel signals the process group and the worker records cancelled."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    _stub_cancel(pool, monkeypatch, on_cancel=lambda task_id: release.set())

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    assert started.wait(5)

    response = pool.operate_task_pool("cancel", task_ids=[task_id])

    assert response["status"] == "ok"
    assert response["count"] == 1
    assert response["tasks"][0]["outcome"] == "signalled"
    assert _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "cancelled")
    record = pool._get_registry().get(task_id)
    # The member exits non-zero, so the result must not be reported as success.
    assert record["result"] is None
    assert record["error"]


def test_cancel_of_a_queued_task_never_launches_the_member(pool, monkeypatch, inject_file):
    """A task cancelled while queued finishes without spawning a member."""
    monkeypatch.setenv(pool.ASYNC_MAX_CONCURRENCY_ENV, "1")
    started = threading.Event()
    release = threading.Event()
    calls = []
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release, calls))
    _stub_cancel(pool, monkeypatch, outcome="not_running")

    pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "hold the worker"}])
    assert started.wait(5)
    second = pool.operate_task_pool("submit", requests=[{"member_id": "two", "task": "still queued"}])
    queued_id = second["tasks"][0]["task_id"]

    response = pool.operate_task_pool("cancel", task_ids=[queued_id])

    assert response["tasks"][0]["outcome"] == "not_running"
    assert _wait_for(lambda: pool._get_registry().get(queued_id)["state"] == "cancelled")
    # Only the worker-holding task ever reached the executor.
    assert calls == ["/team/one.member"]
    release.set()


def test_cancel_delivers_a_completion_message_so_wait_wakes(pool, monkeypatch, inject_file):
    """A cancelled task still delivers one message, so a blocked wait returns."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    _stub_cancel(pool, monkeypatch, on_cancel=lambda task_id: release.set())

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    assert started.wait(5)

    pool.operate_task_pool("cancel", task_ids=[task_id])
    response = pool.operate_task_pool("wait", timeout_seconds=5)

    assert response["status"] == "woke"
    assert response["reason"] == "message"
    lines = [json.loads(line) for line in inject_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    payloads = [line["content"] for line in lines if isinstance(line.get("content"), dict)]
    cancelled = [payload for payload in payloads if payload["task_id"] == task_id]
    assert cancelled
    assert cancelled[0]["state"] == "cancelled"


def test_registry_cancel_flag_is_set_before_the_signal(registry):
    """The flag is recorded while the task is still live, so the worker can see it."""
    store = registry.TaskRegistry()
    store.create("t1", "one", "one", "payload")
    store.mark_running("t1")

    store.request_cancel("t1")

    assert store.cancel_requested("t1") is True
    assert store.get("t1")["state"] == registry.STATE_RUNNING


def test_registry_cancel_flag_never_rewrites_a_terminal_record(registry):
    """A repeated cancel leaves a finished outcome untouched."""
    store = registry.TaskRegistry()
    store.create("t1", "one", "one", "payload")
    store.finish("t1", registry.STATE_SUCCEEDED, result="done")

    store.request_cancel("t1")

    assert store.cancel_requested("t1") is False
    assert store.get("t1")["state"] == registry.STATE_SUCCEEDED


def test_registry_mark_cancelled_is_terminal(registry):
    """cancelled is a final state, so it is evictable and never resumed."""
    store = registry.TaskRegistry()
    store.create("t1", "one", "one", "payload")
    store.mark_running("t1")

    store.mark_cancelled("t1", "stopped by operator")

    record = store.get("t1")
    assert record["state"] == registry.STATE_CANCELLED
    assert record["error"] == "stopped by operator"
    assert record["finished_at"] is not None
    assert registry.STATE_CANCELLED in registry.TERMINAL_STATES


def test_unknown_action_lists_every_supported_action(pool):
    """The rejection message is derived from the operator table."""
    result = pool.operate_task_pool("nope")

    assert result["status"] == "invalid_request"
    for action in pool.OPERATORS:
        assert action in result["reason"]


def test_submit_names_the_offending_request_field(pool):
    """A bad request item reports its own field, not the whole requests value."""
    missing_member = pool.operate_task_pool("submit", requests=[{"task": "work"}])
    missing_task = pool.operate_task_pool("submit", requests=[{"member_id": "one"}])

    assert missing_member["status"] == "invalid_request"
    assert "requests[0].member_id" in missing_member["reason"]
    assert missing_task["status"] == "invalid_request"
    assert "requests[0].task" in missing_task["reason"]


def test_submit_reports_an_unresolvable_member_once(pool, monkeypatch):
    """An unresolvable member names the field once and points at list_members."""
    def reject(member_id):
        raise Exception(f"invalid member_id: [{member_id}]")

    monkeypatch.setattr(pool, "_resolve_member_helpers", lambda: (reject, lambda m: m))

    result = pool.operate_task_pool("submit", requests=[{"member_id": "ghost", "task": "work"}])

    assert result["status"] == "invalid_request"
    assert result["reason"].count("invalid member_id") == 1
    assert "list_members" in result["reason"]


def test_registry_timestamps_are_unix_seconds(registry):
    """Record timestamps are wall-clock Unix seconds, not a boot counter."""
    store = registry.get_registry()
    before = time.time()
    record = store.create("t1", "/team/one.member", "one", "work")
    after = time.time()

    assert before <= record["submitted_at"] <= after
    assert record["started_at"] is None
    assert record["finished_at"] is None

    store.mark_running("t1")
    store.finish("t1", registry.STATE_SUCCEEDED, result="done")
    finished = store.get("t1")
    end = time.time()

    assert before <= finished["started_at"] <= end
    assert before <= finished["finished_at"] <= end


def _pool_docstring() -> str:
    """Return the LLM-facing docstring of the registered factory tool."""
    module = _load("ai_team_tool_docstring", SRC_ROOT / "ai_team_tool.py")
    return module.operate_task_pool.__doc__ or ""


def test_docstring_names_every_action(pool):
    """The docstring is the contract, so every dispatchable action must appear."""
    docstring = _pool_docstring()

    # Derived from the dispatch table, so a newly registered action cannot be
    # documented nowhere and still pass this test.
    for action in pool.OPERATORS:
        assert action in docstring


def test_docstring_states_the_pairing_and_wait_cardinality():
    """A caller must learn that results arrive as messages, one wake per message."""
    docstring = _pool_docstring()

    assert "injected message" in docstring
    assert "never as this tool's" in docstring
    assert "N running tasks need up to" in docstring


def test_docstring_lists_every_state_and_the_final_ones(pool):
    """State values are otherwise undiscoverable, so every state must be listed."""
    docstring = _pool_docstring()

    # Derived from the registry constants, so a new state cannot be added to the
    # code while staying invisible to the caller.
    for state in (
        pool.STATE_CANCELLED,
        "queued",
        "running",
        "succeeded",
        "failed",
        "timed_out",
        "delivery_failed",
        "unknown",
    ):
        assert state in docstring
    assert "are final" in docstring


def test_docstring_lists_every_wait_reason_with_its_next_step():
    """Each wake reason implies a different next action, so all three must appear."""
    docstring = _pool_docstring()

    for reason in ("message", "delivery_failed", "deadline"):
        assert reason in docstring
    assert "call status then detail" in docstring


def test_docstring_documents_member_id_forms_and_discovery():
    """A caller must know both legal member_id forms and how to discover them."""
    docstring = _pool_docstring()

    assert "member name" in docstring
    assert ".member" in docstring
    assert "list_members" in docstring


def test_docstring_documents_detail_fields_and_truncation():
    """Detail field names and both truncation forms must be stated."""
    docstring = _pool_docstring()

    for field in ("task", "result", "error", "submitted_at", "started_at", "finished_at"):
        assert field in docstring
    assert "...[truncated]..." in docstring
    assert '"[truncated]"' in docstring
    assert "Unix timestamps" in docstring


def test_docstring_carries_no_implementation_narrative():
    """The docstring is a prompt, so implementation reasoning must stay in comments."""
    docstring = _pool_docstring()

    for leak in (
        "monkeypatch",
        "registry",
        "operator",
        "OPERATORS",
        "frozenset",
        "ALLOWED_KEYS",
        "get_member_id",
        "time.monotonic",
        "thread",
        "daemon",
    ):
        assert leak not in docstring


def _stub_member_socket(pool, monkeypatch, path="/tmp/member.session.sock"):
    """Point the btw action at a deterministic member control socket."""
    monkeypatch.setattr(pool, "_resolve_member_socket_path", lambda: (lambda task_id: path))


def _stub_control_sender(pool, monkeypatch, sender):
    """Replace the control-channel sender with a deterministic double."""
    monkeypatch.setattr(pool, "_resolve_control_sender", lambda: sender)


def _record_sender(calls, result=None):
    """Return a sender double that records every request and acknowledges it."""
    def sender(socket_path, action, payload, **kwargs):
        calls.append({"socket_path": socket_path, "action": action, "payload": payload})
        return SimpleNamespace(
            request_id="req-test",
            response={"status": "ok", "result": result or pool_confirmation()},
        )
    return sender


def pool_confirmation(total=1):
    """Return the confirmation string /ctx.btw produces on success."""
    return f"added 1 user message to Agent2LLM context (total={total})"


def _raise_control_error(error_code, message="control failure", response=None):
    """Return a sender double that raises one structured delivery error."""
    def sender(socket_path, action, payload, **kwargs):
        raise ControlDeliveryError(message, error_code, 4, "req-test", response=response)
    return sender


def test_btw_requires_a_task_id(pool):
    """A btw without an id cannot address a task, so it is rejected."""
    response = pool.operate_task_pool("btw", message="hello")

    assert response["status"] == "invalid_request"
    assert "task_id" in response["reason"]


@pytest.mark.parametrize("message", [None, "", "   "])
def test_btw_rejects_a_blank_message(pool, message):
    """An empty message would inject nothing, so it is rejected."""
    response = pool.operate_task_pool("btw", task_id="abc", message=message)

    assert response["status"] == "invalid_request"
    assert "message" in response["reason"]


def test_btw_rejects_an_oversized_message(pool):
    """A message larger than the allowance is rejected, never silently truncated."""
    response = pool.operate_task_pool("btw", task_id="abc", message="x" * (pool.BTW_MAX_CHARS + 1))

    assert response["status"] == "invalid_request"
    assert "message" in response["reason"]


def test_btw_rejects_action_specific_arguments(pool):
    """btw takes task_id and message only, so a foreign key is rejected."""
    response = pool.operate_task_pool("btw", task_id="abc", message="hi", task_ids=["abc"])

    assert response["status"] == "invalid_request"
    assert "not accepted by action" in response["reason"]


def test_btw_reports_an_unknown_task(pool, monkeypatch):
    """An id that was never submitted is reported, and nothing is sent."""
    calls = []
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    response = pool.operate_task_pool("btw", task_id="never-submitted", message="hello")

    assert response["status"] == "unknown"
    assert calls == []


def test_btw_refuses_a_queued_task(pool, monkeypatch):
    """A task that has not started has no member to receive the message."""
    monkeypatch.setenv(pool.ASYNC_MAX_CONCURRENCY_ENV, "1")
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    calls = []
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    first = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    second = pool.operate_task_pool("submit", requests=[{"member_id": "two", "task": "work"}])
    queued_id = second["tasks"][0]["task_id"]
    try:
        assert started.wait(5)
        assert pool._get_registry().get(queued_id)["state"] == "queued"

        response = pool.operate_task_pool("btw", task_id=queued_id, message="hello")

        assert response["status"] == "not_running"
        assert response["state"] == "queued"
        assert "has not started" in response["note"]
        assert calls == []
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(first["tasks"][0]["task_id"])["state"] == "succeeded")


def test_btw_refuses_a_finished_task(pool, monkeypatch):
    """A finished task already delivered its result, so a message is refused."""
    _stub_member(pool, monkeypatch)
    calls = []
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    pool.operate_task_pool("wait", timeout_seconds=5)
    assert _wait_for(lambda: pool._get_registry().get(task_id)["state"] == "succeeded")

    response = pool.operate_task_pool("btw", task_id=task_id, message="hello")

    assert response["status"] == "not_running"
    assert response["state"] == "succeeded"
    assert "already finished" in response["note"]
    assert calls == []


def test_btw_refuses_a_running_task_without_a_control_socket(pool, monkeypatch):
    """A running record with no published socket would swallow the message."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    calls = []
    _stub_member_socket(pool, monkeypatch, path=None)
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)
        assert pool._get_registry().get(task_id)["state"] == "running"

        response = pool.operate_task_pool("btw", task_id=task_id, message="hello")

        assert response["status"] == "not_running"
        assert response["state"] == "running"
        assert "control channel" in response["note"]
        assert calls == []
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_sends_ctx_btw_over_the_control_channel(pool, monkeypatch):
    """A running task receives exactly one ctx.btw request on its own socket."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    calls = []
    _stub_member_socket(pool, monkeypatch, path="/tmp/member.session.sock")
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)

        response = pool.operate_task_pool("btw", task_id=task_id, message="also check the empty case")

        assert response["status"] == "ok"
        assert response["task_id"] == task_id
        assert response["member_response"] == pool_confirmation()
        assert len(calls) == 1
        assert calls[0]["socket_path"] == "/tmp/member.session.sock"
        assert calls[0]["action"] == "call_instruction"
        assert calls[0]["payload"] == {
            "instruction": "ctx.btw",
            "args": ["also check the empty case"],
        }
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_delivers_a_multi_word_message_verbatim(pool, monkeypatch):
    """The message travels as one argument, so its spacing survives intact."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    calls = []
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    text = "check  the   empty-input case, then retry"
    try:
        assert started.wait(5)

        response = pool.operate_task_pool("btw", task_id=task_id, message=text)

        assert response["status"] == "ok"
        # One positional argument, so /ctx.btw joins nothing and the text is
        # preserved exactly rather than re-split on whitespace.
        assert calls[0]["payload"]["args"] == [text]
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_reports_a_missing_endpoint_as_not_running(pool, monkeypatch):
    """A socket that vanished means the member exited, not that delivery failed."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _raise_control_error("endpoint_missing"))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)

        response = pool.operate_task_pool("btw", task_id=task_id, message="hello")

        assert response["status"] == "not_running"
        assert response["state"] == "running"
        assert "already exited" in response["note"]
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_reports_a_rejected_request_as_failed(pool, monkeypatch):
    """A member that answered and refused is a real failure, not a lost socket."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(
        pool, monkeypatch,
        _raise_control_error("control_rejected", response={"error": "unknown instruction: ctx.btw"}),
    )

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)

        response = pool.operate_task_pool("btw", task_id=task_id, message="hello")

        assert response["status"] == "failed"
        assert "unknown instruction" in response["reason"]
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_reports_a_timeout_as_uncertain(pool, monkeypatch):
    """A timeout may have been delivered, so it is never reported as ok."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _raise_control_error("timeout"))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)

        response = pool.operate_task_pool("btw", task_id=task_id, message="hello")

        assert response["status"] == "failed"
        assert "uncertain" in response["reason"]
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_reports_a_soft_instruction_failure_as_failed(pool, monkeypatch):
    """A member with no live agent answers ok but adds nothing, so it is failed.

    The control handler reports ok whenever the instruction merely ran, so the
    reply text is the only evidence that the message entered the context.
    """
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(
        pool, monkeypatch,
        _record_sender([], result="no active agent, cannot add Agent2LLM message"),
    )

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)

        response = pool.operate_task_pool("btw", task_id=task_id, message="hello")

        assert response["status"] == "failed"
        assert "did not add the message" in response["reason"]
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_does_not_touch_the_manager_inject_file(pool, monkeypatch, inject_file):
    """A btw goes to the member, so the manager's own inject file stays empty."""
    started = threading.Event()
    release = threading.Event()
    _stub_member(pool, monkeypatch, _blocking_executor(pool, started, release))
    calls = []
    _stub_member_socket(pool, monkeypatch)
    _stub_control_sender(pool, monkeypatch, _record_sender(calls))

    submitted = pool.operate_task_pool("submit", requests=[{"member_id": "one", "task": "work"}])
    task_id = submitted["tasks"][0]["task_id"]
    try:
        assert started.wait(5)
        pool.operate_task_pool("btw", task_id=task_id, message="hello")

        assert calls
        assert not inject_file.exists() or inject_file.read_text(encoding="utf-8") == ""
    finally:
        release.set()
        pool.operate_task_pool("wait", timeout_seconds=5)
        _wait_for(lambda: pool._get_registry().get(task_id)["state"] in ("succeeded", "failed"))


def test_btw_is_documented_in_the_tool_docstring(pool):
    """The docstring is the contract, so btw and its refusal must be described."""
    docstring = _pool_docstring()

    assert "btw" in docstring
    assert "message" in docstring
    assert "not_running" in docstring
    # The transport is the control channel, so the docstring must not describe
    # the rejected file design.
    assert "control channel" in docstring
    assert "sequence" not in docstring


@pytest.mark.parametrize("timeout", [86400, "86400", "0.3"])
def test_wait_accepts_the_shared_timeout_name(pool, inject_file, timeout):
    """The same timeout spelling works for wait, including string LLM arguments."""
    inject_file.write_text('{"role": "user", "content": "ready"}\n', encoding="utf-8")
    result = pool.operate_task_pool("wait", timeout_seconds=timeout)
    assert result["status"] == "woke"
    assert result["reason"] == "message"


def test_wait_rejects_the_removed_timeout_name(pool):
    """Do not retain a second public spelling as a compatibility alias."""
    result = pool.operate_task_pool("wait", max_wait_seconds=1)
    assert result["status"] == "invalid_request"
    assert "timeout_seconds" in result["reason"]
    assert pool.TaskWaitOperator.ALLOWED_KEYS == {"timeout_seconds", "task_ids"}


def test_docstring_has_one_shared_timeout_parameter():
    """The model sees one timeout argument for both submit and wait."""
    doc = _pool_docstring()
    assert "max_wait_seconds" not in doc
    assert doc.count("timeout_seconds (") == 1
    assert "submit and wait" in doc
