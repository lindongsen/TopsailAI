'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-02-27
  Purpose:
'''

import random
import time
from uuid import uuid4

# Fixed prime sleep durations (seconds) used when retrying after
# LLMServiceSpecialResponseError (e.g. "服务器繁忙").
_LLM_SERVICE_SPECIAL_RESPONSE_SLEEP_SECONDS = (
    5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79, 83, 89, 97
)

# Retry reasons that describe a transient timeout/network failure. Only these
# may use the larger summary attempt budget; every other failure keeps the
# ordinary cycle budget.
_SUMMARY_TRANSIENT_RETRY_REASONS = ("timeout", "connection", "read_error")

from topsailai.logger.log_chat import logger
from topsailai.hooks.points.aibase.before_llm_chat_attempt import (
    hook__aibase__before__llm_chat_attempt,
)
from topsailai.hooks.points.aibase.after_llm_chat_attempt import (
    hook__aibase__after__llm_chat_attempt,
)
from topsailai.hooks.points.aibase.error_llm_chat_attempt import (
    hook__aibase__error__llm_chat_attempt,
)
from topsailai.hooks.points.llm.before_request import (
    hook__llm__before__request,
)
from topsailai.ai_base.llm_pool.provider_registry import (
    DEFAULT_LLM_PROVIDER,
    default_provider_registry,
)
from topsailai.utils.print_tool import (
    print_error,
    print_info,
    print_warning,
)
from topsailai.utils import (
    env_tool,
    thread_tool,
    qos_tool,
    input_tool,
)
from topsailai.utils.input_tool import input_yes_or_no
from topsailai.context.llm_state_visualizer import visualize_model_state
from topsailai.utils.state_visualizer import VisualizationState
from topsailai.utils.thread_local_tool import (
    get_agent_object,
)

from .constants import (
    ROLE_ASSISTANT,
    LLM_KEYWORD_SERVICE,
    DEFAULT_LLM_SLOW_CHAT_THRESHOLD,
)
from .exception import (
    HardInterruptError,
    LLMBackToChatError,
    LLMRetryExhaustedError,
    SummaryWindowLimitError,
)
from .llm_control.exception import (
    JsonError,
    LLMNullResponseError,
    ModelServiceError,
    LLMServiceSpecialResponseError,
    LLMSevereRepetitionError,
    LLMRequestTimeoutError,
    LLMProviderBadRequestError,
    LLMProviderConnectionError,
    LLMProviderInternalServerError,
    LLMProviderPermissionDeniedError,
    LLMProviderRateLimitError,
    LLMProviderReadError,
    LLMProviderTimeoutError,
)
from .llm_control.message import get_response_message, format_response
from .llm_control.configuration import (
    get_first_byte_timeout_config as _get_first_byte_timeout_config,
    get_llm_request_wall_clock_budget as _get_llm_request_wall_clock_budget,
    get_summary_retry_max_attempts as _get_summary_retry_max_attempts,
)
from .llm_control.base_class import (
    LLMModelBase,
)
from .llm_hooks.executor import hook_execute
from .llm_control.llm_call_mixin import LLMCallMixin
from .llm_control.model_handles import LLMModelHandleLifecycleMixin
from .llm_control.native_tool_calls import NativeToolCallResponseMixin
from .llm_control.llm_retry import (
    LLMRetryInteractionPolicy,
    read_retry_exhaustion_action as _read_retry_exhaustion_action,
)
from .llm_control.retry_classification import (
    match_non_retryable_bad_request as _match_non_retryable_bad_request,
)

from .llm_control.first_byte_timeout import (
    FirstByteTimeoutMixin,
    iter_with_first_byte_timeout as _iter_with_first_byte_timeout,
)
from .llm_control.request_tracking import (
    _llm_request_started,
    _llm_request_timing_ticket,
    iter_stream_for_request_timing as _iter_stream_for_request_timing,
    log_first_byte_timeout as _log_first_byte_timeout,
    record_llm_request_outcome as _record_llm_request_outcome,
)
from .llm_control.request_failure_log import (
    bind_llm_request_operation as _bind_llm_request_operation,
    log_llm_request_failures as _log_llm_request_failures,
    record_llm_request_failure as _record_llm_request_failure,
)
from .llm_control.request_events import (
    build_llm_request_end_payload as _build_llm_request_end_payload,
    build_llm_request_start_payload as _build_llm_request_start_payload,
    observe_llm_request_attempt as _observe_llm_request_attempt,
    record_llm_request_event as _record_llm_request_event,
    resolve_model_name as _resolve_model_name,
    track_llm_request_events as _track_llm_request_events,
)
from .llm_control.null_response_recovery import (
    bind_null_response_operation as _bind_null_response_operation,
    track_null_response_recovery as _track_null_response_recovery,
)
from .llm_control.retry_runtime_state import (
    bind_retry_runtime_operation as _bind_retry_runtime_operation,
    track_retry_runtime_state as _track_retry_runtime_state,
)
from .llm_control.summary_window_guard import (
    get_agent_summary_window_guard as _get_agent_summary_window_guard,
)
from .llm_control.response_events import LLMResponseEventMixin


from topsailai.ai_base.llm_control.control_runtime import LLMRequestedRetryError
from topsailai.ai_base.llm_control.error_recovery import (
    bind_llm_error_operation,
    track_llm_error_recovery as _track_llm_error_recovery,
)


def _adopt_error_recovery_retry(attempt_result, error):
    """Adopt a Hook directive that asks for one more attempt after injection.

    The Hook framework never applies a directive; the business caller decides.
    A content verdict such as a severe-repetition loop is not fixed by resending
    the identical request, so the Module injects one message and asks for one
    retry. The injection budget lives in the request-scoped recovery state, so a
    repeated verdict stops injecting and this returns ``False``.

    Args:
        attempt_result: The Hook Point result, or ``None`` when the point could
            not run.
        error: The attempt error that triggered the Hook Point.

    Returns:
        bool: ``True`` when the caller should retry this request once.
    """
    directive = getattr(attempt_result, "adopted", None)
    if directive is None or not getattr(directive, "request_retry", False):
        return False
    category = type(error).__name__
    message = f"Adopted a Hook recovery directive after {category}; retrying once."
    print_warning(message)
    logger.info(
        "llm.error_recovery.adopted category=%s reason=%s",
        category, getattr(directive, "reason", ""),
    )
    try:
        from topsailai.events import record_event

        record_event(
            "llm.error_recovery.adopted",
            payload={
                "error_category": category,
                "reason": getattr(directive, "reason", ""),
            },
            source="ai_base.llm_base",
        )
    except Exception:
        # Observability must never interrupt an LLM request.
        logger.warning("Failed to record the error-recovery adoption event")
    return True


class _LazyProviderBackend:
    """Non-data descriptor resolving the provider backend on first access.

    A non-data descriptor (only ``__get__``, no ``__set__``) lets ``__init__``
    shadow it with a real instance attribute, while instances created via
    ``__new__`` (bypassing ``__init__``) lazily resolve the backend on first
    read without importing the provider SDK at module load time.
    """

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        backend = default_provider_registry.resolve(DEFAULT_LLM_PROVIDER)
        instance.provider_backend = backend
        return backend


class LLMModel(
    NativeToolCallResponseMixin,
    LLMResponseEventMixin,
    FirstByteTimeoutMixin,
    LLMModelHandleLifecycleMixin,
    LLMCallMixin,
    LLMModelBase,
):
    """Unified LLM entry point with provider-owned pools and adapters."""

    provider = DEFAULT_LLM_PROVIDER
    provider_backend = _LazyProviderBackend()

    def __init__(
        self,
        *args,
        provider=DEFAULT_LLM_PROVIDER,
        provider_registry=None,
        **kwargs,
    ):
        """Resolve the provider backend before acquiring any model resource."""
        registry = provider_registry or default_provider_registry
        self.provider_backend = registry.resolve(provider)
        self.provider = self.provider_backend.name
        super().__init__(*args, **kwargs)

    def _get_pending_native_tool_call_responses(self):
        """Retain the native pending-response FIFO compatibility seam."""
        return super()._get_pending_native_tool_call_responses()

    def clear_pending_native_tool_call_responses(self):
        """Retain the native pending-response cleanup compatibility seam."""
        return super().clear_pending_native_tool_call_responses()

    def _split_native_tool_call_response(self, rsp_obj, rsp_content):
        """Retain the native tool-call split compatibility seam."""
        return super()._split_native_tool_call_response(rsp_obj, rsp_content)

    def _build_single_native_tool_call_response(self, *, content, tool_call):
        """Build one provider-compatible response for a native tool call."""
        return self.provider_backend.response_adapter.build_assistant_message(
            content,
            [tool_call],
        )

    def _on_native_tool_call_responses_cleared(self, pending_count):
        """Log cleanup of pending native tool-call responses."""
        logger.debug(
            "cleared %s pending native tool-call responses",
            pending_count,
        )

    def _on_native_tool_call_response_split(self, total_tool_calls):
        """Report splitting of one native multi-tool-call response."""
        logger.debug(
            "split %s native tool calls into sequential responses",
            total_tool_calls,
        )
        print_info(f"Detected {total_tool_calls} native tool calls")

    def get_model_name(self, default="DeepSeek-V3.1-Terminus"):
        return self.provider_backend.model_name_resolver(default)

    def get_api_base(self, default=None):
        """Return the provider API base URL resolved through the backend."""
        return self.provider_backend.api_base_resolver(default)

    def get_api_key(self, default=""):
        """Return the provider API key resolved through the backend."""
        return self.provider_backend.api_key_resolver(default)

    def _get_llm_model_handles(self):
        """Retain the provider model ownership-record compatibility seam."""
        return super()._get_llm_model_handles()

    def _get_llm_model_handle_registry(self):
        """Retain the provider model handle-registry compatibility seam."""
        return super()._get_llm_model_handle_registry()

    def _acquire_provider_handle(self, config):
        """Acquire a client handle through the selected provider backend."""
        return self.provider_backend.acquire(config)

    def _invalidate_provider_key(self, key):
        """Invalidate a client key through the selected provider backend."""
        return self.provider_backend.invalidate(key)

    def get_llm_model(self, api_key=None, api_base=None):
        """Return a pooled chat resource from the selected provider backend."""
        logger.info(
            "getting llm model [%s] provider=%s: ...",
            self.model_name,
            self.provider,
        )
        handle = self._acquire_provider_handle(
            self.provider_backend.config_factory(
                api_key=api_key,
                base_url=api_base,
                model=self.model_name,
            )
        )
        chat_model = self.provider_backend.get_chat_model(handle.client)
        self._register_llm_model_handle(chat_model, handle)
        return chat_model

    def snapshot_llm_model_leases(self):
        """Retain the OpenAI model lease-snapshot compatibility seam."""
        return super().snapshot_llm_model_leases()

    def release_llm_model_leases(self, handles) -> int:
        """Retain the OpenAI model exact-release compatibility seam."""
        return super().release_llm_model_leases(handles)

    def release_llm_model_leases_after(self, snapshot) -> int:
        """Retain the OpenAI model post-snapshot release compatibility seam."""
        return super().release_llm_model_leases_after(snapshot)

    def release_llm_model(self, chat_model) -> bool:
        """Retain the OpenAI model single-release compatibility seam."""
        return super().release_llm_model(chat_model)

    def release_all_llm_models(self) -> int:
        """Retain the OpenAI model release-all compatibility seam."""
        return super().release_all_llm_models()

    def _find_llm_model_handle(self, chat_model):
        """Retain the OpenAI model handle-lookup compatibility seam."""
        return super()._find_llm_model_handle(chat_model)

    def invalidate_llm_model(self, chat_model) -> bool:
        """Retire only the global client generation behind one owned resource."""
        handle = self._find_llm_model_handle(chat_model)
        if handle is None:
            return False
        return self._invalidate_provider_key(handle.key)

    def replace_llm_model(self, old_model, api_key=None, api_base=None):
        """Acquire a replacement before releasing the exact old lease."""
        old_handle = self._find_llm_model_handle(old_model)
        new_model = self.get_llm_model(api_key=api_key, api_base=api_base)
        # A cache hit can expose the same chat resource for both generations of
        # ownership. Release the handle captured before acquire, never whichever
        # equal resource was appended most recently.
        if old_handle is not None:
            self.release_llm_model_leases((old_handle,))
        return new_model

    def get_response_message(self, response) -> "ChatCompletionMessage":
        """
        Extract the message from the API response.

        Args:
            response: The API response object

        Returns:
            ChatCompletionMessage: The assistant's message from the response

        Example:
            ChatCompletionMessage(
                content='',
                refusal=None,
                role='assistant',
                annotations=None,
                audio=None,
                function_call=None,
                tool_calls=None),
                refs=None,
                service_tier=None
            )
        """
        return get_response_message(response)

    def get_response_usage(self, response) -> "CompletionUsage":
        """Retain the provider usage compatibility seam."""
        return super().get_response_usage(response)

    def _return_chat_response(
            self,
            rsp_obj,
            rsp_content,
            messages,
            for_raw=False,
            for_response=False,
        ):
        """Retain response compatibility through legacy module adapters."""
        return super()._return_chat_response_with_adapters(
            rsp_obj,
            rsp_content,
            messages,
            for_raw=for_raw,
            for_response=for_response,
            get_agent_object_fn=get_agent_object,
            hook_execute_fn=hook_execute,
            format_response_fn=format_response,
        )

    def _get_first_byte_timeout_config(self):
        """Read first-byte timeout configuration from environment variables.

        Thin wrapper around the provider-neutral helper in ``llm_control``.
        """
        return _get_first_byte_timeout_config(env_tool.EnvReaderInstance)

    def _get_request_wall_clock_budget(self):
        """Return the wall-clock budget of one logical request in seconds.

        Thin wrapper around the provider-neutral helper in ``llm_control``.
        The value is read at call time so an operator can tune it on a
        running process. ``0`` disables the budget.
        """
        return _get_llm_request_wall_clock_budget(env_tool.EnvReaderInstance)

    def _check_request_wall_clock_budget(
            self, request_started_at, budget, attempt_number,
        ):
        """Raise once one logical request has spent its wall-clock budget.

        The budget is measured from the start of the request, so it bounds the
        whole retry loop rather than one attempt. Without it a request can
        resend itself for hours while every individual attempt still looks
        short, and no caller above the loop can observe the stall.

        Args:
            request_started_at (float): Monotonic start time of the request.
            budget (float): Budget in seconds; ``<= 0`` disables the check.
            attempt_number (int): Attempt about to start, used in the message.

        Raises:
            LLMRequestTimeoutError: When the elapsed time exceeds the budget.
        """
        if budget is None or budget <= 0:
            return
        elapsed = time.monotonic() - request_started_at
        if elapsed < budget:
            return
        raise LLMRequestTimeoutError(
            f"{LLM_KEYWORD_SERVICE}: request exceeded its wall-clock budget "
            f"after {elapsed:.1f}s over {attempt_number - 1} attempts "
            f"(budget={budget:.0f}s); retrying the same request cannot recover"
        )

    def _make_first_byte_timeout_error(self, first_byte_timeout):
        """Construct the provider timeout error through the OpenAI adapter."""
        return self.provider_backend.response_adapter.make_first_byte_timeout_error(
            first_byte_timeout
        )

    def _log_first_byte_timeout(self, elapsed, first_byte_timeout):
        """Log a first-byte timeout warning using project conventions."""
        return _log_first_byte_timeout(
            elapsed,
            first_byte_timeout,
            warning_func=print_warning,
            service_keyword=LLM_KEYWORD_SERVICE,
        )

    def _create_with_first_byte_timeout(
        self,
        messages,
        tools=None,
        tool_choice="auto",
        stream=False,
        first_byte_timeout=180,
        raise_on_timeout=False,
    ):
        """Retain the request-creation first-byte timeout compatibility seam."""
        return super()._create_with_first_byte_timeout(
            messages,
            tools=tools,
            tool_choice=tool_choice,
            stream=stream,
            first_byte_timeout=first_byte_timeout,
            raise_on_timeout=raise_on_timeout,
        )

    def _build_first_byte_request_parameters(
        self, messages, *, tools, tool_choice, stream
    ):
        """Build OpenAI-compatible provider request parameters."""
        return self.build_parameters_for_chat(
            messages,
            stream=stream,
            tools=tools,
            tool_choice=tool_choice,
        )

    def _create_first_byte_response(self, params):
        """Create one provider response through the OpenAI adapter."""
        hook__llm__before__request()
        return self.provider_backend.response_adapter.create_response(
            self.chat_model, params
        )

    def _start_first_byte_request(self):
        """Start request timing for one provider attempt."""
        return self._start_llm_request()

    def _pause_first_byte_request(self, ticket):
        """Pause request timing after provider stream creation."""
        return self._pause_llm_request(ticket)

    def _finish_first_byte_request(self, ticket):
        """Finish request timing after a provider attempt."""
        return self._finish_llm_request(ticket)

    def _publish_first_byte_request_ticket(self, ticket):
        """Publish request timing context in the calling thread."""
        _llm_request_started.set(True)
        _llm_request_timing_ticket.set(ticket)

    def _iter_first_byte_timeout(self, stream, *args, **kwargs):
        """Apply the stream timeout helper through the legacy module seam."""
        return _iter_with_first_byte_timeout(stream, *args, **kwargs)



    def _extract_response_content(self, response):
        """Extract content through the OpenAI response adapter."""
        return self.provider_backend.response_adapter.get_response_content(response)

    def _extract_stream_part(self, chunk):
        """Extract a stream delta through the OpenAI response adapter."""
        return self.provider_backend.response_adapter.get_stream_delta(chunk)

    def _extract_stream_content(self, stream_part):
        """Extract stream content through the OpenAI response adapter."""
        return self.provider_backend.response_adapter.get_delta_content(stream_part)

    def _merge_stream_calls(self, accumulated_calls, stream_part):
        """Merge stream tool calls through the OpenAI response adapter."""
        return self.provider_backend.response_adapter.merge_delta_tool_calls(
            accumulated_calls,
            stream_part,
        )

    def _build_stream_calls(self, accumulated_calls):
        """Build tool calls through the OpenAI response adapter."""
        return self.provider_backend.response_adapter.build_tool_calls(accumulated_calls)

    def _build_stream_response(self, content, completed_calls):
        """Build a response message through the OpenAI response adapter."""
        return self.provider_backend.response_adapter.build_assistant_message(
            content,
            completed_calls,
        )

    def _get_stream_chunk_sample_limit(self):
        """Return the configured response-event stream sample limit."""
        sample_limit = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_LLM_RESPONSE_EVENTS_STREAM_CHUNK_SAMPLE",
            default=0,
            formatter=int,
        )
        if sample_limit is None or sample_limit < 0:
            return 0
        return sample_limit

    def _get_llm_request_timing_ticket(self):
        """Return the request timing ticket for the current context."""
        return _llm_request_timing_ticket.get()

    def _observe_stream_usage(self, usage, diagnostics):
        """Record provider usage diagnostics without changing call behavior."""
        prompt_details = None
        cached_tokens = None
        if usage is not None:
            diagnostics["usage_chunks"] = diagnostics.get("usage_chunks", 0) + 1
            prompt_details = getattr(usage, "prompt_tokens_details", None)
            if prompt_details is not None:
                diagnostics["prompt_details_chunks"] = (
                    diagnostics.get("prompt_details_chunks", 0) + 1
                )
                cached_tokens = getattr(prompt_details, "cached_tokens", None)
                if cached_tokens is not None:
                    diagnostics["cached_value_chunks"] = (
                        diagnostics.get("cached_value_chunks", 0) + 1
                    )
        logger.debug(
            "stream usage chunk: has_usage=%s has_prompt_tokens_details=%s cached_tokens=%r",
            usage is not None,
            prompt_details is not None,
            cached_tokens,
        )

    def _warn_stream_usage_error(self, error):
        """Report a non-fatal streaming usage inspection error."""
        logger.warning("failed to read streaming usage: %s", error, exc_info=True)

    def _serialize_stream_chunk(self, chunk):
        """Serialize one sampled provider stream chunk for diagnostics."""
        if hasattr(chunk, "to_dict"):
            return chunk.to_dict()
        if hasattr(chunk, "model_dump"):
            return chunk.model_dump()
        return {"_repr": repr(chunk)}

    def _check_stream_interrupt(self):
        """Check for a cooperative hard interrupt during streaming."""
        try:
            agent = get_agent_object()
            if agent is not None and hasattr(agent, "_check_hard_interrupt"):
                agent._check_hard_interrupt(throttle_stream=True)
        except HardInterruptError:
            raise
        except Exception:
            return

    def _finish_stream_debug_output(self):
        """Finish debug-mode stream output formatting."""
        if env_tool.is_debug_mode():
            print()

    def _log_final_stream_usage(self, usage, diagnostics):
        """Log final streaming usage and diagnostic chunk cardinalities."""
        prompt_details = (
            getattr(usage, "prompt_tokens_details", None)
            if usage is not None
            else None
        )
        cached_tokens = (
            getattr(prompt_details, "cached_tokens", None)
            if prompt_details is not None
            else None
        )
        logger.debug(
            "final streaming usage before TokenStat: prompt_tokens=%r completion_tokens=%r "
            "cached_tokens=%r usage_chunks=%s prompt_details_chunks=%s "
            "cached_value_chunks=%s",
            getattr(usage, "prompt_tokens", None) if usage is not None else None,
            getattr(usage, "completion_tokens", None) if usage is not None else None,
            cached_tokens,
            diagnostics.get("usage_chunks", 0),
            diagnostics.get("prompt_details_chunks", 0),
            diagnostics.get("cached_value_chunks", 0),
        )

    @visualize_model_state(VisualizationState.THINKING)
    @_record_llm_request_outcome
    def call_llm_model(self, messages, tools=None, tool_choice="auto"):
        """Retain the decorated complete-call compatibility seam."""
        return super().call_llm_model(
            messages,
            tools=tools,
            tool_choice=tool_choice,
        )

    def iter_stream_with_first_byte_timeout(
        self,
        stream,
        first_byte_timeout=180,
        raise_on_timeout=False,
        create_timed_out=False,
    ):
        """Retain the stream first-byte timeout compatibility seam."""
        yield from super().iter_stream_with_first_byte_timeout(
            stream,
            first_byte_timeout=first_byte_timeout,
            raise_on_timeout=raise_on_timeout,
            create_timed_out=create_timed_out,
        )

    def _iter_stream_for_request_timing(self, stream, ticket):
        """Time only blocking provider iterator operations, not chunk processing."""
        return _iter_stream_for_request_timing(
            stream,
            ticket,
            resume=self._resume_llm_request,
            pause=self._pause_llm_request,
        )

    @visualize_model_state(VisualizationState.THINKING)
    @_record_llm_request_outcome
    def call_llm_model_by_stream(self, messages, tools=None, tool_choice="auto"):
        """Retain the decorated streaming-call compatibility seam."""
        return super().call_llm_model_by_stream(
            messages,
            tools=tools,
            tool_choice=tool_choice,
        )

    @_track_llm_request_events
    @_track_retry_runtime_state
    @_track_null_response_recovery
    @_track_llm_error_recovery
    @_log_llm_request_failures
    def chat(
            self, messages,
            for_raw=False,
            for_stream=False,
            for_response=False,
            tools=None,
            tool_choice="auto",
            retry_interaction_policy=None,
            is_summary_request=False,
        ):
        """
        Main chat method with comprehensive error handling and retry logic.

        LLM retries stay inside this method and resend the same ``messages``
        with the same request options. They never retry ``ai_agent.run()`` or
        repeat Agent-loop message injection and tool execution.

        Args:
            messages (list): List of message dictionaries.
            for_raw (bool, optional): Return raw response content.
            for_stream (bool, optional): Use streaming mode.
            for_response (bool, optional): Return response object with content.
            tools (list, optional): List of available tools.
            tool_choice (str, optional): Tool choice strategy.
            retry_interaction_policy: Per-run LLM retry interaction policy.
            is_summary_request (bool, optional): Explicit marker set by the
                caller that issues a context-summary request. It is the only
                signal the summary-window guard counts, because the return
                shape of a request is shared by unrelated callers and cannot
                identify a summary request.

        Raises:
            LLMBackToChatError: If an interactive user abandons this turn.
            LLMRetryExhaustedError: If bounded request retries are exhausted.
            LLMRequestTimeoutError: If the request exceeds its wall-clock budget.
        """
        pending_responses = self._get_pending_native_tool_call_responses()
        if pending_responses:
            rsp_obj, rsp_content, sequence, total = pending_responses.popleft()
            logger.debug(
                "dequeued native tool-call response; %s pending",
                len(pending_responses),
            )
            print_info(f"Native tool call {sequence}/{total}")
            return self._return_chat_response(
                rsp_obj,
                rsp_content,
                messages,
                for_raw=for_raw,
                for_response=for_response,
            )

        # A new request starts a new content-verdict budget. Without this reset
        # a verdict from a previous request would count toward the current one
        # and could raise before the current request has been retried at all.
        self.reset_repetition_verdict_count()
        operation_id = uuid4().hex
        _bind_llm_request_operation(operation_id)
        _bind_null_response_operation(operation_id)
        _bind_retry_runtime_operation(operation_id)
        bind_llm_error_operation(operation_id)
        return_mode = "raw" if for_raw else (
            "response_and_parsed" if for_response else "parsed"
        )
        _record_llm_request_event(
            "llm.request.start",
            _build_llm_request_start_payload(
                operation_id=operation_id,
                model_name=_resolve_model_name(self),
                messages=messages,
                stream=for_stream,
                return_mode=return_mode,
            ),
        )
        request_started_at = time.monotonic()
        # The budget is measured from its own baseline instead of from
        # ``request_started_at``, because the two values answer different
        # questions: ``request_started_at`` reports the true age of the request
        # in telemetry, while the budget must measure provider work only. A
        # human decision restarts this baseline, so the time spent waiting for
        # that decision is never charged to the request and the retry the human
        # just authorized starts with a full budget.
        budget_started_at = request_started_at
        # One wall-clock budget for the whole logical request. It is read once
        # per request so every attempt of this request is bounded by the same
        # value, and it covers retry attempts plus backoff sleeps. Without it a
        # request can resend itself for hours while each attempt still looks
        # short, and no caller above this loop can observe the stall.
        request_wall_clock_budget = self._get_request_wall_clock_budget()
        policy = retry_interaction_policy or LLMRetryInteractionPolicy()
        prompt_allowed = policy.can_prompt() and thread_tool.is_main_thread()
        attempts_per_cycle = 18
        # A summary request gets its own attempt budget because a transient
        # provider outage during summarization otherwise ends the turn after a
        # handful of attempts. The larger budget applies only to transient
        # timeout/connection/read failures: any other failure keeps the
        # ordinary cycle budget, so a permanent error is never retried dozens
        # of times.
        summary_attempts = (
            _get_summary_retry_max_attempts()
            if is_summary_request else attempts_per_cycle
        )
        if is_summary_request and request_wall_clock_budget > 0:
            # The wall-clock budget is the outer bound of one logical request.
            # Scaling it with the attempt budget keeps the larger attempt
            # budget reachable; the base value stays tuned by its own variable.
            request_wall_clock_budget = request_wall_clock_budget * (
                summary_attempts / attempts_per_cycle
            )
        # The cycle length stays the ordinary 18 so the cycle-exhaustion prompt
        # appears at the same place as a mainline request. The request's own
        # attempt budget is what a non-prompting run may spend.
        cycle_attempts = attempts_per_cycle
        max_total_attempts = cycle_attempts * (
            policy.max_manual_retry_cycles + 1
        )
        manual_cycle_count = 0
        last_error = None
        retry_reason = "unknown"
        manual_retry_requested = False

        # Bottom-line guard: stop a turn whose recent LLM traffic is dominated
        # by summary requests. It is recorded once per logical request, before
        # the request is sent, because retrying one summary request is still
        # one summary request; counting every provider attempt would end the
        # turn at the fourth attempt and make the attempt budget unreachable.
        # The guard lives on the agent because the default summary processor
        # builds an independent model that a per-model window would never
        # observe. Only the explicit caller marker is counted; the return shape
        # of a request is shared by unrelated callers such as multimodal
        # recognition and session naming, so it cannot identify a summary
        # request.
        summary_guard = _get_agent_summary_window_guard(get_agent_object())
        if summary_guard is not None:
            exceeded, summary_count, window_size, max_summaries = (
                summary_guard.record(is_summary_request)
            )
            if exceeded:
                raise SummaryWindowLimitError(
                    "Summary window limit reached: "
                    f"{summary_count} summary requests in the last "
                    f"{window_size} LLM requests exceeds the limit of "
                    f"{max_summaries}."
                )

        loop_attempts = max_total_attempts if prompt_allowed else summary_attempts
        for total_attempt in range(1, loop_attempts + 1):
            attempt_in_cycle = (total_attempt - 1) % cycle_attempts + 1
            i = attempt_in_cycle - 1
            if (
                    is_summary_request
                    and not prompt_allowed
                    and total_attempt > attempts_per_cycle
                    and retry_reason not in _SUMMARY_TRANSIENT_RETRY_REASONS
                ):
                # Only transient failures may use the larger automatic summary
                # budget. An interactive run follows the mainline cycle prompt
                # instead, so the human decides whether to keep retrying.
                loop_attempts = total_attempt - 1
                break
            # Check the budget before any cycle-exhaustion prompt or backoff
            # sleep, so a stalled request stops instead of paying another wait
            # and asking the human to continue a request that cannot recover.
            # It measures provider work only: a human decision restarts
            # ``budget_started_at``, so the answer the human just gave is never
            # rejected by time that the human themselves spent deciding.
            self._check_request_wall_clock_budget(
                budget_started_at, request_wall_clock_budget, total_attempt,
            )
            if attempt_in_cycle == 1:
                err_count_map = {}
                # The cycle-exhaustion prompt is only reachable when the run
                # permits input. A non-interactive summary request spends its
                # larger budget across several ordinary cycles, so the prompt
                # must stay off instead of calling a missing input function.
                if total_attempt > 1 and prompt_allowed:
                    exhausted_error = LLMRetryExhaustedError(
                        attempts=total_attempt - 1,
                        manual_cycle_count=manual_cycle_count,
                        last_error=last_error,
                        retry_reason=retry_reason,
                    )
                    action = _read_retry_exhaustion_action(
                        policy,
                        allow_retry=(
                            manual_cycle_count < policy.max_manual_retry_cycles
                        ),
                        warning_func=print_warning,
                    )
                    # The human has now intervened, so the counter restarts.
                    # Everything measured so far describes work that the human
                    # has already judged and answered; charging it again would
                    # reject the very retry they just authorized whenever their
                    # decision took longer than the remaining budget.
                    budget_started_at = time.monotonic()
                    if action == "retry":
                        manual_cycle_count += 1
                    elif action == "back":
                        _record_llm_request_event(
                            "llm.request.end",
                            _build_llm_request_end_payload(
                                operation_id=operation_id,
                                model_name=_resolve_model_name(self),
                                outcome="abandoned",
                                attempt_count=total_attempt - 1,
                                duration_sec=time.monotonic() - request_started_at,
                                error_category="LLMBackToChatError",
                            ),
                        )
                        raise LLMBackToChatError(
                            attempts=total_attempt - 1,
                            manual_cycle_count=manual_cycle_count,
                            last_error=last_error,
                            retry_reason=retry_reason,
                        ) from last_error
                    else:
                        # The human deliberately chose Exit: mark it so the
                        # User2Agent loop does not mistake this for automatic
                        # exhaustion and abandon the turn instead of exiting.
                        exhausted_error.explicit_exit = True
                        _record_llm_request_event(
                            "llm.request.end",
                            _build_llm_request_end_payload(
                                operation_id=operation_id,
                                model_name=_resolve_model_name(self),
                                outcome="exhausted",
                                attempt_count=total_attempt - 1,
                                duration_sec=time.monotonic() - request_started_at,
                                error_category="LLMRetryExhaustedError",
                            ),
                        )
                        raise exhausted_error from last_error
            try:
                agent = get_agent_object()
                if agent is not None and hasattr(agent, "_check_hard_interrupt"):
                    agent._check_hard_interrupt()
            except HardInterruptError:
                raise
            except Exception:
                pass

            _observe_llm_request_attempt(total_attempt)
            if attempt_in_cycle > 1:
                sec = 5 if manual_retry_requested else (i % attempts_per_cycle) * 5
                manual_retry_requested = False
                if sec <= 0:
                    sec = 3
                if sec > 120:
                    sec = 120
                print_error(f"[{i}] blocking chat {sec}s ...")
                time.sleep(sec)

            hook__aibase__before__llm_chat_attempt(
                schema_version=1, operation_id=operation_id,
                attempt_number=total_attempt, loop_attempts=loop_attempts,
                stream=bool(for_stream), return_mode=return_mode,
                point_name="hook__aibase__before__llm_chat_attempt", outcome="before",
            )
            attempt_started = time.monotonic()
            try:
                try:
                    with qos_tool.log_if_slow(
                            env_tool.EnvReaderInstance.get(
                                "TOPSAILAI_LLM_SLOW_CHAT_THRESHOLD",
                                default=DEFAULT_LLM_SLOW_CHAT_THRESHOLD,
                                formatter=int,
                            ) or DEFAULT_LLM_SLOW_CHAT_THRESHOLD,
                            f"{LLM_KEYWORD_SERVICE}: slow chat",
                        ) as _info:
                        if for_stream:
                            rsp_obj, rsp_content = self.call_llm_model_by_stream(
                                messages,
                                tools=tools, tool_choice=tool_choice,
                            )
                        else:
                            rsp_obj, rsp_content = self.call_llm_model(
                                messages,
                                tools=tools, tool_choice=tool_choice,
                            )

                        _info["current_tokens"] = self.tokenStat.current_tokens
                        _info["cached_tokens"] = self.tokenStat.current_cached_tokens

                    if for_raw:
                        result = rsp_content
                    else:
                        (
                            rsp_obj,
                            rsp_content,
                            sequence,
                            total,
                        ) = self._split_native_tool_call_response(
                            rsp_obj,
                            rsp_content,
                        )
                        if total > 1:
                            print_info(f"Native tool call {sequence}/{total}")
                        result = self._return_chat_response(
                            rsp_obj,
                            rsp_content,
                            messages,
                            for_response=for_response,
                        )
                except KeyboardInterrupt:
                    if not prompt_allowed:
                        raise
                    if input_yes_or_no(
                            ">>> LLM Retry [yes/no] ", policy.input_func
                        ):
                        # This retries only the same LLM chat request. It does
                        # not restart the Agent loop or repeat any tool call.
                        manual_retry_requested = True
                        continue
                    raise
                except (HardInterruptError, LLMRequestedRetryError,
                        LLMBackToChatError, LLMRetryExhaustedError):
                    raise
                except Exception as error:
                    attempt_duration = time.monotonic() - attempt_started
                    _record_llm_request_failure(
                        total_attempt, error, attempt_duration
                    )
                    if isinstance(error, (
                        JsonError,
                        LLMNullResponseError,
                        LLMServiceSpecialResponseError,
                        LLMSevereRepetitionError,
                    )):
                        self._record_llm_content_mistake()
                    attempt_result = hook__aibase__error__llm_chat_attempt(
                        schema_version=1, operation_id=operation_id,
                        attempt_number=total_attempt, loop_attempts=loop_attempts,
                        stream=bool(for_stream), return_mode=return_mode,
                        point_name="hook__aibase__error__llm_chat_attempt", outcome="error",
                        duration_sec=attempt_duration,
                        error_category=type(error).__name__[:128],
                    )
                    if _adopt_error_recovery_retry(attempt_result, error):
                        last_error = error
                        retry_reason = "error_recovery"
                        continue
                    raise
            except LLMRequestedRetryError as e:
                last_error = e
                retry_reason = "requested_retry"
                continue
            except JsonError as e:
                last_error = e
                retry_reason = "json"
                print_error(f"!!! [{i}] JsonError, {e}")
                continue
            except LLMProviderRateLimitError as e:
                last_error = e
                retry_reason = "rate_limit"
                print_error(
                    f"!!! [{i}] RateLimitError, "
                    f"{self.model_config['api_key'][:7]}, {e}"
                )
                continue
            except LLMNullResponseError as e:
                last_error = e
                retry_reason = "null_response"
                print_error(f"!!! [{i}] LLMNullResponseError, {e}")
                continue
            except TypeError as e:
                last_error = e
                retry_reason = "type_error"
                print_error(f"!!! [{i}] TypeError, {e}")
                continue
            except LLMProviderInternalServerError as e:
                last_error = e
                retry_reason = "internal_server"
                print_error(f"!!! [{i}] InternalServerError, {e}")
                err_count_map["InternalServerError"] = (
                    err_count_map.get("InternalServerError", 0) + 1
                )
                if err_count_map["InternalServerError"] > 5:
                    self.rebuild_llm_models()
                continue
            except LLMProviderTimeoutError as e:
                last_error = e
                retry_reason = "timeout"
                print_error(f"!!! [{i}] APITimeoutError, {e}")
                continue
            except LLMProviderConnectionError as e:
                last_error = e
                retry_reason = "connection"
                print_error(f"!!! [{i}] APIConnectionError, {e}")
                continue
            except LLMProviderPermissionDeniedError as e:
                last_error = e
                retry_reason = "permission_denied"
                print_error(f"!!! [{i}] PermissionDeniedError, {e}")
                continue
            except LLMProviderBadRequestError as e:
                last_error = e
                retry_reason = "bad_request"
                print_error(f"!!! [{i}] BadRequestError, {e}")
                e_str = str(e).lower()
                if "exceed" in e_str or "maximum context" in e_str:
                    _record_llm_request_event(
                        "llm.request.end",
                        _build_llm_request_end_payload(
                            operation_id=operation_id,
                            model_name=_resolve_model_name(self),
                            outcome="failed",
                            attempt_count=total_attempt,
                            duration_sec=time.monotonic() - request_started_at,
                            error_category="LLMProviderBadRequestError",
                        ),
                    )
                    raise

                marker = _match_non_retryable_bad_request(e_str)
                if marker:
                    _record_llm_request_event(
                        "llm.request.end",
                        _build_llm_request_end_payload(
                            operation_id=operation_id,
                            model_name=_resolve_model_name(self),
                            outcome="failed",
                            attempt_count=total_attempt,
                            duration_sec=time.monotonic() - request_started_at,
                            error_category="LLMProviderBadRequestError",
                        ),
                    )
                    raise LLMProviderBadRequestError(
                        "Non-retryable request-shape 400 "
                        f"(matched marker: '{marker}'). The request payload is "
                        "malformed, most likely the Agent2LLM context contains an "
                        "unpaired assistant tool call or tool output after context "
                        "summarization or pruning; retrying cannot recover. "
                        f"Original error: {e}",
                        response=e.response,
                        body=e.body,
                    ) from e
                continue
            except LLMProviderReadError as e:
                last_error = e
                retry_reason = "read_error"
                print_error(f"!!! [{i}] ReadError, {e}")
                continue
            except LLMSevereRepetitionError as e:
                # A repetition verdict is computed from the response content,
                # so resending the identical request cannot change it. The
                # consecutive-verdict fallback raises this specialized error
                # once the content-verdict budget is spent; catch it before the
                # generic ModelServiceError branch, which would otherwise treat
                # it as retryable and keep resending the same request.
                print_error(f"!!! [{i}] {LLM_KEYWORD_SERVICE}: {e}")
                raise
            except LLMRequestTimeoutError as e:
                # The wall-clock budget is measured from the start of this
                # request, so it is already spent. Catch it before the generic
                # ModelServiceError branch, which would otherwise treat it as
                # retryable and resend the very request the budget exists to
                # stop.
                print_error(f"!!! [{i}] {LLM_KEYWORD_SERVICE}: {e}")
                _record_llm_request_event(
                    "llm.request.end",
                    _build_llm_request_end_payload(
                        operation_id=operation_id,
                        model_name=_resolve_model_name(self),
                        outcome="failed",
                        attempt_count=total_attempt,
                        duration_sec=time.monotonic() - request_started_at,
                        error_category="LLMRequestTimeoutError",
                    ),
                )
                raise
            except ModelServiceError as e:
                last_error = e
                retry_reason = (
                    "special_response"
                    if isinstance(e, LLMServiceSpecialResponseError)
                    else "model_service"
                )
                e_str = str(e).lower()
                if "token exceed" in e_str:
                    raise

                sec = 30
                if "bad_request" in e_str or "bad request" in e_str:
                    sec = 1
                if isinstance(e, LLMServiceSpecialResponseError):
                    sec = random.choice(
                        _LLM_SERVICE_SPECIAL_RESPONSE_SLEEP_SECONDS
                    )

                print_error(f"!!! [{i}] {LLM_KEYWORD_SERVICE}: {e}")
                print_error(f"blocking chat {sec}s ...")
                time.sleep(sec)
                continue
            except (
                HardInterruptError,
                LLMBackToChatError,
                LLMRetryExhaustedError,
                SummaryWindowLimitError,
            ):
                # These signals control a higher-level flow and must never
                # be mistaken for retryable provider failures.
                raise
            except AttributeError as e:
                # An AttributeError means this process received a value whose
                # shape violates an internal contract, for example a step that
                # is not an object. Retrying the same request cannot repair a
                # local programming defect, and the bounded retry loop would
                # otherwise spend up to 18 attempts with long sleeps before
                # reporting a misleading provider failure. Surface it at once.
                print_error(f"!!! [{i}] AttributeError, {e}")
                logger.exception("internal attribute error: %s", e)
                raise
            except Exception as e:
                last_error = e
                if self._is_special_response_for_retry(e):
                    retry_reason = "special_response"
                    sec = random.choice(
                        _LLM_SERVICE_SPECIAL_RESPONSE_SLEEP_SECONDS
                    )
                    print_error(f"!!! [{i}] {LLM_KEYWORD_SERVICE}: {e}")
                    print_error(f"blocking chat {sec}s ...")
                    time.sleep(sec)
                    continue

                retry_reason = "unknown"
                print_error(f"Some errors have occurred: [{e}]")
                logger.exception("some errors have occurred: %s", e)
                if prompt_allowed:
                    if input_yes_or_no(
                            ">>> LLM Retry [yes/no] ", policy.input_func
                        ):
                        # Continue this LLM chat request with the same
                        # messages; never retry the Agent loop here.
                        manual_retry_requested = True
                        continue
                    raise
                # Non-interactive callers must never block for input. The
                # same LLM chat request continues its bounded auto-retries.
                continue

            hook__aibase__after__llm_chat_attempt(
                schema_version=1, operation_id=operation_id,
                attempt_number=total_attempt, loop_attempts=loop_attempts,
                stream=bool(for_stream), return_mode=return_mode,
                point_name="hook__aibase__after__llm_chat_attempt", outcome="success",
                duration_sec=time.monotonic() - attempt_started,
            )
            _record_llm_request_event(
                "llm.request.end",
                _build_llm_request_end_payload(
                    operation_id=operation_id,
                    model_name=_resolve_model_name(self),
                    outcome="success",
                    attempt_count=total_attempt,
                    duration_sec=time.monotonic() - request_started_at,
                ),
            )
            return result

        _record_llm_request_event(
            "llm.request.end",
            _build_llm_request_end_payload(
                operation_id=operation_id,
                model_name=_resolve_model_name(self),
                outcome="exhausted",
                attempt_count=loop_attempts,
                duration_sec=time.monotonic() - request_started_at,
                error_category=type(last_error).__name__ if last_error else None,
            ),
        )
        raise LLMRetryExhaustedError(
            attempts=loop_attempts,
            manual_cycle_count=manual_cycle_count,
            last_error=last_error,
            retry_reason=retry_reason,
        ) from last_error
