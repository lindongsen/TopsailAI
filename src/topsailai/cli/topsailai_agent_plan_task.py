#!/usr/bin/env python3
'''
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-04-13
Purpose: Plan and execute task agent for TopsailAI CLI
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

import argparse
import os
import sys

import _import_topsailai

os.chdir(_import_topsailai.PROJECT_FOLDER_BASE)

# init env
os.environ["TOPSAILAI_ENABLED_TOOLS"] = (os.getenv("TOPSAILAI_ENABLED_TOOLS", "+") or "+") + ";" + "subagent_tool;"

# import
from topsailai.tools.subagent_tool import MainAgent


def main():
    parser = argparse.ArgumentParser(
        description="Plan and execute a single task agent for TopsailAI CLI."
    )
    parser.add_argument(
        "message",
        nargs="*",
        help="Optional arguments accepted for backward compatibility; they are parsed but not forwarded."
    )
    parser.parse_args()
    MainAgent().run(times=1)


if __name__ == "__main__":
    main()
