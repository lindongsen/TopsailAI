"""Unit tests for the recovery directive Module of the attempt-error point.

Author: DawsonLin
"""

import unittest

from topsailai.ai_base.constants import ROLE_USER
from topsailai.ai_base.llm_control import error_recovery
from topsailai.ai_base.llm_control.error_recovery import LLMErrorRecoveryState
from topsailai.hooks.points.aibase.error_llm_chat_attempt.modules import (
    recover_after_injected_message,
)
from topsailai.hooks.result_contracts import HookDirective

CATEGORY = "LLMSevereRepetitionError"


class _Reader:
    """Environment reader double exposing ``get`` and ``check_bool``."""

    def __init__(self, values=None, bools=None):
        self.values = values or {}
        self.bools = bools or {}

    def get(self, name, default=None, formatter=None):
        return self.values.get(name, default)

    def check_bool(self, name, default=False):
        return self.bools.get(name, default)


def _patch_config(case, enabled=True, message="continue", max_times=1):
    """Point the configuration helper at a fixed reader for one test."""
    reader = _Reader(
        values={
            "TOPSAILAI_LLM_ERROR_RECOVERY_MESSAGE": message,
            "TOPSAILAI_LLM_ERROR_RECOVERY_MAX_TIMES": max_times,
        },
        bools={"TOPSAILAI_LLM_ERROR_RECOVERY_ENABLED": enabled},
    )
    original = error_recovery.get_llm_error_recovery_config

    def _fake(category, env_reader=None):
        return original(category, env_reader=reader)

    error_recovery.get_llm_error_recovery_config = _fake
    case.addCleanup(setattr, error_recovery, "get_llm_error_recovery_config", original)


class TestRecoveryDirective(unittest.TestCase):
    """The Module returns a directive only when an injection actually happened."""

    def _bind(self, messages, operation_id="op-1"):
        state = LLMErrorRecoveryState(
            messages=messages, operation_id=operation_id
        )
        token = error_recovery._active_llm_error_recovery.set(state)
        self.addCleanup(error_recovery._active_llm_error_recovery.reset, token)
        return state

    def test_returns_a_retry_directive_after_injection(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        directive = recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        self.assertIsInstance(directive, HookDirective)
        self.assertTrue(directive.request_retry)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["role"], ROLE_USER)

    def test_returns_nothing_when_the_budget_is_spent(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        second = recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        self.assertIsNone(second)
        self.assertEqual(len(messages), 1)

    def test_returns_nothing_when_disabled(self):
        _patch_config(self, enabled=False)
        messages = []
        self._bind(messages)
        directive = recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        self.assertIsNone(directive)
        self.assertEqual(messages, [])

    def test_returns_nothing_for_an_unregistered_category(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        directive = recover_after_injected_message.main(
            operation_id="op-1", error_category="SomeOtherError"
        )
        self.assertIsNone(directive)
        self.assertEqual(messages, [])

    def test_returns_nothing_without_an_active_state(self):
        _patch_config(self)
        directive = recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        self.assertIsNone(directive)

    def test_missing_payload_fields_are_tolerated(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        directive = recover_after_injected_message.main()
        self.assertIsNone(directive)
        self.assertEqual(messages, [])

    def test_configured_message_is_used(self):
        _patch_config(self, message="继续执行任务")
        messages = []
        self._bind(messages)
        recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        self.assertEqual(messages[0]["content"], "继续执行任务")

    def test_directive_carries_the_category_in_its_reason(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        directive = recover_after_injected_message.main(
            operation_id="op-1", error_category=CATEGORY
        )
        self.assertIn(CATEGORY, directive.reason)


if __name__ == "__main__":
    unittest.main()