import os
import json
import unittest
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock, mock_open, PropertyMock

from topsailai.utils import message_tool

"""
Unit tests for ai_base/prompt_base module - PromptBase class.

Test coverage:
- PromptBase class initialization and configuration
- Message management (add_user_message, add_assistant_message, add_tool_message)
- Context history hooks integration
- Session management (new_session, init_prompt)
- Utility methods (dump_messages, load_messages, get_tool_call_id, etc.)

Author: mm-m25
"""
class TestPromptBase(unittest.TestCase):
    """Test cases for PromptBase class."""

    def setUp(self):
        """Set up test fixtures."""
        # Store original env vars
        self.original_env = {}
        tmp_root = Path(__file__).resolve().parents[2] / ".tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        self.home = Path(tempfile.mkdtemp(
            dir=tmp_root,
            prefix="prompt-base-user-context-",
        ))
        self.home_patch = patch(
            "topsailai.workspace.folder_constants.TOPSAILAI_HOME",
            str(self.home),
        )
        self.home_patch.start()
        for var in ["TOPSAILAI_FLAG_DUMP_MESSAGES", "TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT",
                    "TOPSAILAI_OBTAIN_TOOL_PROMPT_SCRIPT", "TOPSAILAI_CONTEXT_USER_MESSAGE",
                    "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED",
                    "TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"]:
            self.original_env[var] = os.environ.get(var)
            # Clear to avoid interference
            if var in os.environ:
                del os.environ[var]

    def tearDown(self):
        """Restore original environment variables."""
        # No sys.modules purging on purpose: the classes under test read their
        # environment variables during construction, so a fresh import is not
        # needed, and clearing topsailai modules here leaks into sibling test
        # modules that bind topsailai symbols at import time in the same process.

        for var, original_value in self.original_env.items():
            if original_value is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = original_value
        self.home_patch.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    # =========================================================================
    # Group A: Initialization Tests
    # =========================================================================
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_basic(self, mock_generate_prompt, mock_get_managers):
        """Test basic initialization with system_prompt."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        self.assertEqual(pb.system_prompt, "test")
        self.assertEqual(pb.tool_prompt, "")
        self.assertEqual(len(pb.messages), 2)  # system + env
        self.assertEqual(pb.messages[0]["role"], "system")
        self.assertEqual(pb.messages[0]["content"], "test")
        self.assertEqual(pb.messages[1]["role"], "system")
        self.assertEqual(pb.messages[1]["content"], "env_prompt")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_with_tool_prompt(self, mock_generate_prompt, mock_get_managers):
        """Test initialization with tool_prompt."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test", tool_prompt="tool instructions")

        self.assertEqual(pb.tool_prompt, "tool instructions")
        self.assertEqual(len(pb.messages), 3)  # system + env + tool
        self.assertEqual(pb.messages[2]["role"], "system")
        self.assertEqual(pb.messages[2]["content"], "tool instructions")

    def test_init_missing_system_prompt(self):
        """Test assertion error when system_prompt is empty."""
        from topsailai.ai_base.prompt_base import PromptBase

        with self.assertRaises(AssertionError):
            PromptBase(system_prompt="")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_with_system_prompt_script(self, mock_generate_prompt, mock_get_managers):
        """Test initialization appends script prompt when env var is set."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT"] = "/path/to/script.sh"

        with patch("topsailai.ai_base.prompt_base.get_prompt_by_cmd") as mock_cmd:
            mock_cmd.return_value = "script content"
            pb = PromptBase(system_prompt="test")

        self.assertIn("script content", pb.system_prompt)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_hooks_initialized(self, mock_generate_prompt, mock_get_managers):
        """Test that hooks lists are properly initialized."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        self.assertIsInstance(pb.hooks_after_init_prompt, list)
        self.assertIsInstance(pb.hooks_after_new_session, list)
        self.assertIsInstance(pb.hooks_ctx_history, list)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_flag_dump_messages(self, mock_generate_prompt, mock_get_managers):
        """Test flag_dump_messages is set based on env var."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_FLAG_DUMP_MESSAGES"] = "1"
        pb = PromptBase(system_prompt="test")

        self.assertTrue(pb.flag_dump_messages)

    # =========================================================================
    # Group B: Message Management Tests
    # =========================================================================

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_reset_messages(self, mock_generate_prompt, mock_get_managers):
        """Test reset clears and reinitializes messages."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_user_message("user message")  # Add more messages

        pb.reset_messages(to_suppress_log=True)

        self.assertEqual(len(pb.messages), 2)  # Back to system + env
        self.assertEqual(pb.messages[0]["role"], "system")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_user_message_string(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test adding string user message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        initial_count = len(pb.messages)

        pb.add_user_message("hello")

        self.assertEqual(pb.messages[-1]["role"], "user")
        self.assertEqual(pb.messages[-1]["content"], "hello")
        self.assertEqual(len(pb.messages), initial_count + 1)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_user_message_dict(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test adding dict user message (needs formatting)."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_user_message({"key": "value"})

        # Content should be JSON string
        content = pb.messages[-1]["content"]
        parsed = json.loads(content)
        self.assertEqual(parsed, {"key": "value"})

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_add_user_message_none(self, mock_generate_prompt, mock_get_managers):
        """Test adding None user message (should return early)."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        initial_count = len(pb.messages)

        pb.add_user_message(None)

        self.assertEqual(len(pb.messages), initial_count)  # No message added

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_user_message_no_print(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test adding user message without printing."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_user_message("silent message", need_print=False)

        self.assertEqual(pb.messages[-1]["role"], "user")
        mock_print.assert_not_called()

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_assistant_message(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test adding assistant message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_assistant_message("I am an assistant")

        self.assertEqual(pb.messages[-1]["role"], "assistant")
        self.assertEqual(pb.messages[-1]["content"], "I am an assistant")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_assistant_message_with_tool_calls(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test assistant message with tool_calls."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        tool_calls = MagicMock()
        tool_calls.__getitem__ = MagicMock(return_value=MagicMock(id="call_123"))
        tool_calls.__iter__ = MagicMock(return_value=iter([MagicMock(id="call_123")]))

        pb.add_assistant_message("using tool", tool_calls=[tool_calls])

        self.assertEqual(pb.messages[-1]["role"], "assistant")
        self.assertIn("tool_calls", pb.messages[-1])

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_assistant_message_none(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test adding None assistant message (should return early)."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        initial_count = len(pb.messages)

        pb.add_assistant_message(None)

        self.assertEqual(len(pb.messages), initial_count)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_tool_message_with_tool_call_id(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test tool message when last message has tool_calls."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        # Add assistant message with tool_calls
        tool_call_mock = MagicMock()
        tool_call_mock.id = "call_abc"
        pb.add_assistant_message("using tool", tool_calls=[tool_call_mock])

        # Add tool message
        pb.add_tool_message("tool result")

        self.assertEqual(pb.messages[-1]["role"], "tool")
        self.assertEqual(pb.messages[-1]["tool_call_id"], "call_abc")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_tool_message_without_tool_call_id(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test tool message when no tool_calls (falls back to user role)."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_user_message("user message")

        pb.add_tool_message("tool result")

        # Falls back to user role when no tool_call_id
        self.assertEqual(pb.messages[-1]["role"], "user")
        self.assertIsNone(pb.messages[-1]["tool_call_id"])

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_add_tool_message_none(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test adding None tool message (should return early)."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        initial_count = len(pb.messages)

        pb.add_tool_message(None)

        self.assertEqual(len(pb.messages), initial_count)

    # =========================================================================
    # Group C: Hook Tests
    # =========================================================================

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_pre_chat(self, mock_generate_prompt, mock_get_managers, mock_logger):
        """Test hooks are called before chatting."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        mock_hook = MagicMock()
        pb.hooks_pre_chat.append(mock_hook)

        pb.call_hooks_pre_chat()

        mock_hook.assert_called_once_with(pb)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_pre_chat_exception(self, mock_generate_prompt, mock_get_managers):
        """Test hooks_pre_chat handles exceptions gracefully."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        def failing_hook(obj):
            raise ValueError("hook failed")

        pb.hooks_pre_chat.append(failing_hook)

        # Should not raise
        pb.call_hooks_pre_chat()


    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_pre_chat_propagates_context_window_limit(
        self, mock_generate_prompt, mock_get_managers
    ):
        """Test context-window control flow is not swallowed by hook handling."""
        from topsailai.ai_base.exception import ContextWindowLimitError
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        def failing_hook(_obj):
            raise ContextWindowLimitError("context remains above send limit")

        pb.hooks_pre_chat.append(failing_hook)

        with self.assertRaisesRegex(ContextWindowLimitError, "above send limit"):
            pb.call_hooks_pre_chat()


    def test_context_window_limit_error_preserves_message(self):
        """ContextWindowLimitError exposes the original diagnostic message."""
        from topsailai.ai_base.exception import ContextWindowLimitError

        error = ContextWindowLimitError("context remains above model send limit")

        self.assertEqual(str(error), "context remains above model send limit")
        self.assertEqual(error.args, ("context remains above model send limit",))

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_pre_chat_swallows_generic_before_domain_error(
        self, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """A generic hook failure is logged before a later domain error propagates."""
        from topsailai.ai_base.exception import ContextWindowLimitError
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")
        calls = []

        def generic_hook(_obj):
            calls.append("generic")
            raise ValueError("ordinary hook failure")

        def context_hook(_obj):
            calls.append("context")
            raise ContextWindowLimitError("context hard limit")

        trailing_hook = MagicMock()
        pb.hooks_pre_chat.extend([generic_hook, context_hook, trailing_hook])

        with self.assertRaisesRegex(ContextWindowLimitError, "context hard limit"):
            pb.call_hooks_pre_chat()

        self.assertEqual(calls, ["generic", "context"])
        mock_logger.exception.assert_called_once()
        trailing_hook.assert_not_called()

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_pre_chat_propagates_heavy_task_error_distinctly(
        self, mock_generate_prompt, mock_get_managers
    ):
        """HeavyTaskError remains a separate propagating control-flow signal."""
        from topsailai.ai_base.exception import HeavyTaskError
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        def heavy_hook(_obj):
            raise HeavyTaskError("task is too heavy")

        pb.hooks_pre_chat.append(heavy_hook)

        with self.assertRaisesRegex(HeavyTaskError, "task is too heavy"):
            pb.call_hooks_pre_chat()

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_ctx_history_no_hooks(self, mock_generate_prompt, mock_get_managers):
        """Test no error when hooks list is empty."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        # Should not raise
        pb.call_hooks_ctx_history()

    @patch("topsailai.ai_base.prompt_base.get_session_id")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_ctx_history_with_session(self, mock_generate_prompt, mock_get_managers, mock_get_session):
        """Test session message recording."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        mock_hook = MagicMock()
        pb.hooks_ctx_history.append(mock_hook)
        mock_get_session.return_value = "session_123"

        pb.add_user_message("test message")

        mock_hook.add_session_message.assert_called()

    @patch("topsailai.ai_base.prompt_base.is_archive_message_enabled", return_value=True)
    @patch("topsailai.ai_base.prompt_base.is_use_tool_calls")
    @patch("topsailai.ai_base.prompt_base.count_tokens")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_ctx_history_threshold_exceeded(self, mock_generate_prompt, mock_get_managers, mock_count_tokens, mock_is_use_tool_calls, mock_archive_enabled):
        """Test link_messages called when threshold exceeded."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_is_use_tool_calls.return_value = False

        pb = PromptBase(system_prompt="test")
        mock_hook = MagicMock()
        pb.hooks_ctx_history.append(mock_hook)

        # Mock count_tokens to return high value
        mock_count_tokens.return_value = 1500000

        # Add enough messages to trigger threshold
        for i in range(50):
            pb.add_user_message(f"message {i}")

        mock_hook.link_messages.assert_called()

    @patch("topsailai.ai_base.prompt_base.is_archive_message_enabled", return_value=True)
    @patch("topsailai.ai_base.prompt_base.is_use_tool_calls")
    @patch("topsailai.ai_base.prompt_base.count_tokens")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_ctx_history_skips_link_when_tool_calls_enabled(self, mock_generate_prompt, mock_get_managers, mock_count_tokens, mock_is_use_tool_calls, mock_archive_enabled):
        """Test link_messages is skipped when native tool calls are enabled."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_is_use_tool_calls.return_value = True

        pb = PromptBase(system_prompt="test")
        mock_hook = MagicMock()
        pb.hooks_ctx_history.append(mock_hook)

        # Mock count_tokens to return high value
        mock_count_tokens.return_value = 1500000

        # Add enough messages to trigger threshold
        for i in range(50):
            pb.add_user_message(f"message {i}")

        mock_hook.link_messages.assert_not_called()

    @patch("topsailai.ai_base.prompt_base.is_archive_message_enabled", return_value=False)
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_call_hooks_ctx_history_skips_link_when_archive_disabled(
        self, mock_generate_prompt, mock_get_managers, mock_archive_enabled
    ):
        """Test the archive switch skips linking at the prompt entry point."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")
        mock_hook = MagicMock()
        pb.hooks_ctx_history.append(mock_hook)
        pb.threshold_ctx_history.is_exceeded = MagicMock(return_value=True)

        pb.call_hooks_ctx_history()

        mock_hook.link_messages.assert_not_called()
        pb.threshold_ctx_history.is_exceeded.assert_not_called()

    # =========================================================================
    # Group D: Session Management Tests
    # =========================================================================

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_with_message(self, mock_print, mock_generate_prompt, mock_get_managers, mock_logger):
        """Test new session initializes and adds user message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.reset_messages = MagicMock()

        pb.new_session("hello world")

        pb.reset_messages.assert_called_once()
        self.assertEqual(pb.messages[-1]["role"], "user")

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_new_session_without_message(self, mock_generate_prompt, mock_get_managers, mock_logger):
        """Test new session with None message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        initial_count = len(pb.messages)

        pb.new_session(None)

        # No user message added
        self.assertEqual(len(pb.messages), initial_count)

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_new_session_calls_hooks(self, mock_generate_prompt, mock_get_managers, mock_logger):
        """Test new_session calls after_new_session hooks."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        mock_hook = MagicMock()
        pb.hooks_after_new_session.append(mock_hook)

        pb.new_session("test")

        mock_hook.assert_called_once_with(pb)

    # =========================================================================
    # Group F: Context User Messages Tests
    # =========================================================================

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_context_user_messages_initialized_empty(self, mock_generate_prompt, mock_get_managers):
        """Test _build_context_message returns None when no env var is set."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        self.assertIsNone(pb._build_context_message())

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_context_user_messages_env_seed(self, mock_generate_prompt, mock_get_managers):
        """Test TOPSAILAI_CONTEXT_USER_MESSAGE is loaded into _build_context_message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_CONTEXT_USER_MESSAGE"] = "env context"
        pb = PromptBase(system_prompt="test")

        self.assertEqual(pb._build_context_message(), "---\nenv context\n---\n")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_build_context_message_format(self, mock_generate_prompt, mock_get_managers):
        """Test _build_context_message combines items with separator format."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_CONTEXT_USER_MESSAGE"] = "msg1"
        pb = PromptBase(system_prompt="test")

        result = pb._build_context_message()
        expected = "---\nmsg1\n---\n"

        self.assertEqual(result, expected)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_injects_context_message(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test new_session injects combined context message before user message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_CONTEXT_USER_MESSAGE"] = "ctx1"
        pb = PromptBase(system_prompt="test")

        pb.new_session("user task", need_print_message=False)

        user_messages = [m for m in pb.messages if m["role"] == "user"]
        self.assertEqual(len(user_messages), 2)
        # add_user_message formats content via to_json_str
        first_content = json.loads(user_messages[0]["content"])
        self.assertEqual(first_content["step_name"], "observation")
        self.assertEqual(first_content["raw_text"], "---\nctx1\n---\n")
        self.assertEqual(user_messages[1]["content"], "user task")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_no_context_messages_unchanged(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test new_session with empty context_user_messages behaves unchanged."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.context_user_messages = []

        pb.new_session("user task", need_print_message=False)

        user_messages = [m for m in pb.messages if m["role"] == "user"]
        self.assertEqual(len(user_messages), 1)
        self.assertEqual(user_messages[0]["content"], "user task")

    @patch("topsailai.prompt_hub.prompt_tool.get_observation_by_tools")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_context_message_appends_tool_observation_after_env(
        self, mock_generate_prompt, mock_get_managers, mock_get_observation
    ):
        """Test tool observation follows the environment context fragment."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_get_observation.return_value = (
            '<observation source="cmd_tool">\ntool context\n</observation>'
        )
        os.environ["TOPSAILAI_CONTEXT_USER_MESSAGE"] = "env context"
        pb = PromptBase(system_prompt="test")
        pb.available_tools = {"cmd_tool-exec_cmd": MagicMock()}

        result = pb._build_context_message()

        self.assertEqual(
            result,
            '---\nenv context\n'
            '---\n<observation source="cmd_tool">\ntool context\n</observation>\n'
            '---\n',
        )
        mock_get_observation.assert_called_once_with(["cmd_tool-exec_cmd"])

    @patch("topsailai.prompt_hub.prompt_tool.get_observation_by_tools")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_tool_observation_is_injected_only_once(
        self, mock_generate_prompt, mock_get_managers, mock_get_observation
    ):
        """Test one PromptBase instance collects tool observations only once."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_get_observation.return_value = (
            '<observation source="cmd_tool">\ntool context\n</observation>'
        )
        pb = PromptBase(system_prompt="test")
        pb.available_tools = {"cmd_tool-exec_cmd": MagicMock()}

        first_result = pb._build_context_message()
        second_result = pb._build_context_message()

        self.assertIn("tool context", first_result)
        self.assertIsNone(second_result)
        mock_get_observation.assert_called_once()

    @patch("topsailai.prompt_hub.prompt_tool.get_observation_by_tools")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_user_context_is_injected_once_across_sessions(
        self, mock_generate_prompt, mock_get_managers, mock_get_observation
    ):
        """Test startup context is injected once across two sessions."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_get_observation.return_value = (
            '<observation source="cmd_tool">\ntool context\n</observation>'
        )
        self.home.joinpath("USER.md").write_text("user context", encoding="utf-8")
        os.environ["TOPSAILAI_CONTEXT_USER_MESSAGE"] = "original context"
        pb = PromptBase(system_prompt="test")
        pb.available_tools = {"cmd_tool-exec_cmd": MagicMock()}

        with patch("builtins.open", wraps=open) as mock_open:
            pb.new_session("first task", need_print_message=False)
            first_messages = list(pb.messages)
            self.assertEqual(os.environ.get("TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED"), "0")
            pb.new_session("second task", need_print_message=False)
            other = PromptBase(system_prompt="test")
            other.available_tools = {"cmd_tool-exec_cmd": MagicMock()}
            other_result = other._build_context_message()
            self.assertNotIn("user context", other_result)

        first_user_messages = [message for message in first_messages if message["role"] == "user"]
        observation = json.loads(first_user_messages[0]["content"])
        self.assertEqual(observation["step_name"], "observation")
        self.assertLess(observation["raw_text"].index("original context"), observation["raw_text"].index("user context"))
        self.assertLess(observation["raw_text"].index("user context"), observation["raw_text"].index("tool context"))
        self.assertEqual(first_user_messages[1]["content"], "first task")
        second_user_messages = [message for message in pb.messages if message["role"] == "user"]
        self.assertEqual(second_user_messages, [{"role": "user", "content": "second task"}])
        self.assertEqual(observation["raw_text"].count("user context"), 1)
        self.assertEqual(os.environ.get("TOPSAILAI_CONTEXT_USER_MESSAGE"), "")
        self.assertEqual(sum(call.args[0] == str(self.home / "USER.md") for call in mock_open.call_args_list), 1)

        self.assertIn("tool context", other_result)
        self.assertEqual(os.environ.get("TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED"), "0")

    @patch("topsailai.prompt_hub.prompt_tool.get_observation_by_tools")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_first_unsuccessful_user_md_attempt_latches_process_switch(
        self, mock_generate_prompt, mock_get_managers, mock_get_observation
    ):
        """Test missing, blank, and unreadable USER.md attempts latch the switch."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_get_observation.return_value = ""
        for content in (None, " \n", b"\xff"):
            with self.subTest(content=content):
                os.environ.pop("TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED", None)
                user_path = self.home / "USER.md"
                if content is None:
                    user_path.unlink(missing_ok=True)
                elif isinstance(content, bytes):
                    user_path.write_bytes(content)
                else:
                    user_path.write_text(content, encoding="utf-8")
                first = PromptBase(system_prompt="test")
                first._build_context_message()
                self.assertEqual(os.environ.get("TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED"), "0")
                user_path.write_text("created later", encoding="utf-8")
                with patch("builtins.open", wraps=open) as mock_open:
                    second = PromptBase(system_prompt="test")
                    self.assertNotIn("created later", second._build_context_message() or "")
                self.assertFalse(any(
                    call.args and os.fspath(call.args[0]) == os.fspath(user_path)
                    for call in mock_open.call_args_list
                ))

    @patch("topsailai.prompt_hub.prompt_tool.get_observation_by_tools")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_disabled_user_md_preserves_explicit_and_tool_observation(
        self, mock_generate_prompt, mock_get_managers, mock_get_observation
    ):
        """Test disabled USER.md loading leaves other startup sources unchanged."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_get_observation.return_value = '<observation source="cmd_tool">\ntool context\n</observation>'
        self.home.joinpath("USER.md").write_text("user context", encoding="utf-8")
        os.environ["TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED"] = "0"
        os.environ["TOPSAILAI_CONTEXT_USER_MESSAGE"] = "explicit context"
        pb = PromptBase(system_prompt="test")
        pb.available_tools = {"cmd_tool-exec_cmd": MagicMock()}
        with patch("builtins.open", wraps=open) as mock_open:
            result = pb._build_context_message()
        self.assertNotIn("user context", result or "")
        self.assertIn("explicit context", result)
        self.assertIn("tool context", result)
        self.assertEqual(os.environ.get("TOPSAILAI_CONTEXT_USER_MESSAGE"), "")
        self.assertFalse(any(
            call.args and os.fspath(call.args[0]) == os.fspath(self.home / "USER.md")
            for call in mock_open.call_args_list
        ))

    @patch("topsailai.prompt_hub.prompt_tool.get_observation_by_tools")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_persisted_tool_observation_is_not_duplicated(
        self, mock_generate_prompt, mock_get_managers, mock_get_observation
    ):
        """Test a tool observation loaded from session is not appended again."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        tool_observation = (
            '<observation source="cmd_tool">\ntool context\n</observation>'
        )
        mock_get_observation.return_value = tool_observation
        pb = PromptBase(system_prompt="test")
        pb.available_tools = {"cmd_tool-exec_cmd": MagicMock()}
        pb.messages.append({
            "role": "user",
            "content": json.dumps({
                "step_name": "observation",
                "raw_text": f"---\n{tool_observation}\n---\n",
            }),
        })

        result = pb._build_context_message()

        self.assertIsNone(result)
        mock_get_observation.assert_called_once()

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_reset_messages_preserves_context_user_messages(self, mock_generate_prompt, mock_get_managers):
        """Test reset_messages does not clear context_user_messages."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.context_user_messages = ["ctx1"]

        pb.reset_messages(to_suppress_log=True)

        self.assertEqual(pb.context_user_messages, ["ctx1"])

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_prompt(self, mock_generate_prompt, mock_get_managers, mock_logger):
        """Test prompt initialization."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.reset_messages = MagicMock()
        mock_hook = MagicMock()
        pb.hooks_after_init_prompt.append(mock_hook)

        pb.init_prompt()

        pb.reset_messages.assert_called_once()
        mock_hook.assert_called_once_with(pb)

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_prompt_keep_messages_disabled(
        self, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test init_prompt resets messages when persistence is disabled."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "0"
        pb = PromptBase(system_prompt="test")
        pb.add_user_message("existing message")
        pb.reset_messages = MagicMock()
        pb.update_message_for_env = MagicMock()
        mock_hook = MagicMock()
        pb.hooks_after_init_prompt.append(mock_hook)

        pb.init_prompt()

        pb.reset_messages.assert_called_once()
        pb.update_message_for_env.assert_not_called()
        mock_hook.assert_called_once_with(pb)

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_prompt_keep_messages_enabled(
        self, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test an ordinary persistent turn keeps the Environment message unchanged."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        pb = PromptBase(system_prompt="test")
        pb.add_user_message("existing message")
        original_messages = list(pb.messages)
        pb.reset_messages = MagicMock()
        pb.update_message_for_env = MagicMock()
        mock_hook = MagicMock()
        pb.hooks_after_init_prompt.append(mock_hook)

        pb.init_prompt()

        pb.reset_messages.assert_not_called()
        pb.update_message_for_env.assert_not_called()
        mock_hook.assert_called_once_with(pb)
        self.assertEqual(pb.messages, original_messages)

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_init_prompt_keep_messages_empty_messages(
        self, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test init_prompt resets messages when persistence is enabled but messages is empty."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        pb = PromptBase(system_prompt="test")
        # Simulate empty messages after construction
        pb.messages = []
        pb.reset_messages = MagicMock()
        pb.update_message_for_env = MagicMock()
        mock_hook = MagicMock()
        pb.hooks_after_init_prompt.append(mock_hook)

        pb.init_prompt()

        pb.reset_messages.assert_called_once()
        pb.update_message_for_env.assert_not_called()
        mock_hook.assert_called_once_with(pb)

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_keep_messages_does_not_duplicate_user_message(
        self, mock_print, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test persistence mode does not add user_message twice when hook already added it."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        pb = PromptBase(system_prompt="test")

        # Simulate an after-init hook that appends the user message from session.
        def hook(prompt_base):
            prompt_base.add_user_message("turn 1", need_print=False)

        pb.hooks_after_init_prompt.append(hook)

        pb.new_session("turn 1", need_print_message=False)

        user_messages = [m for m in pb.messages if m["role"] == "user"]
        self.assertEqual(len(user_messages), 1)
        self.assertEqual(user_messages[0]["content"], "turn 1")

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_keep_messages_multi_turn_no_duplicates(
        self, mock_print, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test persistence mode across multiple turns keeps history without duplicates."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        pb = PromptBase(system_prompt="test")

        # Simulate an after-init hook that appends session messages.
        session_messages = []

        def hook(prompt_base):
            for msg in session_messages:
                if not message_tool.message_in_list(msg, prompt_base.messages):
                    prompt_base.messages.append(msg)

        pb.hooks_after_init_prompt.append(hook)

        # Turn 1: session has the first user message.
        session_messages = [{"role": "user", "content": "turn 1"}]
        pb.new_session("turn 1", need_print_message=False)
        self.assertEqual(len([m for m in pb.messages if m["role"] == "user"]), 1)

        # Simulate an assistant reply produced during the ReAct loop.
        pb.messages.append({"role": "assistant", "content": "answer 1"})

        # Turn 2: session now has turn 1 + assistant answer + turn 2.
        session_messages = [
            {"role": "user", "content": "turn 1"},
            {"role": "assistant", "content": "answer 1"},
            {"role": "user", "content": "turn 2"},
        ]
        pb.new_session("turn 2", need_print_message=False)

        user_messages = [m for m in pb.messages if m["role"] == "user"]
        self.assertEqual(len(user_messages), 2)
        self.assertEqual(user_messages[0]["content"], "turn 1")
        self.assertEqual(user_messages[1]["content"], "turn 2")

        assistant_messages = [m for m in pb.messages if m["role"] == "assistant"]
        self.assertEqual(len(assistant_messages), 1)
        self.assertEqual(assistant_messages[0]["content"], "answer 1")

    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_keep_messages_adds_new_user_message(
        self, mock_print, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test persistence mode still adds user_message when it is not in history."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        pb = PromptBase(system_prompt="test")

        # No after-init hook adds the message.
        pb.new_session("turn 1", need_print_message=False)

        user_messages = [m for m in pb.messages if m["role"] == "user"]
        self.assertEqual(len(user_messages), 1)
    @patch("topsailai.ai_base.prompt_base.logger")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_new_session_keep_messages_appends_when_not_at_tail(
        self, mock_print, mock_generate_prompt, mock_get_managers, mock_logger
    ):
        """Test persistence mode appends user_message when it exists in history but is not the tail."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        pb = PromptBase(system_prompt="test")

        # Pre-populate ai_agent.messages with an older copy of the same user
        # message followed by an assistant reply. The current user_message must
        # still be appended at the tail because it has the highest priority.
        pb.messages.append({"role": "user", "content": "turn 1"})
        pb.messages.append({"role": "assistant", "content": "answer 1"})

        pb.new_session("turn 1", need_print_message=False)

        user_messages = [m for m in pb.messages if m["role"] == "user"]
        self.assertEqual(len(user_messages), 2)
        self.assertEqual(user_messages[0]["content"], "turn 1")
        self.assertEqual(user_messages[1]["content"], "turn 1")
        self.assertEqual(pb.messages[-1]["role"], "user")
        self.assertEqual(pb.messages[-1]["content"], "turn 1")

    # =========================================================================
    # Group E: Utility Method Tests
    # =========================================================================

    def test_hook_format_content_dict(self):
        """Test formatting dict content."""
        from topsailai.ai_base.prompt_base import PromptBase

        pb = PromptBase.__new__(PromptBase)

        result = pb.hook_format_content({"key": "value"})

        # JSON with indent=2
        self.assertEqual(result, '{\n  "key": "value"\n}')

    def test_hook_format_content_string(self):
        """Test formatting string content."""
        from topsailai.ai_base.prompt_base import PromptBase

        pb = PromptBase.__new__(PromptBase)

        result = pb.hook_format_content("hello")

        self.assertEqual(result, "hello")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_update_message_for_env(self, mock_generate_prompt, mock_get_managers):
        """Test updating environment message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "new_env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.update_message_for_env()

        self.assertEqual(pb.messages[1]["content"], "new_env_prompt")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_ordinary_refresh_respects_keep_messages(
        self, mock_generate_prompt, mock_get_managers
    ):
        """Test ordinary refresh runs only when cross-turn persistence is disabled."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.side_effect = ["initial", "refreshed"]
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        self.assertFalse(pb.refresh_message_for_env_on_ordinary_context())
        self.assertEqual(pb.messages[1]["content"], "initial")
        self.assertEqual(mock_generate_prompt.call_count, 1)

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "0"
        self.assertTrue(pb.refresh_message_for_env_on_ordinary_context())
        self.assertEqual(pb.messages[1]["content"], "refreshed")
        self.assertEqual(mock_generate_prompt.call_count, 2)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_iteration_end_trigger_is_ignored_even_when_persistence_disabled(
        self, mock_generate_prompt, mock_get_managers
    ):
        """The per-iteration trigger never refreshes, even with KEEP=0."""
        from topsailai.ai_base.prompt_base import PromptBase
        from topsailai.ai_base.constants import ENV_REFRESH_TRIGGER_ITERATION_END

        mock_generate_prompt.side_effect = ["initial", "refreshed"]
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "0"
        self.assertFalse(
            pb.refresh_message_for_env_on_ordinary_context(
                trigger=ENV_REFRESH_TRIGGER_ITERATION_END))
        self.assertEqual(pb.messages[1]["content"], "initial")
        self.assertEqual(mock_generate_prompt.call_count, 1)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_iteration_end_trigger_is_ignored_when_persistence_enabled(
        self, mock_generate_prompt, mock_get_managers
    ):
        """The per-iteration trigger never refreshes, even with KEEP=1."""
        from topsailai.ai_base.prompt_base import PromptBase
        from topsailai.ai_base.constants import ENV_REFRESH_TRIGGER_ITERATION_END

        mock_generate_prompt.side_effect = ["initial", "refreshed"]
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "1"
        self.assertFalse(
            pb.refresh_message_for_env_on_ordinary_context(
                trigger=ENV_REFRESH_TRIGGER_ITERATION_END))
        self.assertEqual(pb.messages[1]["content"], "initial")
        self.assertEqual(mock_generate_prompt.call_count, 1)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_summary_applied_trigger_refreshes_when_persistence_disabled(
        self, mock_generate_prompt, mock_get_managers
    ):
        """A non-iteration trigger still refreshes with KEEP=0."""
        from topsailai.ai_base.prompt_base import PromptBase
        from topsailai.ai_base.constants import ENV_REFRESH_TRIGGER_SUMMARY_APPLIED

        mock_generate_prompt.side_effect = ["initial", "refreshed"]
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        os.environ["TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS"] = "0"
        self.assertTrue(
            pb.refresh_message_for_env_on_ordinary_context(
                trigger=ENV_REFRESH_TRIGGER_SUMMARY_APPLIED))
        self.assertEqual(pb.messages[1]["content"], "refreshed")
        self.assertEqual(mock_generate_prompt.call_count, 2)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_update_message_for_env_accepts_trigger(
        self, mock_generate_prompt, mock_get_managers
    ):
        """update_message_for_env regenerates regardless of the trigger."""
        from topsailai.ai_base.prompt_base import PromptBase
        from topsailai.ai_base.constants import ENV_REFRESH_TRIGGER_DIRECT_CHAT

        mock_generate_prompt.return_value = "new_env_prompt"
        mock_get_managers.return_value = []
        pb = PromptBase(system_prompt="test")

        pb.update_message_for_env(trigger=ENV_REFRESH_TRIGGER_DIRECT_CHAT)

        self.assertEqual(pb.messages[1]["content"], "new_env_prompt")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_update_message_for_tool(self, mock_generate_prompt, mock_get_managers):
        """Test updating tool message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test", tool_prompt="old tool")
        pb.update_message_for_tool()

        self.assertEqual(pb.messages[2]["content"], "old tool")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_get_tool_call_id_with_tool_calls(self, mock_generate_prompt, mock_get_managers):
        """Test getting tool_call_id from last message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        # Add assistant message with tool_calls
        tool_call_mock = MagicMock()
        tool_call_mock.id = "call_xyz"
        pb.add_assistant_message("using tool", tool_calls=[tool_call_mock])

        result = pb.get_tool_call_id()

        self.assertEqual(result, "call_xyz")

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_get_tool_call_id_without_tool_calls(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test getting tool_call_id when none exists."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_user_message("hello")

        result = pb.get_tool_call_id()

        self.assertIsNone(result)

    @patch("topsailai.ai_base.prompt_base.time_tool")
    @patch("topsailai.ai_base.prompt_base.get_agent_name")
    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_dump_messages(self, mock_print, mock_generate_prompt, mock_get_managers,
                           mock_get_agent, mock_time):
        """Test dumping messages to file."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []
        mock_get_agent.return_value = "test_agent"
        mock_time.get_current_date.return_value = "2025-01-01"

        pb = PromptBase(system_prompt="test")
        pb.add_user_message("test")

        result = pb.dump_messages()

        self.assertIsNotNone(result)
        self.assertTrue(os.path.exists(result))
        self.assertIn("test_agent", result)

        # Cleanup
        if os.path.exists(result):
            os.remove(result)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_load_messages(self, mock_generate_prompt, mock_get_managers):
        """Test loading messages from file."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        # Create temp file
        test_messages = [{"role": "user", "content": "loaded"}]
        temp_file = "/tmp/test_messages.json"
        with open(temp_file, 'w') as f:
            f.write(json.dumps(test_messages))

        pb.load_messages(temp_file)

        self.assertEqual(len(pb.messages), 1)
        self.assertEqual(pb.messages[0]["content"], "loaded")

        # Cleanup
        os.remove(temp_file)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_get_work_memory_first_position(self, mock_generate_prompt, mock_get_managers):
        """Test finding first non-system message."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")

        # No non-system messages, only system at 0 and 1
        result = pb.get_work_memory_first_position()

        self.assertIsNone(result)

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    @patch("topsailai.ai_base.prompt_base.print_step")
    def test_get_work_memory_first_position_with_user(self, mock_print, mock_generate_prompt, mock_get_managers):
        """Test finding first non-system message after user message added."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        pb.add_user_message("user message")

        result = pb.get_work_memory_first_position()

        self.assertEqual(result, 2)  # Index 2 is the user message

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env")
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env")
    def test_append_message(self, mock_generate_prompt, mock_get_managers):
        """Test append_message adds to context."""
        from topsailai.ai_base.prompt_base import PromptBase

        mock_generate_prompt.return_value = "env_prompt"
        mock_get_managers.return_value = []

        pb = PromptBase(system_prompt="test")
        initial_count = len(pb.messages)

        pb.append_message({"role": "user", "content": "test"})

        self.assertEqual(len(pb.messages), initial_count + 1)
        self.assertEqual(pb.messages[-1]["content"], "test")

    def test_threshold_context_history_is_exceeded_with_tool_calls_enabled(self):
        """Test is_exceeded returns False when native tool calls are enabled."""
        from topsailai.ai_base.prompt_base import ThresholdContextHistory
        from topsailai.utils.env_tool import ctxm_set_env

        threshold = ThresholdContextHistory()
        messages = [{"role": "user", "content": f"message {i}"} for i in range(100)]

        # Enable archiving so native tool calls are the only reason for False;
        # otherwise the disabled-by-default archive switch would mask it.
        with ctxm_set_env({"TOPSAILAI_USE_TOOL_CALLS": "1",
                           "TOPSAILAI_ARCHIVE_MESSAGE_ENABLED": "1"}):
            self.assertFalse(threshold.is_exceeded(messages))

    @patch("topsailai.ai_base.prompt_base.count_tokens")
    def test_threshold_context_history_is_exceeded_without_tool_calls(self, mock_count_tokens):
        """Test is_exceeded returns True when threshold exceeded and tool calls disabled."""
        from topsailai.ai_base.prompt_base import ThresholdContextHistory
        from topsailai.utils.env_tool import ctxm_set_env

        threshold = ThresholdContextHistory()
        messages = [{"role": "user", "content": f"message {i}"} for i in range(100)]
        mock_count_tokens.return_value = 110000  # exceeds 0.8 * 128000

        # Archiving is disabled by default, so this test must enable it
        # explicitly to reach the threshold evaluation it asserts.
        with ctxm_set_env({"TOPSAILAI_USE_TOOL_CALLS": "0",
                           "TOPSAILAI_ARCHIVE_MESSAGE_ENABLED": "1"}):
            self.assertTrue(threshold.is_exceeded(messages))


class TestPromptStartupContextOptOut(unittest.TestCase):
    """Verify internal prompts do not read or consume startup context when disabled."""

    @patch("topsailai.ai_base.prompt_base.get_managers_by_env", return_value=[])
    @patch("topsailai.ai_base.prompt_base.generate_prompt_for_env", return_value="env_prompt")
    def test_disabled_startup_context_skips_read_and_cleanup(self, _prompt, _managers):
        """The explicit opt-out preserves environment startup state."""
        from topsailai.ai_base.prompt_base import PromptBase
        from topsailai.ai_base import prompt_base

        with patch.object(type(prompt_base.EnvReaderInstance), "context_user_message_content", new_callable=PropertyMock) as context_property, \
                patch.object(prompt_base.EnvReaderInstance, "clean_context_x_message") as clean_context:
            prompt = PromptBase("test", load_startup_context=False)
            self.assertIsNone(prompt._build_context_message())

        context_property.assert_not_called()
        clean_context.assert_not_called()
        self.assertFalse(prompt.load_startup_context)

class TestTeamTaskPoolSessionMessagePersist(unittest.TestCase):
    """Test the task-pool session-message persistence gate in PromptBase."""

    def setUp(self):
        """Create a PromptBase with a single recording history hook."""
        tmp_root = Path(__file__).resolve().parents[2] / ".tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        self.home = Path(tempfile.mkdtemp(
            dir=tmp_root,
            prefix="task-pool-persist-",
        ))
        self.home_patch = patch(
            "topsailai.workspace.folder_constants.TOPSAILAI_HOME",
            str(self.home),
        )
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)
        self.addCleanup(shutil.rmtree, str(self.home), True)

        self.generate_patch = patch(
            "topsailai.ai_base.prompt_base.generate_prompt_for_env",
            return_value="env_prompt",
        )
        self.generate_patch.start()
        self.addCleanup(self.generate_patch.stop)

        self.managers_patch = patch(
            "topsailai.ai_base.prompt_base.get_managers_by_env",
            return_value=[],
        )
        self.managers_patch.start()
        self.addCleanup(self.managers_patch.stop)

        self.session_patch = patch(
            "topsailai.ai_base.prompt_base.get_session_id",
            return_value="session_123",
        )
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)

        from topsailai.ai_base.prompt_base import PromptBase

        self.pb = PromptBase(system_prompt="test")
        self.hook = MagicMock()
        self.pb.hooks_ctx_history.append(self.hook)

    def _task_message(self):
        """Return a task message in the shape a task-pool member receives."""
        return {"role": "user", "content": json.dumps({"step_name": "task"})}

    def test_task_message_recorded_when_switch_on(self):
        """Default mode still records the task message."""
        self.pb.messages.append(self._task_message())

        self.pb.call_hooks_ctx_history()

        self.hook.add_session_message.assert_called()

    def test_task_message_suppressed_when_switch_off(self):
        """The task message stays out of the session record when the switch is off."""
        with patch(
                "topsailai.ai_base.prompt_base."
                "is_team_task_pool_session_message_persist_enabled",
                return_value=False,
        ):
            self.pb.messages.append(self._task_message())

            self.pb.call_hooks_ctx_history()

        self.hook.add_session_message.assert_not_called()

    def test_dict_content_task_message_suppressed_when_switch_off(self):
        """A dict-shaped task message is suppressed the same way."""
        with patch(
                "topsailai.ai_base.prompt_base."
                "is_team_task_pool_session_message_persist_enabled",
                return_value=False,
        ):
            self.pb.messages.append(
                {"role": "user", "content": {"step_name": "task"}}
            )

            self.pb.call_hooks_ctx_history()

        self.hook.add_session_message.assert_not_called()

    def test_plain_message_still_recorded_when_switch_off(self):
        """Only task messages are suppressed; ordinary messages still record."""
        with patch(
                "topsailai.ai_base.prompt_base."
                "is_team_task_pool_session_message_persist_enabled",
                return_value=False,
        ):
            self.pb.messages.append({"role": "user", "content": "hello"})

            self.pb.call_hooks_ctx_history()

        self.hook.add_session_message.assert_called()

    def test_final_answer_still_recorded_when_switch_off(self):
        """The member's final answer is not a task message, so it still records."""
        with patch(
                "topsailai.ai_base.prompt_base."
                "is_team_task_pool_session_message_persist_enabled",
                return_value=False,
        ):
            self.pb.messages.append(
                {"role": "assistant", "content": "final answer"}
            )

            self.pb.call_hooks_ctx_history()

        self.hook.add_session_message.assert_called()

    def test_malformed_content_is_not_suppressed(self):
        """Unparsable content falls through to the normal recording path."""
        with patch(
                "topsailai.ai_base.prompt_base."
                "is_team_task_pool_session_message_persist_enabled",
                return_value=False,
        ):
            self.pb.messages.append({"role": "user", "content": "{not json"})

            self.pb.call_hooks_ctx_history()

        self.hook.add_session_message.assert_called()


if __name__ == "__main__":
    unittest.main()
