'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2025-12-11
  Purpose: Environment prompt generation module for TopsailAI context management

  This module provides classes and functions to generate environment-related prompts
  including system information, current date, and custom environment prompts.
'''
import logging
import os

from topsailai.utils import (
    time_tool,
    cmd_tool,
)

logger = logging.getLogger(__name__)


def get_system_info() -> dict:
    """
    Retrieve key system information including OS details.

    This function collects system information by executing system commands
    and reading system files to gather details about the operating system.

    Returns:
        dict: A dictionary containing system information with keys:
            - 'uname': Output from 'uname -a' command (system architecture and version)
            - 'issue': Content from /etc/issue file (OS distribution info)
    """
    result = {}

    # Execute 'uname -a' to get system architecture and version information
    ret = cmd_tool.exec_cmd("uname -a")
    if ret and ret[1]:
        result["uname"] = ret[1].strip()

    # Read /etc/issue file to get OS distribution information
    if os.path.exists("/etc/issue"):
        with open("/etc/issue", encoding="utf-8") as fd:
            result["issue"] = fd.read().strip()

    return result


class _Base(object):
    """
    Base class for prompt generators.

    This abstract class defines the interface for all prompt generator classes.
    Subclasses must implement the 'prompt' property to provide specific
    prompt content.
    """

    def __init__(self):
        """Initialize the base prompt generator."""
        pass

    def __str__(self):
        """
        String representation of the prompt generator.

        Returns:
            str: The prompt content when object is converted to string
        """
        return self.prompt

    @property
    def prompt(self) -> str:
        """
        Abstract property for prompt content.

        Returns:
            str: The generated prompt content

        Raises:
            NotImplementedError: Must be implemented by subclasses
        """
        raise NotImplementedError


class CurrentDate(_Base):
    """
    Prompt generator for current date information.

    This class generates a prompt containing the current date in ISO 8601 format.
    """

    @property
    def prompt(self) -> str:
        """
        Generate prompt with current date.

        Returns:
            str: Formatted string containing current date
        """
        return f"""CurrentDate: {time_tool.get_current_day()}\n"""


class CurrentSystem(_Base):
    """
    Prompt generator for system information.

    This class generates a prompt containing system information
    collected from the operating system.
    """

    # Class-level system info to avoid repeated system calls
    system_info = get_system_info()

    @property
    def prompt(self) -> str:
        """
        Generate prompt with system information.

        Returns:
            str: Formatted string containing system information
                 with each item on a separate line
        """
        result = "SystemInfo:\n"
        # Format each system info item with bullet points
        for k, v in self.system_info.items():
            if v:
                result += f"- {k}:{v}\n"
        return result


class CurrentProject(_Base):
    """
    Working Environment
    """

    @property
    def prompt(self) -> str:
        """
        Project info, working folder
        """
        return (
            f'''ProjectWorkspace={os.environ.get("TOPSAILAI_PROJECT_WORKSPACE", "")}\n'''
            f'''PWD={os.environ.get("TOPSAILAI_PWD", "")}\n'''
        )


class CurrentEvents(_Base):
    """
    Prompt generator for the current execution's events file location.

    Retained but intentionally unused. Session file locations are no longer
    part of the environment prompt because self_tool reads the session
    metadata file at runtime and reports the absolute path of every related
    session file. The class stays available for explicit composition.
    """

    @property
    def prompt(self) -> str:
        """
        Generate prompt with the events file path.

        Returns:
            str: Formatted string containing the events file path and a note
                 about locating historical tool call details.
        """
        from topsailai.events.backends import get_default_events_file_path
        events_file = get_default_events_file_path()
        return (
            f"EventsFile={events_file}\n"
            f"You can find detailed historical tool call records in this events file.\n"
        )


def _is_path_like(value: str) -> bool:
    """
    Report whether a configured value is spelled as a filesystem path.

    Args:
        value: The configured ENV_PROMPT value.

    Returns:
        bool: True when the value starts with '/', './' or '../'.
    """
    return value.startswith(("/", "./", "../"))


def get_prompt_file_path(relative_path: str) -> str:
    """
    Resolve a configured prompt file path to an existing regular file.

    Relative values resolve against ``TOPSAILAI_WORK_FOLDER``. A directory or
    any other non-regular path is not a prompt file, so it resolves to "".

    Args:
        relative_path: The configured path, absolute or relative.

    Returns:
        str: The resolved path of an existing regular file, or "".
    """
    if not relative_path:
        return ""
    file_path = relative_path
    if not os.path.isfile(file_path) and not os.path.isabs(file_path):
        file_path = os.path.join(
            os.getenv("TOPSAILAI_WORK_FOLDER", ""),
            relative_path,
        )
    if os.path.isfile(file_path):
        return file_path
    return ""


# Last successful output of TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT as a
# (command, content) pair. It lives for the process lifetime, so a failing or
# empty run keeps the previously obtained fragment instead of dropping it from
# the environment prompt. The pair is replaced as one value, so a concurrent
# reader never observes a command with another command's content.
_last_env_script_result = ("", "")


def _retain_env_script_content(cmd: str, reason: str) -> str:
    """
    Log a failed or empty command run and return the previously obtained content.

    The retained content belongs to the command that produced it, so a changed
    command never inherits another command's output. On the first run, or after
    the command changed, there is nothing to keep and the fragment is empty.

    Args:
        cmd: The configured command that just failed or produced no content.
        reason: Human-readable description of the failure or empty result.

    Returns:
        str: The last successful content for this command, or "".
    """
    last_cmd, last_content = _last_env_script_result
    if last_cmd == cmd and last_content:
        logger.warning(
            "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT %s, keeping the previously obtained content",
            reason,
        )
        return last_content
    logger.warning(
        "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT %s, contributing no content",
        reason,
    )
    return ""


def get_prompt_by_env_script() -> str:
    """
    Run the configured environment-prompt command and return its stdout.

    The command comes from ``TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`` and follows the
    same contract as the other prompt scripts: the value is a shell command, a
    non-zero exit or empty stdout contributes no new content, and the timeout is
    60 seconds. Unlike those scripts, this one runs on every regeneration, so a
    failure is logged and contributes no content instead of propagating: an
    exception here would abort the Agent iteration that refreshes the prompt.

    A failed or empty run does not discard what the command already produced:
    the last successful output of the same command is returned again, so a
    transient failure or an empty result leaves the environment prompt
    unchanged. The retained value lives for the process lifetime only; a new
    process starts with nothing to keep. Clearing the variable drops the
    retained value, because removing the configuration is a deliberate change
    rather than a failure.

    Returns:
        str: Stripped command output, the previously obtained output of the
             same command, or "" when unset, failing or empty with nothing to
             keep.
    """
    global _last_env_script_result

    cmd = os.getenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT") or ""
    if not cmd:
        _last_env_script_result = ("", "")
        return ""
    try:
        ret = cmd_tool.exec_cmd(cmd, timeout=60)
    except Exception as e:
        return _retain_env_script_content(cmd, f"failed: {e}")
    if ret and ret[0] == 0:
        content = (ret[1] or "").strip()
        if content:
            _last_env_script_result = (cmd, content)
            return content
        return _retain_env_script_content(cmd, f"produced an empty result: cmd={cmd}, ret={ret}")
    return _retain_env_script_content(cmd, f"produced no content: cmd={cmd}, ret={ret}")


def generate_prompt_for_env() -> str:
    """
    Generate a comprehensive environment prompt for AI context.

    This function combines date, system information, project information,
    and optional custom environment prompts into a single formatted string.

    Session file locations are intentionally not part of this prompt. The
    self_tool reads the session metadata file at runtime and reports the
    absolute path of every related session file, so a static prompt cannot
    go stale when a session name or file set changes.

    The custom environment prompt can be provided via the ENV_PROMPT
    environment variable, which can be either:
    - A file path (absolute, or starting with './' or '../') - content is read
      on every call, so a changing document reaches the model at the next
      refresh point
    - Direct text content

    A path-like value that cannot be read as a regular file contributes no
    content and is reported through a warning, so a momentarily missing
    document never leaks its path into the prompt.

    A command whose output must be computed rather than stored can be named by
    TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT. It runs on every call, so its output is
    refreshed at the same points as the ENV_PROMPT file, and it is appended
    after a '---' separator.

    Returns:
        str: Complete environment prompt with header and all components
    """

    # Get custom environment prompt from environment variable
    env_prompt = os.getenv("ENV_PROMPT") or ""

    # If ENV_PROMPT is a file path, read its content
    if env_prompt:
        env_prompt_file = get_prompt_file_path(env_prompt)
        if env_prompt_file:
            with open(env_prompt_file, encoding='utf-8', errors='replace') as fp:
                env_prompt = fp.read()
        elif _is_path_like(env_prompt):
            logger.warning(
                "ENV_PROMPT path is not a readable regular file, contributing no content: %s",
                env_prompt,
            )
            env_prompt = ""

    # A command-produced fragment is appended after the ENV_PROMPT content.
    script_prompt = get_prompt_by_env_script()
    if script_prompt:
        env_prompt = (env_prompt + "\n---\n" + script_prompt) if env_prompt else script_prompt

    # Combine all prompt components with proper formatting
    # Session file locations are deliberately absent from this prompt. The agent
    # can call self_tool-get_self_info at any time to read its own session
    # metadata file and get the absolute path of every related session file
    # (events log, stdout log, input pipe, agent2llm inject file).
    return "# Environment\n" + "\n".join(
        [
            CurrentDate().prompt,
            CurrentSystem().prompt,
            CurrentProject().prompt,
            env_prompt,
        ]
    )
