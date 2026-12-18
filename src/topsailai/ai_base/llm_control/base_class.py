'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-02-27
  Purpose:
'''

import copy
import random
import simplejson

from topsailai.logger import logger
from topsailai.utils import (
    env_tool,
    format_tool,
    message_tool,
    text_tool,
)
from topsailai.utils.env_tool import EnvReaderInstance  # For test compatibility
from topsailai.utils.thread_local_tool import get_agent_object
from topsailai.utils.print_tool import (
    print_debug,
    print_error,
    print_critical,
)
from topsailai.ai_base.constants import (
    LLM_KEYWORD_MISTAKE,
)
from topsailai.context.llm_request_stat import LLMRequestStat
from topsailai.context.llm_state_visualizer import LLMStateVisualizer
from topsailai.context.token import (
    TokenStat,
    count_tokens,
)

from .message import (
    format_messages,
    format_response,
)
from .exception import (
    LLMNullResponseError,
    ModelServiceError,
    LLMServiceSpecialResponseError,
    LLMSevereRepetitionError,
)
from ..llm_hooks.executor import hook_execute
from .configuration import (
    parse_model_settings,
    merge_dicts,
    get_configured_extra_body,
    get_configured_model_extra_body,
)


class LLMModelBase(object):
    """
    Main LLM model class for handling interactions with language models.

    This class provides a unified interface for communicating with various
    LLM providers through the OpenAI-compatible API. It supports multiple
    models, token tracking, content sending, and error handling.

    Attributes:
        max_tokens (int): Maximum tokens to generate
        temperature (float): Sampling temperature
        top_p (float): Nucleus sampling parameter
        frequency_penalty (float): Frequency penalty for repetition control
        model_name (str): Name of the model to use
        model_config (dict): Current model configuration
        model: Current model object for API calls
        models (list): List of available model configurations
        tokenStat (TokenStat): Token statistics tracker
        content_senders (list): List of content sender instances
    """
    def __init__(
            self,
            max_tokens=8000,
            temperature=0.3,
            top_p=0.97,
            frequency_penalty=0.0,
            model_name=None,
            llm_request_stat=None,
            state_visualizer=None,
        ):
        """
        Initialize the LLM model with configuration parameters.

        Args:
            max_tokens (int, optional): Maximum tokens per response. Defaults to 8000.
            temperature (float, optional): Sampling temperature (0.0 to 1.0). Defaults to 0.3.
            top_p (float, optional): Nucleus sampling parameter. Defaults to 0.97.
            frequency_penalty (float, optional): Frequency penalty. Defaults to 0.0.
            model_name (str, optional): Model name. Defaults to environment variable or DeepSeek-V3.1-Terminus.
            llm_request_stat (LLMRequestStat, optional): Context-local request tracker.
            state_visualizer (LLMStateVisualizer, optional): Context-local state visualizer.
        """
        self.max_tokens = EnvReaderInstance.get_with_fallback(
            "TOPSAILAI_MAX_COMPLETION_TOKENS", "MAX_TOKENS",
            default=max_tokens, formatter=int,
        )
        self.temperature = EnvReaderInstance.get_with_fallback(
            "TOPSAILAI_TEMPERATURE", "TEMPERATURE",
            default=temperature, formatter=float,
        )
        self.top_p = EnvReaderInstance.get_with_fallback(
            "TOPSAILAI_TOP_P", "TOP_P", default=top_p, formatter=float,
        )
        self.frequency_penalty = EnvReaderInstance.get_with_fallback(
            "TOPSAILAI_FREQUENCY_PENALTY", "FREQUENCY_PENALTY",
            default=frequency_penalty, formatter=float,
        )

        self.model_name = model_name or self.get_model_name()
        self.model_config = {"api_key": "", "api_base": ""} # in using
        self.model = self.get_llm_model() # in using

        # multiple models, list_dict, _model=self.get_llm_model(model_config)
        self.models = [] # supported
        self.get_llm_models()

        logger.info(f"model={self.model_name}, max_tokens={self.max_tokens}")

        self.tokenStat = TokenStat(id(self))
        self.llm_request_stat = llm_request_stat or LLMRequestStat()
        self.state_visualizer = state_visualizer or LLMStateVisualizer(
            self.llm_request_stat
        )

        self.content_senders = [] # instances of base class ContentSender

        # Consecutive repetition verdicts inside the current request. The
        # verdict is produced per attempt, so this counter must live on the
        # model object to survive across attempts of the same request. It is
        # reset when a response passes the check and at the start of each new
        # request, so an occasional verdict cannot accumulate across unrelated
        # requests.
        self._consecutive_repetition_verdicts = 0

    def reset_repetition_verdict_count(self):
        """Clear the consecutive repetition verdict count for a new request."""
        self._consecutive_repetition_verdicts = 0

    def _get_repetition_verdict_limit(self):
        """Return how many consecutive verdicts are tolerated before raising.

        The limit is read at call time so an operator can tune it on a running
        process. A value below ``1`` is treated as ``1``, because a limit of
        zero would raise on the first verdict and remove the retry that
        normally recovers a transient repetition.
        """
        limit = EnvReaderInstance.get(
            "TOPSAILAI_SEVERE_REPETITION_MAX_CONSECUTIVE",
            default=2,
            formatter=int,
        )
        if limit is None or limit < 1:
            return 1
        return limit

    def _record_repetition_verdict(self):
        """Count one repetition verdict and raise once the limit is reached.

        Raises:
            LLMSevereRepetitionError: When the consecutive verdict count
                reaches the configured limit. Retrying cannot fix a content
                verdict, so the request must stop instead of resending the
                identical prompt.
        """
        self._consecutive_repetition_verdicts += 1
        limit = self._get_repetition_verdict_limit()
        if self._consecutive_repetition_verdicts >= limit:
            raise LLMSevereRepetitionError(
                f"{LLM_KEYWORD_MISTAKE}: Severe repetition detected "
                f"{self._consecutive_repetition_verdicts} consecutive times; "
                f"retrying cannot change the verdict"
            )

    def _get_llm_request_stat(self):
        """Return this model's request tracker, creating a local legacy fallback."""
        request_stat = getattr(self, "llm_request_stat", None)
        if request_stat is None:
            request_stat = LLMRequestStat()
            self.llm_request_stat = request_stat
        return request_stat

    def _get_state_visualizer(self):
        """Return this model's visualizer, creating a local legacy fallback."""
        visualizer = getattr(self, "state_visualizer", None)
        if visualizer is None:
            visualizer = LLMStateVisualizer(self._get_llm_request_stat())
            self.state_visualizer = visualizer
        return visualizer

    def _record_llm_request_stat(self, record_method_name):
        """Apply one statistics update without producing duplicate output."""
        request_stat = self._get_llm_request_stat()
        getattr(request_stat, record_method_name)()

    def _start_llm_request(self):
        """Record one provider attempt and return its duration ticket."""
        return self._get_llm_request_stat().start_request()

    def _pause_llm_request(self, ticket):
        """Pause timing immediately after one provider I/O operation."""
        self._get_llm_request_stat().pause_request(ticket)

    def _resume_llm_request(self, ticket):
        """Resume timing immediately before the next provider I/O operation."""
        self._get_llm_request_stat().resume_request(ticket)

    def _finish_llm_request(self, ticket):
        """Record the accumulated provider request/response duration."""
        self._get_llm_request_stat().finish_request(ticket)

    def _record_llm_request(self):
        """Record one provider request attempt without duration tracking."""
        self._record_llm_request_stat("record_request")

    def _record_llm_request_success(self):
        """Record one successful provider request."""
        self._record_llm_request_stat("record_request_success")

    def _record_llm_request_failure(self):
        """Record one failed provider request."""
        self._record_llm_request_stat("record_request_failure")

    def _record_llm_content_mistake(self):
        """Record one failed attempt caused by unusable LLM response content."""
        self._record_llm_request_stat("record_content_mistake")

    def _record_llm_response_content_error(self):
        """Record one tool-response content error."""
        self._record_llm_request_stat("record_response_content_error")

    def __str__(self) -> str:
        parts = {
            # basic config
            "model_name": self.model_name,
            "api_base": self.model_config.get("api_base") or self.get_api_base(),
            "api_key": (self.model_config.get("api_key") or self.get_api_key() or "")[:7] + "...",
            "models_count": len(self.models),

            # advance config
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "frequency_penalty": self.frequency_penalty,
        }
        result = "\n"
        # agent indent is 2, llm indent is 4
        for k, v in parts.items():
            result += f"    {k}={v}\n"
        return result

    #################################################################################
    # NotImplemented
    #################################################################################
    def get_model_name(self, default=""):
        """ return a model name """
        raise NotImplementedError

    def get_api_base(self, default=None):
        """ return the provider API base URL """
        raise NotImplementedError

    def get_api_key(self, default=""):
        """ return the provider API key """
        raise NotImplementedError

    def get_llm_model(self, api_key=None, api_base=None):
        """ create a model object """
        raise NotImplementedError

    def get_response_message(self, response):
        """ Extract the message from the API response. """
        raise NotImplementedError

    def chat(self, *args, **kwargs):
        raise NotImplementedError

    #################################################################################
    # base functions
    #################################################################################

    def get_response_usage(self, response):
        """Return provider usage metadata when the response exposes it."""
        try:
            return response.usage
        except Exception:
            pass
        return None

    def _return_chat_response(
            self,
            rsp_obj,
            rsp_content,
            messages,
            for_raw=False,
            for_response=False,
        ):
        """Format a response with the base module's default adapters."""
        return self._return_chat_response_with_adapters(
            rsp_obj,
            rsp_content,
            messages,
            for_raw=for_raw,
            for_response=for_response,
            get_agent_object_fn=get_agent_object,
            hook_execute_fn=hook_execute,
            format_response_fn=format_response,
        )

    def _return_chat_response_with_adapters(
            self,
            rsp_obj,
            rsp_content,
            messages,
            for_raw=False,
            for_response=False,
            *,
            get_agent_object_fn,
            hook_execute_fn,
            format_response_fn,
        ):
        """Format and return one response through caller-provided adapters."""
        if for_raw:
            return rsp_content

        if get_agent_object_fn() is not None:
            rsp_content = hook_execute_fn(
                "TOPSAILAI_HOOK_AFTER_LLM_RESPONSE", rsp_content
            )
        result = format_response_fn(rsp_content, rsp_obj, messages=messages)
        if not result:
            raise TypeError("null of response content: [%s]" % rsp_content)
        if for_response:
            return rsp_obj, result
        return result

    def send_content(self, content):
        """
        Send content through all registered content senders.

        Args:
            content (str): The content to send through all registered senders
        """
        for sender in self.content_senders:
            sender.send(content)
        return

    def snapshot_llm_model_leases(self):
        """Return provider-owned lease identities for transactional replacement.

        Providers without pooled resources use ``None`` as a no-op snapshot.
        Pooled providers override this hook so lifecycle code can distinguish
        leases even when several leases expose the same shared SDK resource.
        """
        return None

    def release_llm_model_leases(self, handles) -> int:
        """Release exact provider-owned leases when the provider supports them."""
        return 0

    def release_llm_model_leases_after(self, snapshot) -> int:
        """Release leases acquired after a snapshot when supported."""
        return 0

    def release_all_llm_models(self) -> int:
        """Release all provider-owned leases when the provider supports them."""
        return 0

    def invalidate_llm_model(self, chat_model) -> bool:
        """Retire a specific provider client only during an explicit refresh.

        Ordinary provider errors must not invalidate a process-global client:
        another model may be using the same SDK object successfully. Pooled
        providers may override this hook for confirmed local client corruption
        or an explicitly requested forced configuration refresh.
        """
        return False

    def close(self) -> None:
        """Release local leases and stop workers; repeated calls are safe.

        Releasing a lease deliberately does not close the process-global SDK
        client. The global pool keeps a valid idle client reusable and protects
        clients that are still leased by other model instances.
        """
        self.release_all_llm_models()
        visualizer = getattr(self, "state_visualizer", None)
        if visualizer is not None:
            visualizer.stop()
        token_stat = getattr(self, "tokenStat", None)
        if token_stat is not None:
            token_stat.flag_running = False

    def __del__(self):
        """Best-effort cleanup for callers that do not explicitly close the model."""
        self.close()

    @property
    def chat_model(self):
        """
        Get an available model object for chatting.

        If multiple models are configured, randomly selects one from the available pool.

        Returns:
            object: The chat model object for API calls
        """
        if self.models:
            self.model_config = random.choice(self.models)
            self.model = self.model_config["_model"]
        return self.model

    def _build_llm_models(self, model_settings):
        """Acquire all configured failover resources as one temporary set."""
        built_models = []
        for source_config in model_settings:
            model_config = dict(source_config)
            model_config["_model"] = self.get_llm_model(
                api_key=model_config["api_key"],
                api_base=model_config.get("api_base"),
            )
            built_models.append(model_config)
        return built_models

    def get_llm_models(self):
        """Build and append failover models from the configured model routes."""
        model_settings = parse_model_settings()
        if not model_settings:
            return None
        lease_snapshot = self.snapshot_llm_model_leases()
        try:
            built_models = self._build_llm_models(model_settings)
        except Exception:
            # A failed initial failover build owns only leases acquired after
            # this snapshot; exact handles avoid releasing an older lease that
            # exposes the same process-global ``chat.completions`` resource.
            self.release_llm_model_leases_after(lease_snapshot)
            raise
        self.models.extend(built_models)
        return self.models

    def rebuild_llm_models(self, force_refresh=False, failed_model=None):
        """Transactionally rebuild default and failover routes.

        Normal rebuilds deliberately acquire from the process-global pool and
        therefore reuse matching SDK clients. ``force_refresh`` is only for a
        confirmed local transport failure or explicit configuration refresh;
        rate limits and ordinary provider 5xx responses must use the normal
        path so one caller cannot unnecessarily retire a globally shared client.
        """
        old_leases = self.snapshot_llm_model_leases()
        if force_refresh:
            # Generation invalidation is targeted to the client that actually
            # failed. Existing leases keep that retired generation alive while
            # replacement acquisition creates the next generation.
            self.invalidate_llm_model(failed_model or self.model)

        model_settings = parse_model_settings()
        try:
            new_model = self.get_llm_model()
            new_models = self._build_llm_models(model_settings)
        except Exception:
            # Keep the complete old state published and usable. Only temporary
            # leases acquired by this attempt are released; other model owners
            # and this instance's old generation remain untouched.
            self.release_llm_model_leases_after(old_leases)
            raise

        # Acquire the complete replacement before publishing any field. This
        # prevents readers from seeing a mixed default/failover model set.
        self.model = new_model
        self.model_config = {"api_key": "", "api_base": ""}
        self.models = new_models

        # Release exact old handles only after the replacement is visible.
        # Releasing leases never closes a current globally shared SDK client.
        self.release_llm_model_leases(old_leases)
        return self.models or None

    def build_parameters_for_chat(self, messages, stream=False, tools=None, tool_choice="auto", **options):
        """
        Build parameters for the chat completion API call.

        Args:
            messages (list): List of message dictionaries
            stream (bool, optional): Whether to stream the response. Defaults to False.
            tools (list, optional): List of tools available to the model. Defaults to None.
            tool_choice (str, optional): Tool choice strategy. Defaults to "auto".

        Returns:
            dict: Parameters dictionary for the chat completion API
        """
        messages = copy.deepcopy(messages)
        message_tool.normalize_message_tool_calls(messages, logger=logger)
        messages = format_messages(messages, key_name="step_name", value_name="raw_text")
        message_tool.normalize_message_tool_calls(messages, logger=logger)
        messages = message_tool.drop_unpaired_tool_calls(messages, logger=logger)
        params = dict(
            model=self.model_name,
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            top_p=self.top_p,
            frequency_penalty=self.frequency_penalty,
            n=1,
            stop=None,
            stream=stream,
        )

        if stream:
            params.update(
                dict(
                    stream_options={"include_usage": True}
                )
            )

        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        # parallel_tool_calls
        if options.get("parallel_tool_calls") is not None:
            params["parallel_tool_calls"] = options["parallel_tool_calls"]
        if "parallel_tool_calls" not in params and not EnvReaderInstance.is_not_config("TOPSAILAI_ENABLE_PARALLEL_TOOL_CALLS"):
            params["parallel_tool_calls"] = EnvReaderInstance.check_bool("TOPSAILAI_ENABLE_PARALLEL_TOOL_CALLS")

        extra_body = options.get("extra_body")
        if extra_body is not None:
            params["extra_body"] = copy.deepcopy(extra_body)
        configured_extra_body = get_configured_extra_body()
        if configured_extra_body:
            params["extra_body"] = merge_dicts(
                params.get("extra_body", {}), configured_extra_body
            )
        model_extra_body = get_configured_model_extra_body(self.model_name)
        if model_extra_body:
            params["extra_body"] = merge_dicts(
                params.get("extra_body", {}), model_extra_body
            )

        return params

    def debug_response(self, response, content):
        """
        Print debug information about the response if in debug mode.

        Args:
            response: The API response object
            content (str): The response content string
        """
        if not env_tool.is_debug_mode():
            return

        if content is None:
            return
        if response is None:
            return

        content = content.strip()

        def _need_print() -> bool:
            if not content:
                return True
            #if 'tool_call' in content:
            #    return True
            #if '"action"' in content and '"tool_call":' not in content:
            #    return True
            return False

        if _need_print():
            print_debug("[RESPONSE] \n" + simplejson.dumps(response.__dict__, indent=2, ensure_ascii=False, default=str))

        return

    def check_response_content(self, rsp_obj, rsp_content:str):
        """ if error, raise sth. """
        # debug only
        try:
            self.debug_response(rsp_obj, rsp_content)
        except Exception as e:
            print_error(f"[DEBUG] {e}")

        # check content
        if rsp_content is None:
            raise LLMNullResponseError("LLM response content is null")

        rsp_content = rsp_content.strip()

        if not rsp_content:
            raise LLMNullResponseError("LLM response content is blank")

        # special responses that should trigger a retry
        if self._is_special_response_for_retry(rsp_content):
            raise LLMServiceSpecialResponseError(
                f"LLM returned a special response that requires retry: {rsp_content!r}"
            )

        # exceed max tokens
        txt_content = str(rsp_content)
        max_tokens = self.max_tokens
        current_tokens = count_tokens(txt_content)
        if (current_tokens+max_tokens*0.1) >= max_tokens:
            repetition_result = text_tool.check_repetition(txt_content)
            if repetition_result.get("has_severe_repetition"):
                error_msg = f"{LLM_KEYWORD_MISTAKE}: Severe repetition loop pattern detected!"
                print_critical(f"{error_msg} {repetition_result}")
                if EnvReaderInstance.check_bool(
                    "TOPSAILAI_REFUSE_SEVERE_REPETITION", False
                ):
                    # Count the verdict before raising. A single verdict stays
                    # retryable, because a transient repetition usually clears
                    # on the next attempt; reaching the configured limit raises
                    # a specialized error that the retry loop must not swallow.
                    self._record_repetition_verdict()
                    raise ModelServiceError(error_msg, repetition_result)

        # The response passed every content check, so the consecutive verdict
        # streak is broken and must not carry into the next attempt.
        self.reset_repetition_verdict_count()
        return

    def _is_special_response_for_retry(self, response):
        """Return whether a value exactly matches a configured special response."""
        if response is None:
            return False
        return str(response).strip() in self._get_special_responses_for_retry()

    def _get_special_responses_for_retry(self):
        """Parse TOPSAILAI_LLM_SPECIAL_RESPONSES_FOR_RETRY into exact-match strings."""
        raw = EnvReaderInstance.get("TOPSAILAI_LLM_SPECIAL_RESPONSES_FOR_RETRY", default="[]")
        if not raw or not raw.strip():
            return []
        try:
            parsed = simplejson.loads(raw.strip())
        except Exception:
            logger.warning("invalid JSON in TOPSAILAI_LLM_SPECIAL_RESPONSES_FOR_RETRY: %s", raw)
            return []
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if item is not None]
        return []

    def format_null_response_content(self, rsp_obj, rsp_content:str) -> str:
        if rsp_content:
            return rsp_content

        ccm = self.get_response_message(rsp_obj)
        if ccm.tool_calls:
            # Native tool_call carried on rsp_obj: no mistake log needed.
            return format_tool.TOPSAILAI_STEP_ACTION
        return rsp_content


    def fix_response_content(self, rsp_obj, rsp_content:str) -> str:
        """ return new response content """
        if not rsp_content:
            rsp_content = self.format_null_response_content(rsp_obj, rsp_content)

        return rsp_content
