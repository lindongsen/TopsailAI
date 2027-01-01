"""Unit tests for adopting a Hook recovery directive in the retry loop.

Author: DawsonLin
"""

import unittest
from unittest.mock import MagicMock, patch

from topsailai.ai_base.llm_control.exception import LLMSevereRepetitionError
from topsailai.hooks.result_contracts import HookDirective


class _AdoptedResult:
    """Minimal Hook Point result carrying an adopted directive."""

    def __init__(self, directive):
        self.adopted = directive


class TestAdoptErrorRecoveryRetry(unittest.TestCase):
    """The helper adopts only a directive that asks for a retry."""

    def test_returns_true_for_a_retry_directive(self):
        from topsailai.ai_base.llm_base import _adopt_error_recovery_retry

        result = _AdoptedResult(HookDirective(request_retry=True, reason="r"))
        with patch("topsailai.ai_base.llm_base.print_warning"), \
                patch("topsailai.ai_base.llm_base.logger"):
            self.assertTrue(
                _adopt_error_recovery_retry(
                    result, LLMSevereRepetitionError("bad")
                )
            )

    def test_returns_false_without_a_result(self):
        from topsailai.ai_base.llm_base import _adopt_error_recovery_retry

        self.assertFalse(
            _adopt_error_recovery_retry(None, LLMSevereRepetitionError("bad"))
        )

    def test_returns_false_without_an_adopted_directive(self):
        from topsailai.ai_base.llm_base import _adopt_error_recovery_retry

        self.assertFalse(
            _adopt_error_recovery_retry(
                _AdoptedResult(None), LLMSevereRepetitionError("bad")
            )
        )

    def test_returns_false_when_the_directive_does_not_request_retry(self):
        from topsailai.ai_base.llm_base import _adopt_error_recovery_retry

        result = _AdoptedResult(HookDirective(inject_message="x"))
        self.assertFalse(
            _adopt_error_recovery_retry(
                result, LLMSevereRepetitionError("bad")
            )
        )

    def test_returns_false_for_a_plain_object(self):
        from topsailai.ai_base.llm_base import _adopt_error_recovery_retry

        self.assertFalse(
            _adopt_error_recovery_retry(
                object(), LLMSevereRepetitionError("bad")
            )
        )


class TestChatAdoptsDirective(unittest.TestCase):
    """The retry loop retries once when a directive is adopted."""

    def _model(self):
        from topsailai.ai_base.llm_base import LLMModel

        model = LLMModel()
        model.models = []
        model.model = MagicMock()
        model.tokenStat = MagicMock()
        model.model_config = {"api_key": "test-key"}
        model.model_name = "test-model"
        model.temperature = 0.7
        model.max_tokens = 4096
        model.top_p = 1.0
        model.frequency_penalty = 0.0
        model.content_senders = []
        model.hooks = {}
        return model

    @patch("topsailai.ai_base.llm_base.time.sleep")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_adopted_directive_retries_once(self, mock_base_init, mock_sleep):
        """One adopted directive produces exactly one extra attempt."""
        model = self._model()
        model.call_llm_model = MagicMock(
            side_effect=LLMSevereRepetitionError("bad content")
        )
        model._record_llm_content_mistake = MagicMock()
        directive = HookDirective(request_retry=True, reason="recovery")
        # The real Module spends its budget on the first injection and then
        # returns nothing, so the second attempt must not retry again.
        with patch(
            "topsailai.ai_base.llm_base.hook__aibase__error__llm_chat_attempt",
            side_effect=[_AdoptedResult(directive), _AdoptedResult(None)],
        ), patch("topsailai.ai_base.llm_base.print_warning"), \
                patch("topsailai.ai_base.llm_base.logger"):
            with self.assertRaises(LLMSevereRepetitionError):
                model.chat([{"role": "user", "content": "hi"}])
        # The first attempt adopts the directive and retries; the second
        # attempt raises because the budget is spent.
        self.assertEqual(model.call_llm_model.call_count, 2)

    @patch("topsailai.ai_base.llm_base.time.sleep")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_no_directive_does_not_retry(self, mock_base_init, mock_sleep):
        """Without an adopted directive the verdict still fails immediately."""
        model = self._model()
        model.call_llm_model = MagicMock(
            side_effect=LLMSevereRepetitionError("bad content")
        )
        model._record_llm_content_mistake = MagicMock()
        with patch(
            "topsailai.ai_base.llm_base.hook__aibase__error__llm_chat_attempt",
            return_value=_AdoptedResult(None),
        ), patch("topsailai.ai_base.llm_base.print_warning"), \
                patch("topsailai.ai_base.llm_base.logger"):
            with self.assertRaises(LLMSevereRepetitionError):
                model.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(model.call_llm_model.call_count, 1)


if __name__ == "__main__":
    unittest.main()