"""Tests for the task-number declaration auto-prepend feature."""

import importlib.util
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parents[1]
MODULE_PATH = PROJECT_ROOT / "plugin_ai_team" / "ai_team_tool.py"

SPEC = importlib.util.spec_from_file_location("ai_team_tool_under_test", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)

_prepend_task_declaration = MODULE._prepend_task_declaration
_TASK_DECLARATION_MARKER = MODULE._TASK_DECLARATION_MARKER


class TestPrependTaskDeclaration:
    """Tests for _prepend_task_declaration()."""

    def test_declaration_prepended_with_correct_tail_number(self):
        """Declaration is prepended with the correct task_id tail number."""
        task_id = "wa-b5d54f750878.2486046.20261217123727-92"
        task = "do something"
        result = _prepend_task_declaration(task, task_id)

        assert result.startswith(_TASK_DECLARATION_MARKER)
        assert "-92)" in result
        assert "do something" in result
        # Declaration is followed by two newlines, then the original task
        assert result == f"{_TASK_DECLARATION_MARKER}92)\n\ndo something"

    def test_declaration_prepended_with_different_tail_number(self):
        """Declaration is prepended with the correct tail number for different task_ids."""
        task_id = "session123.456.20261217123727-42"
        task = "another task"
        result = _prepend_task_declaration(task, task_id)

        assert "-42)" in result
        assert "another task" in result

    def test_idempotent_when_declaration_already_present(self):
        """Declaration is not prepended again when the task already starts with the marker."""
        task_id = "wa-b5d54f750878.2486046.20261217123727-92"
        existing = f"{_TASK_DECLARATION_MARKER}92)\n\nactual task"
        result = _prepend_task_declaration(existing, task_id)

        # Should return unchanged, not prepend again
        assert result == existing

    def test_idempotent_with_different_number_in_existing_declaration(self):
        """Declaration is not prepended again even when the existing declaration has a different number."""
        task_id = "wa-b5d54f750878.2486046.20261217123727-92"
        existing = f"{_TASK_DECLARATION_MARKER}99)\n\nactual task"
        result = _prepend_task_declaration(existing, task_id)

        # Should return unchanged, not prepend again
        assert result == existing

    def test_no_task_id_returns_task_unchanged(self):
        """Task is returned unchanged when task_id is None."""
        task = "sync task text"
        result = _prepend_task_declaration(task, None)

        assert result == task

    def test_empty_task_id_returns_task_unchanged(self):
        """Task is returned unchanged when task_id is an empty string."""
        task = "sync task text"
        result = _prepend_task_declaration(task, "")

        assert result == task

    def test_task_id_without_numeric_tail_returns_task_unchanged(self):
        """Task is returned unchanged when task_id has no numeric tail."""
        task = "task text"
        result = _prepend_task_declaration(task, "no-tail")

        assert result == task

    def test_task_id_with_non_numeric_tail_returns_task_unchanged(self):
        """Task is returned unchanged when task_id's tail is not numeric."""
        task = "task text"
        result = _prepend_task_declaration(task, "session.pid.20261217-abc")

        assert result == task

    def test_task_id_with_trailing_whitespace_returns_task_unchanged(self):
        """Task is returned unchanged when task_id's tail has trailing whitespace."""
        task = "task text"
        result = _prepend_task_declaration(task, "session.pid.20261217123727-92 ")

        assert result == task

    def test_sync_call_agent_path_unaffected(self):
        """Sync call_agent path (no task_id) is unaffected by the declaration feature."""
        # The sync path calls _execute_agent without task_id, so the declaration
        # is not prepended. This test verifies the function returns the task
        # unchanged when task_id is None.
        task = "sync task text"
        result = _prepend_task_declaration(task, None)

        assert result == task
        assert not result.startswith(_TASK_DECLARATION_MARKER)

    def test_batch_path_unaffected(self):
        """Batch path (no task_id) is unaffected by the declaration feature."""
        # The batch path calls _execute_agent without task_id, so the declaration
        # is not prepended. This test verifies the function returns the task
        # unchanged when task_id is None.
        task = "batch task text"
        result = _prepend_task_declaration(task, None)

        assert result == task
        assert not result.startswith(_TASK_DECLARATION_MARKER)