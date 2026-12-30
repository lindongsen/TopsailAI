"""
Unit tests for workspace/context/agent2llm.py module.

This module tests the ContextRuntimeAgent2LLM class which handles
agent-to-LLM message conversion and context summarization.

Author: mm-m25
Created: 2026-04-19
"""

import unittest
from unittest.mock import MagicMock, patch
import os


class TestContextRuntimeAgent2LLM(unittest.TestCase):
    """Test suite for ContextRuntimeAgent2LLM class."""

    def setUp(self):
        """Set up test fixtures."""
        self.summary_guard_patcher = patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "0",
        })
        self.summary_guard_patcher.start()
        metrics_patcher = patch("topsailai.context.ctx_manager.get_session_manager")
        self.metrics_manager = metrics_patcher.start().return_value
        self.metrics_manager.accumulate_session_metrics.return_value = True
        self.addCleanup(metrics_patcher.stop)

        from topsailai.workspace.context.agent2llm import ContextRuntimeAgent2LLM

        class TestableAgent2LLM(ContextRuntimeAgent2LLM):
            def __init__(self):
                self.summary_count = 0
                self._ai_agent = MagicMock()
                self._ai_agent.runtime.token_stat.current_tokens = 0
                self._messages = []
                self._session_id = "test-session-123"
                self._first_position = 0
                self._summarize_messages_impl = None
                # The implementation reads the first position from the ai_agent mock,
                # so wire the mock to return the current test value.
                self._ai_agent.get_work_memory_first_position.side_effect = lambda: self._first_position

            @property
            def ai_agent(self):
                return self._ai_agent

            @property
            def messages(self):
                return self._messages

            @property
            def session_id(self):
                return self._session_id

            def get_work_memory_first_position(self):
                return self._first_position

            def _summarize_messages(self, messages):
                if self._summarize_messages_impl is not None:
                    return self._summarize_messages_impl(messages)
                mock_prompt = MagicMock()
                mock_prompt.prompt_ctl.messages = [
                    {"role": "assistant", "content": "Summarized content"}
                ]
                return mock_prompt, "Summarized content"

            def _get_head_offset_to_keep_in_summary(self, offset=None):
                return offset if offset is not None else 5

            def _get_quantity_threshold(self):
                return 50
        self.test_instance = TestableAgent2LLM()

    def tearDown(self):
        """Clean up after tests."""
        self.test_instance = None
        self.summary_guard_patcher.stop()


class TestDelAgentMessages(TestContextRuntimeAgent2LLM):
    """Test suite for del_agent_messages method."""

    def test_del_agent_messages_with_empty_indexes(self):
        """Test deletion with empty indexes returns empty list."""
        result = self.test_instance.del_agent_messages([])
        self.assertEqual(result, [])

    def test_del_agent_messages_with_none_indexes(self):
        """Test deletion with None indexes returns empty list."""
        result = self.test_instance.del_agent_messages(None)
        self.assertEqual(result, [])

    def test_del_agent_messages_with_first_position_none(self):
        """Test deletion when first position is None returns empty list."""
        self.test_instance._first_position = None
        result = self.test_instance.del_agent_messages([0, 1])
        self.assertEqual(result, [])

    def test_del_agent_messages_no_system_messages(self):
        """Test deletion when no system messages to skip."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there"},
            {"role": "user", "content": "How are you?"},
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.json_tool') as mock_json:
            mock_json.json_load.side_effect = lambda x: x
            result = self.test_instance.del_agent_messages([0])
            self.assertIn(0, result)

    def test_del_agent_messages_with_system_message(self):
        """Test deletion with system message in list."""
        self.test_instance._ai_agent.messages = [
            {"role": "system", "content": "You are helpful"},
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.json_tool') as mock_json:
            mock_json.json_load.side_effect = lambda x: x
            result = self.test_instance.del_agent_messages([1])
            self.assertIn(1, result)

    def test_del_agent_messages_to_del_last(self):
        """Test deletion with to_del_last flag."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
            {"role": "user", "content": "Last"},
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.json_tool') as mock_json:
            mock_json.json_load.side_effect = lambda x: x
            result = self.test_instance.del_agent_messages([0], to_del_last=True)
            self.assertIn(0, result)

    def test_del_agent_messages_updates_messages(self):
        """Test that deletion actually updates the messages list."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.json_tool') as mock_json:
            mock_json.json_load.side_effect = lambda x: x
            self.test_instance.del_agent_messages([0])
            self.assertIsNotNone(self.test_instance._ai_agent.messages)



class TestGetCurrentTokens(TestContextRuntimeAgent2LLM):
    """Test suite for _get_current_tokens method in Agent2LLM."""

    def test_summary_count_initialized_and_recorded(self):
        """Record one summary locally and persist only its delta through the mock."""
        self.assertEqual(self.test_instance.summary_count, 0)
        self.test_instance._record_summary_applied()
        self.assertEqual(self.test_instance.summary_count, 1)
        self.metrics_manager.accumulate_session_metrics.assert_called_once_with(
            "test-session-123", summary_count=1,
        )

    def test_get_current_tokens_default_cached(self):
        """Test default behavior returns cached tokenStat.current_tokens."""
        with patch('topsailai.workspace.context.base.env_tool') as mock_env:
            mock_env.EnvReaderInstance.check_bool.return_value = False
            result = self.test_instance._get_current_tokens()
            self.assertEqual(result, 0)

    def test_get_current_tokens_realtime(self):
        """Test real-time calculation uses ai_agent.messages."""
        with patch('topsailai.workspace.context.base.env_tool') as mock_env:
            mock_env.EnvReaderInstance.check_bool.return_value = True
            with patch('topsailai.workspace.context.base.count_tokens') as mock_count:
                mock_count.return_value = 55
                self.test_instance._ai_agent.messages = [
                    {"role": "user", "content": "hello"},
                    {"role": "assistant", "content": "world"},
                ]
                result = self.test_instance._get_current_tokens()
                self.assertEqual(result, 55)
                mock_count.assert_called_once_with(
                    str(self.test_instance._ai_agent.messages)
                )

    def test_get_current_tokens_realtime_with_messages_arg(self):
        """Test real-time calculation respects explicit messages argument."""
        with patch('topsailai.workspace.context.base.env_tool') as mock_env:
            mock_env.EnvReaderInstance.check_bool.return_value = True
            with patch('topsailai.workspace.context.base.count_tokens') as mock_count:
                mock_count.return_value = 7
                custom_messages = [{"role": "user", "content": "custom"}]
                result = self.test_instance._get_current_tokens(messages=custom_messages)
                self.assertEqual(result, 7)
                mock_count.assert_called_once_with(str(custom_messages))

class TestIsNeedSummarizeForProcessing(TestContextRuntimeAgent2LLM):
    """Test suite for is_need_summarize_for_processing method."""

    def test_no_threshold_returns_false(self):
        """Test that no threshold returns False."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        result = self.test_instance.is_need_summarize_for_processing()
        self.assertFalse(result)

    def test_messages_below_threshold_returns_false(self):
        """Test messages below threshold returns False."""
        self.test_instance._ai_agent.messages = ["msg1", "msg2", "msg3"]
        self.test_instance._get_quantity_threshold = MagicMock(return_value=50)
        result = self.test_instance.is_need_summarize_for_processing()
        self.assertFalse(result)

    def test_messages_at_threshold_returns_true(self):
        """Test messages at threshold returns True."""
        self.test_instance._ai_agent.messages = [f"msg{i}" for i in range(50)]
        self.test_instance._get_quantity_threshold = MagicMock(return_value=50)
        result = self.test_instance.is_need_summarize_for_processing()
        self.assertTrue(result)

    def test_messages_above_threshold_returns_true(self):
        """Test messages above threshold returns True."""
        self.test_instance._ai_agent.messages = [f"msg{i}" for i in range(100)]
        self.test_instance._get_quantity_threshold = MagicMock(return_value=50)
        result = self.test_instance.is_need_summarize_for_processing()
        self.assertTrue(result)

    def test_token_threshold_disabled_returns_false(self):
        """Test that token check is disabled when threshold is 0."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.runtime.token_stat.current_tokens = 999999
        with patch('topsailai.workspace.context.agent2llm.env_tool') as mock_env:
            mock_env.EnvReaderInstance.get.return_value = 0
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertFalse(result)

    def test_token_usage_below_threshold_returns_false(self):
        """Test pending-message token usage below threshold returns False."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        with patch('topsailai.workspace.context.agent2llm.env_tool') as mock_env:
            mock_env.EnvReaderInstance.get.return_value = 128000
            with patch.object(
                self.test_instance, '_get_current_tokens', return_value=127999
            ) as mock_tokens:
                result = self.test_instance.is_need_summarize_for_processing()

        self.assertFalse(result)
        mock_tokens.assert_called_once_with(self.test_instance._ai_agent.messages)

    def test_token_usage_at_threshold_returns_false(self):
        """Test token usage equal to threshold returns False."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        with patch('topsailai.workspace.context.agent2llm.env_tool') as mock_env:
            mock_env.EnvReaderInstance.get.return_value = 128000
            with patch.object(
                self.test_instance, '_get_current_tokens', return_value=128000
            ):
                result = self.test_instance.is_need_summarize_for_processing()

        self.assertFalse(result)

    def test_token_usage_above_threshold_returns_true(self):
        """Test pending-message token usage above threshold returns True."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        with patch('topsailai.workspace.context.agent2llm.env_tool') as mock_env:
            mock_env.EnvReaderInstance.get.return_value = 128000
            with patch.object(
                self.test_instance, '_get_current_tokens', return_value=128001
            ) as mock_tokens:
                result = self.test_instance.is_need_summarize_for_processing()

        self.assertTrue(result)
        mock_tokens.assert_called_once_with(self.test_instance._ai_agent.messages)

    def test_token_access_error_returns_false(self):
        """Test that token access errors are handled gracefully."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.llm_model = None
        with patch('topsailai.workspace.context.agent2llm.env_tool') as mock_env:
            mock_env.EnvReaderInstance.get.return_value = 128000
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertFalse(result)

    def test_is_need_summarize_uses_agent2llm_env_var(self):
        """Test that TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD is used."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "20",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "50",
        }):
            with patch('topsailai.workspace.context.agent2llm.random.choice', return_value=13):
                self.test_instance._ai_agent.messages = [f"msg{i}" for i in range(20)]
                # Remove the override so the real _get_quantity_threshold runs.
                del type(self.test_instance)._get_quantity_threshold

                result = self.test_instance.is_need_summarize_for_processing()

                self.assertTrue(result)

    def test_is_need_summarize_agent2llm_falls_back_to_legacy(self):
        """Test fallback to legacy shared env var when agent2llm var is unset."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "30",
        }):
            with patch('topsailai.workspace.context.agent2llm.random.choice', return_value=13):
                self.test_instance._ai_agent.messages = [f"msg{i}" for i in range(30)]
                del type(self.test_instance)._get_quantity_threshold

                result = self.test_instance.is_need_summarize_for_processing()

                self.assertTrue(result)

    @patch('topsailai.workspace.context.agent2llm.random.choice', return_value=23)
    def test_is_need_summarize_agent2llm_wins_over_legacy(self, mock_choice):
        """Test layer-specific env var takes precedence over legacy shared var."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "23",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "100",
        }):
            self.test_instance._ai_agent.messages = [f"msg{i}" for i in range(23)]
            del type(self.test_instance)._get_quantity_threshold

            result = self.test_instance.is_need_summarize_for_processing()

            self.assertTrue(result)

    def test_is_need_summarize_agent2llm_disabled(self):
        """Test quantity summarization disabled when both agent2llm and legacy are unset."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "",
        }):
            self.test_instance._ai_agent.messages = [f"msg{i}" for i in range(200)]
            del type(self.test_instance)._get_quantity_threshold

            result = self.test_instance.is_need_summarize_for_processing()

            self.assertFalse(result)

    def test_token_usage_above_threshold_with_realtime(self):
        """Test token threshold uses real-time calculation when enabled."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.messages = [{"role": "user", "content": "x" * 1000}]
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "10",
            "TOPSAILAI_REALTIME_TOKEN_CALCULATION": "1",
        }):
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertTrue(result)


class TestSummarizeMessagesForProcessing(TestContextRuntimeAgent2LLM):
    """Test suite for summarize_messages_for_processing method."""

    def test_first_position_none_returns_none(self):
        """Test summarization when first position is None returns None."""
        self.test_instance._first_position = None
        result = self.test_instance.summarize_messages_for_processing()
        self.assertIsNone(result)

    def test_empty_messages_returns_none(self):
        """Test summarization with empty messages returns None."""
        self.test_instance._ai_agent.messages = []
        self.test_instance._first_position = 0
        result = self.test_instance.summarize_messages_for_processing()
        self.assertIsNone(result)

    def test_short_messages_no_summarize(self):
        """Test that short messages don't need summarization."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
        ]
        self.test_instance._first_position = 0

        with patch('topsailai.workspace.context.agent2llm.print_error') as mock_print_error:
            result = self.test_instance.summarize_messages_for_processing()
            self.assertIsNone(result)
            mock_print_error.assert_called()

    def test_force_summarize_bypasses_short_message_guard(self):
        """Forced summarization must bypass the ordinary short-message guard."""
        self.test_instance._ai_agent.messages = [
            {
                "role": "user",
                "content": {"step_name": "task", "raw_text": "task"},
            },
            {"role": "assistant", "content": "large observation"},
        ]
        self.test_instance._first_position = 0
        runtime_token_stat = self.test_instance._ai_agent.runtime.token_stat
        self.test_instance._ai_agent.llm_model.tokenStat.add_msgs.side_effect = (
            AssertionError("legacy TokenStat path must not be used")
        )

        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }):
            with patch.object(
                self.test_instance,
                '_summarize_messages',
                wraps=self.test_instance._summarize_messages,
            ) as mock_summary:
                result = self.test_instance.summarize_messages_for_processing(
                    head_offset_to_keep=0,
                    force=True,
                )

        self.assertEqual(result, "Summarized content")
        mock_summary.assert_called_once()
        runtime_token_stat.add_msgs.assert_called_once_with(
            self.test_instance._ai_agent.messages,
            reset_cached_tokens=False,
        )

    def _budget_messages(self):
        """Return Agent2LLM messages with overlapping preserved partitions."""
        task = {
            "role": "user",
            "content": {"step_name": "task", "raw_text": "task"},
        }
        return [
            task,
            {"role": "assistant", "content": "compressible"},
            {"role": "user", "content": "last user"},
        ]

    def test_summary_budget_normal_path_calls_summarizer(self):
        """A useful summary below the threshold must follow the normal path."""
        messages = self._budget_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "64000",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "4096",
        }):
            with patch.object(
                self.test_instance,
                '_get_current_tokens',
                side_effect=[70000, 1000, 5000],
            ):
                with patch.object(
                    self.test_instance,
                    '_summarize_messages',
                    wraps=self.test_instance._summarize_messages,
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                    )

        self.assertEqual(result, "Summarized content")
        mock_summary.assert_called_once()

    def test_summarize_prints_message_count_and_tokens(self):
        """The post-summarization console line must report the token count too."""
        messages = self._budget_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "64000",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "4096",
        }):
            with patch.object(
                self.test_instance,
                '_get_current_tokens',
                side_effect=[70000, 1000, 5000],
            ):
                with patch(
                    'topsailai.workspace.context.agent2llm.print_info'
                ) as mock_print_info:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                    )

        self.assertEqual(result, "Summarized content")
        printed = [call.args[0] for call in mock_print_info.call_args_list]
        new_context_lines = [
            line for line in printed if "New context messages for processing" in line
        ]
        self.assertEqual(len(new_context_lines), 1)
        self.assertIn("msg_len=[", new_context_lines[0])
        self.assertIn("tokens=[5000]", new_context_lines[0])

    def test_summary_budget_above_threshold_skips_without_mutation(self):
        """P plus R above T must skip before calling the summary LLM."""
        messages = self._budget_messages()
        original_messages = list(messages)
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "64000",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "4096",
        }):
            with patch.object(
                self.test_instance,
                '_get_current_tokens',
                side_effect=[70000, 63000],
            ):
                with patch.object(
                    self.test_instance,
                    '_summarize_messages',
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                    )

        self.assertIsNone(result)
        mock_summary.assert_not_called()
        self.assertEqual(self.test_instance._ai_agent.messages, original_messages)

    def test_summary_budget_not_smaller_skips_without_mutation(self):
        """P plus R at current usage must skip an unprofitable summary."""
        messages = self._budget_messages()
        original_messages = list(messages)
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "64000",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "4096",
        }):
            with patch.object(
                self.test_instance,
                '_get_current_tokens',
                side_effect=[10000, 6000],
            ):
                with patch.object(
                    self.test_instance,
                    '_summarize_messages',
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                    )

        self.assertIsNone(result)
        mock_summary.assert_not_called()
        self.assertEqual(self.test_instance._ai_agent.messages, original_messages)

    def test_force_summarize_bypasses_conservative_budget_guard(self):
        """Forced summarization may bypass an ordinary profitability estimate."""
        messages = self._budget_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "64000",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "4096",
        }):
            with patch.object(
                self.test_instance,
                '_get_current_tokens',
                side_effect=[10000, 6000, 5000],
            ):
                with patch.object(
                    self.test_instance,
                    '_summarize_messages',
                    wraps=self.test_instance._summarize_messages,
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                        force=True,
                    )

        self.assertEqual(result, "Summarized content")
        mock_summary.assert_called_once()

    def test_force_summarize_rejects_no_compressible_messages(self):
        """Forced summarization must preserve the no-compressible hard guard."""
        messages = self._budget_messages()
        original_messages = list(messages)
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }):
            with patch.object(
                self.test_instance,
                '_get_tail_offset_to_keep_in_summary',
                return_value=len(messages),
            ):
                with patch.object(
                    self.test_instance,
                    '_summarize_messages',
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                        force=True,
                    )

        self.assertIsNone(result)
        mock_summary.assert_not_called()
        self.assertEqual(self.test_instance._ai_agent.messages, original_messages)

    def test_force_summarize_rejects_dynamic_capacity_failure(self):
        """Forced Agent2LLM summary must obey dynamic capacity constraints."""
        messages = self._budget_messages()
        original_messages = list(messages)
        self.test_instance._ai_agent.messages = list(messages)

        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }):
            with patch.object(
                self.test_instance,
                "_check_dynamic_summary_feasibility",
                return_value=(
                    False,
                    "summary_input_exceeds_safe_limit",
                    900,
                    800,
                ),
            ):
                with patch.object(
                    self.test_instance,
                    "_summarize_messages",
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                        force=True,
                    )

        self.assertIsNone(result)
        mock_summary.assert_not_called()
        self.assertEqual(self.test_instance._ai_agent.messages, original_messages)

    def test_summary_budget_disabled_threshold_does_not_intercept(self):
        """A non-positive threshold disables the feasibility guard."""
        messages = self._budget_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "0",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "4096",
        }):
            with patch.object(
                self.test_instance,
                '_get_current_tokens',
                side_effect=[100, 150, 50],
            ):
                with patch.object(
                    self.test_instance,
                    '_summarize_messages',
                    wraps=self.test_instance._summarize_messages,
                ) as mock_summary:
                    result = self.test_instance.summarize_messages_for_processing(
                        head_offset_to_keep=0,
                    )

        self.assertEqual(result, "Summarized content")
        mock_summary.assert_called_once()

    def test_summary_budget_deduplicates_overlapping_preserved_messages(self):
        """Head, session, tail, and last-user overlap must count once."""
        messages = self._budget_messages()
        self.test_instance._messages = [messages[0], messages[2]]

        preserved = self.test_instance._build_agent2llm_preserved_messages(
            messages,
            head_offset_to_keep=1,
            tail_offset_to_keep=1,
            need_session_messages=True,
        )

        self.assertEqual(preserved, [messages[0], messages[2]])

    def test_summarize_with_custom_messages(self):
        """Test summarization with custom messages."""
        custom_messages = [
            {"role": "user", "content": f"Message {i}"}
            for i in range(30)
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.logger'):
            with patch('topsailai.workspace.context.agent2llm.print_info'):
                result = self.test_instance.summarize_messages_for_processing(
                    messages=custom_messages
                )
                self.assertIsNotNone(result)
                self.assertEqual(result, "Summarized content")

    def test_summarize_logs_runtime_and_working_memory_counts(self):
        """Log the full Agent2LLM count and wrapper working-memory slice."""
        prefix_messages = [
            {"role": "system", "content": "system"},
            {"role": "assistant", "content": "setup"},
        ]
        work_messages = [
            {"role": "user", "content": f"Message {i}"}
            for i in range(30)
        ]
        self.test_instance._ai_agent.messages = prefix_messages + work_messages
        self.test_instance._first_position = 2

        with patch.dict(os.environ, {
            "TOPSAILAI_CONTEXT_SUMMARY_MODE": "runtime",
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }):
            with patch(
                "topsailai.workspace.context.agent2llm.logger"
            ) as mock_logger:
                result = self.test_instance.summarize_messages_for_processing()

        self.assertEqual(result, "Summarized content")
        mock_logger.info.assert_any_call(
            "[summarize_messages_for_processing] summary input context: "
            "agent2llm_message_count=%s, working_memory_message_count=%s, "
            "working_memory_start_position=%s, summary_mode=%s, session_id=%s",
            32,
            30,
            2,
            "runtime",
            "test-session-123",
        )

    def test_summarize_updates_ai_agent_messages(self):
        """A real summary rebuilds messages and refreshes Environment content once."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": f"Message {i}"}
            for i in range(30)
        ]
        self.test_instance._first_position = 0
        original_len = len(self.test_instance._ai_agent.messages)

        payload = "private-context-" + "x" * 300000
        prompt = MagicMock()
        prompt.prompt_ctl.messages = [{"role": "assistant", "content": payload}]
        self.test_instance._summarize_messages_impl = lambda messages: (prompt, payload)
        self.test_instance._get_current_tokens = MagicMock(return_value=100)
        with patch('topsailai.workspace.context.agent2llm.logger') as log:
            with patch('topsailai.workspace.context.agent2llm.print_info'):
                self.test_instance.summarize_messages_for_processing()
                self.assertNotEqual(len(self.test_instance._ai_agent.messages), original_len)
        self.test_instance._ai_agent.update_message_for_env.assert_called_once_with(
            trigger='summary_applied')
        self.assertTrue(any(m.get("content") == payload for m in self.test_instance._ai_agent.messages))
        rendered = [call.args[0] % call.args[1:] for call in log.info.call_args_list]
        self.assertTrue(any("layer=Agent2LLM" in line for line in rendered))
        self.assertTrue(any("session_id=test-session-123" in line for line in rendered))
        self.assertTrue(all(payload not in line and len(line) < 1024 for line in rendered))


    def _make_session_messages(self, count):
        """Helper to create distinct session messages."""
        return [{"role": "user", "content": f"session-msg-{i}"} for i in range(count)]

    def _make_agent_messages(self, count):
        """Helper to create distinct agent messages."""
        return [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"agent-msg-{i}"}
            for i in range(count)
        ]

    def test_summarize_session_keep_ratio_env_var(self):
        """Test TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO controls session drop."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "100",
            "TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO": "0.3",
            "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0",
        }):
            # 29 >= 100 * 0.3 = 30? No, 29 < 30 => keep
            session_msgs = self._make_session_messages(29)
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertIn("session-msg-0", final_contents)
    def test_summarize_session_keep_ratio_env_var_drop(self):
        """Test TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO triggers drop."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "100",
            "TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO": "0.3",
        }):
            # 30 >= 100 * 0.3 = 30 => drop
            session_msgs = self._make_session_messages(30)
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertNotIn("session-msg-0", final_contents)

    def test_summarize_session_keep_ratio_invalid_fallback(self):
        """Test invalid session maximum ratios fall back to 0.5."""
        for invalid_ratio in ("1.5", "nan", "inf", "-inf"):
            with self.subTest(invalid_ratio=invalid_ratio):
                with patch.dict(os.environ, {
                    "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "100",
                    "TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO": invalid_ratio,
                }):
                    # fallback ratio 0.5 => threshold 50; 50 >= 50 => drop
                    session_msgs = self._make_session_messages(50)
                    self.test_instance._messages = session_msgs
                    self.test_instance._ai_agent.messages = self._make_agent_messages(30)
                    self.test_instance._first_position = 0

                    with patch('topsailai.workspace.context.agent2llm.logger'):
                        with patch('topsailai.workspace.context.agent2llm.print_info'):
                            self.test_instance.summarize_messages_for_processing()

                    final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
                    self.assertNotIn("session-msg-0", final_contents)

    def test_summarize_min_extra_messages_env_var(self):
        """Test TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES controls short-circuit."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "100",
            "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "5",
        }):
            session_msgs = self._make_session_messages(10)
            self.test_instance._messages = session_msgs
            # total 12, session 10, need total >= 10 + 5 = 15 => skip summary
            self.test_instance._ai_agent.messages = self._make_agent_messages(2)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.print_info') as mock_print_info:
                result = self.test_instance.summarize_messages_for_processing()
                self.assertIsNone(result)
                mock_print_info.assert_called()

    def test_summarize_min_extra_messages_invalid_fallback(self):
        """Test invalid TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES falls back to 17."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "100",
            "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "-3",
        }):
            session_msgs = self._make_session_messages(10)
            self.test_instance._messages = session_msgs
            # fallback min_extra=17 => need total >= 10 + 17 = 27; total 20 => skip
            self.test_instance._ai_agent.messages = self._make_agent_messages(10)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.print_info') as mock_print_info:
                result = self.test_instance.summarize_messages_for_processing()
                self.assertIsNone(result)
                mock_print_info.assert_called()

    def test_summarize_uses_agent2llm_threshold_for_session_keep(self):
        """Test TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD used to decide keeping session messages."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "20",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "10",
        }):
            session_msgs = self._make_session_messages(9)  # 9 < 20/2=10, keep
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertIn("session-msg-0", final_contents)
            self.assertIn("session-msg-8", final_contents)

    def test_summarize_falls_back_to_legacy_threshold_for_session_keep(self):
        """Test fallback to legacy threshold when agent2llm var is unset."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "20",
        }):
            session_msgs = self._make_session_messages(9)  # 9 < 20/2=10, keep
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertIn("session-msg-0", final_contents)

    def test_summarize_agent2llm_wins_over_legacy_for_session_keep(self):
        """Test layer-specific threshold takes precedence over legacy for session keep decision."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "20",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "10",
        }):
            # 9 >= 10/2=5 would drop if legacy used; 9 < 20/2=10 should keep with agent2llm
            session_msgs = self._make_session_messages(9)
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertIn("session-msg-0", final_contents)

    def test_summarize_drops_session_when_agent2llm_threshold_exceeded(self):
        """Test session messages dropped when agent2llm threshold exceeded."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "20",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "100",
        }):
            session_msgs = self._make_session_messages(10)  # 10 >= 20/2=10, drop
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertNotIn("session-msg-0", final_contents)

    def test_summarize_drops_session_when_legacy_threshold_exceeded(self):
        """Test session messages dropped when legacy threshold exceeded."""
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD": "",
            "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD": "20",
        }):
            session_msgs = self._make_session_messages(10)  # 10 >= 20/2=10, drop
            self.test_instance._messages = session_msgs
            self.test_instance._ai_agent.messages = self._make_agent_messages(30)
            self.test_instance._first_position = 0

            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

            final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
            self.assertNotIn("session-msg-0", final_contents)

class TestEdgeCases(TestContextRuntimeAgent2LLM):
    """Test suite for edge cases and error handling."""

    def test_large_index_list(self):
        """Test handling of large index list."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": f"Message {i}"}
            for i in range(10)
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.json_tool') as mock_json:
            mock_json.json_load.side_effect = lambda x: x
            result = self.test_instance.del_agent_messages([0, 1, 2, 100, 200])
            self.assertIsInstance(result, list)

    def test_multiple_summarization_calls(self):
        """Test multiple summarization calls don't cause issues."""
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": f"Message {i}"}
            for i in range(30)
        ]
        self.test_instance._first_position = 0
        
        with patch('topsailai.workspace.context.agent2llm.logger'):
            with patch('topsailai.workspace.context.agent2llm.print_info'):
                result1 = self.test_instance.summarize_messages_for_processing()
                result2 = self.test_instance.summarize_messages_for_processing()
                self.assertIsNotNone(result1)
                self.assertIsInstance(result2, (str, type(None)))

    def test_summarize_preserves_task_messages(self):
        """Test that role=user, step_name=task messages are preserved during summarization."""
        task_msg_1 = {"role": "user", "content": {"step_name": "task", "raw_text": "Task one"}}
        task_msg_2 = {"role": "user", "content": {"step_name": "task", "raw_text": "Task two"}}
        normal_messages = [
            {"role": "user", "content": "Message 0"},
            {"role": "assistant", "content": "Reply 1"},
            {"role": "user", "content": "Message 2"},
            {"role": "assistant", "content": "Reply 3"},
        ]
        self.test_instance._ai_agent.messages = normal_messages + [task_msg_1, task_msg_2]
        self.test_instance._first_position = 0

        with patch('topsailai.workspace.context.agent2llm.logger'):
            with patch('topsailai.workspace.context.agent2llm.print_info'):
                self.test_instance.summarize_messages_for_processing()

        final_messages = self.test_instance._ai_agent.messages
        final_contents = [m.get("content") for m in final_messages]
        self.assertIn({"step_name": "task", "raw_text": "Task one"}, final_contents)
        self.assertIn({"step_name": "task", "raw_text": "Task two"}, final_contents)

    def test_task_messages_not_sent_to_summarizer(self):
        """Test that the summarizer receives the current runtime messages.

        The implementation passes the current runtime messages to
        `_summarize_messages`. In runtime-summary mode the actual messages used
        for the LLM summary are taken from `self.ai_agent.messages`, so task
        messages are not excluded from the input.
        """
        task_msg = {"role": "user", "content": {"step_name": "task", "raw_text": "Task only"}}
        normal_messages = [
            {"role": "user", "content": "Message 0"},
            {"role": "assistant", "content": "Reply 1"},
            {"role": "user", "content": "Message 2"},
        ]
        self.test_instance._ai_agent.messages = [task_msg] + normal_messages
        self.test_instance._first_position = 0

        captured = []
        def mock_summarize(messages):
            captured.append(messages)
            mock_llm_chat = MagicMock()
            mock_llm_chat.prompt_ctl.messages = [
                {"role": "assistant", "content": "Summarized content"}
            ]
            return mock_llm_chat, "Summarized content"
        self.test_instance._summarize_messages_impl = mock_summarize

        with patch.dict(os.environ, {"TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0"}):
            with patch.object(self.test_instance, '_get_tail_offset_to_keep_in_summary', return_value=0):
                with patch('topsailai.workspace.context.agent2llm.logger'):
                    with patch('topsailai.workspace.context.agent2llm.print_info'):
                        self.test_instance.summarize_messages_for_processing(
                            head_offset_to_keep=0,
                            force=True,
                        )

        self.assertEqual(len(captured), 1)
        # Runtime messages (including task messages) are forwarded to the
        # summarizer wrapper; the actual summary is built from ai_agent.messages.
        self.assertIn(task_msg, captured[0])

    def test_task_messages_preserve_chronological_order(self):
        """Test that only the head-portion task messages survive summarization.

        The final message list follows:
            head_portion + [summary_answer] + [last_user_message]
        where head_portion extends up to and including the first task message.
        Later task messages are part of the summarized range.
        """
        task_msg_1 = {"role": "user", "content": {"step_name": "task", "raw_text": "Task one"}}
        task_msg_2 = {"role": "user", "content": {"step_name": "task", "raw_text": "Task two"}}
        normal_messages = [
            {"role": "user", "content": "Message 0"},
            {"role": "assistant", "content": "Reply 1"},
            {"role": "user", "content": "Message 2"},
            {"role": "assistant", "content": "Reply 3"},
            {"role": "user", "content": "Message 4"},
        ]
        # Order: normal0, normal1, task1, normal2, normal3, task2, normal4
        self.test_instance._ai_agent.messages = [
            normal_messages[0],
            normal_messages[1],
            task_msg_1,
            normal_messages[2],
            normal_messages[3],
            task_msg_2,
            normal_messages[4],
        ]
        self.test_instance._first_position = 0

        with patch.dict(os.environ, {"TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0"}):
            with patch('topsailai.workspace.context.agent2llm.logger'):
                with patch('topsailai.workspace.context.agent2llm.print_info'):
                    self.test_instance.summarize_messages_for_processing()

        final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
        # task1 is inside head_portion and must survive as a standalone message.
        self.assertIn({"step_name": "task", "raw_text": "Task one"}, final_contents)
        # task2 is after head_portion and is summarized away.
        self.assertNotIn({"step_name": "task", "raw_text": "Task two"}, final_contents)
        idx_task1 = final_contents.index({"step_name": "task", "raw_text": "Task one"})
        idx_summary = final_contents.index("Summarized content")
        # Task one is in the head portion, so it precedes the summary.
        self.assertLess(idx_task1, idx_summary)



    def test_summarize_tail_offset_preserved(self):
        """Test that tail offset preserves the most recent Agent2LLM messages."""
        task_msg = {"role": "user", "content": {"step_name": "task", "raw_text": "Task tail"}}
        self.test_instance._ai_agent.messages = [
            task_msg,
            {"role": "assistant", "content": "msg0"},
            {"role": "user", "content": "msg1"},
            {"role": "assistant", "content": "msg2"},
            {"role": "user", "content": "msg3"},
            {"role": "assistant", "content": "msg4"},
        ]

        mock_llm_chat = MagicMock()
        mock_llm_chat.prompt_ctl.messages = [
            {"role": "assistant", "content": "Summary with tail"}
        ]

        with patch.dict(os.environ, {"TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0"}):
            with patch.object(self.test_instance, '_summarize_messages', return_value=(mock_llm_chat, "Summary with tail")):
                with patch.object(self.test_instance, '_get_head_offset_to_keep_in_summary', return_value=0):
                    with patch.object(self.test_instance, '_get_tail_offset_to_keep_in_summary', return_value=2):
                        self.test_instance.summarize_messages_for_processing()

        final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
        # The head-portion task message and the two tail messages survive.
        self.assertIn({"step_name": "task", "raw_text": "Task tail"}, final_contents)
        self.assertIn("Summary with tail", final_contents)
        self.assertIn("msg3", final_contents)
        self.assertIn("msg4", final_contents)
        # msg0, msg1 and msg2 are in the summarized range.
        self.assertNotIn("msg0", final_contents)
        self.assertNotIn("msg1", final_contents)
        self.assertNotIn("msg2", final_contents)

        # Verify required order: head_portion + tail_portion + summary + last_user_message.
        idx_task = final_contents.index({"step_name": "task", "raw_text": "Task tail"})
        idx_msg3 = final_contents.index("msg3")
        idx_msg4 = final_contents.index("msg4")
        idx_summary = final_contents.index("Summary with tail")
        self.assertLess(idx_task, idx_msg3)
        self.assertLess(idx_task, idx_msg4)
        self.assertLess(idx_msg3, idx_summary)
        self.assertLess(idx_msg4, idx_summary)

    def test_summarize_tail_offset_zero_preserves_only_last_user_message(self):
        """Test that tail offset 0 preserves only head-portion and last user message."""
        task_msg = {"role": "user", "content": {"step_name": "task", "raw_text": "Task tail zero"}}
        self.test_instance._ai_agent.messages = [
            task_msg,
            {"role": "assistant", "content": "msg0"},
            {"role": "user", "content": "msg1"},
            {"role": "assistant", "content": "msg2"},
        ]
        # Provide a User2Agent session message so last_user_message resolves to msg1.
        self.test_instance._messages = [{"role": "user", "content": "msg1"}]

        mock_llm_chat = MagicMock()
        mock_llm_chat.prompt_ctl.messages = [
            {"role": "assistant", "content": "Summary"}
        ]

        with patch.dict(os.environ, {"TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0"}):
            with patch.object(self.test_instance, '_summarize_messages', return_value=(mock_llm_chat, "Summary")):
                with patch.object(self.test_instance, '_get_head_offset_to_keep_in_summary', return_value=0):
                    with patch.object(self.test_instance, '_get_tail_offset_to_keep_in_summary', return_value=0):
                        self.test_instance.summarize_messages_for_processing()

        final_contents = [m.get("content") for m in self.test_instance._ai_agent.messages]
        # The head-portion task message and the real last user message survive.
        self.assertIn({"step_name": "task", "raw_text": "Task tail zero"}, final_contents)
        self.assertIn("Summary", final_contents)
        self.assertIn("msg1", final_contents)
        self.assertNotIn("msg0", final_contents)
        self.assertNotIn("msg2", final_contents)

    def test_summarize_tail_offset_larger_than_messages_skips_without_compressible_content(self):
        """Test that preserving every message skips summarization."""
        task_msg = {"role": "user", "content": {"step_name": "task", "raw_text": "Task tail big"}}
        self.test_instance._ai_agent.messages = [
            task_msg,
            {"role": "assistant", "content": "msg0"},
            {"role": "user", "content": "msg1"},
            {"role": "assistant", "content": "msg2"},
        ]
        self.test_instance._messages = [{"role": "user", "content": "msg1"}]
        original_messages = list(self.test_instance._ai_agent.messages)

        with patch.dict(os.environ, {"TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0"}):
            with patch.object(self.test_instance, '_summarize_messages') as mock_summarize:
                with patch.object(self.test_instance, '_get_head_offset_to_keep_in_summary', return_value=0):
                    with patch.object(self.test_instance, '_get_tail_offset_to_keep_in_summary', return_value=100):
                        result = self.test_instance.summarize_messages_for_processing(force=True)

        self.assertIsNone(result)
        mock_summarize.assert_not_called()
        self.assertEqual(self.test_instance._ai_agent.messages, original_messages)

    def _run_tail_zero_summary(self, env_value=None):
        """Summarize with zero offsets and return the resulting contents."""
        task_msg = {"role": "user", "content": {"step_name": "task", "raw_text": "Task keep last"}}
        self.test_instance._ai_agent.messages = [
            task_msg,
            {"role": "assistant", "content": "msg0"},
            {"role": "user", "content": "msg1"},
            {"role": "assistant", "content": "msg2"},
        ]
        self.test_instance._messages = [{"role": "user", "content": "msg1"}]

        mock_llm_chat = MagicMock()
        mock_llm_chat.prompt_ctl.messages = [
            {"role": "assistant", "content": "Summary"}
        ]

        env = {
            "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0",
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }
        if env_value is not None:
            env["TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE"] = env_value
        with patch.dict(os.environ, env):
            with patch.object(self.test_instance, '_summarize_messages', return_value=(mock_llm_chat, "Summary")):
                with patch.object(self.test_instance, '_get_head_offset_to_keep_in_summary', return_value=0):
                    with patch.object(self.test_instance, '_get_tail_offset_to_keep_in_summary', return_value=0):
                        self.test_instance.summarize_messages_for_processing()

        return [m.get("content") for m in self.test_instance._ai_agent.messages]

    def test_summarize_keeps_last_user_message_by_default(self):
        """The last user message survives when the switch is unset."""
        contents = self._run_tail_zero_summary()
        self.assertIn("msg1", contents)

    def test_summarize_keeps_last_user_message_when_switch_enabled(self):
        """An explicit enabled switch keeps the last user message."""
        contents = self._run_tail_zero_summary("1")
        self.assertIn("msg1", contents)

    def test_summarize_drops_last_user_message_when_switch_disabled(self):
        """A disabled switch summarizes the last user message away."""
        contents = self._run_tail_zero_summary("0")
        self.assertNotIn("msg1", contents)
        self.assertIn("Summary", contents)

    def test_partitions_drop_last_user_message_when_switch_disabled(self):
        """Feasibility partitions follow the same switch as reconstruction."""
        messages = [
            {"role": "user", "content": {"step_name": "task", "raw_text": "task"}},
            {"role": "assistant", "content": "compressible"},
            {"role": "user", "content": "last user"},
        ]
        self.test_instance._messages = [messages[-1]]

        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE": "0",
        }):
            preserved, _ = self.test_instance._build_agent2llm_summary_partitions(
                messages, 0, 0, False
            )

        self.assertNotIn(messages[-1], preserved)


class TestSummarizeRuntimeMessagesForProcessing(TestContextRuntimeAgent2LLM):
    """Test runtime-mode summarization source selection for Agent2LLM."""

    def _make_messages(self, count, prefix="agent"):
        """Helper to create distinct agent messages."""
        return [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"{prefix}-msg-{i}"}
            for i in range(count)
        ]

    @patch('topsailai.workspace.context.base.get_llm_chat')
    def test_runtime_summary_uses_agent_messages_even_when_short(self, mock_get_llm_chat):
        """Agent2LLM summary uses self.ai_agent.messages even when fewer than 7."""
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_SUMMARY_MODE": "runtime"}):
            self.test_instance._ai_agent.messages = self._make_messages(3, "agent")
            self.test_instance._messages = self._make_messages(20, "session")
            self.test_instance._ai_agent.agent_type = "test_agent"

            mock_llm_chat = MagicMock()
            mock_llm_chat.chat.return_value = "Summary"
            mock_get_llm_chat.return_value = mock_llm_chat

            self.test_instance._summarize_runtime_messages([])

            # The LLM should receive self.ai_agent.messages, not fall back
            self.assertEqual(len(mock_llm_chat.prompt_ctl.messages), 3)
            self.assertEqual(mock_llm_chat.prompt_ctl.messages[0]["content"], "agent-msg-0")

    @patch('topsailai.workspace.context.base.get_llm_chat')
    def test_runtime_summary_uses_fallback_when_longer(self, mock_get_llm_chat):
        """Defensive fallback: use caller messages when longer than runtime store."""
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_SUMMARY_MODE": "runtime"}):
            self.test_instance._ai_agent.messages = self._make_messages(5, "agent")
            self.test_instance._messages = self._make_messages(20, "session")
            self.test_instance._ai_agent.agent_type = "test_agent"

            mock_llm_chat = MagicMock()
            mock_llm_chat.chat.return_value = "Summary"
            mock_get_llm_chat.return_value = mock_llm_chat

            fallback = self._make_messages(30, "fallback")
            self.test_instance._summarize_runtime_messages(fallback)

            # Defensive fallback prefers the longer caller-supplied messages.
            self.assertEqual(len(mock_llm_chat.prompt_ctl.messages), 30)
            self.assertEqual(mock_llm_chat.prompt_ctl.messages[0]["content"], "fallback-msg-0")

    @patch('topsailai.workspace.context.base.get_llm_chat')
    def test_runtime_summary_uses_agent_messages_when_longer(self, mock_get_llm_chat):
        """Agent2LLM summary uses self.ai_agent.messages when it is the longer source."""
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_SUMMARY_MODE": "runtime"}):
            self.test_instance._ai_agent.messages = self._make_messages(5, "agent")
            self.test_instance._messages = self._make_messages(20, "session")
            self.test_instance._ai_agent.agent_type = "test_agent"

            mock_llm_chat = MagicMock()
            mock_llm_chat.chat.return_value = "Summary"
            mock_get_llm_chat.return_value = mock_llm_chat

            fallback = self._make_messages(3, "fallback")
            self.test_instance._summarize_runtime_messages(fallback)

            # When ai_agent.messages is longer than fallback, the runtime store is used.
            self.assertEqual(len(mock_llm_chat.prompt_ctl.messages), 5)
            self.assertEqual(mock_llm_chat.prompt_ctl.messages[0]["content"], "agent-msg-0")
    @patch('topsailai.workspace.context.base.get_llm_chat')
    def test_runtime_summary_fallback_when_agent_messages_empty(self, mock_get_llm_chat):
        """Agent2LLM summary falls back to caller messages when agent store is empty."""
        with patch.dict(os.environ, {"TOPSAILAI_CONTEXT_SUMMARY_MODE": "runtime"}):
            self.test_instance._ai_agent.messages = []
            self.test_instance._messages = []
            self.test_instance._ai_agent.agent_type = "test_agent"

            mock_llm_chat = MagicMock()
            mock_llm_chat.chat.return_value = "Summary"
            mock_get_llm_chat.return_value = mock_llm_chat

            fallback = self._make_messages(10, "fallback")
            self.test_instance._summarize_runtime_messages(fallback)

            # Should fall back to caller-provided messages
            self.assertEqual(len(mock_llm_chat.prompt_ctl.messages), 10)
            self.assertEqual(mock_llm_chat.prompt_ctl.messages[0]["content"], "fallback-msg-0")
    def test_duplicate_count_disabled_returns_false(self):
        """Test duplicate count check disabled when threshold is 0."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.runtime.token_stat.current_tokens = 0
        self.test_instance._ai_agent.runtime.tool_stat.get_consecutive_duplicate_count.return_value = 5
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_DUP_TOOL_CALL_SUMMARIZE_THRESHOLD": "0",
        }):
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertFalse(result)

    def test_ct5_keep_session_preserves_forwarded_prefix(self):
        """CT-5: Summary input and rebuilt context preserve configured order.

        The summary request receives the complete pre-summary Agent2LLM runtime
        messages. After summarization, only the configured head/session/tail
        messages remain stable; this is distinct from reusing the full summary
        prefix for a later inference request.
        """
        task_msg = {"role": "user", "content": {"step_name": "task", "raw_text": "CT5 task"}}
        agent_messages = [
            task_msg,
            {"role": "assistant", "content": "agent-obs-0"},
            {"role": "user", "content": "agent-q-1"},
            {"role": "assistant", "content": "agent-obs-1"},
            {"role": "user", "content": "agent-q-2"},
        ]
        session_messages = [
            {"role": "user", "content": "session-msg-0"},
            {"role": "user", "content": "session-msg-1"},
        ]

        combinations = (
            ("keep-head0-tail0", "1", 0, 0, [task_msg, *session_messages, {"role": "assistant", "content": "Summarized content"}]),
            ("drop-head0-tail0", "0", 0, 0, [task_msg, {"role": "assistant", "content": "Summarized content"}, session_messages[-1]]),
            ("keep-head2-tail1", "1", 2, 1, [task_msg, agent_messages[1], *session_messages, agent_messages[-1], {"role": "assistant", "content": "Summarized content"}]),
            ("drop-head2-tail1", "0", 2, 1, [task_msg, agent_messages[1], agent_messages[-1], {"role": "assistant", "content": "Summarized content"}, session_messages[-1]]),
        )

        for name, keep, head_offset, tail_offset, expected_messages in combinations:
            with self.subTest(name=name):
                self.test_instance._ai_agent.messages = list(agent_messages)
                self.test_instance._messages = list(session_messages)
                self.test_instance._first_position = 0
                captured = []

                def mock_summarize(messages):
                    captured.append(list(messages))
                    mock_llm_chat = MagicMock()
                    mock_llm_chat.prompt_ctl.messages = [
                        {"role": "assistant", "content": "Summarized content"}
                    ]
                    return mock_llm_chat, "Summarized content"

                self.test_instance._summarize_messages_impl = mock_summarize
                with patch.dict(os.environ, {
                    "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": keep,
                    "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0",
                }):
                    with patch.object(
                        self.test_instance,
                        "_get_tail_offset_to_keep_in_summary",
                        return_value=tail_offset,
                    ):
                        with patch("topsailai.workspace.context.agent2llm.logger"):
                            with patch("topsailai.workspace.context.agent2llm.print_info"):
                                self.test_instance.summarize_messages_for_processing(
                                    head_offset_to_keep=head_offset,
                                    force=True,
                                )

                self.assertEqual(captured, [agent_messages])
                self.assertEqual(self.test_instance._ai_agent.messages, expected_messages)

    def test_duplicate_count_equal_threshold_returns_false(self):
        """Test count equal to threshold returns False (strictly greater)."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.runtime.token_stat.current_tokens = 0
        self.test_instance._ai_agent.runtime.tool_stat.get_consecutive_duplicate_count.return_value = 3
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_DUP_TOOL_CALL_SUMMARIZE_THRESHOLD": "3",
        }):
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertFalse(result)

    def test_duplicate_count_above_threshold_returns_true(self):
        """Test count above threshold reads the runtime ToolStat directly."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.runtime.token_stat.current_tokens = 0
        self.test_instance._ai_agent.runtime.tool_stat.get_consecutive_duplicate_count.return_value = 4
        self.test_instance._ai_agent.llm_model.tool_stat.get_consecutive_duplicate_count.return_value = 0
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_DUP_TOOL_CALL_SUMMARIZE_THRESHOLD": "3",
        }):
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertTrue(result)

    def test_duplicate_count_missing_tool_stat_returns_false(self):
        """Test missing tool_stat falls back to 0 and returns False."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.runtime.token_stat.current_tokens = 0
        self.test_instance._ai_agent.runtime.tool_stat = None
        self.test_instance._ai_agent.llm_model.tool_stat = None
        self.test_instance._ai_agent._tool_stat = None
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_DUP_TOOL_CALL_SUMMARIZE_THRESHOLD": "3",
        }):
            result = self.test_instance.is_need_summarize_for_processing()
            self.assertFalse(result)

    def test_duplicate_count_default_threshold(self):
        """Test default threshold 3 triggers at count 4."""
        self.test_instance._get_quantity_threshold = MagicMock(return_value=0)
        self.test_instance._ai_agent.runtime.token_stat.current_tokens = 0
        self.test_instance._ai_agent.runtime.tool_stat.get_consecutive_duplicate_count.return_value = 4
        result = self.test_instance.is_need_summarize_for_processing()
        self.assertTrue(result)




class TestDynamicContextGuardExpansion(TestContextRuntimeAgent2LLM):
    """Additional force, partition, and compatibility guard coverage."""

    @staticmethod
    def _guard_messages():
        """Return one preserved task, one compressible reply, and a last user message."""
        return [
            {"role": "user", "content": {"step_name": "task", "raw_text": "task"}},
            {"role": "assistant", "content": "compressible"},
            {"role": "user", "content": "last user"},
        ]

    def _can_summarize(self, messages, force=False):
        """Invoke the Agent2LLM guard with deterministic offsets."""
        return self.test_instance._can_summarize_agent2llm_messages(
            messages,
            head_offset_to_keep=0,
            tail_offset_to_keep=0,
            need_session_messages=False,
            force=force,
        )

    def test_force_bypasses_preserved_budget_soft_guard_as_explicit_pair(self):
        """Only force may bypass a preserved budget above the legacy threshold."""
        messages = self._guard_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "100",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "10",
        }), patch.object(
            self.test_instance, "_get_current_tokens", side_effect=[200, 95, 200, 95]
        ), patch.object(
            self.test_instance,
            "_check_dynamic_summary_feasibility",
            return_value=(True, "", 200, 1000),
        ):
            ordinary, _ = self._can_summarize(messages, force=False)
            forced, _ = self._can_summarize(messages, force=True)

        self.assertFalse(ordinary)
        self.assertTrue(forced)

    def test_force_bypasses_not_smaller_soft_guard_as_explicit_pair(self):
        """Force bypasses only the estimated-summary-not-smaller decision."""
        messages = self._guard_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "1000",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "100",
        }), patch.object(
            self.test_instance, "_get_current_tokens", side_effect=[150, 50, 150, 50]
        ), patch.object(
            self.test_instance,
            "_check_dynamic_summary_feasibility",
            return_value=(True, "", 150, 1000),
        ):
            ordinary, _ = self._can_summarize(messages, force=False)
            forced, _ = self._can_summarize(messages, force=True)

        self.assertFalse(ordinary)
        self.assertTrue(forced)

    def test_force_rejects_unavailable_summary_input_tokens(self):
        """Force cannot bypass unavailable dynamic summary token accounting."""
        messages = self._guard_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.object(
            self.test_instance, "_get_current_tokens", side_effect=[100, 10]
        ), patch.object(
            self.test_instance,
            "_check_dynamic_summary_feasibility",
            return_value=(False, "summary_input_tokens_unavailable", None, 800),
        ):
            allowed, current_tokens = self._can_summarize(messages, force=True)

        self.assertFalse(allowed)
        self.assertEqual(current_tokens, 100)

    def test_disabled_threshold_does_not_bypass_no_compressible_hard_guard(self):
        """A disabled legacy threshold still rejects a fully preserved context."""
        messages = self._guard_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "0",
        }), patch.object(
            self.test_instance,
            "_build_agent2llm_summary_partitions",
            return_value=(list(messages), []),
        ), patch.object(
            self.test_instance, "_get_current_tokens", side_effect=[100, 100, 100, 100]
        ), patch.object(
            self.test_instance,
            "_check_dynamic_summary_feasibility",
            return_value=(True, "", 100, 800),
        ):
            ordinary, _ = self._can_summarize(messages, force=False)
            forced, _ = self._can_summarize(messages, force=True)

        self.assertFalse(ordinary)
        self.assertFalse(forced)

    def test_partitions_remain_valid_when_work_memory_boundary_is_missing(self):
        """A missing work-memory position does not corrupt direct partition building."""
        messages = self._guard_messages()
        self.test_instance._first_position = None
        self.test_instance._messages = []

        preserved, compressible = self.test_instance._build_agent2llm_summary_partitions(
            messages, 0, 0, False
        )

        self.assertEqual(preserved, [messages[0]])
        self.assertEqual(compressible, messages[1:])

    def test_partitions_include_session_messages_only_when_requested(self):
        """Non-final session messages enter the preserved partition only when enabled."""
        messages = self._guard_messages()
        earlier_session_message = {"role": "assistant", "content": "session earlier"}
        last_session_message = {"role": "user", "content": "session last"}
        self.test_instance._messages = [earlier_session_message, last_session_message]

        without_session, _ = self.test_instance._build_agent2llm_summary_partitions(
            messages, 0, 0, False
        )
        with_session, _ = self.test_instance._build_agent2llm_summary_partitions(
            messages, 0, 0, True
        )

        self.assertNotIn(earlier_session_message, without_session)
        self.assertIn(last_session_message, without_session)
        self.assertIn(earlier_session_message, with_session)
        self.assertIn(last_session_message, with_session)

    def test_zero_tail_partition_tracks_last_user_presence(self):
        """With no tail offset, only a real session user message is added separately."""
        messages = self._guard_messages()
        self.test_instance._messages = []
        without_last_user, _ = self.test_instance._build_agent2llm_summary_partitions(
            messages, 0, 0, False
        )
        self.test_instance._messages = [messages[-1]]
        with_last_user, _ = self.test_instance._build_agent2llm_summary_partitions(
            messages, 0, 0, False
        )

        self.assertEqual(without_last_user, [messages[0]])
        self.assertEqual(with_last_user, [messages[0], messages[-1]])

    def test_leading_system_and_tool_pair_are_preserved_with_task_prefix(self):
        """The complete structural prefix through the first task stays preserved."""
        messages = [
            {"role": "system", "content": "system"},
            {"role": "assistant", "content": "call", "tool_calls": [{"id": "c1"}]},
            {"role": "tool", "content": "result", "tool_call_id": "c1"},
            {"role": "user", "content": {"step_name": "task", "raw_text": "task"}},
            {"role": "assistant", "content": "compressible"},
        ]
        self.test_instance._messages = []

        preserved, compressible = self.test_instance._build_agent2llm_summary_partitions(
            messages, 0, 0, False
        )

        self.assertEqual(preserved, messages[:4])
        self.assertEqual(compressible, messages[4:])

    def test_unconfigured_dynamic_guard_preserves_legacy_soft_decision(self):
        """Without dynamic limits, the legacy threshold still controls feasibility."""
        messages = self._guard_messages()
        self.test_instance._ai_agent.messages = list(messages)
        with patch.dict(os.environ, {
            "TOPSAILAI_MODEL_MAX_CONTEXT_MAP": "",
            "TOPSAILAI_MODEL_MAX_CONTEXT_DEFAULT": "0",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "100",
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE": "10",
        }), patch.object(
            self.test_instance, "_get_current_tokens", side_effect=[200, 95]
        ), patch.object(
            self.test_instance,
            "_check_dynamic_summary_feasibility",
            return_value=(True, "", None, None),
        ):
            allowed, _ = self._can_summarize(messages)

        self.assertFalse(allowed)

    def test_force_with_session_retention_disabled_proceeds_when_feasible(self):
        """A feasible forced summary proceeds while session retention is disabled."""
        messages = self._guard_messages()
        self.test_instance._ai_agent.messages = list(messages)
        self.test_instance._messages = [{"role": "user", "content": "session only"}]
        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }), patch.object(
            self.test_instance,
            "_check_dynamic_summary_feasibility",
            return_value=(True, "", 100, 800),
        ), patch.object(
            self.test_instance,
            "_summarize_messages",
            wraps=self.test_instance._summarize_messages,
        ) as mock_summary:
            result = self.test_instance.summarize_messages_for_processing(
                messages=messages,
                head_offset_to_keep=0,
                force=True,
            )

        self.assertEqual(result, "Summarized content")
        mock_summary.assert_called_once()

    def test_disabled_task_retention_preserves_system_prefix_and_observations(self):
        """System prompts and opening observations survive without the task anchor."""
        system_messages = [
            {"role": "system", "content": "system one"},
            {"role": "system", "content": "system two"},
        ]
        observation = {
            "role": "user",
            "content": {"step_name": "observation", "raw_text": "context"},
        }
        task = {
            "role": "user",
            "content": {"step_name": "task", "raw_text": "task"},
        }
        self.test_instance._ai_agent.messages = system_messages + [
            observation,
            task,
            {"role": "assistant", "content": "compressible"},
        ]
        self.test_instance._first_position = len(system_messages)

        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_FIRST_TASK_MESSAGE": "0",
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
        }):
            result = self.test_instance.summarize_messages_for_processing(
                head_offset_to_keep=0,
                force=True,
            )

        self.assertEqual(result, "Summarized content")
        self.assertEqual(
            self.test_instance._ai_agent.messages[:3],
            system_messages + [observation],
        )
        self.assertNotIn(task, self.test_instance._ai_agent.messages)

    def test_disabled_task_retention_keeps_task_via_session_retention(self):
        """Session retention remains independent from intrinsic task retention."""
        observation = {
            "role": "user",
            "content": {"step_name": "observation", "raw_text": "context"},
        }
        task = {
            "role": "user",
            "content": {"step_name": "task", "raw_text": "task"},
        }
        self.test_instance._messages = [task]
        self.test_instance._ai_agent.messages = [
            observation,
            task,
            {"role": "assistant", "content": "compressible"},
        ]

        with patch.dict(os.environ, {
            "TOPSAILAI_CTX_SUMMARY_KEEP_FIRST_TASK_MESSAGE": "0",
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "1",
        }):
            result = self.test_instance.summarize_messages_for_processing(
                head_offset_to_keep=0,
                force=True,
            )

        self.assertEqual(result, "Summarized content")
        self.assertIn(task, self.test_instance._ai_agent.messages)


class TestSummarizeTailWindowPairAtomic(TestContextRuntimeAgent2LLM):
    """Tail windows must stay tool-call pair atomic after summarization.

    Regression coverage for the sticky provider error
    ``No tool call found for function call output with call_id ...``: the
    count-based tail window used to start on a tool observation whose owning
    assistant message had been summarized away.
    """

    @staticmethod
    def _assistant_with_call(call_id: str, content: str) -> dict:
        return {
            "role": "assistant",
            "content": content,
            "tool_calls": [{
                "id": call_id,
                "type": "function",
                "function": {"name": "some_tool", "arguments": "{}"},
            }],
        }

    @staticmethod
    def _tool_message(call_id: str, content: str) -> dict:
        return {"role": "tool", "content": content, "tool_call_id": call_id}

    @staticmethod
    def _orphan_tool_messages(messages: list) -> list:
        """Return tool messages whose call id has no preceding assistant owner."""
        from topsailai.utils import message_tool

        declared = set()
        orphans = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            if msg.get("role") == "assistant":
                declared.update(message_tool.extract_tool_call_ids(msg))
            elif msg.get("role") == "tool":
                call_id = msg.get("tool_call_id")
                if call_id and call_id not in declared:
                    orphans.append(call_id)
        return orphans

    def _pair_fixture(self) -> list:
        """Incident shape: owner at -5 and its tool observation at -4."""
        return [
            {"role": "user", "content": {"step_name": "task", "raw_text": "Task pair"}},
            {"role": "user", "content": "mid1"},
            {"role": "assistant", "content": "mid2"},
            {"role": "user", "content": "mid3"},
            self._assistant_with_call("call_owner", "owner of the split pair"),
            self._tool_message("call_owner", "tool result of the split pair"),
            {"role": "user", "content": "mid6"},
            self._assistant_with_call("call_two", "second call"),
            self._tool_message("call_two", "second tool result"),
        ]

    def test_summarize_tail_window_expanded_to_keep_tool_call_owner(self):
        """A tail window starting on a tool result must pull in its owner."""
        messages = self._pair_fixture()
        self.test_instance._ai_agent.messages = messages
        self.test_instance._messages = [{"role": "user", "content": "human last"}]

        mock_llm_chat = MagicMock()
        mock_llm_chat.prompt_ctl.messages = [
            {"role": "assistant", "content": "Summary pair"}
        ]

        with patch.dict(os.environ, {"TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0"}):
            with patch.object(
                self.test_instance, "_summarize_messages",
                return_value=(mock_llm_chat, "Summary pair"),
            ):
                with patch.object(
                    self.test_instance, "_get_head_offset_to_keep_in_summary", return_value=0
                ):
                    with patch.object(
                        self.test_instance, "_get_tail_offset_to_keep_in_summary", return_value=4
                    ):
                        result = self.test_instance.summarize_messages_for_processing()

        self.assertEqual(result, "Summary pair")
        final_messages = self.test_instance._ai_agent.messages
        final_contents = [m.get("content") for m in final_messages if isinstance(m, dict)]

        # The owning assistant message survived instead of being summarized away.
        self.assertIn("owner of the split pair", final_contents)
        self.assertIn("tool result of the split pair", final_contents)
        # Middle messages are still summarized away, so the window stayed bounded.
        self.assertNotIn("mid1", final_contents)
        self.assertNotIn("mid2", final_contents)
        self.assertNotIn("mid3", final_contents)
        self.assertIn({"step_name": "task", "raw_text": "Task pair"}, final_contents)
        self.assertIn("Summary pair", final_contents)
        # Core invariant: no orphan tool message reaches the provider payload.
        self.assertEqual(self._orphan_tool_messages(final_messages), [])

    def test_summarize_then_request_builder_sends_no_orphan(self):
        """Real summary reconstruction and request formatting preserve pairing."""
        from topsailai.ai_base.llm_control.base_class import LLMModelBase

        class _RequestModel(LLMModelBase):
            """Minimal concrete model exposing the real request builder."""

            def get_model_name(self, default=""):
                return "test-model"

            def get_llm_model(self, api_key=None, api_base=None):
                return MagicMock()

            def get_response_message(self, response):
                return MagicMock()

            def chat(self, *args, **kwargs):
                return None

        messages = self._pair_fixture()
        self.test_instance._ai_agent.messages = messages
        self.test_instance._messages = [{"role": "user", "content": "human last"}]
        mock_llm_chat = MagicMock()
        mock_llm_chat.prompt_ctl.messages = [
            {"role": "assistant", "content": "Summary pair"}
        ]

        with patch.dict(os.environ, {
            "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0",
            "TOPSAILAI_USE_TOOL_CALLS": "1",
        }):
            with patch.object(
                self.test_instance,
                "_summarize_messages",
                return_value=(mock_llm_chat, "Summary pair"),
            ), patch.object(
                self.test_instance,
                "_get_head_offset_to_keep_in_summary",
                return_value=0,
            ), patch.object(
                self.test_instance,
                "_get_tail_offset_to_keep_in_summary",
                return_value=4,
            ):
                self.test_instance.summarize_messages_for_processing()
            wire_messages = _RequestModel().build_parameters_for_chat(
                self.test_instance._ai_agent.messages
            )["messages"]

        self.assertEqual(self._orphan_tool_messages(wire_messages), [])
        contents = [m.get("content") for m in wire_messages]
        self.assertIn("owner of the split pair", contents)
        self.assertIn("tool result of the split pair", contents)

    def test_summarize_tail_window_expansion_is_bounded(self):
        """An expansion that would preserve everything skips summarization."""
        messages = self._pair_fixture()
        self.test_instance._ai_agent.messages = messages
        self.test_instance._messages = [{"role": "user", "content": "human last"}]
        original_messages = list(messages)

        with patch.dict(os.environ, {"TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0"}):
            with patch.object(self.test_instance, "_summarize_messages") as mock_summarize:
                with patch.object(
                    self.test_instance, "_get_head_offset_to_keep_in_summary", return_value=0
                ):
                    with patch.object(
                        self.test_instance, "_get_tail_offset_to_keep_in_summary", return_value=8
                    ):
                        result = self.test_instance.summarize_messages_for_processing(force=True)

        self.assertIsNone(result)
        mock_summarize.assert_not_called()
        self.assertEqual(self.test_instance._ai_agent.messages, original_messages)

    def test_summarize_tail_window_not_expanded_below_head_region(self):
        """An owner outside the allowed window region must not drag it down."""
        messages = [
            {"role": "user", "content": "start"},
            self._assistant_with_call("call_bound", "owner inside head region"),
            {"role": "user", "content": {"step_name": "task", "raw_text": "Task bound"}},
            {"role": "user", "content": "mid"},
            self._tool_message("call_bound", "tool result of the head owner"),
            {"role": "user", "content": "tail last"},
        ]
        self.test_instance._ai_agent.messages = messages
        self.test_instance._messages = [{"role": "user", "content": "human last"}]

        mock_llm_chat = MagicMock()
        mock_llm_chat.prompt_ctl.messages = [
            {"role": "assistant", "content": "Summary bound"}
        ]

        with patch.dict(os.environ, {"TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES": "0"}):
            with patch.object(
                self.test_instance, "_summarize_messages",
                return_value=(mock_llm_chat, "Summary bound"),
            ):
                with patch.object(
                    self.test_instance, "_get_head_offset_to_keep_in_summary", return_value=0
                ):
                    with patch.object(
                        self.test_instance, "_get_tail_offset_to_keep_in_summary", return_value=2
                    ):
                        result = self.test_instance.summarize_messages_for_processing()

        self.assertEqual(result, "Summary bound")
        final_contents = [
            m.get("content") for m in self.test_instance._ai_agent.messages if isinstance(m, dict)
        ]
        # The owner is preserved through the intrinsic head region, so the tail
        # window stays at its count-based start and the middle is compressed.
        self.assertIn("owner inside head region", final_contents)
        self.assertIn("tool result of the head owner", final_contents)
        self.assertNotIn("mid", final_contents)

    def test_summary_partitions_agree_with_rebuilt_tail_window(self):
        """Feasibility partitions must preserve the same tail window as rebuild."""
        messages = self._pair_fixture()
        preserved, compressible = (
            self.test_instance._build_agent2llm_summary_partitions(
                messages,
                head_offset_to_keep=0,
                tail_offset_to_keep=4,
                need_session_messages=False,
            )
        )
        preserved_contents = [m.get("content") for m in preserved]
        compressible_contents = [m.get("content") for m in compressible]

        # The owner is preserved together with its tool observation.
        self.assertIn("owner of the split pair", preserved_contents)
        self.assertIn("tool result of the split pair", preserved_contents)
        self.assertIn("second tool result", preserved_contents)
        # The summarized middle stays identical to the rebuild expectation.
        self.assertIn("mid1", compressible_contents)
        self.assertIn("mid2", compressible_contents)
        self.assertIn("mid3", compressible_contents)
        self.assertEqual(self._orphan_tool_messages(preserved), [])


class TestDelAgentMessagesPairAware(TestContextRuntimeAgent2LLM):
    """Test suite for tool-call pairing during index-based pruning."""

    @staticmethod
    def _assistant(tool_call_ids):
        """Build an assistant message declaring the given tool call ids."""
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": tool_call_id, "function": {"name": "fn"}}
                for tool_call_id in tool_call_ids
            ],
        }

    @staticmethod
    def _tool(tool_call_id):
        """Build a tool observation for the given call id."""
        return {
            "role": "tool",
            "content": f"result-{tool_call_id}",
            "tool_call_id": tool_call_id,
        }

    @staticmethod
    def _orphans(messages):
        """Return tool_call_ids without a preceding assistant declaration."""
        declared = set()
        orphans = []
        for msg in messages:
            if msg.get("role") == "assistant":
                for tool_call in msg.get("tool_calls") or []:
                    declared.add(tool_call["id"])
            elif msg.get("role") == "tool":
                if msg.get("tool_call_id") not in declared:
                    orphans.append(msg.get("tool_call_id"))
        return orphans

    def test_delete_assistant_removes_its_tool_replies(self):
        """Pruning the owning assistant must prune its observations too."""
        self.test_instance._first_position = 0
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "task"},
            self._assistant(["call_A"]),
            self._tool("call_A"),
            {"role": "user", "content": "next"},
        ]

        result = self.test_instance.del_agent_messages([1])

        self.assertEqual(result, [1, 2])
        remaining = self.test_instance._ai_agent.messages
        self.assertEqual([m["role"] for m in remaining], ["user", "user"])
        self.assertEqual(self._orphans(remaining), [])

    def test_delete_tool_removes_owner_and_siblings(self):
        """Pruning one observation must prune the whole call group."""
        self.test_instance._first_position = 0
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "task"},
            self._assistant(["call_A", "call_B"]),
            self._tool("call_A"),
            self._tool("call_B"),
            {"role": "user", "content": "next"},
        ]

        result = self.test_instance.del_agent_messages([3])

        self.assertEqual(result, [1, 2, 3])
        remaining = self.test_instance._ai_agent.messages
        self.assertEqual([m["role"] for m in remaining], ["user", "user"])
        self.assertEqual(self._orphans(remaining), [])

    def test_delete_plain_message_does_not_over_delete(self):
        """A message without tool pairing deletes exactly itself."""
        self.test_instance._first_position = 0
        self.test_instance._ai_agent.messages = [
            {"role": "user", "content": "task"},
            {"role": "assistant", "content": "answer", "tool_calls": None},
            {"role": "user", "content": "next"},
        ]

        result = self.test_instance.del_agent_messages([1])

        self.assertEqual(result, [1])
        remaining = self.test_instance._ai_agent.messages
        self.assertEqual([m["content"] for m in remaining], ["task", "next"])

    def test_mixed_indexes_are_deduplicated_and_ordered(self):
        """Several selections delete one deduplicated set in ascending order."""
        self.test_instance._first_position = 0
        self.test_instance._ai_agent.messages = [
            self._assistant(["call_A"]),
            self._tool("call_A"),
            {"role": "user", "content": "middle"},
            self._assistant(["call_B"]),
            self._tool("call_B"),
        ]

        result = self.test_instance.del_agent_messages([4, 0, 2, 0])

        self.assertEqual(result, [0, 1, 2, 3, 4])
        self.assertEqual(self.test_instance._ai_agent.messages, [])

    def test_out_of_range_indexes_do_not_crash(self):
        """Invalid indexes keep their previous no-effect behaviour."""
        self.test_instance._first_position = 0
        self.test_instance._ai_agent.messages = [
            self._assistant(["call_A"]),
            self._tool("call_A"),
        ]

        result = self.test_instance.del_agent_messages([99, -1])

        self.assertEqual(result, [])
        self.assertEqual(len(self.test_instance._ai_agent.messages), 2)

    def test_to_del_last_does_not_pop_an_expanded_group_twice(self):
        """The trailing guard must respect the expanded delete set."""
        self.test_instance._first_position = 0
        self.test_instance._ai_agent.messages = [
            self._assistant(["call_A"]),
            self._tool("call_A"),
        ]

        result = self.test_instance.del_agent_messages([0], to_del_last=True)

        self.assertEqual(result, [0, 1])
        self.assertEqual(self.test_instance._ai_agent.messages, [])

    def test_pairing_resolved_relative_to_work_memory(self):
        """Indexes are relative to the non-system region, pairing too."""
        self.test_instance._first_position = 1
        self.test_instance._ai_agent.messages = [
            {"role": "system", "content": "prompt"},
            self._assistant(["call_A"]),
            self._tool("call_A"),
            {"role": "user", "content": "next"},
        ]

        result = self.test_instance.del_agent_messages([0])

        self.assertEqual(result, [0, 1])
        remaining = self.test_instance._ai_agent.messages
        self.assertEqual([m["role"] for m in remaining], ["system", "user"])
        self.assertEqual(self._orphans(remaining), [])


if __name__ == '__main__':
    unittest.main()
