#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Retrieve Messages CLI - Retrieve messages for a specific session ID

This module provides command-line functionality to retrieve all messages
associated with a given session from the database.

Usage:
    retrieve_messages.py <session_id> [database_connection_string] [--json]

Arguments:
    session_id: Required session identifier
    database_connection_string: Optional database connection string.
                                Defaults to 'sqlite:///memory.db'

Examples:
    retrieve_messages.py abc123
    retrieve_messages.py abc123 sqlite:///custom.db
    retrieve_messages.py abc123 --json

Author: DawsonLin
Email: lin_dongsen@126.com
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

import argparse
import copy
import json
import sys
import os

import _import_topsailai

os.chdir(_import_topsailai.PROJECT_FOLDER_BASE)
from topsailai.context.ctx_manager import get_session_manager
from topsailai.utils import json_tool
from topsailai.workspace.print_tool import print_context_messages

#: Exit status used when the requested session does not exist. An absent
#: session and a session with no stored messages both retrieve zero messages,
#: so absence needs its own status to stay distinguishable from an empty
#: history.
_SESSION_NOT_FOUND = 3


def truncate_message_content(messages, max_chars):
    """
    Truncate message content to a maximum character count.

    Each message's ``content`` field is limited to ``max_chars`` characters.
    When truncation occurs, an ellipsis (``...``) is appended to indicate that
    the content was shortened. Messages whose content is already within the
    limit are returned unchanged.

    Args:
        messages (list): List of message dictionaries containing a 'content' field.
        max_chars (int): Maximum number of characters to keep for each content.

    Returns:
        list: New list of message dictionaries with truncated content.
    """
    if max_chars is None or max_chars <= 0:
        return messages

    truncated = []
    for message in messages:
        msg = copy.deepcopy(message) if isinstance(message, dict) else message
        if isinstance(msg, dict) and "content" in msg:
            content = msg["content"]
            text = content if isinstance(content, str) else str(content)
            if len(text) > max_chars:
                msg["content"] = text[:max_chars] + "..."
            else:
                msg["content"] = text
        truncated.append(msg)
    return truncated


def format_messages(messages):
    """
    Format messages for display in a human-readable format.
    
    This function takes a list of message dictionaries and formats them
    into a readable string with headers, separators, and proper JSON
    pretty-printing.
    
    Args:
        messages (list): List of message dictionaries containing 'role' and 'content' fields.
        
    Returns:
        str: Formatted string containing all messages with headers and separators.
             Returns "No messages found for this session." if messages list is empty.
    
    Example:
        >>> msgs = [{"role": "user", "content": "Hello"}]
        >>> print(format_messages(msgs))
        Messages:
        ------------------------------------------------------------------------------------------------------------------------
        Message #1 (chars: 5):
        {
          "role": "user",
          "content": "Hello"
        }
        ------------------------------------------------------------
        ------------------------------------------------------------
        Total: 1 messages
    """
    if not messages:
        return "No messages found for this session."

    def _content_chars(message):
        """Return the character length of the message content field."""
        if not isinstance(message, dict):
            return len(str(message))
        content = message.get("content")
        if content is None:
            return 0
        return len(content) if isinstance(content, str) else len(str(content))

    # Header
    output = []
    output.append("Messages:")
    output.append("-" * 120)

    # Messages
    for i, message in enumerate(messages, 1):
        output.append(f"Message #{i} (chars: {_content_chars(message)}):")
        if isinstance(message, dict):
            # Pretty print the JSON
            output.append(json_tool.json_dump(message, indent=2))
        else:
            # Fallback for non-dict messages
            output.append(str(message))
        output.append("-" * 60)

    output.append("-" * 120)
    output.append(f"Total: {len(messages)} messages")

    return '\n'.join(output)


def parse_args(argv=None):
    """
    Parse command-line arguments.

    Args:
        argv: Optional argument list. Defaults to sys.argv[1:].

    Returns:
        argparse.Namespace: Parsed arguments.
    """
    parser = argparse.ArgumentParser(
        description="Retrieve messages for a specific session ID."
    )
    parser.add_argument(
        "session_id",
        help="Required session identifier.",
    )
    parser.add_argument(
        "db_conn",
        nargs="?",
        default=None,
        help="Optional database connection string. Defaults to 'sqlite:///memory.db'.",
    )
    parser.add_argument(
        "--max-chars",
        "-c",
        type=int,
        default=None,
        metavar="N",
        help="Truncate each message's displayed content to at most N characters. "
             "Truncation is applied by the shared formatter and does not affect counts.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the retrieved messages as one JSON array instead of a "
             "human-readable report.",
    )
    return parser.parse_args(argv)


def _print_json(messages, max_chars):
    """Print the retrieved messages as one JSON array on stdout.

    ``--max-chars`` keeps the same meaning as in human-readable mode: each
    message ``content`` is limited to that many characters. The limit is applied
    to the stored message objects before serialization, so a machine consumer
    sees exactly the truncation a human would see.
    """
    print(json.dumps(truncate_message_content(messages, max_chars),
                     ensure_ascii=False, indent=2))


def main(argv=None):
    """
    Main entry point for retrieving messages.

    This function:
    1. Validates command-line arguments (requires session_id)
    2. Creates a session manager with optional database connection
    3. Confirms the session exists before reading its messages
    4. Retrieves all messages for the specified session
    5. Displays the messages using print_context_messages, or as one JSON
       array when ``--json`` is given

    A session that does not exist and a session that exists with no stored
    messages both retrieve zero messages, so existence is checked explicitly.
    Without that check a caller cannot tell "this session is empty" from "this
    session was never created", and the two need different handling.

    Returns:
        None

    Raises:
        SystemExit: Exits with code 1 on a read error, or with
            ``_SESSION_NOT_FOUND`` when the session does not exist
    """
    args = parse_args(argv)

    try:
        # Create manager
        manager = get_session_manager(args.db_conn)

        # Confirm existence through the same manager and connection string the
        # read uses, so a session in a custom database is not misreported.
        if manager.get_session(args.session_id) is None:
            message = f"Session not found: {args.session_id}"
            # A machine consumer must never receive a partial document on
            # stdout, so the diagnostic goes to stderr in JSON mode.
            print(message, file=sys.stderr if args.json else sys.stdout)
            sys.exit(_SESSION_NOT_FOUND)

        # Retrieve messages
        messages = manager.retrieve_messages(args.session_id)

        if args.json:
            _print_json(messages, args.max_chars)
            return

        # Display results using the shared formatter, passing through the
        # truncation limit so counts remain based on the original content.
        print_context_messages(messages, content_max_length=args.max_chars)

    except Exception as e:
        # A machine consumer must never receive a partial document on stdout,
        # so the diagnostic goes to stderr in JSON mode.
        print(f"Error: {e}", file=sys.stderr if args.json else sys.stdout)
        sys.exit(1)


if __name__ == "__main__":
    main()
