#!/usr/bin/env python3
"""Verify that a real team launch loads every configured plugin tool.

Author: DawsonLin
Email: lin_dongsen@126.com

The check drives the real ``topsailai_agent_team`` launcher against a loopback
mock LLM server, then reads the tool definitions the agent sent in its own
completion request. A startup check such as ``--help`` proves nothing about
plugin loading, because the loader runs only when the agent builds its tool set.

The mock is mandatory: a real model would be slow, flaky, and would answer
before the observation point. See ``docs/testing/mock-llm-acceptance.md``.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

# The mock fixture lives beside the ai_team plugin tests. Resolve it from this
# file so the script carries no machine-specific absolute path.
CLI_ROOT = Path(__file__).resolve().parents[2]
FRAMEWORK_ROOT = CLI_ROOT.parent
MOCK_FIXTURE = (
    FRAMEWORK_ROOT
    / "plugins/tools/ai_team/tests/bdd/support/mock_llm_server.py"
)
LAUNCHER = FRAMEWORK_ROOT / "bin/topsailai_agent_team"


def load_mock_module():
    """Load the shared mock server fixture without importing the tests package."""
    spec = importlib.util.spec_from_file_location("mock_llm_server", MOCK_FIXTURE)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load mock fixture: {MOCK_FIXTURE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["mock_llm_server"] = module
    spec.loader.exec_module(module)
    return module


def build_child_env(endpoint: str, home: Path, task: str) -> dict:
    """Return an isolated environment whose only model is the mock server."""
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(home),
            "TOPSAILAI_HOME": str(home / ".topsailai"),
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_CACHE_HOME": str(home / "cache"),
            "TMPDIR": str(home / "tmp"),
            "OPENAI_API_KEY": "mock",
            "OPENAI_MODEL": "mock-manager",
            "OPENAI_API_BASE": endpoint,
            "OPENAI_BASE_URL": endpoint,
            "LLM_RESPONSE_STREAM": "0",
            "TOPSAILAI_USE_TOOL_CALLS": "1",
            "TOPSAILAI_AUTO_SESSION_NAME_ENABLED": "0",
            "TOPSAILAI_INPUT_PIPE_ENABLED": "0",
            "TOPSAILAI_ENABLE_SESSION_TEE_OUT": "0",
            "TOPSAILAI_TASK": task,
            "PURE_SYSTEM_PROMPT": "1",
            "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": "0",
        }
    )
    # A parent shell may export a real endpoint; the mock must win.
    env.pop("TOPSAILAI_MODEL", None)
    return env


def wait_for_request(script, timeout: float) -> dict:
    """Block until the mock has received one completion request."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = script.snapshot()
        if snapshot:
            return snapshot[0]
        time.sleep(0.1)
    raise SystemExit(
        "the agent never reached the mock LLM server; "
        "it did not start or could not build its tool set"
    )


def tool_names(request: dict) -> list[str]:
    """Return the function names the agent advertised in its request."""
    names = []
    for item in request.get("tools", []) or []:
        function = item.get("function") or {}
        name = function.get("name")
        if name:
            names.append(str(name))
    return names


def main() -> int:
    """Run one real team launch and assert the expected plugin tools loaded."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--team",
        required=True,
        help="Absolute path to the team folder to launch.",
    )
    parser.add_argument(
        "--expect",
        action="append",
        default=[],
        help="Tool name that must appear in the agent request. Repeatable.",
    )
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    mock = load_mock_module()
    script = mock.MockScript(
        [mock.MockResponse(content="ok", wire_content="topsailai.final_answer\nok")]
    )
    server = mock.MockLLMServer(script)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    with tempfile.TemporaryDirectory(prefix="verify-team-tools-") as tmp:
        home = Path(tmp) / "home"
        (home / "tmp").mkdir(parents=True, exist_ok=True)
        env = build_child_env(server.base_url, home, "reply with ok")
        process = subprocess.Popen(
            [str(LAUNCHER), "--team", args.team],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            request = wait_for_request(script, args.timeout)
            names = tool_names(request)
            print(f"model requested: {request.get('model')!r}")
            print(f"tools advertised: {len(names)}")
            for name in sorted(names):
                print(f"  {name}")
            missing = [name for name in args.expect if name not in names]
            if missing:
                print(f"FAIL missing tools: {missing}", file=sys.stderr)
                return 1
            print("PASS all expected plugin tools are loaded")
            return 0
        finally:
            try:
                os.killpg(process.pid, 15)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, 9)
                except ProcessLookupError:
                    pass
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    raise SystemExit(main())
