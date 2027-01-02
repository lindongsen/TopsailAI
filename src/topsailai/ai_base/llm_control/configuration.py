"""Provider-neutral LLM configuration helpers.

This module owns stateless helpers that read and merge LLM configuration from
the environment: model-settings parsing, JSON-object environment parsing, and
the global / model-specific ``extra_body`` configuration. It is intentionally
provider-neutral: it does not import OpenAI, HTTPX, or HTTPCore.
``LLMModelBase.build_parameters_for_chat`` remains responsible for assembling
the chat-request parameters and applying these helpers.
"""

import copy
import simplejson

from topsailai.logger import logger
from topsailai.utils import format_tool
from topsailai.utils.env_tool import EnvReaderInstance


def parse_model_settings():
    """Parse model settings from the MODEL_SETTINGS environment variable.

    The variable should contain settings in the format: key1=value1,key2=value2;key3=value3,key4=value4

    Items are separated by ';', and within each item, key-value pairs are separated by ','.

    Each key-value pair is separated by '='.

    Returns a list of dictionaries, where each dictionary represents one item.

    Example:

        MODEL_SETTINGS="k1_a=v1_a,k2_a=v2_a;k1_b=v1_b,k2_b=v2_b"

        Returns: [{"k1_a": "v1_a", "k2_a": "v2_a"}, {"k1_b": "v1_b", "k2_b": "v2_b"}]

    """
    items = EnvReaderInstance.get_list_str("TOPSAILAI_MODEL_SETTINGS", separator=';') or \
        EnvReaderInstance.get_list_str("MODEL_SETTINGS", separator=';')
    result = []
    if not items:
        return result
    for item in items:
        d = format_tool.parse_str_to_dict(item, item_separator=',', kv_separator='=', kv_strip=True)
        if d:
            result.append(d)
    return result


def merge_dicts(base, override):
    """Recursively merge dictionaries, giving override values precedence."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = merge_dicts(merged[key], value)
            continue
        merged[key] = copy.deepcopy(value)
    return merged


def get_json_object_from_env(key):
    """Parse an optional JSON object from an environment variable."""
    raw = EnvReaderInstance.get(key, default="")
    if not raw or not raw.strip():
        return {}
    try:
        parsed = simplejson.loads(raw.strip())
    except Exception:
        logger.warning("invalid JSON in %s: %s", key, raw)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("%s must be a JSON object", key)
        return {}
    return parsed


NULL_RESPONSE_RECOVERY_DEFAULT_MESSAGE = "continue"


def get_null_response_recovery_config(env_reader=None):
    """Return request-scoped null-response recovery configuration."""
    if env_reader is None:
        env_reader = EnvReaderInstance
    enabled = env_reader.check_bool(
        "TOPSAILAI_LLM_NULL_RESPONSE_RECOVERY_ENABLED",
        default=True,
    )
    message = env_reader.get(
        "TOPSAILAI_LLM_NULL_RESPONSE_RECOVERY_MESSAGE",
        default=NULL_RESPONSE_RECOVERY_DEFAULT_MESSAGE,
    )
    if not isinstance(message, str) or not message.strip():
        message = NULL_RESPONSE_RECOVERY_DEFAULT_MESSAGE
    return enabled, message


LLM_ERROR_RECOVERY_DEFAULT_MESSAGE = "continue"

# Error categories that may recover by injecting one message and retrying once.
# The table is the extension point: a new LLM failure scenario is added here
# instead of adding a new code path.
LLM_ERROR_RECOVERY_CATEGORIES = (
    "LLMSevereRepetitionError",
)


def get_llm_error_recovery_config(category, env_reader=None):
    """Return the injection-and-retry configuration of one error category.

    The mechanism is deliberately general: any LLM error category registered in
    ``LLM_ERROR_RECOVERY_CATEGORIES`` can recover by injecting one message and
    retrying once, so a new failure scenario is a table entry rather than a new
    code path.

    Args:
        category: The error category name, for example
            ``"LLMSevereRepetitionError"``.
        env_reader: Optional reader exposing ``get`` and ``check_bool``.
            Defaults to ``EnvReaderInstance``.

    Returns:
        tuple: ``(enabled, message, max_times)``. ``enabled`` is ``False`` for
        an unregistered category or when the switch is explicitly turned off;
        a registered category is enabled by default. ``message`` falls back to
        the default when it is not a non-empty string. ``max_times`` is a
        positive injection budget; a boolean, non-positive, or invalid value
        falls back to the default.
    """
    if env_reader is None:
        env_reader = EnvReaderInstance
    if category not in LLM_ERROR_RECOVERY_CATEGORIES:
        return False, LLM_ERROR_RECOVERY_DEFAULT_MESSAGE, 1
    enabled = env_reader.check_bool(
        "TOPSAILAI_LLM_ERROR_RECOVERY_ENABLED",
        default=True,
    )
    message = env_reader.get(
        "TOPSAILAI_LLM_ERROR_RECOVERY_MESSAGE",
        default=LLM_ERROR_RECOVERY_DEFAULT_MESSAGE,
    )
    if not isinstance(message, str) or not message.strip():
        message = LLM_ERROR_RECOVERY_DEFAULT_MESSAGE
    raw = env_reader.get(
        "TOPSAILAI_LLM_ERROR_RECOVERY_MAX_TIMES",
        default=1,
    )
    if isinstance(raw, bool):
        max_times = 1
    else:
        try:
            max_times = int(raw)
        except (TypeError, ValueError):
            max_times = 1
        if max_times <= 0:
            max_times = 1
    return enabled, message, max_times


LLM_REQUEST_RETRY_STATE_DEFAULT_THRESHOLD = 3


def get_llm_request_retry_state_threshold(env_reader=None):
    """Return the request-scoped retry-state threshold; zero disables it."""
    if env_reader is None:
        env_reader = EnvReaderInstance
    raw = env_reader.get(
        "TOPSAILAI_LLM_REQUEST_RETRY_STATE_THRESHOLD",
        default=LLM_REQUEST_RETRY_STATE_DEFAULT_THRESHOLD,
    )
    if isinstance(raw, bool):
        return LLM_REQUEST_RETRY_STATE_DEFAULT_THRESHOLD
    try:
        threshold = int(raw)
    except (TypeError, ValueError):
        return LLM_REQUEST_RETRY_STATE_DEFAULT_THRESHOLD
    if threshold < 0:
        return LLM_REQUEST_RETRY_STATE_DEFAULT_THRESHOLD
    return threshold


LLM_REQUEST_WALL_CLOCK_BUDGET_DEFAULT_SEC = 1800


def get_llm_request_wall_clock_budget(env_reader=None):
    """Return the wall-clock budget of one logical LLM request in seconds.

    The budget is measured from the start of the request and covers every
    retry attempt plus every backoff sleep, because a request can stall while
    each individual attempt still looks short. It is read at call time so an
    operator can tune it on a running process.

    Args:
        env_reader: Optional reader exposing ``get``. Defaults to
            ``EnvReaderInstance``.

    Returns:
        float: Budget in seconds. ``0`` disables the budget; a negative or
        invalid value falls back to the default.
    """
    if env_reader is None:
        env_reader = EnvReaderInstance
    raw = env_reader.get(
        "TOPSAILAI_LLM_REQUEST_WALL_CLOCK_BUDGET_SEC",
        default=LLM_REQUEST_WALL_CLOCK_BUDGET_DEFAULT_SEC,
    )
    if isinstance(raw, bool):
        return float(LLM_REQUEST_WALL_CLOCK_BUDGET_DEFAULT_SEC)
    try:
        budget = float(raw)
    except (TypeError, ValueError):
        return float(LLM_REQUEST_WALL_CLOCK_BUDGET_DEFAULT_SEC)
    if budget < 0:
        return float(LLM_REQUEST_WALL_CLOCK_BUDGET_DEFAULT_SEC)
    return budget


SUMMARY_RETRY_MAX_ATTEMPTS_DEFAULT = 60


def get_summary_retry_max_attempts(env_reader=None):
    """Return the attempt budget of one summary LLM request.

    A summary request is retried far more times than an ordinary request
    because a transient provider outage during summarization otherwise ends the
    turn after a handful of attempts. The value is read at call time so an
    operator can tune it on a running process.

    Args:
        env_reader: Optional reader exposing ``get``. Defaults to
            ``EnvReaderInstance``.

    Returns:
        int: Positive attempt budget. A non-positive, boolean, or invalid value
        falls back to the default.
    """
    if env_reader is None:
        env_reader = EnvReaderInstance
    raw = env_reader.get(
        "TOPSAILAI_SUMMARY_RETRY_MAX_ATTEMPTS",
        default=SUMMARY_RETRY_MAX_ATTEMPTS_DEFAULT,
    )
    if isinstance(raw, bool):
        return SUMMARY_RETRY_MAX_ATTEMPTS_DEFAULT
    try:
        attempts = int(raw)
    except (TypeError, ValueError):
        return SUMMARY_RETRY_MAX_ATTEMPTS_DEFAULT
    if attempts <= 0:
        return SUMMARY_RETRY_MAX_ATTEMPTS_DEFAULT
    return attempts


def get_configured_extra_body():
    """Parse provider-specific fields from TOPSAILAI_LLM_EXTRA_BODY."""
    return get_json_object_from_env("TOPSAILAI_LLM_EXTRA_BODY")


def get_configured_model_extra_body(model_name):
    """Return provider-specific fields configured for an exact model name."""
    configured_map = get_json_object_from_env(
        "TOPSAILAI_LLM_EXTRA_BODY_MAP"
    )
    model_extra_body = configured_map.get(model_name)
    if model_extra_body is None:
        return {}
    if not isinstance(model_extra_body, dict):
        logger.warning(
            "TOPSAILAI_LLM_EXTRA_BODY_MAP value for model %s must be a JSON object",
            model_name,
        )
        return {}
    return model_extra_body


def get_first_byte_timeout_config(env_reader=None):
    """Read first-byte timeout configuration from environment variables.

    Args:
        env_reader: Optional reader exposing ``get`` and ``check_bool``.
            Defaults to ``EnvReaderInstance``.

    Returns:
        tuple: (first_byte_timeout, raise_on_timeout)
            first_byte_timeout (float): threshold in seconds; ``<= 0`` disables.
            raise_on_timeout (bool): whether the caller should raise on timeout.
    """
    if env_reader is None:
        env_reader = EnvReaderInstance
    first_byte_timeout = env_reader.get(
        "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT",
        default=180,
        formatter=float,
    )
    if first_byte_timeout is None:
        first_byte_timeout = 180

    raise_on_first_byte_timeout = env_reader.check_bool(
        "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT_RAISE",
        default=False,
    )
    return first_byte_timeout, raise_on_first_byte_timeout
