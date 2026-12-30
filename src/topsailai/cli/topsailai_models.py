#!/usr/bin/env python3
"""TopsailAI model registry CLI entry point.

This script is dispatched through ``../bin/topsailai_models`` (a symlink to
``topsailai.cli``).  The basename ``topsailai_models`` is resolved by the
wrapper and mapped to ``cli/topsailai_models.py``.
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

from cli_topsailai.core import main

if __name__ == "__main__":
    import sys

    main(["models"] + sys.argv[1:])
