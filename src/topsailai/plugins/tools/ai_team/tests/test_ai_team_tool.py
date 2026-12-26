"""Tests for the AI-team TopsailAI plugin tool."""

import importlib.util
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).parents[1]
MODULE_PATH = PROJECT_ROOT / "plugin_ai_team" / "ai_team_tool.py"
# The launcher is a real file this workspace owns, so the fixture exercises the
# same script a user runs instead of a copy of the framework's entry point.
ENTRY_POINT_PATH = PROJECT_ROOT / "bin" / "topsailai_agent_team"


def _wait_for_pid_file(pid_file: Path, timeout: float = 10.0) -> int:
    """Return the pid a child wrote, waiting until the file holds a whole number.

    The child creates the file with `open(path, 'w')` and writes the pid
    afterwards, so the file exists for a moment while it is still empty. Polling
    for existence alone therefore reads an empty string and `int()` raises
    `ValueError`. Poll the content instead, and fail with a clear message when
    the deadline expires.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            text = pid_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            text = ""
        if text:
            try:
                return int(text)
            except ValueError:
                pass
        time.sleep(0.02)
    pytest.fail(f"the child did not publish a pid in {pid_file} within {timeout}s")


def _resolve_entry_team(invoked_name: str, explicit_team: str = "") -> subprocess.CompletedProcess[str]:
    """Call the entry point's pure team-name resolver."""
    command = f'source "$1"; resolve_team_name "$2" "$3"'
    return subprocess.run(
        ["bash", "-c", command, "bash", str(ENTRY_POINT_PATH), invoked_name, explicit_team],
        check=False,
        capture_output=True,
        text=True,
    )


SPEC = importlib.util.spec_from_file_location("ai_team_tool_under_test", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


@pytest.mark.parametrize(
    ("invoked_name", "explicit_team", "expected", "expected_status"),
    [
        ("ai-team.team_dev", "", "team_dev", 0),
        ("ai-team", "team_explicit", "team_explicit", 0),
        ("ai-team.team_dev", "team_explicit", "team_explicit", 0),
        ("ai-team.a.b", "", "b", 0),
        ("ai-team.", "", "", 1),
        ("ai-team.team dev", "", "", 2),
        ("ai-team.团队", "", "", 2),
    ],
)
def test_resolve_entry_team_name(invoked_name, explicit_team, expected, expected_status):
    """The pure resolver handles aliases, precedence, and invalid suffixes."""
    result = _resolve_entry_team(invoked_name, explicit_team)

    assert result.returncode == expected_status
    assert result.stdout.strip() == expected


def _run_entry_with_team_environment(
    tmp_path: Path,
    team_content: str | None = None,
    env_content: str | None = None,
    local_content: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a copied entry point through a team-selecting symbolic link."""
    entry_path = tmp_path / "ai-team"
    invoked_path = tmp_path / "ai-team.team_dev"
    team_path = tmp_path / "team_dev"
    bin_path = tmp_path / "bin"
    team_path.mkdir()
    bin_path.mkdir()
    shutil.copy2(ENTRY_POINT_PATH, entry_path)
    invoked_path.symlink_to(entry_path)
    if team_content is not None:
        (team_path / "team_dev.env").write_text(team_content, encoding="utf-8")
    if env_content is not None:
        (team_path / ".env").write_text(env_content, encoding="utf-8")
    if local_content is not None:
        (team_path / ".env.local").write_text(local_content, encoding="utf-8")
    command_path = bin_path / "ai_team"
    command_path.write_text(
        '#!/bin/bash\nprintf "%s|%s|%s|%s\\n" "$TOPSAILAI_TEAM_PATH" '
        '"${TEAM_SETTING-unset}" "${BASE_ONLY-unset}" "${LOCAL_ONLY-unset}"\n',
        encoding="utf-8",
    )
    command_path.chmod(0o700)
    environment = os.environ.copy()
    environment["PATH"] = f"{bin_path}{os.pathsep}{environment['PATH']}"
    for name in ("TEAM_SETTING", "BASE_ONLY", "LOCAL_ONLY"):
        environment.pop(name, None)
    return subprocess.run(
        [str(invoked_path), "work"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_entry_loads_named_team_env(tmp_path):
    """The selected team's folder-named environment file is exported."""
    result = _run_entry_with_team_environment(
        tmp_path,
        team_content="TEAM_SETTING=team-named\n",
    )

    assert result.returncode == 0
    assert result.stdout.strip() == f"{tmp_path / 'team_dev'}|team-named|unset|unset"


def test_entry_loads_team_env_and_uses_symlink_resolved_team(tmp_path):
    """The selected team's .env assignments are exported to the child process."""
    result = _run_entry_with_team_environment(
        tmp_path,
        env_content="TEAM_SETTING=base\nBASE_ONLY=from-base\n",
    )

    assert result.returncode == 0
    assert result.stdout.strip() == f"{tmp_path / 'team_dev'}|base|from-base|unset"


def test_entry_loads_environment_files_in_precedence_order(tmp_path):
    """The team's .env and .env.local values override its folder-named env values."""
    result = _run_entry_with_team_environment(
        tmp_path,
        team_content="TEAM_SETTING=team-named\n",
        env_content="TEAM_SETTING=base\nBASE_ONLY=from-base\n",
        local_content="TEAM_SETTING=local\nLOCAL_ONLY=from-local\n",
    )

    assert result.returncode == 0
    assert result.stdout.strip() == f"{tmp_path / 'team_dev'}|local|from-base|from-local"


def test_entry_ignores_absent_team_environment_files(tmp_path):
    """Missing team environment files do not block startup."""
    result = _run_entry_with_team_environment(tmp_path)

    assert result.returncode == 0
    assert result.stdout.strip() == f"{tmp_path / 'team_dev'}|unset|unset|unset"


def test_entry_stops_when_team_environment_file_fails(tmp_path):
    """A sourced team environment error prevents child-process dispatch."""
    result = _run_entry_with_team_environment(
        tmp_path,
        env_content="return 7\n",
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert "failed to load team environment file" in result.stderr



def _load_module(name: str):
    """Load a fresh plugin module so import-time tool registration is evaluated."""
    spec = importlib.util.spec_from_file_location(name, MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _success(member_id: str, task: str, timeout_seconds: float = 0):
    """Return a successful execution fixture."""
    del task, timeout_seconds
    return MODULE.AgentExecutionResult(member_id, member_id, "succeeded", f"answer-{member_id}", None, 0.01, 0)


def _enable(monkeypatch, concurrency="4"):
    """Enable parallel calls with the requested worker bound."""
    monkeypatch.setenv(MODULE.PARALLEL_ENABLED_ENV, "1")
    monkeypatch.setenv(MODULE.PARALLEL_MAX_CONCURRENCY_ENV, concurrency)


@pytest.mark.parametrize("enabled", [None, "0"])
def test_call_agents_is_not_registered_when_disabled(monkeypatch, enabled):
    """Disabled parallel-agent configuration exposes only the single-agent tool."""
    if enabled is None:
        monkeypatch.delenv(MODULE.PARALLEL_ENABLED_ENV, raising=False)
    else:
        monkeypatch.setenv(MODULE.PARALLEL_ENABLED_ENV, enabled)

    module = _load_module(f"ai_team_tool_disabled_{enabled}")

    assert "call_agents" not in module.TOOLS
    assert module.TOOLS["call_agent"] is module.call_agent
    assert callable(module.call_agents)


def test_call_agents_accepts_json_and_preserves_input_order(monkeypatch):
    """JSON requests return results in request order despite completion order."""
    _enable(monkeypatch)

    def execute(member_id, task, timeout_seconds=0):
        del task, timeout_seconds
        if member_id == "first":
            time.sleep(0.03)
        return _success(member_id, "")

    monkeypatch.setattr(MODULE, "_execute_agent", execute)
    requests = json.dumps([
        {"request_id": "a", "member_id": "first", "task": "slow"},
        {"request_id": "b", "member_id": "second", "task": "fast"},
    ])

    response = MODULE.call_agents(requests)

    assert response["status"] == "completed"
    assert [item["request_id"] for item in response["results"]] == ["a", "b"]
    assert [item["result"] for item in response["results"]] == ["answer-first", "answer-second"]


def test_call_agents_obeys_environment_concurrency_limit(monkeypatch):
    """The environment worker bound limits simultaneous executions."""
    _enable(monkeypatch, "2")
    lock = threading.Lock()
    release = threading.Event()
    active = 0
    peak = 0

    def execute(member_id, task, timeout_seconds=0):
        nonlocal active, peak
        del task, timeout_seconds
        with lock:
            active += 1
            peak = max(peak, active)
            if peak == 2:
                release.set()
        assert release.wait(1)
        time.sleep(0.01)
        with lock:
            active -= 1
        return _success(member_id, "")

    monkeypatch.setattr(MODULE, "_execute_agent", execute)
    response = MODULE.call_agents([{"member_id": f"member-{index}", "task": "work"} for index in range(4)])

    assert response["status"] == "completed"
    assert peak == 2


def test_call_agents_isolates_failures_and_allows_duplicate_members(monkeypatch):
    """One failed request does not cancel peers, including duplicate members."""
    _enable(monkeypatch)

    def execute(member_id, task, timeout_seconds=0):
        del timeout_seconds
        if task == "fail":
            return MODULE.AgentExecutionResult(member_id, member_id, "failed", None, "boom", 0.01, 1)
        return _success(member_id, task)

    monkeypatch.setattr(MODULE, "_execute_agent", execute)
    response = MODULE.call_agents([
        {"request_id": "one", "member_id": "same", "task": "ok"},
        {"request_id": "two", "member_id": "same", "task": "fail"},
    ])

    assert response["status"] == "completed_with_errors"
    assert response["summary"] == {"total": 2, "succeeded": 1, "failed": 1, "timed_out": 0}
    assert [item["status"] for item in response["results"]] == ["succeeded", "failed"]


@pytest.mark.parametrize(
    ("requested_timeout", "expected_timeout"),
    [(1800, 86400), (86400, 86400), (172800, 172800), (0, 0), (-1, 0)],
)
def test_call_agents_normalizes_default_timeout(monkeypatch, requested_timeout, expected_timeout):
    """Batch defaults use the same timeout normalization as single-agent calls."""
    observed = []
    _enable(monkeypatch)

    def execute(member_id, task, timeout_seconds=0):
        del task
        observed.append(timeout_seconds)
        return _success(member_id, "")

    monkeypatch.setattr(MODULE, "_execute_agent", execute)

    response = MODULE.call_agents([{"member_id": "one", "task": "work"}], requested_timeout)

    assert response["status"] == "completed"
    assert observed == [expected_timeout]


@pytest.mark.parametrize(
    ("item_timeout", "expected_timeout"),
    [(1800, 86400), (172800, 172800), (0, 0), (-1, 0)],
)
def test_call_agents_normalizes_item_timeout(monkeypatch, item_timeout, expected_timeout):
    """An item override is normalized independently of the batch default."""
    observed = []
    _enable(monkeypatch)

    def execute(member_id, task, timeout_seconds=0):
        del task
        observed.append(timeout_seconds)
        return _success(member_id, "")

    monkeypatch.setattr(MODULE, "_execute_agent", execute)

    response = MODULE.call_agents(
        [{"member_id": "one", "task": "work", "timeout_seconds": item_timeout}],
        172800,
    )

    assert response["status"] == "completed"
    assert observed == [expected_timeout]


@pytest.mark.parametrize("invalid_timeout", ["invalid", "NaN", "inf", "-inf", None])
def test_call_agents_rejects_invalid_default_timeout(monkeypatch, invalid_timeout):
    """Malformed batch defaults reject the batch without launching an agent."""
    _enable(monkeypatch)
    monkeypatch.setattr(MODULE, "_execute_agent", lambda *args: pytest.fail("agent launched"))

    response = MODULE.call_agents([{"member_id": "one", "task": "work"}], invalid_timeout)

    assert response["status"] == "invalid_request"
    assert "finite" in response["reason"]


@pytest.mark.parametrize("invalid_timeout", ["invalid", "NaN", "inf", "-inf", None])
def test_call_agents_rejects_invalid_item_timeout(monkeypatch, invalid_timeout):
    """Malformed item overrides return an item error without launching it."""
    _enable(monkeypatch)
    monkeypatch.setattr(MODULE, "_execute_agent", lambda *args: pytest.fail("agent launched"))

    response = MODULE.call_agents([
        {"member_id": "one", "task": "work", "timeout_seconds": invalid_timeout},
    ])

    assert response["status"] == "failed"
    assert response["results"][0]["status"] == "invalid_request"
    assert "finite" in response["results"][0]["error"]


@pytest.mark.parametrize("requests", [[], "not-json", [{"member_id": "one", "task": "x", "request_id": "same"}, {"member_id": "two", "task": "y", "request_id": "same"}]])
def test_call_agents_rejects_invalid_batches(monkeypatch, requests):
    """Malformed batch requests launch no agent."""
    _enable(monkeypatch)
    monkeypatch.setattr(MODULE, "_execute_agent", lambda *args: pytest.fail("agent launched"))

    response = MODULE.call_agents(requests)

    assert response["status"] == "invalid_request"


def test_call_agents_reports_invalid_items_but_runs_valid_peers(monkeypatch):
    """Item validation errors coexist with successful peers."""
    _enable(monkeypatch)
    monkeypatch.setattr(MODULE, "_execute_agent", _success)

    response = MODULE.call_agents([
        {"member_id": "", "task": "bad"},
        {"member_id": "valid", "task": "good"},
    ])

    assert response["status"] == "completed_with_errors"
    assert [item["status"] for item in response["results"]] == ["invalid_request", "succeeded"]


def test_call_agents_rejects_invalid_environment_concurrency(monkeypatch):
    """Invalid worker configuration is a batch validation error."""
    _enable(monkeypatch, "zero")

    response = MODULE.call_agents([{"member_id": "one", "task": "work"}])

    assert response["status"] == "invalid_request"
    assert MODULE.PARALLEL_MAX_CONCURRENCY_ENV in response["reason"]


def test_call_agent_keeps_plain_text_contract(monkeypatch):
    """The existing single-agent API continues returning plain text."""
    monkeypatch.setattr(MODULE, "get_member_id", lambda member_id: f"/team/{member_id}.member")
    monkeypatch.setattr(MODULE, "_execute_agent", _success)

    assert MODULE.call_agent("one", "work") == "answer-/team/one.member"


@pytest.mark.parametrize(
    ("requested_timeout", "expected_timeout"),
    [
        (1, 86400),
        ("86399.5", 86400),
        (86400, 86400),
        ("172800", 172800),
        (0, 0),
        (-1, 0),
    ],
)
def test_call_agent_normalizes_timeout_before_execution(monkeypatch, requested_timeout, expected_timeout):
    """Single-agent timeout normalization reaches the execution boundary."""
    observed = []
    monkeypatch.setattr(MODULE, "get_member_id", lambda member_id: f"/team/{member_id}.member")

    def execute(member_id, task, timeout_seconds=0):
        observed.append(timeout_seconds)
        return _success(member_id, task, timeout_seconds)

    monkeypatch.setattr(MODULE, "_execute_agent", execute)

    assert MODULE.call_agent("one", "work", requested_timeout) == "answer-/team/one.member"
    assert observed == [expected_timeout]


def test_call_agent_omitted_timeout_waits_indefinitely(monkeypatch):
    """The omitted timeout preserves the unlimited default."""
    observed = []
    monkeypatch.setattr(MODULE, "get_member_id", lambda member_id: f"/team/{member_id}.member")

    def execute(member_id, task, timeout_seconds=0):
        observed.append(timeout_seconds)
        return _success(member_id, task, timeout_seconds)

    monkeypatch.setattr(MODULE, "_execute_agent", execute)

    assert MODULE.call_agent("one", "work") == "answer-/team/one.member"
    assert observed == [0]


@pytest.mark.parametrize("invalid_timeout", ["invalid", "NaN", "inf", "-inf", None])
def test_call_agent_rejects_invalid_or_non_finite_timeout(monkeypatch, invalid_timeout):
    """Malformed timeout input returns a machine-readable parameter error."""
    monkeypatch.setattr(MODULE, "_execute_agent", lambda *args: pytest.fail("agent launched"))

    response = MODULE.call_agent("one", "work", invalid_timeout)

    assert response["status"] == "invalid_request"
    assert "finite" in response["reason"]


def test_call_agent_applies_minimum_to_subprocess_wait(monkeypatch, tmp_path):
    """The normalized minimum reaches the subprocess timeout API."""
    observed = []
    member_file = tmp_path / "worker.member"
    agent_file = tmp_path / "worker.agent"
    member_file.write_text("worker", encoding="utf-8")
    agent_file.write_text("#!/bin/sh\n", encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    class Process:
        """Minimal successful process double recording the wait timeout."""

        pid = 123

        def __init__(self, command, env, start_new_session):
            del command, start_new_session
            self.result_file = env["TOPSAILAI_SAVE_RESULT_TO_FILE"]
            self.completed = False

        def wait(self, timeout=None):
            observed.append(timeout)
            Path(self.result_file).write_text("done", encoding="utf-8")
            self.completed = True
            return 0

        def poll(self):
            return 0 if self.completed else None

    monkeypatch.setattr(MODULE.subprocess, "Popen", Process)

    assert MODULE.call_agent(str(member_file), "work", "1") == "done"
    assert observed == [86400]


def test_execute_agent_refuses_invalid_settings_manifest(monkeypatch, tmp_path):
    """Invalid ownership metadata fails before any member process starts."""
    member_file = tmp_path / "worker.member"
    agent_file = tmp_path / "worker.agent"
    member_file.write_text("worker", encoding="utf-8")
    agent_file.write_text("#!/bin/sh\n", encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")
    monkeypatch.setenv("TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST", "not-json")
    monkeypatch.setattr(
        MODULE.subprocess,
        "Popen",
        lambda *args, **kwargs: pytest.fail("member process started"),
    )

    result = MODULE._execute_agent(str(member_file), "work")

    assert result.status == "failed"
    assert "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST" in result.error
    assert not MODULE._ACTIVE_PROCESSES


def test_execute_agent_timeout_terminates_owned_process(monkeypatch, tmp_path):
    """A timed-out launcher is terminated and reported without a background process."""
    member_file = tmp_path / "slow.member"
    agent_file = tmp_path / "slow.agent"
    member_file.write_text("slow member", encoding="utf-8")
    agent_file.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    result = MODULE._execute_agent(str(member_file), "work", timeout_seconds=0.05)

    assert result.status == "timed_out"
    assert not MODULE._ACTIVE_PROCESSES


def test_execute_agent_reports_nonzero_exit_with_result(monkeypatch, tmp_path):
    """A result file from a failed process remains diagnostic, not successful."""
    member_file = tmp_path / "failed.member"
    agent_file = tmp_path / "failed.agent"
    member_file.write_text("failed member", encoding="utf-8")
    agent_file.write_text('#!/bin/sh\nprintf diagnostic > "$TOPSAILAI_SAVE_RESULT_TO_FILE"\nexit 7\n', encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    result = MODULE._execute_agent(str(member_file), "work")

    assert result.status == "failed"
    assert result.result == "diagnostic"
    assert result.exit_code == 7


def test_cancel_agent_process_reports_not_running_for_an_unpublished_id():
    """An id with no published process is reported instead of raising."""
    assert MODULE._cancel_agent_process("never-launched") == "not_running"


def test_cancel_agent_process_stops_the_whole_process_group(tmp_path):
    """The cancel signals the member's process group, so its children die too."""
    # A shell that starts a long-lived child proves the group is signalled: a
    # signal to the shell alone would leave the child running.
    script = tmp_path / "group.sh"
    script.write_text("#!/bin/sh\nsleep 30 &\nwait\n", encoding="utf-8")
    script.chmod(0o700)
    process = subprocess.Popen([str(script)], start_new_session=True)
    MODULE._register_running_process("group-task", process)
    try:
        outcome = MODULE._cancel_agent_process("group-task")

        assert outcome in {"signalled", "killed"}
        assert process.wait(timeout=10) is not None
    finally:
        MODULE._unregister_running_process("group-task", process)
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def test_cancel_agent_process_reports_already_exited():
    """A process that already ended is reported, not signalled again."""
    process = subprocess.Popen(["true"], start_new_session=True)
    process.wait(timeout=10)
    MODULE._register_running_process("exited-task", process)
    try:
        assert MODULE._cancel_agent_process("exited-task") == "already_exited"
    finally:
        MODULE._unregister_running_process("exited-task", process)


def test_unregister_keeps_a_newer_process_for_the_same_task_id():
    """A late unregister must not remove a newer process that reused the id."""
    older = subprocess.Popen(["true"], start_new_session=True)
    newer = subprocess.Popen(["true"], start_new_session=True)
    try:
        MODULE._register_running_process("reused-id", older)
        MODULE._register_running_process("reused-id", newer)

        MODULE._unregister_running_process("reused-id", older)

        assert MODULE._RUNNING_PROCESSES["reused-id"].process is newer
    finally:
        MODULE._unregister_running_process("reused-id", newer)
        for process in (older, newer):
            process.wait(timeout=10)


def test_execute_agent_unpublishes_its_process_when_it_finishes(monkeypatch, tmp_path):
    """A finished invocation leaves no published process behind."""
    member_file = tmp_path / "quick.member"
    agent_file = tmp_path / "quick.agent"
    member_file.write_text("quick member", encoding="utf-8")
    agent_file.write_text('#!/bin/sh\nprintf done > "$TOPSAILAI_SAVE_RESULT_TO_FILE"\n', encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    result = MODULE._execute_agent(str(member_file), "work", task_id="pool-task-1")

    assert result.status == "succeeded"
    assert "pool-task-1" not in MODULE._RUNNING_PROCESSES


def test_execute_agent_publishes_under_the_registry_key_not_the_token(monkeypatch, tmp_path):
    """The process is published under the id cancel looks up, not the member token."""
    # The pool hands the member a stripped token while cancel receives the full
    # registry id. Publishing under the token made every cancel report
    # not_running while the member kept running.
    member_file = tmp_path / "keyed.member"
    agent_file = tmp_path / "keyed.agent"
    member_file.write_text("keyed member", encoding="utf-8")
    agent_file.write_text('#!/bin/sh\nprintf done > "$TOPSAILAI_SAVE_RESULT_TO_FILE"\n', encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    observed = []
    real_register = MODULE._register_running_process

    def register(task_id, process):
        observed.append(task_id)
        real_register(task_id, process)

    monkeypatch.setattr(MODULE, "_register_running_process", register)

    MODULE._execute_agent(
        str(member_file), "work", task_id="20261130110359-1", registry_key="topsailai.123.20261130110359-1"
    )

    assert observed == ["topsailai.123.20261130110359-1"]


def test_cancel_reaches_a_process_published_under_the_registry_key(tmp_path):
    """A cancel by registry id finds the process the executor published."""
    script = tmp_path / "keyed_group.sh"
    script.write_text("#!/bin/sh\nsleep 30 &\nwait\n", encoding="utf-8")
    script.chmod(0o700)
    process = subprocess.Popen([str(script)], start_new_session=True)
    MODULE._register_running_process("topsailai.123.20261130110359-1", process)
    try:
        outcome = MODULE._cancel_agent_process("topsailai.123.20261130110359-1")

        assert outcome in {"signalled", "killed"}
        assert process.wait(timeout=10) is not None
    finally:
        MODULE._unregister_running_process("topsailai.123.20261130110359-1", process)
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def test_cancel_kills_a_grandchild_that_ignores_sigterm(tmp_path):
    """A SIGTERM-ignoring grandchild is escalated to SIGKILL, leaving no orphan."""
    # The direct child exits on SIGTERM while its child ignores it, so waiting
    # for the direct child alone would report success and leak the grandchild.
    script = tmp_path / "stubborn.py"
    script.write_text(
        "import os, signal, sys, time\n"
        "if os.fork() == 0:\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "    time.sleep(300)\n"
        "    os._exit(0)\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )
    pid_file = tmp_path / "grandchild.pid"
    process = subprocess.Popen(
        [shutil.which("python3") or "python3", str(script), str(pid_file)], start_new_session=True
    )
    MODULE._register_running_process("stubborn-task", process)
    grandchild = None
    try:
        grandchild = _wait_for_pid_file(pid_file)

        outcome = MODULE._cancel_agent_process("stubborn-task")

        assert outcome == "killed"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(grandchild, 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            pytest.fail("grandchild survived the cancel as an orphan")
    finally:
        MODULE._unregister_running_process("stubborn-task", process)
        if grandchild is not None:
            try:
                os.kill(grandchild, 9)
            except ProcessLookupError:
                pass
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def test_cancel_kills_a_grandchild_after_the_direct_child_is_reaped(tmp_path):
    """A grandchild is still killed when the direct child has already been reaped."""
    # The group id cannot be recovered once the child is reaped: os.getpgid
    # raises ProcessLookupError even though the group and its grandchild live.
    # Probing at cancel time therefore reported already_exited and leaked the
    # grandchild, so the group id must be captured at spawn time.
    script = tmp_path / "reaped.py"
    script.write_text(
        "import os, signal, sys, time\n"
        "if os.fork() == 0:\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "    open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "    time.sleep(300)\n"
        "    os._exit(0)\n"
        "os._exit(0)\n",
        encoding="utf-8",
    )
    pid_file = tmp_path / "reaped_grandchild.pid"
    process = subprocess.Popen(
        [shutil.which("python3") or "python3", str(script), str(pid_file)], start_new_session=True
    )
    MODULE._register_running_process("reaped-task", process)
    grandchild = None
    try:
        grandchild = _wait_for_pid_file(pid_file)

        # Reap the direct child first, so the group id is no longer probeable.
        process.wait(timeout=10)
        with pytest.raises(ProcessLookupError):
            os.getpgid(process.pid)

        outcome = MODULE._cancel_agent_process("reaped-task")

        assert outcome in {"signalled", "killed"}
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.kill(grandchild, 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            pytest.fail("grandchild survived the cancel as an orphan")
    finally:
        MODULE._unregister_running_process("reaped-task", process)
        if grandchild is not None:
            try:
                os.kill(grandchild, 9)
            except ProcessLookupError:
                pass
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def test_call_agents_is_registered_when_enabled(monkeypatch):
    """Enabled parallel-agent configuration exposes only the batch-agent tool."""
    monkeypatch.setenv(MODULE.PARALLEL_ENABLED_ENV, "1")

    module = _load_module("ai_team_tool_enabled")

    assert module.TOOLS["call_agents"] is module.call_agents
    assert "call_agent" not in module.TOOLS
    assert callable(module.call_agent)
    assert "environment" in module.call_agents.__doc__.lower()


def _run_entry_for_plugin_tools(
    tmp_path: Path,
    inherited: str | None,
) -> subprocess.CompletedProcess[str]:
    """Run a copied entry point and report the plugin-tool value its child receives."""
    entry_path = tmp_path / "ai-team"
    invoked_path = tmp_path / "ai-team.team_dev"
    team_path = tmp_path / "team_dev"
    bin_path = tmp_path / "bin"
    team_path.mkdir()
    bin_path.mkdir()
    shutil.copy2(ENTRY_POINT_PATH, entry_path)
    invoked_path.symlink_to(entry_path)
    command_path = bin_path / "ai_team"
    command_path.write_text(
        '#!/bin/bash\nprintf "%s\\n" "${TOPSAILAI_PLUGIN_TOOLS-unset}"\n',
        encoding="utf-8",
    )
    command_path.chmod(0o700)
    environment = os.environ.copy()
    environment["PATH"] = f"{bin_path}{os.pathsep}{environment['PATH']}"
    environment.pop("TOPSAILAI_PLUGIN_TOOLS", None)
    if inherited is not None:
        environment["TOPSAILAI_PLUGIN_TOOLS"] = inherited
    return subprocess.run(
        [str(invoked_path), "work"],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


def test_entry_appends_its_plugin_tools_to_the_inherited_value(tmp_path):
    """A caller's plugin directory survives, so its tools stay registered."""
    result = _run_entry_for_plugin_tools(tmp_path, "/caller/tools")

    assert result.returncode == 0
    assert result.stdout.strip() == f"{tmp_path / 'plugin_ai_team'};/caller/tools"


def test_entry_uses_only_its_plugin_tools_when_nothing_is_inherited(tmp_path):
    """An unset caller value leaves the entry point's own directory alone."""
    result = _run_entry_for_plugin_tools(tmp_path, None)

    assert result.returncode == 0
    assert result.stdout.strip() == str(tmp_path / "plugin_ai_team")


def test_entry_ignores_an_empty_inherited_plugin_tools(tmp_path):
    """An empty caller value must not produce a trailing separator."""
    result = _run_entry_for_plugin_tools(tmp_path, "")

    assert result.returncode == 0
    assert result.stdout.strip() == str(tmp_path / "plugin_ai_team")


def test_execute_agent_refuses_to_launch_when_cancel_arrived_first(monkeypatch, tmp_path):
    """A cancel recorded before the launch stops the member from starting."""
    # The registry already holds the flag but no process exists yet, so the
    # signal path cannot see it. Without the pre-launch check the member ran to
    # completion and the task was then recorded as cancelled.
    member_file = tmp_path / "precancel.member"
    agent_file = tmp_path / "precancel.agent"
    member_file.write_text("precancel member", encoding="utf-8")
    agent_file.write_text('#!/bin/sh\nprintf done > "$TOPSAILAI_SAVE_RESULT_TO_FILE"\n', encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")
    monkeypatch.setattr(MODULE, "_cancel_requested", lambda registry_key: True)

    launched = []
    monkeypatch.setattr(MODULE.subprocess, "Popen", lambda *a, **k: launched.append(a) or None)

    result = MODULE._execute_agent(
        str(member_file), "work", task_id="token-1", registry_key="topsailai.1.token-1"
    )

    assert result.status == "cancelled"
    assert launched == []


def test_execute_agent_stops_a_process_whose_cancel_arrived_during_launch(monkeypatch, tmp_path):
    """A cancel landing between Popen and registration still stops the member."""
    # The pre-launch check passed, then the cancel arrived before the process was
    # published, so the signal path found nothing. The flag is re-read after
    # registration and the already-started tree is stopped here.
    member_file = tmp_path / "midcancel.member"
    agent_file = tmp_path / "midcancel.agent"
    member_file.write_text("midcancel member", encoding="utf-8")
    agent_file.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
    agent_file.chmod(0o700)
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    calls = []

    def cancel_requested(registry_key):
        calls.append(registry_key)
        # False before the launch, True once the process is registered.
        return len(calls) > 1

    monkeypatch.setattr(MODULE, "_cancel_requested", cancel_requested)

    result = MODULE._execute_agent(
        str(member_file), "work", task_id="token-2", registry_key="topsailai.2.token-2"
    )

    assert result.status == "cancelled"
    assert len(calls) == 2
    assert "topsailai.2.token-2" not in MODULE._RUNNING_PROCESSES
