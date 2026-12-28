#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Unit tests for topsailai.context.prompt_env module.

Tests environment prompt generation including system info,
current date, and custom environment prompts.
"""

import os
import pytest
from unittest.mock import patch, mock_open, MagicMock

from topsailai.context.prompt_env import (
    get_system_info,
    _Base,
    CurrentDate,
    CurrentSystem,
    generate_prompt_for_env,
)


class TestGetSystemInfo:
    """Tests for get_system_info function."""

    def test_get_system_info_success(self):
        """Test successful system info retrieval."""
        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Linux ai-dev 5.14.0 x86_64 GNU/Linux")
            
            with patch('os.path.exists', return_value=True):
                with patch('builtins.open', mock_open(read_data="Debian GNU/Linux 13")):
                    result = get_system_info()
                    
                    assert 'uname' in result
                    assert 'issue' in result
                    assert result['uname'] == "Linux ai-dev 5.14.0 x86_64 GNU/Linux"
                    assert result['issue'] == "Debian GNU/Linux 13"

    def test_get_system_info_cmd_failure(self):
        """Test system info retrieval when cmd_tool fails."""
        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (1, "")
            
            with patch('os.path.exists', return_value=False):
                result = get_system_info()
                
                assert 'uname' not in result
                assert 'issue' not in result

    def test_get_system_info_no_issue_file(self):
        """Test system info retrieval when /etc/issue doesn't exist."""
        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Linux test")
            
            with patch('os.path.exists', return_value=False):
                result = get_system_info()
                
                assert 'uname' in result
                assert 'issue' not in result

    def test_get_system_info_empty_issue(self):
        """Test system info with empty issue file."""
        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Linux test")
            
            with patch('os.path.exists', return_value=True):
                with patch('builtins.open', mock_open(read_data="")):
                    result = get_system_info()
                    
                    assert 'issue' in result
                    assert result['issue'] == ""


class TestBaseClass:
    """Tests for _Base class."""

    def test_base_str_representation(self):
        """Test string representation of _Base class."""
        from topsailai.context.prompt_env import _Base
        
        class TestPrompt(_Base):
            @property
            def prompt(self):
                return "Test prompt content"
        
        base = TestPrompt()
        assert str(base) == "Test prompt content"

    def test_base_prompt_property_raises(self):
        """Test that base prompt property raises NotImplementedError."""
        from topsailai.context.prompt_env import _Base
        
        base = _Base()
        with pytest.raises(NotImplementedError):
            _ = base.prompt


class TestCurrentDate:
    """Tests for CurrentDate class."""

    def test_current_date_prompt_format(self):
        """Test that CurrentDate generates properly formatted prompt."""
        from topsailai.context.prompt_env import CurrentDate
        
        with patch('topsailai.context.prompt_env.time_tool') as mock_time:
            mock_time.get_current_day.return_value = "2025-01-15T10:30:00"
            
            current_date = CurrentDate()
            result = current_date.prompt
            
            assert "CurrentDate:" in result
            assert "2025-01-15T10:30:00" in result

    def test_current_date_str_representation(self):
        """Test string representation of CurrentDate."""
        from topsailai.context.prompt_env import CurrentDate
        
        with patch('topsailai.context.prompt_env.time_tool') as mock_time:
            mock_time.get_current_day.return_value = "2025-01-15"
            
            current_date = CurrentDate()
            assert str(current_date) == "CurrentDate: 2025-01-15\n"

    def test_current_date_iso_format(self):
        """Test that date is in ISO 8601 format."""
        from topsailai.context.prompt_env import CurrentDate
        
        with patch('topsailai.context.prompt_env.time_tool') as mock_time:
            mock_time.get_current_day.return_value = "2025-12-31T23:59:59"
            
            current_date = CurrentDate()
            result = current_date.prompt
            
            # Verify ISO format with T separator
            assert "T" in result


class TestCurrentSystem:
    """Tests for CurrentSystem class."""

    def test_current_system_prompt_format(self):
        """Test that CurrentSystem generates properly formatted prompt."""
        from topsailai.context.prompt_env import CurrentSystem
        
        # Mock the class-level system_info
        with patch.object(CurrentSystem, 'system_info', {'uname': 'Linux test', 'issue': 'Test OS'}):
            system = CurrentSystem()
            result = system.prompt
            
            assert "SystemInfo:" in result
            assert "- uname:Linux test" in result
            assert "- issue:Test OS" in result

    def test_current_system_str_representation(self):
        """Test string representation of CurrentSystem."""
        from topsailai.context.prompt_env import CurrentSystem
        
        with patch.object(CurrentSystem, 'system_info', {'uname': 'Linux'}):
            system = CurrentSystem()
            assert "SystemInfo:" in str(system)

    def test_current_system_handles_none_values(self):
        """Test that CurrentSystem handles None values in system_info."""
        from topsailai.context.prompt_env import CurrentSystem
        
        with patch.object(CurrentSystem, 'system_info', {'uname': None, 'issue': 'Test'}):
            system = CurrentSystem()
            result = system.prompt
            
            # None values should not be included
            assert "- uname:None" not in result
            assert "- issue:Test" in result

    def test_current_system_empty_system_info(self):
        """Test CurrentSystem with empty system_info."""
        from topsailai.context.prompt_env import CurrentSystem
        
        with patch.object(CurrentSystem, 'system_info', {}):
            system = CurrentSystem()
            result = system.prompt
            
            assert "SystemInfo:" in result
            # Should not have any bullet points


class TestGeneratePromptForEnv:
    """Tests for generate_prompt_for_env function."""

    def test_generate_prompt_basic_structure(self):
        """Test basic structure of generated prompt."""
        with patch('topsailai.context.prompt_env.os') as mock_os:
            mock_os.getenv.return_value = None
            
            with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
                with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                    mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                    mock_system.return_value.prompt = "SystemInfo:\n- uname:Linux"
                    
                    result = generate_prompt_for_env()
                    
                    assert "# Environment" in result
                    assert "CurrentDate: 2025-01-15" in result
                    assert "SystemInfo:" in result

    def test_generate_prompt_with_env_var_text(self, monkeypatch):
        """Test prompt generation with ENV_PROMPT as direct text."""
        monkeypatch.setenv("ENV_PROMPT", "Custom environment info")
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                mock_system.return_value.prompt = "SystemInfo:"
                
                result = generate_prompt_for_env()
                
                assert "Custom environment info" in result

    def test_generate_prompt_with_env_var_file_path(self, monkeypatch, tmp_path):
        """Test prompt generation with ENV_PROMPT as file path."""
        # Create a temporary file with content
        env_file = tmp_path / "env_prompt.txt"
        env_file.write_text("Content from file")
        
        monkeypatch.setenv("ENV_PROMPT", str(env_file))
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                mock_system.return_value.prompt = "SystemInfo:"
                
                result = generate_prompt_for_env()
                
                assert "Content from file" in result

    def test_generate_prompt_with_slash_path(self, monkeypatch):
        """Test prompt generation with ENV_PROMPT starting with slash."""
        monkeypatch.setenv("ENV_PROMPT", "/etc/custom_env")
        
        with patch('topsailai.context.prompt_env.os') as mock_os:
            mock_os.getenv.return_value = "/etc/custom_env"
            
            with patch('builtins.open', mock_open(read_data="Slash path content")):
                with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
                    with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                        mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                        mock_system.return_value.prompt = "SystemInfo:"
                        
                        result = generate_prompt_for_env()
                        
                        assert "Slash path content" in result

    def test_generate_prompt_empty_env_var(self, monkeypatch):
        """Test prompt generation with empty ENV_PROMPT."""
        monkeypatch.setenv("ENV_PROMPT", "")
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                mock_system.return_value.prompt = "SystemInfo:"
                
                result = generate_prompt_for_env()
                
                # Should still have basic structure
                assert "# Environment" in result
                assert "CurrentDate:" in result

    def test_generate_prompt_no_env_var(self, monkeypatch):
        """Test prompt generation when ENV_PROMPT is not set."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                mock_system.return_value.prompt = "SystemInfo:"
                
                result = generate_prompt_for_env()
                
                # Should still have basic structure
                assert "# Environment" in result

    def test_generate_prompt_multiline_env_content(self, monkeypatch, tmp_path):
        """Test prompt generation with multiline ENV_PROMPT content."""
        env_file = tmp_path / "multiline.txt"
        env_file.write_text("Line 1\nLine 2\nLine 3")
        
        monkeypatch.setenv("ENV_PROMPT", str(env_file))
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                mock_system.return_value.prompt = "SystemInfo:"
                
                result = generate_prompt_for_env()
                
                assert "Line 1" in result
                assert "Line 2" in result
                assert "Line 3" in result


class TestIntegration:
    """Integration tests for prompt_env module."""

    def test_full_prompt_generation_workflow(self, monkeypatch):
        """Test complete prompt generation workflow."""
        monkeypatch.setenv("ENV_PROMPT", "Custom environment setup")
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15T10:00:00"
                mock_system.return_value.prompt = "SystemInfo:\n- uname:Linux x86_64"
                
                result = generate_prompt_for_env()
                
                # Verify complete structure
                assert result.startswith("# Environment")
                assert "CurrentDate:" in result
                assert "SystemInfo:" in result
                assert "Custom environment setup" in result

    def test_prompt_generation_without_custom_env(self, monkeypatch):
        """Test prompt generation without custom environment."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        
        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                mock_system.return_value.prompt = "SystemInfo:\n- uname:Linux"
                
                result = generate_prompt_for_env()
                
                # Verify structure without custom env
                assert result.startswith("# Environment")
                assert "CurrentDate:" in result
                assert "SystemInfo:" in result

    def test_current_date_and_system_together(self):
        """Test that CurrentDate and CurrentSystem work together in prompt."""
        from topsailai.context.prompt_env import CurrentDate, CurrentSystem
        
        with patch('topsailai.context.prompt_env.time_tool') as mock_time:
            mock_time.get_current_day.return_value = "2025-01-15"
            
            with patch.object(CurrentSystem, 'system_info', {'uname': 'Linux', 'issue': 'Debian'}):
                date_prompt = CurrentDate().prompt
                system_prompt = CurrentSystem().prompt
                
                combined = f"{date_prompt}\n{system_prompt}"
                
                assert "CurrentDate:" in combined
                assert "SystemInfo:" in combined
                assert "uname:Linux" in combined


class TestEventsFileRemovedFromEnvPrompt:
    """Tests that the events file description is no longer in the env prompt."""

    def test_current_events_class_is_retained(self):
        """Test that CurrentEvents stays available even though it is unused."""
        import topsailai.context.prompt_env as prompt_env

        assert hasattr(prompt_env, "CurrentEvents")

    def test_current_events_still_produces_its_prompt(self):
        """Test that the retained class still renders the events file path."""
        from topsailai.context.prompt_env import CurrentEvents

        with patch('topsailai.events.backends.get_default_events_file_path') as mock_get_path:
            mock_get_path.return_value = "/mock/events/file.events"
            result = CurrentEvents().prompt

        assert "EventsFile=/mock/events/file.events" in result
        assert "detailed historical tool call records" in result

    def test_generate_prompt_excludes_events_file(self, monkeypatch):
        """Test that the generated prompt no longer advertises an events file."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)

        with patch('topsailai.context.prompt_env.CurrentDate') as mock_date:
            with patch('topsailai.context.prompt_env.CurrentSystem') as mock_system:
                with patch('topsailai.context.prompt_env.CurrentProject') as mock_project:
                    mock_date.return_value.prompt = "CurrentDate: 2025-01-15"
                    mock_system.return_value.prompt = "SystemInfo:\n- uname:Linux"
                    mock_project.return_value.prompt = "ProjectWorkspace=\nPWD=\n"

                    result = generate_prompt_for_env()

        assert "EventsFile" not in result
        assert "historical tool call records" not in result
        assert "CurrentDate: 2025-01-15" in result
        assert "SystemInfo:" in result
        assert "ProjectWorkspace=" in result

    def test_generate_prompt_does_not_resolve_events_path(self, monkeypatch):
        """Test that generating the prompt never touches the events backend."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)

        with patch('topsailai.events.backends.get_default_events_file_path') as mock_get_path:
            generate_prompt_for_env()

        mock_get_path.assert_not_called()


class TestEnvPromptFileRefreshAndRobustness:
    """Tests for ENV_PROMPT file refresh and unreadable-path handling."""

    def test_file_content_is_reread_on_every_call(self, monkeypatch, tmp_path):
        """A changing document reaches the prompt at the next refresh point."""
        env_file = tmp_path / "doc.md"
        env_file.write_text("DOC-VERSION-ONE", encoding="utf-8")
        monkeypatch.setenv("ENV_PROMPT", str(env_file))

        first = generate_prompt_for_env()
        env_file.write_text("DOC-VERSION-TWO", encoding="utf-8")
        second = generate_prompt_for_env()

        assert "DOC-VERSION-ONE" in first
        assert "DOC-VERSION-TWO" in second
        assert "DOC-VERSION-ONE" not in second

    def test_missing_absolute_path_does_not_leak_into_prompt(self, monkeypatch, tmp_path):
        """A momentarily missing document contributes no content and no path."""
        missing = tmp_path / "gone.md"
        monkeypatch.setenv("ENV_PROMPT", str(missing))

        result = generate_prompt_for_env()

        assert str(missing) not in result
        assert result.startswith("# Environment")

    def test_missing_relative_dot_path_does_not_leak_into_prompt(self, monkeypatch, tmp_path):
        """A missing './' path is treated as a path, not as literal text."""
        monkeypatch.setenv("TOPSAILAI_WORK_FOLDER", str(tmp_path))
        monkeypatch.setenv("ENV_PROMPT", "./gone.md")

        result = generate_prompt_for_env()

        assert "./gone.md" not in result

    def test_directory_path_contributes_no_content(self, monkeypatch, tmp_path):
        """A directory is not a prompt file and must not raise."""
        monkeypatch.setenv("ENV_PROMPT", str(tmp_path))

        result = generate_prompt_for_env()

        assert str(tmp_path) not in result
        assert result.startswith("# Environment")

    def test_invalid_utf8_bytes_are_replaced_not_raised(self, monkeypatch, tmp_path):
        """Undecodable bytes must not break prompt generation."""
        env_file = tmp_path / "bad.md"
        env_file.write_bytes(b"HEAD \xff\xfe TAIL")
        monkeypatch.setenv("ENV_PROMPT", str(env_file))

        result = generate_prompt_for_env()

        assert "HEAD" in result
        assert "TAIL" in result

    def test_literal_text_is_still_used_as_content(self, monkeypatch):
        """A non-path value stays literal text."""
        monkeypatch.setenv("ENV_PROMPT", "Custom environment info")

        result = generate_prompt_for_env()

        assert "Custom environment info" in result

    def test_empty_path_resolves_to_empty_string(self):
        """An empty configured path must not raise IndexError."""
        from topsailai.context.prompt_env import get_prompt_file_path

        assert get_prompt_file_path("") == ""

    def test_directory_resolves_to_empty_string(self, tmp_path):
        """A directory path is not a prompt file."""
        from topsailai.context.prompt_env import get_prompt_file_path

        assert get_prompt_file_path(str(tmp_path)) == ""


class TestEnvPromptScript:
    """Tests for the command-produced environment prompt fragment."""

    def test_unset_script_runs_no_command(self, monkeypatch):
        """An unset variable must not start any command."""
        monkeypatch.delenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", raising=False)

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            result = generate_prompt_for_env()

        mock_cmd.exec_cmd.assert_not_called()
        assert result.startswith("# Environment")

    def test_script_output_is_appended_to_the_environment_prompt(self, monkeypatch):
        """Command stdout becomes part of the environment message."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Release channel: staging\n")
            result = generate_prompt_for_env()

        mock_cmd.exec_cmd.assert_called_once_with("render-env", timeout=60)
        assert "Release channel: staging" in result

    def test_script_output_follows_env_prompt_after_separator(self, monkeypatch):
        """The fragment is appended after ENV_PROMPT with a '---' separator."""
        monkeypatch.setenv("ENV_PROMPT", "Static environment text")
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            result = generate_prompt_for_env()

        assert "Static environment text\n---\nComputed fragment" in result

    def test_nonzero_exit_contributes_no_content(self, monkeypatch):
        """A failing command contributes nothing and logs a warning."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "false")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (1, "error message")
            result = generate_prompt_for_env()

        assert "error message" not in result
        assert result.startswith("# Environment")

    def test_empty_stdout_contributes_no_content(self, monkeypatch):
        """Whitespace-only output is not a prompt fragment."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "echo")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "   \n")
            result = generate_prompt_for_env()

        assert result.startswith("# Environment")

    def test_command_exception_is_isolated(self, monkeypatch):
        """A raising command must not abort prompt regeneration."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "slow-command")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.side_effect = RuntimeError("timeout")
            result = generate_prompt_for_env()

        assert result.startswith("# Environment")
        assert "CurrentDate:" in result

    def test_command_runs_again_on_every_regeneration(self, monkeypatch):
        """A changed command output reaches the next regeneration."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "VERSION-ONE")
            first = generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "VERSION-TWO")
            second = generate_prompt_for_env()

        assert mock_cmd.exec_cmd.call_count == 2
        assert "VERSION-ONE" in first
        assert "VERSION-TWO" in second
        assert "VERSION-ONE" not in second


class TestEnvPromptScriptRetention:
    """Tests for keeping the last successful script output across failures."""

    @pytest.fixture(autouse=True)
    def _reset_retained_script_content(self):
        """Isolate the process-lifetime retained value between tests."""
        import topsailai.context.prompt_env as prompt_env

        prompt_env._last_env_script_result = ("", "")
        yield
        prompt_env._last_env_script_result = ("", "")

    def test_failing_run_keeps_previously_obtained_content(self, monkeypatch):
        """A failed run must not drop the fragment already obtained."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Release channel: staging")
            first = generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (1, "")
            second = generate_prompt_for_env()

        assert "Release channel: staging" in first
        assert "Release channel: staging" in second

    def test_exception_after_success_keeps_previously_obtained_content(self, monkeypatch):
        """A raising command keeps the fragment obtained by an earlier run."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.side_effect = RuntimeError("timeout")
            result = generate_prompt_for_env()

        assert "Computed fragment" in result

    def test_empty_stdout_after_success_keeps_previously_obtained_content(self, monkeypatch):
        """Whitespace-only output keeps the fragment obtained by an earlier run."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "   \n")
            result = generate_prompt_for_env()

        assert "Computed fragment" in result

    def test_empty_result_after_success_keeps_previously_obtained_content(self, monkeypatch):
        """A successful run with empty stdout keeps the fragment obtained earlier."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "")
            result = generate_prompt_for_env()

        assert "Computed fragment" in result

    def test_empty_result_does_not_replace_the_retained_content(self, monkeypatch):
        """An empty result leaves the retained pair untouched for later runs."""
        import topsailai.context.prompt_env as prompt_env

        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "")
            generate_prompt_for_env()
            retained_after_empty = prompt_env._last_env_script_result
            mock_cmd.exec_cmd.return_value = (1, "")
            result = generate_prompt_for_env()

        assert retained_after_empty == ("render-env", "Computed fragment")
        assert "Computed fragment" in result

    def test_first_run_empty_result_contributes_nothing(self, monkeypatch):
        """With nothing retained yet, an empty result contributes no fragment."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "")
            result = generate_prompt_for_env()

        assert result.startswith("# Environment")
        assert "---" not in result

    def test_success_after_empty_result_updates_the_retained_content(self, monkeypatch):
        """An empty result does not block a later success from updating the fragment."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "VERSION-ONE")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "VERSION-TWO")
            result = generate_prompt_for_env()

        assert "VERSION-TWO" in result
        assert "VERSION-ONE" not in result

    def test_empty_result_logs_its_own_reason_and_keeps_content(self, monkeypatch, caplog):
        """An empty result is reported as an empty result, not as a failed run."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "")
            with caplog.at_level("WARNING"):
                result = generate_prompt_for_env()

        assert "Computed fragment" in result
        assert "produced an empty result" in caplog.text
        assert "keeping the previously obtained content" in caplog.text

    def test_successful_run_updates_the_retained_content(self, monkeypatch):
        """A later success replaces the retained fragment."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "VERSION-ONE")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (0, "VERSION-TWO")
            generate_prompt_for_env()
            mock_cmd.exec_cmd.return_value = (1, "")
            result = generate_prompt_for_env()

        assert "VERSION-TWO" in result
        assert "VERSION-ONE" not in result

    def test_first_run_failure_without_previous_content_contributes_nothing(self, monkeypatch):
        """With nothing retained yet, a failure contributes no fragment."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (1, "error message")
            result = generate_prompt_for_env()

        assert "error message" not in result
        assert result.startswith("# Environment")

    def test_changed_command_does_not_inherit_previous_content(self, monkeypatch):
        """Retained content belongs to the command that produced it."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "OLD-COMMAND-FRAGMENT")
            generate_prompt_for_env()
            monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env-v2")
            mock_cmd.exec_cmd.return_value = (1, "")
            result = generate_prompt_for_env()

        assert "OLD-COMMAND-FRAGMENT" not in result

    def test_unset_script_drops_retained_content(self, monkeypatch):
        """Clearing the variable is a deliberate change, not a failure."""
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "render-env")

        with patch('topsailai.context.prompt_env.cmd_tool') as mock_cmd:
            mock_cmd.exec_cmd.return_value = (0, "Computed fragment")
            generate_prompt_for_env()
            monkeypatch.delenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", raising=False)
            result = generate_prompt_for_env()

        assert "Computed fragment" not in result
