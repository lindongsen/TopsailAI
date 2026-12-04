#!/usr/bin/env python3
"""Manual test for auto-continue on a pending injected message.

Usage:
    python tests/manual/test_auto_continue_on_injected_message.py

Why this test exists
--------------------
The BDD scenarios drive ``AgentChat._run()`` in-process with ``input_message``
patched, so they prove the loop decision but never exercise a real terminal.
This script runs the real ``topsailai_agent_chats`` CLI inside tmux with a real
TTY, a real input pipe, and a real OpenAI-compatible provider, then injects a
``btw`` message while the first turn is still running.

What it proves
--------------
1. The first turn finishes and the session does **not** block at the prompt.
2. A second provider request arrives with no human input typed.
3. The second request carries the injected payload and does not replay the first.
4. The operator sees the auto-continue warning in the pane.

How the timing is made deterministic
------------------------------------
The provider delays the first completion by ``FIRST_TURN_DELAY`` seconds, so the
injection lands while turn 1 is still executing. Without that delay the turn can
finish before the injection and the check would legitimately find nothing
pending, which is the Case B race documented as a known limitation.

The CLI is launched directly with ``tmux new-session -e`` so the child inherits
the environment at exec time. Setting the environment after creation does not
reach an already-running process, and sending the command as keystrokes races
with the shell's own startup.

Exit status is 0 only when every assertion passes.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from tests.mock.llm_mock_server import MockServerConfig, create_server

TMUX_SESSION = "auto-continue-manual"
SESSION_ID = "manual-auto-continue"
INJECTED_SENTINEL = "BTW-MANUAL-SENTINEL"
FIRST_TURN_DELAY = 6.0
INJECT_AFTER_SECONDS = 2.0
PROMPT_WAIT_SECONDS = 40.0
TURN_WAIT_SECONDS = 30.0


def _reply() -> str:
    """Return a valid formatted final answer for the mock provider."""
    return json.dumps([{"step_name": "final_answer", "raw_text": "TURN-ANSWER"}])


def _start_provider():
    """Start the mock provider with a slow first completion."""
    reply = _reply()
    server = create_server(
        MockServerConfig(
            port=0,
            reply=reply,
            stream_chunks=(reply,),
            request_body_capacity=8,
            complete_response_delays=(FIRST_TURN_DELAY,),
        )
    )
    thread = threading.Thread(target=server.serve_forever, name="manual-provider", daemon=True)
    thread.start()
    return server, thread


def _provider_state(port: int) -> dict:
    """Read the provider's request counters and captured bodies."""
    url = f"http://127.0.0.1:{port}/debug/state"
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


def _tmux(*args: str) -> subprocess.CompletedProcess:
    """Run one tmux command and return its result."""
    return subprocess.run(["tmux", *args], capture_output=True, text=True, timeout=30)


def _capture() -> str:
    """Return the current pane content."""
    return _tmux("capture-pane", "-p", "-S", "-3000", "-t", TMUX_SESSION).stdout


def _wait_for(predicate, timeout: float, description: str) -> bool:
    """Poll a predicate until it holds or the timeout expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.25)
    print(f"TIMEOUT waiting for: {description}")
    return False


def _child_env(port: int) -> dict:
    """Return the child environment pointing at the mock provider."""
    base_url = f"http://127.0.0.1:{port}/v1"
    return {
        "OPENAI_API_BASE": base_url,
        "OPENAI_BASE_URL": base_url,
        "OPENAI_API_KEY": "mock-manual",
        "OPENAI_MODEL": "topsailai-manual-auto-continue",
        "TOPSAILAI_MODEL_SETTINGS": "",
        "TOPSAILAI_INTERACTIVE_MODE": "1",
        "TOPSAILAI_INPUT_PIPE_ENABLED": "1",
        "TOPSAILAI_AUTO_CONTINUE_ON_INJECT_MESSAGE": "1",
        "TOPSAILAI_SESSION_ID": SESSION_ID,
        "SESSION_ID": SESSION_ID,
        "LLM_RESPONSE_STREAM": "0",
        "TOPSAILAI_USE_TOOL_CALLS": "0",
        "TOPSAILAI_USE_TOOL_CALLS_MODEL_PREFIXES": "",
        "TOPSAILAI_LLM_RESPONSE_EVENTS_ENABLED": "0",
        "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT": "0",
        "TOPSAILAI_NEED_SYMBOL_FOR_ANSWER": "0",
        "TOPSAILAI_ENABLE_SESSION_LOCK": "0",
        "TOPSAILAI_PRINT_TOOL_STAT": "0",
        "TOPSAILAI_AUTO_SESSION_NAME_ENABLED": "0",
        "DEBUG": "0",
        "PYTHONPATH": f"{_PROJECT_ROOT}:{os.path.dirname(_PROJECT_ROOT)}",
    }


def _inject(message: str, port: int) -> subprocess.CompletedProcess:
    """Append one injected message through the real CLI command."""
    script = os.path.join(_PROJECT_ROOT, "cli", "topsailai_session_add_agent2llm_message.py")
    env = dict(os.environ)
    env.update(_child_env(port))
    return subprocess.run(
        [sys.executable, script, "-s", SESSION_ID, "-m", message],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


def main() -> int:
    """Run the manual scenario and report each assertion."""
    if shutil.which("tmux") is None:
        print("SKIP: tmux is not installed")
        return 1

    server, thread = _start_provider()
    port = server.server_port
    failures = []
    try:
        _tmux("kill-session", "-t", TMUX_SESSION)
        cli = os.path.join(_PROJECT_ROOT, "cli", "topsailai_agent_chats.py")
        launch = ["new-session", "-d", "-s", TMUX_SESSION, "-x", "200", "-y", "50"]
        for key, value in _child_env(port).items():
            launch.extend(["-e", f"{key}={value}"])
        launch.extend([sys.executable, cli])

        created = _tmux(*launch)
        if created.returncode != 0:
            print("FAIL: could not create tmux session:", created.stderr)
            return 1

        if not _wait_for(lambda: "Your Turn" in _capture(), PROMPT_WAIT_SECONDS, "input prompt"):
            print("PANE:\n" + _capture())
            return 1

        _tmux("send-keys", "-t", TMUX_SESSION, "first request", "Enter")
        time.sleep(INJECT_AFTER_SECONDS)

        injected = _inject(INJECTED_SENTINEL, port)
        print("INJECT exit:", injected.returncode, injected.stdout.strip(), injected.stderr.strip())

        def two_requests() -> bool:
            try:
                return _provider_state(port).get("total_requests", 0) >= 2
            except Exception:
                return False

        if not _wait_for(two_requests, TURN_WAIT_SECONDS, "second provider request"):
            failures.append("no second request arrived without human input")

        state = _provider_state(port)
        bodies = state.get("request_bodies") or []
        print("TOTAL_REQUESTS:", state.get("total_requests"))
        if len(bodies) >= 2:
            # History legitimately carries the first request, so the replay check
            # must inspect the LAST message of the second request. Asserting on
            # the whole body would fail on correct behaviour, because the
            # conversation history is supposed to contain the earlier turn.
            second_body = (bodies[1].get("body") or {})
            second_messages = second_body.get("messages") or []
            last = second_messages[-1] if second_messages else {}
            last_text = json.dumps(last)
            if INJECTED_SENTINEL not in last_text:
                failures.append("second request does not carry the injected payload as its last message")
            if "first request" in last_text:
                failures.append("second request replays the first request as its last message")
        else:
            failures.append("provider captured fewer than two request bodies")

        pane = _capture()
        if "Injected message detected" not in pane:
            failures.append("auto-continue warning missing from the pane")
        if "TURN-ANSWER" not in pane:
            failures.append("first turn answer missing from the pane")

        print("=" * 72)
        print("PANE TAIL:")
        print("\n".join(pane.splitlines()[-40:]))
        print("=" * 72)
    finally:
        _tmux("kill-session", "-t", TMUX_SESSION)
        server.shutdown()
        try:
            server.stop_handlers(timeout=5)
        finally:
            server.server_close()
            thread.join(timeout=5)

    if failures:
        print("FAILURES:")
        for item in failures:
            print(" -", item)
        return 1
    print("PASS: the session continued on its own and carried the injected payload")
    return 0


if __name__ == "__main__":
    sys.exit(main())
