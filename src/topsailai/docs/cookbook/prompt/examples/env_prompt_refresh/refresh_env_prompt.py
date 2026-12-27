#!/usr/bin/env python3
"""Report whether the maintenance window is open, for the environment prompt.

Scenario: an operator runs the agent during a maintenance window, and the model
must know, before it decides whether a restart is safe, whether the window is
open right now and how long it has left. The window itself is a small state
file the operator edits, but "open now" and "minutes remaining" change every
minute, so no file can hold them. This command computes them from the window
file and the current clock and prints them for the environment prompt.
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

WINDOW_ENV = "TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE"


def _read_window(path: Path) -> tuple[datetime, datetime]:
    """Parse the start and end timestamps from the window state file.

    Args:
        path: The window state file.

    Returns:
        The start and end timestamps.

    Raises:
        ValueError: When the file does not hold two offset-aware ISO 8601
            timestamps in ascending order.
    """
    lines = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(lines) != 2:
        raise ValueError("expected two lines: start and end")
    start = datetime.fromisoformat(lines[0])
    end = datetime.fromisoformat(lines[1])
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("timestamps must carry a UTC offset")
    if end <= start:
        raise ValueError("end must be later than start")
    return start, end


def main() -> int:
    """Print the window state and the minutes remaining, or fail loudly.

    Returns:
        0 after printing the fragment, 1 when the window file is unusable.
    """
    raw = os.getenv(WINDOW_ENV, "").strip()
    if not raw:
        print(f"refresh_env_prompt: {WINDOW_ENV} is unset", file=sys.stderr)
        return 1
    path = Path(raw)
    if not path.is_file():
        print(f"refresh_env_prompt: {raw} is not a readable file", file=sys.stderr)
        return 1
    try:
        start, end = _read_window(path)
    except ValueError as exc:
        print(f"refresh_env_prompt: {raw}: {exc}", file=sys.stderr)
        return 1

    now = datetime.now(timezone.utc)
    if now < start:
        state = "CLOSED"
        detail = f"opens in {int((start - now).total_seconds() // 60)} minutes"
    elif now >= end:
        state = "CLOSED"
        detail = "the window has ended"
    else:
        state = "OPEN"
        detail = f"{int((end - now).total_seconds() // 60)} minutes remaining"
    print(f"Maintenance window: {start.isoformat()} .. {end.isoformat()}")
    print(f"State: {state}, {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
