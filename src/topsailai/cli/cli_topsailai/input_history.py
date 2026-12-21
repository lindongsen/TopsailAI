"""Read-only query helpers for the JSONL session input history.

The input history file lives in ``TOPSAILAI_HOME`` and stores one JSON object
per line with ``ts``, ``session_id`` and ``text`` fields. This module streams
the file instead of loading it into memory, and its default result cap is the
query default (1000), not the core history-loading default (100).

Author: DawsonLin
"""

from __future__ import annotations

import json
import os
import sys
from collections import deque
from typing import Any, Dict, List, Optional


#: Name of the input history file inside ``TOPSAILAI_HOME``.
INPUT_HISTORY_FILENAME = ".input_history.jsonl"

#: Default maximum number of entries returned by a query.
DEFAULT_INPUT_HISTORY_LIMIT = 1000

#: CLI-only environment variable that overrides the query limit.
INPUT_HISTORY_LIMIT_ENV = "TOPSAILAI_CLI_INPUT_HISTORY_LIMIT"


def resolve_input_history_limit(
    *, environ: Optional[Dict[str, str]] = None
) -> int:
    """Return the configured query limit, falling back to the default.

    An unset or empty variable selects the default. A non-empty value that is
    not a positive integer prints one warning to stderr and selects the default,
    because a limit that silently becomes zero would look like "no history".
    """
    source = os.environ if environ is None else environ
    raw = source.get(INPUT_HISTORY_LIMIT_ENV)
    if raw is None or raw == "":
        return DEFAULT_INPUT_HISTORY_LIMIT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        print(
            f"[WARN] Invalid {INPUT_HISTORY_LIMIT_ENV} ({raw!r}); using "
            f"{DEFAULT_INPUT_HISTORY_LIMIT}.",
            file=sys.stderr,
        )
        return DEFAULT_INPUT_HISTORY_LIMIT
    return value


def _matches(
    entry: Dict[str, Any], session_id: Optional[str], keyword: Optional[str]
) -> bool:
    """Return whether one history entry satisfies the query filters."""
    if session_id is not None and str(entry.get("session_id") or "") != session_id:
        return False
    if keyword is not None:
        text = str(entry.get("text") or "")
        if keyword.lower() not in text.lower():
            return False
    return True


def query_input_history(
    home: str,
    *,
    session_id: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = DEFAULT_INPUT_HISTORY_LIMIT,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Return the newest matching input history entries, newest first.

    Only the newest ``offset + limit`` matches are retained while streaming, so
    memory stays bounded by the requested window instead of the file size. A
    missing file is an empty result rather than an error.
    """
    filepath = os.path.join(home, INPUT_HISTORY_FILENAME)
    if not os.path.isfile(filepath):
        return []
    need = offset + limit
    if need <= 0:
        return []
    retained: deque = deque(maxlen=need)
    with open(filepath, "r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict) or "text" not in entry:
                continue
            if not _matches(entry, session_id, keyword):
                continue
            retained.append(entry)
    newest_first = list(reversed(retained))
    return newest_first[offset:offset + limit]
