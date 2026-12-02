"""
Unit tests for tools/collaboration_tool module.

Test coverage:
- TOOLS constant (empty dict as per source code)
- await_or_transfer_task function

Author: mm-m25
"""

import unittest
from unittest.mock import patch, MagicMock


class TestToolsConstant(unittest.TestCase):
    """Test cases for TOOLS constant."""

    def test_tools_is_dict(self):
        """Test TOOLS is a dictionary."""
        from topsailai.tools.collaboration_tool import TOOLS
        self.assertIsInstance(TOOLS, dict)

    def test_tools_empty(self):
        """Test TOOLS is empty as per source code."""
        from topsailai.tools.collaboration_tool import TOOLS
        self.assertEqual(len(TOOLS), 0)

    def test_tools_no_await_or_transfer_task(self):
        """Test await_or_transfer_task is not in TOOLS (empty dict)."""
        from topsailai.tools.collaboration_tool import TOOLS
        self.assertNotIn('await_or_transfer_task', TOOLS)


class TestAwaitOrTransferTask(unittest.TestCase):
    """Test cases for await_or_transfer_task function."""

    def test_await_or_transfer_task_exists(self):
        """Test await_or_transfer_task function exists."""
        from topsailai.tools.collaboration_tool import await_or_transfer_task
        self.assertTrue(callable(await_or_transfer_task))

    def test_await_or_transfer_task_raises_agent_final_answer(self):
        """Test await_or_transfer_task raises AgentFinalAnswer exception."""
        from topsailai.tools.collaboration_tool import await_or_transfer_task
        from topsailai.ai_base.agent_types.exception import AgentFinalAnswer
        
        with self.assertRaises(AgentFinalAnswer) as context:
            await_or_transfer_task(task="test task")
        
        self.assertEqual(str(context.exception), "test task")

    def test_await_or_transfer_task_exception_message(self):
        """Test await_or_transfer_task exception contains task content."""
        from topsailai.tools.collaboration_tool import await_or_transfer_task
        from topsailai.ai_base.agent_types.exception import AgentFinalAnswer
        
        test_task = "complete the analysis"
        
        with self.assertRaises(AgentFinalAnswer) as context:
            await_or_transfer_task(task=test_task)
        
        self.assertIn(test_task, str(context.exception))


if __name__ == "__main__":
    unittest.main()


class TestFinishTask(unittest.TestCase):
    """Test cases for the shared turn-completion functions."""

    def test_finish_task_by_agent_returns_final_answer_unchanged(self):
        """The Agent-facing function preserves the caller-visible answer."""
        from topsailai.tools.collaboration_tool import finish_task_by_agent

        self.assertEqual(finish_task_by_agent("final answer"), "final answer")

    def test_finish_task_by_agent_returns_correction_when_answer_missing(self):
        """A missing or blank answer returns guidance instead of raising."""
        from topsailai.tools.collaboration_tool import finish_task_by_agent

        for value in (None, "", "   ", 0, []):
            with self.subTest(value=value):
                message = finish_task_by_agent(value)
                self.assertIsInstance(message, str)
                self.assertIn("finish_task was not completed", message)
                self.assertIn("final_answer", message)
                # The correction must not leak a Python signature error.
                self.assertNotIn("positional argument", message)
                self.assertNotIn("Traceback", message)

    def test_finish_task_by_loop_returns_final_answer_unchanged(self):
        """The loop-facing function preserves the caller-visible answer."""
        from topsailai.tools.collaboration_tool import finish_task_by_loop

        self.assertEqual(finish_task_by_loop("final answer"), "final answer")

    def test_finish_tool_registers_agent_function_with_required_schema(self):
        """The Agent tool exposes the Agent-facing function only."""
        from topsailai.tools.collaboration_tool import finish_task_by_agent
        from topsailai.tools.finish_tool import TOOLS, TOOLS_INFO

        self.assertIs(TOOLS["finish_task"], finish_task_by_agent)
        parameters = TOOLS_INFO["finish_task"]["function"]["parameters"]
        self.assertEqual(parameters["required"], ["final_answer"])
        self.assertFalse(parameters["additionalProperties"])

    def test_finish_tool_description_states_the_mandatory_protocol(self):
        """The tool description tells the Agent it must end the turn with it.

        The docstring is the only carrier of this rule: it becomes the tool
        description the model reads, so the rule is active exactly when the
        tool is registered and disappears with it.
        """
        from topsailai.tools.collaboration_tool import finish_task_by_agent
        from topsailai.tools.finish_tool import TOOLS_INFO

        description = TOOLS_INFO["finish_task"]["function"]["description"]
        self.assertEqual(description, finish_task_by_agent.__doc__)
        self.assertIn("only way to end the current turn", description)
        self.assertIn("Do not emit a bare", description)
        self.assertIn("confirm the current stage is actually complete", description)

    def test_finish_tool_module_has_no_separate_prompt(self):
        """The rule lives in the docstring, not in a module-level PROMPT."""
        from topsailai.tools import finish_tool

        self.assertFalse(hasattr(finish_tool, "PROMPT"))
