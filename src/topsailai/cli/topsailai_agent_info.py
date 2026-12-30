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

import _import_topsailai  # noqa: F401

from cli_topsailai.agent_info import main

if __name__ == "__main__":
    sys.exit(main())
