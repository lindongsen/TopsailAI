"""Acceptance tests: a running subagent is stoppable through the CLI.

`tools/subagent_tool.call_assistant` runs the subagent as a thread inside the
calling process, so the process itself is the only stoppable unit. These tests
spawn that process against a loopback mock LLM server, confirm the CLI discovers
it as a task row, and confirm `runtime stop` ends it.

The mock server holds every response, so the subagent is genuinely working when
the stop arrives. A stop that could not see the `.task.stdout` kind would report
`target_not_found`, and these tests would fail.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
# plugins/tools/ai_team -> the topsailai package root, derived so the suite runs
# from any checkout instead of one machine's absolute path.
TOPSAILAI_SRC = ROOT.parents[2]
CLI_DIR = TOPSAILAI_SRC / "cli"
PYTHON = Path(sys.executable)

from tests.bdd.support.mock_llm_server import (  # noqa: E402
    MockLLMServer,
    MockResponse,
    MockScript,
)

SESSION = "subagent-acceptance"


class HoldingScript(MockScript):
    """Hold every response so the subagent stays alive while it is observed."""

    def __init__(self, delay_seconds: float = 120.0) -> None:
        super().__init__([])
        self.delay_seconds = delay_seconds

    def next(self, request: dict) -> MockResponse:
        """Capture the request, then block so the subagent keeps working."""
        with self._lock:
            self.requests.append(request)
        time.sleep(self.delay_seconds)
        return MockResponse(
            content="held reply",
            wire_content="topsailai.final_answer\nheld reply",
        )


def _runner_source() -> str:
    """Return the child program that drives one subagent call."""
    return f'''
import importlib.util
import os
import sys
from pathlib import Path

AI_TEAM = Path({str(ROOT)!r})
TOPSAILAI_SRC = Path({str(TOPSAILAI_SRC)!r})
sys.path.insert(0, str(AI_TEAM))
sys.path.insert(0, str(TOPSAILAI_SRC))

from tools.subagent_tool import call_assistant

print("runner pid=" + str(os.getpid()), flush=True)
call_assistant("work forever")
'''


def _runner_environment(base_url: str, run_dir: Path) -> dict[str, str]:
    """Build the isolated environment the subagent process needs."""
    home = run_dir / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "HOME": str(home),
        "TMPDIR": str(run_dir / "tmp"),
        "TOPSAILAI_HOME": str(home / ".topsailai"),
        "OPENAI_API_KEY": "mock",
        "OPENAI_API_BASE": base_url,
        "OPENAI_BASE_URL": base_url,
        "OPENAI_MODEL": "bdd-subagent",
        "TOPSAILAI_USE_TOOL_CALLS": "1",
        "LLM_RESPONSE_STREAM": "0",
        "TOPSAILAI_SESSION_ID": SESSION,
        "SESSION_ID": SESSION,
        "TOPSAILAI_AUTO_SESSION_NAME_ENABLED": "0",
        "TOPSAILAI_MODEL_MAX_CONTEXT_DEFAULT": "1024000",
        "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT": "300",
        "PURE_SYSTEM_PROMPT": "1",
        "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": "0",
        "TOPSAILAI_DISABLED_TOOLS": "human_tool;story_memory_tool;skill_tool",
        "TOPSAILAI_PRINT_ENABLED": "0",
        "TOPSAILAI_ENABLE_SESSION_TEE_OUT": "0",
        "TOPSAILAI_INPUT_PIPE_ENABLED": "0",
    })
    (run_dir / "tmp").mkdir(parents=True, exist_ok=True)
    return env


def _cli(home: Path, *args: str) -> subprocess.CompletedProcess:
    """Run one CLI command against the isolated home."""
    env = os.environ.copy()
    env["TOPSAILAI_HOME"] = str(home)
    return subprocess.run(
        [str(PYTHON), "topsailai_cli.py", *args],
        cwd=str(CLI_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _wait_for_task_stdout(task_dir: Path, timeout: float = 40.0) -> Path:
    """Wait until the subagent publishes its task stdout file."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = sorted(task_dir.glob("*.task.stdout"))
        if found:
            return found[0]
        time.sleep(0.2)
    raise AssertionError(f"no task stdout appeared under {task_dir}")


def _wait_for_model_request(script: MockScript, timeout: float = 40.0) -> None:
    """Wait until the mock model has answered at least one request."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if script.snapshot():
            return
        time.sleep(0.2)
    raise AssertionError("the subagent never reached the mock model")


def _alive(pid: int) -> bool:
    """Return whether the process still exists."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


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
def running_subagent(mock_model, tmp_path):
    """Start one real subagent process and stop it when the test ends."""
    server, script = mock_model
    run_dir = tmp_path / "subagent"
    run_dir.mkdir(parents=True, exist_ok=True)
    env = _runner_environment(server.base_url, run_dir)
    process = subprocess.Popen(
        [str(PYTHON), "-c", _runner_source()],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    task_dir = run_dir / "home" / ".topsailai" / "workspace" / "task"
    try:
        _wait_for_task_stdout(task_dir)
        _wait_for_model_request(script)
        yield {"process": process, "run_dir": run_dir, "task_dir": task_dir, "script": script}
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def test_one_process_writes_exactly_one_task_stdout(running_subagent):
    """A subagent reuses its task id, so one process owns one task stdout."""
    task_dir = running_subagent["task_dir"]
    files = sorted(task_dir.glob("*.task.stdout"))
    assert len(files) == 1, f"expected one task stdout, found {[p.name for p in files]}"
    assert f".{running_subagent['process'].pid}." in files[0].name


def test_cli_discovers_the_running_subagent_as_a_task_row(running_subagent):
    """The CLI must report the subagent as a live task row, not as absent."""
    home = running_subagent["run_dir"] / "home" / ".topsailai"
    result = _cli(home, "workspace", "list", "--json")
    assert result.returncode == 0, result.stderr
    document = json.loads(result.stdout)
    rows = [item for item in document["items"] if item["pid"] == running_subagent["process"].pid]
    assert len(rows) == 1, f"expected one row for the subagent, got {document['items']}"
    row = rows[0]
    assert row["is_task"] is True
    assert row["status"] == "running"


def test_runtime_stop_ends_the_running_subagent(running_subagent):
    """`runtime stop -p` must end the subagent process it verified."""
    process = running_subagent["process"]
    home = running_subagent["run_dir"] / "home" / ".topsailai"
    assert _alive(process.pid)

    result = _cli(home, "runtime", "stop", "-s", SESSION, "-p", str(process.pid), "--json")
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["ok"] is True
    assert receipt["delivery_state"] == "signal_sent"
    assert receipt["pid"] == process.pid

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        time.sleep(0.1)
    assert process.poll() is not None, "the subagent survived the stop"


def test_runtime_stop_all_ends_the_running_subagent(running_subagent):
    """`runtime stop --all` must end every verified instance of the session."""
    process = running_subagent["process"]
    home = running_subagent["run_dir"] / "home" / ".topsailai"
    assert _alive(process.pid)

    result = _cli(home, "runtime", "stop", "-s", SESSION, "--all", "--json")
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["ok"] is True

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        time.sleep(0.1)
    assert process.poll() is not None, "the subagent survived the batch stop"
