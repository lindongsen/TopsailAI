#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Agent Chat CLI - Single-turn chat with AI agent

This module provides a command-line interface for a single-turn chat session
with an AI agent. The agent is configured with the ability to use tools but
with the "agent_tool" disabled for this specific use case.

Usage:
    agent_chat.py

Environment Variables:
    SESSION_ID: Optional session identifier for maintaining conversation history
    SYSTEM_PROMPT: Optional file path or content for system prompt

Examples:
    agent_chat.py
    SESSION_ID=my_session agent_chat.py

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

import sys
import os

import _import_topsailai

os.chdir(_import_topsailai.PROJECT_FOLDER_BASE)
from topsailai.workspace.agent_shell import get_agent_chat

from cli_topsailai.event_channel_bootstrap import start_event_channel_for_process


def main():
    """
    Main entry point for single-turn agent chat.

    This function creates and runs a single-turn chat session with an AI agent.
    The agent has access to various tools but the "agent_tool" is disabled
    to prevent recursive agent calls.

    The function:
    1. Gets an agent chat instance with agent_tool disabled
    2. Runs the chat for exactly one iteration (single-turn)
    3. Returns the agent's response

    Returns:
        None: The agent's response is printed to stdout during execution

    Note:
        - This is a single-turn chat (times=1)
        - The agent_tool is disabled to prevent nested agent calls
        - Session history can be maintained via SESSION_ID environment variable
    """
    start_event_channel_for_process()
    get_agent_chat(disabled_tools=["agent_tool"]).run(times=1)

if __name__ == "__main__":
    main()
