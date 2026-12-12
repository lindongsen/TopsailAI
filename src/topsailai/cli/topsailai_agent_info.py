#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Print what an agent sees: model, prompt, tools and skills.

This entry point is a thin wrapper. All logic lives in
``cli_topsailai/agent_info.py`` because a compiled build turns a shebang-bearing
script into a standalone executable that cannot be imported, so shared code must
stay in the package.

The command builds the agent exactly as a real run does but without a session id,
so it writes no session record, metadata file, session stdout file or project
history entry, and it takes no workspace lock.
"""

import sys

import _import_topsailai  # noqa: F401

from cli_topsailai.agent_info import main

if __name__ == "__main__":
    sys.exit(main())
