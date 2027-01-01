'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-01-29
  Purpose:
'''

from topsailai.logger import logger
from topsailai.utils import (
    module_tool,
    env_tool,
    thread_local_tool,
)


LLM_MISTAKE_HOOK_ENABLED_ENV = "TOPSAILAI_LLM_MISTAKE_HOOK_ENABLED"
LLM_MISTAKE_HOOK_KEY = "TOPSAILAI_HOOK_AFTER_LLM_CHAT"
_llm_mistake_hook_skip_logged = False


def is_llm_mistake_hook_enabled(env_reader=None) -> bool:
    """Return whether the hook-based LLM mistake handling layer is enabled.

    The switch defaults to enabled, so an unset environment keeps the current
    behaviour. Truthy values are ``1``, ``true``, ``yes``, ``on`` and
    ``enabled``; any other value disables the layer.

    Args:
        env_reader: Optional reader exposing ``check_bool``. Defaults to
            ``env_tool.EnvReaderInstance``.

    Returns:
        bool: True when the LLM mistake hook layer should run.
    """
    if env_reader is None:
        env_reader = env_tool.EnvReaderInstance
    return env_reader.check_bool(LLM_MISTAKE_HOOK_ENABLED_ENV, default=True)


def _log_llm_mistake_hook_skipped() -> None:
    """Log once per process that the LLM mistake hook layer is disabled."""
    global _llm_mistake_hook_skip_logged
    if _llm_mistake_hook_skip_logged:
        return
    _llm_mistake_hook_skip_logged = True
    logger.warning(
        "%s is disabled: %s hooks are skipped and the LLM response content is "
        "returned unchanged",
        LLM_MISTAKE_HOOK_ENABLED_ENV,
        LLM_MISTAKE_HOOK_KEY,
    )

def get_hooks_runtime(key:str, content) -> list[str]:
    agent = thread_local_tool.get_agent_object()
    model_name = None

    if agent is None:
        model_name = env_tool.EnvReaderInstance.get("OPENAI_MODEL") or env_tool.EnvReaderInstance.get("AI_MODEL")
    else:
        model_name = agent.runtime.llm_model.model_name

    if not model_name:
        return []

    model_name_lower = str(model_name).lower()

    if model_name_lower.startswith("kimi"):
        if key == "TOPSAILAI_HOOK_AFTER_LLM_CHAT":
            return [
                "topsailai.ai_base.llm_hooks.hook_after_chat.kimi"
            ]

    if model_name_lower.startswith("minimax"):
        if key == "TOPSAILAI_HOOK_AFTER_LLM_CHAT":
            return [
                "topsailai.ai_base.llm_hooks.hook_after_chat.minimax"
            ]

    if key == "TOPSAILAI_HOOK_BEFORE_LLM_CHAT":
        return [
            "topsailai.ai_base.llm_hooks.hook_before_chat.only_one_system_message",
            "topsailai.ai_base.llm_hooks.hook_before_chat.tool_call_pairing",
        ]

    if isinstance(content, str):
        if key == "TOPSAILAI_HOOK_AFTER_LLM_CHAT":
            if 'minimax' in content:
                return [
                    "topsailai.ai_base.llm_hooks.hook_after_chat.minimax"
                ]
            #elif '|tool_calls_section_begin|' in content:
            #    return [
            #        "topsailai.ai_base.llm_hooks.hook_after_chat.kimi"
            #    ]

    return []

def hook_execute(key:str, content:str|list) -> list[dict]|str:
    """ execute hooks

    Args:
        key (str): e.g TOPSAILAI_HOOK_AFTER_LLM_CHAT
        content (str|list): content from llm

    Returns:
        list[dict]|str
    """
    if key == LLM_MISTAKE_HOOK_KEY and not is_llm_mistake_hook_enabled():
        _log_llm_mistake_hook_skipped()
        return content
    hooks = env_tool.EnvReaderInstance.get_list_str(key) or get_hooks_runtime(key, content)
    if not hooks:
        return content
    for hook_path in hooks:
        hook_func = module_tool.get_var(hook_path, "hook_execute")
        if hook_func:
            content = hook_func(content)
    return content
