'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2027-01-01
  Purpose: Unit tests for the two LLM response guard switches.
'''

import os
import unittest
from unittest.mock import MagicMock, patch

from topsailai.utils import json_tool
from topsailai.ai_base.llm_hooks import executor


class _FakeEnvReader:
    """Minimal env reader double exposing ``check_bool``."""

    def __init__(self, value):
        self.value = value

    def check_bool(self, name, default=None):
        """Return the configured boolean value regardless of the name."""
        return self.value


class TestJsonMistakeFixSwitch(unittest.TestCase):
    """Switch for the common-module LLM JSON mistake repair layer."""

    def setUp(self):
        """Reset the once-per-process skip log latch."""
        json_tool._llm_json_mistake_fix_skip_logged = False

    def test_enabled_by_default(self):
        """An unset variable keeps the repair layer enabled."""
        self.assertTrue(json_tool.is_llm_json_mistake_fix_enabled())

    def test_disabled_by_zero(self):
        """A zero value disables the repair layer."""
        with patch.dict(os.environ, {"TOPSAILAI_LLM_JSON_MISTAKE_FIX_ENABLED": "0"}):
            self.assertFalse(json_tool.is_llm_json_mistake_fix_enabled())

    def test_enabled_by_one(self):
        """A one value enables the repair layer."""
        with patch.dict(os.environ, {"TOPSAILAI_LLM_JSON_MISTAKE_FIX_ENABLED": "1"}):
            self.assertTrue(json_tool.is_llm_json_mistake_fix_enabled())

    def test_reader_parameter_is_used(self):
        """An injected reader decides the result instead of the environment."""
        self.assertTrue(
            json_tool.is_llm_json_mistake_fix_enabled(_FakeEnvReader(True))
        )
        self.assertFalse(
            json_tool.is_llm_json_mistake_fix_enabled(_FakeEnvReader(False))
        )

    def test_repair_runs_when_enabled(self):
        """Malformed JSON is repaired while the switch is enabled."""
        broken = '{"a": 1'
        self.assertEqual(json_tool.fix_llm_mistakes_on_json(broken), '{"a": 1}')

    def test_repair_skipped_when_disabled(self):
        """The raw text is returned unchanged while the switch is disabled."""
        broken = '```json\n{"a": 1}\n```'
        with patch.dict(os.environ, {"TOPSAILAI_LLM_JSON_MISTAKE_FIX_ENABLED": "0"}):
            self.assertEqual(json_tool.fix_llm_mistakes_on_json(broken), broken)

    def test_to_json_str_skipped_when_disabled(self):
        """to_json_str returns the raw string unchanged while disabled."""
        broken = '```json\n{"a": 1}\n```'
        with patch.dict(os.environ, {"TOPSAILAI_LLM_JSON_MISTAKE_FIX_ENABLED": "0"}):
            self.assertEqual(json_tool.to_json_str(broken), broken)

    def test_to_json_str_repairs_when_enabled(self):
        """to_json_str still repairs the string while enabled."""
        broken = '{"a": 1'
        self.assertEqual(json_tool.to_json_str(broken), '{"a": 1}')

    def test_skip_is_logged_once(self):
        """The skip warning is emitted once per process."""
        with patch.dict(os.environ, {"TOPSAILAI_LLM_JSON_MISTAKE_FIX_ENABLED": "0"}):
            with patch.object(json_tool.logger, "warning") as mock_warning:
                json_tool.fix_llm_mistakes_on_json("{")
                json_tool.fix_llm_mistakes_on_json("{")
                self.assertEqual(mock_warning.call_count, 1)


class TestLlmMistakeHookSwitch(unittest.TestCase):
    """Switch for the hook-based LLM mistake handling layer."""

    def setUp(self):
        """Reset the once-per-process skip log latch."""
        executor._llm_mistake_hook_skip_logged = False

    def test_enabled_by_default(self):
        """An unset variable keeps the hook layer enabled."""
        self.assertTrue(executor.is_llm_mistake_hook_enabled())

    def test_disabled_by_zero(self):
        """A zero value disables the hook layer."""
        with patch.dict(os.environ, {"TOPSAILAI_LLM_MISTAKE_HOOK_ENABLED": "0"}):
            self.assertFalse(executor.is_llm_mistake_hook_enabled())

    def test_reader_parameter_is_used(self):
        """An injected reader decides the result instead of the environment."""
        self.assertTrue(executor.is_llm_mistake_hook_enabled(_FakeEnvReader(True)))
        self.assertFalse(executor.is_llm_mistake_hook_enabled(_FakeEnvReader(False)))

    @patch("topsailai.ai_base.llm_hooks.executor.module_tool.get_var")
    @patch("topsailai.ai_base.llm_hooks.executor.get_hooks_runtime")
    @patch(
        "topsailai.ai_base.llm_hooks.executor.env_tool.EnvReaderInstance.get_list_str"
    )
    def test_hooks_run_when_enabled(
        self, mock_get_list_str, mock_get_hooks, mock_get_var
    ):
        """The after-chat hook rewrites the content while enabled."""
        mock_get_list_str.return_value = None
        mock_get_hooks.return_value = ["topsailai.ai_base.llm_hooks.hook_after_chat.kimi"]
        mock_get_var.return_value = MagicMock(return_value="fixed content")

        result = executor.hook_execute("TOPSAILAI_HOOK_AFTER_LLM_CHAT", "raw content")

        self.assertEqual(result, "fixed content")

    @patch("topsailai.ai_base.llm_hooks.executor.module_tool.get_var")
    @patch("topsailai.ai_base.llm_hooks.executor.get_hooks_runtime")
    @patch(
        "topsailai.ai_base.llm_hooks.executor.env_tool.EnvReaderInstance.get_list_str"
    )
    def test_hooks_skipped_when_disabled(
        self, mock_get_list_str, mock_get_hooks, mock_get_var
    ):
        """The content is returned unchanged and no hook is resolved while disabled."""
        with patch.dict(os.environ, {"TOPSAILAI_LLM_MISTAKE_HOOK_ENABLED": "0"}):
            result = executor.hook_execute(
                "TOPSAILAI_HOOK_AFTER_LLM_CHAT", "raw content"
            )

        self.assertEqual(result, "raw content")
        mock_get_list_str.assert_not_called()
        mock_get_hooks.assert_not_called()
        mock_get_var.assert_not_called()

    @patch("topsailai.ai_base.llm_hooks.executor.module_tool.get_var")
    @patch(
        "topsailai.ai_base.llm_hooks.executor.env_tool.EnvReaderInstance.get_list_str"
    )
    def test_before_chat_hooks_unaffected_when_disabled(
        self, mock_get_list_str, mock_get_var
    ):
        """The message sanitizer hook point is not gated by the mistake switch."""
        mock_get_list_str.return_value = ["topsailai.ai_base.llm_hooks.hook_before_chat.tool_call_pairing"]
        mock_get_var.return_value = MagicMock(return_value=["sanitized"])

        with patch.dict(os.environ, {"TOPSAILAI_LLM_MISTAKE_HOOK_ENABLED": "0"}):
            result = executor.hook_execute("TOPSAILAI_HOOK_BEFORE_LLM_CHAT", ["raw"])

        self.assertEqual(result, ["sanitized"])

    def test_skip_is_logged_once(self):
        """The skip warning is emitted once per process."""
        with patch.dict(os.environ, {"TOPSAILAI_LLM_MISTAKE_HOOK_ENABLED": "0"}):
            with patch.object(executor.logger, "warning") as mock_warning:
                executor.hook_execute("TOPSAILAI_HOOK_AFTER_LLM_CHAT", "a")
                executor.hook_execute("TOPSAILAI_HOOK_AFTER_LLM_CHAT", "b")
                self.assertEqual(mock_warning.call_count, 1)


if __name__ == "__main__":
    unittest.main()
