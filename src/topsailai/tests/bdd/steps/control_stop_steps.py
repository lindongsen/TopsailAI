"""Real control-channel stop steps. Author: DawsonLin.

The ``stop`` action ends the responding process with ``os._exit``, so it cannot
be exercised inside the pytest process without killing the test run. Every
scenario therefore drives a real ``ControlServer`` in its own child process over
a real Unix domain socket, and asserts the exit from outside. No step replaces
the handler, the server, the transport, or the exit primitive.
"""

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

WORKSPACE = Path(__file__).resolve().parents[3]
CHILD = WORKSPACE / "tests/bdd/support/control_stop_child.py"

logger = logging.getLogger("tests.bdd.control_stop")


def _wait_until(predicate, timeout: float = 20.0, interval: float = 0.02) -> None:
    """Block until *predicate* is true, failing with a bounded budget."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("condition was not reached within the scenario budget")


def _exchange(socket_path: Path, action: str, payload: dict, request_id: str) -> dict:
    """Send one real JSONL frame and read the correlated response to EOF."""
    request = {"request_id": request_id, "action": action, "payload": payload}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5)
        client.connect(str(socket_path))
        client.sendall(json.dumps(request).encode("utf-8") + b"\n")
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as reader:
            frame = reader.readline(65536)
            assert frame.endswith(b"\n"), frame
            response = json.loads(frame)
            # A stop response shuts the write side down, so the client must see a
            # clean end of stream rather than a reset or a second frame.
            assert reader.read(1) == b""
    assert response["request_id"] == request_id
    return response


def _kill_owned_process(process: subprocess.Popen) -> None:
    """Kill and reap one exact scenario-owned process group."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
        logger.info("killed leaked stop BDD child: pid=[%s]", process.pid)


@pytest.fixture
def stop_state(bdd_tmp_path):
    """Own the child process, socket, and temporary tree for one scenario."""
    sentinel = bdd_tmp_path / "unrelated.txt"
    sentinel.write_text("keep", encoding="utf-8")
    state = SimpleNamespace(
        tmp_path=bdd_tmp_path,
        session_id="bdd-stop",
        socket_path=bdd_tmp_path / "stop.sock",
        ready_path=bdd_tmp_path / "ready.json",
        process=None,
        child_pid=None,
        responses={},
    )
    try:
        yield state
    finally:
        if state.process is not None:
            _kill_owned_process(state.process)
        assert sentinel.read_text(encoding="utf-8") == "keep"


@given(parsers.parse('a stop control server with session "{session}"'))
def stop_server(stop_state, session):
    """Start the real control server in its own process and wait for readiness."""
    state = stop_state
    state.session_id = session
    request = {
        "socket_path": str(state.socket_path),
        "session_id": session,
        "task_folder": str(state.tmp_path),
        "ready_path": str(state.ready_path),
    }
    request_path = state.tmp_path / "request.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")

    home = state.tmp_path / "home"
    home.mkdir()
    env = {
        key: os.environ[key]
        for key in ("PATH", "LANG", "LD_LIBRARY_PATH")
        if key in os.environ
    }
    env.update(
        HOME=str(home),
        TOPSAILAI_HOME=str(home),
        TMPDIR=str(state.tmp_path),
        PYTHONPATH=os.pathsep.join(
            [
                str(WORKSPACE),
                str(WORKSPACE.parent),
                str(WORKSPACE / "cli"),
            ]
        ),
        PYTHONDONTWRITEBYTECODE="1",
        TOPSAILAI_EVENTS_ENABLED="0",
        TOPSAILAI_AUTO_SESSION_NAME_ENABLED="0",
        TOPSAILAI_DISABLE_ROOT_LOGGER_CONFIG="1",
        NO_COLOR="1",
    )
    log_path = state.tmp_path / "child.log"
    with log_path.open("w") as log:
        state.process = subprocess.Popen(
            [sys.executable, str(CHILD), str(request_path)],
            cwd=str(state.tmp_path),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    state.log_path = log_path

    def _ready() -> bool:
        """Report readiness only after the child published its own identity."""
        if state.process.poll() is not None:
            raise AssertionError(
                "the stop child exited before readiness:\n"
                + log_path.read_text(encoding="utf-8")
            )
        return state.ready_path.exists() and state.socket_path.exists()

    _wait_until(_ready)
    state.child_pid = json.loads(state.ready_path.read_text(encoding="utf-8"))["pid"]
    assert state.child_pid == state.process.pid


@when("the operator requests stop without confirmation")
def request_stop_without_confirmation(stop_state):
    """Send one real stop request that carries no confirmation."""
    state = stop_state
    state.responses["stop"] = _exchange(
        state.socket_path, "stop", {}, "stop-dry"
    )


@when("the operator requests stop with confirmation")
def request_stop_with_confirmation(stop_state):
    """Send one real stop request that explicitly confirms the exit."""
    state = stop_state
    state.responses["stop"] = _exchange(
        state.socket_path, "stop", {"confirm": True}, "stop-confirmed"
    )


@when("the operator requests stop with a non-empty payload")
def request_stop_with_payload(stop_state):
    """Send one real stop request that carries an unexpected payload."""
    state = stop_state
    state.responses["stop"] = _exchange(
        state.socket_path, "stop", {"delay": 5}, "stop-payload"
    )


@when("the operator requests stop with an ambiguous confirmation")
def request_stop_with_ambiguous_confirmation(stop_state):
    """Send one real stop request whose confirmation is not a boolean."""
    state = stop_state
    state.responses["stop"] = _exchange(
        state.socket_path, "stop", {"confirm": "yes"}, "stop-ambiguous"
    )


@when("the operator requests heartbeat on the same server")
def request_heartbeat(stop_state):
    """Send one real heartbeat to prove the server still serves."""
    state = stop_state
    state.responses["heartbeat"] = _exchange(
        state.socket_path, "heartbeat", {}, "hb-after-stop"
    )


@then("the client receives a dry run response")
def dry_run_response(stop_state):
    """Require a preview that names the target and confirms nothing happened."""
    state = stop_state
    response = state.responses["stop"]
    assert response["status"] == "ok", response
    result = response["result"]
    assert result["state"] == "dry_run"
    assert result["confirmed"] is False
    assert result["action"] == "stop"
    assert result["session_id"] == state.session_id
    assert result["pid"] == state.child_pid
    # A preview must not carry the internal exit instruction.
    assert "terminate_process" not in response


@then("the client receives an accepted stop response")
def accepted_stop(stop_state):
    """Require an ok response that names the stop state and the target."""
    state = stop_state
    response = state.responses["stop"]
    assert response["status"] == "ok", response
    result = response["result"]
    assert result["state"] == "stop_requested"
    assert result["action"] == "stop"
    assert result["session_id"] == state.session_id
    assert result["pid"] == state.child_pid
    # The internal exit instruction must never reach the wire.
    assert "terminate_process" not in response


@then("the server process exits without running cleanup")
def process_exits(stop_state):
    """Require a real exit and the on-disk scene an abnormal exit leaves."""
    state = stop_state
    state.process.wait(timeout=20)
    assert state.process.returncode == 0, state.log_path.read_text(encoding="utf-8")
    # ``os._exit`` skips ``atexit``, so the registered ``stop`` cleanup never
    # runs and the socket file survives. That leftover is the evidence that the
    # exit was forced rather than graceful.
    assert state.socket_path.exists()


@then("the client receives an invalid payload rejection")
def rejected_payload(stop_state):
    """Require a stable rejection token instead of a silent acceptance."""
    state = stop_state
    response = state.responses["stop"]
    assert response["status"] == "error", response
    assert response["error"] == "invalid_payload"
    assert "result" not in response


@then("the heartbeat response is accepted")
def heartbeat_accepted(stop_state):
    """Require the server to keep serving after a rejected stop."""
    state = stop_state
    response = state.responses["heartbeat"]
    assert response["status"] == "ok", response


@then("a confirmed stop is still accepted afterwards")
def confirmed_stop_still_accepted(stop_state):
    """Require the rejection to be selective rather than a blanket refusal.

    Without this step a rejection scenario also passes on a handler that refuses
    every payload, which is exactly the behaviour before confirmation existed.
    Sending a valid confirmed stop afterwards proves the rejection targeted the
    malformed payload and not the action itself.
    """
    state = stop_state
    response = _exchange(
        state.socket_path, "stop", {"confirm": True}, "stop-after-reject"
    )
    assert response["status"] == "ok", response
    assert response["result"]["state"] == "stop_requested"
    assert response["result"]["confirmed"] is True


@then("the server process is still alive")
def process_alive(stop_state):
    """Require the child to survive a request that was not a valid stop."""
    state = stop_state
    assert state.process.poll() is None
    os.kill(state.child_pid, 0)
