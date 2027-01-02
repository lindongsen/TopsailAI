"""Unit tests for the request-local LLM error recovery state.

Author: DawsonLin
"""

import os
import unittest

from topsailai.ai_base.constants import ROLE_USER
from topsailai.ai_base.llm_control import error_recovery
from topsailai.ai_base.llm_control.error_recovery import (
    ErrorRecoveryBudget,
    LLMErrorRecoveryState,
    bind_llm_error_operation,
    budget_for,
    current_llm_error_recovery,
    observe_error,
    remove_injected_messages,
    track_llm_error_recovery,
)

CATEGORY = "LLMSevereRepetitionError"
OTHER_CATEGORY = "LLMNullResponseError"


class _FakeModel:
    """Minimal host object for the tracking decorator."""

    def __init__(self, result="ok"):
        self.result = result
        self.seen_messages = None

    def chat(self, messages, *args, **kwargs):
        self.seen_messages = list(messages)
        return self.result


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


class TestBudgetResolution(unittest.TestCase):
    """A category resolves to a budget only when it is registered and enabled."""

    def test_registered_and_enabled_category_resolves(self):
        _patch_config(self)
        state = LLMErrorRecoveryState(messages=[])
        token = error_recovery._active_llm_error_recovery.set(state)
        try:
            budget = budget_for(CATEGORY)
            self.assertIsNotNone(budget)
            self.assertTrue(budget.enabled)
            self.assertEqual(budget.max_times, 1)
        finally:
            error_recovery._active_llm_error_recovery.reset(token)

    def test_unregistered_category_is_disabled(self):
        _patch_config(self)
        state = LLMErrorRecoveryState(messages=[])
        token = error_recovery._active_llm_error_recovery.set(state)
        try:
            self.assertIsNone(budget_for(OTHER_CATEGORY))
        finally:
            error_recovery._active_llm_error_recovery.reset(token)

    def test_disabled_switch_is_disabled(self):
        _patch_config(self, enabled=False)
        state = LLMErrorRecoveryState(messages=[])
        token = error_recovery._active_llm_error_recovery.set(state)
        try:
            self.assertIsNone(budget_for(CATEGORY))
        finally:
            error_recovery._active_llm_error_recovery.reset(token)

    def test_no_active_state_is_disabled(self):
        self.assertIsNone(current_llm_error_recovery())
        self.assertIsNone(budget_for(CATEGORY))


class TestObserveError(unittest.TestCase):
    """Injection happens once per budget and never after it is spent."""

    def _bind(self, messages):
        state = LLMErrorRecoveryState(messages=messages, operation_id="op-1")
        token = error_recovery._active_llm_error_recovery.set(state)
        self.addCleanup(error_recovery._active_llm_error_recovery.reset, token)
        return state

    def test_injects_one_user_message(self):
        _patch_config(self)
        messages = [{"role": ROLE_USER, "content": "first"}]
        state = self._bind(messages)
        self.assertTrue(observe_error("op-1", CATEGORY))
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[-1]["role"], ROLE_USER)
        self.assertEqual(messages[-1]["content"], "continue")
        self.assertEqual(len(state.injected_messages), 1)

    def test_second_observation_does_not_inject_again(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        self.assertTrue(observe_error("op-1", CATEGORY))
        self.assertFalse(observe_error("op-1", CATEGORY))
        self.assertEqual(len(messages), 1)

    def test_larger_budget_allows_more_injections(self):
        _patch_config(self, max_times=2)
        messages = []
        self._bind(messages)
        self.assertTrue(observe_error("op-1", CATEGORY))
        self.assertTrue(observe_error("op-1", CATEGORY))
        self.assertFalse(observe_error("op-1", CATEGORY))
        self.assertEqual(len(messages), 2)

    def test_budget_is_per_category(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        self.assertTrue(observe_error("op-1", CATEGORY))
        self.assertFalse(observe_error("op-1", CATEGORY))
        self.assertFalse(observe_error("op-1", OTHER_CATEGORY))
        self.assertEqual(len(messages), 1)

    def test_operation_mismatch_is_ignored(self):
        _patch_config(self)
        messages = []
        self._bind(messages)
        self.assertFalse(observe_error("other-operation", CATEGORY))
        self.assertEqual(messages, [])

    def test_disabled_category_is_ignored(self):
        _patch_config(self, enabled=False)
        messages = []
        self._bind(messages)
        self.assertFalse(observe_error("op-1", CATEGORY))
        self.assertEqual(messages, [])

    def test_no_active_state_is_ignored(self):
        _patch_config(self)
        self.assertFalse(observe_error("op-1", CATEGORY))


class TestRemoval(unittest.TestCase):
    """Injected messages are removed by identity, leaving foreign messages."""

    def test_only_owned_messages_are_removed(self):
        _patch_config(self)
        foreign = {"role": ROLE_USER, "content": "foreign"}
        messages = [foreign]
        state = LLMErrorRecoveryState(messages=messages, operation_id="op-1")
        token = error_recovery._active_llm_error_recovery.set(state)
        try:
            observe_error("op-1", CATEGORY)
            self.assertEqual(len(messages), 2)
            remove_injected_messages()
            self.assertEqual(messages, [foreign])
        finally:
            error_recovery._active_llm_error_recovery.reset(token)

    def test_removal_without_state_is_a_noop(self):
        remove_injected_messages()


class TestTrackingDecorator(unittest.TestCase):
    """The decorator binds state for one request and cleans up afterwards."""

    def test_state_is_bound_during_the_call(self):
        _patch_config(self)
        seen = {}

        @track_llm_error_recovery
        def chat(self, messages, *args, **kwargs):
            seen["state"] = current_llm_error_recovery()
            observe_error("op-1", CATEGORY)
            return "ok"

        model = _FakeModel()
        model.chat = chat.__get__(model)
        bind_llm_error_operation("op-1")
        result = model.chat([{"role": ROLE_USER, "content": "first"}])
        self.assertEqual(result, "ok")
        self.assertIsNotNone(seen["state"])

    def test_injected_message_is_removed_after_the_call(self):
        _patch_config(self)

        @track_llm_error_recovery
        def chat(self, messages, *args, **kwargs):
            observe_error("op-1", CATEGORY)
            return "ok"

        model = _FakeModel()
        model.chat = chat.__get__(model)
        messages = [{"role": ROLE_USER, "content": "first"}]
        bind_llm_error_operation("op-1")
        model.chat(messages)
        self.assertEqual(len(messages), 1)
        self.assertIsNone(current_llm_error_recovery())

    def test_state_is_removed_even_when_the_call_raises(self):
        _patch_config(self)

        @track_llm_error_recovery
        def chat(self, messages, *args, **kwargs):
            observe_error("op-1", CATEGORY)
            raise RuntimeError("boom")

        model = _FakeModel()
        model.chat = chat.__get__(model)
        messages = []
        with self.assertRaises(RuntimeError):
            model.chat(messages)
        self.assertEqual(messages, [])
        self.assertIsNone(current_llm_error_recovery())


class TestBudgetDefaults(unittest.TestCase):
    """An invalid budget falls back to one injection."""

    def test_zero_budget_falls_back_to_one(self):
        reader = _Reader(
            values={
                "TOPSAILAI_LLM_ERROR_RECOVERY_MESSAGE": "continue",
                "TOPSAILAI_LLM_ERROR_RECOVERY_MAX_TIMES": 0,
            },
            bools={"TOPSAILAI_LLM_ERROR_RECOVERY_ENABLED": True},
        )
        from topsailai.ai_base.llm_control.configuration import (
            get_llm_error_recovery_config,
        )

        enabled, message, max_times = get_llm_error_recovery_config(
            CATEGORY, env_reader=reader
        )
        self.assertTrue(enabled)
        self.assertEqual(message, "continue")
        self.assertEqual(max_times, 1)

    def test_boolean_budget_falls_back_to_one(self):
        reader = _Reader(
            values={
                "TOPSAILAI_LLM_ERROR_RECOVERY_MESSAGE": "continue",
                "TOPSAILAI_LLM_ERROR_RECOVERY_MAX_TIMES": True,
            },
            bools={"TOPSAILAI_LLM_ERROR_RECOVERY_ENABLED": True},
        )
        from topsailai.ai_base.llm_control.configuration import (
            get_llm_error_recovery_config,
        )

        _, _, max_times = get_llm_error_recovery_config(
            CATEGORY, env_reader=reader
        )
        self.assertEqual(max_times, 1)

    def test_unregistered_category_is_never_enabled(self):
        reader = _Reader(
            bools={"TOPSAILAI_LLM_ERROR_RECOVERY_ENABLED": True},
        )
        from topsailai.ai_base.llm_control.configuration import (
            get_llm_error_recovery_config,
        )

        enabled, _, _ = get_llm_error_recovery_config(
            "SomeOtherError", env_reader=reader
        )
        self.assertFalse(enabled)

    def test_registered_category_is_enabled_by_default(self):
        reader = _Reader()
        from topsailai.ai_base.llm_control.configuration import (
            get_llm_error_recovery_config,
        )

        enabled, message, max_times = get_llm_error_recovery_config(
            CATEGORY, env_reader=reader
        )
        self.assertTrue(enabled)
        self.assertEqual(message, "continue")
        self.assertEqual(max_times, 1)


if __name__ == "__main__":
    unittest.main()