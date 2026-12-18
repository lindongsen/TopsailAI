"""
Unit tests for ai_base/llm_base.py module.

This module contains unit tests for the LLMModel class which provides
OpenAI-compatible LLM interaction capabilities.
"""

import inspect
import json
import unittest
from unittest.mock import MagicMock, call, patch, PropertyMock

import openai

from topsailai.ai_base.llm_control.exception import (
    JsonError,
    LLMNullResponseError,
    LLMProviderBadRequestError,
    LLMProviderConnectionError,
    LLMProviderInternalServerError,
    LLMProviderRateLimitError,
    LLMProviderTimeoutError,
    LLMServiceSpecialResponseError,
    LLMSevereRepetitionError,
)
from topsailai.ai_base.llm_control.llm_retry import LLMRetryInteractionPolicy


def patch_llm_time(func):
    """Patch ``time`` inside ``llm_base`` only, never the global ``time`` module.

    ``llm_base`` uses ``import time``, so patching ``llm_base.time.sleep``
    replaces ``sleep`` on the shared global module: background worker loops of
    other modules then busy-spin and append to the mock call log without bound,
    which exhausted memory during a full-file run. The stand-in records sleep
    arguments into a list injected as the ``mock_sleep`` keyword and keeps the
    real ``monotonic`` so elapsed-time math still works.

    Delegates to the shared :func:`tests.unit.utils.time_recorder.module_time_patch`
    so this file and every other test use one implementation of the same idea.
    """
    from topsailai.ai_base import llm_base as llm_base_module
    from tests.unit.utils.time_recorder import module_time_patch

    return module_time_patch(llm_base_module)(func)


class TestLLMModelGetModelName(unittest.TestCase):

    def setUp(self):
        """Set up test fixtures."""
        self.default_model = "DeepSeek-V3.1-Terminus"

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.os.getenv")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_get_model_name_returns_env_value(self, mock_base_init, mock_logger, mock_getenv):
        """Test get_model_name returns value from OPENAI_MODEL env var."""
        mock_getenv.return_value = "gpt-4"
        
        from topsailai.ai_base.llm_base import LLMModel
        model = LLMModel()
        model.model_name = None
        
        result = model.get_model_name()
        
        mock_getenv.assert_called_with("OPENAI_MODEL", self.default_model)
        self.assertEqual(result, "gpt-4")

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.os.getenv")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_get_model_name_returns_default_when_env_empty(self, mock_base_init, mock_logger, mock_getenv):
        """Test get_model_name returns default when env var is not set."""
        mock_getenv.return_value = self.default_model
        
        from topsailai.ai_base.llm_base import LLMModel
        model = LLMModel()
        model.model_name = None
        
        result = model.get_model_name()
        
        self.assertEqual(result, self.default_model)


class TestLLMModelGetLLMModel(unittest.TestCase):
    """Test cases for pooled LLMModel client acquisition and ownership."""

    def setUp(self):
        """Set up test fixtures."""
        self.api_key = "test-api-key-123"
        self.api_base = "https://custom.api.endpoint.com/v1"

    @staticmethod
    def _make_handle():
        """Return a mock pooled handle with a chat completions resource."""
        handle = MagicMock()
        handle.client.chat.completions = MagicMock()
        return handle

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_get_llm_model_with_custom_credentials(
        self, mock_base_init, mock_logger, mock_acquire
    ):
        """Use explicit credentials and preserve the chat-resource contract."""
        from topsailai.ai_base.llm_base import LLMModel

        handle = self._make_handle()
        mock_acquire.return_value = handle
        model = LLMModel()
        model.model_name = "test-model"

        result = model.get_llm_model(api_key=self.api_key, api_base=self.api_base)

        config = mock_acquire.call_args.args[0]
        self.assertEqual(config.api_key, self.api_key)
        self.assertEqual(config.base_url, self.api_base)
        self.assertEqual(config.model, "test-model")
        self.assertIs(result, handle.client.chat.completions)

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_pool.openai_client_pool.os.getenv")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_get_llm_model_uses_env_defaults(
        self, mock_base_init, mock_getenv, mock_acquire
    ):
        """Resolve the existing environment defaults before pool acquisition."""
        mock_getenv.side_effect = lambda key, default=None: {
            "OPENAI_API_KEY": "env-key",
            "OPENAI_API_BASE": "https://env.example/v1",
        }.get(key, default)
        handle = self._make_handle()
        mock_acquire.return_value = handle

        from topsailai.ai_base.llm_base import LLMModel

        model = LLMModel()
        model.model_name = "test-model"
        result = model.get_llm_model()

        config = mock_acquire.call_args.args[0]
        self.assertEqual(config.api_key, "env-key")
        self.assertEqual(config.base_url, "https://env.example/v1")
        self.assertIs(result, handle.client.chat.completions)

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_release_helpers_are_owned_and_idempotent(
        self, mock_base_init, mock_acquire
    ):
        """Release one or all tracked handles without double releasing them."""
        from topsailai.ai_base.llm_base import LLMModel

        first_handle = self._make_handle()
        second_handle = self._make_handle()
        mock_acquire.side_effect = [first_handle, second_handle]
        model = LLMModel()
        model.model_name = "test-model"
        first_model = model.get_llm_model("key", "https://example.test/v1")
        model.get_llm_model("key", "https://example.test/v1")

        self.assertTrue(model.release_llm_model(first_model))
        self.assertFalse(model.release_llm_model(first_model))
        self.assertEqual(model.release_all_llm_models(), 1)
        self.assertEqual(model.release_all_llm_models(), 0)
        first_handle.release.assert_called_once_with()
        second_handle.release.assert_called_once_with()

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_exact_lease_snapshot_handles_shared_chat_resource(
        self, mock_base_init, mock_acquire
    ):
        """Release an old handle without releasing a new shared-client lease."""
        from topsailai.ai_base.llm_base import LLMModel

        shared_resource = MagicMock()
        old_handle = self._make_handle()
        new_handle = self._make_handle()
        old_handle.client.chat.completions = shared_resource
        new_handle.client.chat.completions = shared_resource
        mock_acquire.side_effect = [old_handle, new_handle]
        model = LLMModel()
        model.model_name = "test-model"

        model.get_llm_model("key", "https://example.test/v1")
        old_snapshot = model.snapshot_llm_model_leases()
        model.get_llm_model("key", "https://example.test/v1")
        released = model.release_llm_model_leases(old_snapshot)

        self.assertEqual(released, 1)
        self.assertEqual(model.snapshot_llm_model_leases(), (new_handle,))
        old_handle.release.assert_called_once_with()
        new_handle.release.assert_not_called()

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_replace_acquires_before_releasing_old_model(
        self, mock_base_init, mock_acquire
    ):
        """Release the old lease when replacement shares the same resource."""
        from topsailai.ai_base.llm_base import LLMModel

        events = []
        shared_resource = MagicMock()
        old_handle = self._make_handle()
        new_handle = self._make_handle()
        old_handle.client.chat.completions = shared_resource
        new_handle.client.chat.completions = shared_resource
        old_handle.release.side_effect = lambda: events.append("release-old")
        mock_acquire.return_value = old_handle
        model = LLMModel()
        model.model_name = "test-model"
        old_model = model.get_llm_model("old", "https://old.test/v1")
        mock_acquire.side_effect = lambda config: (
            events.append("acquire-new") or new_handle
        )

        new_model = model.replace_llm_model(
            old_model, api_key="new", api_base="https://new.test/v1"
        )

        self.assertIs(new_model, shared_resource)
        self.assertEqual(events, ["acquire-new", "release-old"])
        self.assertEqual(model.snapshot_llm_model_leases(), (new_handle,))
        new_handle.release.assert_not_called()

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_replace_acquire_failure_preserves_old_lease(
        self, mock_base_init, mock_acquire
    ):
        """Keep the old lease owned when replacement acquisition fails."""
        from topsailai.ai_base.llm_base import LLMModel

        old_handle = self._make_handle()
        mock_acquire.return_value = old_handle
        model = LLMModel()
        model.model_name = "test-model"
        old_model = model.get_llm_model("old", "https://old.test/v1")
        mock_acquire.side_effect = RuntimeError("acquire failed")

        with self.assertRaisesRegex(RuntimeError, "acquire failed"):
            model.replace_llm_model(
                old_model, api_key="new", api_base="https://new.test/v1"
            )

        self.assertEqual(model.snapshot_llm_model_leases(), (old_handle,))
        old_handle.release.assert_not_called()

    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_release_after_delegates_through_release_wrapper(self, mock_base_init):
        """Post-snapshot cleanup preserves the release wrapper seam."""
        from topsailai.ai_base.llm_base import LLMModel

        old_handle = self._make_handle()
        new_handle = self._make_handle()
        model = LLMModel()
        model._get_llm_model_handles().extend([
            (object(), old_handle),
            (object(), new_handle),
        ])
        model.release_llm_model_leases = MagicMock(return_value=1)

        result = model.release_llm_model_leases_after((old_handle,))

        self.assertEqual(result, 1)
        model.release_llm_model_leases.assert_called_once_with((new_handle,))

    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_release_all_composes_snapshot_and_release_wrappers(self, mock_base_init):
        """Release-all preserves the snapshot and release wrapper seams."""
        from topsailai.ai_base.llm_base import LLMModel

        snapshot = (self._make_handle(),)
        model = LLMModel()
        model.snapshot_llm_model_leases = MagicMock(return_value=snapshot)
        model.release_llm_model_leases = MagicMock(return_value=1)

        result = model.release_all_llm_models()

        self.assertEqual(result, 1)
        model.snapshot_llm_model_leases.assert_called_once_with()
        model.release_llm_model_leases.assert_called_once_with(snapshot)

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_ownership_uses_overridden_handle_list_seam(
        self, mock_base_init, mock_acquire
    ):
        """All registry ownership operations honor an overridden record list."""
        from topsailai.ai_base.llm_base import LLMModel

        records = []
        handle = self._make_handle()
        mock_acquire.return_value = handle
        model = LLMModel()
        model.model_name = "test-model"
        model._get_llm_model_handles = MagicMock(return_value=records)

        chat_model = model.get_llm_model("key", "https://example.test/v1")

        self.assertEqual(records, [(chat_model, handle)])
        self.assertEqual(model.snapshot_llm_model_leases(), (handle,))
        self.assertTrue(model.release_llm_model(chat_model))
        self.assertEqual(records, [])
        handle.release.assert_called_once_with()

    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_lifecycle_compatibility_methods_remain_defined_on_llm_model(
        self, mock_base_init
    ):
        """Existing class-level lifecycle patch and introspection seams remain."""
        from topsailai.ai_base.llm_base import LLMModel

        expected_methods = {
            "_get_llm_model_handles",
            "_get_llm_model_handle_registry",
            "snapshot_llm_model_leases",
            "release_llm_model_leases",
            "release_llm_model_leases_after",
            "release_llm_model",
            "release_all_llm_models",
            "_find_llm_model_handle",
        }

        self.assertTrue(expected_methods.issubset(LLMModel.__dict__))

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_get_llm_model_uses_provider_neutral_registration_seam(
        self, mock_base_init, mock_acquire
    ):
        """OpenAI acquisition registers ownership without registry internals."""
        from topsailai.ai_base.llm_base import LLMModel

        handle = self._make_handle()
        mock_acquire.return_value = handle
        model = LLMModel()
        model.model_name = "test-model"
        model._register_llm_model_handle = MagicMock()

        result = model.get_llm_model("key", "https://example.test/v1")

        self.assertIs(result, handle.client.chat.completions)
        model._register_llm_model_handle.assert_called_once_with(result, handle)


class TestLLMModelResponseCompatibility(unittest.TestCase):
    """Verify response helpers retain their established public seams."""

    def test_response_methods_remain_direct_with_exact_signatures(self):
        """Response helper introspection and class-patch seams remain stable."""
        from topsailai.ai_base.llm_base import LLMModel

        expected_signatures = {
            "get_response_usage": "(self, response) -> 'CompletionUsage'",
            "_return_chat_response": (
                "(self, rsp_obj, rsp_content, messages, for_raw=False, "
                "for_response=False)"
            ),
        }

        for method_name, expected_signature in expected_signatures.items():
            self.assertIn(method_name, LLMModel.__dict__)
            self.assertEqual(
                str(inspect.signature(LLMModel.__dict__[method_name])),
                expected_signature,
            )

    @patch(
        "topsailai.ai_base.llm_control.base_class."
        "LLMModelBase._return_chat_response_with_adapters"
    )
    def test_return_chat_response_delegates_to_shared_algorithm(self, shared_return):
        """The direct compatibility method remains a thin adapter wrapper."""
        from topsailai.ai_base import llm_base

        response = object()
        messages = [{"role": "user", "content": "hello"}]
        shared_return.return_value = "formatted"

        result = llm_base.LLMModel.__new__(llm_base.LLMModel)._return_chat_response(
            response, "answer", messages, for_response=True
        )

        self.assertEqual(result, "formatted")
        shared_return.assert_called_once()
        args, kwargs = shared_return.call_args
        self.assertEqual(args, (response, "answer", messages))
        self.assertFalse(kwargs["for_raw"])
        self.assertTrue(kwargs["for_response"])
        self.assertIs(kwargs["get_agent_object_fn"], llm_base.get_agent_object)
        self.assertIs(kwargs["hook_execute_fn"], llm_base.hook_execute)
        self.assertIs(kwargs["format_response_fn"], llm_base.format_response)

    @patch("topsailai.ai_base.llm_base.format_response")
    def test_legacy_format_response_patch_intercepts_real_response_path(
        self, mock_format_response
    ):
        """The historical llm_base formatter patch controls real responses."""
        from topsailai.ai_base.llm_base import LLMModel

        response = object()
        messages = [{"role": "user", "content": "hello"}]
        mock_format_response.return_value = "formatted"

        result = LLMModel.__new__(LLMModel)._return_chat_response(
            response, "answer", messages
        )

        self.assertEqual(result, "formatted")
        mock_format_response.assert_called_once_with(
            "answer", response, messages=messages
        )

    @patch("topsailai.ai_base.llm_base.get_agent_object", return_value=object())
    @patch("topsailai.ai_base.llm_base.hook_execute", return_value="hooked")
    @patch("topsailai.ai_base.llm_base.format_response", return_value="formatted")
    def test_legacy_hook_execute_patch_intercepts_real_response_path(
        self, mock_format_response, mock_hook_execute, mock_get_agent_object
    ):
        """The historical llm_base hook patch controls agent responses."""
        from topsailai.ai_base.llm_base import LLMModel

        response = object()
        messages = [{"role": "user", "content": "hello"}]

        result = LLMModel.__new__(LLMModel)._return_chat_response(
            response, "answer", messages
        )

        self.assertEqual(result, "formatted")
        mock_get_agent_object.assert_called_once_with()
        mock_hook_execute.assert_called_once_with(
            "TOPSAILAI_HOOK_AFTER_LLM_RESPONSE", "answer"
        )
        mock_format_response.assert_called_once_with(
            "hooked", response, messages=messages
        )

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    def test_class_truncation_patch_intercepts_real_event_path(
        self, mock_env_tool, mock_record_event
    ):
        """The direct class truncation seam controls recorded event payloads."""
        from topsailai.ai_base.llm_base import LLMModel

        model = LLMModel.__new__(LLMModel)
        model._get_llm_response_event_message = MagicMock(
            return_value=MagicMock(content="answer", tool_calls=None)
        )
        model._get_llm_response_event_model_name = MagicMock(
            return_value="test-model"
        )
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = [True, False]
        mock_env_tool.EnvReaderInstance.get.return_value = 100
        bounded_payload = {"_truncated": True}

        with patch.object(
            LLMModel, "_truncate_event_payload", return_value=bounded_payload
        ) as truncate:
            model._record_llm_response_event(object())

        truncate.assert_called_once()
        mock_record_event.assert_called_once_with(
            "llm.response.raw",
            payload=bounded_payload,
            source="ai_base.llm_base",
        )


class TestLLMModelCallLLMModel(unittest.TestCase):
    """Test cases for LLMModel.call_llm_model method."""

    def setUp(self):
        """Set up test fixtures."""
        self.messages = [{"role": "user", "content": "Hello"}]
        self.tools = [{"type": "function", "function": {"name": "test_tool"}}]

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
        from topsailai.ai_base.llm_base import LLMModel
        model = LLMModel()
        model.models = []
        model.model = MagicMock()
        model.tokenStat = MagicMock()
        model.llm_request_stat = MagicMock()
        model.model_config = {"api_key": "test-key"}
        model.model_name = "test-model"
        model.temperature = 0.7
        model.max_tokens = 4096
        model.top_p = 1.0
        model.frequency_penalty = 0.0
        model.content_senders = []
        model.hooks = {}
        return model

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_returns_response(self, mock_base_init, mock_logger, mock_get_msg, mock_format):
        """Test call_llm_model returns tuple of response and content."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Test response"
        
        mock_get_msg.return_value = MagicMock(content="Test response")
        mock_format.return_value = ["formatted", "response"]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.call_llm_model(self.messages)
        
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1], "Test response")

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_with_tools(self, mock_base_init, mock_logger, mock_get_msg, mock_format):
        """Test call_llm_model passes tools to chat model."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Response with tools"
        
        mock_get_msg.return_value = MagicMock(content="Response with tools")
        mock_format.return_value = ["formatted"]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        model.call_llm_model(self.messages, tools=self.tools, tool_choice="required")
        
        call_kwargs = model.model.create.call_args[1]
        self.assertIn("tools", call_kwargs)
        self.assertEqual(call_kwargs["tools"], self.tools)

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_adds_tokens(self, mock_base_init, mock_logger, mock_get_msg, mock_format):
        """Finalize usage before output and print statistics after the response."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Token test"

        mock_get_msg.return_value = MagicMock(content="Token test")
        mock_format.return_value = ["formatted"]

        events = []
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        model.tokenStat.finalize_usage.side_effect = (
            lambda usage, ticket, completion_text: events.append("finalize")
        )
        model.send_content = MagicMock(side_effect=lambda content: events.append("response"))
        model.tokenStat.print_token_stat.side_effect = lambda: events.append("print")

        model.call_llm_model(self.messages)

        model.tokenStat.add_msgs.assert_called_once()
        model.tokenStat.finalize_usage.assert_called_once_with(
            model.get_response_usage(mock_response),
            model.tokenStat.add_msgs.return_value,
            "Token test",
        )
        model.tokenStat.print_token_stat.assert_called_once()
        self.assertEqual(events, ["finalize", "response", "print"])


class TestLLMModelCallLLMModelByStream(unittest.TestCase):
    """Test cases for LLMModel.call_llm_model_by_stream method."""

    def setUp(self):
        """Set up test fixtures."""
        self.messages = [{"role": "user", "content": "Stream test"}]

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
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

    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_warns_on_slow_create(
        self, mock_base_init, mock_print_warning, mock_env_tool
    ):
        """Test that a blocking chat_model.create() triggers the first-byte warning."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.1
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False

        def slow_create(*args, **kwargs):
            time.sleep(0.2)
            mock_chunk = MagicMock()
            mock_chunk.choices = [MagicMock()]
            mock_chunk.choices[0].delta.content = "Hello"
            mock_chunk.choices[0].delta.tool_calls = None
            return iter([mock_chunk])

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        result = model.call_llm_model_by_stream(self.messages)

        self.assertIsInstance(result, tuple)
        self.assertEqual(result[1], "Hello")
        mock_print_warning.assert_called_once()
        warning_msg = mock_print_warning.call_args[0][0]
        self.assertIn("LLM Service", warning_msg)
        self.assertIn("first byte timeout threshold reached/exceeded", warning_msg)
        self.assertIn("0.1s", warning_msg)

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_yields_chunks(self, mock_base_init, mock_logger):
        """Test streaming response yields content chunks."""
        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = "Hello "
        mock_chunk1.choices[0].delta.tool_calls = None
        mock_chunk1.usage = None

        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = "World"
        mock_chunk2.choices[0].delta.tool_calls = None
        mock_chunk2.usage = None

        mock_response = iter([mock_chunk1, mock_chunk2])
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.call_llm_model_by_stream(self.messages)
        
        self.assertIsInstance(result, tuple)
        self.assertEqual(result[1], "Hello World")
        model.tokenStat.finalize_usage.assert_called_once_with(
            None,
            model.tokenStat.add_msgs.return_value,
            "Hello World",
        )

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_stream_usage_logs_explicit_cached_tokens_zero(
        self, mock_base_init, mock_logger
    ):
        """Log when a streaming usage chunk explicitly reports zero cached tokens."""
        from openai.types.completion_usage import CompletionUsage, PromptTokensDetails

        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Hello"
        mock_chunk.choices[0].delta.tool_calls = None
        mock_chunk.usage = CompletionUsage(
            completion_tokens=1,
            prompt_tokens=2,
            total_tokens=3,
            prompt_tokens_details=PromptTokensDetails(cached_tokens=0),
        )

        model = self._create_mock_model()
        model.model.create.return_value = iter([mock_chunk])

        model.call_llm_model_by_stream(self.messages)

        mock_logger.debug.assert_any_call(
            "stream usage chunk: has_usage=%s has_prompt_tokens_details=%s cached_tokens=%r",
            True,
            True,
            0,
        )
        mock_logger.debug.assert_any_call(
            "final streaming usage before TokenStat: prompt_tokens=%r completion_tokens=%r "
            "cached_tokens=%r usage_chunks=%s prompt_details_chunks=%s "
            "cached_value_chunks=%s",
            2,
            1,
            0,
            1,
            1,
            1,
        )
        mock_logger.warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_stream_usage_logs_missing_prompt_token_details(
        self, mock_base_init, mock_logger
    ):
        """Log when streaming usage omits prompt token details."""
        from openai.types.completion_usage import CompletionUsage

        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Hello"
        mock_chunk.choices[0].delta.tool_calls = None
        mock_chunk.usage = CompletionUsage(
            completion_tokens=1,
            prompt_tokens=2,
            total_tokens=3,
            prompt_tokens_details=None,
        )

        model = self._create_mock_model()
        model.model.create.return_value = iter([mock_chunk])

        model.call_llm_model_by_stream(self.messages)

        mock_logger.debug.assert_any_call(
            "stream usage chunk: has_usage=%s has_prompt_tokens_details=%s cached_tokens=%r",
            True,
            False,
            None,
        )
        mock_logger.debug.assert_any_call(
            "final streaming usage before TokenStat: prompt_tokens=%r completion_tokens=%r "
            "cached_tokens=%r usage_chunks=%s prompt_details_chunks=%s "
            "cached_value_chunks=%s",
            2,
            1,
            None,
            1,
            0,
            0,
        )
        mock_logger.warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_stream_usage_preserves_none_cached_tokens(
        self, mock_base_init, mock_logger
    ):
        """Preserve a valid streaming usage snapshot with unknown cache details."""
        from openai.types.completion_usage import CompletionUsage, PromptTokensDetails

        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Hello"
        mock_chunk.choices[0].delta.tool_calls = None
        mock_chunk.usage = CompletionUsage(
            completion_tokens=1,
            prompt_tokens=2,
            total_tokens=3,
            prompt_tokens_details=PromptTokensDetails(cached_tokens=None),
        )

        model = self._create_mock_model()
        model.model.create.return_value = iter([mock_chunk])

        model.call_llm_model_by_stream(self.messages)

        mock_logger.debug.assert_any_call(
            "final streaming usage before TokenStat: prompt_tokens=%r completion_tokens=%r "
            "cached_tokens=%r usage_chunks=%s prompt_details_chunks=%s "
            "cached_value_chunks=%s",
            2,
            1,
            None,
            1,
            1,
            0,
        )
        passed_usage = model.tokenStat.finalize_usage.call_args.args[0]
        self.assertEqual(passed_usage.prompt_tokens, 2)
        self.assertIsNone(passed_usage.prompt_tokens_details.cached_tokens)
        mock_logger.warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_records_first_byte(
        self, mock_base_init, mock_logger
    ):
        """Test streaming response records first-byte timing in tokenStat."""
        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = "Hello "
        mock_chunk1.choices[0].delta.tool_calls = None

        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = "World"
        mock_chunk2.choices[0].delta.tool_calls = None

        mock_response = iter([mock_chunk1, mock_chunk2])

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        result = model.call_llm_model_by_stream(self.messages)

        self.assertIsInstance(result, tuple)
        self.assertEqual(result[1], "Hello World")
        model.tokenStat.add_first_byte.assert_called_once()
        first_byte_arg = model.tokenStat.add_first_byte.call_args[0][0]
        self.assertIsInstance(first_byte_arg, float)
        self.assertGreaterEqual(first_byte_arg, 0.0)

    @patch("topsailai.ai_base.llm_base.time.monotonic")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_first_byte_unit_is_milliseconds(
        self, mock_base_init, mock_monotonic
    ):
        """Test that first-byte timing passed to tokenStat is in milliseconds."""
        # Sequence of monotonic timestamps seen by the streaming path for a
        # single-chunk response with no timeout:
        #   1. _create_with_first_byte_timeout start_time
        #   2. _create_with_first_byte_timeout elapsed
        #   3. call_llm_model_by_stream stream_start_time
        #   4. iter_stream_with_first_byte_timeout start_time
        #   5. iter_stream_with_first_byte_timeout elapsed before first chunk
        #   6. first_byte_ms computation (1.5s after stream_start_time)
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.0, 0.0, 1.5]

        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Hello"
        mock_chunk.choices[0].delta.tool_calls = None

        model = self._create_mock_model()
        model.model.create.return_value = iter([mock_chunk])

        result = model.call_llm_model_by_stream(self.messages)

        self.assertIsInstance(result, tuple)
        self.assertEqual(result[1], "Hello")
        model.tokenStat.add_first_byte.assert_called_once()
        first_byte_arg = model.tokenStat.add_first_byte.call_args[0][0]
        self.assertIsInstance(first_byte_arg, float)
        self.assertAlmostEqual(first_byte_arg, 1500.0, delta=1.0)

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_handles_tool_calls(self, mock_base_init, mock_logger):
        """Test streaming response handles tool calls correctly."""
        mock_function = MagicMock()
        mock_function.name = "test_func"
        mock_function.arguments = '{"arg": "value"}'
        
        mock_tool_call = MagicMock()
        mock_tool_call.index = 0
        mock_tool_call.id = "call_123"
        mock_tool_call.function = mock_function
        
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = ""
        mock_chunk.choices[0].delta.tool_calls = [mock_tool_call]
        
        mock_response = iter([mock_chunk])
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.call_llm_model_by_stream(self.messages)
        
        self.assertIsInstance(result, tuple)

    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_debug_mode(self, mock_base_init, mock_logger, mock_env_tool):
        """Test streaming respects debug mode setting."""
        mock_env_tool.is_debug_mode.return_value = True
        mock_env_tool.EnvReaderInstance.get.return_value = 180
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False
        
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Debug test"
        mock_chunk.choices[0].delta.tool_calls = None
        
        mock_response = iter([mock_chunk])
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.call_llm_model_by_stream(self.messages)
        
        self.assertEqual(result[1], "Debug test")

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_multiple_tool_calls(self, mock_base_init, mock_logger):
        """Test streaming handles multiple tool calls."""
        mock_function1 = MagicMock()
        mock_function1.name = "func1"
        mock_function1.arguments = '{"key1":'
        
        mock_tool_call1 = MagicMock()
        mock_tool_call1.index = 0
        mock_tool_call1.id = "call_1"
        mock_tool_call1.function = mock_function1
        
        mock_function2 = MagicMock()
        mock_function2.name = "func1"
        mock_function2.arguments = '"value1"}'
        
        mock_tool_call2 = MagicMock()
        mock_tool_call2.index = 0
        mock_tool_call2.id = None
        mock_tool_call2.function = mock_function2
        
        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = ""
        mock_chunk1.choices[0].delta.tool_calls = [mock_tool_call1]
        
        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = ""
        mock_chunk2.choices[0].delta.tool_calls = [mock_tool_call2]
        
        mock_response = iter([mock_chunk1, mock_chunk2])
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.call_llm_model_by_stream(self.messages)
        
        self.assertIsInstance(result, tuple)

    @patch(
        "topsailai.ai_base.llm_base._iter_with_first_byte_timeout"
    )
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_timeout_remains_class_level_composition_wrapper(
        self, mock_base_init, mock_timeout_helper
    ):
        """Delegate through the class-level seam with provider callbacks."""
        from topsailai.ai_base.llm_base import LLMModel

        stream = object()
        model = self._create_mock_model()
        model._log_first_byte_timeout = MagicMock()
        model._make_first_byte_timeout_error = MagicMock()
        mock_timeout_helper.return_value = iter(("chunk",))

        result = list(
            model.iter_stream_with_first_byte_timeout(
                stream,
                first_byte_timeout=7,
                raise_on_timeout=True,
                create_timed_out=True,
            )
        )

        self.assertIn("iter_stream_with_first_byte_timeout", LLMModel.__dict__)
        self.assertEqual(result, ["chunk"])
        mock_timeout_helper.assert_called_once_with(
            stream,
            7,
            True,
            True,
            on_timeout=model._log_first_byte_timeout,
            make_timeout_error=model._make_first_byte_timeout_error,
        )

    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_with_first_byte_timeout_logs_warning_on_slow_first_byte(
        self, mock_base_init, mock_print_warning
    ):
        """Test that a blocking first byte triggers a warning and stops iteration."""
        import threading

        def blocking_stream():
            # Block longer than the short timeout used in the test.
            threading.Event().wait(10)
            yield MagicMock()

        model = self._create_mock_model()
        result = list(model.iter_stream_with_first_byte_timeout(blocking_stream(), 0.1))

        self.assertEqual(result, [])
        mock_print_warning.assert_called_once()
        warning_msg = mock_print_warning.call_args[0][0]
        self.assertIn("0.1s", warning_msg)

    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_with_first_byte_timeout_no_warning_on_fast_first_byte(
        self, mock_base_init, mock_print_warning
    ):
        """Test that a fast first byte yields chunks without warning."""
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Hello"
        mock_chunk.choices[0].delta.tool_calls = None

        model = self._create_mock_model()
        result = list(model.iter_stream_with_first_byte_timeout(iter([mock_chunk]), 180))

        self.assertEqual(result, [mock_chunk])
        mock_print_warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_with_first_byte_timeout_empty_stream(
        self, mock_base_init, mock_print_warning
    ):
        """Test that an empty stream does not log a warning."""
        model = self._create_mock_model()
        result = list(model.iter_stream_with_first_byte_timeout(iter([]), 180))

        self.assertEqual(result, [])
        mock_print_warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_with_first_byte_timeout_raises_when_configured(
        self, mock_base_init, mock_print_warning
    ):
        """Test that a blocking first byte raises APITimeoutError when enabled."""
        import openai
        import threading

        def blocking_stream():
            threading.Event().wait(10)
            yield MagicMock()

        model = self._create_mock_model()
        with self.assertRaises(LLMProviderTimeoutError) as ctx:
            list(model.iter_stream_with_first_byte_timeout(blocking_stream(), 0.1, raise_on_timeout=True))

        self.assertIn("First byte timeout", str(ctx.exception))
        mock_print_warning.assert_called_once()

    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_with_first_byte_timeout_disabled_when_zero(
        self, mock_base_init, mock_print_warning
    ):
        """Test that timeout=0 disables the first-byte check."""
        import threading

        ready = threading.Event()

        def slow_stream():
            ready.wait(0.05)
            yield MagicMock()

        model = self._create_mock_model()
        result = list(model.iter_stream_with_first_byte_timeout(slow_stream(), 0))

        self.assertEqual(len(result), 1)
        mock_print_warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_iter_stream_with_first_byte_timeout_only_applies_to_first_chunk(
        self, mock_base_init, mock_print_warning
    ):
        """Test that only the first chunk is subject to timeout."""
        import threading

        mock_chunk1 = MagicMock()
        mock_chunk2 = MagicMock()
        yielded_second = threading.Event()

        def slow_after_first():
            yield mock_chunk1
            yielded_second.wait(10)
            yield mock_chunk2

        # Release the second chunk after a short delay. The delay is longer
        # than the first-byte timeout, so if the wrapper applied a timeout to
        # every chunk it would raise; it should not.
        threading.Timer(0.2, yielded_second.set).start()

        model = self._create_mock_model()
        result = list(model.iter_stream_with_first_byte_timeout(slow_after_first(), 0.1))

        self.assertEqual(result, [mock_chunk1, mock_chunk2])
        mock_print_warning.assert_not_called()



    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_raises_on_slow_create_when_configured(
        self, mock_base_init, mock_env_tool
    ):
        """Test that a blocking chat_model.create() raises when raise flag is enabled."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.1
        mock_env_tool.EnvReaderInstance.check_bool.return_value = True

        def slow_create(*args, **kwargs):
            time.sleep(0.2)
            mock_chunk = MagicMock()
            mock_chunk.choices = [MagicMock()]
            mock_chunk.choices[0].delta.content = "Hello"
            mock_chunk.choices[0].delta.tool_calls = None
            return iter([mock_chunk])

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        with self.assertRaises(LLMProviderTimeoutError) as ctx:
            model.call_llm_model_by_stream(self.messages)

        self.assertIn("First byte timeout", str(ctx.exception))

    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_warns_on_slow_create(
        self, mock_base_init, mock_print_warning, mock_env_tool
    ):
        """Test that non-streaming call_llm_model warns on slow first byte."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.1
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False

        def slow_create(*args, **kwargs):
            time.sleep(0.2)
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = "Hello"
            mock_response.choices[0].message.tool_calls = None
            return mock_response

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        result = model.call_llm_model(self.messages)

        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1], "Hello")
        mock_print_warning.assert_called_once()
        warning_msg = mock_print_warning.call_args[0][0]
        self.assertIn("LLM Service", warning_msg)
        self.assertIn("first byte timeout threshold reached/exceeded", warning_msg)
        self.assertIn("elapsed", warning_msg)
        self.assertIn(">= threshold", warning_msg)

    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_raises_on_slow_create_when_configured(
        self, mock_base_init, mock_env_tool
    ):
        """Test that non-streaming call_llm_model raises on slow first byte."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.1
        mock_env_tool.EnvReaderInstance.check_bool.return_value = True

        def slow_create(*args, **kwargs):
            time.sleep(0.2)
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = "Hello"
            mock_response.choices[0].message.tool_calls = None
            return mock_response

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        with self.assertRaises(LLMProviderTimeoutError) as ctx:
            model.call_llm_model(self.messages)

        self.assertIn("First byte timeout", str(ctx.exception))

    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_first_byte_timeout_float_value_parsed(
        self, mock_base_init, mock_print_warning, mock_env_tool
    ):
        """Test that float timeout values are accepted and parsed."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.05
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False

        def slow_create(*args, **kwargs):
            time.sleep(0.1)
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = "Hello"
            mock_response.choices[0].message.tool_calls = None
            return mock_response

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        model.call_llm_model(self.messages)

        mock_print_warning.assert_called_once()
        warning_msg = mock_print_warning.call_args[0][0]
        self.assertIn("0.05s", warning_msg)
    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_first_byte_timeout_log_wording_at_threshold(
        self, mock_base_init, mock_print_warning, mock_env_tool
    ):
        """Test warning wording when first byte reaches/exceeds the threshold."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.1
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False

        def slow_create(*args, **kwargs):
            time.sleep(0.15)
            mock_response = MagicMock()
            mock_response.choices = [MagicMock()]
            mock_response.choices[0].message.content = "Hello"
            mock_response.choices[0].message.tool_calls = None
            return mock_response

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        model.call_llm_model(self.messages)

        mock_print_warning.assert_called_once()
        warning_msg = mock_print_warning.call_args[0][0]
        self.assertIn("LLM Service", warning_msg)
        self.assertIn("first byte timeout threshold reached/exceeded", warning_msg)
        self.assertIn("elapsed", warning_msg)
        self.assertIn(">= threshold", warning_msg)
        self.assertIn("0.1s", warning_msg)
    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_first_byte_timeout_invalid_value_falls_back_to_default(
        self, mock_base_init, mock_print_warning, mock_env_tool
    ):
        """Test that invalid env value falls back to default 180."""

        mock_env_tool.EnvReaderInstance.get.side_effect = lambda name, default=None, formatter=None: default
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False

        model = self._create_mock_model()
        model.model.create.return_value.choices = [MagicMock()]
        model.model.create.return_value.choices[0].message.content = "Hello"
        model.model.create.return_value.choices[0].message.tool_calls = None

        model.call_llm_model(self.messages)

        mock_print_warning.assert_not_called()

    @patch("topsailai.ai_base.llm_base.env_tool")
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_call_llm_model_by_stream_no_double_warning(
        self, mock_base_init, mock_print_warning, mock_env_tool
    ):
        """Test that a slow create does not warn again when the first chunk arrives."""
        import time

        mock_env_tool.EnvReaderInstance.get.return_value = 0.05
        mock_env_tool.EnvReaderInstance.check_bool.return_value = False

        def slow_create(*args, **kwargs):
            time.sleep(0.1)
            mock_chunk = MagicMock()
            mock_chunk.choices = [MagicMock()]
            mock_chunk.choices[0].delta.content = "Hello"
            mock_chunk.choices[0].delta.tool_calls = None
            return iter([mock_chunk])

        model = self._create_mock_model()
        model.model.create.side_effect = slow_create

        model.call_llm_model_by_stream(self.messages)

        mock_print_warning.assert_called_once()


class TestLLMModelFirstByteTimeoutCompatibility(unittest.TestCase):
    """Protect established first-byte timeout class-level seams."""

    def test_methods_remain_directly_defined_with_exact_signatures(self):
        """All established methods remain visible with unchanged signatures."""
        from topsailai.ai_base.llm_base import LLMModel

        expected_signatures = {
            "_get_first_byte_timeout_config": "(self)",
            "_make_first_byte_timeout_error": "(self, first_byte_timeout)",
            "_log_first_byte_timeout": "(self, elapsed, first_byte_timeout)",
            "_create_with_first_byte_timeout": (
                "(self, messages, tools=None, tool_choice='auto', stream=False, "
                "first_byte_timeout=180, raise_on_timeout=False)"
            ),
            "iter_stream_with_first_byte_timeout": (
                "(self, stream, first_byte_timeout=180, raise_on_timeout=False, "
                "create_timed_out=False)"
            ),
        }

        for method_name, expected_signature in expected_signatures.items():
            self.assertIn(method_name, LLMModel.__dict__)
            self.assertEqual(
                str(inspect.signature(LLMModel.__dict__[method_name])),
                expected_signature,
            )

    @patch("topsailai.ai_base.llm_base.env_tool")
    def test_configuration_wrapper_keeps_llm_base_env_patch_seam(self, env_tool):
        """The llm_base env global still controls first-byte configuration."""
        from topsailai.ai_base.llm_base import LLMModel

        env_tool.EnvReaderInstance.get.return_value = 2.5
        env_tool.EnvReaderInstance.check_bool.return_value = True

        result = LLMModel.__new__(LLMModel)._get_first_byte_timeout_config()

        self.assertEqual(result, (2.5, True))
        env_tool.EnvReaderInstance.get.assert_called_once_with(
            "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT", default=180, formatter=float
        )
        env_tool.EnvReaderInstance.check_bool.assert_called_once_with(
            "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT_RAISE", default=False
        )

    def test_non_stream_call_path_uses_patchable_create_wrapper(self):
        """A class patch intercepts the concrete non-stream create call path."""
        from topsailai.ai_base.llm_base import LLMModel

        model = LLMModel.__new__(LLMModel)
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = "answer"
        model.tokenStat = MagicMock()
        model.get_response_usage = MagicMock(return_value=None)
        model.fix_response_content = MagicMock(return_value="answer")
        model.check_response_content = MagicMock()
        model.send_content = MagicMock()
        model._record_llm_response_event = MagicMock()
        model._get_first_byte_timeout_config = MagicMock(return_value=(3, True))

        with patch.object(
            LLMModel, "_create_with_first_byte_timeout", return_value=response
        ) as create:
            result = LLMModel.call_llm_model.__wrapped__.__wrapped__(model, [])

        self.assertEqual(result, (response, "answer"))
        create.assert_called_once_with(
            [],
            tools=None,
            tool_choice="auto",
            stream=False,
            first_byte_timeout=3,
            raise_on_timeout=True,
        )

    def test_stream_call_path_uses_patchable_timeout_wrappers(self):
        """Class patches intercept create and first-item stream call paths."""
        from topsailai.ai_base.llm_base import LLMModel

        model = LLMModel.__new__(LLMModel)
        model.tokenStat = MagicMock()
        model.content_senders = []
        model._record_llm_response_event = MagicMock()
        model._get_first_byte_timeout_config = MagicMock(return_value=(4, False))
        model._iter_stream_for_request_timing = MagicMock(return_value=iter(()))
        model.fix_response_content = MagicMock(return_value="")
        model.check_response_content = MagicMock()

        with patch.object(
            LLMModel,
            "_create_with_first_byte_timeout",
            return_value=(object(), True),
        ) as create, patch.object(
            LLMModel,
            "iter_stream_with_first_byte_timeout",
            return_value=iter(()),
        ) as iterate:
            result = LLMModel.call_llm_model_by_stream.__wrapped__.__wrapped__(
                model, []
            )

        self.assertEqual(result[1], "")
        create.assert_called_once_with(
            [],
            tools=None,
            tool_choice="auto",
            stream=True,
            first_byte_timeout=4,
            raise_on_timeout=False,
        )
        iterate.assert_called_once()
        self.assertEqual(iterate.call_args.args[1], 4)
        self.assertEqual(iterate.call_args.kwargs, {
            "raise_on_timeout": False,
            "create_timed_out": True,
        })

class TestLLMModelChat(unittest.TestCase):
    """Test cases for LLMModel.chat method."""
    def setUp(self):
        """Set up test fixtures."""
        self.messages = [{"role": "user", "content": "Chat test"}]

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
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

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_content_failures_count_once_per_attempt(
        self, mock_base_init, mock_sleep
    ):
        """Each approved failed-attempt class records one content mistake."""
        for error_type in (
            JsonError,
            LLMNullResponseError,
            LLMServiceSpecialResponseError,
            LLMSevereRepetitionError,
        ):
            with self.subTest(error_type=error_type):
                model = self._create_mock_model()
                model.call_llm_model = MagicMock(
                    side_effect=error_type("bad content")
                )
                model._record_llm_content_mistake = MagicMock()
                with self.assertRaises(Exception):
                    model.chat(self.messages)
                self.assertEqual(
                    model._record_llm_content_mistake.call_count,
                    model.call_llm_model.call_count,
                )

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_non_content_failures_do_not_count_as_content_mistakes(
        self, mock_base_init, mock_sleep
    ):
        """Local and provider transport failures stay outside content metrics."""
        for error in (
            TypeError("local bug"),
            LLMProviderRateLimitError("limited"),
            LLMProviderInternalServerError("server"),
            LLMProviderTimeoutError("timeout"),
        ):
            model = self._create_mock_model()
            model.call_llm_model = MagicMock(side_effect=error)
            model._record_llm_content_mistake = MagicMock()
            with self.assertRaises(Exception):
                model.chat(self.messages)
            model._record_llm_content_mistake.assert_not_called()

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_returns_formatted_response(self, mock_base_init, mock_logger, mock_format):
        """Test chat returns formatted response."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Chat response"
        
        mock_format.return_value = ["formatted", "response"]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages)
        
        self.assertEqual(result, ["formatted", "response"])

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_with_for_raw_returns_raw_content(self, mock_base_init, mock_logger):
        """Test chat with for_raw=True returns raw content."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Raw content"
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages, for_raw=True)
        
        self.assertEqual(result, "Raw content")

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_with_for_response_returns_tuple(self, mock_base_init, mock_logger, mock_format):
        """Test chat with for_response=True returns tuple."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Response tuple"
        
        mock_format.return_value = ["formatted"]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages, for_response=True)
        
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_raises_on_empty_response(self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """Test chat raises Exception after max retries on empty response.
        
        Note: TypeError from empty response is caught and retried.
        After max retries, it raises Exception.
        """
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = ""
        
        # Always return empty (triggers TypeError which is caught and retried)
        mock_format.return_value = []
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        # After max retries, should raise Exception
        with self.assertRaises(Exception) as context:
            model.chat(self.messages)
        
        self.assertIn("failed", str(context.exception))

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_with_streaming(self, mock_base_init, mock_logger, mock_format):
        """Test chat with for_stream=True uses streaming."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].delta = MagicMock()
        mock_response.choices[0].delta.content = "Streamed content"
        mock_response.choices[0].delta.tool_calls = None
        
        mock_format.return_value = ["streamed"]
        
        model = self._create_mock_model()
        model.model.create.return_value = iter([mock_response])
        
        result = model.chat(self.messages, for_stream=True)
        
        self.assertEqual(result, ["streamed"])

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_handles_json_error(self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """Test chat handles JsonError and retries."""
        from topsailai.ai_base.llm_control.exception import JsonError
        
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Success after retry"
        
        mock_format.side_effect = [JsonError("Invalid JSON"), JsonError("Invalid JSON"), ["success"]]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages)
        
        self.assertEqual(result, ["success"])

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.print_info")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_splits_native_tool_calls_into_sequential_responses(
            self,
            mock_base_init,
            mock_logger,
            mock_print_info,
            mock_format,
        ):
        """Test multiple native tool calls are returned one at a time in order."""
        from openai.types.chat import (
            ChatCompletionMessage,
            ChatCompletionMessageToolCall,
        )

        tool_calls = [
            ChatCompletionMessageToolCall(
                id="call-1",
                type="function",
                function={"name": "tool_one", "arguments": "{}"},
            ),
            ChatCompletionMessageToolCall(
                id="call-2",
                type="function",
                function={"name": "tool_two", "arguments": "{}"},
            ),
        ]
        response = ChatCompletionMessage(
            role="assistant",
            content="provider thought",
            tool_calls=tool_calls,
        )
        mock_format.return_value = [{"step_name": "action"}]
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(
            return_value=(response, "provider thought")
        )

        first_rsp, first_result = model.chat(self.messages, for_response=True)
        second_rsp, second_result = model.chat(self.messages, for_response=True)

        self.assertEqual(first_result, [{"step_name": "action"}])
        self.assertEqual(second_result, [{"step_name": "action"}])
        self.assertEqual([call.id for call in first_rsp.tool_calls], ["call-1"])
        self.assertEqual([call.id for call in second_rsp.tool_calls], ["call-2"])
        self.assertEqual(first_rsp.content, "provider thought")
        self.assertEqual(second_rsp.content, "")
        model.call_llm_model.assert_called_once()
        self.assertEqual(len(model._get_pending_native_tool_call_responses()), 0)
        self.assertEqual(
            mock_print_info.call_args_list,
            [
                call("Detected 2 native tool calls"),
                call("Native tool call 1/2"),
                call("Native tool call 2/2"),
            ],
        )

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.print_info")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_preserves_single_native_tool_call(
            self,
            mock_base_init,
            mock_logger,
            mock_print_info,
            mock_format,
        ):
        """Test a single native tool call retains the original response object."""
        from openai.types.chat import (
            ChatCompletionMessage,
            ChatCompletionMessageToolCall,
        )

        response = ChatCompletionMessage(
            role="assistant",
            content="single",
            tool_calls=[ChatCompletionMessageToolCall(
                id="call-1",
                type="function",
                function={"name": "tool_one", "arguments": "{}"},
            )],
        )
        mock_format.return_value = [{"step_name": "action"}]
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(return_value=(response, "single"))

        returned_rsp, result = model.chat(self.messages, for_response=True)

        self.assertIs(returned_rsp, response)
        self.assertEqual(result, [{"step_name": "action"}])
        self.assertEqual(len(model._get_pending_native_tool_call_responses()), 0)
        mock_print_info.assert_not_called()

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_raw_multi_tool_response_does_not_create_pending_responses(
            self,
            mock_base_init,
            mock_logger,
        ):
        """Test raw response mode does not retain executable synthetic calls."""
        from openai.types.chat import (
            ChatCompletionMessage,
            ChatCompletionMessageToolCall,
        )

        response = ChatCompletionMessage(
            role="assistant",
            content="raw provider content",
            tool_calls=[
                ChatCompletionMessageToolCall(
                    id=f"call-{index}",
                    type="function",
                    function={"name": f"tool_{index}", "arguments": "{}"},
                )
                for index in (1, 2)
            ],
        )
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(
            return_value=(response, "raw provider content")
        )

        result = model.chat(self.messages, for_raw=True)

        self.assertEqual(result, "raw provider content")
        self.assertEqual(len(model._get_pending_native_tool_call_responses()), 0)

    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_clear_pending_native_tool_call_responses_is_idempotent(
            self,
            mock_base_init,
            mock_logger,
        ):
        """Test pending response cleanup can run repeatedly."""
        model = self._create_mock_model()
        queue = model._get_pending_native_tool_call_responses()
        queue.append((MagicMock(), "action"))

        model.clear_pending_native_tool_call_responses()
        model.clear_pending_native_tool_call_responses()

        self.assertEqual(len(queue), 0)


class TestLLMModelErrorHandling(unittest.TestCase):
    """Test cases for LLMModel error handling."""

    def setUp(self):
        """Set up test fixtures."""
        self.messages = [{"role": "user", "content": "Error test"}]

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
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

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_handles_type_error(self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """Test chat handles TypeError and retries."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Success after type error"
        
        mock_format.side_effect = [
            TypeError("Type error"),
            TypeError("Type error"),
            ["success"]
        ]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages)
        
        self.assertEqual(result, ["success"])

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_three_null_responses_inject_continue_into_fourth_attempt(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """The failure Hook adds recovery guidance before the next retry."""
        model = self._create_mock_model()
        snapshots = []

        def call_model(messages, tools=None, tool_choice="auto"):
            snapshots.append([dict(message) for message in messages])
            if len(snapshots) <= 3:
                raise LLMNullResponseError("LLM response content is null")
            return MagicMock(), "ok"

        model.call_llm_model = call_model
        mock_format.return_value = ["success"]

        result = model.chat(self.messages)

        self.assertEqual(result, ["success"])
        self.assertEqual(len(snapshots), 4)
        self.assertNotIn({"role": "user", "content": "continue"}, snapshots[2])
        self.assertEqual(snapshots[3][-1], {"role": "user", "content": "continue"})

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_reraises_attribute_error_without_retrying(
            self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """An internal AttributeError must surface at once instead of retrying.

        A malformed step such as a bare string violates an internal contract.
        Retrying the identical request cannot repair a local programming defect,
        so the bounded retry loop must not spend its attempts and sleeps before
        reporting a misleading provider failure.
        """
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "unused"

        mock_format.side_effect = AttributeError(
            "'str' object has no attribute 'get'"
        )

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        with self.assertRaises(AttributeError):
            model.chat(self.messages)

        self.assertEqual(mock_sleep, [])
        self.assertEqual(mock_format.call_count, 1)
        self.assertEqual(model.model.create.call_count, 1)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_attribute_error_is_logged_with_traceback(
            self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """The internal defect must be logged with a traceback for diagnosis."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "unused"

        mock_format.side_effect = AttributeError("internal contract violation")

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        with self.assertRaises(AttributeError):
            model.chat(self.messages)

        mock_logger.exception.assert_called_once()
        logged_message = mock_logger.exception.call_args[0][0]
        self.assertIn("internal attribute error", logged_message)


    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_handles_api_connection_error(self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """Test chat handles APIConnectionError and retries."""
        import openai
        
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Success after connection error"
        
        # APIConnectionError requires a request parameter
        mock_format.side_effect = [
            LLMProviderConnectionError("connection failed"),
            ["success"]
        ]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages)
        
        self.assertEqual(result, ["success"])

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_handles_timeout_error(self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """Test chat handles APITimeoutError and retries."""
        import openai
        
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Success after timeout"
        
        # APITimeoutError requires a request parameter
        mock_format.side_effect = [
            LLMProviderTimeoutError("request timed out"),
            ["success"]
        ]
        
        model = self._create_mock_model()
        model.model.create.return_value = mock_response
        
        result = model.chat(self.messages)
        
        self.assertEqual(result, ["success"])


    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=True)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_manual_retry_uses_five_second_sleep_after_automatic_retries(
        self,
        mock_base_init,
        mock_logger,
        mock_format,
        mock_is_main_thread,
        mock_input_yes_or_no,
        mock_sleep,
    ):
        """A manually confirmed retry waits five seconds before its next attempt."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Success after manual retry"
        mock_format.side_effect = [
            TypeError("automatic retry one"),
            TypeError("automatic retry two"),
            RuntimeError("manual retry"),
            ["success"],
        ]

        model = self._create_mock_model()
        model.model.create.return_value = mock_response


        input_func = MagicMock(return_value="yes")
        policy = LLMRetryInteractionPolicy(
            interactive_enabled=True,
            input_func=input_func,
        )
        result = model.chat(
            self.messages,
            retry_interaction_policy=policy,
        )

        self.assertEqual(result, ["success"])
        self.assertEqual(mock_sleep, [5, 10, 5])
        mock_input_yes_or_no.assert_called_once_with(
            ">>> LLM Retry [yes/no] ", input_func
        )

    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=True)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_stream_hard_interrupt_propagates_without_prompt_when_user_would_accept(
        self,
        mock_base_init,
        mock_is_main_thread,
        mock_input_yes_or_no,
    ):
        """A stream hard interrupt bypasses retry even if the user would accept."""
        from topsailai.ai_base.exception import HardInterruptError

        chunk = MagicMock()
        chunk.choices = [MagicMock()]
        chunk.choices[0].delta.content = "interrupted"
        chunk.choices[0].delta.tool_calls = None

        agent = MagicMock()
        agent._check_hard_interrupt.side_effect = [
            None,
            HardInterruptError("stream interrupted"),
        ]
        model = self._create_mock_model()
        model.model.create.return_value = iter([chunk])

        with patch(
            "topsailai.ai_base.llm_base.get_agent_object",
            return_value=agent,
        ):
            with self.assertRaisesRegex(HardInterruptError, "stream interrupted"):
                model.chat(self.messages, for_raw=True, for_stream=True)

        model.model.create.assert_called_once()
        mock_input_yes_or_no.assert_not_called()
        self.assertEqual(
            agent._check_hard_interrupt.call_args_list,
            [call(), call(throttle_stream=True)],
        )

    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=False)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_stream_hard_interrupt_propagates_without_prompt_when_user_would_decline(
        self,
        mock_base_init,
        mock_is_main_thread,
        mock_input_yes_or_no,
    ):
        """A stream hard interrupt bypasses retry if the user would decline."""
        from topsailai.ai_base.exception import HardInterruptError

        chunk = MagicMock()
        chunk.choices = [MagicMock()]
        chunk.choices[0].delta.content = "interrupted"
        chunk.choices[0].delta.tool_calls = None

        agent = MagicMock()
        agent._check_hard_interrupt.side_effect = [
            None,
            HardInterruptError("stream interrupted"),
        ]
        model = self._create_mock_model()
        model.model.create.return_value = iter([chunk])

        with patch(
            "topsailai.ai_base.llm_base.get_agent_object",
            return_value=agent,
        ):
            with self.assertRaisesRegex(HardInterruptError, "stream interrupted"):
                model.chat(self.messages, for_raw=True, for_stream=True)

        model.model.create.assert_called_once()
        mock_input_yes_or_no.assert_not_called()
        self.assertEqual(
            agent._check_hard_interrupt.call_args_list,
            [call(), call(throttle_stream=True)],
        )
    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_raises_hard_interrupt_during_retry(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """A pending hard interrupt during the retry loop stops the retry.

        When an APIConnectionError triggers a retry, the hard-interrupt check
        at the top of the retry loop must detect the pending interrupt and
        raise HardInterruptError instead of continuing to retry.
        """
        import openai

        from topsailai.ai_base.exception import HardInterruptError

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Should not be reached"

        # First call raises APIConnectionError (triggers retry), then the
        # hard-interrupt check fires before the next attempt.
        mock_format.side_effect = [
            LLMProviderConnectionError("connection failed"),
        ]

        agent = MagicMock()
        agent._check_hard_interrupt.side_effect = HardInterruptError("interrupted")

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        with patch(
            "topsailai.ai_base.llm_base.get_agent_object",
            return_value=agent,
        ):
            with self.assertRaises(HardInterruptError):
                model.chat(self.messages)

        # The interrupt check must have been invoked.
        agent._check_hard_interrupt.assert_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_ignores_non_interrupt_exception_in_check(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """A non-interrupt exception in the hard-interrupt check is swallowed.

        Any unexpected problem with the interrupt check itself must not break
        the retry flow; the chat call should still succeed after retrying.
        """
        import openai

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Success after retry"

        # First call raises APIConnectionError (triggers retry), then succeeds.
        mock_format.side_effect = [
            LLMProviderConnectionError("connection failed"),
            ["success"],
        ]

        agent = MagicMock()
        agent._check_hard_interrupt.side_effect = RuntimeError("check failed")

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        with patch(
            "topsailai.ai_base.llm_base.get_agent_object",
            return_value=agent,
        ):
            result = model.chat(self.messages)

        self.assertEqual(result, ["success"])
        agent._check_hard_interrupt.assert_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_raises_after_max_retries(self, mock_base_init, mock_logger, mock_format, mock_sleep):
        """Test chat raises Exception after max retries."""
        mock_format.side_effect = Exception("Persistent error")
        
        model = self._create_mock_model()
        
        with self.assertRaises(Exception):
            model.chat(self.messages)




class TestLLMModelResponseEvents(unittest.TestCase):
    """Test cases for LLM raw response event recording."""

    def setUp(self):
        """Set up test fixtures."""
        self.messages = [{"role": "user", "content": "Event test"}]

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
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

    def _make_env_side_effects(self, enabled=True, max_payload_bytes=100000, include_raw=True, stream_chunk_sample=0):
        """Return side-effect callables for EnvReaderInstance mocks."""
        def check_bool_side_effect(name, default=None):
            if name == "TOPSAILAI_LLM_RESPONSE_EVENTS_ENABLED":
                return enabled
            if name == "TOPSAILAI_LLM_RESPONSE_EVENTS_INCLUDE_RAW":
                return include_raw
            return default

        def get_side_effect(name, default=None, formatter=None):
            if name == "TOPSAILAI_LLM_RESPONSE_EVENTS_MAX_PAYLOAD_BYTES":
                return max_payload_bytes
            if name == "TOPSAILAI_LLM_RESPONSE_EVENTS_STREAM_CHUNK_SAMPLE":
                return stream_chunk_sample
            return default

        return check_bool_side_effect, get_side_effect

    def _make_response_message(self, content="", tool_calls=None):
        """Create a mock response message."""
        message = MagicMock()
        message.content = content
        message.tool_calls = tool_calls
        return message

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_disabled_emits_nothing(
        self, mock_base_init, mock_logger, mock_format, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """When recording is disabled, no event is emitted."""
        check_bool, get = self._make_env_side_effects(enabled=False)
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        mock_message = self._make_response_message(content="Hello")
        mock_get_msg.return_value = mock_message
        mock_format.return_value = ["Hello"]

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message = mock_message

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        result = model.call_llm_model(self.messages)

        self.assertEqual(result[1], "Hello")
        mock_record_event.assert_not_called()

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_non_streaming_records_payload(
        self, mock_base_init, mock_logger, mock_format, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """Non-streaming response emits llm.response.raw with correct payload."""
        check_bool, get = self._make_env_side_effects()
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        mock_message = self._make_response_message(content="Hello world")
        mock_get_msg.return_value = mock_message
        mock_format.return_value = ["Hello world"]

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message = mock_message
        mock_response.to_dict.return_value = {"id": "resp_1", "object": "chat.completion"}

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        result = model.call_llm_model(self.messages)

        self.assertEqual(result[1], "Hello world")
        mock_record_event.assert_called_once()
        args, kwargs = mock_record_event.call_args
        self.assertEqual(args[0], "llm.response.raw")
        self.assertEqual(kwargs["source"], "ai_base.llm_base")
        payload = kwargs["payload"]
        self.assertEqual(payload["model"], "test-model")
        self.assertEqual(payload["is_stream"], False)
        self.assertEqual(payload["content"], "Hello world")
        self.assertIn("raw_response", payload)
        self.assertEqual(payload["raw_response"]["id"], "resp_1")

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_streaming_emits_once_after_trunk(
        self, mock_base_init, mock_logger, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """Streaming emits exactly one event after the full trunk is received."""
        check_bool, get = self._make_env_side_effects()
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = "Hello "
        mock_chunk1.choices[0].delta.tool_calls = None

        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = "world"
        mock_chunk2.choices[0].delta.tool_calls = None

        mock_response = iter([mock_chunk1, mock_chunk2])

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        # _record_llm_response_event calls get_response_message on the rebuilt
        # ChatCompletionMessage; configure it to return a message whose content
        # matches the assembled trunk.
        mock_get_msg.return_value = self._make_response_message(content="Hello world")

        result = model.call_llm_model_by_stream(self.messages)

        self.assertEqual(result[1], "Hello world")
        mock_record_event.assert_called_once()
        args, kwargs = mock_record_event.call_args
        self.assertEqual(args[0], "llm.response.raw")
        payload = kwargs["payload"]
        self.assertEqual(payload["is_stream"], True)
        self.assertEqual(payload["content"], "Hello world")

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_hook_failure_does_not_break_llm_call(
        self, mock_base_init, mock_logger, mock_format, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """A recording exception must not propagate to the caller."""
        check_bool, get = self._make_env_side_effects()
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        mock_record_event.side_effect = RuntimeError("event backend down")

        mock_message = self._make_response_message(content="Safe")
        mock_get_msg.return_value = mock_message
        mock_format.return_value = ["Safe"]

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message = mock_message

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        result = model.call_llm_model(self.messages)

        self.assertEqual(result[1], "Safe")
        mock_record_event.assert_called_once()

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_detects_tool_calls_from_message(
        self, mock_base_init, mock_logger, mock_format, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """Tool calls are extracted from message.tool_calls, not env flags."""
        check_bool, get = self._make_env_side_effects()
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        mock_function = MagicMock()
        mock_function.name = "test_func"
        mock_function.arguments = '{"arg": "value"}'

        mock_tool_call = MagicMock()
        mock_tool_call.id = "call_123"
        mock_tool_call.type = "function"
        mock_tool_call.function = mock_function

        mock_message = self._make_response_message(content="", tool_calls=[mock_tool_call])
        mock_get_msg.return_value = mock_message
        mock_format.return_value = [""]

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message = mock_message

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        model.call_llm_model(self.messages)

        payload = mock_record_event.call_args[1]["payload"]
        self.assertEqual(len(payload["tool_calls"]), 1)
        self.assertEqual(payload["tool_calls"][0]["id"], "call_123")
        self.assertEqual(payload["tool_calls"][0]["function"]["name"], "test_func")
        self.assertEqual(payload["tool_calls"][0]["function"]["arguments"], '{"arg": "value"}')

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_truncates_oversized_payload(
        self, mock_base_init, mock_logger, mock_format, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """Large payloads are truncated to fit the configured byte limit."""
        check_bool, get = self._make_env_side_effects(max_payload_bytes=200)
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        large_content = "x" * 10000
        mock_message = self._make_response_message(content=large_content)
        mock_get_msg.return_value = mock_message
        mock_format.return_value = [large_content]

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message = mock_message
        mock_response.to_dict.return_value = {"content": large_content}

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        model.call_llm_model(self.messages)

        payload = mock_record_event.call_args[1]["payload"]
        import json
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
        self.assertLessEqual(len(serialized.encode("utf-8")), 200)
        self.assertTrue(payload.get("_truncated") or len(payload.get("content", "")) < 10000)

    def test_truncate_event_payload_does_not_mutate_input(self):
        """Truncation must not mutate the caller's original payload.

        Both oversized textual content and nested tool-call ``function``
        arguments must leave the input payload unchanged.
        """
        from topsailai.ai_base.llm_control.response_events import truncate_event_payload

        # Oversized textual content.
        content_payload = {"content": "x" * 10000, "model": "m"}
        content_snapshot = json.dumps(content_payload, sort_keys=True)
        truncate_event_payload(content_payload, 200)
        self.assertEqual(json.dumps(content_payload, sort_keys=True), content_snapshot)

        # Oversized nested tool-call arguments.
        tool_payload = {
            "model": "m",
            "tool_calls": [
                {"id": "call_1", "type": "function",
                 "function": {"name": "f", "arguments": "y" * 10000}}
            ],
        }
        tool_snapshot = json.dumps(tool_payload, sort_keys=True)
        result = truncate_event_payload(tool_payload, 200)
        self.assertEqual(json.dumps(tool_payload, sort_keys=True), tool_snapshot)
        # The returned payload is truncated but the original is untouched.
        self.assertLess(len(result["tool_calls"][0]["function"]["arguments"]), 10000)
        self.assertEqual(len(tool_payload["tool_calls"][0]["function"]["arguments"]), 10000)

    @patch("topsailai.events.record_event")
    @patch("topsailai.ai_base.llm_base.get_response_message")
    @patch("topsailai.ai_base.llm_control.response_events.env_tool")
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_response_event_no_api_key_or_non_serializable_leakage(
        self, mock_base_init, mock_logger, mock_format, mock_env_tool,
        mock_get_msg, mock_record_event
    ):
        """Raw response serialization must remain JSON-safe and not crash."""
        check_bool, get = self._make_env_side_effects()
        mock_env_tool.EnvReaderInstance.check_bool.side_effect = check_bool
        mock_env_tool.EnvReaderInstance.get.side_effect = get

        mock_message = self._make_response_message(content="OK")
        mock_get_msg.return_value = mock_message
        mock_format.return_value = ["OK"]

        class NonSerializable:
            def __repr__(self):
                return "<non-serializable-client>"

        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message = mock_message
        mock_response.to_dict.return_value = {
            "id": "resp_1",
            "api_key": "secret-key-must-not-leak",
            "client": NonSerializable(),
        }

        model = self._create_mock_model()
        model.model.create.return_value = mock_response

        # The LLM call must succeed even though the raw response contains a
        # non-serializable object.
        result = model.call_llm_model(self.messages)
        self.assertEqual(result, (mock_response, "OK"))

        payload = mock_record_event.call_args[1]["payload"]
        raw = payload["raw_response"]
        serialized = json.dumps(raw, ensure_ascii=False, separators=(",", ":"), default=str)
        # The non-serializable object must be converted to a string, not kept as
        # a live object reference in the recorded payload.
        self.assertIsInstance(serialized, str)
        self.assertIn("<non-serializable-client>", serialized)
        # The raw payload itself must be JSON-serializable (no live objects).
        json.dumps(raw, ensure_ascii=False, separators=(",", ":"), default=str)




class TestLLMModelChatAgentRuntimeInput(unittest.TestCase):
    """Test explicit input policy for prompts inside one LLM chat request."""

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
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

    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=False)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    def test_chat_keyboard_interrupt_uses_policy_input(
        self, mock_is_main_thread, mock_input_yes_or_no
    ):
        """Interactive KeyboardInterrupt handling uses the explicit input callback."""

        plain_input = MagicMock(return_value="no")
        policy = LLMRetryInteractionPolicy(True, False, plain_input)
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=KeyboardInterrupt("interrupted"))

        with self.assertRaises(KeyboardInterrupt):
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=policy,
            )

        mock_input_yes_or_no.assert_called_once_with(
            ">>> LLM Retry [yes/no] ", plain_input
        )

    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=False)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    def test_chat_internal_exception_uses_policy_input(
        self, mock_is_main_thread, mock_input_yes_or_no
    ):
        """Interactive generic failures preserve the existing yes/no prompt."""

        plain_input = MagicMock(return_value="no")
        policy = LLMRetryInteractionPolicy(True, False, plain_input)
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=ValueError("internal error"))

        with self.assertRaises(ValueError):
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=policy,
            )

        mock_input_yes_or_no.assert_called_once_with(
            ">>> LLM Retry [yes/no] ", plain_input
        )

    @patch_llm_time
    @patch.dict(
        "os.environ",
        {
            "TOPSAILAI_LLM_SPECIAL_RESPONSES_FOR_RETRY":
                '["服务器繁忙，请稍后再试。"]'
        },
        clear=False,
    )
    @patch("topsailai.ai_base.llm_base.input_yes_or_no")
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    def test_chat_special_response_exception_retries_without_prompt(
        self, mock_is_main_thread, mock_input_yes_or_no, mock_sleep
    ):
        """A generic exception matching a special response retries automatically."""

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(
            side_effect=[
                RuntimeError("服务器繁忙，请稍后再试。"),
                (MagicMock(), "recovered"),
            ]
        )
        model._return_chat_response = MagicMock(return_value=["recovered"])
        input_func = MagicMock()

        with patch("topsailai.ai_base.llm_base.random.choice", return_value=11):
            result = model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=LLMRetryInteractionPolicy(
                    True, False, input_func, max_manual_retry_cycles=0
                ),
            )

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.call_llm_model.call_count, 2)
        self.assertEqual(mock_sleep, [11, 5])
        mock_input_yes_or_no.assert_not_called()
        input_func.assert_not_called()

    @patch.dict(
        "os.environ",
        {
            "TOPSAILAI_LLM_SPECIAL_RESPONSES_FOR_RETRY":
                '["服务器繁忙，请稍后再试。"]'
        },
        clear=False,
    )
    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=False)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    def test_chat_partial_special_response_exception_still_prompts(
        self, mock_is_main_thread, mock_input_yes_or_no
    ):
        """An exception containing but not equaling a special response stays generic."""

        error = RuntimeError("provider error: 服务器繁忙，请稍后再试。")
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=error)
        input_func = MagicMock(return_value="no")

        with self.assertRaises(RuntimeError) as context:
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=LLMRetryInteractionPolicy(
                    True, False, input_func, max_manual_retry_cycles=0
                ),
            )

        self.assertIs(context.exception, error)
        mock_input_yes_or_no.assert_called_once_with(
            ">>> LLM Retry [yes/no] ", input_func
        )

    @patch("topsailai.ai_base.llm_base.input_yes_or_no")
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    def test_chat_without_input_capability_does_not_prompt(
        self, mock_is_main_thread, mock_input_yes_or_no
    ):
        """Missing input capability fails closed instead of reading builtin stdin."""

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=KeyboardInterrupt("interrupted"))
        policy = LLMRetryInteractionPolicy(interactive_enabled=True)

        with patch("builtins.input") as mock_builtin:
            with self.assertRaises(KeyboardInterrupt):
                model.chat(
                    [{"role": "user", "content": "test"}],
                    retry_interaction_policy=policy,
                )

        mock_input_yes_or_no.assert_not_called()
        mock_builtin.assert_not_called()


class TestLLMModelAfterResponseHook(unittest.TestCase):
    """Test the raw-response observation hook before response formatting."""

    @patch("topsailai.ai_base.llm_base.format_response", return_value=["formatted"])
    @patch("topsailai.ai_base.llm_base.hook_execute", return_value="observed")
    @patch("topsailai.ai_base.llm_base.get_agent_object", return_value=object())
    def test_hook_runs_before_format_response(
        self, get_agent_object, hook_execute, format_response
    ):
        """Pass raw response text through the registered hook before formatting."""
        from topsailai.ai_base.llm_base import LLMModel

        model = object.__new__(LLMModel)
        response_object = object()
        messages = [{"role": "user", "content": "hello"}]

        result = model._return_chat_response(
            response_object, "raw", messages
        )

        self.assertEqual(result, ["formatted"])
        get_agent_object.assert_called_once_with()
        hook_execute.assert_called_once_with(
            "TOPSAILAI_HOOK_AFTER_LLM_RESPONSE", "raw"
        )
        format_response.assert_called_once_with(
            "observed", response_object, messages=messages
        )

    @patch("topsailai.ai_base.llm_base.format_response", return_value=["formatted"])
    @patch("topsailai.ai_base.llm_base.hook_execute")
    @patch("topsailai.ai_base.llm_base.get_agent_object", return_value=None)
    def test_hook_is_skipped_without_agent(
        self, get_agent_object, hook_execute, format_response
    ):
        """Do not run agent observation hooks outside an active agent context."""
        from topsailai.ai_base.llm_base import LLMModel

        model = object.__new__(LLMModel)
        response_object = object()

        result = model._return_chat_response(
            response_object, "raw", [], for_response=True
        )

        self.assertEqual(result, (response_object, ["formatted"]))
        get_agent_object.assert_called_once_with()
        hook_execute.assert_not_called()
        format_response.assert_called_once_with(
            "raw", response_object, messages=[]
        )

    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.hook_execute")
    @patch("topsailai.ai_base.llm_base.get_agent_object")
    def test_for_raw_skips_hook_and_formatting(
        self, get_agent_object, hook_execute, format_response
    ):
        """Keep the existing raw passthrough path free of observation hooks."""
        from topsailai.ai_base.llm_base import LLMModel

        model = object.__new__(LLMModel)

        result = model._return_chat_response(
            object(), "raw", [], for_raw=True
        )

        self.assertEqual(result, "raw")
        get_agent_object.assert_not_called()
        hook_execute.assert_not_called()
        format_response.assert_not_called()


class TestLLMModelNonRetryableBadRequestError(unittest.TestCase):
    """Test cases for deterministic request-shape 400 fast-fail behaviour."""

    def setUp(self):
        """Set up test fixtures."""
        self.messages = [{"role": "user", "content": "Bad request test"}]

    def _create_mock_model(self):
        """Create a mock LLMModel with all required attributes."""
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

    @staticmethod
    def _bad_request(message):
        """Build a real openai.BadRequestError carrying a 400 response."""
        import httpx
        response = httpx.Response(
            status_code=400,
            request=httpx.Request("POST", "https://example.test/v1/chat/completions"),
        )
        return openai.BadRequestError(message, response=response, body=None)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_non_retryable_no_tool_call_found_raises_immediately(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """The incident error must fail on the first attempt without sleeping."""
        model = self._create_mock_model()
        model.model.create.side_effect = self._bad_request(
            "Error code: 400 - No tool call found for function call output "
            "with call_id fc_sJRQx5pXlYGYW7c6yqkUeUeB."
        )

        with self.assertRaises(LLMProviderBadRequestError) as ctx:
            model.chat(self.messages)

        model.model.create.assert_called_once()
        # No backoff sleep at all proves the fast-fail path was taken.
        self.assertEqual(mock_sleep, [])
        text = str(ctx.exception)
        self.assertIn("Non-retryable request-shape 400", text)
        self.assertIn("no tool call found", text)
        self.assertIn("unpaired assistant tool call or tool output", text)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_non_retryable_no_tool_output_found_raises_immediately(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """A missing tool output must fail on the first attempt without sleeping."""
        model = self._create_mock_model()
        model.model.create.side_effect = self._bad_request(
            "Error code: 400 - No tool output found for function call "
            "fc_chatcmpl-tool-ba7580367cdf0a76."
        )

        with self.assertRaises(LLMProviderBadRequestError) as ctx:
            model.chat(self.messages)

        model.model.create.assert_called_once()
        self.assertEqual(mock_sleep, [])
        text = str(ctx.exception)
        self.assertIn("Non-retryable request-shape 400", text)
        self.assertIn("no tool output found for function call", text)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_non_retryable_function_call_output_raises_immediately(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """The function_call_output marker must also fail on the first attempt."""
        model = self._create_mock_model()
        model.model.create.side_effect = self._bad_request(
            "Error code: 400 - Invalid item in input: function_call_output has no "
            "matching function_call."
        )

        with self.assertRaises(LLMProviderBadRequestError) as ctx:
            model.chat(self.messages)

        model.model.create.assert_called_once()
        self.assertEqual(mock_sleep, [])
        self.assertIn("function_call_output", str(ctx.exception))

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_non_retryable_tool_call_id_raises_immediately(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """The tool_call_id marker must also fail on the first attempt."""
        model = self._create_mock_model()
        model.model.create.side_effect = self._bad_request(
            "Error code: 400 - messages with role tool must be a response to a "
            "preceding message with tool_call_id."
        )

        with self.assertRaises(LLMProviderBadRequestError) as ctx:
            model.chat(self.messages)

        model.model.create.assert_called_once()
        self.assertEqual(mock_sleep, [])
        self.assertIn("tool_call_id", str(ctx.exception))

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_exceed_bad_request_still_raises_original_error(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """Context-length 400s keep raising the original error unchanged."""
        model = self._create_mock_model()
        original = (
            "Error code: 400 - This model's maximum context length is 8192 tokens, "
            "requested 9000 tokens, please reduce the length of the messages."
        )
        model.model.create.side_effect = self._bad_request(original)

        with self.assertRaises(LLMProviderBadRequestError) as ctx:
            model.chat(self.messages)

        model.model.create.assert_called_once()
        self.assertEqual(mock_sleep, [])
        # The pre-existing branch re-raises the original exception untouched.
        self.assertNotIn("Non-retryable request-shape 400", str(ctx.exception))
        self.assertIn("maximum context length", str(ctx.exception))

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_generic_function_call_output_bad_request_still_retries(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """A generic function_call_output mention must not disable retries."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Recovered"
        mock_format.return_value = ["recovered"]
        model = self._create_mock_model()
        model.model.create.side_effect = [
            self._bad_request(
                "Error code: 400 - transient gateway failure while parsing "
                "function_call_output"
            ),
            mock_response,
        ]

        result = model.chat(self.messages)

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.model.create.call_count, 2)
        self.assertTrue(mock_sleep)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_generic_tool_call_id_bad_request_still_retries(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """A generic tool_call_id mention must not disable retries."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Recovered"
        mock_format.return_value = ["recovered"]
        model = self._create_mock_model()
        model.model.create.side_effect = [
            self._bad_request(
                "Error code: 400 - transient gateway failure while validating tool_call_id"
            ),
            mock_response,
        ]

        result = model.chat(self.messages)

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.model.create.call_count, 2)
        self.assertTrue(mock_sleep)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response")
    @patch("topsailai.ai_base.llm_base.logger")
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_chat_generic_bad_request_still_retries(
        self, mock_base_init, mock_logger, mock_format, mock_sleep
    ):
        """An unrecognized 400 must keep the legacy retry behaviour."""
        mock_response = MagicMock()
        mock_response.choices = [MagicMock()]
        mock_response.choices[0].message.content = "Recovered"
        mock_format.return_value = ["recovered"]

        model = self._create_mock_model()
        model.model.create.side_effect = [
            self._bad_request("Error code: 400 - something unexpected happened"),
            self._bad_request("Error code: 400 - something unexpected happened"),
            mock_response,
        ]

        result = model.chat(self.messages)

        self.assertEqual(result, ["recovered"])
        self.assertGreaterEqual(model.model.create.call_count, 3)
        # Retry backoffs are at least one second; a non-empty sleep list proves a retry.
        self.assertTrue([s for s in mock_sleep if s >= 1])

    def test_match_non_retryable_bad_request_defaults_and_env_extension(self):
        """Built-in markers always match; the env var only extends them."""
        from topsailai.ai_base.llm_base import _match_non_retryable_bad_request

        # Built-in markers match, unrelated text does not.
        self.assertEqual(
            _match_non_retryable_bad_request("no tool call found for ..."),
            "no tool call found",
        )
        self.assertEqual(
            _match_non_retryable_bad_request(
                "no tool output found for function call fc_example"
            ),
            "no tool output found for function call",
        )
        self.assertEqual(
            _match_non_retryable_bad_request(
                "function_call_output has no matching function_call"
            ),
            "function_call_output + no matching function_call",
        )
        self.assertEqual(
            _match_non_retryable_bad_request(
                "tool response must have a preceding message with tool_call_id"
            ),
            "tool_call_id + preceding message",
        )
        self.assertEqual(
            _match_non_retryable_bad_request("invalid function_call_output item"),
            "",
        )
        self.assertEqual(
            _match_non_retryable_bad_request("invalid tool_call_id item"),
            "",
        )
        self.assertEqual(_match_non_retryable_bad_request("totally unrelated"), "")

        # A configured value extends (never replaces) the built-in markers.
        with patch.dict(
            "os.environ",
            {"TOPSAILAI_LLM_NON_RETRYABLE_BAD_REQUEST_MARKERS": "Custom Marker;Another One"},
        ):
            self.assertEqual(
                _match_non_retryable_bad_request("boom custom marker here"),
                "custom marker",
            )
            self.assertEqual(
                _match_non_retryable_bad_request("no tool call found"),
                "no tool call found",
            )

        # An explicitly empty value keeps only the built-in markers.
        with patch.dict(
            "os.environ",
            {"TOPSAILAI_LLM_NON_RETRYABLE_BAD_REQUEST_MARKERS": ""},
        ):
            self.assertEqual(
                _match_non_retryable_bad_request("no tool call found"),
                "no tool call found",
            )
            self.assertEqual(_match_non_retryable_bad_request("custom marker"), "")


class TestLLMModelRequestRetryPolicy(unittest.TestCase):
    """Verify that LLM retry resends one request and never retries the Agent loop."""

    def setUp(self):
        """Set up the shared provider request messages."""
        self.messages = [{"role": "user", "content": "retry test"}]

    def _create_mock_model(self):
        """Create a minimal model whose request method is controlled by each test."""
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

    @staticmethod
    def _response(content="recovered"):
        """Return one OpenAI-shaped non-streaming response."""
        response = MagicMock()
        response.choices = [MagicMock()]
        response.choices[0].message.content = content
        return response

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response", return_value=["recovered"])
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_exhausted_retry_resends_same_messages_inside_same_chat(
        self, mock_base_init, mock_is_main_thread, mock_format, mock_sleep
    ):
        """Retry starts another LLM request cycle without re-entering the Agent loop."""

        messages = [{"role": "user", "content": "same request"}]
        original_snapshot = json.loads(json.dumps(messages))
        observed_messages = []
        call_count = 0

        def request(current_messages, tools=None, tool_choice="auto"):
            nonlocal call_count
            call_count += 1
            observed_messages.append(current_messages)
            if call_count <= 18:
                raise ValueError("temporary failure")
            return self._response(), "recovered"

        choices = iter(["yes"] * 18 + ["1"])
        policy = LLMRetryInteractionPolicy(True, True, lambda _prompt: next(choices))
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=request)

        result = model.chat(messages, retry_interaction_policy=policy)

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.call_llm_model.call_count, 19)
        self.assertEqual(messages, original_snapshot)
        self.assertTrue(all(item is messages for item in observed_messages))

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.input_yes_or_no")
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_non_interactive_generic_failures_auto_retry_without_prompt(
        self, mock_base_init, mock_is_main_thread, mock_yes_or_no, mock_sleep
    ):
        """Explicit non-interactive policy bypasses prompts and exhausts bounded retries."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=ValueError("temporary failure"))

        with self.assertRaises(LLMRetryExhaustedError) as context:
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=LLMRetryInteractionPolicy(),
            )

        self.assertEqual(context.exception.attempts, 18)
        self.assertEqual(model.call_llm_model.call_count, 18)
        mock_yes_or_no.assert_not_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response", return_value=["recovered"])
    @patch("topsailai.ai_base.llm_base.input_yes_or_no", return_value=True)
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_generic_prompt_yes_retries_same_messages(
        self, mock_base_init, mock_is_main_thread, mock_yes_or_no, mock_format, mock_sleep
    ):
        """The retained yes/no prompt retries the same LLM request messages."""

        messages = [{"role": "user", "content": "same request"}]
        observed_messages = []
        model = self._create_mock_model()

        def request(current_messages, tools=None, tool_choice="auto"):
            observed_messages.append(current_messages)
            if len(observed_messages) == 1:
                raise ValueError("temporary failure")
            return self._response(), "recovered"

        model.call_llm_model = MagicMock(side_effect=request)
        input_func = MagicMock(return_value="yes")
        result = model.chat(
            messages,
            retry_interaction_policy=LLMRetryInteractionPolicy(True, False, input_func),
        )

        self.assertEqual(result, ["recovered"])
        self.assertEqual(len(observed_messages), 2)
        self.assertIs(observed_messages[0], messages)
        self.assertIs(observed_messages[1], messages)
        mock_yes_or_no.assert_called_once_with(
            ">>> LLM Retry [yes/no] ", input_func
        )

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_zero_manual_retry_cycles_stop_at_initial_request_bound(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """Zero manual cycles stop at 18 requests without showing a menu."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        persistent_error = TypeError("temporary failure")
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=persistent_error)
        input_func = MagicMock()
        policy = LLMRetryInteractionPolicy(
            True, False, input_func, max_manual_retry_cycles=0
        )

        with self.assertRaises(LLMRetryExhaustedError) as context:
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=policy,
            )

        self.assertEqual(context.exception.attempts, 18)
        self.assertEqual(context.exception.manual_cycle_count, 0)
        self.assertEqual(model.call_llm_model.call_count, 18)
        input_func.assert_not_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_one_manual_retry_cycle_stops_at_36_request_bound(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """One accepted manual cycle permits 36 requests and one menu only."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        persistent_error = TypeError("temporary failure")
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=persistent_error)
        input_func = MagicMock(return_value="1")
        policy = LLMRetryInteractionPolicy(
            True, False, input_func, max_manual_retry_cycles=1
        )

        with self.assertRaises(LLMRetryExhaustedError) as context:
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=policy,
            )

        self.assertEqual(context.exception.attempts, 36)
        self.assertEqual(context.exception.manual_cycle_count, 1)
        self.assertEqual(model.call_llm_model.call_count, 36)
        input_func.assert_called_once()
        self.assertIn("1. Retry", input_func.call_args.args[0])

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response", return_value=["recovered"])
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_success_on_attempt_18_does_not_show_retry_menu(
        self, mock_base_init, mock_is_main_thread, mock_format, mock_sleep
    ):
        """Success at the initial cycle boundary returns before any retry menu."""
        model = self._create_mock_model()
        call_count = 0

        def request(messages, tools=None, tool_choice="auto"):
            nonlocal call_count
            call_count += 1
            if call_count < 18:
                raise TypeError("temporary failure")
            return self._response(), "recovered"


        model.call_llm_model = MagicMock(side_effect=request)
        input_func = MagicMock()
        result = model.chat(
            [{"role": "user", "content": "test"}],
            retry_interaction_policy=LLMRetryInteractionPolicy(
                True, False, input_func
            ),
        )

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.call_llm_model.call_count, 18)
        input_func.assert_not_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response", return_value=["recovered"])
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_default_policy_can_succeed_exactly_on_attempt_144(
        self, mock_base_init, mock_is_main_thread, mock_format, mock_sleep
    ):
        """The last request allowed by the default policy may still succeed."""
        model = self._create_mock_model()
        call_count = 0

        def request(messages, tools=None, tool_choice="auto"):
            nonlocal call_count
            call_count += 1
            if call_count < 144:
                raise TypeError("temporary failure")
            return self._response(), "recovered"


        model.call_llm_model = MagicMock(side_effect=request)
        input_func = MagicMock(side_effect=["1"] * 7)
        result = model.chat(
            [{"role": "user", "content": "test"}],
            retry_interaction_policy=LLMRetryInteractionPolicy(
                True, False, input_func
            ),
        )

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.call_llm_model.call_count, 144)
        self.assertEqual(input_func.call_count, 7)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_default_manual_retry_cycles_stop_at_absolute_request_bound(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """Default exhaustion stops at request 144 with complete terminal state."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        persistent_error = TypeError("temporary failure")
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=persistent_error)
        input_func = MagicMock(side_effect=["1"] * 7)
        policy = LLMRetryInteractionPolicy(True, False, input_func)

        with self.assertRaises(LLMRetryExhaustedError) as context:
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=policy,
            )

        exhausted = context.exception
        self.assertEqual(policy.max_manual_retry_cycles, 7)
        self.assertEqual(exhausted.attempts, 144)
        self.assertEqual(exhausted.manual_cycle_count, 7)
        self.assertIs(exhausted.last_error, persistent_error)
        self.assertEqual(exhausted.retry_reason, "type_error")
        self.assertIs(exhausted.__cause__, persistent_error)
        self.assertEqual(str(exhausted), "chat to LLM is failed")
        self.assertEqual(model.call_llm_model.call_count, 144)
        self.assertEqual(input_func.call_count, 7)
        self.assertTrue(
            all("1. Retry" in item.args[0] for item in input_func.call_args_list)
        )

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.print_warning")
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_invalid_exhaustion_choices_are_bounded_and_exit(
        self, mock_base_init, mock_is_main_thread, mock_warning, mock_sleep
    ):
        """Three invalid menu choices fail closed without another request cycle."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=TypeError("temporary failure"))
        input_func = MagicMock(side_effect=["invalid-1", "invalid-2", "invalid-3"])
        policy = LLMRetryInteractionPolicy(True, False, input_func)

        with self.assertRaises(LLMRetryExhaustedError) as context:
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=policy,
            )

        self.assertEqual(context.exception.attempts, 18)
        self.assertEqual(model.call_llm_model.call_count, 18)
        self.assertEqual(input_func.call_count, 3)
        self.assertEqual(mock_warning.call_count, 3)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_exhaustion_menu_input_interruptions_fail_closed(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """EOF and Ctrl+C at the exhaustion menu map to bounded Exit."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        for interruption in (EOFError("stdin closed"), KeyboardInterrupt("ctrl-c")):
            with self.subTest(interruption=type(interruption).__name__):
                persistent_error = TypeError("temporary failure")
                model = self._create_mock_model()
                model.call_llm_model = MagicMock(side_effect=persistent_error)
                input_func = MagicMock(side_effect=interruption)

                with self.assertRaises(LLMRetryExhaustedError) as context:
                    model.chat(
                        [{"role": "user", "content": "test"}],
                        retry_interaction_policy=LLMRetryInteractionPolicy(
                            True, True, input_func
                        ),
                    )

                exhausted = context.exception
                self.assertEqual(exhausted.attempts, 18)
                self.assertEqual(exhausted.manual_cycle_count, 0)
                self.assertIs(exhausted.last_error, persistent_error)
                self.assertIs(exhausted.__cause__, persistent_error)
                self.assertEqual(model.call_llm_model.call_count, 18)
                input_func.assert_called_once()
                self.assertIn("Back to chat", input_func.call_args.args[0])

    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_keyboard_interrupt_during_retry_backoff_propagates(
        self, mock_base_init, mock_is_main_thread
    ):
        """Ctrl+C during retry backoff stops before a second provider request."""
        import time as real_time


        class _InterruptingTime:
            """Raise the terminal interrupt instead of performing a real sleep."""

            monotonic = staticmethod(real_time.monotonic)

            @staticmethod
            def sleep(seconds):
                raise KeyboardInterrupt(f"ctrl-c during {seconds}s backoff")

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=TypeError("temporary failure"))
        input_func = MagicMock()

        with patch("topsailai.ai_base.llm_base.time", new=_InterruptingTime):
            with self.assertRaisesRegex(
                KeyboardInterrupt, "ctrl-c during 5s backoff"
            ):
                model.chat(
                    [{"role": "user", "content": "test"}],
                    retry_interaction_policy=LLMRetryInteractionPolicy(
                        True, True, input_func
                    ),
                )

        model.call_llm_model.assert_called_once()
        input_func.assert_not_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_retryable_provider_errors_exhaust_with_precise_classification(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """Retryable provider failures exhaust once with branch-specific metadata."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        cases = (
            (
                "bad_request",
                LLMProviderBadRequestError("ordinary transient bad request"),
            ),
            ("connection", LLMProviderConnectionError("connection failed")),
            ("timeout", LLMProviderTimeoutError("request timed out")),
        )

        for expected_reason, provider_error in cases:
            with self.subTest(retry_reason=expected_reason):
                mock_sleep.clear()
                model = self._create_mock_model()
                model.call_llm_model = MagicMock(side_effect=provider_error)
                input_func = MagicMock()

                with self.assertRaises(LLMRetryExhaustedError) as context:
                    model.chat(
                        self.messages,
                        retry_interaction_policy=LLMRetryInteractionPolicy(
                            True, False, input_func, max_manual_retry_cycles=0
                        ),
                    )

                exhausted = context.exception
                self.assertEqual(exhausted.attempts, 18)
                self.assertEqual(exhausted.manual_cycle_count, 0)
                self.assertEqual(exhausted.retry_reason, expected_reason)
                self.assertIs(exhausted.last_error, provider_error)
                self.assertIs(exhausted.__cause__, provider_error)
                self.assertEqual(model.call_llm_model.call_count, 18)
                self.assertEqual(len(mock_sleep), 17)
                input_func.assert_not_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response", return_value=["recovered"])
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_special_response_uses_its_backoff_then_automatic_retry(
        self, mock_base_init, mock_is_main_thread, mock_format, mock_sleep
    ):
        """A configured special response uses its dedicated bounded backoff."""
        from topsailai.ai_base.llm_control.exception import (
            LLMServiceSpecialResponseError,
        )

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(
            side_effect=[
                LLMServiceSpecialResponseError("provider busy"),
                (self._response(), "recovered"),
            ]
        )
        input_func = MagicMock()

        with patch("topsailai.ai_base.llm_base.random.choice", return_value=11) as choice:
            result = model.chat(
                self.messages,
                retry_interaction_policy=LLMRetryInteractionPolicy(
                    True, False, input_func, max_manual_retry_cycles=0
                ),
            )

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.call_llm_model.call_count, 2)
        choice.assert_called_once()
        self.assertEqual(mock_sleep, [11, 5])
        input_func.assert_not_called()

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.format_response", return_value=["recovered"])
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_internal_server_error_rebuilds_after_sixth_failure(
        self, mock_base_init, mock_is_main_thread, mock_format, mock_sleep
    ):
        """Six internal-server failures rebuild once before automatic recovery."""
        failures = [
            LLMProviderInternalServerError("temporary provider failure")
            for _ in range(6)
        ]
        model = self._create_mock_model()
        model.call_llm_model = MagicMock(
            side_effect=failures + [(self._response(), "recovered")]
        )
        model.rebuild_llm_models = MagicMock()
        input_func = MagicMock()

        result = model.chat(
            self.messages,
            retry_interaction_policy=LLMRetryInteractionPolicy(
                True, False, input_func, max_manual_retry_cycles=0
            ),
        )

        self.assertEqual(result, ["recovered"])
        self.assertEqual(model.call_llm_model.call_count, 7)
        model.rebuild_llm_models.assert_called_once_with()
        self.assertEqual(mock_sleep, [5, 10, 15, 20, 25, 30])
        input_func.assert_not_called()

    def test_retry_policy_rejects_unbounded_limits(self):
        """Retry policy accepts only finite integer cycle and choice limits."""

        for value in (-1, True, 1.5, "37"):
            with self.subTest(max_manual_retry_cycles=value):
                with self.assertRaises(ValueError):
                    LLMRetryInteractionPolicy(max_manual_retry_cycles=value)
        for value in (0, -1, False, 1.5, "3"):
            with self.subTest(max_invalid_choices=value):
                with self.assertRaises(ValueError):
                    LLMRetryInteractionPolicy(max_invalid_choices=value)

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_exhausted_back_raises_control_signal(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """Back leaves LLM chat through its dedicated User2Agent control signal."""
        from topsailai.ai_base.exception import LLMBackToChatError

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=TypeError("temporary failure"))
        input_func = MagicMock(return_value="2")

        with self.assertRaises(LLMBackToChatError):
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=LLMRetryInteractionPolicy(
                    True, True, input_func
                ),
            )

        self.assertEqual(model.call_llm_model.call_count, 18)
        self.assertIn("2. Back to chat", input_func.call_args.args[0])

    @patch_llm_time
    @patch("topsailai.ai_base.llm_base.thread_tool.is_main_thread", return_value=True)
    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_finite_interactive_exhaustion_offers_retry_and_exit_only(
        self, mock_base_init, mock_is_main_thread, mock_sleep
    ):
        """A finite task cannot choose Back because it has no next chat turn."""
        from topsailai.ai_base.exception import LLMRetryExhaustedError

        model = self._create_mock_model()
        model.call_llm_model = MagicMock(side_effect=TypeError("temporary failure"))
        input_func = MagicMock(return_value="2")

        with self.assertRaises(LLMRetryExhaustedError):
            model.chat(
                [{"role": "user", "content": "test"}],
                retry_interaction_policy=LLMRetryInteractionPolicy(
                    True, False, input_func
                ),
            )

        prompt = input_func.call_args.args[0]
        self.assertNotIn("Back to chat", prompt)
        self.assertIn("2. Exit", prompt)


class TestLLMModelProviderRouting(unittest.TestCase):
    """Verify LLMModel selects one provider pool and adapter at entry."""

    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_omitted_provider_defaults_to_openai(self, mock_base_init):
        """Omitting provider selects the registered OpenAI backend."""
        from topsailai.ai_base.llm_base import LLMModel
        from topsailai.ai_base.llm_pool.openai_client_pool import (
            OPENAI_PROVIDER_BACKEND,
        )

        model = LLMModel()

        self.assertEqual(model.provider, "openai")
        self.assertIs(model.provider_backend, OPENAI_PROVIDER_BACKEND)

    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_explicit_openai_provider_selects_openai_backend(self, mock_base_init):
        """An explicit normalized OpenAI name selects the same default backend."""
        from topsailai.ai_base.llm_base import LLMModel
        from topsailai.ai_base.llm_pool.openai_client_pool import (
            OPENAI_PROVIDER_BACKEND,
        )

        model = LLMModel(provider=" OpenAI ")

        self.assertEqual(model.provider, "openai")
        self.assertIs(model.provider_backend, OPENAI_PROVIDER_BACKEND)

    @patch("topsailai.ai_base.llm_pool.openai_client_pool.default_openai_client_pool.acquire")
    def test_unknown_provider_fails_before_client_acquisition(self, mock_acquire):
        """Unsupported providers fail before base initialization can acquire a client."""
        from topsailai.ai_base.llm_base import LLMModel

        with self.assertRaisesRegex(
            ValueError,
            "unsupported LLM provider: missing",
        ):
            LLMModel(provider="missing")

        mock_acquire.assert_not_called()

    @patch("topsailai.ai_base.llm_base.LLMModelBase.__init__", return_value=None)
    def test_future_provider_routes_pool_resource_and_adapter(self, mock_base_init):
        """A registered future provider uses only its injected backend contract."""
        from types import SimpleNamespace

        from topsailai.ai_base.llm_base import LLMModel
        from topsailai.ai_base.llm_pool.provider_registry import (
            LLMProviderBackend,
            LLMProviderRegistry,
        )

        config_factory = MagicMock(return_value="future-config")
        handle = SimpleNamespace(client="future-client", key="future-key")
        acquire_backend = MagicMock(return_value=handle)
        invalidate_backend = MagicMock(return_value=True)
        chat_resource = object()
        adapter = MagicMock()
        adapter.get_response_content.return_value = "future-content"
        registry = LLMProviderRegistry()
        registry.register(
            LLMProviderBackend(
                name="future",
                config_factory=config_factory,
                acquire=acquire_backend,
                invalidate=invalidate_backend,
                get_chat_model=MagicMock(return_value=chat_resource),
                response_adapter=adapter,
            )
        )
        model = LLMModel(provider="future", provider_registry=registry)
        model.model_name = "future-model"
        model._register_llm_model_handle = MagicMock()

        result = model.get_llm_model("future-key", "https://future.test/v1")

        self.assertIs(result, chat_resource)
        config_factory.assert_called_once_with(
            api_key="future-key",
            base_url="https://future.test/v1",
            model="future-model",
        )
        acquire_backend.assert_called_once_with("future-config")
        model._register_llm_model_handle.assert_called_once_with(
            chat_resource,
            handle,
        )
        self.assertEqual(model._extract_response_content(object()), "future-content")
        self.assertTrue(model._invalidate_provider_key("future-key"))
        invalidate_backend.assert_called_once_with("future-key")


class TestLLMModelProviderNeutralImport(unittest.TestCase):
    """Verify importing ``llm_base`` does not transitively import the openai SDK.

    The provider-neutral refactor makes ``from ai_base import llm_base`` free of
    openai/httpx/httpcore imports. Because the shared test process may already
    have imported openai, this check runs in a clean subprocess.
    """

    _PROBE = (
        "import sys\n"
        "from ai_base import llm_base\n"
        "assert 'openai' not in sys.modules, 'openai should not be imported by llm_base'\n"
        "assert 'httpx' not in sys.modules, 'httpx should not be imported by llm_base'\n"
        "assert 'httpcore' not in sys.modules, 'httpcore should not be imported by llm_base'\n"
        "from ai_base.llm_base import LLMModel\n"
        "m = LLMModel()\n"
        "assert m.provider == 'openai', m.provider\n"
        "assert m.provider_backend.name == 'openai', m.provider_backend.name\n"
        "assert 'openai' in sys.modules, 'openai should load on demand'\n"
        "print('OK')\n"
    )

    def test_llm_base_import_does_not_load_openai(self):
        """A clean subprocess importing llm_base must not load openai/httpx/httpcore."""
        import subprocess
        import sys

        proc = subprocess.run(
            [sys.executable, "-c", self._PROBE],
            capture_output=True,
            text=True,
            cwd="/TopsailAI/src/topsailai",
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"subprocess failed\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
