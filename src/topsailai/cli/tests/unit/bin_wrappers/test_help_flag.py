"""Unit tests for the ``-h``/``--help`` handling of the agent launch wrappers.

Five wrappers in ``bin/`` share one argument guard: ``ai_agent``, ``agent_chat``,
``agent_chats``, ``llm_chat`` and ``llm_chats``. Before this contract existed,
every dash-leading argument was rejected with exit status 1, so ``-h`` printed
the usage text but reported failure and could not be used as a help request.

The contract these tests pin:

- a single ``-h`` or ``--help`` argument prints the usage text and exits 0;
- both spellings print exactly the same text, because one function owns it;
- any other dash-leading argument still prints the usage text and exits 1;
- ``-h`` combined with another argument is not a help request, because the
  requirement is a single argument;
- ``-`` keeps its stdin meaning and never takes the help path.

The help and rejection cases run the shipped wrapper in place, because both
paths exit before the sandbox helper is sourced and therefore have no side
effect. The ``-`` case needs a probe copy, because reaching the launch line is
the assertion and the real launch line would start an agent.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

# The wrappers live next to the cli directory: <project>/bin/<name>.
CLI_DIR = Path(__file__).resolve().parents[3]
BIN_DIR = CLI_DIR.parent / "bin"

# Every wrapper that shares the task-argument guard.
WRAPPERS = ("ai_agent", "agent_chat", "agent_chats", "llm_chat", "llm_chats")

# The launch line of each wrapper, replaced by a probe in the ``-`` test.
LAUNCH_LINES = {
    "ai_agent": "DEBUG=${DEBUG} run_cli AgentReAct ${task_options} ${ext_options}",
    "agent_chat": 'run_cli agent_chat "${task} ${task_ex}"',
    "agent_chats": 'DEBUG=1 run_cli agent_chats "${task} ${task_ex}"',
    "llm_chat": 'run_cli llm_chat "${task} ${task_ex}"',
    "llm_chats": 'run_cli llm_chats "${task} ${task_ex}"',
}

PROBE = 'echo "PROBE_REACHED_LAUNCH"'


def _run(script: Path, args: list[str], stdin_text: str = "") -> subprocess.CompletedProcess:
    """Run a wrapper with a bounded timeout and captured output."""
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        input=stdin_text,
        timeout=30,
    )


def _probe_wrapper(tmp_path: Path, name: str) -> Path:
    """Copy a real wrapper and swap its launch line for a probe."""
    source = (BIN_DIR / name).read_text(encoding="utf-8")
    lines = source.splitlines()
    launch = LAUNCH_LINES[name]
    replaced = 0
    for index, line in enumerate(lines):
        if line.strip() == launch:
            lines[index] = PROBE
            replaced += 1
    assert replaced == 1, f"{name}: launch line not found exactly once"

    target = tmp_path / name
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.chmod(0o755)
    return target


@pytest.mark.parametrize("name", WRAPPERS)
@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_single_help_flag_prints_usage_and_exits_zero(name: str, flag: str) -> None:
    """A lone help flag is a successful help request, not a rejected option."""
    result = _run(BIN_DIR / name, [flag])

    assert result.returncode == 0, result.stderr
    assert f"Usage: {name} [TASK]" in result.stdout
    assert "Example:" in result.stdout


@pytest.mark.parametrize("name", WRAPPERS)
def test_help_spellings_print_identical_text(name: str) -> None:
    """Both spellings must share one definition, so their output cannot drift."""
    short = _run(BIN_DIR / name, ["-h"])
    long = _run(BIN_DIR / name, ["--help"])

    assert short.returncode == 0
    assert long.returncode == 0
    assert short.stdout == long.stdout


@pytest.mark.parametrize("name", WRAPPERS)
def test_other_option_still_rejects_with_usage(name: str) -> None:
    """An unknown option keeps the original behaviour: usage text and exit 1."""
    result = _run(BIN_DIR / name, ["-x"])

    assert result.returncode == 1
    assert f"Usage: {name} [TASK]" in result.stdout


@pytest.mark.parametrize("name", WRAPPERS)
def test_help_flag_with_extra_argument_is_not_a_help_request(name: str) -> None:
    """The requirement is a single argument, so a second argument rejects it."""
    result = _run(BIN_DIR / name, ["-h", "extra"])

    assert result.returncode == 1
    assert f"Usage: {name} [TASK]" in result.stdout


@pytest.mark.parametrize("name", WRAPPERS)
def test_stdin_marker_does_not_take_the_help_path(tmp_path: Path, name: str) -> None:
    """``-`` means "read the task from stdin" and must still reach the launch."""
    script = _probe_wrapper(tmp_path, name)

    result = _run(script, ["-"], stdin_text="task from stdin\n")

    assert result.returncode == 0, result.stderr
    assert "PROBE_REACHED_LAUNCH" in result.stdout
    assert "Usage:" not in result.stdout
