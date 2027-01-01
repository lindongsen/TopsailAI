'''
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-04-18
Purpose:
'''

from topsailai.logger import logger
from topsailai.utils import (
    module_tool,
    print_tool,
    env_tool,
)

from topsailai.ai_base.constants import (
    LLM_KEYWORD_MISTAKE,
)


LLM_MISTAKE_REGISTRY_ENABLED_ENV = "TOPSAILAI_LLM_MISTAKE_REGISTRY_ENABLED"
_llm_mistake_registry_skip_logged = False


def is_llm_mistake_registry_enabled(env_reader=None) -> bool:
    """Return whether the in-process LLM mistake registry layer is enabled.

    The switch defaults to enabled, so an unset environment keeps the current
    behaviour. Truthy values are ``1``, ``true``, ``yes``, ``on`` and
    ``enabled``; any other value disables the registry layer.

    Args:
        env_reader: Optional reader exposing ``check_bool``. Defaults to
            ``env_tool.EnvReaderInstance``.

    Returns:
        bool: True when the mistake registry should run.
    """
    if env_reader is None:
        env_reader = env_tool.EnvReaderInstance
    return env_reader.check_bool(LLM_MISTAKE_REGISTRY_ENABLED_ENV, default=True)


def _log_llm_mistake_registry_skipped() -> None:
    """Log once per process that the LLM mistake registry layer is disabled."""
    global _llm_mistake_registry_skip_logged
    if _llm_mistake_registry_skip_logged:
        return
    _llm_mistake_registry_skip_logged = True
    logger.warning(
        "%s is disabled: the in-process LLM mistake registry is skipped and the "
        "response is returned unchanged",
        LLM_MISTAKE_REGISTRY_ENABLED_ENV,
    )

BASE_PATH = __name__.rsplit('.', 2)[0]

MISTAKES = module_tool.get_function_map(
    BASE_PATH,
    key="MISTAKES",
    need_module_log=False,
)

def check_or_fix_mistakes(response, rsp_obj=None, **kwargs):
    """
    Check or Fix LLM Mistakes

    Args:
        response (list|dict|str): content from LLM
        rsp_obj (any, optional): a object from SDK. Defaults to None.

    Returns: type is same to response
    """
    if not is_llm_mistake_registry_enabled():
        _log_llm_mistake_registry_skipped()
        return response

    new_response = response

    # Iterate in deterministic order so that the same mistake handler is
    # preferred across processes regardless of module discovery order.
    for name, func in sorted(MISTAKES.items()):
        tmp_response = func(new_response, rsp_obj=rsp_obj, **kwargs)

        if tmp_response is None:
            continue

        if tmp_response is new_response:
            continue

        if tmp_response:
            new_response = tmp_response

        print_tool.print_error(f"{LLM_KEYWORD_MISTAKE}: fixed by [{name}], origin=[{response}], new=[{new_response}]")
        break

    return new_response
