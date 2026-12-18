#!/usr/bin/env python3
"""
Unit tests for command handling in cli_topsailai.
"""

import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(
    0,
    os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ),
)

import cli_topsailai.projects as projects
import cli_topsailai.state as cli_state
from cli_topsailai.colors import Colors
from cli_topsailai.core import (
    _handle_models_action,
    _try_handle_project_subcommand,
    prompt_selection,
)
from cli_topsailai.models import EffectiveModel, ModelConfig, ModelRegistry
from cli_topsailai.process_liveness import ProcessState


class TestHandleCommands(unittest.TestCase):
    """Tests for prompt_selection command handling."""

    def setUp(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None

    def tearDown(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state._child_processes.clear()

    @patch("cli_topsailai.core.input")
    def test_quit(self, mock_input):
        mock_input.return_value = "q"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")


    @patch("sys.stdout.flush")
    @patch("sys.stdout.write")
    @patch("cli_topsailai.core.input")
    def test_prompt_written_to_stdout_not_passed_to_input(
        self, mock_input, mock_write, mock_flush
    ):
        """Colored prompt must be written to stdout; input() gets an empty prompt."""
        mock_input.return_value = "q"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        mock_write.assert_called_once()
        written = mock_write.call_args[0][0]
        self.assertIn(Colors.GREEN, written)
        self.assertIn("[workspace]", written)
        self.assertIn(Colors.RESET, written)
        mock_input.assert_called_once_with("")
        mock_flush.assert_called_once()

    @patch("sys.stdout.flush")
    @patch("sys.stdout.write")
    @patch("cli_topsailai.core.input")
    def test_session_prompt_written_to_stdout(
        self, mock_input, mock_write, mock_flush
    ):
        """Session scope prompt includes the session ID and ANSI codes."""
        cli_state.current_scope = "session"
        cli_state.current_session_id = "my-session"
        mock_input.return_value = "q"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        written = mock_write.call_args[0][0]
        self.assertIn(Colors.GREEN, written)
        self.assertIn("[session:my-session]", written)
        self.assertIn(Colors.RESET, written)

    @patch("cli_topsailai.core.input")
    def test_scopes_in_workspace(self, mock_input):
        mock_input.return_value = "scopes"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "scopes")
        self.assertIsNone(value)

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_scopes_is_not_available_outside_workspace(self, mock_input, mock_print):
        cli_state.current_scope = "session"
        cli_state.current_session_id = "s1"
        mock_input.side_effect = ["scopes", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Unknown command" in str(call) for call in mock_print.call_args_list)
        )

    @patch("cli_topsailai.core.input")
    def test_help(self, mock_input):
        mock_input.return_value = "help"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help")

    @patch("cli_topsailai.core.input")
    def test_help_with_keyword(self, mock_input):
        mock_input.return_value = "/help ctx"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help")
        self.assertEqual(value, "ctx")

    @patch("cli_topsailai.core.input")
    def test_help_with_keyword_no_slash(self, mock_input):
        mock_input.return_value = "help ctx"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help")
        self.assertEqual(value, "ctx")

    @patch("cli_topsailai.core.input")
    def test_refresh(self, mock_input):
        mock_input.return_value = "refresh"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "refresh")

    @patch("cli_topsailai.core.input")
    def test_cd_workspace_to_session(self, mock_input):
        cli_state.yaml_commands = [
            {
                "cmd": "/cd {session_id}",
                "scopes": ["workspace"],
                "shell": "",
            }
        ]
        mock_input.return_value = "/cd s1"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "yaml_handled")

    @patch("cli_topsailai.core.input")
    def test_cd_session_to_workspace(self, mock_input):
        cli_state.current_scope = "session"
        cli_state.current_session_id = "s1"
        cli_state.yaml_commands = [
            {
                "cmd": "/cd",
                "scopes": ["session"],
                "shell": "",
            }
        ]
        mock_input.return_value = "/cd"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "yaml_handled")

    @patch("cli_topsailai.core.input")
    def test_session_command(self, mock_input):
        files = [
            {"filename": "s1.1234.session.stdout", "session_id": "s1"},
        ]
        mock_input.return_value = "/session 1"
        action, value = prompt_selection(files, "/task")
        self.assertEqual(action, "session")
        self.assertEqual(value, 0)

    @patch("cli_topsailai.core.input")
    def test_stream_command(self, mock_input):
        cli_state.current_scope = "session"
        cli_state.current_session_id = "s1"
        mock_input.return_value = "/stream"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "stream")

    @patch("cli_topsailai.core.input")
    def test_retrieve_command(self, mock_input):
        cli_state.current_scope = "session"
        cli_state.current_session_id = "s1"
        mock_input.return_value = "/retrieve"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "retrieve")

    @patch("cli_topsailai.core.input")
    def test_clean_command(self, mock_input):
        mock_input.return_value = "/clean"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "clean")

    @patch("cli_topsailai.core.input")
    def test_clean_numbers_command(self, mock_input):
        mock_input.return_value = "/clean 1 2"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "clean_numbers")
        self.assertEqual(value, [0, 1])

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_unknown_command(self, mock_input, mock_print):
        mock_input.side_effect = ["/unknown", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Unknown command" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_unknown_command_circuit_breaker(self, mock_input, mock_print):
        """Repeated unrecognized commands must not hang the prompt."""
        mock_input.return_value = "/unknown"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("infinite loop" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_total_iteration_limit(self, mock_input, mock_print):
        """Any loop that does not make progress must be bounded."""
        mock_input.return_value = ""
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Maximum prompt iterations" in str(call) for call in mock_print.call_args_list)
        )



class TestInteractiveModelDisplay(unittest.TestCase):
    """Tests for the interactive model selection list."""

    @patch("cli_topsailai.core._read_input_with_prompt", return_value="q")
    @patch("cli_topsailai.models.resolve_effective_model")
    @patch("cli_topsailai.models.load_models")
    @patch("builtins.print")
    def test_list_shows_names_and_highlights_effective_model(
        self,
        mock_print: MagicMock,
        mock_load_models: MagicMock,
        mock_resolve_effective_model: MagicMock,
        _mock_read_input: MagicMock,
    ) -> None:
        """The active model is green and the list excludes internal IDs."""
        active_model = ModelConfig(
            id="active-id",
            name="Active Model",
            provider="openai",
            protocol="openai-compatible",
            model="gpt-active",
        )
        other_model = ModelConfig(
            id="other-id",
            name="Other Model",
            provider="openai",
            protocol="openai-compatible",
            model="gpt-other",
        )
        mock_load_models.return_value = ModelRegistry((active_model, other_model))
        mock_resolve_effective_model.return_value = EffectiveModel(
            active_model,
            "workspace",
            active_model.id,
        )

        _handle_models_action("select")

        output = "\n".join(str(call.args[0]) for call in mock_print.call_args_list)
        self.assertIn(f"{Colors.GREEN}Active Model{Colors.RESET}", output)
        self.assertIn("Other Model", output)
        self.assertNotIn("active-id", output)
        self.assertNotIn("other-id", output)
        self.assertNotIn("gpt-active", output)
        self.assertNotIn("gpt-other", output)

    @patch("cli_topsailai.core._read_input_with_prompt", return_value="1")
    @patch("cli_topsailai.models.resolve_effective_model")
    @patch("cli_topsailai.models.load_models")
    @patch("cli_topsailai.models.set_selected_model")
    @patch("builtins.print")
    def test_select_model_applies_environment(
        self,
        mock_print: MagicMock,
        mock_set_selected_model: MagicMock,
        mock_load_models: MagicMock,
        mock_resolve_effective_model: MagicMock,
        _mock_read_input: MagicMock,
    ) -> None:
        """Selecting a model with an environment dict sets os.environ vars."""
        model = ModelConfig(
            id="env-model",
            name="Env Model",
            provider="openai",
            protocol="openai-compatible",
            model="gpt-env",
            environment={"OPENAI_TIMEOUT": "60", "CUSTOM_FLAG": "true"},
        )
        mock_load_models.return_value = ModelRegistry((model,))
        mock_resolve_effective_model.return_value = EffectiveModel(
            None, "inherited", None
        )

        _handle_models_action("select")

        self.assertEqual(os.environ.get("OPENAI_TIMEOUT"), "60")
        self.assertEqual(os.environ.get("CUSTOM_FLAG"), "true")
        output = "\n".join(str(call.args[0]) for call in mock_print.call_args_list)
        self.assertIn("Set environment variable: OPENAI_TIMEOUT=60", output)
        self.assertIn("Set environment variable: CUSTOM_FLAG=true", output)

    @patch("cli_topsailai.core._read_input_with_prompt", return_value="1")
    @patch("cli_topsailai.models.resolve_effective_model")
    @patch("cli_topsailai.models.load_models")
    @patch("cli_topsailai.models.set_selected_model")
    @patch("builtins.print")
    def test_select_model_without_environment_sets_nothing(
        self,
        mock_print: MagicMock,
        mock_set_selected_model: MagicMock,
        mock_load_models: MagicMock,
        mock_resolve_effective_model: MagicMock,
        _mock_read_input: MagicMock,
    ) -> None:
        """Selecting a model without an environment dict sets no variables."""
        model = ModelConfig(
            id="plain-model",
            name="Plain Model",
            provider="openai",
            protocol="openai-compatible",
            model="gpt-plain",
        )
        mock_load_models.return_value = ModelRegistry((model,))
        mock_resolve_effective_model.return_value = EffectiveModel(
            None, "inherited", None
        )

        _handle_models_action("select")

        output = "\n".join(str(call.args[0]) for call in mock_print.call_args_list)
        self.assertNotIn("Set environment variable", output)
class TestPerCommandHelp(unittest.TestCase):
    """Tests for -h/--help suffix on YAML commands."""

    def setUp(self):
        cli_state.current_scope = "session"
        cli_state.current_session_id = "s1"
        cli_state.yaml_commands = [
            {
                "cmd": "/ctx.btw",
                "scopes": ["session"],
                "desc": "Add a by-the-way message",
                "example": "",
                "shell": "",
            },
            {
                "cmd": "/task.run {driver} {args}",
                "scopes": ["session"],
                "desc": "Run task for the session",
                "example": "/task.run ai-team-flow-dev",
                "shell": "{driver} {args}",
            },
        ]
        cli_state.history_manager = None

    def tearDown(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state._child_processes.clear()

    @patch("cli_topsailai.core.input")
    def test_help_flag_short(self, mock_input):
        mock_input.return_value = "/ctx.btw -h"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help_cmd")
        self.assertEqual(value.get("cmd"), "/ctx.btw")

    @patch("cli_topsailai.core.input")
    def test_help_flag_long(self, mock_input):
        mock_input.return_value = "/ctx.btw --help"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help_cmd")
        self.assertEqual(value.get("cmd"), "/ctx.btw")

    @patch("cli_topsailai.core.input")
    def test_help_flag_with_alias(self, mock_input):
        cli_state.yaml_commands = [
            {
                "cmd": "/ctx.history",
                "alias": ["history"],
                "scopes": ["session"],
                "desc": "show context messages",
                "example": "",
                "shell": "",
            }
        ]
        mock_input.return_value = "history --help"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help_cmd")
        self.assertEqual(value.get("cmd"), "/ctx.history")

    @patch("cli_topsailai.core.input")
    def test_help_flag_works_across_scopes(self, mock_input):
        """Help for a session-only command should work from workspace scope."""
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = [
            {
                "cmd": "/ctx.btw",
                "scopes": ["session"],
                "desc": "Add a by-the-way message",
                "example": "",
                "shell": "",
            }
        ]
        mock_input.return_value = "/ctx.btw -h"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "help_cmd")
        self.assertEqual(value.get("cmd"), "/ctx.btw")

    @patch("cli_topsailai.core.input", return_value="/models")
    def test_models_select_available_in_workspace(self, _mock_input):
        """Workspace scope accepts interactive model selection."""
        cli_state.current_scope = "workspace"
        self.assertEqual(prompt_selection([], "/task"), ("models", "select"))

    @patch("cli_topsailai.core.input", return_value="/models current")
    def test_models_current_available_in_project(self, _mock_input):
        """Project scope accepts effective model inspection."""
        cli_state.current_scope = "project"
        self.assertEqual(prompt_selection([], "/task"), ("models", "current"))

    @patch("cli_topsailai.core.input", return_value="/models clear")
    def test_models_clear_available_in_workspace(self, _mock_input):
        """Workspace scope accepts model selection clearing."""
        cli_state.current_scope = "workspace"
        self.assertEqual(prompt_selection([], "/task"), ("models", "clear"))

    @patch("builtins.print")
    @patch("cli_topsailai.core.input", side_effect=["/models", "q"])
    def test_models_rejected_in_session_scope(self, _mock_input, mock_print):
        """Session scope rejects model management without changing scope."""
        cli_state.current_scope = "session"
        action, value = prompt_selection([], "/task")
        self.assertEqual((action, value), ("quit", None))
        self.assertTrue(
            any("only available" in str(call) for call in mock_print.call_args_list)
        )

    @patch("cli_topsailai.process.run_external_command")
    @patch("cli_topsailai.core.input")
    def test_help_flag_passthrough_for_args_command(
        self, mock_input: MagicMock, mock_run: MagicMock
    ) -> None:
        """--help should be passed through for commands that consume {args}."""
        cli_state.yaml_commands = [
            {
                "cmd": "/echo {args}",
                "description": "Echo arguments",
                "scopes": ["session"],
                "shell": "echo '{args}'",
            }
        ]
        mock_input.return_value = "/echo -h"
        action, value = prompt_selection([], "/tmp")
        self.assertEqual(action, "yaml_handled")
        mock_run.assert_called_once()
        call_args = mock_run.call_args
        self.assertIn("echo", call_args[0][0])
        self.assertIn("-h", call_args[0][0])


class TestRuntimeModeArguments(unittest.TestCase):
    """Tests for runtime mode (raw default / TUI) argument handling."""

    @patch("cli_topsailai.streaming.stream_file")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_default_uses_raw_mode(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_stream: MagicMock,
    ) -> None:
        """By default, stream_file() receives True (raw mode) and default tail_lines."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.5678.step.task.stdout",
            "path": "/task/s1.5678.step.task.stdout",
            "session_id": "s1",
            "pid": 5678,
            "session_pid": 1234,
        }
        mock_discover.return_value = [log_file]
        mock_prompt.side_effect = [("watch", 0), ("quit", None)]

        main([])

        _, kwargs = mock_stream.call_args
        self.assertTrue(kwargs["runtime_raw"])
        self.assertEqual(kwargs["tail_lines"], 300)
        self.assertEqual(kwargs["default_pid"], 5678)
        self.assertEqual(kwargs["default_session_pid"], 1234)

    @patch("cli_topsailai.streaming.stream_file")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_tail_lines_option(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_stream: MagicMock,
    ) -> None:
        """Long and short tail-lines options should behave identically."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
        }
        mock_discover.return_value = [log_file]

        for option in ("--tail-lines", "-n"):
            with self.subTest(option=option):
                mock_prompt.side_effect = [("watch", 0), ("quit", None)]

                main([option, "50"])

                mock_stream.assert_called_once()
                _, kwargs = mock_stream.call_args
                self.assertTrue(kwargs["runtime_raw"])
                self.assertEqual(kwargs["tail_lines"], 50)
                mock_stream.reset_mock()

    @patch("cli_topsailai.streaming.stream_file")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_runtime_tui_flag_uses_curses(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_stream: MagicMock,
    ) -> None:
        """Long and short TUI options should behave identically."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
        }
        mock_discover.return_value = [log_file]

        for option in ("--tui", "-t"):
            with self.subTest(option=option):
                mock_prompt.side_effect = [("watch", 0), ("quit", None)]

                main([option])

                mock_stream.assert_called_once()
                _, kwargs = mock_stream.call_args
                self.assertFalse(kwargs["runtime_raw"])
                self.assertEqual(kwargs["tail_lines"], 300)
                mock_stream.reset_mock()


class TestProjectScopeCommands(unittest.TestCase):
    """Tests for project scope command handling."""

    def setUp(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state.project_scope_limit = 30

    def tearDown(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state.project_scope_limit = 30
        cli_state._child_processes.clear()

    @patch("cli_topsailai.core.input")
    def test_cd_project_switches_scope(self, mock_input):
        cli_state.yaml_commands = [
            {
                "cmd": "/cd project",
                "scopes": ["workspace"],
                "shell": "",
            }
        ]
        mock_input.return_value = "cd project"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "yaml_handled")

    @patch("cli_topsailai.core.input")
    def test_numeric_selection_in_project_enters_session(self, mock_input):
        cli_state.current_scope = "project"
        project_entries = [
            {"session_id": "proj-s1", "project_workspace": "/work/a"},
            {"session_id": "proj-s2", "project_workspace": "/work/b"},
        ]
        mock_input.return_value = "2"
        action, value = prompt_selection(project_entries, "/task")
        self.assertEqual(action, "enter_session")
        self.assertEqual(value, "proj-s2")

    @patch("cli_topsailai.core.input")
    def test_cd_session_id_in_project_enters_session(self, mock_input):
        cli_state.current_scope = "project"
        project_entries = [
            {"session_id": "proj-s1", "project_workspace": "/work/a"},
            {"session_id": "proj-s2", "project_workspace": "/work/b"},
        ]
        mock_input.return_value = "cd proj-s1"
        action, value = prompt_selection(project_entries, "/task")
        self.assertEqual(action, "enter_session")
        self.assertEqual(value, "proj-s1")

    @patch("cli_topsailai.core.input")
    def test_session_number_in_project_retrieves_context(self, mock_input):
        cli_state.current_scope = "project"
        project_entries = [
            {"session_id": "proj-s1", "project_workspace": "/work/a"},
            {"session_id": "proj-s2", "project_workspace": "/work/b"},
        ]
        mock_input.return_value = "/session 2"
        action, value = prompt_selection(project_entries, "/task")
        self.assertEqual(action, "session")
        self.assertEqual(value, 1)

    @patch("cli_topsailai.core.input")
    def test_session_id_in_project_retrieves_context(self, mock_input):
        cli_state.current_scope = "project"
        project_entries = [
            {"session_id": "proj-s1", "project_workspace": "/work/a"},
            {"session_id": "proj-s2", "project_workspace": "/work/b"},
        ]
        mock_input.return_value = "/session proj-s1"
        action, value = prompt_selection(project_entries, "/task")
        self.assertEqual(action, "session_id")
        self.assertEqual(value, "proj-s1")

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_session_missing_arg_in_project_shows_usage(self, mock_input, mock_print):
        cli_state.current_scope = "project"
        project_entries = [
            {"session_id": "proj-s1", "project_workspace": "/work/a"},
        ]
        mock_input.side_effect = ["/session", "q"]
        action, value = prompt_selection(project_entries, "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: /session" in str(call) for call in mock_print.call_args_list)
        )


    @patch("cli_topsailai.core.input")
    def test_cd_from_project_returns_to_workspace(self, mock_input):
        cli_state.current_scope = "project"
        cli_state.yaml_commands = [
            {
                "cmd": "/cd",
                "scopes": ["project"],
                "shell": "",
            }
        ]
        mock_input.return_value = "/cd"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "yaml_handled")

    @patch("cli_topsailai.core.input")
    def test_bare_cd_from_project_with_real_yaml(self, mock_input):
        """Bare 'cd' from project scope must match the real topsailai.yaml."""
        from cli_topsailai.yaml_commands import load_yaml_commands

        cli_state.current_scope = "project"
        cli_state.yaml_commands = load_yaml_commands()
        mock_input.return_value = "cd"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "yaml_handled")


    @patch("cli_topsailai.core.input")
    def test_prompt_selection_r_with_limit(self, mock_input):
        """'r 30' in project scope updates the limit and triggers refresh."""
        cli_state.current_scope = "project"
        mock_input.return_value = "r 30"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "show_recent_projects")
        self.assertEqual(cli_state.project_scope_limit, 30)

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_prompt_selection_r_invalid_limit(self, mock_input, mock_print):
        """'r abc' prints an error and does not refresh."""
        cli_state.current_scope = "project"
        mock_input.side_effect = ["r abc", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Invalid limit" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_prompt_selection_r_zero_limit(self, mock_input, mock_print):
        """'r 0' prints an error and does not refresh."""
        cli_state.current_scope = "project"
        mock_input.side_effect = ["r 0", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("positive integer" in str(call) for call in mock_print.call_args_list)
        )

class TestWorkspaceAgentCommand(unittest.TestCase):
    """Tests for /agent command support in workspace scope."""

    def setUp(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state.workspace_showing_managed_projects = False

    def tearDown(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state.workspace_showing_managed_projects = False
        cli_state._child_processes.clear()
    @patch("cli_topsailai.core.input")
    def test_prompt_selection_agent_in_workspace(self, mock_input):
        """/agent argument is parsed in workspace scope."""
        mock_input.return_value = "/agent /path/to/project"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "agent")
        self.assertEqual(value, "/path/to/project")

    @patch("cli_topsailai.yaml_commands.handle_yaml_command")
    @patch("cli_topsailai.core.input")
    def test_bare_agent_in_workspace_uses_yaml(self, mock_input, mock_handle_yaml):
        """Bare 'agent' in workspace scope must match the real topsailai.yaml."""
        from cli_topsailai.yaml_commands import load_yaml_commands

        cli_state.yaml_commands = load_yaml_commands()
        mock_handle_yaml.return_value = "yaml_handled"
        mock_input.return_value = "agent"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "yaml_handled")
        mock_handle_yaml.assert_called_once()

    @patch("cli_topsailai.core.input")
    def test_agent_with_args_in_workspace(self, mock_input):
        """'agent <folder>' without slash is treated as the new navigation command."""
        mock_input.return_value = "agent /path/to/project"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "agent")
        self.assertEqual(value, "/path/to/project")

    @patch("cli_topsailai.core.input")
    def test_resume_command_in_workspace(self, mock_input):
        """/resume argument is parsed in workspace scope."""
        mock_input.return_value = "/resume 1"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "resume")
        self.assertEqual(value, "1")

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_resume_missing_arg_in_workspace(self, mock_input, mock_print):
        """/resume with no argument prints usage and loops back."""
        cli_state.current_scope = "workspace"
        mock_input.side_effect = ["/resume", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: /resume" in str(call) for call in mock_print.call_args_list)
        )

    @patch("cli_topsailai.core.input")
    def test_agent_with_args_in_workspace_uses_explicit_branch_with_real_yaml(self, mock_input):
        """'agent <folder>' with real YAML loaded must use explicit branch, not YAML."""
        from cli_topsailai.yaml_commands import load_yaml_commands

        cli_state.yaml_commands = load_yaml_commands()
        mock_input.return_value = "agent /path/to/project"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "agent")
        self.assertEqual(value, "/path/to/project")

    @patch("cli_topsailai.core.input")
    def test_slash_agent_with_args_in_workspace_uses_explicit_branch_with_real_yaml(self, mock_input):
        """'/agent <folder>' with real YAML loaded must use explicit branch, not YAML."""
        from cli_topsailai.yaml_commands import load_yaml_commands

        cli_state.yaml_commands = load_yaml_commands()
        mock_input.return_value = "/agent /path/to/project"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "agent")
        self.assertEqual(value, "/path/to/project")

    @patch("cli_topsailai.core.input")
    def test_p_shows_managed_projects_in_workspace(self, mock_input):
        """'p' in workspace scope switches to the managed project list."""
        cli_state.current_scope = "workspace"
        mock_input.return_value = "p"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "show_managed_projects")

    @patch("cli_topsailai.core.input")
    def test_projects_alias_shows_managed_projects_in_workspace(self, mock_input):
        """'projects' in workspace scope switches to the managed project list."""
        cli_state.current_scope = "workspace"
        mock_input.return_value = "projects"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "show_managed_projects")

    @patch("cli_topsailai.core.input")
    def test_p_add_with_args_in_workspace(self, mock_input):
        """'p add <path> [name]' in workspace scope adds a managed project."""
        cli_state.current_scope = "workspace"
        mock_input.return_value = "p add /work/my-project my-project"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "add_managed_project")
        self.assertEqual(value, "/work/my-project my-project")

    @patch("cli_topsailai.core.input")
    def test_p_del_with_number_in_workspace(self, mock_input):
        """'p del <number>' in workspace scope deletes a managed project."""
        cli_state.current_scope = "workspace"
        mock_input.return_value = "p del 2"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "delete_managed_project")
        self.assertEqual(value, "2")

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_del_without_number_in_workspace_shows_usage(self, mock_input, mock_print):
        """'p del' without a number in workspace scope prints usage."""
        cli_state.current_scope = "workspace"
        mock_input.side_effect = ["p del", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: p del <number>" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_unknown_subcommand_in_workspace_shows_error(self, mock_input, mock_print):
        """Unknown 'p' subcommand in workspace scope prints an error."""
        cli_state.current_scope = "workspace"
        mock_input.side_effect = ["p foo", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Unknown project sub-command" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_numeric_input_in_workspace_projects_list_is_blocked(self, mock_input, mock_print):
        """Numeric input in workspace projects list is blocked with a prompt."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.side_effect = ["1", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any(
                "In projects list; supported commands: "
                "r/recent, p/projects, q/quit/exit, cd, p agent <number>" in str(call)
                for call in mock_print.call_args_list
            )
        )

    @patch("cli_topsailai.core.input")
    def test_r_in_workspace_projects_list_returns_refresh(self, mock_input):
        """'r' in workspace projects list returns refresh to restore task list."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.return_value = "r"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "refresh")
        self.assertIsNone(value)

    @patch("cli_topsailai.core.input")
    def test_p_in_workspace_projects_list_returns_show_managed_projects(self, mock_input):
        """'p' in workspace projects list returns show_managed_projects."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.return_value = "p"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "show_managed_projects")
        self.assertIsNone(value)

    @patch("cli_topsailai.core.input")
    def test_q_in_workspace_projects_list_returns_quit(self, mock_input):
        """'q' in workspace projects list returns quit."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.return_value = "q"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertIsNone(value)

    @patch("cli_topsailai.core.input")
    def test_cd_in_workspace_projects_list_returns_refresh(self, mock_input):
        """'cd' in workspace projects list returns refresh to restore task list."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.return_value = "cd"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "refresh")
        self.assertIsNone(value)

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_unsupported_commands_in_workspace_projects_list_are_blocked(self, mock_input, mock_print):
        """Unsupported commands in workspace projects list are blocked."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        unsupported_commands = [
            "/send 1 hello",
            "/session 1",
            "/refresh",
            "/clean",
            "cd doc",
            "scopes",
            "/help",
            "agent 1",
            "1",
        ]
        mock_input.side_effect = unsupported_commands + ["q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        printed = "\n".join(str(call) for call in mock_print.call_args_list)
        expected_hint = (
            "In projects list; supported commands: "
            "r/recent, p/projects, q/quit/exit, cd, p agent <number>"
        )
        self.assertIn(expected_hint, printed)
        self.assertEqual(printed.count(expected_hint), len(unsupported_commands))

    @patch("cli_topsailai.project_scope.launch_agent_in_folder")
    @patch("cli_topsailai.project_scope.resolve_agent_folder")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_agent_folder_in_workspace(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resolve: MagicMock,
        mock_launch: MagicMock,
    ) -> None:
        """Long and short agent-mode options should launch identically."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
        }
        mock_discover.return_value = [log_file]
        mock_resolve.return_value = "/work/a"

        for option in ("--agent-mode", "-m"):
            with self.subTest(option=option):
                mock_prompt.side_effect = [("agent", "/work/a"), ("quit", None)]

                main([option, "tmux"])

                mock_resolve.assert_called_once_with("/work/a", [log_file])
                mock_launch.assert_called_once_with("/work/a", agent_mode="tmux")
                mock_resolve.reset_mock()
                mock_launch.reset_mock()

    @patch("cli_topsailai.project_scope.launch_agent_in_folder")
    @patch("cli_topsailai.project_scope.resolve_agent_folder")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_agent_number_in_workspace(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resolve: MagicMock,
        mock_launch: MagicMock,
    ) -> None:
        """/agent with a number resolves via the workspace log file list."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
        }
        mock_discover.return_value = [log_file]
        mock_prompt.side_effect = [("agent", "1"), ("quit", None)]
        mock_resolve.return_value = "/work/a"

        main(["--agent-mode", "raw"])

        mock_resolve.assert_called_once_with("1", [log_file])
        mock_launch.assert_called_once_with("/work/a", agent_mode="raw")
    @patch("cli_topsailai.core._detect_agent_mode")
    @patch("cli_topsailai.project_scope.launch_agent_in_folder")
    @patch("cli_topsailai.project_scope.resolve_agent_folder")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_agent_default_mode_is_auto_detected(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resolve: MagicMock,
        mock_launch: MagicMock,
        mock_detect: MagicMock,
    ) -> None:
        """Without --agent-mode, main() auto-detects and forwards the mode."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
        }
        mock_discover.return_value = [log_file]
        mock_prompt.side_effect = [("agent", "/work/a"), ("quit", None)]
        mock_resolve.return_value = "/work/a"
        mock_detect.return_value = "dtach"

        main([])

        mock_detect.assert_called_once_with()
        mock_launch.assert_called_once_with("/work/a", agent_mode="dtach")

    @patch("cli_topsailai.core.input")
    def test_p_agent_number_in_managed_project_list(self, mock_input):
        """'p agent <number>' in managed-project list returns the dedicated action."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.return_value = "p agent 2"
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "agent_managed_project")
        self.assertEqual(value, "2")
    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_agent_number_in_workspace_task_list_is_rejected(self, mock_input, mock_print):
        """'p agent <number>' is rejected in ordinary workspace task list."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = False
        mock_input.side_effect = ["p agent 2", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any(
                "Unknown project sub-command" in str(call)
                for call in mock_print.call_args_list
            )
        )
    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_agent_without_number_in_managed_project_list_shows_usage(self, mock_input, mock_print):
        """'p agent' without a number in managed-project list prints usage."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.side_effect = ["p agent", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: p agent <number>" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_agent_non_numeric_in_managed_project_list_shows_usage(self, mock_input, mock_print):
        """'p agent <non-numeric>' in managed-project list prints usage."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.side_effect = ["p agent abc", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: p agent <number>" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_agent_zero_in_managed_project_list_shows_usage(self, mock_input, mock_print):
        """'p agent 0' in managed-project list prints usage."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.side_effect = ["p agent 0", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: p agent <number>" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_agent_negative_in_managed_project_list_shows_usage(self, mock_input, mock_print):
        """'p agent -1' in managed-project list prints usage."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = True
        mock_input.side_effect = ["p agent -1", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Usage: p agent <number>" in str(call) for call in mock_print.call_args_list)
        )

    @patch("builtins.print")
    @patch("cli_topsailai.core.input")
    def test_p_agent_in_project_scope_is_unknown(self, mock_input, mock_print):
        """'p agent' in project scope is treated as an unknown subcommand."""
        cli_state.current_scope = "project"
        cli_state.workspace_showing_managed_projects = False
        mock_input.side_effect = ["p agent 1", "q"]
        action, value = prompt_selection([], "/task")
        self.assertEqual(action, "quit")
        self.assertTrue(
            any("Unknown project sub-command" in str(call) for call in mock_print.call_args_list)
        )

    @patch("cli_topsailai.project_scope.build_managed_project_list")
    @patch("cli_topsailai.project_scope.launch_agent_in_folder")
    @patch("cli_topsailai.project_scope.resolve_agent_folder")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_p_agent_number_in_workspace_launches_managed_project(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resolve: MagicMock,
        mock_launch: MagicMock,
        mock_build_managed: MagicMock,
    ) -> None:
        """'p agent <number>' in workspace managed-project list uses managed entries."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
        }
        managed_entry = {
            "no": 1,
            "name": "project-a",
            "path": "/work/managed-a",
        }
        mock_discover.return_value = [log_file]
        mock_build_managed.return_value = [managed_entry]
        mock_prompt.side_effect = [
            ("show_managed_projects", None),
            ("agent_managed_project", "1"),
            ("quit", None),
        ]
        mock_resolve.return_value = "/work/managed-a"

        main(["--agent-mode", "raw"])

        mock_resolve.assert_called_once_with("1", [managed_entry])
        mock_launch.assert_called_once_with("/work/managed-a", agent_mode="raw")

    @patch("cli_topsailai.project_scope.build_managed_project_list")
    @patch("cli_topsailai.project_scope.launch_agent_in_folder")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_p_agent_out_of_range_in_workspace_does_not_launch(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_launch: MagicMock,
        mock_build_managed: MagicMock,
    ) -> None:
        """'p agent <out-of-range>' does not launch an agent."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
        }
        managed_entry = {
            "no": 1,
            "name": "project-a",
            "path": "/work/managed-a",
        }
        mock_discover.return_value = [log_file]
        mock_build_managed.return_value = [managed_entry]
        mock_prompt.side_effect = [
            ("show_managed_projects", None),
            ("agent_managed_project", "2"),
            ("quit", None),
        ]

        main(["--agent-mode", "raw"])

        mock_launch.assert_not_called()


class TestResumeCommand(unittest.TestCase):
    """Tests for resume command forwarding agent_mode."""

    def setUp(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None

    def tearDown(self):
        cli_state.current_scope = "workspace"
        cli_state.current_session_id = None
        cli_state.yaml_commands = []
        cli_state.history_manager = None
        cli_state._child_processes.clear()

    @patch("cli_topsailai.project_scope.resume_session_result")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_resume_forwards_agent_mode_in_workspace(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resume: MagicMock,
    ) -> None:
        """Workspace-scope /resume delegates to the strict resume boundary."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
            "status": "Idle",
            "ctime": 1710000000,
            "mtime": 1710000000,
        }
        mock_discover.return_value = [log_file]
        mock_resume.return_value = 0
        mock_prompt.side_effect = [("resume", "1"), ("quit", None)]

        main(["--agent-mode", "tmux"])

        mock_resume.assert_called_once()
        positional, kwargs = mock_resume.call_args
        self.assertEqual(kwargs.get("agent_mode"), "tmux")
        self.assertEqual(positional[0], "s1")
        self.assertIs(kwargs.get("emit_status"), False)

    @patch("cli_topsailai.project_scope.resume_session_result")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_resume_invalid_number_in_workspace(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resume: MagicMock,
    ) -> None:
        """/resume with an out-of-range number in workspace prints an error."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
            "status": "Idle",
            "ctime": 1710000000,
            "mtime": 1710000000,
        }
        mock_discover.return_value = [log_file]
        mock_prompt.side_effect = [("resume", "5"), ("quit", None)]

        main([])

        mock_resume.assert_not_called()

    @patch("cli_topsailai.project_scope.resume_session_result")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_resume_temp_session_in_workspace_rejected(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resume: MagicMock,
    ) -> None:
        """/resume for a temporary session in workspace is rejected."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "topsailai.1234.session.stdout",
            "path": "/task/topsailai.1234.session.stdout",
            "session_id": "(temp)",
            "project_workspace": "/work/a",
            "status": "Idle",
            "ctime": 1710000000,
            "mtime": 1710000000,
        }
        mock_discover.return_value = [log_file]
        mock_prompt.side_effect = [("resume", "1"), ("quit", None)]

        main([])

        mock_resume.assert_not_called()

    @patch("cli_topsailai.project_scope.resume_session_result")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_resume_missing_workspace_uses_history_lookup(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resume: MagicMock,
    ) -> None:
        """A workspace-less entry is resolved by the strict boundary, not the CLI."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "status": "Idle",
            "ctime": 1710000000,
            "mtime": 1710000000,
        }
        mock_discover.return_value = [log_file]
        mock_resume.return_value = 0
        mock_prompt.side_effect = [("resume", "1"), ("quit", None)]

        main([])

        mock_resume.assert_called_once()
        self.assertEqual(mock_resume.call_args[0][0], "s1")


    @patch("builtins.print")
    @patch("cli_topsailai.project_scope.resume_session_result")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_resume_missing_workspace_no_history_prints_error(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resume: MagicMock,
        mock_print: MagicMock,
    ) -> None:
        """A workspace-less entry still reaches the strict boundary, which decides."""
        from cli_topsailai.core import main

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "status": "Idle",
            "ctime": 1710000000,
            "mtime": 1710000000,
        }
        mock_discover.return_value = [log_file]
        mock_resume.return_value = 4
        mock_prompt.side_effect = [("resume", "1"), ("quit", None)]

        main([])

        mock_resume.assert_called_once()
        self.assertEqual(mock_resume.call_args[0][0], "s1")


    @patch("cli_topsailai.project_scope.resume_session_result")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    def test_resume_forwards_agent_mode_in_project(
        self,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        mock_resume: MagicMock,
    ) -> None:
        """Project-scope /resume delegates to the strict resume boundary."""
        from cli_topsailai.core import main
        cli_state.current_scope = "project"

        log_file = {
            "filename": "s1.1234.session.stdout",
            "path": "/task/s1.1234.session.stdout",
            "session_id": "s1",
            "project_workspace": "/work/a",
            "ctime": 1710000000,
            "mtime": 1710000000,
        }
        mock_discover.return_value = [log_file]
        mock_resume.return_value = 0
        mock_prompt.side_effect = [("resume", "1"), ("quit", None)]

        main(["--agent-mode", "tmux"])

        mock_resume.assert_called_once()
        _positional, kwargs = mock_resume.call_args
        self.assertEqual(kwargs.get("agent_mode"), "tmux")
        self.assertIs(kwargs.get("emit_status"), False)


class TestWorkspaceFlag(unittest.TestCase):
    """Tests for -w / --workspace early-exit flag."""

    @patch("cli_topsailai.core._print_workspace_table")
    @patch("cli_topsailai.core.sys.exit")
    def test_short_flag_prints_workspace_and_exits(
        self,
        mock_exit: MagicMock,
        mock_print_workspace: MagicMock,
    ) -> None:
        """-w should display the workspace list and exit immediately."""
        from cli_topsailai.core import main

        mock_exit.side_effect = SystemExit(0)

        with self.assertRaises(SystemExit):
            main(["-w"])

        mock_print_workspace.assert_called_once_with(include_completed=False, session_ids=None, local_only=False)
        mock_exit.assert_called_once_with(0)

    @patch("cli_topsailai.core._print_workspace_table")
    @patch("cli_topsailai.core.sys.exit")
    def test_long_flag_prints_workspace_and_exits(
        self,
        mock_exit: MagicMock,
        mock_print_workspace: MagicMock,
    ) -> None:
        """--workspace should display the workspace list and exit immediately."""
        from cli_topsailai.core import main

        mock_exit.side_effect = SystemExit(0)

        with self.assertRaises(SystemExit):
            main(["--workspace"])

        mock_print_workspace.assert_called_once_with(include_completed=False, session_ids=None, local_only=False)
        mock_exit.assert_called_once_with(0)

    @patch("cli_topsailai.core._print_workspace_table")
    @patch("cli_topsailai.history.HistoryManager")
    @patch("cli_topsailai.history.load_readline_history")
    @patch("cli_topsailai.completer.setup_tab_completion")
    @patch("cli_topsailai.core.prompt_selection")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    def test_without_flag_enters_interactive_mode(
        self,
        _mock_header: MagicMock,
        _mock_table: MagicMock,
        _mock_enrich: MagicMock,
        mock_discover: MagicMock,
        mock_prompt: MagicMock,
        _mock_setup_tab: MagicMock,
        _mock_load_history: MagicMock,
        _mock_history: MagicMock,
        mock_print_workspace: MagicMock,
    ) -> None:
        """Without -w, main() should enter the normal interactive loop."""
        from cli_topsailai.core import main

        mock_discover.return_value = []
        mock_prompt.side_effect = [("quit", None)]

        main([])

        mock_print_workspace.assert_not_called()
        mock_prompt.assert_called_once()


class TestWorkspaceFormat(unittest.TestCase):
    """Tests for the workspace JSON output format."""

    def _enriched_json_item(self, row, index):
        """Exercise the shared observation boundary before JSON rendering."""
        from cli_topsailai.core import _workspace_json_item
        from cli_topsailai.formatting import enrich_workspace_rows

        enrich_workspace_rows([row], "/fake/home")
        return _workspace_json_item(row, index)

    @patch("cli_topsailai.core._print_workspace_json")
    def test_short_format_option_dispatches_json(self, mock_print_json: MagicMock) -> None:
        """The short format option selects JSON output."""
        from cli_topsailai.core import main

        with self.assertRaises(SystemExit) as raised:
            main(["workspace", "-f", "json"])

        self.assertEqual(raised.exception.code, 0)
        mock_print_json.assert_called_once_with(include_completed=False, session_ids=None, local_only=False, include_runtime=False, include_session_status=False)

    @patch("cli_topsailai.core._print_workspace_json")
    def test_long_format_option_dispatches_json(self, mock_print_json: MagicMock) -> None:
        """The long format option selects JSON output."""
        from cli_topsailai.core import main

        with self.assertRaises(SystemExit) as raised:
            main(["workspace", "--format", "json"])

        self.assertEqual(raised.exception.code, 0)
        mock_print_json.assert_called_once_with(include_completed=False, session_ids=None, local_only=False, include_runtime=False, include_session_status=False)

    @patch("cli_topsailai.core._print_workspace_json")
    def test_list_json_selects_json_over_default_table(self, mock_print_json: MagicMock) -> None:
        """An explicit list JSON selection overrides the default table format."""
        from cli_topsailai.core import main

        with self.assertRaises(SystemExit) as raised:
            main(["workspace", "list", "--json"])

        self.assertEqual(raised.exception.code, 0)
        mock_print_json.assert_called_once_with(include_completed=False, session_ids=None, local_only=False, include_runtime=False, include_session_status=False)

    @patch("cli_topsailai.core._print_workspace_json")
    def test_list_inherits_workspace_json_format(self, mock_print_json: MagicMock) -> None:
        """The list command inherits the workspace-scope JSON format."""
        from cli_topsailai.core import main

        with self.assertRaises(SystemExit) as raised:
            main(["workspace", "--format", "json", "list"])

        self.assertEqual(raised.exception.code, 0)
        mock_print_json.assert_called_once_with(include_completed=False, session_ids=None, local_only=False, include_runtime=False, include_session_status=False)

    @patch("cli_topsailai.core._print_workspace_table")
    def test_list_defaults_to_table(self, mock_table: MagicMock) -> None:
        """The list command defaults to the human-readable table."""
        from cli_topsailai.core import main

        with self.assertRaises(SystemExit) as raised:
            main(["workspace", "list"])

        self.assertEqual(raised.exception.code, 0)
        mock_table.assert_called_once_with(include_completed=False, session_ids=None, local_only=False)

    @patch("cli_topsailai.core._print_workspace_table")
    def test_workspace_without_format_preserves_table(self, mock_table: MagicMock) -> None:
        """The workspace command keeps the existing table output by default."""
        from cli_topsailai.core import main

        with self.assertRaises(SystemExit) as raised:
            main(["workspace"])

        self.assertEqual(raised.exception.code, 0)
        mock_table.assert_called_once_with(include_completed=False, session_ids=None, local_only=False)

    def test_invalid_or_missing_format_is_rejected(self) -> None:
        """Argparse rejects unsupported and missing format values."""
        from cli_topsailai.core import main

        for argv in (["workspace", "-f", "yaml"], ["workspace", "--format"]):
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit) as raised:
                    main(argv)
                self.assertEqual(raised.exception.code, 2)

    @patch("sys.stdout", new_callable=io.StringIO)
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.paths.get_topsailai_home", return_value="/fake/home")
    def test_json_output_is_valid_for_empty_workspace(
        self,
        _mock_home: MagicMock,
        mock_discover: MagicMock,
        mock_enrich: MagicMock,
        mock_stdout: io.StringIO,
    ) -> None:
        """An empty workspace emits one valid JSON document without ANSI text."""
        from cli_topsailai.core import _print_workspace_json

        mock_discover.return_value = []
        _print_workspace_json()

        output = mock_stdout.getvalue()
        payload = json.loads(output)
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["home"], "/fake/home")
        self.assertEqual(payload["task_dir"], "/fake/home/workspace/task")
        self.assertNotIn("\x1b", output)
        mock_enrich.assert_called_once_with([])

    @patch("sys.stdout", new_callable=io.StringIO)
    @patch("cli_topsailai.formatting.is_session_pipe_open", return_value=False)
    @patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.ALIVE)
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.paths.get_topsailai_home", return_value="/fake/home")
    def test_json_items_preserve_order_and_types(
        self,
        _mock_home: MagicMock,
        mock_discover: MagicMock,
        mock_enrich: MagicMock,
        _mock_pid_state: MagicMock,
        _mock_pipe: MagicMock,
        mock_stdout: io.StringIO,
    ) -> None:
        """JSON items retain discovery order and machine-readable field types."""
        from cli_topsailai.core import _print_workspace_json

        records = [
            {
                "filename": "old.101.session.stdout",
                "session_id": "old",
                "is_task": False,
                "pid": 101,
                "ctime": 10.5,
            },
            {
                "filename": "new.202.step.task.stdout",
                "session_id": "new",
                "is_task": True,
                "pid": 202,
                "ctime": 20.5,
            },
        ]
        mock_discover.return_value = records

        def enrich(items):
            for item in items:
                item["session_name"] = f"name-{item['session_id']}"
                item["project_workspace"] = f"/work/{item['session_id']}"

        mock_enrich.side_effect = enrich
        _print_workspace_json()

        payload = json.loads(mock_stdout.getvalue())
        self.assertEqual(payload["total"], 2)
        self.assertEqual([item["filename"] for item in payload["items"]], [
            "old.101.session.stdout",
            "new.202.step.task.stdout",
        ])
        self.assertEqual([item["no"] for item in payload["items"]], [1, 2])
        self.assertIsInstance(payload["items"][0]["pid"], int)
        self.assertIs(payload["items"][0]["is_task"], False)
        self.assertIs(payload["items"][1]["is_task"], True)
        self.assertEqual(payload["items"][0]["status"], "running")
        self.assertRegex(
            payload["items"][0]["created_at"],
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{4}$",
        )

    def test_json_item_created_at_is_null_without_ctime(self) -> None:
        """A log record without a creation time emits a JSON null value."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item({}, 1)

        self.assertIsNone(item["created_at"])

    def test_json_item_reports_empty_session_id_for_a_temporary_session(self) -> None:
        """A temporary row reports the absent identity, not the display label."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item(
            {"filename": "topsailai.4109219.session.stdout",
             "session_id": "(temp)", "is_task": False, "pid": 4109219},
            1,
        )

        self.assertEqual(item["session_id"], "")
        self.assertIsNone(item["session_qualifier"])

    def test_json_item_reports_empty_session_id_for_a_temporary_task_row(self) -> None:
        """A temporary task row also reports the absent identity."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item(
            {"filename": "topsailai.4109219.step.task.stdout",
             "session_id": "(temp)", "is_task": True, "pid": 4109219},
            1,
        )

        self.assertEqual(item["session_id"], "")
        self.assertEqual(item["session_qualifier"], "task")

    def test_json_item_keeps_a_real_session_id(self) -> None:
        """An ordinary row keeps its exact session ID."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item(
            {"filename": "20261111094237.1686809.session.stdout",
             "session_id": "20261111094237", "is_task": False, "pid": 1686809},
            1,
        )

        self.assertEqual(item["session_id"], "20261111094237")

    def test_table_still_renders_the_temporary_display_label(self) -> None:
        """The display contract is unchanged, so the table keeps ``(temp)``."""
        from cli_topsailai.log_files import display_session_id

        self.assertEqual(display_session_id("(temp)"), "(temp)")
        self.assertEqual(display_session_id("(temp)", is_task=True), "(task) (temp)")

    @patch("cli_topsailai.formatting.is_session_pipe_open", return_value=True)
    @patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.ALIVE)
    def test_json_item_status_is_input_when_session_pipe_is_open(
        self,
        mock_pid_state: MagicMock,
        mock_pipe: MagicMock,
    ) -> None:
        """A live session with an open input pipe is reported as input."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item({"pid": 1234}, 1)

        self.assertEqual(item["status"], "input")
        self.assertEqual(item["pid"], 1234)
        mock_pid_state.assert_called_once_with(1234)
        mock_pipe.assert_called_once()

    @patch("cli_topsailai.formatting.is_session_pipe_open", return_value=False)
    @patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.ALIVE)
    def test_json_item_status_is_idle_when_process_is_not_alive(
        self,
        mock_pid_state: MagicMock,
        mock_pipe: MagicMock,
    ) -> None:
        """A process-not-found probe is reported as idle."""
        from cli_topsailai.core import _workspace_json_item

        mock_pid_state.return_value = ProcessState.DEAD
        item = self._enriched_json_item({"pid": 1234}, 1)

        self.assertEqual(item["status"], "idle")
        self.assertIsNone(item["pid"])
        mock_pid_state.assert_called_once_with(1234)
        mock_pipe.assert_not_called()

    def test_json_item_status_is_idle_without_a_pid(self) -> None:
        """A log record without a PID is reported as idle."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item({}, 1)

        self.assertEqual(item["status"], "idle")
        self.assertIsNone(item["pid"])

    @patch("cli_topsailai.formatting.is_session_pipe_open")
    @patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.UNKNOWN)
    def test_json_item_status_is_idle_on_permission_error(
        self,
        mock_pid_state: MagicMock,
        mock_pipe: MagicMock,
    ) -> None:
        """A permission error during the PID probe is reported as idle."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item({"pid": 1234}, 1)

        self.assertEqual(item["status"], "idle")
        self.assertIsNone(item["pid"])
        mock_pipe.assert_not_called()

    @patch("cli_topsailai.formatting.is_session_pipe_open")
    @patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.UNKNOWN)
    def test_json_item_status_is_idle_on_other_os_error(
        self,
        mock_pid_state: MagicMock,
        mock_pipe: MagicMock,
    ) -> None:
        """An unexpected OS error during the PID probe is reported as idle."""
        from cli_topsailai.core import _workspace_json_item

        item = self._enriched_json_item({"pid": 1234}, 1)

        self.assertEqual(item["status"], "idle")
        self.assertIsNone(item["pid"])
        mock_pipe.assert_not_called()



class TestPrintWorkspaceTable(unittest.TestCase):
    """Tests for the _print_workspace_table helper."""

    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.paths.get_topsailai_home")
    def test_prints_table_when_files_exist(
        self,
        mock_get_home: MagicMock,
        mock_discover: MagicMock,
        mock_enrich: MagicMock,
        mock_header: MagicMock,
        mock_table: MagicMock,
    ) -> None:
        """_print_workspace_table should discover, enrich, and print files."""
        from cli_topsailai.core import _print_workspace_table

        mock_get_home.return_value = "/fake/home"
        log_file = {"filename": "s1.1234.session.stdout", "session_id": "s1"}
        mock_discover.return_value = [log_file]

        _print_workspace_table()

        mock_get_home.assert_called_once()
        mock_discover.assert_called_once_with("/fake/home/workspace/task")
        mock_enrich.assert_called_once_with([log_file])
        mock_header.assert_called_once_with("TopsailAI Task Watcher")
        mock_table.assert_called_once()
        self.assertEqual(mock_table.call_args.args, ([log_file],))
        self.assertIn("agent_stats_by_filename", mock_table.call_args.kwargs)

    @patch("builtins.print")
    @patch("cli_topsailai.formatting.print_table")
    @patch("cli_topsailai.formatting.print_header")
    @patch("cli_topsailai.session_info.enrich_files_with_session_names")
    @patch("cli_topsailai.log_files.discover_log_files")
    @patch("cli_topsailai.paths.get_topsailai_home")
    def test_prints_warning_when_empty(
        self,
        mock_get_home: MagicMock,
        mock_discover: MagicMock,
        _mock_enrich: MagicMock,
        mock_header: MagicMock,
        mock_table: MagicMock,
        mock_print: MagicMock,
    ) -> None:
        """_print_workspace_table should warn when no log files are found."""
        from cli_topsailai.core import _print_workspace_table

        mock_get_home.return_value = "/fake/home"
        mock_discover.return_value = []

        _print_workspace_table()

        mock_header.assert_called_once_with("TopsailAI Task Watcher")
        mock_table.assert_not_called()
        self.assertTrue(
            any("No .stdout log files" in str(call) for call in mock_print.call_args_list)
        )



class TestProjectSubcommand(unittest.TestCase):
    """Tests for non-interactive ``topsailai project`` subcommands."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.projects_path = os.path.join(self.tmp.name, ".projects.jsonl")

    def _patch_path(self):
        return patch(
            "cli_topsailai.projects._get_projects_path",
            return_value=self.projects_path,
        )

    def _load_projects(self):
        """Load projects directly from the temp registry file."""
        return projects.load_projects()

    def test_unrelated_argv_returns_none(self):
        """Non-project arguments must not be handled here."""
        self.assertIsNone(_try_handle_project_subcommand(["--workspace"]))

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_list_empty_registry(self, mock_stdout):
        """``project list`` with no entries prints an empty list and exits 0."""
        with self._patch_path():
            code = _try_handle_project_subcommand(["project", "list"])
        self.assertEqual(code, 0)
        self.assertIn("No managed projects", mock_stdout.getvalue())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_list_shows_managed_projects(self, mock_stdout):
        """``project list`` displays stored projects with row numbers."""
        project_dir = os.path.join(self.tmp.name, "listed-project")
        os.makedirs(project_dir)
        with self._patch_path():
            _try_handle_project_subcommand(["project", "add", project_dir, "Listed"])
            code = _try_handle_project_subcommand(["project", "list"])
        self.assertEqual(code, 0)
        output = mock_stdout.getvalue()
        self.assertIn("Listed", output)
        self.assertIn(project_dir, output)

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_list_json_empty_registry_is_array(self, mock_stdout):
        """``project list --json`` on an empty registry prints ``[]``."""
        with self._patch_path():
            code = _try_handle_project_subcommand(["project", "list", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(mock_stdout.getvalue()), [])

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_list_json_emits_records_with_row_numbers(self, mock_stdout):
        """``project list --json`` emits stored fields plus the 1-based row number."""
        project_dir = os.path.join(self.tmp.name, "json-project")
        os.makedirs(project_dir)
        with self._patch_path():
            with patch("sys.stdout", new_callable=io.StringIO):
                _try_handle_project_subcommand(
                    ["project", "add", project_dir, "JsonProject"]
                )
            code = _try_handle_project_subcommand(["project", "list", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(mock_stdout.getvalue())
        self.assertEqual(len(payload), 1)
        record = payload[0]
        self.assertEqual(record["no"], 1)
        self.assertEqual(record["name"], "JsonProject")
        self.assertEqual(record["path"], project_dir)
        self.assertIn("created_at", record)
        self.assertIn("updated_at", record)

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_list_json_has_no_table_or_warning(self, mock_stdout):
        """JSON output must not mix in table decoration or warning text."""
        project_dir = os.path.join(self.tmp.name, "clean-json-project")
        os.makedirs(project_dir)
        with self._patch_path():
            with patch("sys.stdout", new_callable=io.StringIO):
                _try_handle_project_subcommand(["project", "add", project_dir])
            _try_handle_project_subcommand(["project", "list", "--json"])
        output = mock_stdout.getvalue()
        self.assertNotIn("No managed projects", output)
        self.assertNotIn("Total:", output)
        self.assertNotIn(Colors.RED, output)
        self.assertNotIn(Colors.YELLOW, output)

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_list_rejects_unknown_option(self, mock_stdout):
        """An option other than ``--json`` is a usage error with exit code 2."""
        with self._patch_path():
            code = _try_handle_project_subcommand(
                ["project", "list", "--table"]
            )
        self.assertEqual(code, 2)
        self.assertIn("Usage: topsailai project list [--json]", mock_stdout.getvalue())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_main_parses_list_json(self, mock_stdout):
        """The public CLI parser dispatches ``project list --json``."""
        from cli_topsailai.core import main

        project_dir = os.path.join(self.tmp.name, "main-json-project")
        os.makedirs(project_dir)
        with self._patch_path():
            with patch("sys.stdout", new_callable=io.StringIO):
                _try_handle_project_subcommand(
                    ["project", "add", project_dir, "MainJson"]
                )
            with self.assertRaises(SystemExit) as exit_info:
                main(["project", "list", "--json"])

        self.assertEqual(exit_info.exception.code, 0)
        payload = json.loads(mock_stdout.getvalue())
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["name"], "MainJson")

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_main_ignores_unknown_list_option(self, mock_stdout):
        """The public parser tolerates unknown options and prints the table."""
        from cli_topsailai.core import main

        project_dir = os.path.join(self.tmp.name, "main-table-project")
        os.makedirs(project_dir)
        with self._patch_path():
            with patch("sys.stdout", new_callable=io.StringIO):
                _try_handle_project_subcommand(
                    ["project", "add", project_dir, "MainTable"]
                )
            with self.assertRaises(SystemExit) as exit_info:
                main(["project", "list", "--table"])

        self.assertEqual(exit_info.exception.code, 0)
        output = mock_stdout.getvalue()
        self.assertIn("MainTable", output)
        self.assertIn("Total:", output)
        self.assertNotIn("[ERROR]", output)

    @patch("cli_topsailai.project_scope.print_project_table")
    @patch("cli_topsailai.project_scope.build_project_list")
    def test_list_sessions_uses_project_scope_default_limit(
        self, mock_build, mock_print
    ):
        """``project list_sessions`` reuses the interactive project session list."""
        entries = [{"session_id": "session-a", "project_workspace": "/work/a"}]
        mock_build.return_value = entries

        code = _try_handle_project_subcommand(["project", "list_sessions"])

        self.assertEqual(code, 0)
        mock_build.assert_called_once_with(limit=30)
        mock_print.assert_called_once_with(entries)

    @patch("cli_topsailai.project_scope.print_project_table")
    @patch("cli_topsailai.project_scope.build_project_list")
    def test_list_sessions_empty_results_are_successful_warning(
        self, mock_build, mock_print
    ):
        """An empty session list warns and exits successfully."""
        mock_build.return_value = []
        with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
            code = _try_handle_project_subcommand(["project", "list_sessions"])

        self.assertEqual(code, 0)
        self.assertIn("No sessions with project_workspace found", mock_stdout.getvalue())
        mock_print.assert_not_called()

    @patch("cli_topsailai.project_scope.print_project_table")
    @patch("cli_topsailai.project_scope.build_project_list")
    def test_main_parses_list_sessions_subcommand(self, mock_build, mock_print):
        """The public CLI parser dispatches ``project list_sessions``."""
        from cli_topsailai.core import main

        mock_build.return_value = [{"session_id": "session-a"}]
        with self.assertRaises(SystemExit) as exit_info:
            main(["project", "list_sessions"])

        self.assertEqual(exit_info.exception.code, 0)
        mock_build.assert_called_once_with(limit=30)
        mock_print.assert_called_once_with(mock_build.return_value)

    @patch("cli_topsailai.project_scope.print_project_table")
    @patch("cli_topsailai.project_scope.build_project_list")
    def test_main_parses_list_sessions_json(self, mock_build, mock_print):
        """The public parser accepts ``--json`` and prints JSON output."""
        from cli_topsailai.core import main

        mock_build.return_value = [{"session_id": "session-a"}]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with self.assertRaises(SystemExit) as exit_info:
                main(["project", "list_sessions", "--json"])

        self.assertEqual(exit_info.exception.code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), mock_build.return_value)
        mock_build.assert_called_once_with(limit=30)
        mock_print.assert_not_called()

    @patch("cli_topsailai.project_scope.build_project_list", return_value=[])
    def test_list_sessions_empty_json_is_array(self, _mock_build):
        """Empty JSON output stays machine-readable as an empty array."""
        from cli_topsailai.core import _try_handle_project_subcommand

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            code = _try_handle_project_subcommand(
                ["project", "list_sessions", "--json"]
            )

        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), [])

    @patch("cli_topsailai.project_scope.print_project_table")
    @patch("cli_topsailai.project_scope.build_project_list")
    def test_history_alias_uses_project_scope_default_limit(
        self, mock_build, mock_print
    ):
        """The ``history`` alias is the same subcommand as ``list_sessions``."""
        entries = [{"session_id": "session-a", "project_workspace": "/work/a"}]
        mock_build.return_value = entries

        code = _try_handle_project_subcommand(["project", "history"])

        self.assertEqual(code, 0)
        mock_build.assert_called_once_with(limit=30)
        mock_print.assert_called_once_with(entries)

    @patch("cli_topsailai.project_scope.print_project_table")
    @patch("cli_topsailai.project_scope.build_project_list")
    def test_main_parses_history_alias_json(self, mock_build, mock_print):
        """The public parser accepts the alias and forwards ``--json``."""
        from cli_topsailai.core import main

        mock_build.return_value = [{"session_id": "session-a"}]
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with self.assertRaises(SystemExit) as exit_info:
                main(["project", "history", "--json"])

        self.assertEqual(exit_info.exception.code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), mock_build.return_value)
        mock_build.assert_called_once_with(limit=30)
        mock_print.assert_not_called()

    @patch("cli_topsailai.project_scope.build_project_list")
    def test_history_alias_usage_error_names_the_alias(self, mock_build):
        """An invalid option on the alias reports the same usage error."""
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            code = _try_handle_project_subcommand(["project", "history", "--bad"])

        self.assertEqual(code, 2)
        output = stdout.getvalue()
        self.assertIn("Usage: topsailai project list_sessions", output)
        self.assertIn("alias: history", output)
        mock_build.assert_not_called()

    def test_history_alias_is_declared_once(self):
        """The accepted spellings are derived from the single declaration."""
        from cli_topsailai.constants import (
            PROJECT_LIST_SESSIONS_ALIASES,
            PROJECT_LIST_SESSIONS_SPELLINGS,
        )

        self.assertEqual(PROJECT_LIST_SESSIONS_ALIASES, ("history",))
        self.assertEqual(
            PROJECT_LIST_SESSIONS_SPELLINGS,
            ("list_sessions",) + PROJECT_LIST_SESSIONS_ALIASES,
        )

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_unknown_subcommand_prints_error(self, mock_stdout):
        """Unknown project subcommands report an error and exit 1."""
        code = _try_handle_project_subcommand(["project", "foo"])
        self.assertEqual(code, 1)
        self.assertIn("Unknown project subcommand", mock_stdout.getvalue())

    @patch("sys.stdout", new_callable=io.StringIO)
    def test_add_missing_path_prints_usage(self, mock_stdout):
        """``project add`` without a path must report usage and exit 1."""
        code = _try_handle_project_subcommand(["project", "add"])
        self.assertEqual(code, 1)
        self.assertIn("Usage: topsailai project add <path>", mock_stdout.getvalue())

    def test_add_valid_path(self):
        """``project add <path>`` adds the project and exits 0."""
        project_dir = os.path.join(self.tmp.name, "my-project")
        os.makedirs(project_dir)
        with self._patch_path():
            code = _try_handle_project_subcommand(["project", "add", project_dir])
            loaded = self._load_projects()
        self.assertEqual(code, 0)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["path"], project_dir)

    def test_add_with_name(self):
        """``project add <path> <name>`` stores the provided name."""
        project_dir = os.path.join(self.tmp.name, "my-project")
        os.makedirs(project_dir)
        with self._patch_path():
            code = _try_handle_project_subcommand(
                ["project", "add", project_dir, "My Project"]
            )
            loaded = self._load_projects()
        self.assertEqual(code, 0)
        self.assertEqual(loaded[0]["name"], "My Project")

    def test_add_rejects_duplicate_path(self):
        """Adding the same resolved path twice must reject the duplicate."""
        project_dir = os.path.join(self.tmp.name, "my-project")
        os.makedirs(project_dir)
        with self._patch_path():
            self.assertEqual(
                _try_handle_project_subcommand(["project", "add", project_dir]), 0
            )
            code = _try_handle_project_subcommand(["project", "add", project_dir])
            loaded = self._load_projects()
        self.assertEqual(code, 1)
        self.assertEqual(len(loaded), 1)

    def test_add_resolves_relative_path(self):
        """Relative paths are resolved to absolute paths before storage."""
        project_dir = os.path.join(self.tmp.name, "rel-project")
        os.makedirs(project_dir)
        with self._patch_path():
            with patch.dict(os.environ, {"PWD": self.tmp.name}):
                code = _try_handle_project_subcommand(
                    ["project", "add", "rel-project"]
                )
            loaded = self._load_projects()
        self.assertEqual(code, 0)
        self.assertEqual(loaded[0]["path"], project_dir)

    def test_del_existing_path(self):
        """``project del <path>`` removes the matching project."""
        project_dir = os.path.join(self.tmp.name, "to-delete")
        os.makedirs(project_dir)
        with self._patch_path():
            _try_handle_project_subcommand(["project", "add", project_dir])
            code = _try_handle_project_subcommand(["project", "del", project_dir])
            loaded = self._load_projects()
        self.assertEqual(code, 0)
        self.assertEqual(loaded, [])

    def test_del_missing_path(self):
        """``project del <path>`` for an unknown path exits 1."""
        with self._patch_path():
            code = _try_handle_project_subcommand(
                ["project", "del", "/does/not/exist"]
            )
        self.assertEqual(code, 1)

    def test_del_resolves_relative_path(self):
        """Relative paths are resolved before matching for deletion."""
        project_dir = os.path.join(self.tmp.name, "rel-project")
        os.makedirs(project_dir)
        with self._patch_path():
            _try_handle_project_subcommand(["project", "add", project_dir])
            with patch.dict(os.environ, {"PWD": self.tmp.name}):
                code = _try_handle_project_subcommand(["project", "del", "rel-project"])
            loaded = self._load_projects()
        self.assertEqual(code, 0)
        self.assertEqual(loaded, [])

    @patch("cli_topsailai.project_scope.launch_agent_in_folder")
    def test_launch_folder_reuses_agent_launcher(self, mock_launch):
        """``project launch <folder>`` uses the project-scope agent launcher."""
        code = _try_handle_project_subcommand(
            ["project", "launch", "/work/project-a"], agent_mode="tmux"
        )
        self.assertEqual(code, 0)
        mock_launch.assert_called_once_with("/work/project-a", agent_mode="tmux")

    @patch("cli_topsailai.project_scope.resume_session_result")
    def test_resume_session_reuses_project_scope_resume(self, mock_resume):
        """``project resume <session>`` delegates to the strict resume boundary."""
        mock_resume.return_value = 0
        code = _try_handle_project_subcommand(
            ["project", "resume", "session-a"], agent_mode="dtach"
        )
        self.assertEqual(code, 0)
        mock_resume.assert_called_once_with("session-a", agent_mode="dtach")

    @patch("cli_topsailai.project_scope.resume_session_result")
    def test_resume_unknown_session_returns_error(self, mock_resume):
        """``project resume`` propagates the strict not-found exit code."""
        mock_resume.return_value = 3
        code = _try_handle_project_subcommand(
            ["project", "resume", "missing-session"], agent_mode="raw"
        )
        self.assertEqual(code, 3)
        mock_resume.assert_called_once_with("missing-session", agent_mode="raw")

    @patch("cli_topsailai.project_scope.resume_session_result")
    def test_resume_running_session_uses_existing_rejection(self, mock_resume):
        """Running-session rejection remains delegated to the strict boundary."""
        mock_resume.return_value = 5
        code = _try_handle_project_subcommand(
            ["project", "resume", "session-running"], agent_mode="raw"
        )
        self.assertEqual(code, 5)
        mock_resume.assert_called_once_with("session-running", agent_mode="raw")


if __name__ == "__main__":
    unittest.main()


def test_workspace_main_refresh_reobserves(tmp_path):
    """Initial display and refresh both consume freshly enriched observations."""
    from contextlib import ExitStack
    from cli_topsailai import core
    from cli_topsailai.session_driver import DriverObservation

    rows = [dict(filename="team.456.session.stdout", session_id="team", pid=456,
                 session_pid=456, ctime=1)]
    snapshots = []
    old_running, old_scope = cli_state.running, cli_state.current_scope
    old_history, old_yaml = cli_state.history_manager, cli_state.yaml_commands
    cli_state.running, cli_state.current_scope = True, "workspace"
    try:
        with ExitStack() as stack:
            for target in (
                "cli_topsailai.core.setup_signal_handlers",
                "cli_topsailai.history.HistoryManager",
                "cli_topsailai.history.load_readline_history",
                "cli_topsailai.completer.setup_tab_completion",
                "cli_topsailai.session_info.enrich_files_with_session_names",
                "cli_topsailai.session_info.enrich_running_unnamed_sessions",
                "cli_topsailai.process.cleanup_children",
                "cli_topsailai.formatting.print_header",
            ):
                stack.enter_context(patch(target))
            stack.enter_context(patch("cli_topsailai.paths.get_topsailai_home", return_value=str(tmp_path)))
            stack.enter_context(patch("cli_topsailai.yaml_commands.load_yaml_commands", return_value=[]))
            stack.enter_context(patch("cli_topsailai.log_files.discover_log_files", return_value=rows))
            stack.enter_context(patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.ALIVE))
            stack.enter_context(patch("cli_topsailai.formatting.is_session_pipe_open", return_value=False))
            observe = stack.enter_context(patch("cli_topsailai.session_driver.observe_driver",
                side_effect=[DriverObservation("-", "first"), DriverObservation("?", "second")]))
            stack.enter_context(patch("cli_topsailai.formatting.print_table",
                side_effect=lambda items, **_kwargs: snapshots.append(
                    items[0]["driver_observation"])))
            stack.enter_context(patch("cli_topsailai.core.prompt_selection",
                side_effect=[("refresh", None), ("quit", None)]))
            core.main([])
            assert observe.call_count == 2
        assert [snapshot.reason for snapshot in snapshots] == ["first", "second"]
        assert rows[0]["pid"] == 456 and rows[0]["workspace_status"] == "running"
        assert not list(tmp_path.iterdir())
    finally:
        cli_state.running, cli_state.current_scope = old_running, old_scope
        cli_state.history_manager, cli_state.yaml_commands = old_history, old_yaml


class TestWorkspaceDriverCommands(unittest.TestCase):
    """Checklist: syntax, scope, authority, dispatch, status and child reaping."""

    def setUp(self):
        """Isolate interactive scope state."""
        cli_state.current_scope = "workspace"
        cli_state.workspace_showing_managed_projects = False
        cli_state.history_manager = None
        cli_state.yaml_commands = []

    def tearDown(self):
        """Restore workspace state for existing tests."""
        self.setUp()

    def test_parse_driver(self):
        """Dispatch all valid syntaxes before YAML matching."""
        for text, action in (("/driver 2", "driver_meta"), ("/driver meta 2", "driver_meta"), ("/driver start 2", "driver_start"), ("/driver status 2", "driver_status"), ("/driver stop 2", "driver_stop"), ("/driver log 2", "driver_log")):
            with patch("cli_topsailai.core.input", return_value=text), patch("cli_topsailai.yaml_commands.match_yaml_command") as match:
                self.assertEqual(prompt_selection([], "/task"), (action, 2))
                match.assert_not_called()

    def test_invalid_syntax(self):
        """Reject malformed arguments without YAML fallback."""
        for text in ("/driver", "/driver status", "/driver log", "/driver meta", "/driver start", "/driver 0", "/driver -1", "/driver x", "/driver 1 2", "/driver status 1 2", "/driver log 1 2", "/driver meta 1 2", "/driver start 1 2", "/driver start 0", "/driver start x", "/driver +1", "/driver 1.0", "/driver stop", "/driver stop 0", "/driver stop 1 2", "/driver " + "1" * 5000):
            with self.subTest(text=text), patch("cli_topsailai.core.input", side_effect=[text, "q"]), patch("cli_topsailai.yaml_commands.match_yaml_command") as match, patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(prompt_selection([], "/task"), ("quit", None))
                self.assertIn("Usage: /driver <number>", output.getvalue())
                match.assert_not_called()

    def test_other_scopes(self):
        """Explicitly reject non-workspace and managed-project modes."""
        for scope, managed in (("project", False), ("session", False), ("doc", False), ("runtime", False), ("workspace", True)):
            cli_state.current_scope = scope
            cli_state.workspace_showing_managed_projects = managed
            with patch("cli_topsailai.core.input", side_effect=["/driver stop 1", "q"]), patch("sys.stdout", new_callable=io.StringIO) as output:
                prompt_selection([], "/task")
                self.assertIn("only available in the ordinary workspace", output.getvalue())

    def test_explicit_authority(self):
        """Preserve explicit overrides and fail closed on invalid configuration."""
        from cli_topsailai.core import _driver_authority
        with patch("pathlib.Path.is_file", return_value=True), patch("cli_topsailai.session_driver_config.os", new=type("Access", (), {"R_OK": 4, "access": staticmethod(lambda *args: True)})()), patch("cli_topsailai.session_driver_launcher.DriverAuthority.validate"):
            authority = _driver_authority({"TOPSAILAI_CLI_SESSION_DRIVER_ENTRY": "/installed/driver.py", "TOPSAILAI_CLI_SESSION_DRIVER_PYTHON": "/installed/python3"})
            self.assertEqual(str(authority.entry), "/installed/driver.py")
        with patch("cli_topsailai.session_driver_launcher.DriverAuthority.validate", side_effect=ValueError("bad")):
            self.assertIsNone(_driver_authority({"TOPSAILAI_CLI_SESSION_DRIVER_ENTRY": "relative", "TOPSAILAI_CLI_SESSION_DRIVER_PYTHON": "relative"}))

    def test_launch_dispatch(self):
        """Pass explicit context and retain the live child without killing it."""
        from cli_topsailai.core import _handle_driver_action, _reap_driver_children
        from cli_topsailai.session_driver_launcher import LaunchResult
        child = MagicMock()
        child.poll.return_value = None
        rows = [{"pid": 123}]
        discover = MagicMock()
        with patch("cli_topsailai.session_driver_launcher.launch_driver", return_value=LaunchResult("unconfirmed", "missing", child=child)) as launch:
            self.assertIs(_handle_driver_action("driver_start", 1, rows, "/home", None, {}, discover), child)
            self.assertIs(launch.call_args.kwargs["discover"], discover)
            self.assertIsNone(launch.call_args.kwargs["authority"])
        children = [child]
        _reap_driver_children(children)
        child.wait.assert_not_called()
        child.poll.return_value = 0
        _reap_driver_children(children)
        self.assertEqual(children, [])
        child.wait.assert_called_once()
        child.kill.assert_not_called()
        child.terminate.assert_not_called()

    def test_status_shared_observation(self):
        """Read fresh evidence rather than a stale display snapshot."""
        from cli_topsailai.core import _handle_driver_action
        from cli_topsailai.session_driver import DriverObservation
        row = {"session_id": "sample", "pid": 123, "filename": "sample.123.session.stdout"}
        observation = DriverObservation("-", "metadata_missing")
        def enrich(rows, home, authority):
            """Inject a detached fixture observation."""
            rows[0]["driver_observation"] = observation
        with patch("cli_topsailai.core._enrich_driver_rows", side_effect=enrich), patch("sys.stdout", new_callable=io.StringIO) as output:
            _handle_driver_action("driver_status", 1, [row], "/home", None, {}, lambda: [dict(row)])
            self.assertIn("state=-", output.getvalue())
            self.assertIn("verification=", output.getvalue())
        for index in (0, 2):
            with patch("sys.stdout", new_callable=io.StringIO) as output:
                _handle_driver_action("driver_status", index, [row], "/home", None, {}, lambda: [])
                self.assertIn("rejected", output.getvalue())

    def test_runtime_rejection(self):
        """Runtime commands must not dispatch a driver or fall through to YAML."""
        from cli_topsailai.streaming import _handle_stream_command
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            _handle_stream_command("/driver 1", "/task", [], None, None)
            self.assertIn("only available in the ordinary workspace", output.getvalue())


def test_driver_main_dispatch_refresh(tmp_path):
    """All driver commands dispatch with authority and refresh the workspace."""
    from contextlib import ExitStack
    from cli_topsailai import core
    from cli_topsailai.session_driver_launcher import DriverAuthority

    row = dict(filename="team.456.session.stdout", session_id="team", pid=456, ctime=1)
    authority = DriverAuthority(tmp_path / "entry", tmp_path / "python3")
    child = MagicMock()
    child.poll.return_value = None
    old = (cli_state.running, cli_state.current_scope, cli_state.history_manager,
           cli_state.yaml_commands, cli_state.workspace_showing_managed_projects)
    try:
        for action in ("driver_start", "driver_status", "driver_stop"):
            cli_state.running, cli_state.current_scope = True, "workspace"
            cli_state.workspace_showing_managed_projects = False
            with ExitStack() as stack:
                for target in ("cli_topsailai.core.setup_signal_handlers", "cli_topsailai.history.HistoryManager",
                    "cli_topsailai.history.load_readline_history", "cli_topsailai.completer.setup_tab_completion",
                    "cli_topsailai.session_info.enrich_files_with_session_names",
                    "cli_topsailai.session_info.enrich_running_unnamed_sessions",
                    "cli_topsailai.process.cleanup_children", "cli_topsailai.formatting.print_header",
                    "cli_topsailai.formatting.print_table"):
                    stack.enter_context(patch(target))
                stack.enter_context(patch("cli_topsailai.paths.get_topsailai_home", return_value=str(tmp_path)))
                stack.enter_context(patch("cli_topsailai.yaml_commands.load_yaml_commands", return_value=[]))
                discover = stack.enter_context(patch("cli_topsailai.log_files.discover_log_files", return_value=[row]))
                enrich = stack.enter_context(patch("cli_topsailai.core._enrich_driver_rows"))
                stack.enter_context(patch("cli_topsailai.core._driver_authority", return_value=authority))
                dispatch = stack.enter_context(patch("cli_topsailai.core._handle_driver_action", return_value=child))
                stack.enter_context(patch("cli_topsailai.core.prompt_selection", side_effect=[(action, 1), ("quit", None)]))
                core.main([])
                assert dispatch.call_args.args[:5] == (action, 1, [row], str(tmp_path), authority)
                assert discover.call_count == 2
                assert enrich.call_count == 2
                assert dispatch.call_args.args[6]() == [row]
                child.wait.assert_not_called()
                child.terminate.assert_not_called()
                child.kill.assert_not_called()
        assert not list(tmp_path.iterdir())
    finally:
        (cli_state.running, cli_state.current_scope, cli_state.history_manager,
         cli_state.yaml_commands, cli_state.workspace_showing_managed_projects) = old


def test_driver_authority_observation_injection(monkeypatch):
    """Table/status observation uses the installation-provided entry."""
    from pathlib import Path
    from cli_topsailai.core import _enrich_driver_rows
    from cli_topsailai.session_driver_launcher import DriverAuthority
    from cli_topsailai.session_driver import DriverObservation
    row = dict(session_id="sample", pid=123, filename="sample.123.session.stdout")
    authority = DriverAuthority(Path("/installed/entry"), Path("/installed/python3"))
    with patch("cli_topsailai.formatting.pid_state", return_value=ProcessState.ALIVE), patch("cli_topsailai.formatting.is_session_pipe_open", return_value=False), patch("cli_topsailai.session_driver.observe_driver", return_value=DriverObservation("-", "missing")) as observe:
        _enrich_driver_rows([row], "/home", authority)
        assert observe.call_args.kwargs["process_probe"].keywords["driver_entry"] == authority.entry


def test_stop_handler_dispatch(capsys):
    """Stop reports its outcome and never retains a new child handle."""
    from cli_topsailai.core import _handle_driver_action
    from cli_topsailai.session_driver_stopper import StopResult
    from pathlib import Path
    rows = [{"pid": 123}]
    discover = MagicMock()
    for outcome in ("stopped", "already_stopped", "rejected", "failed", "unconfirmed"):
        with patch("cli_topsailai.session_driver_stopper.stop_driver",
                   return_value=StopResult(outcome, "reason")) as stop:
            assert _handle_driver_action("driver_stop", 1, rows, "/home", None, {}, discover) is None
            assert stop.call_args.args == (rows, 1)
            assert stop.call_args.kwargs == dict(topsailai_home=Path("/home"), authority=None, discover=discover)
            assert outcome in capsys.readouterr().out
