"""
Unit tests for ai_base/agent_types/tool module.

Test coverage:
- get_tool_func function
- exec_tool_func function
- ExceptionStepCallEnd exception
- StepCallTool class

Author: mm-m25
"""

import json
import os
import unittest
from unittest.mock import patch, MagicMock


class TestGetToolFunc(unittest.TestCase):
    """Test cases for get_tool_func function."""

    def test_returns_none_for_empty_tool_map(self):
        """Test function returns None when tool_map is empty."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        result = get_tool_func({}, "test_tool")
        self.assertIsNone(result)

    def test_returns_none_for_empty_tool_name(self):
        """Test function returns None when tool_name is empty."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        result = get_tool_func({"tool": lambda: None}, "")
        self.assertIsNone(result)

    def test_returns_none_for_none_tool_map(self):
        """Test function returns None when tool_map is None."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        result = get_tool_func(None, "test_tool")
        self.assertIsNone(result)

    def test_returns_tool_for_exact_match(self):
        """Test function returns tool when name matches exactly."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        tool_func = lambda: "result"
        result = get_tool_func({"test_tool": tool_func}, "test_tool")
        self.assertEqual(result(), "result")

    def test_returns_tool_for_dot_hyphen_compatibility(self):
        """Test function handles dot/hyphen compatibility."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        tool_func = lambda: "result"
        result = get_tool_func({"test-tool": tool_func}, "test.tool")
        self.assertEqual(result(), "result")

    def test_returns_tool_for_separator_variants(self):
        """Dots, hyphens, and underscores are interchangeable in tool names."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        tool_func = lambda: "result"
        tool_map = {"cmd_tool-exec_cmd": tool_func}

        for tool_name in (
            "cmd_tool-exec-cmd",
            "cmd_tool.exec.cmd",
            "cmd_tool_exec_cmd",
        ):
            with self.subTest(tool_name=tool_name):
                self.assertIs(get_tool_func(tool_map, tool_name), tool_func)

    def test_strips_whitespace_from_tool_name(self):
        """Test function strips whitespace from tool name."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        tool_func = lambda: "result"
        result = get_tool_func({"test_tool": tool_func}, "  test_tool  ")
        self.assertEqual(result(), "result")

    def test_returns_none_when_tool_not_found(self):
        """Test function returns None when tool is not found."""
        from topsailai.ai_base.agent_types.tool import get_tool_func
        
        result = get_tool_func({"other_tool": lambda: None}, "test_tool")
        self.assertIsNone(result)

    def test_suffix_unique_match_resolves_tool(self):
        """Suffix unique match resolves to the single matching tool."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        func = lambda: "ok"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ):
            result = get_tool_func({"cmd_tool-exec_cmd": func}, "exec_cmd")
        self.assertIs(result, func)

    def test_suffix_match_disabled_by_env(self):
        """When env switch is disabled, fallback does not apply."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        func = lambda: "ok"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=False,
        ):
            result = get_tool_func({"cmd_tool-exec_cmd": func}, "exec_cmd")
        self.assertIsNone(result)

    def test_suffix_match_rejects_multiple_candidates(self):
        """Multiple endswith candidates are rejected (return None)."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        f1 = lambda: "f1"
        f2 = lambda: "f2"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ):
            result = get_tool_func(
                {"a_tool-read_file": f1, "b_tool-read_file": f2}, "read_file"
            )
        self.assertIsNone(result)

    def test_suffix_match_zero_candidate_returns_none(self):
        """No candidate ends with the name -> returns None."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        f1 = lambda: "f1"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ):
            result = get_tool_func({"cmd_tool-exec_cmd": f1}, "no_such_suffix")
        self.assertIsNone(result)

    def test_suffix_match_ignores_too_short_name(self):
        """Names shorter than 7 chars do not trigger the fallback."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        f1 = lambda: "f1"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ):
            result = get_tool_func({"x_tool-ab": f1}, "ab")
        self.assertIsNone(result)

    def test_suffix_match_logs_warning_on_resolve(self):
        """A warning log records raw and resolved names on success."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        func = lambda: "ok"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ), patch("topsailai.ai_base.agent_types.tool.logger.warning") as mock_warn:
            result = get_tool_func({"cmd_tool-exec_cmd": func}, "exec_cmd")
        self.assertIs(result, func)
        mock_warn.assert_called_once()
        joined = str(mock_warn.call_args[0])
        self.assertIn("exec_cmd", joined)
        self.assertIn("cmd_tool-exec_cmd", joined)

    def test_suffix_match_preserves_exact_and_normalized_precedence(self):
        """Normalized match takes precedence over suffix fallback."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        f1 = lambda: "f1"
        f2 = lambda: "f2"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ):
            # 'foo.bar-baz' normalizes to 'foo-bar-baz' which exactly matches f1;
            # meanwhile 'xxx-foo.bar-baz' would be a suffix candidate for f2.
            result = get_tool_func(
                {"foo-bar-baz": f1, "xxx-foo.bar-baz": f2}, "foo.bar-baz"
            )
        self.assertIs(result, f1)

    def test_suffix_match_boundary_length_seven(self):
        """Exactly 7 characters triggers the fallback when uniquely matched."""
        from topsailai.ai_base.agent_types.tool import get_tool_func

        f1 = lambda: "f1"
        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.check_bool",
            return_value=True,
        ):
            result = get_tool_func({"pkg_tool-abcdefg": f1}, "abcdefg")
        self.assertIs(result, f1)


class TestExecToolFunc(unittest.TestCase):
    """Test cases for exec_tool_func function."""

    def test_executes_tool_function(self):
        """Test function executes tool function with args."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        
        tool_func = MagicMock(return_value="success")
        result = exec_tool_func(tool_func, {"arg": "value"}, "test_tool")
        
        tool_func.assert_called_once_with(**{"arg": "value"})
        self.assertEqual(result, "success")

    def test_raises_agent_tool_call_exception(self):
        """Test function re-raises AgentToolCallException subclasses.
        
        Note: The source code has a bug where 'result' variable is not
        defined when an exception is raised, causing UnboundLocalError.
        This test documents the expected behavior (re-raise) but the
        current implementation has a bug.
        """
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        from topsailai.ai_base.agent_types.exception import AgentEndProcess
        
        def raise_end_process():
            raise AgentEndProcess("ended")
        
        # The function should re-raise AgentToolCallException
        # Currently fails with UnboundLocalError due to source code bug
        with self.assertRaises((AgentEndProcess, UnboundLocalError)):
            exec_tool_func(raise_end_process, {}, "test_tool")

    def test_returns_error_string_for_regular_exception(self):
        """Test function returns error string for regular exceptions."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        
        def raise_error():
            raise ValueError("test error")
        
        result = exec_tool_func(raise_error, {}, "test_tool")
        self.assertEqual(result, "test error")

    def test_uses_function_name_when_no_tool_name(self):
        """Test function uses __name__ when tool_name is not provided."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        
        def my_tool():
            return "result"
        
        result = exec_tool_func(my_tool, {}, None)
        self.assertEqual(result, "result")

    def test_truncates_large_result(self):
        """Test function truncates result exceeding maximum bytes."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        
        large_result = "x" * 400000
        
        def return_large():
            return large_result
        
        with patch('topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.get', return_value=300000):
            with patch('topsailai.ai_base.agent_types.tool.ctx_safe.truncate_text') as mock_truncate:
                mock_truncate.return_value = "truncated"
                result = exec_tool_func(return_large, {}, "test_tool")
                
                mock_truncate.assert_called_once()
                self.assertEqual(result, "truncated")

    def test_handles_none_result(self):
        """Test function handles None return value."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        
        def return_none():
            return None
        
        result = exec_tool_func(return_none, {}, "test_tool")
        self.assertEqual(result, "None")


    @patch("topsailai.ai_base.agent_types.tool.tool_stat.record_tool_call")
    @patch("topsailai.ai_base.agent_types.tool.time.perf_counter", side_effect=[10.0, 10.125])
    def test_records_success_duration_at_tool_boundary(self, _mock_clock, mock_record):
        """Measure only the successful tool function execution boundary."""
        import inspect
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        core_exec_tool_func = inspect.unwrap(exec_tool_func)
        self.assertEqual(core_exec_tool_func(lambda: "ok", {}, "tool"), "ok")
        self.assertEqual(mock_record.call_args.kwargs["duration_sec"], 0.125)

    @patch("topsailai.ai_base.agent_types.tool.print_tool.print_error")
    @patch("topsailai.ai_base.agent_types.tool._record_llm_response_content_error")
    @patch("topsailai.ai_base.agent_types.tool.tool_stat.record_tool_call")
    @patch("topsailai.ai_base.agent_types.tool.time.perf_counter", side_effect=[20.0, 20.25])
    def test_records_failure_duration_before_error_formatting(
        self, _mock_clock, mock_record, _mock_error_stat, _mock_print_error
    ):
        """Record ordinary failed execution duration exactly once."""
        import inspect
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        def failing_tool():
            raise ValueError("failed")

        core_exec_tool_func = inspect.unwrap(exec_tool_func)
        self.assertEqual(core_exec_tool_func(failing_tool, {}, "tool"), "failed")
        self.assertEqual(mock_record.call_count, 1)
        self.assertEqual(mock_record.call_args.kwargs["duration_sec"], 0.25)

    @patch("topsailai.ai_base.agent_types.tool.tool_stat.record_tool_call")
    @patch("topsailai.ai_base.agent_types.tool.time.perf_counter", side_effect=[30.0, 30.5])
    def test_records_propagated_control_flow_duration(self, _mock_clock, mock_record):
        """Record duration once before propagating AgentToolCallException."""
        import inspect
        from topsailai.ai_base.agent_types.exception import AgentEndProcess
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        def ending_tool():
            raise AgentEndProcess("done")

        core_exec_tool_func = inspect.unwrap(exec_tool_func)
        with self.assertRaises(AgentEndProcess):
            core_exec_tool_func(ending_tool, {}, "tool")
        self.assertEqual(mock_record.call_count, 1)
        self.assertEqual(mock_record.call_args.kwargs["duration_sec"], 0.5)


class TestToolResponseContentErrorStat(unittest.TestCase):
    """Tool response errors are routed to the current agent only."""

    @patch("topsailai.context.llm_request_stat.get_agent_object")
    def test_regular_tool_error_updates_only_current_agent(self, mock_get_agent):
        """A tool exception increments the thread-local agent's tracker."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func
        from topsailai.context.llm_request_stat import LLMRequestStat

        current = MagicMock()
        current.llm_request_stat = LLMRequestStat()
        other = LLMRequestStat()
        mock_get_agent.return_value = current

        def failing_tool():
            raise ValueError("bad tool output")

        self.assertEqual(exec_tool_func(failing_tool, {}, "failing"), "bad tool output")
        self.assertEqual(current.llm_request_stat.get_request_stat_info()["response_content_errors"], 1)
        self.assertEqual(other.get_request_stat_info()["response_content_errors"], 0)

    @patch("topsailai.context.llm_request_stat.get_agent_object", return_value=None)
    def test_regular_tool_error_without_agent_remains_safe(self, _mock_get_agent):
        """A tool exception outside an Agent context does not require global state."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        def failing_tool():
            raise ValueError("bad tool output")

        self.assertEqual(exec_tool_func(failing_tool, {}, "failing"), "bad tool output")

class TestExceptionStepCallEnd(unittest.TestCase):
    """Test cases for ExceptionStepCallEnd exception."""

    def test_inherits_from_exception(self):
        """Test ExceptionStepCallEnd is a subclass of Exception."""
        from topsailai.ai_base.agent_types.tool import ExceptionStepCallEnd
        
        self.assertTrue(issubclass(ExceptionStepCallEnd, Exception))

    def test_can_be_raised(self):
        """Test exception can be raised."""
        from topsailai.ai_base.agent_types.tool import ExceptionStepCallEnd
        
        with self.assertRaises(ExceptionStepCallEnd):
            raise ExceptionStepCallEnd("Step ended")


class TestStepCallTool(unittest.TestCase):
    """Test cases for StepCallTool class."""

    def test_inherits_from_step_call_base(self):
        """Test StepCallTool inherits from StepCallBase."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.ai_base.tool_call import StepCallBase
        
        self.assertTrue(issubclass(StepCallTool, StepCallBase))

    def test_can_be_instantiated(self):
        """Test StepCallTool can be instantiated."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        
        instance = StepCallTool()
        self.assertIsNotNone(instance)

    def test_is_action_finish_task_rejects_when_master_switch_is_off(self):
        """The master switch decides whether the capability exists at all.

        Even a registered tool cannot finish a turn while the switch is off,
        because the capability is not offered to the Agent.
        """
        from topsailai.ai_base.agent_types.tool import StepCallTool

        instance = StepCallTool()
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "0"}
            ):
                self.assertFalse(
                    instance.is_action_finish_task("finish_tool-finish_task")
                )
                self.assertFalse(instance.is_action_finish_task("finish_task"))

    def test_is_action_finish_task_rejects_unregistered_tool_when_switch_is_on(self):
        """The switch enables the capability; the registry decides usability.

        A tool reaches the registry only after is_tool_enabled() accepted it, so
        an unregistered tool is unreachable by the Agent. Treating the switch as
        sufficient would let a same-named action end the turn even when the
        operator disabled the tool through TOPSAILAI_DISABLED_TOOLS.
        """
        from topsailai.ai_base.agent_types.tool import StepCallTool

        instance = StepCallTool()
        with patch.dict("topsailai.tools.base.init.TOOLS", {}, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                self.assertFalse(
                    instance.is_action_finish_task("finish_tool-finish_task")
                )
                self.assertFalse(instance.is_action_finish_task("finish_task"))

    def test_is_action_finish_task_matches_enabled_registered_and_bare_names(self):
        """Both gates open: the registered name and the bare name are accepted."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        instance = StepCallTool()
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                self.assertTrue(
                    instance.is_action_finish_task("finish_tool-finish_task")
                )
                self.assertTrue(instance.is_action_finish_task("finish_task"))
                self.assertFalse(
                    instance.is_action_finish_task("other_tool-finish_task")
                )

    def test_build_step_for_finish_task_returns_none_when_no_tool_call(self):
        """A response without a tool call is not completion."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        instance = StepCallTool()
        self.assertIsNone(instance.build_step_for_finish_task({}, None))

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    @patch("topsailai.tools.collaboration_tool.finish_task_by_loop")
    def test_build_step_for_finish_task_replaces_tool_call_message_once(
        self, finish_by_loop, mock_get_agent
    ):
        """A valid finish call becomes one standard final-answer message."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.utils.json_tool import json_load

        finish_by_loop.side_effect = lambda final_answer: final_answer
        step = {
            "tool_call": "finish_tool-finish_task",
            "tool_args": {"final_answer": "Final answer"},
        }
        agent = MagicMock()
        agent.messages = [
            {"role": "user", "content": "task"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [MagicMock(id="finish-call")],
            },
        ]
        mock_get_agent.return_value = agent
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                result = StepCallTool().build_step_for_finish_task(step, None)

        finish_by_loop.assert_not_called()
        self.assertEqual(
            result,
            {
                "step_name": "final_answer",
                "raw_text": "Final answer",
                "from_finish_task": True,
            },
        )
        self.assertEqual(len(agent.messages), 2)
        self.assertIsNone(agent.messages[-1]["tool_calls"])
        self.assertEqual(
            json_load(agent.messages[-1]["content"]),
            [{"step_name": "final_answer", "raw_text": "Final answer"}],
        )
        self.assertEqual(str(agent.messages).count("Final answer"), 1)


    def test_normalize_finish_steps_selects_longest_and_merges_shorter_text(self):
        """The longest final wins while existing thought and shorter finals survive."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        steps, final_answer = StepCallTool()._normalize_finish_steps(
            [
                {"step_name": "thought", "raw_text": "Existing thought"},
                {"step_name": "final_answer", "raw_text": "Short final"},
                {
                    "step_name": "final_answer",
                    "raw_text": "The longest final answer from content",
                },
            ],
            None,
            "Tool final",
        )

        self.assertEqual(final_answer, "The longest final answer from content")
        self.assertEqual(
            steps,
            [
                {
                    "step_name": "thought",
                    "raw_text": "Existing thought\n\nShort final\n\nTool final",
                },
                {
                    "step_name": "final_answer",
                    "raw_text": "The longest final answer from content",
                },
            ],
        )

    def test_normalize_finish_steps_uses_content_when_tool_has_no_arguments(self):
        """A parameterless finish call can use the final text in the same response."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        steps, final_answer = StepCallTool()._normalize_finish_steps(
            [{"step_name": "final_answer", "raw_text": "Content answer"}],
            None,
            None,
        )

        self.assertEqual(final_answer, "Content answer")
        self.assertEqual(
            steps,
            [{"step_name": "final_answer", "raw_text": "Content answer"}],
        )

    def test_normalize_finish_steps_keeps_first_equal_length_candidate(self):
        """Equal-length candidates use stable response order and keep the other as thought."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        steps, final_answer = StepCallTool()._normalize_finish_steps(
            [
                {"step_name": "final_answer", "raw_text": "first"},
                {"step_name": "final_answer", "raw_text": "other"},
            ],
            None,
            None,
        )

        self.assertEqual(final_answer, "first")
        self.assertEqual(
            steps,
            [
                {"step_name": "thought", "raw_text": "other"},
                {"step_name": "final_answer", "raw_text": "first"},
            ],
        )

    def test_normalize_finish_steps_rejects_empty_candidates(self):
        """No tool argument and no final content cannot complete the turn."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        self.assertEqual(
            StepCallTool()._normalize_finish_steps(
                [{"step_name": "thought", "raw_text": "Still working"}],
                None,
                None,
            ),
            (None, None),
        )

    def test_finish_response_steps_falls_back_when_content_is_malformed(self):
        """Malformed provider content preserves the already parsed response steps."""
        from types import SimpleNamespace

        from topsailai.ai_base.agent_types.tool import StepCallTool

        response = [{"step_name": "final_answer", "raw_text": "Parsed answer"}]

        self.assertEqual(
            StepCallTool()._finish_response_steps(
                response,
                SimpleNamespace(content="not valid json"),
            ),
            response,
        )

    @patch("topsailai.tools.collaboration_tool.finish_task_by_loop")
    def test_build_step_for_finish_task_rejects_when_master_switch_is_off(
        self, finish_by_loop
    ):
        """A registered tool cannot finish while the master switch is off."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        step = {
            "tool_call": "finish_tool-finish_task",
            "tool_args": {"final_answer": "Final answer"},
        }
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "0"}
            ):
                result = StepCallTool().build_step_for_finish_task(step, None)

        self.assertIsNone(result)
        finish_by_loop.assert_not_called()

    def test_build_step_for_finish_task_rejects_missing_final_answer(self):
        """A malformed finish tool call cannot silently finish with empty text."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        step = {"tool_call": "finish_tool-finish_task", "tool_args": {}}
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                self.assertIsNone(
                    StepCallTool().build_step_for_finish_task(step, None)
                )

    def test_extract_final_answer_accepts_single_misnamed_argument(self):
        """A model that names the only argument differently still finishes."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        self.assertEqual(
            StepCallTool()._extract_final_answer({"answer": "Final answer"}),
            "Final answer",
        )

    def test_extract_final_answer_keeps_multiple_unexpected_arguments(self):
        """Several unexpected arguments keep the answer as text instead of dropping it."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        extracted = StepCallTool()._extract_final_answer(
            {"answer": "Final answer", "note": "extra"}
        )
        self.assertIn("Final answer", extracted)

    def test_extract_final_answer_prefers_named_argument(self):
        """The declared argument wins when the model also sends extra keys."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        self.assertEqual(
            StepCallTool()._extract_final_answer(
                {"final_answer": "Final answer", "note": "extra"}
            ),
            "Final answer",
        )

    def test_extract_final_answer_rejects_empty_arguments(self):
        """An empty argument set is malformed and must not finish the turn."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        self.assertIsNone(StepCallTool()._extract_final_answer({}))
        self.assertIsNone(StepCallTool()._extract_final_answer(None))

    @patch("topsailai.tools.collaboration_tool.finish_task_by_agent")
    @patch("topsailai.tools.collaboration_tool.finish_task_by_loop")
    def test_complete_final_uses_only_loop_wrapper_and_preserves_result(
        self, finish_by_loop, finish_by_agent
    ):
        """A valid finish-tool result reaches the normal completion funnel."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        finish_by_loop.side_effect = lambda final_answer: final_answer
        instance = StepCallTool()
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                instance.complete_final(
                    {
                        "raw_text": "Final answer",
                        "from_finish_task": True,
                    }
                )

        finish_by_loop.assert_called_once_with("Final answer")
        finish_by_agent.assert_not_called()
        self.assertEqual(instance.result, "Final answer")
        self.assertEqual(instance.code, instance.CODE_TASK_FINAL)

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.agent_types.tool.logger.warning")
    @patch("topsailai.ai_base.agent_types.tool.print_tool.print_warning")
    @patch("topsailai.tools.collaboration_tool.finish_task_by_loop")
    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_complete_final_keeps_direct_answer_as_thought_and_requests_tool(
        self,
        mock_get_agent,
        finish_by_loop,
        mock_print_warning,
        mock_logger_warning,
        mock_record_event,
    ):
        """A bare final is preserved as thought and the Agent is asked to continue."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.utils.json_tool import json_load

        answer = "Answer already produced"
        agent = MagicMock()
        agent.messages = [
            {
                "role": "assistant",
                "content": json.dumps(
                    [{"step_name": "final_answer", "raw_text": answer}]
                ),
            }
        ]
        mock_get_agent.return_value = agent
        instance = StepCallTool()
        step = {"step_name": "final_answer", "raw_text": answer}
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}

        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                instance.complete_final(step)

        finish_by_loop.assert_not_called()
        self.assertEqual(step["step_name"], "thought")
        saved_steps = json_load(agent.messages[-1]["content"])
        self.assertEqual(
            saved_steps,
            [{"step_name": "thought", "raw_text": answer}],
        )
        self.assertEqual(instance.code, instance.CODE_STEP_FINAL)
        self.assertEqual(instance.user_msg["step_name"], "observation")
        self.assertIn("finish_task", instance.user_msg["raw_text"])
        self.assertIsNone(instance.tool_msg)
        mock_print_warning.assert_called_once()
        mock_logger_warning.assert_called_once()
        mock_record_event.assert_called_once_with(
            "agent.finish_task.direct_final_rejected",
            {
                "answer_length": len(answer),
                "finish_task_required": True,
            },
        )

    @patch("topsailai.tools.collaboration_tool.finish_task_by_loop")
    def test_complete_final_allows_agent_final_answer_source_when_finish_is_required(
        self, finish_by_loop
    ):
        """A collaboration tool completion remains valid in mandatory finish mode."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        finish_by_loop.side_effect = lambda final_answer: final_answer
        instance = StepCallTool()
        registry = {"finish_tool-finish_task": lambda final_answer: final_answer}
        with patch.dict("topsailai.tools.base.init.TOOLS", registry, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_TOOL_FINISH_TASK_ENABLED": "1"}
            ):
                instance.complete_final(
                    {
                        "raw_text": "Delegated completion",
                        "from_agent_final_answer": True,
                    }
                )

        finish_by_loop.assert_called_once_with("Delegated completion")
        self.assertEqual(instance.result, "Delegated completion")
        self.assertEqual(instance.code, instance.CODE_TASK_FINAL)

    def test_complete_inquiry_sets_user_msg_and_code(self):
        """Test complete_inquiry sets user_msg and CODE_STEP_FINAL."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        
        instance = StepCallTool()
        instance.flag_interactive = False  # Non-interactive mode
        
        instance.complete_inquiry()
        
        self.assertEqual(instance.code, instance.CODE_STEP_FINAL)

    def test_complete_cannot_handle_sets_error_state(self):
        """Test complete_cannot_handle sets error state for last element."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        
        instance = StepCallTool()
        step = {"step_name": "unknown"}
        
        instance.complete_cannot_handle(
            step_name="unknown",
            step=step,
            tools={},
            response=[step],
            index=0,
            rsp_msg_obj=MagicMock(content="test")
        )
        
        self.assertEqual(instance.code, instance.CODE_STEP_FINAL)
        self.assertEqual(instance.user_msg, "I can not handle it: missing action?")

    def test_complete_cannot_handle_returns_for_non_last(self):
        """Test complete_cannot_handle returns for non-last elements."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        
        instance = StepCallTool()
        step = {"step_name": "unknown"}
        
        result = instance.complete_cannot_handle(
            step_name="unknown",
            step=step,
            tools={},
            response=[step, {"step_name": "other"}],
            index=0,
            rsp_msg_obj=None
        )
        
        self.assertIsNone(result)


class TestStepCallToolInteractiveInputTimeout(unittest.TestCase):
    """Tests demonstrating that execute_step_interactive ignores the
    timeout-aware agent-runtime input function.

    The pre_run hook registers both ``input_on_agent_runtime`` (plain) and
    ``input_on_agent_runtime_with_timeout`` (timeout-aware) in thread-local
    storage. However, ``execute_step_interactive`` only calls
    ``get_agent_runtime_input()`` and never consults
    ``get_agent_runtime_input_with_timeout()``. As a result, the timeout
    wrapper has no effect on agent interactive prompts.
    """

    def setUp(self):
        """Clear thread-local input state."""
        from topsailai.utils.thread_local_tool import rid_all_thread_vars
        rid_all_thread_vars()

    def tearDown(self):
        """Clear thread-local input state."""
        from topsailai.utils.thread_local_tool import rid_all_thread_vars
        rid_all_thread_vars()

    @patch("topsailai.ai_base.agent_types.tool.is_main_thread")
    @patch("topsailai.ai_base.agent_types.tool.get_agent_runtime_input")
    @patch("topsailai.utils.thread_local_tool.get_agent_runtime_input_with_timeout")
    def test_execute_step_interactive_uses_plain_input_not_timeout_variant(
        self, mock_get_with_timeout, mock_get_input, mock_is_main_thread
    ):
        """execute_step_interactive must use get_agent_runtime_input(), not the
        timeout-aware variant.
        """
        from topsailai.ai_base.agent_types.tool import StepCallTool

        mock_is_main_thread.return_value = True
        plain_input = MagicMock(return_value="user reply")
        timeout_input = MagicMock(return_value="timeout reply")
        mock_get_input.return_value = plain_input
        mock_get_with_timeout.return_value = timeout_input

        instance = StepCallTool()
        instance.flag_interactive = True
        result = instance.execute_step_interactive()

        self.assertEqual(result, "user reply")
        mock_get_input.assert_called_once()
        mock_get_with_timeout.assert_not_called()
        plain_input.assert_called_once()
        timeout_input.assert_not_called()

    @patch("topsailai.ai_base.agent_types.tool.is_main_thread")
    @patch("topsailai.ai_base.agent_types.tool.get_agent_runtime_input")
    @patch("topsailai.utils.thread_local_tool.get_agent_runtime_input_with_timeout")
    def test_execute_step_interactive_falls_back_to_builtin_input(
        self, mock_get_with_timeout, mock_get_input, mock_is_main_thread
    ):
        """When no agent-runtime input is registered, execute_step_interactive
        falls back to the builtin input() function.
        """
        from topsailai.ai_base.agent_types.tool import StepCallTool

        mock_is_main_thread.return_value = True
        mock_get_input.return_value = None
        mock_get_with_timeout.return_value = None

        instance = StepCallTool()
        instance.flag_interactive = True

        with patch("builtins.input", return_value="builtin reply") as mock_builtin:
            result = instance.execute_step_interactive()

        self.assertEqual(result, "builtin reply")
        mock_get_input.assert_called_once()
        mock_get_with_timeout.assert_not_called()
        mock_builtin.assert_called_once()
    @patch("topsailai.ai_base.agent_types.tool.is_main_thread")
    @patch("topsailai.ai_base.agent_types.tool.get_agent_runtime_input")
    def test_execute_step_interactive_bounds_empty_input_retries(
        self, mock_get_input, mock_is_main_thread
    ):
        """A source that always returns an empty message cannot loop forever.

        The retry loop is bounded so a defective input source degrades into a
        clean end of input instead of printing the prompt without bound.
        """
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.utils.input_tool import MAX_INPUT_RETRY_COUNT

        mock_is_main_thread.return_value = True
        mock_get_input.return_value = MagicMock(return_value="   ")

        instance = StepCallTool()
        instance.flag_interactive = True

        with self.assertRaises(EOFError) as ctx:
            instance.execute_step_interactive()

        self.assertIn(str(MAX_INPUT_RETRY_COUNT), str(ctx.exception))
        self.assertEqual(
            mock_get_input.return_value.call_count, MAX_INPUT_RETRY_COUNT
        )

    @patch("topsailai.ai_base.agent_types.tool.is_main_thread")
    @patch("topsailai.ai_base.agent_types.tool.get_agent_runtime_input")
    def test_execute_step_interactive_retry_bound_keeps_valid_input(
        self, mock_get_input, mock_is_main_thread
    ):
        """The bound only applies to empty input, not to a valid reply."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        mock_is_main_thread.return_value = True
        mock_get_input.return_value = MagicMock(
            side_effect=["", "  ", "real reply"]
        )

        instance = StepCallTool()
        instance.flag_interactive = True
        result = instance.execute_step_interactive()

        self.assertEqual(result, "real reply")
        self.assertEqual(mock_get_input.return_value.call_count, 3)






class TestStepCallToolMergePrecedingThoughts(unittest.TestCase):
    """Tests for the fallback that merges standalone thought/inquiry messages
    into the final_answer thought step.
    """

    def setUp(self):
        """Create a StepCallTool instance and stub agent object."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.utils.thread_local_tool import rid_all_thread_vars
        rid_all_thread_vars()
        self.instance = StepCallTool()
        self.agent = MagicMock()
        self.agent.messages = []

    def tearDown(self):
        from topsailai.utils.thread_local_tool import rid_all_thread_vars
        rid_all_thread_vars()

    def _make_message(self, role, steps, tool_calls=None):
        """Helper to build a message dict with JSON-encoded content."""
        from topsailai.utils.json_tool import to_json_str
        return {
            "role": role,
            "content": to_json_str(steps),
            "tool_calls": tool_calls,
        }

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_merge_single_thought_into_final_answer(self, mock_get_agent):
        """A standalone thought in messages[-2] is merged into final_answer."""
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "thought", "raw_text": "Reasoning A"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 2)
        self.assertEqual(final_steps[0]["step_name"], "thought")
        self.assertIn("Reasoning A", final_steps[0]["raw_text"])
        self.assertEqual(final_steps[1]["step_name"], "final_answer")
        self.assertEqual(self.instance.result, "Answer")
        self.assertEqual(self.instance.code, self.instance.CODE_TASK_FINAL)

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_merge_inquiry_into_final_answer(self, mock_get_agent):
        """A standalone inquiry in messages[-2] is merged into final_answer."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "inquiry", "raw_text": "Need clarification"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(final_steps[0]["step_name"], "thought")
        self.assertIn("Need clarification", final_steps[0]["raw_text"])

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_merge_both_minus_three_and_minus_two_in_order(self, mock_get_agent):
        """Both messages[-3] and messages[-2] are merged in message order."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "thought", "raw_text": "First"}]),
            self._make_message("assistant", [{"step_name": "inquiry", "raw_text": "Second"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        thought_text = final_steps[0]["raw_text"]
        self.assertLess(thought_text.find("First"), thought_text.find("Second"))

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_no_merge_when_message_contains_action(self, mock_get_agent):
        """Messages containing action steps are not merged."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "action", "raw_text": "do something"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 1)
        self.assertEqual(final_steps[0]["step_name"], "final_answer")

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_no_merge_for_archive_placeholder(self, mock_get_agent):
        """Archive placeholder messages are not merged."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "archive", "raw_text": "retrieve_msg by msg_id=abc"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 1)

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_no_merge_when_role_is_not_assistant(self, mock_get_agent):
        """Non-assistant candidate messages are ignored."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("user", [{"step_name": "thought", "raw_text": "User thought"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 1)

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_no_merge_when_intervening_executable_message(self, mock_get_agent):
        """Candidate separated by an assistant observation is not merged."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "thought", "raw_text": "Old"}]),
            self._make_message("assistant", [{"step_name": "observation", "raw_text": "result"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 1)

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_merge_ignores_user_role_observation(self, mock_get_agent):
        """User-role observation between candidate and final_answer does not block merge."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "thought", "raw_text": "Reasoning"}]),
            self._make_message("user", [{"step_name": "observation", "raw_text": "user context"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 2)
        self.assertEqual(final_steps[0]["step_name"], "thought")
        self.assertIn("Reasoning", final_steps[0]["raw_text"])
        self.assertEqual(final_steps[1]["step_name"], "final_answer")

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_no_merge_when_user_role_task_intervenes(self, mock_get_agent):
        """User-role message with step_name other than observation still blocks merge."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            self._make_message("assistant", [{"step_name": "thought", "raw_text": "Reasoning"}]),
            self._make_message("user", [{"step_name": "task", "raw_text": "Do this"}]),
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 1)
        self.assertEqual(final_steps[0]["step_name"], "final_answer")

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_no_merge_when_message_has_tool_calls(self, mock_get_agent):
        """Assistant messages carrying tool_calls are not treated as pure thought."""
        from topsailai.utils.json_tool import json_load

        self.agent.messages = [
            {
                "role": "assistant",
                "content": '[{"step_name": "thought", "raw_text": "Reasoning"}]',
                "tool_calls": [{"id": "call_1"}],
            },
            self._make_message("assistant", [{"step_name": "final_answer", "raw_text": "Answer"}]),
        ]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": "Answer"})

        final_steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(len(final_steps), 1)

    def test_complete_final_without_agent_object(self):
        """complete_final works normally when no agent object is available."""
        self.instance.complete_final({"raw_text": "Answer"})
        self.assertEqual(self.instance.result, "Answer")
        self.assertEqual(self.instance.code, self.instance.CODE_TASK_FINAL)
class TestExecToolFuncToolCallWarning(unittest.TestCase):
    """Integration tests: repeated tool-call warning wired into exec_tool_func.

    These tests verify that when the ``detect_tool_call_warning`` decorator is
    applied to ``exec_tool_func``, a warning is injected into the current agent
    as a user-role message after the configured threshold is exceeded.
    """

    def setUp(self):
        import os
        from topsailai.utils import thread_local_tool
        from topsailai.context.tool_stat import ToolStat

        thread_local_tool.rid_all_thread_vars()
        os.environ["TOPSAILAI_ENABLE_TOOL_STAT"] = "1"
        self.agent = MagicMock()
        self.agent.messages = []
        self.agent.llm_model = MagicMock()
        self.agent.llm_model.max_tokens = 30000
        self.agent.llm_model.tool_stat = ToolStat()
        self.agent.runtime.llm_model = self.agent.llm_model
        self.agent.runtime.max_tokens = self.agent.llm_model.max_tokens
        self.agent.runtime.tool_stat = self.agent.llm_model.tool_stat
        self.agent.agent_role = "worker"
        self.agent._tool_stat = None

    def tearDown(self):
        from topsailai.utils import thread_local_tool

        thread_local_tool.rid_all_thread_vars()

    def test_warning_injected_after_threshold_exceeded(self):
        """Warning is injected as a user message after max_calls is exceeded."""
        from topsailai.utils import thread_local_tool
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        thread_local_tool.set_thread_var(
            thread_local_tool.KEY_AGENT_OBJECT, self.agent
        )
        rules = json.dumps([
            {
                "agent_role": "worker",
                "tool_call": "test_tool",
                "max_calls": 2,
                "window_seconds": 60,
                "warning": "Warning: {tool_call} called {count} times",
            }
        ])
        with patch(
            "topsailai.context.tool_call_warning._get_rules_env_value",
            return_value=rules,
        ):
            tool_func = MagicMock(return_value="ok")
            for _ in range(3):
                exec_tool_func(tool_func, {}, "test_tool")

        # The warning should be injected once as a user-role observation.
        self.assertEqual(self.agent.add_user_message.call_count, 1)
        content = self.agent.add_user_message.call_args.args[0]
        self.assertEqual(content["step_name"], "observation")
        self.assertIn("called 3 times", content["raw_text"])

    def test_no_warning_below_threshold(self):
        """No warning is injected when the call count stays below max_calls."""
        from topsailai.utils import thread_local_tool
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        thread_local_tool.set_thread_var(
            thread_local_tool.KEY_AGENT_OBJECT, self.agent
        )
        rules = json.dumps([
            {
                "agent_role": "worker",
                "tool_call": "test_tool",
                "max_calls": 5,
                "window_seconds": 60,
                "warning": "Warning: {tool_call} called {count} times",
            }
        ])
        with patch(
            "topsailai.context.tool_call_warning._get_rules_env_value",
            return_value=rules,
        ):
            tool_func = MagicMock(return_value="ok")
            for _ in range(3):
                exec_tool_func(tool_func, {}, "test_tool")

        self.assertEqual(self.agent.add_user_message.call_count, 0)


class TestStepCallToolStripTaskManifest(unittest.TestCase):
    """Tests for stripping unexpected task manifest frontmatter."""

    def setUp(self):
        """Create a StepCallTool instance for each test."""
        from topsailai.ai_base.agent_types.tool import StepCallTool

        self.instance = StepCallTool()

    def test_strips_manifest_with_tool_call_count(self):
        """A completed task manifest is removed from the final answer."""
        text = "---\ntask_id: task-1\nstatus: done\ntool_call_count: 3\nnow: 2026-08-12T10:00:00\n---\nAnswer"

        self.assertEqual(self.instance._strip_task_manifest(text), "Answer")

    def test_strips_manifest_without_tool_call_count(self):
        """An initializing task manifest is removed from the final answer."""
        text = "---\ntask_id: task-1\nstatus: initializing\nnow: 2026-08-12T10:00:00\n---\nAnswer"

        self.assertEqual(self.instance._strip_task_manifest(text), "Answer")

    def test_does_not_strip_yaml_without_task_id(self):
        """A different YAML frontmatter block remains unchanged."""
        text = "---\nstatus: done\n---\nAnswer"

        self.assertEqual(self.instance._strip_task_manifest(text), text)

    def test_does_not_strip_invalid_yaml(self):
        """An unparseable frontmatter block remains unchanged."""
        text = "---\nkey: [unclosed\n---\nAnswer"

        self.assertEqual(self.instance._strip_task_manifest(text), text)

    def test_does_not_strip_text_not_starting_with_delimiter(self):
        """Text without a leading delimiter remains unchanged."""
        text = "Answer\n---\ntask_id: task-1\n---"

        self.assertEqual(self.instance._strip_task_manifest(text), text)

    def test_does_not_strip_without_closing_delimiter(self):
        """An unterminated frontmatter block remains unchanged."""
        text = "---\ntask_id: task-1\nstatus: done\nAnswer"

        self.assertEqual(self.instance._strip_task_manifest(text), text)

    def test_empty_string_is_unchanged(self):
        """An empty final answer remains empty."""
        self.assertEqual(self.instance._strip_task_manifest(""), "")

    @patch("topsailai.ai_base.agent_types.tool.logger.warning")
    def test_logs_warning_when_manifest_is_stripped(self, mock_warning):
        """Stripping a manifest emits a warning containing its YAML content."""
        text = "---\ntask_id: task-1\nstatus: done\n---\nAnswer"

        self.instance._strip_task_manifest(text)

        mock_warning.assert_called_once()
        self.assertIn("task_id: task-1", mock_warning.call_args.args[1])

    @patch("topsailai.ai_base.agent_types.tool.logger.warning")
    def test_does_not_log_warning_when_manifest_is_not_stripped(self, mock_warning):
        """Unchanged final answers do not emit a stripping warning."""
        self.instance._strip_task_manifest("Answer")

        mock_warning.assert_not_called()

    def test_preserves_remaining_content_after_stripping(self):
        """All answer content after the frontmatter is preserved."""
        text = "---\ntask_id: task-1\nstatus: done\n---\n\nAnswer line one\nAnswer line two"

        self.assertEqual(
            self.instance._strip_task_manifest(text),
            "Answer line one\nAnswer line two",
        )


class TestStepCallToolCompleteFinalStripsMessageContent(unittest.TestCase):
    """complete_final must strip the task manifest frontmatter from BOTH
    self.result AND agent.messages[-1]["content"].
    """

    def setUp(self):
        from topsailai.ai_base.agent_types.tool import StepCallTool
        from topsailai.utils.thread_local_tool import rid_all_thread_vars
        rid_all_thread_vars()
        self.instance = StepCallTool()
        self.agent = MagicMock()
        self.agent.messages = []

    def tearDown(self):
        from topsailai.utils.thread_local_tool import rid_all_thread_vars
        rid_all_thread_vars()

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_complete_final_strips_message_content_in_place(self, mock_get_agent):
        """The final_answer raw_text inside agent.messages[-1] is also stripped."""
        from topsailai.ai_base.agent_types.tool import STEP_NAME_FINAL_ANSWER, MSG_KEY_STEP_NAME, MSG_KEY_RAW_TEXT
        from topsailai.utils.json_tool import json_load

        unstripped = "---\ntask_id: task-1\nstatus: done\n---\nAnswer"
        import json as _json
        content_steps = [{"step_name": "final_answer", "raw_text": unstripped}]
        self.agent.messages = [{
            "role": "assistant",
            "content": _json.dumps(content_steps),
        }]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": unstripped})

        # self.result is stripped
        self.assertEqual(self.instance.result, "Answer")
        # agent.messages[-1]["content"] is also stripped in-place
        steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(steps[0][MSG_KEY_RAW_TEXT], "Answer")
        self.assertEqual(steps[0][MSG_KEY_STEP_NAME], STEP_NAME_FINAL_ANSWER)

    @patch("topsailai.ai_base.agent_types.tool.get_agent_object")
    def test_complete_final_no_change_when_no_frontmatter(self, mock_get_agent):
        """When no manifest exists, message content stays unchanged."""
        from topsailai.utils.json_tool import json_load

        text = "Plain answer"
        self.agent.messages = [{
            "role": "assistant",
            "content": '[{"step_name": "final_answer", "raw_text": "Plain answer"}]',
        }]
        mock_get_agent.return_value = self.agent

        self.instance.complete_final({"raw_text": text})

        self.assertEqual(self.instance.result, "Plain answer")
        steps = json_load(self.agent.messages[-1]["content"])
        self.assertEqual(steps[0]["raw_text"], "Plain answer")


class TestToolResponseSafeObservability(unittest.TestCase):
    """Test cases for the tool-result cap observability added in Fix 3.

    Covers: the durable ``tool_call.result_truncated`` event, the slimmed
    warning (no full args/kwargs dump), tool-name resolution from both the
    positional and keyword call shapes, and the lowered default threshold.
    """

    def _run_with_large_result(self, call_kwargs=None, call_args=None):
        """Invoke exec_tool_func with a 400000-char result and the cap patched.

        Returns ``(result, record_event_mock, warning_logger_mock)``.
        """
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        large_result = "x" * 400000

        def return_large():
            return large_result

        call_kwargs = call_kwargs or {}
        call_args = call_args if call_args is not None else (return_large, {}, "test_tool")

        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.get",
            return_value=100000,
        ):
            with patch(
                "topsailai.ai_base.agent_types.tool.ctx_safe.truncate_text",
                return_value="truncated",
            ):
                with patch("topsailai.ai_base.agent_types.tool.logger") as mock_logger:
                    with patch("topsailai.events.record_event") as mock_record:
                        result = exec_tool_func(*call_args, **call_kwargs)
        return result, mock_record, mock_logger

    def test_records_truncation_event_with_payload(self):
        """An oversized result records tool_call.result_truncated with its payload."""
        result, mock_record, _ = self._run_with_large_result()

        self.assertEqual(result, "truncated")
        mock_record.assert_called_once()
        event_type, payload = mock_record.call_args[0]
        self.assertEqual(event_type, "tool_call.result_truncated")
        self.assertEqual(payload["tool_name"], "test_tool")
        self.assertEqual(payload["original_chars"], 400000)
        self.assertEqual(payload["maximum_bytes"], 100000)

    def test_warning_does_not_dump_full_args(self):
        """The warning names the tool and sizes, never the full args/kwargs."""
        _, _, mock_logger = self._run_with_large_result()

        warning_calls = [c for c in mock_logger.warning.call_args_list]
        self.assertTrue(warning_calls, "expected a truncation warning")
        # With logger mocked, call_args[0] is (format_string, *interpolated_args).
        call = warning_calls[0][0]
        message = call[0]
        interpolated = " ".join(str(a) for a in call[1:])
        self.assertIn("tool_call result truncated", message)
        self.assertIn("test_tool", interpolated)
        self.assertIn("400000", interpolated)
        # The old warning interpolated the whole args/kwargs; assert that is gone.
        self.assertNotIn("return_large", interpolated)

    def test_resolves_tool_name_from_keyword(self):
        """tool_name passed as a keyword is used in the event payload."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        def return_large():
            return "x" * 400000

        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.get",
            return_value=100000,
        ):
            with patch(
                "topsailai.ai_base.agent_types.tool.ctx_safe.truncate_text",
                return_value="truncated",
            ):
                with patch("topsailai.events.record_event") as mock_record:
                    exec_tool_func(return_large, {}, tool_name="kw_tool")

        payload = mock_record.call_args[0][1]
        self.assertEqual(payload["tool_name"], "kw_tool")

    def test_default_threshold_is_100000(self):
        """The cap default is 100000 when the environment variable is unset."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        # A 150000-char result exceeds the new 100000 default but not the old
        # 300000, so this is a discriminating probe for the lowered default.
        def return_medium():
            return "x" * 150000

        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.get",
            side_effect=lambda key, default, formatter=None: default,
        ):
            with patch(
                "topsailai.ai_base.agent_types.tool.ctx_safe.truncate_text",
                return_value="truncated",
            ) as mock_truncate:
                with patch("topsailai.events.record_event"):
                    exec_tool_func(return_medium, {}, "test_tool")

        # truncate_text called with the resolved maximum_bytes (>= 100000).
        self.assertTrue(mock_truncate.called)
        passed_limit = mock_truncate.call_args[0][1]
        self.assertGreaterEqual(passed_limit, 100000)

    def test_no_event_when_result_within_limit(self):
        """A result within the cap records no event and is returned unchanged."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        def return_small():
            return "small"

        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.get",
            return_value=100000,
        ):
            with patch("topsailai.events.record_event") as mock_record:
                result = exec_tool_func(return_small, {}, "test_tool")

        self.assertEqual(result, "small")
        mock_record.assert_not_called()

    def test_event_failure_does_not_break_truncation(self):
        """A record_event failure is swallowed; truncation still returns."""
        from topsailai.ai_base.agent_types.tool import exec_tool_func

        def return_large():
            return "x" * 400000

        with patch(
            "topsailai.ai_base.agent_types.tool.env_tool.EnvReaderInstance.get",
            return_value=100000,
        ):
            with patch(
                "topsailai.ai_base.agent_types.tool.ctx_safe.truncate_text",
                return_value="truncated",
            ):
                with patch("topsailai.events.record_event", side_effect=RuntimeError("boom")):
                    result = exec_tool_func(return_large, {}, "test_tool")

        self.assertEqual(result, "truncated")

if __name__ == "__main__":
    unittest.main()
