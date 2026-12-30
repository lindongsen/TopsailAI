#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
LLM Chat CLI - Single-turn chat with LLM (Language Model)

This module provides a command-line interface for a single-turn chat session
directly with an LLM (Language Model). Unlike the agent chat which can use
tools, this module provides a simpler interface for direct LLM interaction.

Usage:
    llm_chat.py

Environment Variables:
    SESSION_ID: Optional session identifier for maintaining conversation history
    SYSTEM_PROMPT: Optional file path or content for system prompt

Examples:
    llm_chat.py
    SESSION_ID=my_session llm_chat.py

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2025-10-19
"""

# Self-locating bootstrap: a compiled entry is never given its own directory on
# sys.path, so resolve it here before any sibling import.
import os as _os
import sys as _sys

_module_file = globals().get("__file__", "")
for _candidate in (
    _module_file if _os.path.isabs(_module_file) else "",
    _sys.argv[0] if _sys.argv else "",
    "/proc/self/exe",
):
    if _candidate and _os.path.isfile(_candidate):
        _entry_dir = _os.path.dirname(_os.path.realpath(_candidate))
        for _path in (
            _os.path.dirname(_os.path.dirname(_entry_dir)),
            _entry_dir,
        ):
            if _path not in _sys.path:
                _sys.path.insert(0, _path)
        break

import os
import sys

import _import_topsailai

os.chdir(_import_topsailai.PROJECT_FOLDER_BASE)

from topsailai.utils import env_tool
from topsailai.workspace.llm_shell import get_llm_chat

from cli_topsailai.chat_env import apply_chat_env_defaults
from cli_topsailai.event_channel_bootstrap import start_event_channel_for_process


def main():
    """
    Main entry point for single-turn LLM chat.

    This function creates and runs a single-turn chat session directly with
    an LLM (Language Model). It provides a simpler interface compared to
    the agent chat, without tool usage capabilities.

    The function:
    1. Gets an LLM chat instance
    2. If not in debug mode, prints the first message and ">>> answer:" prompt
    3. Runs the chat for one interaction
    4. Prints a blank line after completion

    Returns:
        None: The LLM's response is printed to stdout during execution

    Note:
        - This is a single-turn chat
        - No tools are available in this mode
        - Session history can be maintained via SESSION_ID environment variable
        - In debug mode, the first message is not printed
    """
    # Pin this command's own default before any chat object exists, so an
    # absent TOPSAILAI_PRINT_ENABLED means "no framework display output".
    apply_chat_env_defaults()
    start_event_channel_for_process()
    llm_chat = get_llm_chat(need_input_message=False, need_print_session=False)
    if not env_tool.is_debug_mode() \
        and env_tool.EnvReaderInstance.check_bool("TOPSAILAI_CLI_NEED_TIPS", default=True):
        print(f">>> message:\n{llm_chat.first_message}")
        print(">>> answer:")
    llm_chat.chat()
    print()

if __name__ == "__main__":
    main()
