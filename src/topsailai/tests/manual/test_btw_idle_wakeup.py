#!/usr/bin/env python3
"""Manual test for the idle wakeup in ``input_from_pipe``.

Author: DawsonLin

Usage:
    python tests/manual/test_btw_idle_wakeup.py

Why this test exists
--------------------
The unit tests drive ``input_from_pipe`` with a real FIFO but no terminal, so
they never spawn the terminal helper and never observe a real typing state. The
BDD scenarios patch ``input_message``, so they prove the loop decision without a
terminal either. This script imports the public method directly and runs it
inside a real tmux pane, so a real helper process is spawned and a real
keystroke is what the helper reports. No agent, no session, no LLM.

What it proves
--------------
1. A payload arriving while the wait is idle wakes the wait.
2. A human mid-line suppresses the wakeup and the typed line arrives intact.
3. Typing that stops lets the wakeup resume.
4. A caller-supplied timeout keeps raising ``TimeoutError`` and never calls the
   wakeup callback.

How the timing is made deterministic
------------------------------------
Each case announces its payload from a separate thread after a fixed delay, so
the payload lands while the wait is already blocked. The payload is announced
through a flag file rather than through the input FIFO, because writing to the
FIFO would make the pipe branch return it as a human message before any wakeup
decision runs, which is a different code path.

The typing case keeps the line **unsubmitted** while the payload arrives.
Measured: pressing Enter immediately made the case pass even with the typing
guard removed, because the line was already delivered before the payload
existed, so the guard was never consulted. The keys are therefore typed first,
held for longer than the payload delay, and only then submitted.

Why the pane is captured with ``capture-pane`` and never with a shell pipe
-------------------------------------------------------------------------
Readline only enters its editing mode when stdout is a terminal, so
``readline.get_line_buffer()`` stays empty when stdout is redirected. Piping the
driver's output through ``tee`` therefore makes the helper report idle forever
and the typing case fails for a harness reason, not a product reason. Measured
on this host: with stdout piped, both the signal handler and the polling thread
saw an empty line buffer; in a real pane both saw the partial line. Capture the
pane instead of redirecting the driver.

Exit status is 0 only when every case passes.
"""

import os
import subprocess
import sys
import threading
import time

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_SOURCE_ROOT = os.path.dirname(_PROJECT_ROOT)
for _path in (_PROJECT_ROOT, _SOURCE_ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

TMUX_SESSION = "btw-idle-wakeup-manual"
TYPED_LINE = "HUMAN-TYPED-LINE"
WORK_DIR = os.path.join(_PROJECT_ROOT, ".tmp", "manual-btw")
PIPE_PATH = os.path.join(WORK_DIR, "input.pipe")
PAYLOAD_FLAG = os.path.join(WORK_DIR, "payload.ready")

CASES = ("idle", "typing", "typing_stop", "timeout")

PAYLOAD_DELAYS = {"idle": 0.5, "typing": 0.5, "typing_stop": 1.5, "timeout": 0.0}


def _tmux(*args: str) -> subprocess.CompletedProcess:
    """Run one tmux command and return its result."""
    return subprocess.run(
        ["tmux", *args], capture_output=True, text=True, timeout=30
    )


def _pane() -> str:
    """Return the recorded pane content, not the terminal scrollback."""
    return _tmux("capture-pane", "-p", "-S", "-3000", "-t", TMUX_SESSION).stdout


def _payload_waiting() -> bool:
    """Return whether the sender has announced a payload.

    The real callback probes the message source for a pending payload. This
    script models that with a flag file, so the wakeup happens because a payload
    exists rather than because the callback always says yes.
    """
    return os.path.exists(PAYLOAD_FLAG)


def _announce_payload_later(delay: float) -> threading.Thread:
    """Announce a pending payload after a delay, on its own channel."""

    def announcer():
        time.sleep(delay)
        with open(PAYLOAD_FLAG, "w", encoding="utf-8") as flag:
            flag.write("ready")

    thread = threading.Thread(target=announcer, daemon=True)
    thread.start()
    return thread


def _report(name: str, **fields) -> None:
    """Print one machine-readable outcome line."""
    parts = " ".join(f"{key}={value}" for key, value in fields.items())
    print(f"RESULT case={name} {parts}", flush=True)


def _run_case(name: str, delay: float, timeout: float | None = None) -> None:
    """Drive one case and report its outcome.

    The callback records every invocation so the report can show whether the
    wakeup decision ran at all. A case that never calls the callback proves
    nothing about suppression, so the count is part of the evidence.
    """
    from topsailai.utils.input_tool import InputWakeup, input_from_pipe

    calls = []

    def on_idle():
        calls.append(time.monotonic())
        return _payload_waiting()

    _announce_payload_later(delay)
    started = time.monotonic()
    try:
        message = input_from_pipe(
            PIPE_PATH,
            timeout=timeout,
            on_idle=on_idle,
            idle_interval=0.2,
            cleanup_pipe=True,
        )
        elapsed = time.monotonic() - started
        _report(
            name,
            woke="False",
            calls=len(calls),
            delivered=repr(message),
            elapsed=f"{elapsed:.2f}",
        )
    except InputWakeup:
        elapsed = time.monotonic() - started
        _report(
            name,
            woke="True",
            calls=len(calls),
            elapsed=f"{elapsed:.2f}",
        )
    except TimeoutError:
        elapsed = time.monotonic() - started
        _report(
            name,
            raised="True",
            calls=len(calls),
            elapsed=f"{elapsed:.2f}",
        )


def _driver_main(case: str) -> int:
    """Run one case inside the pane and print its result line."""
    os.makedirs(WORK_DIR, exist_ok=True)
    for path in (PIPE_PATH, PAYLOAD_FLAG):
        if os.path.exists(path):
            os.unlink(path)
    print(f"READY case={case}", flush=True)
    _run_case(
        case,
        PAYLOAD_DELAYS[case],
        timeout=1.0 if case == "timeout" else None,
    )
    return 0


def _parse_result(pane: str, case: str) -> dict:
    """Extract the ``RESULT`` fields for one case from the pane text.

    The marker is searched anywhere in the line, not only at its start. When the
    wakeup fires mid-line the helper's echo and the result share one line, for
    example ``HUMAN-TYPED-LINERESULT case=typing woke=True``. Requiring the
    marker at the start made that case report "no RESULT line was recorded",
    which reads as a broken harness instead of the real defect: the wait woke
    while the human was typing.
    """
    marker = f"RESULT case={case} "
    for line in pane.splitlines():
        index = line.find(marker)
        if index == -1:
            continue
        fields = {}
        for token in line[index + len(marker):].split():
            key, _, value = token.partition("=")
            fields[key] = value
        return fields
    return {}


def _wait_for_result(case: str, limit: float) -> dict:
    """Poll the pane until the case reports, or fail after ``limit``.

    The driver needs several seconds: it waits for the payload delay, then for
    the wakeup decision. A shorter window records only ``READY`` and reports a
    missing result, which reads as a product failure.
    """
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        fields = _parse_result(_pane(), case)
        if fields:
            return fields
        time.sleep(0.2)
    return {}


def _send_keys(case: str) -> None:
    """Type the case's keystrokes into the pane.

    The typing case must keep the line unsubmitted while the payload arrives,
    otherwise the wait returns a normal message and the typing guard is never
    consulted. The ``typing_stop`` case clears the line with Ctrl+U, which
    returns the helper to the idle state without submitting anything.
    """
    if case == "typing":
        time.sleep(0.3)
        _tmux("send-keys", "-t", TMUX_SESSION, TYPED_LINE)
        time.sleep(1.2)
        _tmux("send-keys", "-t", TMUX_SESSION, "Enter")
    elif case == "typing_stop":
        time.sleep(0.3)
        _tmux("send-keys", "-t", TMUX_SESSION, "HALF-TYPED-THEN-DELETED")
        time.sleep(0.6)
        _tmux("send-keys", "-t", TMUX_SESSION, "C-u")


def _check(case: str, fields: dict) -> list:
    """Return the list of failed expectations for one case."""
    if not fields:
        return ["no RESULT line was recorded"]

    failures = []
    if case == "idle":
        if fields.get("woke") != "True":
            failures.append(f"expected a wakeup, got woke={fields.get('woke')}")
        if int(fields.get("calls", "0")) < 1:
            failures.append("the wakeup callback never ran")
    elif case == "typing":
        if fields.get("woke") != "False":
            failures.append(f"the wait woke while the human was typing: {fields}")
        if TYPED_LINE not in fields.get("delivered", ""):
            failures.append(
                f"the typed line was not delivered intact: {fields.get('delivered')}"
            )
    elif case == "typing_stop":
        if fields.get("woke") != "True":
            failures.append(
                f"the wakeup did not resume after typing stopped: {fields}"
            )
    elif case == "timeout":
        if fields.get("raised") != "True":
            failures.append(f"expected TimeoutError, got {fields}")
        if int(fields.get("calls", "0")) != 0:
            failures.append(
                "the wakeup callback ran even though the caller set a timeout"
            )
    return failures


def _run_one(case: str) -> list:
    """Create a pane, drive one case, and return its failures."""
    _tmux("kill-session", "-t", TMUX_SESSION)
    created = _tmux(
        "new-session",
        "-d",
        "-s",
        TMUX_SESSION,
        "-x",
        "200",
        "-y",
        "50",
    )
    if created.returncode != 0:
        return [f"could not create the tmux session: {created.stderr.strip()}"]

    driver = os.path.abspath(__file__)
    command = (
        f"cd {_PROJECT_ROOT} && "
        f"PYTHONPATH={_PROJECT_ROOT}:{_SOURCE_ROOT} "
        f"{sys.executable} {driver} --case {case}"
    )
    _tmux("send-keys", "-t", TMUX_SESSION, command, "Enter")

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if f"READY case={case}" in _pane():
            break
        time.sleep(0.2)

    _send_keys(case)
    fields = _wait_for_result(case, limit=20)
    _tmux("kill-session", "-t", TMUX_SESSION)
    return _check(case, fields)


def main() -> int:
    """Run every case in its own pane and report the verdict."""
    if len(sys.argv) == 3 and sys.argv[1] == "--case":
        return _driver_main(sys.argv[2])

    if subprocess.run(
        ["sh", "-c", "command -v tmux"], capture_output=True
    ).returncode != 0:
        print("SKIP: tmux is not installed")
        return 0

    os.makedirs(WORK_DIR, exist_ok=True)
    failed = 0
    for case in CASES:
        failures = _run_one(case)
        if failures:
            failed += 1
            print(f"FAIL case={case}")
            for failure in failures:
                print(f"  - {failure}")
        else:
            print(f"PASS case={case}")

    print(f"SUMMARY passed={len(CASES) - failed} failed={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
