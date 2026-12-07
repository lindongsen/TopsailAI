#!/usr/bin/env python3
"""Manual test for a confined agent driven through a real terminal.

Usage:
    python tests/manual/test_confinement_real_scenario.py

Why this test exists
--------------------
The BDD scenarios drive the helper with a probe command, so they prove the
resolution order and the kernel boundary but never start a real agent. This
script runs the real ``bin/agent_chats`` entry point inside tmux with a real
TTY, a real OpenAI-compatible provider, and confinement enabled, then types a
message the way an operator would.

Only the model service is mocked. Everything else is the production path: the
wrapper, the pnut launcher, the chat loop, the session store, the tool registry
and the terminal.

What it proves
--------------
1. The confined agent reaches the provider and answers a typed message.
2. The agent process really is confined: bounded uid_map, one capability,
   seccomp active, no-new-privs set.
3. A write outside the mounted area is refused from inside the agent's own
   mount namespace, and the host file is not created.
4. A write inside the workspace succeeds, so the confinement is a boundary and
   not a blanket denial.
5. A second turn works, so confinement does not break multi-turn state.

How the timing is made deterministic
-----------------------------------
Readiness is polled from the pane log rather than slept on, and the provider is
queried for its request count rather than assumed. The tmux session name carries
the process id so two runs cannot collide.

Why the environment comes from a startup script
-----------------------------------------------
This host runs tmux 3.0a, which has no ``new-session -e``. The environment is
therefore exported by a script that tmux executes, which also keeps the launch
command free of quoting hazards.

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

TMUX_SESSION = f"confinement-real-{os.getpid()}"
SESSION_ID = f"manual-confinement-{os.getpid()}"
FIRST_ANSWER = "CONFINED-TURN-ONE"
SECOND_ANSWER = "CONFINED-TURN-TWO"
PROMPT_WAIT_SECONDS = 90.0
TURN_WAIT_SECONDS = 90.0


def _reply(text: str) -> str:
    """Return a valid formatted final answer for the mock provider."""
    return json.dumps([{"step_name": "final_answer", "raw_text": text}])


def _start_provider():
    """Start the mock provider with one canned answer per turn."""
    first = _reply(FIRST_ANSWER)
    second = _reply(SECOND_ANSWER)
    server = create_server(
        MockServerConfig(
            port=0,
            reply=first,
            stream_chunks=(first,),
            request_body_capacity=8,
            complete_response_replies=(first, second),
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


def _wait_for(predicate, timeout: float, description: str) -> bool:
    """Poll a predicate until it holds or the timeout expires."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.25)
    print(f"TIMEOUT waiting for: {description}")
    return False


def _child_env(port: int, run_dir: str) -> dict:
    """Return the child environment pointing at the mock provider."""
    base_url = f"http://127.0.0.1:{port}/v1"
    return {
        "OPENAI_API_BASE": base_url,
        "OPENAI_BASE_URL": base_url,
        "OPENAI_API_KEY": "mock-manual",
        "OPENAI_MODEL": "topsailai-manual-confinement",
        "TOPSAILAI_MODEL_SETTINGS": "",
        "TOPSAILAI_INTERACTIVE_MODE": "1",
        "TOPSAILAI_CHAT_MULTI_LINE": "0",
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
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": _PROJECT_ROOT,
        "TOPSAILAI_PWD": run_dir,
        "DEBUG": "0",
        "PYTHONPATH": f"{_PROJECT_ROOT}:{os.path.dirname(_PROJECT_ROOT)}",
    }


def _write_start_script(run_dir: str, port: int) -> str:
    """Write the script tmux executes, which exports the environment itself."""
    lines = ["#!/bin/bash", "set -u", f'cd "{_PROJECT_ROOT}"']
    for key, value in _child_env(port, run_dir).items():
        lines.append(f"export {key}={json.dumps(value)}")
    lines.append(f'export PATH="{_PROJECT_ROOT}/bin:$PATH"')
    lines.append(f'exec "{_PROJECT_ROOT}/bin/agent_chats"')
    path = os.path.join(run_dir, "start.sh")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    os.chmod(path, 0o755)
    return path


def _pane_pid() -> int | None:
    """Return the pid of the shell tmux started for the pane."""
    result = _tmux("list-panes", "-t", TMUX_SESSION, "-F", "#{pane_pid}")
    if result.returncode != 0:
        return None
    text = result.stdout.strip()
    return int(text) if text.isdigit() else None


def _descendants(root: int) -> list[int]:
    """Return every descendant of a pid, read from /proc."""
    children: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "r", encoding="utf-8", errors="replace") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            parent = int(fields[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(parent, []).append(int(entry))

    found: list[int] = []
    stack = list(children.get(root, []))
    while stack:
        pid = stack.pop()
        found.append(pid)
        stack.extend(children.get(pid, []))
    return found


def _uid_map_count(pid: int) -> str:
    """Return the third field of a process uid_map, or an empty string."""
    try:
        with open(f"/proc/{pid}/uid_map", "r", encoding="utf-8") as handle:
            fields = handle.read().split()
        return fields[2] if len(fields) >= 3 else ""
    except OSError:
        return ""


def _status_field(pid: int, name: str) -> str:
    """Return one field from a process status file, or an empty string."""
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith(f"{name}:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def _find_agent_pid() -> int | None:
    """Return the confined agent process, identified by a bounded uid_map."""
    pane = _pane_pid()
    if pane is None:
        return None
    for pid in _descendants(pane):
        count = _uid_map_count(pid)
        if count and count != "4294967295":
            return pid
    return None


def _nsenter(pid: int, command: str) -> subprocess.CompletedProcess:
    """Run a shell command inside a process mount namespace."""
    return subprocess.run(
        ["nsenter", "-t", str(pid), "-m", "--", "/bin/sh", "-c", command],
        capture_output=True,
        text=True,
        timeout=30,
    )


def main() -> int:
    """Run the manual scenario and report each assertion."""
    if shutil.which("tmux") is None:
        print("SKIP: tmux is not installed")
        return 1
    if shutil.which("nsenter") is None:
        print("SKIP: nsenter is not installed")
        return 1

    pnut = os.path.join(
        os.environ.get("TOPSAILAI_HOME", os.path.expanduser("~/.topsailai")), "bin", "pnut"
    )
    if not (os.access(pnut, os.X_OK) or shutil.which("pnut")):
        print("SKIP: pnut is not installed in {TOPSAILAI_HOME}/bin or on PATH")
        return 1

    run_dir = os.path.join(_PROJECT_ROOT, ".tmp", f"confinement-real-{os.getpid()}")
    os.makedirs(run_dir, exist_ok=True)
    pane_log = os.path.join(run_dir, "pane.log")
    outside = f"/etc/topsailai-confinement-{os.getpid()}"

    server, thread = _start_provider()
    port = server.server_port
    failures: list[str] = []
    try:
        _tmux("kill-session", "-t", TMUX_SESSION)
        start = _write_start_script(run_dir, port)
        created = _tmux(
            "new-session", "-d", "-s", TMUX_SESSION, "-x", "200", "-y", "50",
            f"bash {start} 2>&1 | tee {pane_log}",
        )
        if created.returncode != 0:
            print("FAIL: could not create tmux session:", created.stderr)
            return 1

        def prompt_ready() -> bool:
            try:
                with open(pane_log, "r", encoding="utf-8", errors="replace") as handle:
                    return "Your Turn" in handle.read()
            except OSError:
                return False

        if not _wait_for(prompt_ready, PROMPT_WAIT_SECONDS, "input prompt"):
            print("PANE:\n" + open(pane_log, encoding="utf-8", errors="replace").read())
            return 1

        agent_pid = _find_agent_pid()
        if agent_pid is None:
            failures.append("no confined agent process found under the pane")
        else:
            print("AGENT_PID:", agent_pid)
            count = _uid_map_count(agent_pid)
            print("UID_MAP_COUNT:", count)
            if count == "4294967295" or not count:
                failures.append("the agent uid_map is not bounded, so it is not confined")

            cap_eff = _status_field(agent_pid, "CapEff")
            cap_bnd = _status_field(agent_pid, "CapBnd")
            print("CAP_EFF:", cap_eff, "CAP_BND:", cap_bnd)
            if cap_eff != "0000000000000002":
                failures.append(f"expected only CAP_DAC_OVERRIDE, got CapEff {cap_eff}")
            if cap_bnd != "0000000000000002":
                failures.append(f"expected a bounded capability set, got CapBnd {cap_bnd}")

            if _status_field(agent_pid, "NoNewPrivs") != "1":
                failures.append("NoNewPrivs is not set on the agent")
            if _status_field(agent_pid, "Seccomp") != "2":
                failures.append("seccomp is not filtering the agent")

            refused = _nsenter(agent_pid, f"touch {outside}")
            print("OUTSIDE_WRITE_RC:", refused.returncode, refused.stderr.strip())
            if refused.returncode == 0:
                failures.append("a write outside the mounted area succeeded")
            if os.path.exists(outside):
                failures.append(f"the host file {outside} was created")

            # nsenter starts in the namespace root, not in the workspace, so the
            # inside probe must name an absolute path. A relative path would be
            # resolved against "/" and fail with ENOENT, which reads as a refused
            # write and would make the boundary look stricter than it is.
            inside_path = os.path.join(_PROJECT_ROOT, ".tmp", "confinement-inside-ok")
            inside = _nsenter(agent_pid, f"touch {inside_path}")
            print("INSIDE_WRITE_RC:", inside.returncode, inside.stderr.strip())
            if inside.returncode != 0:
                failures.append("a write inside the workspace was refused")
            if os.path.exists(inside_path):
                os.remove(inside_path)
                print("DELETED", inside_path)

        _tmux("send-keys", "-t", TMUX_SESSION, "first confined request", "Enter")

        def first_answer() -> bool:
            try:
                with open(pane_log, "r", encoding="utf-8", errors="replace") as handle:
                    return FIRST_ANSWER in handle.read()
            except OSError:
                return False

        if not _wait_for(first_answer, TURN_WAIT_SECONDS, "first answer"):
            failures.append("the first turn produced no answer")

        state = _provider_state(port)
        print("TOTAL_REQUESTS_AFTER_TURN_ONE:", state.get("total_requests"))
        if state.get("total_requests", 0) < 1:
            failures.append("the confined agent never reached the provider")

        if not _wait_for(prompt_ready, TURN_WAIT_SECONDS, "prompt after the first turn"):
            failures.append("the session did not return to the prompt")

        _tmux("send-keys", "-t", TMUX_SESSION, "second confined request", "Enter")

        def second_answer() -> bool:
            try:
                with open(pane_log, "r", encoding="utf-8", errors="replace") as handle:
                    return SECOND_ANSWER in handle.read()
            except OSError:
                return False

        if not _wait_for(second_answer, TURN_WAIT_SECONDS, "second answer"):
            failures.append("the second turn produced no answer")

        state = _provider_state(port)
        print("TOTAL_REQUESTS_AFTER_TURN_TWO:", state.get("total_requests"))
        if state.get("total_requests", 0) < 2:
            failures.append("the second turn did not reach the provider")

        bodies = state.get("request_bodies") or []
        if len(bodies) >= 2:
            second_body = (bodies[1].get("body") or {})
            messages = second_body.get("messages") or []
            if not messages:
                failures.append("the second request carried no messages")
            else:
                last_text = json.dumps(messages[-1])
                if "second confined request" not in last_text:
                    failures.append("the second request does not carry the typed message")

        with open(pane_log, "r", encoding="utf-8", errors="replace") as handle:
            pane = handle.read()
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
        if os.path.exists(outside):
            os.remove(outside)
            print("DELETED", outside)
        if os.path.isdir(run_dir):
            shutil.rmtree(run_dir)
            print("DELETED", run_dir)

    if failures:
        print("FAILURES:")
        for item in failures:
            print(" -", item)
        return 1
    print("PASS: the confined agent answered two typed turns and refused an outside write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
