"""Shared test bootstrap for the AI-team plugin.

The plugin source is not an installed package. Tests load `ai_team_tool` and the
`ai_team_utils` modules either standalone through `importlib.util` or by plain
import, so both the plugin root and its `plugin_ai_team/` folder must be importable
before any test module is collected.

Putting the bootstrap here makes every test file self-sufficient: a file run on
its own gets the same import path as a file run as part of the full suite. Test
files must not insert these paths themselves, or the suite would again depend on
collection order.
"""

import sys
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PLUGIN_ROOT / "plugin_ai_team"

for _path in (PLUGIN_ROOT, SRC_ROOT):
    _entry = str(_path)
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
