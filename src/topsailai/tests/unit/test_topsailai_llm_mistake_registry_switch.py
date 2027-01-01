'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2027-01-01
  Purpose: Unit tests for the third LLM mistake switch (in-process registry).
'''

import os
import unittest
from unittest.mock import patch

from topsailai.ai_base.llm_control.llm_mistakes.base import init as mistakes_base


class _FakeEnvReader:
    """Minimal env reader double exposing ``check_bool``."""

    def __init__(self, value):
        self.value = value

    def check_bool(self, name, default=None):
        """Return the configured boolean value regardless of the name."""
        return self.value


class TestLlmMistakeRegistrySwitch(unittest.TestCase):
    """Switch for the in-process LLM mistake registry layer."""

    def setUp(self):
        """Reset the once-per-process skip log latch."""
        mistakes_base._llm_mistake_registry_skip_logged = False

    def test_enabled_by_default(self):
        """An unset variable keeps the registry layer enabled."""
        self.assertTrue(mistakes_base.is_llm_mistake_registry_enabled())

    def test_disabled_by_zero(self):
        """A zero value disables the registry layer."""
        with patch.dict(
            os.environ, {"TOPSAILAI_LLM_MISTAKE_REGISTRY_ENABLED": "0"}
        ):
            self.assertFalse(mistakes_base.is_llm_mistake_registry_enabled())

    def test_enabled_by_one(self):
        """A one value enables the registry layer."""
        with patch.dict(
            os.environ, {"TOPSAILAI_LLM_MISTAKE_REGISTRY_ENABLED": "1"}
        ):
            self.assertTrue(mistakes_base.is_llm_mistake_registry_enabled())

    def test_reader_parameter_is_used(self):
        """An injected reader decides the result instead of the environment."""
        self.assertTrue(
            mistakes_base.is_llm_mistake_registry_enabled(_FakeEnvReader(True))
        )
        self.assertFalse(
            mistakes_base.is_llm_mistake_registry_enabled(_FakeEnvReader(False))
        )

    def test_registry_runs_when_enabled(self):
        """A registered fixer rewrites the response while the switch is enabled."""
        fixer = lambda response, rsp_obj=None, **kwargs: "fixed"
        with patch.dict(mistakes_base.MISTAKES, {"fake_fixer": fixer}, clear=True):
            result = mistakes_base.check_or_fix_mistakes("raw")

        self.assertEqual(result, "fixed")

    def test_registry_skipped_when_disabled(self):
        """The response is returned unchanged and no fixer runs while disabled."""
        fixer = lambda response, rsp_obj=None, **kwargs: "fixed"
        with patch.dict(mistakes_base.MISTAKES, {"fake_fixer": fixer}, clear=True):
            with patch.dict(
                os.environ, {"TOPSAILAI_LLM_MISTAKE_REGISTRY_ENABLED": "0"}
            ):
                result = mistakes_base.check_or_fix_mistakes("raw")

        self.assertEqual(result, "raw")

    def test_skip_is_logged_once(self):
        """The skip warning is emitted once per process."""
        with patch.dict(
            os.environ, {"TOPSAILAI_LLM_MISTAKE_REGISTRY_ENABLED": "0"}
        ):
            with patch.object(mistakes_base.logger, "warning") as mock_warning:
                mistakes_base.check_or_fix_mistakes("a")
                mistakes_base.check_or_fix_mistakes("b")
                self.assertEqual(mock_warning.call_count, 1)


if __name__ == "__main__":
    unittest.main()
