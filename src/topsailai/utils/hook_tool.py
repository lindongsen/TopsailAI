'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-04-12
  Purpose:
'''

import shlex

from topsailai.logger import logger
from topsailai.utils import (
    env_tool,
    format_tool,
    cmd_tool,
)

DEFAULT_CMD_TIMEOUT = 300


def get_hook_scripts_info(key:str) -> dict:
    """
    Retrieve hook script information from environment variable.

    Reads hook scripts from the specified environment variable key. Each script
    entry should be in the format: "{script_file} {cmd_options}", where multiple
    scripts are separated by semicolons.

    Args:
        key: The environment variable key to read hook scripts from.

    Returns:
        A dictionary mapping script file paths to their command options.
        Each script file maps to a dict of key-value pairs from cmd_options.
        Returns empty dict if no scripts are configured.

    Example:
        # If env var HOOK_KEY="script1.py timeout=30; script2.py timeout=60 env_keys=KEY1,KEY2"
        # Returns: {"script1.py": {"timeout": "30"}, "script2.py": {"timeout": "60", "env_keys": ["KEY1", "KEY2"]}}
    """
    result = {}

    # Format: "{script_file} {cmd_options}"
    # e.g. "script_file1 k1=v1 k2=v2; script_file2 k1=v1 k2=v2"
    env_scripts = env_tool.EnvReaderInstance.get_list_str(key, separator=';')
    if not env_scripts:
        return result

    for script_info in env_scripts:
        script_info_list = shlex.split(script_info)
        script_file = script_info_list[0]
        cmd_options = {}
        for kv_str in script_info_list[1:]:
            k, v = kv_str.split('=', 1)
            if ',' in v:
                # list
                v = v.split(',')
            cmd_options[k] = v
        result[script_file] = cmd_options
    return result

def build_cmd_parameters(script_file:str, cmd_options:dict) -> dict:
    """
    Build command parameters for executing a hook script.

    Constructs a dictionary of parameters needed to execute a hook script via
    cmd_tool.exec_cmd(). Includes the script command, timeout setting, and
    environment variables to pass.

    Args:
        script_file: Path to the script file to execute.
        cmd_options: Dictionary of command options parsed from the hook config.
            May contain:
            - timeout: Custom timeout in seconds (defaults to DEFAULT_CMD_TIMEOUT)
            - env_keys: Additional environment variable keys to pass (comma-separated)

    Returns:
        A dictionary containing:
        - cmd: The script file path
        - timeout: Execution timeout in seconds
        - env_keys: List of environment variable names to include

    Example:
        >>> build_cmd_parameters("script.py", {"timeout": "60", "env_keys": "KEY1,KEY2"})
        {"cmd": "script.py", "timeout": 60, "env_keys": ["SESSION_ID", "TOPSAILAI_TASK_ID", "KEY1", "KEY2"]}
    """
    timeout = format_tool.to_int(cmd_options.get("timeout"))
    if timeout is None or timeout <= 0:
        if cmd_options.get("timeout"):
            logger.warning("hook script has invalid timeout: script=%s value=%r",
                script_file, cmd_options.get("timeout"))
        timeout = DEFAULT_CMD_TIMEOUT
    result = dict(
        cmd=script_file,
        timeout=timeout,
        env_keys=[
            "SESSION_ID",
            "TOPSAILAI_SESSION_ID",
            "TOPSAILAI_TASK_ID",
        ],
    )

    env_keys = cmd_options.get("env_keys")
    if env_keys:
        result["env_keys"] += format_tool.to_list(env_keys)

    return result

# A single environment value above the kernel limit (MAX_ARG_STRLEN, 131072
# bytes on Linux) makes the child launch fail with E2BIG. That failure is
# caught below and stored as None, so the caller sees a normal return while no
# script ran at all. Every value is therefore bounded well below the limit, so
# an oversized payload still announces a shortened one instead of silently
# skipping the notice.
MAX_ENV_VALUE_BYTES = 60_000
ENV_VALUE_TRUNCATE_SUFFIX = " ... (force to truncate)"


def bound_env_value(value, max_bytes:int=MAX_ENV_VALUE_BYTES):
    """
    Bound one environment value so the child launch cannot fail with E2BIG.

    The budget is measured in UTF-8 bytes, not characters, because the kernel
    limit applies to the encoded form: CJK text costs three bytes per character
    and would otherwise exceed the limit at a third of the character count.

    Args:
        value: The value to bound. Non-string values are returned unchanged.
        max_bytes (int, optional): Maximum encoded size. Defaults to
            MAX_ENV_VALUE_BYTES.

    Returns:
        The original value when it already fits, otherwise a truncated value
        carrying ENV_VALUE_TRUNCATE_SUFFIX as a visible marker.
    """
    if not isinstance(value, str):
        return value
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return value
    suffix = ENV_VALUE_TRUNCATE_SUFFIX
    budget = max(0, max_bytes - len(suffix.encode("utf-8")))
    # Decode with errors="ignore" so a cut inside a multi-byte character cannot
    # raise or leave a replacement character in the announced text.
    head = encoded[:budget].decode("utf-8", errors="ignore")
    logger.warning(
        "hook env value truncated: %s bytes -> %s bytes",
        len(encoded), len((head + suffix).encode("utf-8")),
    )
    return head + suffix


def call_hook_scripts(key:str, env_info:dict) -> dict:
    """
    Execute all hook scripts associated with the given environment variable key.

    Reads hook script configurations from the specified environment variable,
    builds command parameters for each script, and executes them sequentially.
    Each script is executed with the configured timeout and environment variables.

    Args:
        key: The environment variable key that contains hook script configurations.
            The value should be in the format: "script_file1 opt1=val1; script_file2 opt2=val2"
        env_info: Extra environment values handed to each script. Every string
            value is bounded by bound_env_value so an oversized payload cannot
            make the child launch fail.

    Returns:
        A dictionary mapping each script file path to its execution result.
        If a script fails to execute, the result will be None and the exception
        will be logged but not raised.

    Example:
        # If env var PRE_HOOK="script1.py timeout=30; script2.py timeout=60"
        >>> call_hook_scripts("PRE_HOOK")
        {"script1.py": "success output", "script2.py": "success output"}
    """
    result = {}
    script_info = get_hook_scripts_info(key)
    if not script_info:
        return result

    bounded_env = (
        {name: bound_env_value(value) for name, value in env_info.items()}
        if env_info else env_info
    )

    for script_file, cmd_options in script_info.items():
        ret = None
        try:
            cmd_parameters = build_cmd_parameters(script_file, cmd_options)

            if bounded_env:
                if "env_info" not in cmd_parameters:
                    cmd_parameters["env_info"] = {}
                cmd_parameters["env_info"].update(bounded_env)

            ret = cmd_tool.exec_cmd(**cmd_parameters)
            logger.info("call hook done: [%s], [%s], %s", key, script_file, ret)
        except Exception as e:
            logger.exception("call hook failed: [%s], %s", key, e)
        finally:
            result[script_file] = ret

    return result
