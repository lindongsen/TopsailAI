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

# The first line of the version document, which every spelling must produce.
VERSION_FIRST_LINE_PREFIX = "topsailai "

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
