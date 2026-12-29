"""Prove that unbounded commands are refused before the CLI is launched.

Two command classes never return on their own: the streaming forms (`logs -f`,
`events -f`) and a foreground launch (`workspace agent` / `workspace resume`
without `-b`). A tool call that launched either would block until the timeout
and then leave the child running. These tests install a stub CLI that records
whether it was started, so the assertion is about the child never running.
"""

import json
import stat
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PLUGIN_ROOT / "plugin_ai_tool"

for _path in (PLUGIN_ROOT, SRC_ROOT):
    _entry = str(_path)
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from plugin_ai_tool import ai_tool  # noqa: E402


MARKER_SCRIPT = """#!/usr/bin/env python3
import json
import os
import sys

marker = os.environ.get("AI_TOOL_MARKER")
if marker:
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(sys.argv[1:]))
print(json.dumps({"ok": True}))
"""


@pytest.fixture()
def marker_cli(tmp_path, monkeypatch):
    """Install a stub CLI that records its own launch into a marker file."""
    cli_path = tmp_path / "marker-cli"
    cli_path.write_text(MARKER_SCRIPT, encoding="utf-8")
    cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    marker = tmp_path / "launched.json"
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", str(cli_path))
    monkeypatch.setenv("AI_TOOL_MARKER", str(marker))
    return marker


@pytest.mark.parametrize("argv", [
    ["runtime", "logs", "-s", "wa-1", "-p", "2", "-f"],
    ["runtime", "logs", "-s", "wa-1", "-p", "2", "--follow"],
    ["runtime", "events", "-s", "wa-1", "-p", "2", "-f"],
    ["runtime", "events", "-s", "wa-1", "-p", "2", "--follow"],
])
def test_streaming_form_is_refused_before_launch(marker_cli, argv):
    """A follow/streaming command never reaches the child process."""
    result = ai_tool.execute_topsailai_command(argv)
    assert result["success"] is False
    assert result["exit_code"] == -1
    assert "blacklisted-command" in result["error"]
    assert not marker_cli.exists(), "the CLI was launched for a denied command"


def test_bounded_logs_is_allowed(marker_cli):
    """`logs -n 100` is bounded, so it is allowed."""
    result = ai_tool.execute_topsailai_command(
        ["runtime", "logs", "-s", "wa-1", "-p", "2", "-n", "100"]
    )
    assert result["success"] is True
    assert marker_cli.exists()


@pytest.mark.parametrize("argv", [
    ["workspace", "agent", "/tmp/project"],
    ["workspace", "agent", "/tmp/project", "--task", "do the work"],
    ["workspace", "resume", "-s", "wa-1"],
])
def test_foreground_launch_is_refused_before_launch(marker_cli, argv):
    """A foreground launch would block for the agent's lifetime, so it is refused."""
    result = ai_tool.execute_topsailai_command(argv)
    assert result["success"] is False
    assert result["exit_code"] == -1
    assert "must run in the background" in result["error"]
    assert not marker_cli.exists(), "the CLI was launched for a foreground launch"


@pytest.mark.parametrize("argv", [
    ["workspace", "agent", "/tmp/project", "-b"],
    ["workspace", "agent", "/tmp/project", "--background"],
    ["workspace", "resume", "-s", "wa-1", "-b"],
])
def test_background_launch_is_allowed(marker_cli, argv):
    """The background form submits a launcher and returns a receipt."""
    result = ai_tool.execute_topsailai_command(argv)
    assert result["success"] is True
    assert marker_cli.exists()


def test_deny_patterns_are_data_driven():
    """Adding a denied command is one entry in DENY_PATTERNS, not new code."""
    assert ("logs", "-f") in ai_tool.DENY_PATTERNS
    assert ("events", "--follow") in ai_tool.DENY_PATTERNS
