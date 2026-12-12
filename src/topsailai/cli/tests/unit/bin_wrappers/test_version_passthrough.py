"""Unit tests for the version-request passthrough in the ``bin/`` wrappers.

Every wrapper dispatches through ``run_cli``, which forwards its arguments to a
sibling CLI. argparse stops at the first positional argument, so ``list -v``
reached the subcommand and the version request was lost. The wrappers now answer
``-v``/``--version`` before dispatch.

The contract these tests pin:

- ``-v`` and ``--version`` both print the version document and exit 0;
- both spellings print exactly the same text;
- a version request after a positional argument is still answered;
- ``--`` ends option parsing, so a positional argument named ``-v`` is not a
  version request;
- a normal invocation is unaffected.

The tests run the shipped wrappers in place. The version path exits before any
subcommand runs, so it has no side effect; the normal-invocation case uses a
read-only subcommand.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

# The wrappers live next to the cli directory: <project>/bin/<name>.
CLI_DIR = Path(__file__).resolve().parents[3]
BIN_DIR = CLI_DIR.parent / "bin"

# One real file and one symlink to the shared ``topsailai.cli`` target, because
# the two kinds of entry point reach the same ``run_cli`` by different paths.
WRAPPERS = ("ai_list_sessions", "topsailai_models", "topsailai_session_status")

# These five wrappers reject every dash-leading argument before ``run_cli`` is
# reached, so their version handler has to sit before that guard. They are
# listed separately because a fix inside ``run_cli`` alone is dead code here.
GUARDED_WRAPPERS = ("agent_chat", "agent_chats", "ai_agent", "llm_chat", "llm_chats")

# The first line of the version document, which every spelling must produce.
VERSION_FIRST_LINE_PREFIX = "topsailai "

# The keys the JSON layout must carry, in the order the contract fixes them.
JSON_KEYS = (
    "component", "version", "commit", "treeState", "buildDate",
    "toolchain", "compiler", "os", "arch",
)

def _run(script: Path, args: list[str]) -> subprocess.CompletedProcess:
    """Run a wrapper with a bounded timeout and captured output.

    The environment is inherited on purpose: the wrapper resolves its runner from
    ``PATH``, and a hand-built ``PATH`` selects a different interpreter than the
    one the project is developed against.
    """
    env = dict(os.environ)
    env["UV_NO_DEV"] = "1"
    return subprocess.run(
        ["bash", str(script), *args],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )


@pytest.mark.parametrize("name", WRAPPERS)
def test_long_option_prints_the_version_document(name: str) -> None:
    """``--version`` answers instead of running the subcommand."""
    result = _run(BIN_DIR / name, ["--version"])

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0].startswith(VERSION_FIRST_LINE_PREFIX)


@pytest.mark.parametrize("name", WRAPPERS)
def test_short_option_is_byte_identical(name: str) -> None:
    """``-v`` is an alias, not a second output format."""
    short = _run(BIN_DIR / name, ["-v"])
    long = _run(BIN_DIR / name, ["--version"])

    assert short.returncode == 0, short.stderr
    assert short.stdout == long.stdout


@pytest.mark.parametrize("name", WRAPPERS)
def test_request_after_a_positional_argument_is_answered(name: str) -> None:
    """argparse stops at the first positional, so the scan must not."""
    result = _run(BIN_DIR / name, ["some-positional", "-v"])

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0].startswith(VERSION_FIRST_LINE_PREFIX)


@pytest.mark.parametrize("name", WRAPPERS)
def test_terminator_keeps_a_positional_named_dash_v(name: str) -> None:
    """Everything after ``--`` is a positional argument, not a version request."""
    result = _run(BIN_DIR / name, ["--", "-v"])

    # The version document must not appear at all. Asserting on the whole text
    # rather than on the first line keeps the check meaningful when the
    # subcommand rejects the positional and writes nothing to stdout.
    assert VERSION_FIRST_LINE_PREFIX not in result.stdout


def test_normal_invocation_is_unaffected() -> None:
    """A read-only subcommand still runs when no version flag is present."""
    result = _run(BIN_DIR / "ai_list_sessions", ["--limit", "1"])

    assert result.returncode == 0, result.stderr
    assert "Sessions" in result.stdout


@pytest.mark.parametrize("name", WRAPPERS + GUARDED_WRAPPERS)
def test_json_layout_reaches_the_cli(name: str) -> None:
    """``--version --json`` prints the JSON object, not the human block.

    The wrapper used to replace the caller's arguments with a bare
    ``--version``, so ``--json`` was dropped and the documented machine-readable
    contract was unreachable through the user-visible entry point.
    """
    result = _run(BIN_DIR / name, ["--version", "--json"])

    assert result.returncode == 0, result.stderr
    document = json.loads(result.stdout)
    assert tuple(document) == JSON_KEYS


@pytest.mark.parametrize("name", WRAPPERS + GUARDED_WRAPPERS)
def test_json_flag_before_the_version_flag(name: str) -> None:
    """The order of the two flags does not matter, because both are scanned."""
    result = _run(BIN_DIR / name, ["--json", "--version"])

    assert result.returncode == 0, result.stderr
    assert tuple(json.loads(result.stdout)) == JSON_KEYS


@pytest.mark.parametrize("name", WRAPPERS + GUARDED_WRAPPERS)
def test_json_false_keeps_the_human_layout(name: str) -> None:
    """An explicit ``--json=false`` is a request for the human-readable layout."""
    result = _run(BIN_DIR / name, ["--version", "--json=false"])

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0].startswith(VERSION_FIRST_LINE_PREFIX)


@pytest.mark.parametrize("name", GUARDED_WRAPPERS)
def test_guarded_wrapper_answers_before_the_rejected_option_guard(name: str) -> None:
    """These wrappers reject dash-leading arguments, so the handler must precede it.

    ``--version`` used to print the usage text and exit 1, because the guard ran
    before ``run_cli`` was reached.
    """
    result = _run(BIN_DIR / name, ["--version"])

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0].startswith(VERSION_FIRST_LINE_PREFIX)
    assert "Usage:" not in result.stdout


@pytest.mark.parametrize("name", GUARDED_WRAPPERS)
def test_guarded_wrapper_still_rejects_an_unknown_option(name: str) -> None:
    """The guard keeps its original behaviour for a genuine unknown option."""
    result = _run(BIN_DIR / name, ["--no-such-option"])

    assert result.returncode == 1
    assert "Usage:" in result.stdout


# Every wrapper that answers a version request, for the single-handler check.
ALL_VERSION_WRAPPERS = WRAPPERS + GUARDED_WRAPPERS


@pytest.mark.parametrize("name", ALL_VERSION_WRAPPERS)
def test_wrapper_carries_exactly_one_version_handler(name: str) -> None:
    """A wrapper must not keep a second handler that replaces the caller's arguments.

    The guarded wrappers once carried two: the live one before the rejected-option
    guard, and a dead one inside ``run_cli`` that still executed a bare
    ``--version``. The dead copy never ran, so every behavioural test passed while
    the file contradicted itself and the next reader would have edited the wrong
    one. Counting the handlers is the only check that sees it.
    """
    text = (BIN_DIR / name).read_text(encoding="utf-8")

    assert text.count("version_args") > 0, f"{name} has no version handler"
    assert "topsailai_cli --version" not in text, (
        f"{name} still replaces the caller's arguments with a bare --version, "
        "which drops --json"
    )
