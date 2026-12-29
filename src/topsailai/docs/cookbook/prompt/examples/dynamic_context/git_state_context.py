#!/usr/bin/env python3
"""Report the git branch and working-tree state for the dynamic environment prompt.

Scenario: an operator asks the agent to commit a finished change, and the model
must know which branch it is on and whether the working tree is dirty before it
stages anything. The launcher's context sources are files and commands read once
per assembly, and the tree changes while the agent works, so the fact has to be
recomputed at every Environment refresh. This command reads the workspace and
the selected context item from the environment and prints the branch and the
dirty-file count.
"""

import os
import subprocess
import sys
from pathlib import Path

WORKSPACE_ENV = "TOPSAILAI_PROJECT_WORKSPACE"
ITEM_ENV = "TOPSAILAI_CONTEXT_ITEM"
MAX_LISTED_PATHS = 10


def _git(workspace: Path, *args: str) -> str:
    """Run one read-only git command in the workspace and return its stdout.

    Args:
        workspace: The project workspace directory.
        args: The git subcommand and its arguments.

    Returns:
        The standard output with only the trailing newline removed, so a
        porcelain status line keeps its leading space.

    Raises:
        RuntimeError: When git exits non-zero.
    """
    result = subprocess.run(
        ["git", "-C", str(workspace), *args],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "").strip() or "git failed")
    return result.stdout.rstrip("\n")


def main() -> int:
    """Print the branch and dirty-file count, or fail loudly.

    Returns:
        0 after printing the fragment, 1 when the workspace is unusable.
    """
    raw = os.getenv(WORKSPACE_ENV, "").strip()
    if not raw:
        print(f"git_state_context: {WORKSPACE_ENV} is unset", file=sys.stderr)
        return 1
    workspace = Path(raw)
    if not workspace.is_dir():
        print(f"git_state_context: {raw} is not a directory", file=sys.stderr)
        return 1
    try:
        branch = _git(workspace, "rev-parse", "--abbrev-ref", "HEAD").strip()
        status = _git(workspace, "status", "--porcelain")
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"git_state_context: {raw}: {exc}", file=sys.stderr)
        return 1

    paths = [line[3:] for line in status.splitlines() if line.strip()]
    item = os.getenv(ITEM_ENV, "").strip() or "(unset)"
    print(f"Context item: {item}")
    print(f"Git branch: {branch}")
    print(f"Dirty files: {len(paths)}")
    for path in paths[:MAX_LISTED_PATHS]:
        print(f"  {path}")
    if len(paths) > MAX_LISTED_PATHS:
        print(f"  ... and {len(paths) - MAX_LISTED_PATHS} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
