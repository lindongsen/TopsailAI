import sys
import os
import pytest
import tempfile
import shutil
from pathlib import Path
from unittest.mock import patch

from topsailai.utils.env_tool import (
    is_debug_mode,
    is_use_tool_calls,
    is_archive_message_enabled,
    is_team_task_pool_session_message_persist_enabled,
    is_chat_multi_line,
    is_input_pipe_enabled,
    get_input_pipe_timeout,
    is_true,
    resolve_python_interpreter,
    EnvironmentReader,
    EnvReaderInstance
)

class TestIsTrue:
    """Test is_true helper for boolean environment variable parsing."""

    def test_truthy_values(self):
        for value in ("1", "true", "True", "TRUE", "yes", "Yes", "YES", "on", "On", "ON", "enabled", "Enabled", "ENABLED"):
            assert is_true(value) is True

    def test_falsy_values(self):
        for value in ("0", "false", "False", "no", "off", "disabled", "", "maybe", "2"):
            assert is_true(value) is False

    def test_none_is_false(self):
        assert is_true(None) is False

    def test_whitespace_is_trimmed(self):
        assert is_true("  true  ") is True
        assert is_true("  0  ") is False


class TestDebugMode:
    """Test is_debug_mode function"""
    
    def test_debug_mode_disabled_default(self):
        """Test debug mode is disabled by default"""
        with patch.dict(os.environ, {}, clear=True):
            assert is_debug_mode() is False
    
    def test_debug_mode_disabled_explicit_0(self):
        """Test debug mode is disabled when DEBUG="0"""
        with patch.dict(os.environ, {"DEBUG": "0"}):
            assert is_debug_mode() is False
    
    def test_debug_mode_enabled_1(self):
        """Test debug mode is enabled when DEBUG="1"""
        with patch.dict(os.environ, {"DEBUG": "1"}):
            assert is_debug_mode() is True
    
    def test_debug_mode_enabled_any_value(self):
        """Test debug mode is enabled for any non-zero value"""
        with patch.dict(os.environ, {"DEBUG": "true"}):
            assert is_debug_mode() is True
        with patch.dict(os.environ, {"DEBUG": "yes"}):
            assert is_debug_mode() is True


class TestUseToolCalls:
    """Test is_use_tool_calls function"""
    
    def test_use_tool_calls_disabled_default(self):
        """Test tool calls are disabled by default"""
        with patch.dict(os.environ, {}, clear=True):
            assert is_use_tool_calls() is False
    
    def test_use_tool_calls_disabled_explicit_0(self):
        """Test tool calls are disabled when USE_TOOL_CALLS="0"""
        with patch.dict(os.environ, {"USE_TOOL_CALLS": "0"}):
            assert is_use_tool_calls() is False
    
    def test_use_tool_calls_enabled_1(self):
        """Test tool calls are enabled when USE_TOOL_CALLS="1"""
        with patch.dict(os.environ, {"USE_TOOL_CALLS": "1"}):
            assert is_use_tool_calls() is True
    
    def test_use_tool_calls_enabled_any_value(self):
        """Test tool calls are enabled for any non-zero value"""
        with patch.dict(os.environ, {"USE_TOOL_CALLS": "true"}):
            assert is_use_tool_calls() is True


class TestArchiveMessageEnabled:
    """Test is_archive_message_enabled function"""

    def test_archive_message_disabled_default(self):
        """Test archiving is disabled when the variable is unset"""
        with patch.dict(os.environ, {}, clear=True):
            assert is_archive_message_enabled() is False

    def test_archive_message_disabled_explicit_0(self):
        """Test archiving is disabled when the variable is 0"""
        with patch.dict(os.environ, {"TOPSAILAI_ARCHIVE_MESSAGE_ENABLED": "0"}):
            assert is_archive_message_enabled() is False

    def test_archive_message_disabled_empty_value(self):
        """Test an empty value disables archiving, matching the unset default"""
        with patch.dict(os.environ, {"TOPSAILAI_ARCHIVE_MESSAGE_ENABLED": ""}):
            assert is_archive_message_enabled() is False

    def test_archive_message_enabled_1(self):
        """Test archiving is enabled when the variable is 1"""
        with patch.dict(os.environ, {"TOPSAILAI_ARCHIVE_MESSAGE_ENABLED": "1"}):
            assert is_archive_message_enabled() is True

    def test_archive_message_enabled_truthy_values(self):
        """Test archiving is enabled for every accepted truthy spelling"""
        for value in ("true", "TRUE", "yes", "on", "enabled", " 1 "):
            with patch.dict(os.environ, {"TOPSAILAI_ARCHIVE_MESSAGE_ENABLED": value}):
                assert is_archive_message_enabled() is True, value

class TestTeamTaskPoolSessionMessagePersist:
    """Test the task-pool session-message persistence switch"""

    def test_disabled_default(self):
        """Test the switch is off when the variable is unset"""
        with patch.dict(os.environ, {}, clear=True):
            assert is_team_task_pool_session_message_persist_enabled() is False

    def test_disabled_explicit_0(self):
        """Test the switch is off when the variable is 0"""
        with patch.dict(
                os.environ,
                {"TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST": "0"},
        ):
            assert is_team_task_pool_session_message_persist_enabled() is False

    def test_disabled_empty_value(self):
        """Test an empty value disables the switch, matching the unset default"""
        with patch.dict(
                os.environ,
                {"TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST": ""},
        ):
            assert is_team_task_pool_session_message_persist_enabled() is False

    def test_enabled_1(self):
        """Test the switch is on when the variable is 1"""
        with patch.dict(
                os.environ,
                {"TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST": "1"},
        ):
            assert is_team_task_pool_session_message_persist_enabled() is True

    def test_enabled_truthy_values(self):
        """Test the switch is on for every accepted truthy spelling"""
        for value in ("true", "TRUE", "yes", "on", "enabled", " 1 "):
            with patch.dict(
                    os.environ,
                    {"TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST": value},
            ):
                assert is_team_task_pool_session_message_persist_enabled() is True, value

    def test_non_affirmative_value_disables(self):
        """Test an unrecognised value disables the switch instead of enabling it"""
        with patch.dict(
                os.environ,
                {"TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST": "maybe"},
        ):
            assert is_team_task_pool_session_message_persist_enabled() is False


class TestChatMultiLine:
    """Test is_chat_multi_line function"""
    
    def test_chat_multi_line_disabled_default(self):
        """Test multi-line chat is disabled by default"""
        with patch.dict(os.environ, {}, clear=True):
            assert is_chat_multi_line() is False
    
    @pytest.mark.parametrize("new,legacy,expected", [
        ("0", "1", False), ("false", "1", False), ("off", "1", False),
        ("no", "1", False), ("1", "0", True), ("true", "0", True),
        ("", "1", True), (None, "1", True), ("", "0", False),
        (None, None, False), ("", "", False),
    ])
    def test_chat_multi_line_disabled_explicit_0(self, new, legacy, expected):
        """Resolve the preferred variable before the legacy fallback."""
        values = {key: value for key, value in (
            ("TOPSAILAI_CHAT_MULTI_LINE", new), ("CHAT_MULTI_LINE", legacy),
        ) if value is not None}
        with patch.dict(os.environ, values, clear=True):
            assert is_chat_multi_line() is expected
    
    def test_chat_multi_line_enabled_1(self):
        """Test multi-line chat is enabled when CHAT_MULTI_LINE="1"""
        with patch.dict(os.environ, {"CHAT_MULTI_LINE": "1"}):
            assert is_chat_multi_line() is True
    
    def test_chat_multi_line_enabled_any_value(self):
        """Test multi-line chat is enabled for any non-zero value"""
        with patch.dict(os.environ, {"CHAT_MULTI_LINE": "true"}):
            assert is_chat_multi_line() is True


class TestIsInputPipeEnabled:
    """Test is_input_pipe_enabled function."""

    def test_input_pipe_disabled_default(self):
        """Test pipe input is disabled by default."""
        with patch.dict(os.environ, {}, clear=True):
            assert is_input_pipe_enabled() is False

    def test_input_pipe_disabled_explicit_0(self):
        """Test pipe input is disabled when TOPSAILAI_INPUT_PIPE_ENABLED="0"."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_ENABLED": "0"}):
            assert is_input_pipe_enabled() is False

    def test_input_pipe_enabled_1(self):
        """Test pipe input is enabled when TOPSAILAI_INPUT_PIPE_ENABLED="1"."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_ENABLED": "1"}):
            assert is_input_pipe_enabled() is True

    def test_input_pipe_enabled_true(self):
        """Test pipe input is enabled for truthy string values."""
        for value in ("true", "True", "TRUE", "yes", "on", "enabled"):
            with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_ENABLED": value}):
                assert is_input_pipe_enabled() is True, f"expected True for {value!r}"

    def test_input_pipe_whitespace_trimmed(self):
        """Test whitespace around the value is ignored."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_ENABLED": "  1  "}):
            assert is_input_pipe_enabled() is True


class TestGetInputPipeTimeout:
    """Test get_input_pipe_timeout function."""

    def test_timeout_none_when_unset(self):
        """Test timeout is None when variable is unset."""
        with patch.dict(os.environ, {}, clear=True):
            assert get_input_pipe_timeout() is None

    def test_timeout_none_when_empty(self):
        """Test timeout is None when variable is empty."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_TIMEOUT": ""}):
            assert get_input_pipe_timeout() is None

    def test_timeout_positive_float(self):
        """Test positive float values are returned as-is."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_TIMEOUT": "5.5"}):
            assert get_input_pipe_timeout() == 5.5

    def test_timeout_integer_string(self):
        """Test integer string values are returned as float."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_TIMEOUT": "10"}):
            assert get_input_pipe_timeout() == 10.0

    def test_timeout_zero_means_none(self):
        """Test zero timeout means no timeout."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_TIMEOUT": "0"}):
            assert get_input_pipe_timeout() is None

    def test_timeout_negative_means_none(self):
        """Test negative timeout means no timeout."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_TIMEOUT": "-3"}):
            assert get_input_pipe_timeout() is None

    def test_timeout_invalid_means_none(self):
        """Test invalid timeout string means no timeout."""
        with patch.dict(os.environ, {"TOPSAILAI_INPUT_PIPE_TIMEOUT": "not-a-number"}):
            assert get_input_pipe_timeout() is None

class TestEnvironmentReader:
    """Test EnvironmentReader class"""
    
    def setup_method(self):
        """Setup method to create a fresh instance for each test"""
        self.reader = EnvironmentReader()
        tmp_root = Path(__file__).resolve().parents[2] / ".tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        self.home = Path(tempfile.mkdtemp(
            dir=tmp_root,
            prefix="env-tool-user-context-",
        ))
        self.home_patch = patch(
            "topsailai.workspace.folder_constants.TOPSAILAI_HOME",
            str(self.home),
        )
        self.home_patch.start()

    def teardown_method(self):
        """Clean up the isolated HOME directory owned by this test."""
        self.home_patch.stop()
        shutil.rmtree(self.home, ignore_errors=True)
    
    def test_try_read_file_none_path(self):
        """Test try_read_file with None path"""
        assert self.reader.try_read_file("") == ""
        assert self.reader.try_read_file(None) == ""
    
    def test_try_read_file_non_file_content(self):
        """Test try_read_file with content that's not a file path"""
        assert self.reader.try_read_file("some content") == ""
        assert self.reader.try_read_file("a" * 256) == ""
    
    def test_try_read_file_existing_file(self):
        """Test try_read_file with an existing file"""
        with tempfile.NamedTemporaryFile(mode='w', delete=False) as tmp:
            tmp.write("test content")
            tmp_path = tmp.name
        
        try:
            result = self.reader.try_read_file(tmp_path)
            assert result == "test content"
        finally:
            os.unlink(tmp_path)
    
    def test_try_read_file_nonexistent_file(self):
        """Test try_read_file with non-existent file"""
        assert self.reader.try_read_file("/nonexistent/file") == ""
    
    def test_story_prompt_content_no_env_var(self):
        """Test story_prompt_content when STORY_PROMPT is not set"""
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.story_prompt_content == ""
    
    def test_story_prompt_content_direct_content(self):
        """Test story_prompt_content with direct content"""
        with patch.dict(os.environ, {"TOPSAILAI_STORY_PROMPT": "direct content"}):
            assert self.reader.story_prompt_content == "direct content"
    
    def test_story_prompt_content_file_path(self):
        """Test story_prompt_content with file path"""
        with tempfile.NamedTemporaryFile(mode='w', delete=False) as tmp:
            tmp.write("file content")
            tmp_path = tmp.name
        
        try:
            with patch.dict(os.environ, {"TOPSAILAI_STORY_PROMPT": tmp_path}):
                assert self.reader.story_prompt_content == "file content"
        finally:
            os.unlink(tmp_path)
    
    def test_check_bool(self):
        """Test check_bool method"""
        with patch.dict(os.environ, {"TEST_BOOL": "1"}):
            assert self.reader.check_bool("TEST_BOOL") is True
        
        with patch.dict(os.environ, {"TEST_BOOL": "true"}):
            assert self.reader.check_bool("TEST_BOOL") is True
        
        with patch.dict(os.environ, {"TEST_BOOL": "0"}):
            assert self.reader.check_bool("TEST_BOOL") is False
        
        with patch.dict(os.environ, {"TEST_BOOL": "false"}):
            assert self.reader.check_bool("TEST_BOOL") is False
        
        # Test default value
        assert self.reader.check_bool("NONEXISTENT", default="1") is True
        assert self.reader.check_bool("NONEXISTENT", default="0") is False
    
    def test_get_list_str(self):
        """Test get_list_str method"""
        # Test no config
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.get_list_str("TEST_LIST") is None
        
        # Test null config
        with patch.dict(os.environ, {"TEST_LIST": ""}):
            assert self.reader.get_list_str("TEST_LIST") == ""
        
        # Test with content
        with patch.dict(os.environ, {"TEST_LIST": "a;b;c"}):
            result = self.reader.get_list_str("TEST_LIST")
            assert isinstance(result, list)
            assert set(result) == {"a", "b", "c"}
        
        # Test with different separator
        with patch.dict(os.environ, {"TEST_LIST": "a,b,c"}):
            result = self.reader.get_list_str("TEST_LIST", separator=",")
            assert set(result) == {"a", "b", "c"}
        
        # Test with to_lower
        with patch.dict(os.environ, {"TEST_LIST": "A;B;C"}):
            result = self.reader.get_list_str("TEST_LIST", to_lower=True)
            assert set(result) == {"a", "b", "c"}
        
        # Test with duplicates and whitespace
        with patch.dict(os.environ, {"TEST_LIST": " a ; b ; a ; c "}):
            result = self.reader.get_list_str("TEST_LIST")
            assert set(result) == {"a", "b", "c"}
    
    def test_is_not_config(self):
        """Test is_not_config method"""
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.is_not_config("TEST_VAR") is True
        
        with patch.dict(os.environ, {"TEST_VAR": "value"}):
            assert self.reader.is_not_config("TEST_VAR") is False
    
    def test_is_null_config(self):
        """Test is_null_config method"""
        with patch.dict(os.environ, {"TEST_VAR": ""}):
            assert self.reader.is_null_config("TEST_VAR") is True
        
        with patch.dict(os.environ, {"TEST_VAR": "value"}):
            assert self.reader.is_null_config("TEST_VAR") is False
        
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.is_null_config("TEST_VAR") is False
    
    def test_get(self):
        """Test get method"""
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.get("TEST_VAR") is None
            assert self.reader.get("TEST_VAR", "default") == "default"
        
        with patch.dict(os.environ, {"TEST_VAR": "value"}):
            assert self.reader.get("TEST_VAR") == "value"
            assert self.reader.get("TEST_VAR", "default") == "value"

    def test_context_user_message_content_no_env_var(self):
        """Test context_user_message_content when TOPSAILAI_CONTEXT_USER_MESSAGE is not set"""
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.context_user_message_content == ""

    def test_context_user_message_content_does_not_mutate_load_switch(self):
        """Test direct USER.md context reads do not latch the process switch."""
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.context_user_message_content == "user context"
            assert "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED" not in os.environ
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": "1"}, clear=True):
            assert self.reader.context_user_message_content == "user context"
            assert os.environ["TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED"] == "1"

    def test_context_user_message_content_direct_content(self):
        """Test context_user_message_content with direct content"""
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "direct context content"}):
            assert self.reader.context_user_message_content == "direct context content"

    def test_context_user_message_content_file_path(self):
        """Test context_user_message_content with file path"""
        with tempfile.NamedTemporaryFile(mode='w', delete=False) as tmp:
            tmp.write("file context content")
            tmp_path = tmp.name

        try:
            with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": tmp_path}):
                assert self.reader.context_user_message_content == "file context content"
        finally:
            os.unlink(tmp_path)


    def test_context_user_message_load_user_md_defaults_enabled(self):
        """Test USER.md loading remains enabled when the switch is unset."""
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}, clear=True):
            assert self.reader.context_user_message_content == "env context\n---\nuser context"

    @pytest.mark.parametrize(
        "value",
        ["0", "false", "no", "off", "disabled", "", "  ", "invalid"],
    )
    def test_context_user_message_disabled_load_preserves_existing_context(self, value):
        """Test false or invalid switch values skip only automatic USER.md loading."""
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(
            os.environ,
            {
                "TOPSAILAI_CONTEXT_USER_MESSAGE": "env context",
                "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": value,
            },
            clear=True,
        ):
            with patch("builtins.open", wraps=open) as mock_open:
                assert self.reader.context_user_message_content == "env context"
            assert not any(
                call.args and os.fspath(call.args[0]) == os.fspath(self.home / "USER.md")
                for call in mock_open.call_args_list
            )

    @pytest.mark.parametrize("value", ["1", "true", "YES", " on ", "Enabled"])
    def test_context_user_message_enabled_loads_user_md(self, value):
        """Test affirmative switch values load USER.md."""
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(
            os.environ,
            {"TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": value},
            clear=True,
        ):
            assert self.reader.context_user_message_content == "user context"

    def test_context_user_message_disabled_still_reads_explicit_context_file(self):
        """Test disabling automatic USER.md does not disable explicit context files."""
        context_path = self.home / "context.txt"
        context_path.write_text("explicit context", encoding="utf-8")
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(
            os.environ,
            {
                "TOPSAILAI_CONTEXT_USER_MESSAGE": str(context_path),
                "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": "0",
            },
            clear=True,
        ):
            assert self.reader.context_user_message_content == "explicit context"
    def test_context_user_message_appends_user_file(self):
        """Test USER.md is appended after existing startup context."""
        (self.home / "USER.md").write_text("user context\n", encoding="utf-8")
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            assert self.reader.context_user_message_content == "env context\n---\nuser context"

    def test_context_user_message_uses_user_file_without_env(self):
        """Test USER.md supplies context when the environment is empty."""
        (self.home / "USER.md").write_text("用户上下文", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            assert self.reader.context_user_message_content == "用户上下文"

    def test_context_user_message_explicit_empty_env_uses_user_file(self):
        """Test an explicitly empty environment value does not suppress USER.md."""
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": ""}):
            assert self.reader.context_user_message_content == "user context"

    def test_context_user_message_combines_file_context_with_user_file(self):
        """Test file-based startup context is combined with USER.md."""
        context_path = self.home / "context.txt"
        context_path.write_text("file context", encoding="utf-8")
        (self.home / "USER.md").write_text("user context", encoding="utf-8")
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": str(context_path)}):
            assert self.reader.context_user_message_content == "file context\n---\nuser context"

    def test_context_user_message_missing_user_file_preserves_context(self):
        """Test a missing USER.md leaves existing context unchanged."""
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            assert self.reader.context_user_message_content == "env context"

    def test_context_user_message_ignores_zero_byte_user_file(self):
        """Test a zero-byte USER.md does not alter existing context."""
        (self.home / "USER.md").touch()
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            assert self.reader.context_user_message_content == "env context"

    def test_context_user_message_ignores_whitespace_user_file(self):
        """Test whitespace-only USER.md does not alter existing context."""
        (self.home / "USER.md").write_text(" \n", encoding="utf-8")
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            assert self.reader.context_user_message_content == "env context"

    def test_context_user_message_logs_unreadable_user_file(self):
        """Test USER.md decode errors preserve context and log a warning."""
        marker = "private-user-body-marker"
        (self.home / "USER.md").write_bytes(b"\xff" + marker.encode())
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            with patch("topsailai.utils.env_tool.logger") as mock_logger:
                assert self.reader.context_user_message_content == "env context"
                mock_logger.warning.assert_called_once()
                warning_args = mock_logger.warning.call_args
                assert "failed to read startup user context file" in warning_args.args[0]
                assert warning_args.kwargs["exc_info"] is True
                assert marker not in str(warning_args)

    def test_context_user_message_logs_permission_error_for_user_file(self):
        """Test a USER.md permission error preserves context and logs a warning."""
        marker = "permission-user-body-marker"
        user_path = self.home / "USER.md"
        user_path.write_text(marker, encoding="utf-8")
        original_open = open

        def open_user_file(path, *args, **kwargs):
            if os.fspath(path) == os.fspath(user_path):
                raise PermissionError("denied")
            return original_open(path, *args, **kwargs)

        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            with patch("topsailai.utils.env_tool.logger") as mock_logger:
                with patch("builtins.open", side_effect=open_user_file):
                    assert self.reader.context_user_message_content == "env context"
                mock_logger.warning.assert_called_once()
                warning_args = mock_logger.warning.call_args
                assert warning_args.kwargs["exc_info"] is True
                assert marker not in str(warning_args)

    def test_context_user_message_logs_os_error_for_user_directory(self):
        """Test a USER.md directory is handled as a readable-file error."""
        marker = "directory-user-body-marker"
        user_path = self.home / "USER.md"
        user_path.mkdir()
        (user_path / "body.txt").write_text(marker, encoding="utf-8")
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_USER_MESSAGE": "env context"}):
            with patch("topsailai.utils.env_tool.logger") as mock_logger:
                assert self.reader.context_user_message_content == "env context"
                mock_logger.warning.assert_called_once()
                warning_args = mock_logger.warning.call_args
                assert warning_args.kwargs["exc_info"] is True
                assert marker not in str(warning_args)


class TestEnvReaderInstance:
    """Test the global EnvReaderInstance"""
    
    def test_singleton_instance(self):
        """Test that EnvReaderInstance is a singleton"""
        from topsailai.utils.env_tool import EnvReaderInstance
        reader1 = EnvReaderInstance
        reader2 = EnvReaderInstance
        assert reader1 is reader2
        assert isinstance(reader1, EnvironmentReader)

    def test_get_int_formatter_empty_string_returns_default(self):
        """Test get with int formatter returns default when value is empty string."""
        with patch.dict(os.environ, {"TEST_INT": ""}):
            assert EnvReaderInstance.get("TEST_INT", default=5, formatter=int) == 5

    def test_get_float_formatter_empty_string_returns_default(self):
        """Test get with float formatter returns default when value is empty string."""
        with patch.dict(os.environ, {"TEST_FLOAT": ""}):
            assert EnvReaderInstance.get("TEST_FLOAT", default=3.14, formatter=float) == 3.14

    def test_get_int_formatter_valid_string_parses(self):
        """Test get with int formatter still parses valid numeric strings."""
        with patch.dict(os.environ, {"TEST_INT": "42"}):
            assert EnvReaderInstance.get("TEST_INT", default=5, formatter=int) == 42

    def test_get_float_formatter_valid_string_parses(self):
        """Test get with float formatter still parses valid numeric strings."""
        with patch.dict(os.environ, {"TEST_FLOAT": "2.718"}):
            assert EnvReaderInstance.get("TEST_FLOAT", default=3.14, formatter=float) == 2.718

    def test_get_int_formatter_unset_returns_default(self):
        """Test get with int formatter returns default when variable is unset."""
        with patch.dict(os.environ, {}, clear=True):
            assert EnvReaderInstance.get("TEST_INT", default=5, formatter=int) == 5

    def test_get_str_formatter_empty_string_kept(self):
        """Test get with str formatter keeps empty string (only int/float skip it)."""
        with patch.dict(os.environ, {"TEST_STR": ""}):
            assert EnvReaderInstance.get("TEST_STR", default="fallback", formatter=str) == ""


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestResolvePythonInterpreter:
    """Test resolve_python_interpreter helper."""

    def test_current_python_executable_preferred(self):
        """Keep the active virtual-environment interpreter when usable."""
        current = "/opt/venv/bin/python"
        base = "/usr/local/bin/python3.13"
        fake_sys = type(
            "FakeSys",
            (),
            {"executable": current, "_base_executable": base},
        )()
        with patch("topsailai.utils.env_tool.sys", fake_sys), \
             patch("topsailai.utils.env_tool.os.path.exists", return_value=True):
            assert resolve_python_interpreter() == current

    def test_base_executable_used_when_current_is_application(self):
        """Use a Python base executable when the current process is an application."""
        compiled_entry = "/opt/topsailai/cli/topsailai_agent_plan_tasks"
        base = "/usr/local/bin/python3.13"
        fake_sys = type(
            "FakeSys",
            (),
            {"executable": compiled_entry, "_base_executable": base},
        )()
        with patch("topsailai.utils.env_tool.sys", fake_sys), \
             patch("topsailai.utils.env_tool.os.path.exists", return_value=True):
            assert resolve_python_interpreter() == base

    def test_compiled_entry_metadata_falls_back_to_python3(self):
        """Reject a compiled application binary exposed by both executable fields."""
        compiled_entry = "/opt/topsailai/cli/topsailai_agent_plan_tasks"
        python3 = "/usr/bin/python3"
        fake_sys = type(
            "FakeSys",
            (),
            {
                "_base_executable": compiled_entry,
                "executable": compiled_entry,
            },
        )()
        with patch("topsailai.utils.env_tool.sys", fake_sys), \
             patch("topsailai.utils.env_tool.os.path.exists", return_value=True), \
             patch(
                 "topsailai.utils.env_tool.shutil.which",
                 side_effect=lambda name: python3 if name == "python3" else None,
             ):
            assert resolve_python_interpreter() == python3

    def test_fallback_to_python3_when_runtime_candidates_invalid(self):
        """Fall back to python3 from PATH when runtime candidates are invalid."""
        python3 = "/opt/venv/bin/python3"
        fake_sys = type(
            "FakeSys",
            (),
            {"executable": "/opt/app/agent", "_base_executable": None},
        )()
        with patch("topsailai.utils.env_tool.sys", fake_sys), \
             patch(
                 "topsailai.utils.env_tool.shutil.which",
                 side_effect=lambda name: python3 if name == "python3" else None,
             ):
            assert resolve_python_interpreter() == python3

    def test_fallback_to_python_when_python3_unavailable(self):
        """Fall back to python from PATH when python3 is unavailable."""
        python = "/usr/local/bin/python"
        fake_sys = type(
            "FakeSys",
            (),
            {"executable": "/opt/app/agent", "_base_executable": None},
        )()
        with patch("topsailai.utils.env_tool.sys", fake_sys), \
             patch(
                 "topsailai.utils.env_tool.shutil.which",
                 side_effect=lambda name: python if name == "python" else None,
             ):
            assert resolve_python_interpreter() == python

    def test_all_candidates_fail_raises_runtime_error(self):
        """Raise RuntimeError when no interpreter can be resolved."""
        fake_sys = type(
            "FakeSys",
            (),
            {"executable": "/opt/app/agent", "_base_executable": None},
        )()
        with patch("topsailai.utils.env_tool.sys", fake_sys), \
             patch("topsailai.utils.env_tool.shutil.which", return_value=None):
            with pytest.raises(RuntimeError, match="No usable Python interpreter"):
                resolve_python_interpreter()


class TestQuickUseFunctions:
    """Test module-level shortcuts backed by the shared environment reader."""

    def test_get_supports_value_default_and_formatter(self):
        """Get values, defaults, and formatted values through the shortcut."""
        from topsailai.utils import env_tool

        with patch.dict(os.environ, {}, clear=True):
            assert env_tool.get("TEST_QUICK_GET") is None
            assert env_tool.get("TEST_QUICK_GET", default="fallback") == "fallback"
        with patch.dict(os.environ, {"TEST_QUICK_GET": "42"}):
            assert env_tool.get("TEST_QUICK_GET") == "42"
            assert env_tool.get("TEST_QUICK_GET", formatter=int) == 42

    def test_get_bool(self):
        """Get boolean environment values through the shortcut."""
        from topsailai.utils import env_tool

        with patch.dict(os.environ, {"TEST_QUICK_BOOL": "yes"}):
            assert env_tool.get_bool("TEST_QUICK_BOOL") is True
        with patch.dict(os.environ, {}, clear=True):
            assert env_tool.get_bool("TEST_QUICK_BOOL", default="0") is False

    def test_get_list(self):
        """Get normalized list values through the shortcut."""
        from topsailai.utils import env_tool

        with patch.dict(os.environ, {"TEST_QUICK_LIST": "A, b, A"}):
            result = env_tool.get_list(
                "TEST_QUICK_LIST",
                separator=",",
                to_lower=True,
            )
        assert set(result) == {"a", "b"}

    def test_get_int(self):
        """Get integer values and defaults through the shortcut."""
        from topsailai.utils import env_tool

        with patch.dict(os.environ, {"TEST_QUICK_INT": "17"}):
            assert env_tool.get_int("TEST_QUICK_INT", default=3) == 17
        with patch.dict(os.environ, {}, clear=True):
            assert env_tool.get_int("TEST_QUICK_INT", default=3) == 3

    def test_get_float(self):
        """Get float values and defaults through the shortcut."""
        from topsailai.utils import env_tool

        with patch.dict(os.environ, {"TEST_QUICK_FLOAT": "2.5"}):
            assert env_tool.get_float("TEST_QUICK_FLOAT", default=1.0) == 2.5
        with patch.dict(os.environ, {}, clear=True):
            assert env_tool.get_float("TEST_QUICK_FLOAT", default=1.0) == 1.0

    def test_has(self):
        """Report whether an environment variable is configured."""
        from topsailai.utils import env_tool

        with patch.dict(os.environ, {}, clear=True):
            assert env_tool.has("TEST_QUICK_HAS") is False
        with patch.dict(os.environ, {"TEST_QUICK_HAS": ""}):
            assert env_tool.has("TEST_QUICK_HAS") is True

    def test_read_file_or_content(self, tmp_path):
        """Read either file content or direct content through the shortcut."""
        from topsailai.utils import env_tool

        content_file = tmp_path / "env-content.txt"
        content_file.write_text("file content\n", encoding="utf-8")
        with patch.dict(os.environ, {"TEST_QUICK_CONTENT": str(content_file)}):
            assert env_tool.read_file_or_content("TEST_QUICK_CONTENT") == "file content"
        with patch.dict(os.environ, {"TEST_QUICK_CONTENT": "direct content"}):
            assert env_tool.read_file_or_content("TEST_QUICK_CONTENT") == "direct content"

    def test_get_project_folder(self):
        """Resolve the project folder through the shortcut."""
        from topsailai.utils import env_tool

        with patch.dict(
                os.environ,
                {"TOPSAILAI_PROJECT_WORKSPACE": "/project/workspace"},
                clear=True,
        ):
            assert env_tool.get_project_folder() == "/project/workspace"
