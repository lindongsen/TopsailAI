"""
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-29
Purpose: Drive TopsailAI agent lifecycle management through the non-interactive
    `topsailai --json ...` CLI commands.
Env:
@TOPSAILAI_CLI_PATH: optional, absolute path to the `topsailai` entry point. Set
    it when the product's bin directory is not on PATH. Unset means the
    `topsailai` command on PATH is used.
"""

import os
from typing import Any

from topsailai.tools.tool_utils.parameter import (
    resolve_finite_int,
    resolve_json_container,
)

from .cli_runner import parse_json_document, resolve_cli_path, run_cli

# Blacklist of denied command+option patterns. Each entry is a tuple of
# (command, option): a command is denied when the command word appears in argv
# AND any of its denied options also appears. These are the unbounded streaming
# forms — they never return on their own, so a tool call would block until the
# timeout and then leave the child running. Adding a new denied command is one
# entry here; no code change is needed. The check runs before the CLI is
# launched, so a denied command never reaches the child process.
DENY_PATTERNS: list[tuple[str, str]] = [
    ("logs", "-f"),
    ("logs", "--follow"),
    ("events", "-f"),
    ("events", "--follow"),
]

# Commands that block for an unbounded time unless they run in the background.
# A foreground launch attaches to the launcher and returns only when the agent
# exits, so it would hold the caller's tool call for the agent's whole life.
# The background form (`-b` / `--background`) is the lifecycle-management form:
# it submits the launcher and returns a receipt.
REQUIRE_BACKGROUND: tuple[str, ...] = ("agent", "resume")
BACKGROUND_FLAGS: tuple[str, ...] = ("-b", "--background")


def _check_blacklist(argv: list[str]) -> str | None:
    """Return an error message when argv matches a denied pattern, else None.

    The check is data-driven: it scans DENY_PATTERNS and reports the first
    match. A command is denied only when both the command word and the denied
    option appear in argv, so `logs -n 100` is allowed while `logs -f` is not.
    """
    for command, option in DENY_PATTERNS:
        if command in argv and option in argv:
            return (
                f"command '{command}' with option '{option}' is blacklisted; "
                "follow/streaming commands are not allowed through this tool"
            )
    return None


def _check_background_requirement(argv: list[str]) -> str | None:
    """Refuse a foreground launch, which would block for the agent's lifetime.

    `workspace agent` and `workspace resume` attach to the launcher in the
    foreground and return only when the agent exits. The background form
    submits the launcher and returns a receipt, which is what lifecycle
    management needs. A command that already carries a background flag passes.
    """
    if any(flag in argv for flag in BACKGROUND_FLAGS):
        return None
    for command in REQUIRE_BACKGROUND:
        if command in argv:
            return (
                f"command '{command}' must run in the background; pass "
                "'-b' (or '--background') so the call returns a launch receipt "
                "instead of blocking until the agent exits"
            )
    return None


def _resolve_argv(argv: Any) -> tuple[list[str] | None, str | None]:
    """Validate an argv list so every argument reaches the CLI unchanged.

    A list is the accepted form: each element occupies exactly one argv slot,
    so a payload containing spaces, newlines, quotes, or shell metacharacters
    is passed through verbatim. A JSON-encoded array string is parsed as JSON
    for a caller that serializes the list. A plain command string is rejected
    because splitting it would need quoting rules that mangle such payloads.
    """
    if isinstance(argv, str):
        # Accept a JSON-encoded list, because a caller may serialize the array.
        # Never accept a plain command string: that is the form this tool
        # deliberately stopped supporting.
        if argv.lstrip().startswith("["):
            parsed, error = resolve_json_container(argv, "argv", list)
            if error:
                return None, error["reason"]
            argv = parsed
        else:
            return None, (
                "argv must be a list of strings, one element per argument; "
                "a command string is not accepted"
            )
    if not isinstance(argv, list):
        return None, f"argv must be a list of strings, got {type(argv).__name__}"
    if not argv:
        return None, "argv must not be empty"

    resolved: list[str] = []
    for index, item in enumerate(argv):
        if not isinstance(item, str):
            return None, f"argv[{index}] must be a string, got {type(item).__name__}"
        if "\x00" in item:
            return None, f"argv[{index}] must not contain a NUL byte"
        resolved.append(item)
    return resolved, None


def execute_topsailai_command(
        argv: list[str],
        timeout: int = 120,
        stdin_text: str | None = None,
) -> dict[str, Any]:
    """
    Execute a non-interactive TopsailAI CLI command and return its JSON result.

    The command is an argv list, never a shell command line. No shell runs, so
    nothing is re-split, globbed, or expanded: each element reaches the CLI
    exactly as written. A pipe, a redirect, a variable, or a wildcard is an
    ordinary argument, not an operator.

    The global `--json` flag is inserted for you, so every call produces one
    machine-readable document on stdout. Write the command as you would after
    that flag: `["workspace", "list"]`, `["session", "info", "wa-123"]`,
    `["runtime", "logs", "-s", "wa-123", "-p", "456", "-n", "50"]`.

    A message body is just another argv element. Put it in the list, either as
    the value of `-m`/`--message` or as the positional the command accepts, and
    it arrives verbatim: newlines, quotes, spaces, and shell metacharacters
    need no quoting or escaping, because no shell and no splitter ever sees
    them.

    A long or quote-heavy payload can travel on standard input instead. Write
    the CLI's `--stdin` flag and pass the payload as stdin_text: the text is
    written to the child's stdin and the CLI reads it, so the payload never
    becomes an argv element and never needs quoting.

    When stdin_text is omitted the child runs with stdin closed. That is
    deliberate: a command that reads stdin with nothing to read fails fast
    instead of blocking on an open pipe.

    Two command classes are refused before the CLI runs, because they never
    return on their own: the streaming forms (`logs -f`, `events -f`) and a
    foreground launch (`workspace agent` / `workspace resume` without `-b`).
    Pass `-b` to launch in the background and get a receipt.

    Args:
        argv: The command as an argument list, one element per argument, e.g.
              ["workspace", "list"], ["session", "info", "wa-123456"],
              ["runtime", "send", "-s", "wa-123", "-p", "456", "-m", "hello"].
              Never a single command string: a list keeps spaces, newlines,
              quotes, and shell metacharacters inside one argument intact.
              A JSON-encoded array string such as '["workspace", "list"]' is
              also accepted, for a caller that serializes the list; it is
              parsed as JSON, never split as a command line.
        timeout: Maximum time to wait for the command (seconds, default 120).
                 A value of 0 or less expires immediately and reports a
                 timeout, so pass a positive number.
        stdin_text: Text written to the child's stdin, or None to close it.
                 Use it with the CLI's `--stdin` flag, e.g.
                 argv=["runtime", "btw", "-s", "wa-123", "--stdin"] with
                 stdin_text="the payload". The text is encoded as UTF-8 and
                 written verbatim, so a multi-kilobyte report, a newline, a
                 quote, or a pipe needs no escaping. An empty string is
                 rejected, because the CLI answers it with an empty-payload
                 error and the caller would read that as a CLI fault.

    Returns:
        dict with keys:
            - success: bool, true only when the CLI exited 0
            - exit_code: int, the CLI exit status, or -1 when this tool could
              not run the CLI at all
            - data: the parsed JSON document from stdout, or None when stdout
              is not JSON (a human table, a traceback, or empty)
            - stdout: str, the raw stdout text
            - stderr: str, the raw stderr text
            - error: str or None, set only when this tool could not run the
              CLI, meaning a timeout, a launch failure, or a refused command.
              A CLI that ran and failed reports success=false and a non-zero
              exit_code with error=None, so read `data` or stderr for the
              reason.

    Examples:
        # List the workspace task list.
        execute_topsailai_command(["workspace", "list"])

        # Inspect one session's stored record.
        execute_topsailai_command(["session", "info", "wa-123456"])

        # Read the last 50 log records of one running agent.
        execute_topsailai_command(
            ["runtime", "logs", "-s", "wa-123456", "-p", "789", "-n", "50"]
        )

        # Send a message; the body stays in one slot, no quoting needed.
        execute_topsailai_command(
            ["runtime", "send", "-s", "wa-123456", "-p", "789", "-m", "hello world"]
        )

        # Launch an agent in the background and get a receipt.
        execute_topsailai_command(
            ["workspace", "agent", "/path/to/project", "-b", "--task", "fix the test"]
        )

        # Resume an idle session in the background.
        execute_topsailai_command(["workspace", "resume", "-s", "wa-123456", "-b"])

        # Stop one verified agent process.
        execute_topsailai_command(
            ["runtime", "stop", "-s", "wa-123456", "-p", "789"]
        )

        # A long report travels on stdin: --stdin is the body source.
        execute_topsailai_command(
            ["runtime", "btw", "-s", "wa-123456", "--stdin"],
            stdin_text="line one\nline two with a \" quote and a | pipe\n",
        )

    For the complete command grammar, the global options and their placement,
    the JSON document shapes, and the argument traps that silently change a
    command's meaning, see the CLI usage documents under `topsailai docs list`.
    """
    # Coerce timeout to a finite int. Callers may send a string (the loader
    # schema is untyped without TOOLS_INFO), and subprocess.run computes
    # end_time = time() + timeout, which raises TypeError on a str and never
    # starts the command. Reject non-finite values with a clear error instead.
    timeout_value, timeout_error = resolve_finite_int(timeout, "timeout")
    if timeout_error:
        return {
            "success": False,
            "exit_code": -1,
            "data": None,
            "stdout": "",
            "stderr": "",
            "error": f"invalid-timeout: {timeout_error['reason']}",
        }
    timeout = timeout_value

    cli_path = resolve_cli_path()
    if not cli_path:
        return {
            "success": False,
            "exit_code": -1,
            "data": None,
            "stdout": "",
            "stderr": "",
            "error": (
                "topsailai command not found on PATH; set TOPSAILAI_CLI_PATH to "
                "the absolute path of the topsailai entry point"
            ),
        }
    if not os.path.exists(cli_path):
        return {
            "success": False,
            "exit_code": -1,
            "data": None,
            "stdout": "",
            "stderr": "",
            "error": (
                f"topsailai entry point not found at {cli_path}; set "
                "TOPSAILAI_CLI_PATH to the absolute path of the topsailai entry"
            ),
        }

    resolved_argv, argv_error = _resolve_argv(argv)
    if argv_error:
        return {
            "success": False,
            "exit_code": -1,
            "data": None,
            "stdout": "",
            "stderr": "",
            "error": f"invalid-argv: {argv_error}",
        }

    # Refuse a blacklisted command before the CLI is launched. The check is
    # data-driven (DENY_PATTERNS), so adding a new denied command is one entry
    # in that list, not a new if-statement here.
    blacklist_error = _check_blacklist(resolved_argv)
    if blacklist_error:
        return {
            "success": False,
            "exit_code": -1,
            "data": None,
            "stdout": "",
            "stderr": "",
            "error": f"blacklisted-command: {blacklist_error}",
        }

    background_error = _check_background_requirement(resolved_argv)
    if background_error:
        return {
            "success": False,
            "exit_code": -1,
            "data": None,
            "stdout": "",
            "stderr": "",
            "error": f"blacklisted-command: {background_error}",
        }

    # Validate the stdin payload before the CLI runs. An empty string is a
    # caller mistake, not a CLI fault: the CLI answers it with an empty-payload
    # error, which reads as a CLI failure. Reject it here instead.
    if stdin_text is not None:
        if not isinstance(stdin_text, str):
            return {
                "success": False,
                "exit_code": -1,
                "data": None,
                "stdout": "",
                "stderr": "",
                "error": (
                    "invalid-stdin_text: must be a string, got "
                    f"{type(stdin_text).__name__}"
                ),
            }
        if not stdin_text:
            return {
                "success": False,
                "exit_code": -1,
                "data": None,
                "stdout": "",
                "stderr": "",
                "error": (
                    "invalid-stdin_text: must not be empty; omit it to close "
                    "stdin, or pass the payload the CLI should read"
                ),
            }

    outcome = run_cli(cli_path, resolved_argv, timeout, stdin_text)
    outcome["data"] = parse_json_document(outcome["stdout"])
    return outcome


def list_agents(*args, **kwargs) -> dict[str, Any]:
    """List the workspace agents and task rows the CLI currently discovers.

    This is the lifecycle inventory: one call to `topsailai --json workspace
    list`, returning the discovered session and task rows. Each row carries the
    session identity, PID, process generation, status, project workspace and
    the stored session metadata, so a caller can pick the exact target for a
    later send, stop or resume without parsing a table.

    Returns:
        dict with keys:
            - success: bool, true only when the CLI exited 0
            - exit_code: int, the CLI exit status, or -1 when the CLI could not
              be run
            - items: list of row dicts, empty when the CLI failed
            - total: int, number of rows
            - error: str or None, set only when the CLI could not be run

    Extra positional and keyword arguments are accepted and ignored: the tool
    takes no parameters, but a caller that passes arguments by mistake must
    still get the inventory instead of a TypeError.

    Examples:
        # List every discovered agent and task row.
        list_agents()
    """
    outcome = execute_topsailai_command(["workspace", "list"])
    document = outcome.get("data")
    items = document.get("items") if isinstance(document, dict) else None
    if not isinstance(items, list):
        items = []
    return {
        "success": outcome["success"],
        "exit_code": outcome["exit_code"],
        "items": items,
        "total": len(items),
        "error": outcome["error"],
    }


# Export the tools for the plugin loader
TOOLS = dict(
    execute_topsailai_command=execute_topsailai_command,
    list_agents=list_agents,
)

# Typed schema for the loader. Without this the loader falls back to an
# untyped schema, callers send a string timeout, and subprocess.run raises
# TypeError before the command starts. Declaring the types here keeps the
# timeout an integer and argv a required array of strings.
TOOLS_INFO = {
    "execute_topsailai_command": {
        "type": "function",
        "function": {
            "name": "execute_topsailai_command",
            "description": execute_topsailai_command.__doc__,
            "parameters": {
                "type": "object",
                "properties": {
                    "argv": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "The topsailai command as an argument list, one "
                            "element per argument, written as it would appear "
                            "after the global --json flag. Never a single "
                            "command string."
                        ),
                    },
                    "timeout": {"type": "integer", "default": 120},
                    "stdin_text": {
                        "type": "string",
                        "description": (
                            "Text written to the CLI's stdin. Use it with the "
                            "'--stdin' flag, e.g. "
                            "[\"runtime\", \"btw\", \"-s\", \"wa-123\", "
                            "\"--stdin\"]. Omit it to close stdin."
                        ),
                    },
                },
                "required": ["argv"],
                "additionalProperties": False,
            },
        },
    },
    "list_agents": {
        "type": "function",
        "function": {
            "name": "list_agents",
            "description": list_agents.__doc__,
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
}

# Disabled by default, like ac_tool and ssh_tool: a tool that drives agent
# lifecycle commands must be granted explicitly, never inherited.
#
# topsailai/tools/base/init.py checks FLAG_TOOL_ENABLED before the "+"
# fallback, so a member whose .env says "ssh_tool,+" does not pick this tool
# up. A manager enables it by listing the module name "ai_tool" in
# TOPSAILAI_ENABLED_TOOLS, which matches before the FLAG check runs.
FLAG_TOOL_ENABLED = False
