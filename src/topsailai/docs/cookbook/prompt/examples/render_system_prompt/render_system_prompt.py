#!/usr/bin/env python3
"""Render the deployment-specific system prompt fragment for one environment.

Scenario: the same agent package runs on a staging node and on a production node,
and the operator wants the model to know which release channel it is acting on and
which machine architecture it will run commands on before it triages an alert. The
package code is shared, so the fragment cannot live in the repository. It is
printed by this command instead and appended to the system prompt at prompt
construction.
"""

import os
import platform
import sys


def main() -> int:
    """Print the release channel and architecture, or fail when the channel is unset.

    Returns:
        0 after printing the fragment, 1 when the required variable is absent.
    """
    channel = os.environ.get("TOPSAILAI_PROMPT_CHANNEL", "")
    if not channel:
        print("render_system_prompt: TOPSAILAI_PROMPT_CHANNEL is unset", file=sys.stderr)
        return 1

    print(f"Release channel: {channel}")
    print(f"Architecture: {platform.machine()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
