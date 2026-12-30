#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-20
Purpose: Clear the persisted opening observation span of one session.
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
import json
import os
import sys

import _import_topsailai

os.chdir(_import_topsailai.PROJECT_FOLDER_BASE)

from topsailai.workspace.context.base import ContextRuntimeBase


def get_params():
    """Return the parsed command-line parameters."""
    parser = argparse.ArgumentParser(
        prog="topsailai_session_clear_opening_context",
        description=(
            "Delete the leading contiguous startup-observation messages of a "
            "session so a resumed launch injects its context once."
        ),
    )
    parser.add_argument(
        "-s", "--session_id", required=True, dest="session_id", type=str,
        default=None,
        help="the session identifier whose opening observation is cleared",
    )
    parser.add_argument(
        "--json", action="store_true", dest="json",
        help="emit one structured JSON result instead of human-readable text",
    )
    return parser.parse_args()


def main():
    """Clear the opening observation span and report the removed row count."""
    args = get_params()
    try:
        removed = ContextRuntimeBase().clear_opening_observation(args.session_id)
    except Exception as error:
        print(
            f"[ERROR] failed to clear opening observation: {error}",
            file=sys.stderr,
        )
        return 1
    if args.json:
        print(json.dumps({
            "ok": True,
            "session_id": args.session_id,
            "removed_rows": removed,
        }, ensure_ascii=True))
    else:
        print(
            f"cleared opening observation: session_id={args.session_id}, "
            f"removed_rows={removed}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
