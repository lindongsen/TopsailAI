"""Unit tests for the ``bin/llm_chat`` and ``bin/llm_chats`` print default.

Both wrappers must export ``TOPSAILAI_PRINT_ENABLED=0`` when the variable is not
configured, so framework display output stays off for these two commands. The
default must not overwrite a configured value, and an explicitly empty value
counts as configured, because the core reader treats a present empty value as a
configured one rather than as an absent one.

Each test runs the real wrapper file. Only the final launch line is replaced
with a probe, so the assertions cover the shipped shell logic instead of a
duplicated copy of it, and no chat process is started.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

# The wrappers live next to the cli directory: <project>/bin/<name>.
CLI_DIR = Path(__file__).resolve().parents[3]
BIN_DIR = CLI_DIR.parent / "bin"

ENV_KEY = "TOPSAILAI_PRINT_ENABLED"

PROBE = (
    'python3 -c "import os;'
    "print('present=%s value=%r' % ("
    "'TOPSAILAI_PRINT_ENABLED' in os.environ,"
    " os.environ.get('TOPSAILAI_PRINT_ENABLED')))"
    '"'
)


def _probe_wrapper(tmp_path: Path, name: str) -> Path:
    """Copy the real wrapper and swap its launch line for a probe."""
    source = (BIN_DIR / name).read_text(encoding="utf-8")
    lines = source.splitlines()
    replaced = 0
    for index, line in enumerate(lines):
        if line.startswith(f"run_cli {name} "):
            lines[index] = PROBE
            replaced += 1
    assert replaced == 1, f"{name} launch line not found exactly once"

    target = tmp_path / name
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.chmod(0o755)
    return target


def _run(script: Path, env: dict) -> str:
    """Run the probe wrapper with a clean print environment."""
    base = {
        key: value
        for key, value in os.environ.items()
        if key not in (ENV_KEY, "SESSION_ID", "TOPSAILAI_SESSION_ID")
    }
    base.update(env)
    result = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        env=base,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize("name", ["llm_chat", "llm_chats"])
def test_wrapper_defaults_print_enabled_to_zero(tmp_path: Path, name: str) -> None:
    """An unset variable must reach the CLI as ``0``."""
    script = _probe_wrapper(tmp_path, name)

    assert _run(script, {}) == "present=True value='0'"


@pytest.mark.parametrize("name", ["llm_chat", "llm_chats"])
def test_wrapper_preserves_configured_value(tmp_path: Path, name: str) -> None:
    """A configured value must be passed through unchanged."""
    script = _probe_wrapper(tmp_path, name)

    assert _run(script, {ENV_KEY: "1"}) == "present=True value='1'"


@pytest.mark.parametrize("name", ["llm_chat", "llm_chats"])
def test_wrapper_preserves_explicit_empty_value(tmp_path: Path, name: str) -> None:
    """An empty value counts as configured and must not be replaced."""
    script = _probe_wrapper(tmp_path, name)

    assert _run(script, {ENV_KEY: ""}) == "present=True value=''"
