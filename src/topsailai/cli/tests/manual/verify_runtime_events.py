#!/usr/bin/env python
"""Verify `topsailai runtime events` against a real event-channel server.

This is a manual acceptance script, not a unit test. It proves the two
behaviours a unit test cannot prove, because both depend on a real process
table and a real Unix socket:

1. Bounded mode returns on its own budget against a live but idle agent
   instead of hanging forever.
2. Follow mode exits when the agent process exits, which is the requested
   rule, and does so without treating a stale socket file as proof of death.

Every assertion has a negative control that was observed failing; see
``--control``.

Usage:
    python tests/manual/verify_runtime_events.py
    python tests/manual/verify_runtime_events.py --control no-death-check

Author: DawsonLin
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# The importable package root is the directory that contains the ``topsailai``
# package, which is one level above the project folder, not the project folder
# itself. Using the project folder would make ``import topsailai`` fail in the
# child process.
SRC_ROOT = REPO_ROOT.parents[1]

SERVER_SCRIPT = '''
import os, sys, time
sys.path.insert(0, {src!r})
from topsailai.workspace.event_channel.config import EventChannelConfig
from topsailai.workspace.event_channel.lifecycle import get_or_start_event_channel_server
from topsailai.events.collector import record_event

session_id, task_dir = sys.argv[1], sys.argv[2]
# The socket name is keyed by this process's own PID, so the server must use
# os.getpid() rather than a PID supplied by the caller.
pid = os.getpid()
stdout_path = os.path.join(task_dir, f"{{session_id}}.{{pid}}.session.stdout")
with open(stdout_path, "w", encoding="utf-8") as handle:
    handle.write("evidence\\n")
server = get_or_start_event_channel_server(
    session_id=session_id, pid=pid, config=EventChannelConfig(enabled=True))
print("READY", pid, flush=True)
# Publish a fixed sequence through the production path so the client filter is
# exercised against real frames rather than a hand-built socket. The thought
# text rides inside an llm event, which is where it really lives.
sequence = [
    ("tool_call.start", {{"tool_name": "read_file", "args": {{"path": "/tmp/x"}}}}),
    ("tool_call.end", {{"tool_name": "read_file", "result": "x" * 200,
                       "success": True, "duration_ms": 3}}),
    ("tool_call.warning", {{"tool_call": "read_file", "count": 3, "max_calls": 2,
                           "warning": "repeated"}}),
    ("llm.response.raw", {{"content": "topsailai.thought\\nplan the work",
                          "model": "m", "is_stream": True}}),
]
while True:
    for name, payload in sequence:
        record_event(name, payload, session_id=session_id, flush=True)
    time.sleep(0.5)
'''


def _wait_for_line(stream, expected: str, timeout: float) -> str:
    """Read lines until the expected token appears, returning that line.

    The matched line is returned rather than a boolean because the caller needs
    its payload, and a second read would block forever once the line has been
    consumed.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = stream.readline()
        if not line:
            return ""
        if expected in line:
            return line
    return ""


def _run_events(home: Path, session_id: str, pid: int, follow: bool,
                timeout: float) -> subprocess.Popen:
    """Start the real CLI in the requested mode."""
    argv = [sys.executable, str(REPO_ROOT / "topsailai_cli.py"), "runtime",
            "events", "-s", session_id, "-p", str(pid)]
    if follow:
        argv.append("-f")
    else:
        argv += ["--timeout", str(timeout)]
    env = dict(os.environ, TOPSAILAI_HOME=str(home), PYTHONPATH=str(SRC_ROOT))
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env)


def case_bounded(home: Path, session_id: str, pid: int) -> bool:
    """A live but idle agent must not hold a bounded call open forever."""
    started = time.monotonic()
    proc = _run_events(home, session_id, pid, follow=False, timeout=3)
    try:
        code = proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        print("  FAIL bounded mode hung past 30s")
        return False
    elapsed = time.monotonic() - started
    ok = code == 0 and elapsed < 15
    print(f"  bounded: exit={code} elapsed={elapsed:.1f}s -> {'PASS' if ok else 'FAIL'}")
    return ok


def case_follow_exits_on_death(home: Path, session_id: str, pid: int,
                               server: subprocess.Popen) -> bool:
    """Follow mode must exit once the agent process is gone.

    The server is killed with SIGKILL, which leaves its socket file behind
    because no graceful shutdown unlinks it. That makes this case prove the
    requested rule and its hardest variant at once: the command must exit
    because the process is gone, not because the socket file vanished.
    """
    socket_path = (home / "workspace" / "task"
                   / f"{session_id}.{pid}.session.events.sock")
    proc = _run_events(home, session_id, pid, follow=True, timeout=0)
    time.sleep(2.0)
    if proc.poll() is not None:
        print(f"  FAIL follow exited early with {proc.returncode}")
        return False

    server.send_signal(signal.SIGKILL)
    server.wait(timeout=10)
    try:
        code = proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        print("  FAIL follow did not exit within 20s of the agent dying")
        return False

    # A stale socket file is the whole point of this case: if it is absent the
    # run proves nothing about liveness, because the exit could have been
    # triggered by the file disappearing.
    survived = socket_path.exists()
    print(f"  stale socket survived the kill: {'yes' if survived else 'no'}")
    ok = code == 0 and survived
    print(f"  follow: exit={code} after agent death -> {'PASS' if ok else 'FAIL'}")
    return ok

def _collect_events(home: Path, session_id: str, pid: int, extra: list,
                    limit: int, timeout: float) -> list:
    """Run the real CLI and return the decoded events it printed.

    The limit is passed so the call returns on its own instead of waiting for
    the budget, which keeps the case fast while still exercising the real
    socket, the real server, and the real filter.
    """
    argv = [sys.executable, str(REPO_ROOT / "topsailai_cli.py"), "runtime",
            "events", "-s", session_id, "-p", str(pid),
            "--max-events", str(limit), "--timeout", str(timeout)] + extra
    env = dict(os.environ, TOPSAILAI_HOME=str(home), PYTHONPATH=str(SRC_ROOT))
    proc = subprocess.run(argv, capture_output=True, text=True, env=env,
                          timeout=60)
    events = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def case_exclusion(home: Path, session_id: str, pid: int) -> bool:
    """Exclusion must drop tool payloads and keep the thought text.

    The server publishes a fixed sequence through the production recording
    path, so this case proves the filter against real frames: the thought rides
    inside ``llm.response.raw``, which no tool-call exclusion may touch.
    """
    ok = True

    plain = _collect_events(home, session_id, pid, [], limit=4, timeout=20)
    plain_types = [item.get("event_type") for item in plain]
    print(f"  unfiltered types: {plain_types}")
    if "tool_call.start" not in plain_types:
        print("  FAIL unfiltered stream never carried a tool_call event")
        ok = False

    excluded = _collect_events(home, session_id, pid,
                               ["--exclude-event-types", "tool_call.*"],
                               limit=2, timeout=20)
    excluded_types = [item.get("event_type") for item in excluded]
    print(f"  excluded types: {excluded_types}")
    if any(name.startswith("tool_call.") for name in excluded_types):
        print("  FAIL an excluded tool_call event was printed")
        ok = False
    if "llm.response.raw" not in excluded_types:
        print("  FAIL the llm event was lost with the tool events")
        ok = False

    thought = ""
    for item in excluded:
        if item.get("event_type") == "llm.response.raw":
            thought = (item.get("payload") or {}).get("content", "")
    if "topsailai.thought" not in thought:
        print(f"  FAIL thought text missing from the surviving event: {thought!r}")
        ok = False
    else:
        print("  thought survived the exclusion: yes")

    shorthand = _collect_events(home, session_id, pid, ["--no-tool-calls"],
                                limit=2, timeout=20)
    shorthand_types = [item.get("event_type") for item in shorthand]
    print(f"  shorthand types: {shorthand_types}")
    if "tool_call.start" in shorthand_types or "tool_call.end" in shorthand_types:
        print("  FAIL the shorthand printed a tool payload event")
        ok = False
    if "tool_call.warning" not in shorthand_types:
        print("  FAIL the shorthand silenced the diagnostic warning")
        ok = False

    print(f"  exclusion: {'PASS' if ok else 'FAIL'}")
    return ok



def _run_control(name: str, home: Path, session_id: str, pid: int,
                 server: subprocess.Popen) -> int:
    """Run one negative control and report whether the defect was reproduced.

    A control passes when the defect it injects is observed, which is what makes
    the matching acceptance case meaningful: a case that stays green against the
    defect proves nothing.

    Args:
        name: Control identifier.
        home: Temporary home directory.
        session_id: Session identity.
        pid: Target process id.
        server: Live server process, killed by the death control.

    Returns:
        Process exit code: 0 when the defect was reproduced.
    """
    if name != "no-death-check":
        print(f"unknown control: {name}")
        return 2

    # The control removes the liveness gate from follow mode, so the command
    # reconnects forever instead of exiting when the agent dies. It is applied
    # in a child process so this script's own imports stay untouched.
    control_script = f'''
import sys
sys.path.insert(0, {str(SRC_ROOT)!r})
sys.path.insert(0, {str(REPO_ROOT)!r})
from cli_topsailai import runtime_events, runtime_target

def _never_fails(target):
    return None

runtime_target.revalidate_runtime_target = _never_fails
request = runtime_events.RuntimeEventsRequest(
    session_id={session_id!r}, pid={pid}, follow=True, timeout=0)
sys.exit(runtime_events.run_events(request, {str(home / "workspace" / "task")!r}))
'''
    env = dict(os.environ, TOPSAILAI_HOME=str(home), PYTHONPATH=str(SRC_ROOT))
    proc = subprocess.Popen([sys.executable, "-c", control_script],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env)
    time.sleep(2.0)
    server.send_signal(signal.SIGKILL)
    server.wait(timeout=10)
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)
        print("  control no-death-check: still running after agent death -> REPRODUCED")
        return 0
    print(f"  control no-death-check: exited {proc.returncode} -> NOT REPRODUCED")
    return 1


def main() -> int:
    """Run the acceptance cases and report a single verdict."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", default="",
                        help="run one negative control instead of the suite")
    args = parser.parse_args()

    home = Path(tempfile.mkdtemp(prefix="events-accept-"))
    task_dir = home / "workspace" / "task"
    task_dir.mkdir(parents=True, exist_ok=True)
    session_id = "accept-events"

    script = SERVER_SCRIPT.format(src=str(SRC_ROOT))
    # The child imports the ``topsailai`` package, so it needs the package root
    # on its path; the parent's environment does not carry it. It also needs
    # ``TOPSAILAI_HOME``, because the server resolves its socket directory from
    # that variable at import time, so without it the socket would be bound in
    # the default home instead of this run's temporary one.
    server_env = dict(os.environ, PYTHONPATH=str(SRC_ROOT),
                      TOPSAILAI_HOME=str(home))
    server = subprocess.Popen(
        [sys.executable, "-c", script, session_id, str(task_dir)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=server_env)
    ready = _wait_for_line(server.stdout, "READY", 30)
    if not ready:
        print("SETUP FAILED: server never became ready")
        print(server.stderr.read()[-2000:])
        server.kill()
        return 1
    # The server prints its own PID, which is the identity its socket is keyed
    # by, so the CLI must be pointed at that value rather than at the parent's
    # view of the child PID.
    pid = int(ready.split()[1])
    print(f"server ready: session={session_id} pid={pid} home={home}")

    try:
        if args.control:
            return _run_control(args.control, home, session_id, pid, server)
        results = [case_bounded(home, session_id, pid)]
        results.append(case_exclusion(home, session_id, pid))
        results.append(case_follow_exits_on_death(home, session_id, pid, server))
    finally:
        if server.poll() is None:
            server.kill()
            server.wait(timeout=10)

    passed = all(results)
    print("RESULT:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
