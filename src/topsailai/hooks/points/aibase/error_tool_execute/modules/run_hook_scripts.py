"""Run operator-configured scripts after one tool body raises an ordinary error.

Author: DawsonLin

This Module mirrors ``TOPSAILAI_HOOK_SCRIPTS_BEFORE_TOOL_EXECUTE`` at the error
checkpoint: the operator lists scripts in one environment variable and each
script runs as an isolated child process with the same parser, timeout and
``env_keys`` options.

A Script child receives no argv and its stdin is closed, so the environment is
the only channel. ``build_script_env`` serializes the payload the framework
already masked and bounded, so a script can branch on an argument such as
``action == "wait"`` without ever seeing a credential value or an oversized
payload. The error checkpoint also exports ``TOPSAILAI_TOOL_ERROR_CATEGORY``
(the exception class name, at most 128 characters) and never the exception
message.

The checkpoint fires on every tool call, so an unset variable must cost almost
nothing. ``hook_tool.call_hook_scripts`` returns immediately when the variable
is absent, and no child process is created in that case.

A script failure is logged and never interrupts the tool: the operator's script
is an observation, not a gate on the tool call.
"""

from topsailai.hooks.points.aibase.tool_execute_scripts import build_script_env
from topsailai.logger.log_chat import logger
from topsailai.utils import hook_tool

ENV_KEY = "TOPSAILAI_HOOK_SCRIPTS_ERROR_TOOL_EXECUTE"


def main(**payload):
    """Run the configured scripts; a failure is logged and never raised."""
    try:
        results = hook_tool.call_hook_scripts(ENV_KEY, env_info=build_script_env(payload))
    except Exception:
        logger.warning("error_tool_execute_hook_scripts_failed", exc_info=True)
        return {"scripts": 0}
    return {"scripts": len(results)}


__all__ = ["main", "ENV_KEY"]
