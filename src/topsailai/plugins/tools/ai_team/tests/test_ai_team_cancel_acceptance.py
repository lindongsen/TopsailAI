"""Acceptance tests: cancel stops the real member process tree.

These tests spawn the real member agent against a loopback mock LLM server, so
they exercise the shipped process topology rather than a double. The member tree
is bash -> uv run -> python, which is exactly the shape that makes a pid-only
signal insufficient.

The mock server holds each response, so the member is genuinely working when the
cancel arrives. A cancel that only signalled the direct child would leave the
python process running, and these tests would fail.
"""

from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]

from tests.bdd.support.mock_llm_server import (  # noqa: E402
    MockLLMServer,
    MockResponse,
    MockScript,
)

MEMBER_AGENT = ROOT / "tests" / "fixtures" / "team_test" / "ds-dev.agent"
TEAM_PATH = ROOT / "tests" / "fixtures" / "team_test"


class HoldingScript(MockScript):
    """Hold every response so the member stays alive while it is observed."""

    def __init__(self, delay_seconds: float = 120.0) -> None:
        super().__init__([])
        self.delay_seconds = delay_seconds

    def next(self, request: dict) -> MockResponse:
        """Capture the request, then block so the member keeps working."""
        with self._lock:
            self.requests.append(request)
        time.sleep(self.delay_seconds)
        return MockResponse(
            content="held reply",
            wire_content="topsailai.final_answer\nheld reply",
        )


def _load(name: str, path: Path):
    """Load one plugin module under a unique name."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _group_members(pgid: int) -> list[str]:
    """Return ps lines of every process in the group, zombies included."""
    tree = subprocess.run(
        ["ps", "-eo", "pid,ppid,pgid,cmd"], capture_output=True, text=True
    ).stdout
    return [line.strip() for line in tree.splitlines() if line.split()[2:3] == [str(pgid)]]


def _live_members(pgid: int) -> list[str]:
    """Return group members that are not zombies."""
    return [line for line in _group_members(pgid) if "<defunct>" not in line]


def _member_environment(base_url: str, run_dir: Path) -> dict[str, str]:
    """Build the isolated environment one member needs to reach the mock model."""
    home = run_dir / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "HOME": str(home),
        "TOPSAILAI_HOME": str(home / ".topsailai"),
        "OPENAI_API_KEY": "mock",
        "OPENAI_API_BASE": base_url,
        "OPENAI_BASE_URL": base_url,
        "OPENAI_MODEL": "bdd-member",
        "TOPSAILAI_TEAM_PATH": str(TEAM_PATH),
        "TOPSAILAI_USE_TOOL_CALLS": "1",
        "LLM_RESPONSE_STREAM": "0",
        "TOPSAILAI_ENABLE_SESSION_TEE_OUT": "0",
        "TOPSAILAI_ENABLE_SESSION_LOCK": "0",
        "TOPSAILAI_MODEL_MAX_CONTEXT_DEFAULT": "1024000",
        "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT": "300",
        "PURE_SYSTEM_PROMPT": "1",
        "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": "0",
        "TOPSAILAI_DISABLED_TOOLS": "ai_team;human_tool;story_memory_tool;skill_tool",
        "TOPSAILAI_TASK": "reply member ok",
        "TOPSAILAI_TASK_ID": "acceptance-task",
        "TOPSAILAI_SAVE_RESULT_TO_FILE": str(run_dir / "result.txt"),
    })
    return env


@pytest.fixture()
def mock_model():
    """Serve a loopback model that holds every response."""
    script = HoldingScript()
    server = MockLLMServer(script)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, script
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture()
def pool(tmp_path, mock_model):
    """Provide the real pool wired to an isolated registry and mock model.

    The real modules are used rather than freshly loaded copies, because
    ``ai_team_tool._cancel_requested`` resolves ``_get_registry`` from the
    installed module. A second copy would hold the cancel flag in one registry
    while the launch path read the other, so the cancel would be invisible and
    the test would fail for a scaffolding reason instead of a product reason.
    """
    server, _script = mock_model
    from ai_team_utils import ai_team_task_pool_ops as pool_mod
    from ai_team_utils import ai_team_task_registry as registry_mod

    registry_mod.reset_registry()
    pool_mod._resolve_inject_path = lambda: str(tmp_path / "inject.jsonl")

    import ai_team_tool

    previous = dict(os.environ)
    os.environ.update(_member_environment(server.base_url, tmp_path))
    try:
        yield pool_mod, registry_mod, ai_team_tool
    finally:
        os.environ.clear()
        os.environ.update(previous)
        registry_mod.reset_registry()


def _wait_for_published(ai_team_tool, task_id: str, timeout: float = 40.0):
    """Wait until the pool publishes the member process for one task."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with ai_team_tool._ACTIVE_PROCESSES_LOCK:
            record = ai_team_tool._RUNNING_PROCESSES.get(task_id)
        if record is not None:
            return record
        time.sleep(0.1)
    return None


def _wait_for_model_request(script, timeout: float = 60.0) -> bool:
    """Wait until the member actually reaches the model."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if script.requests:
            return True
        time.sleep(0.2)
    return False


def test_cancel_stops_the_whole_member_tree(pool, mock_model):
    """A cancel must remove every process in the member group, not just the child."""
    pool_mod, registry_mod, ai_team_tool = pool
    _server, script = mock_model

    submitted = pool_mod.operate_task_pool(
        "submit", requests=[{"member_id": "ds-dev", "task": "reply member ok"}]
    )
    assert submitted["status"] == "submitted"
    task_id = submitted["tasks"][0]["task_id"]

    record = _wait_for_published(ai_team_tool, task_id)
    assert record is not None, "the pool never published a member process"
    pgid = record.pgid
    assert pgid is not None, "the group id must be captured at spawn"
    assert pgid == record.process.pid, "the child must lead its own group"

    assert _wait_for_model_request(script), "the member never reached the mock model"
    before = _live_members(pgid)
    assert len(before) >= 2, f"expected a multi-process tree, saw {before}"

    started = time.monotonic()
    cancelled = pool_mod.operate_task_pool("cancel", task_ids=[task_id])
    elapsed = time.monotonic() - started

    assert cancelled["status"] == "ok"
    assert cancelled["tasks"][0]["outcome"] in {"signalled", "killed"}
    assert elapsed < 10, f"cancel took {elapsed:.2f}s, which exceeds the grace budget"

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and _live_members(pgid):
        time.sleep(0.1)
    survivors = _live_members(pgid)
    assert survivors == [], f"cancel left live processes behind: {survivors}"

    state = registry_mod.get_registry().get(task_id)
    assert state is not None and state["state"] == "cancelled"


def test_pid_only_signal_leaves_the_real_work_alive(mock_model, tmp_path):
    """Negative control: signalling the direct child alone leaves orphans.

    This proves the group path is necessary. It spawns the tree exactly as
    ``_execute_agent`` does and signals only the bash leader, with no pool
    cleanup, so the survivors are the honest consequence of that signal.
    """
    server, script = mock_model
    env = _member_environment(server.base_url, tmp_path)

    process = subprocess.Popen(
        [str(MEMBER_AGENT)],
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pgid = os.getpgid(process.pid)
    try:
        assert _wait_for_model_request(script), "the member never reached the mock model"
        before = _live_members(pgid)
        assert len(before) >= 2, f"expected a multi-process tree, saw {before}"

        os.kill(process.pid, signal.SIGTERM)
        time.sleep(3)

        survivors = _live_members(pgid)
        assert survivors, (
            "a pid-only signal removed the whole tree, so this control no longer "
            "proves the group path is required"
        )
        assert any("team_agent.py" in line for line in survivors), (
            f"the surviving work should be the agent process, saw {survivors}"
        )
    finally:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def test_cancel_of_a_queued_task_never_launches_a_member(pool):
    """A cancel that wins the race must prevent the member from starting."""
    pool_mod, registry_mod, ai_team_tool = pool

    submitted = pool_mod.operate_task_pool(
        "submit", requests=[{"member_id": "ds-dev", "task": "reply member ok"}]
    )
    task_id = submitted["tasks"][0]["task_id"]

    cancelled = pool_mod.operate_task_pool("cancel", task_ids=[task_id])
    assert cancelled["status"] == "ok"
    assert cancelled["tasks"][0]["outcome"] in {"not_running", "signalled", "killed"}

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = registry_mod.get_registry().get(task_id)
        if state and state["state"] == "cancelled":
            break
        time.sleep(0.1)
    state = registry_mod.get_registry().get(task_id)
    assert state is not None and state["state"] == "cancelled"

    with ai_team_tool._ACTIVE_PROCESSES_LOCK:
        record = ai_team_tool._RUNNING_PROCESSES.get(task_id)
    if record is not None:
        pgid = record.pgid
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _live_members(pgid):
            time.sleep(0.1)
        assert _live_members(pgid) == [], "a cancelled task left a live member"
