#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
LLM Chats CLI - Multi-turn chat with LLM (Language Model)

This module provides a command-line interface for a multi-turn chat session
directly with an LLM (Language Model). Unlike llm_chat.py which runs for a
single turn, this module allows continuous conversation with the LLM.

Usage:
    llm_chats.py

Environment Variables:
    SESSION_ID: Optional session identifier for maintaining conversation history
    SYSTEM_PROMPT: Optional file path or content for system prompt

Examples:
    llm_chats.py
    SESSION_ID=my_session llm_chats.py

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

from topsailai.workspace.llm_shell import get_llm_chat
from topsailai.workspace.input_tool import input_message
from topsailai.utils import env_tool

from cli_topsailai.chat_env import apply_chat_env_defaults
from cli_topsailai.event_channel_bootstrap import start_event_channel_for_process


def main():
    """
    Main entry point for multi-turn LLM chat.

    This function creates and runs a continuous chat session directly with
    an LLM (Language Model). It allows for multiple back-and-forth exchanges
    with a maximum of 100 turns.

    The function:
    1. Gets an LLM chat instance
    2. Runs a loop for up to 100 iterations
    3. In each iteration:
       - Prints ">>> LLM Answer:" prompt
       - Gets the LLM's response with the current message
       - Prints a blank line
       - If max iterations reached, breaks the loop
       - Otherwise, gets user input for the next message
    4. Returns None after the conversation ends

    Returns:
        None: The LLM's responses are printed to stdout during execution

    Note:
        - This is a multi-turn chat with a maximum of 100 iterations
        - No tools are available in this mode
        - Session history can be maintained via SESSION_ID environment variable
        - User can exit by pressing Ctrl+C
    """
    # Pin this command's own default before any chat object exists, so an
    # absent TOPSAILAI_PRINT_ENABLED means "no framework display output".
    apply_chat_env_defaults()
    start_event_channel_for_process()
    need_tips = env_tool.EnvReaderInstance.check_bool("TOPSAILAI_CLI_NEED_TIPS", default=True)
    if not env_tool.is_debug_mode():
        need_tips = False
    try:
        llm_chat = get_llm_chat(
            need_print_session=need_tips,
        )
    except EOFError:
        # A closed input channel cannot supply the first message, so the
        # session ends instead of printing a traceback.
        print("[INFO] Input channel closed; nothing to chat about.")
        return
    message = ""
    max_count = 100
    while True:
        max_count -= 1
        print(">>> LLM Answer:")
        llm_chat.chat(message)
        print()
        if max_count == 0:
            break
        try:
            message = input_message()
        except EOFError:
            # A closed input channel ends the conversation cleanly. Reprompting
            # could never succeed and would print the prompt without bound.
            print("[INFO] Input channel closed; ending the chat.")
            break

    return


if __name__ == "__main__":
    main()
