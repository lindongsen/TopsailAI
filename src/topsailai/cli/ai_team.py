#!/usr/bin/env python
# -*- coding: utf-8 -*-
'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-01-20
  Purpose: I am AI Manager who is a "Router and Coordinator"
  MD:
    "ai_team.md" is shared across the entire team;
    "ai_team_manager.md" is only used by the manager;
  Env:
    @SESSION_ID: required, string;
    @SYSTEM_PROMPT: file or content;
    @TOPSAILAI_TEAM_PROMPT: required, file or content;
    @TOPSAILAI_TEAM_PATH: required, the team folder;
    @TOPSAILAI_TEAM_AGENT_SESSION_NEED_SAVE_MESSAGE: team_agent can store the first message (task) and the last message (final_answer)
'''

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

# Design: ai_team.py starts a single "manager" agent. A human interacts with
# this manager agent, which delegates concrete tasks to team_agent.py /
# team_chat.py through its tools/skills.
# enable required team tools while preserving any pre-existing enabled-tools config
# NOTE: this is an intentional EXCLUSIVE allowlist for the team-manager process;
# only the listed tools remain enabled, and every other default-enabled tool
# (cmd_tool, file_tool, time_tool, ctx_tool, etc.) is deliberately disabled.
_enabled_base = ["story_memory_tool", "ai_team", "skill_tool", "human_tool"]
_existing_enabled_parts = []
for _env_name in ("TOPSAILAI_ENABLED_TOOLS", "ENABLED_TOOLS"):
    _val = os.environ.get(_env_name)
    if _val:
        _val = _val.replace(';', ',')
        _existing_enabled_parts.extend(
            part.strip() for part in _val.split(",") if part.strip()
        )
os.environ["TOPSAILAI_ENABLED_TOOLS"] = ",".join(
    list(set([*_enabled_base, *_existing_enabled_parts]))
)
from topsailai.ai_team.manager import (
    get_members_cache,
    build_manager_message,
    generate_system_prompt,
)
from topsailai.ai_team.role import (
    get_manager_name,
)
from topsailai.human.role import (
    get_human_name,
)
from topsailai.workspace.input_tool import (
    SPLIT_LINE,
)
from topsailai.ai_base.constants import (
    AGENT_ROLE_MANAGER,
)
from topsailai.workspace.agent_shell import get_agent_chat
from topsailai.ai_team.common import (
    get_session_id,
    get_session_head_tail_offset,
)

from cli_topsailai.event_channel_bootstrap import start_event_channel_for_process


def hook_build_message(message:str, curr_count:int, **_) -> str:
    """
    Transform and format messages with agent mention format.

    This hook is called for each message to add the human name prefix
    and build manager messages for subsequent turns.

    Args:
        message: The message content to transform.
        curr_count: The current message count/turn number.
        **_: Additional keyword arguments (ignored).

    Returns:
        str: The transformed message with proper formatting.

    Example:
        >>> hook_build_message("Hello", 1)
        'Human Say:\\nHello'
        >>> hook_build_message("Hello", 2)
        'Human Say:\\n[Manager] Hello'
    """
    # env
    human_name = get_human_name()

    if curr_count != 1:
        message = build_manager_message(message)

    if human_name not in message[:len(human_name)+5]:
        message = f"{human_name} Say:\n" + message

    return message

def main():
    """
    Main entry point for the AI Team Manager.

    This function:
    1. Retrieves the manager name
    2. Generates the complete system prompt
    3. Displays team members
    4. Initializes and runs the agent chat with hooks

    Returns:
        The answer/response from the agent chat session.

    Environment Variables:
        TOPSAILAI_TEAM_SESSION_HEAD_AND_TAIL_OFFSET: Optional offset for session context (default: 7)
        TOPSAILAI_SESSION_HEAD_TAIL_OFFSET: Fallback offset for session context (default: 7)
    """
    # agent name
    manager_name = get_manager_name()
    start_event_channel_for_process(session_id=get_session_id())

    # prompt
    sys_prompt_content = generate_system_prompt()
    # print(sys_prompt_content)

    # show members
    print("\n")
    print("[TopsailAI] Team: " + f"{get_members_cache()}")

    # agent chat
    agent_chat = get_agent_chat(
        system_prompt=sys_prompt_content,
        disabled_tools=[
            "agent_tool",
        ],
        agent_role=AGENT_ROLE_MANAGER,

        agent_name=manager_name,
        session_id=get_session_id(),

        session_head_tail_offset=get_session_head_tail_offset(),
    )

    ##########################################################################################
    # Hook Instruction
    ##########################################################################################
    def _member():
        """
        Display the list of team members.
        Shows separator line and all available team members.
        """
        print(f"\n\n{SPLIT_LINE}")
        print("Show members")
        print(get_members_cache())
        return

    # team.xxx
    instructions = {
        "team.member": _member,
    }

    agent_chat.hook_instruction.load_instructions(instructions)


    ##########################################################################################
    # main
    ##########################################################################################

    def hook_print_pre_input_message():
        """ print sth. before inputing message """
        _member()
        return

    answer = agent_chat.run(
        func_build_message=hook_build_message,
        func_print_pre_input_message=hook_print_pre_input_message,
    )

    return answer


if __name__ == "__main__":
    main()
