"""Prove that execute_topsailai_command passes each argv element through unchanged.

The tool must never build a command string and split it again: a payload with
spaces, newlines, quotes, or shell metacharacters has to arrive at the CLI as
one argument. These tests replace the real CLI with a stub that echoes the argv
it received, so the assertion is about what the child process actually saw.
"""

import json
import stat
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PLUGIN_ROOT / "plugin_ai_tool"

import sys

for _path in (PLUGIN_ROOT, SRC_ROOT):
    _entry = str(_path)
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from plugin_ai_tool import ai_tool  # noqa: E402


ECHO_ARGV_SCRIPT = """#!/usr/bin/env python3
import json
import sys

print(json.dumps(sys.argv[1:]))
"""


@pytest.fixture()
def echo_cli(tmp_path, monkeypatch):
    """Install a stub CLI that prints the argv it received as JSON."""
    cli_path = tmp_path / "echo-argv-cli"
    cli_path.write_text(ECHO_ARGV_SCRIPT, encoding="utf-8")
    cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", str(cli_path))
    return cli_path


def _received_argv(result):
    """Return the argv the stub CLI reported, failing loudly on any error."""
    assert result["error"] is None, result
    assert result["success"] is True, result
    return json.loads(result["stdout"])


def test_argument_with_spaces_arrives_as_one_element(echo_cli):
    """A multi-word payload stays in a single argv slot."""
    result = ai_tool.execute_topsailai_command(
        ["runtime", "send", "-s", "wa-123", "-p", "456", "-m", "hello world from ai"]
    )
    assert _received_argv(result) == [
        "--json",
        "runtime",
        "send",
        "-s",
        "wa-123",
        "-p",
        "456",
        "-m",
        "hello world from ai",
    ]


def test_argument_with_newlines_arrives_verbatim(echo_cli):
    """Embedded newlines survive without being split into separate arguments."""
    payload = "line one\nline two\n\nline four"
    result = ai_tool.execute_topsailai_command(
        ["workspace", "agent", "/tmp/project", "-b", "--task", payload]
    )
    assert _received_argv(result) == [
        "--json",
        "workspace",
        "agent",
        "/tmp/project",
        "-b",
        "--task",
        payload,
    ]


def test_argument_with_quotes_arrives_verbatim(echo_cli):
    """Quote characters are data, not syntax, so they are not stripped."""
    payload = 'he said "hi" and \'bye\' and `tick`'
    result = ai_tool.execute_topsailai_command(
        ["runtime", "btw", "-s", "wa-123", "-m", payload]
    )
    assert _received_argv(result) == [
        "--json",
        "runtime",
        "btw",
        "-s",
        "wa-123",
        "-m",
        payload,
    ]


def test_json_flag_is_inserted_once_at_the_global_position(echo_cli):
    """The wrapper owns the global --json flag, so the caller never writes it."""
    result = ai_tool.execute_topsailai_command(["workspace", "list"])
    assert _received_argv(result) == ["--json", "workspace", "list"]


def test_json_encoded_array_string_is_parsed_not_split(echo_cli):
    """A serialized array is parsed as JSON, never split as a command line."""
    result = ai_tool.execute_topsailai_command('["session", "info", "wa-123"]')
    assert _received_argv(result) == ["--json", "session", "info", "wa-123"]


def test_plain_command_string_is_rejected(echo_cli):
    """A command string is refused before the CLI runs."""
    result = ai_tool.execute_topsailai_command("workspace list")
    assert result["success"] is False
    assert result["exit_code"] == -1
    assert "argv must be a list of strings" in result["error"]


def test_empty_argv_is_rejected(echo_cli):
    """An empty argv is refused before the CLI runs."""
    result = ai_tool.execute_topsailai_command([])
    assert result["success"] is False
    assert "argv must not be empty" in result["error"]


def test_non_string_element_is_rejected(echo_cli):
    """A non-string element is refused with its index named."""
    result = ai_tool.execute_topsailai_command(["workspace", 5])
    assert result["success"] is False
    assert "argv[1] must be a string" in result["error"]


def test_nul_byte_is_rejected(echo_cli):
    """A NUL byte cannot travel through argv, so it is refused."""
    result = ai_tool.execute_topsailai_command(["workspace", "a\x00b"])
    assert result["success"] is False
    assert "NUL byte" in result["error"]


def test_string_timeout_is_coerced_to_int(echo_cli):
    """A string timeout is coerced, so subprocess.run never raises TypeError."""
    result = ai_tool.execute_topsailai_command(["workspace", "list"], timeout="30")
    assert result["success"] is True
    assert _received_argv(result) == ["--json", "workspace", "list"]


def test_non_finite_timeout_is_rejected(echo_cli):
    """A non-finite timeout is refused before the CLI runs."""
    result = ai_tool.execute_topsailai_command(["workspace", "list"], timeout="abc")
    assert result["success"] is False
    assert "invalid-timeout" in result["error"]


def test_stdin_text_is_written_to_the_child(tmp_path, monkeypatch):
    """A payload travels on stdin when the caller passes stdin_text."""
    cli_path = tmp_path / "stdin-cli"
    cli_path.write_text(
        "#!/usr/bin/env python3\nimport sys\nprint(sys.stdin.read())\n",
        encoding="utf-8",
    )
    cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", str(cli_path))
    result = ai_tool.execute_topsailai_command(
        ["runtime", "btw", "-s", "wa-123", "--stdin"],
        stdin_text="line one\nline two\n",
    )
    assert result["success"] is True
    assert result["stdout"] == "line one\nline two\n\n"


def test_empty_stdin_text_is_rejected(echo_cli):
    """An empty stdin payload is a caller mistake, refused before the CLI runs."""
    result = ai_tool.execute_topsailai_command(
        ["runtime", "btw", "-s", "wa-123", "--stdin"], stdin_text=""
    )
    assert result["success"] is False
    assert "invalid-stdin_text" in result["error"]


def test_missing_cli_path_is_reported(monkeypatch):
    """An override path that does not exist is reported, not launched."""
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", "/nonexistent/topsailai")
    result = ai_tool.execute_topsailai_command(["workspace", "list"])
    assert result["success"] is False
    assert result["exit_code"] == -1
    assert "not found at" in result["error"]


def test_non_json_stdout_leaves_data_none(tmp_path, monkeypatch):
    """A human table on stdout is kept as text, and data stays None."""
    cli_path = tmp_path / "table-cli"
    cli_path.write_text(
        "#!/usr/bin/env python3\nprint('SESSION  PID  STATUS')\n",
        encoding="utf-8",
    )
    cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", str(cli_path))
    result = ai_tool.execute_topsailai_command(["workspace", "list"])
    assert result["success"] is True
    assert result["data"] is None
    assert "SESSION" in result["stdout"]
