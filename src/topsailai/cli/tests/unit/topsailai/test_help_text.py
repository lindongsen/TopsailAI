#!/usr/bin/env python3
"""
Unit tests for help text rendering in cli_topsailai.
"""

import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0,
    os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ),
)

from cli_topsailai.help_text import print_help, print_instruction_help, print_scopes


class TestPrintHelp(unittest.TestCase):
    """Tests for print_help keyword filtering."""

    def _capture(self, func, *args, **kwargs):
        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            func(*args, **kwargs)
            return mock_stdout.getvalue()

    def test_print_help_without_keyword_lists_all(self):
        output = self._capture(print_help, [], "workspace")
        self.assertIn("Available Commands", output)
        self.assertIn("/help", output)
        self.assertIn("/refresh", output)
        self.assertIn("scopes", output)

    def test_shell_command_is_listed_in_every_scope(self):
        for scope in ("workspace", "runtime", "project", "session", "doc"):
            with self.subTest(scope=scope):
                output = self._capture(print_help, [], scope)
                self.assertIn("!<command>", output)
                self.assertIn("!git status", output)

    def test_print_scopes_describes_all_scopes_and_actions(self):
        output = self._capture(print_scopes)
        self.assertIn("Scope Guide", output)
        for scope in ("workspace", "runtime", "project", "session", "doc"):
            self.assertIn(scope, output)
        self.assertEqual(output.count("Available actions:"), 5)

    def test_print_help_project_scope_shows_session_number(self):
        output = self._capture(print_help, [], "project")
        self.assertIn("Enter the selected session by its number.", output)
        self.assertNotIn(
            "Select a log file by its number to stream output in real-time.", output
        )

    def test_print_help_workspace_scope_shows_log_file_number(self):
        output = self._capture(print_help, [], "workspace")
        self.assertIn(
            "Select a log file by its number to stream output in real-time.", output
        )
        self.assertNotIn("Enter the selected session by its number.", output)

    def test_workspace_help_explains_every_task_table_column(self):
        """Workspace help defines all columns shown by the ordinary task table."""
        output = self._capture(print_help, [], "workspace")
        for field in (
            "No", "Session Name", "Session ID", "PID", "Hostname", "Status",
            "LLM", "Model", "CTS", "Created", "Project Workspace",
        ):
            with self.subTest(field=field):
                self.assertIn(f"{field}:", output)
        self.assertIn("Session Name: human-readable session name, prefixed with [drive]", output)
        self.assertNotIn("Driver: verified session-driver state or PID", output)
        self.assertIn("requests per minute", output)
        self.assertIn("whole-second request-duration p95", output)
        self.assertIn("aggregates the LLM column over running rows only", output)
        self.assertIn("p95 average, maximum and minimum", output)

    def test_print_help_advertises_project_list_sessions_alias(self):
        """The ``history`` alias is discoverable in the CLI-scope help."""
        output = self._capture(print_help, [], "cli")
        self.assertIn("project list_sessions", output)
        self.assertIn("alias: history", output)

    def test_print_help_keyword_history_finds_project_list_sessions(self):
        """Searching for the alias finds the subcommand it belongs to."""
        output = self._capture(print_help, [], "cli", keyword="history")
        self.assertIn("project list_sessions", output)
        self.assertIn("alias: history", output)

    def test_print_help_with_keyword_matches_builtin(self):
        output = self._capture(print_help, [], "workspace", keyword="refresh")
        self.assertIn("Commands matching 'refresh'", output)
        self.assertIn("/refresh", output)
        self.assertNotIn("/clean", output)

    def test_print_help_with_keyword_matches_yaml(self):
        yaml_commands = [
            {
                "cmd": "/ctx.btw",
                "scopes": ["session"],
                "desc": "Add a by-the-way message",
                "example": "",
            },
            {
                "cmd": "/task.run {driver}",
                "scopes": ["session"],
                "desc": "Run task for the session",
                "example": "/task.run ai-team-flow-dev",
            },
        ]
        output = self._capture(print_help, yaml_commands, "session", keyword="btw")
        self.assertIn("Commands matching 'btw'", output)
        self.assertIn("/ctx.btw", output)
        self.assertNotIn("/task.run", output)

    def test_print_help_keyword_searches_across_scopes(self):
        yaml_commands = [
            {
                "cmd": "/ctx.btw",
                "scopes": ["session"],
                "desc": "Add a by-the-way message",
                "example": "",
            },
            {
                "cmd": "/task.run {driver}",
                "scopes": ["session"],
                "desc": "Run task for the session",
                "example": "/task.run ai-team-flow-dev",
            },
        ]
        # Request from workspace scope should still find session-only commands.
        output = self._capture(print_help, yaml_commands, "workspace", keyword="ctx")
        self.assertIn("Commands matching 'ctx'", output)
        self.assertIn("/ctx.btw", output)
        self.assertNotIn("/task.run", output)


    def test_print_help_with_keyword_matches_alias(self):
        yaml_commands = [
            {
                "cmd": "/ctx.history",
                "alias": ["history"],
                "scopes": ["session"],
                "desc": "show context messages",
                "example": "",
            }
        ]
        output = self._capture(print_help, yaml_commands, "session", keyword="history")
        self.assertIn("/ctx.history", output)
        self.assertIn("alias: history", output)

    def test_print_help_no_matches(self):
        output = self._capture(print_help, [], "workspace", keyword="xyznonexistent")
        self.assertIn("No commands found matching 'xyznonexistent'", output)

    def test_print_help_runtime_scope_lists_meta(self):
        output = self._capture(print_help, [], "runtime")
        self.assertIn("/meta", output)
        self.assertIn("metadata file", output)

    def test_print_help_runtime_scope_mentions_arrow_keys(self):
        output = self._capture(print_help, [], "runtime")
        self.assertIn("Up / Down arrows", output)
        self.assertIn("recall the previous runtime message", output)



class TestPrintInstructionHelp(unittest.TestCase):
    """Tests for print_instruction_help."""

    def test_print_instruction_help(self):
        instruction = {
            "cmd": "/ctx.btw",
            "alias": ["btw"],
            "scopes": ["session"],
            "desc": "Add a by-the-way message to Agent2LLM runtime inject source",
            "example": "",
        }
        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            print_instruction_help(instruction)
            output = mock_stdout.getvalue()
        self.assertIn("Command Help", output)
        self.assertIn("/ctx.btw", output)
        self.assertIn("btw", output)
        self.assertIn("Agent2LLM", output)


if __name__ == "__main__":
    unittest.main()


def test_driver_help_scope(capsys):
    """Keep every driver syntax discoverable only in workspace help."""
    print_help([], "workspace")
    output = capsys.readouterr().out
    assert "/driver <number>" in output
    assert "/driver start <number>" in output
    assert "/driver status <number>" in output
    assert "/driver log <number>" in output
    assert "/driver meta <number>" in output
    for scope in ("runtime", "project", "session", "doc"):
        print_help([], scope)
        assert "/driver" not in capsys.readouterr().out
    print_scopes()
    assert "/driver status <number>" in capsys.readouterr().out


def test_driver_legend_in_workspace_help_only(capsys):
    """Keep the detailed driver legend inside the start-command description."""
    legend = ("[drive] in Session Name means a verified running driver (ON); "
              "same-session rows share that observation, but may remain ineligible for driver operations; "
              "use /driver status for other states: - no record/ineligible; "
              ":( STALE absent process; x( EXIT/FAIL residual terminal record; ? unverified")
    for keyword in (None, "driver"):
        print_help([], "workspace", keyword=keyword)
        output = capsys.readouterr().out
        assert output.count(legend) == 1
        driver_entry = output.split("/driver start <number>", 1)[1].split("Example: /driver start 3", 1)[0]
        assert "Start a session driver" in driver_entry
        assert legend in driver_entry
        assert "task list only. [drive]" in driver_entry
        assert legend not in output.split("Example: /driver start 3", 1)[1]
    for scope in ("runtime", "project", "session", "doc"):
        print_help([], scope)
        assert "[drive]" not in capsys.readouterr().out
        print_help([], scope, keyword="driver")
        assert legend not in capsys.readouterr().out
    print_help([], "workspace", keyword="refresh")
    assert "[drive]" not in capsys.readouterr().out


def test_bare_driver_help_is_the_metadata_reader(capsys):
    """The bare form must advertise reading metadata, not launching a driver."""
    print_help([], "workspace", keyword="driver")
    output = capsys.readouterr().out
    bare_entry = output.split("/driver <number>", 1)[1].split("Example: /driver 3", 1)[0]
    assert "metadata" in bare_entry
    assert "Start a session driver" not in bare_entry
    assert "same command as /driver meta <number>" in bare_entry


def test_driver_stop_help_discovery(capsys):
    """Expose stop and its limits while keeping normal help workspace-only."""
    print_help([], "workspace", keyword="driver")
    output = capsys.readouterr().out
    assert "/driver stop <number>" in output
    assert "not its session" in output and "3 seconds" in output
    for scope in ("project", "runtime", "session", "doc"):
        print_help([], scope)
        assert "/driver stop" not in capsys.readouterr().out
    print_scopes()
    assert "/driver stop" in capsys.readouterr().out


def test_meta_scope_contract(capsys):
    """Workspace row syntax must not replace runtime bare metadata help."""
    print_help([], "workspace", keyword="meta")
    assert "/meta <number>" in capsys.readouterr().out
    print_help([], "runtime")
    output = capsys.readouterr().out
    assert "watched parent session" in output
    assert "/meta <number>" not in output


def test_meta_temporary_row_contract(capsys):
    """Workspace meta help and usage doc must state temporary-row support."""
    from pathlib import Path

    print_help([], "workspace", keyword="meta")
    output = capsys.readouterr().out
    assert "temporary rows are read through the reserved topsailai prefix" in output
    assert "Task rows are unsupported" in output
    document = (Path(__file__).resolve().parents[3] / "docs/usage/topsailai.md").read_text()
    assert "Temporary rows are supported" in document
    assert "reserved `topsailai` prefix" in document
    assert "temporary, legacy and incomplete identities are rejected" not in document


def test_runtime_help_describes_broadcast(capsys):
    """Runtime help exposes queue-only broadcast semantics."""
    print_help([], "runtime")
    output = capsys.readouterr().out
    assert "/ctx.btw-all [message...]" in output
    assert "discoverable live PID" in output
    assert "does not confirm consumption" in output


def test_runtime_scope_guide_describes_broadcast(capsys):
    """The scope guide distinguishes watched-PID and all-PID context injection."""
    print_scopes()
    output = capsys.readouterr().out
    assert "/ctx.btw-all" in output
    assert "all discoverable live PIDs" in output


def test_fbt_help_scope_and_semantics(capsys):
    """Distinguish current-request operations from the legacy interrupt."""
    from pathlib import Path

    for scope in ("runtime", "session"):
        print_help([], scope, keyword="fbt")
        output = capsys.readouterr().out
        assert "/control.fbt.hard_interrupt" not in output
        assert "/control.fbt.force_retry" in output
        assert "For interruption use /control.hard_interrupt" in output
        assert "backend admission may reject" in output
    for scope in ("workspace", "project", "doc"):
        print_help([], scope)
        assert "/control.fbt." not in capsys.readouterr().out
    document = (Path(__file__).resolve().parents[3] / "docs/usage/topsailai.md").read_text()
    assert "aliases are not supported by non-interactive" in document
    assert "topsailai runtime control llm_control" in document


def test_workspace_agent_help_contract(capsys):
    """Workspace-agent help exposes the complete foreground/background contract."""
    print_help([], "workspace", keyword="workspace agent")
    output = capsys.readouterr().out
    assert ("topsailai workspace agent [<folder>] [-m MODE] [-b|--background] "
            "[--task MESSAGE] [--non-interactive] [--driver DRIVER] "
            "[--session-id ID] [--env KEY=VALUE] [--json]") in output
    assert "The folder is optional and defaults to the caller's working directory" in output
    assert "--task supplies the initial user task" in output
    assert "task is not included in JSON receipts or status output" in output
    assert "--non-interactive suppresses launcher prompts for this launch only" in output
    assert "does not change the agent's own interactive mode" in output
    assert "--driver runs the named agent driver" in output
    assert "instead of the settings.yaml ai_agent_driver" in output
    assert "keeping settings.yaml context injection" in output
    assert "forwarded to the launcher as --driver rather than replacing the launcher command" in output
    assert "receipt carries driver only when --driver was given" in output
    assert "--session-id fixes the launched session identity instead of minting one" in output
    assert "must not contain a dot" in output
    assert "error_code identity_conflict" in output
    assert "--env KEY=VALUE supplies one launch environment value that outranks settings.yaml" in output
    assert "the identity aliases are rejected because --session-id owns them" in output
    assert "the receipt publishes the overridden names without their values" in output
    for text in (
        "2 usage failure",
        "3 invalid folder",
        "4 preparation failure including an unavailable background mechanism or a refused caller-fixed identity",
        "5 spawn/wait failure",
        "6 unresolved custody",
        "130 cancellation",
        "wrapper exit is not agent completion",
        "actual launcher PID",
        "rotating launch-log path",
        "submission is not readiness",
        "--json emits one machine-readable receipt",
    ):
        assert text in output


def test_b24_background_contract_snapshot_and_scale(capsys, tmp_path):
    """The documented background contract matches the implementation exactly."""
    from cli_topsailai import agent_launch_background as bg

    print_help([], "workspace", keyword="workspace agent")
    output = capsys.readouterr().out
    # Syntax, exit codes, retention, no-attach and JSON receipts are documented.
    for text in (
        ("topsailai workspace agent [<folder>] [-m MODE] [-b|--background] "
         "[--task MESSAGE] [--non-interactive] [--driver DRIVER] "
         "[--session-id ID] [--env KEY=VALUE] [--json]"),
        "Background defaults to raw mode",
        "honors an explicit -m raw|tmux|dtach",
        "failing closed when that mechanism is unavailable",
        "2 usage failure",
        "3 invalid folder",
        "4 preparation failure including an unavailable background mechanism or a refused caller-fixed identity",
        "5 spawn/wait failure",
        "6 unresolved custody",
        "130 cancellation",
        "Background logs and backups participate in expiry cleanup",
        "active launch leases protect live logs",
        "no terminal reattachment",
        "--json emits one machine-readable receipt",
    ):
        assert text in output

    document = (Path(__file__).resolve().parents[3] / "docs/usage/topsailai.md").read_text()
    assert "--background" in document
    # The document states the PID contract semantically; the code must publish
    # the actual launcher PID under the documented meaning.
    assert "actual launcher PID" in document
    assert "Submission is not readiness" in document
    assert "stdout contains exactly one receipt" in document
    import inspect
    supervise_source = inspect.getsource(bg._supervise)
    assert '"launcher_pid": child.pid' in supervise_source

    # Retention constants are bounded, so disk growth is bounded per launch.
    assert bg._MAX_LOG_BYTES == 10 * 1024 * 1024
    assert bg._MAX_BACKUPS == 2

    # Cleanup is one bounded inventory pass: no per-file global rescan.
    from cli_topsailai import cleaning
    import inspect
    source = inspect.getsource(cleaning._launch_log_records)
    assert source.count("os.listdir") == 1
    assert "os.walk" not in source
