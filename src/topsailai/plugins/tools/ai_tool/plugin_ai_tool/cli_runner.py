"""Resolve and run the non-interactive topsailai CLI; author: DawsonLin.

The plugin is a thin wrapper: every command, option, confirmation rule and error
message belongs to the CLI. This module owns only the parts a wrapper must own —
finding the entry point, building the child environment, running the command
without a shell, and turning the CLI's JSON document into a Python value.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from topsailai.logger import logger
from topsailai.utils import env_tool

# Environment variable that overrides the resolved entry point. A node whose
# `topsailai` command is not on PATH sets this to the absolute entry path.
CLI_PATH_ENV = "TOPSAILAI_CLI_PATH"

# The command name the product installs on PATH. The plugin runs the same
# command a human runs, so the documented `topsailai --json ...` form is the
# contract rather than a private path.
CLI_COMMAND_NAME = "topsailai"


def resolve_cli_path() -> str | None:
    """Return the topsailai entry point, or None when it cannot be found.

    Resolution order: the explicit ``TOPSAILAI_CLI_PATH`` override, then the
    ``topsailai`` command on PATH. The override exists for a node whose PATH
    does not carry the product's bin directory; it is never guessed from the
    package layout, because a compiled install and a source checkout place the
    entry differently.
    """
    configured = env_tool.EnvReaderInstance.get(CLI_PATH_ENV)
    if configured:
        return configured
    return shutil.which(CLI_COMMAND_NAME)


def _child_environment(cli_path: str) -> dict[str, str]:
    """Return the child environment with the CLI bootstrap directory on PYTHONPATH.

    A compiled CLI entry bootstraps with a bare sibling import
    (``import _import_topsailai``). Running ``python cli/topsailai_cli.py`` puts
    the script's own directory on ``sys.path``; a compiled entry gets no such
    treatment, so the sibling module is unreachable and the entry dies before it
    parses arguments. Prepending the entry's ``cli`` directory keeps the
    documented ``topsailai`` command usable on a node that ships compiled
    entries. The directory is added only when it actually holds the bootstrap
    module, so an unrelated override path is left untouched.
    """
    env = os.environ.copy()
    entry = Path(cli_path).resolve()
    cli_dir = entry.parent.parent / "cli"
    bootstrap_present = any(
        (cli_dir / name).exists()
        for name in ("_import_topsailai.py", "_import_topsailai.so")
    )
    if not bootstrap_present:
        return env
    existing = env.get("PYTHONPATH", "")
    parts = [str(cli_dir)]
    if existing:
        parts.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def parse_json_document(stdout: str) -> Any:
    """Return the parsed JSON document in *stdout*, or None when it is not JSON.

    The CLI writes exactly one document on stdout when ``--json`` is selected,
    so a parse failure means the command printed something else — a human
    table, a traceback, or nothing. The caller keeps the raw text in that case
    instead of losing it.
    """
    text = stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def run_cli(
    cli_path: str,
    argv: list[str],
    timeout: int,
    stdin_text: str | None,
) -> dict[str, Any]:
    """Run one CLI command and return its raw outcome.

    The command is built as a list and run without a shell, so nothing is
    re-split, globbed or expanded: each element reaches the CLI exactly as
    written. ``--json`` is inserted immediately after the entry point, which is
    the documented global position, so every call produces a machine-readable
    document on stdout.

    Returns a dict with ``success``, ``exit_code``, ``stdout``, ``stderr`` and
    ``error``. ``error`` is set only when this wrapper could not run the CLI at
    all (a timeout or a launch failure); a CLI that ran and failed reports
    ``success=False`` with its own exit code and ``error=None``.
    """
    full_cmd = [cli_path, "--json", *argv]
    if stdin_text is None:
        stdin_options: dict[str, Any] = {"stdin": subprocess.DEVNULL}
    else:
        stdin_options = {"input": stdin_text}

    try:
        result = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            # A payload may carry bytes that are not valid UTF-8; decode them
            # with surrogateescape so the output is never lost to a
            # UnicodeDecodeError.
            errors="surrogateescape",
            timeout=timeout,
            env=_child_environment(cli_path),
            **stdin_options,
        )
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": "",
            "error": f"Command timed out after {timeout} seconds",
        }
    except Exception as error:  # noqa: BLE001 - reported to the caller verbatim
        logger.exception("Failed to execute topsailai command: %s", error)
        return {
            "success": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": "",
            "error": str(error),
        }

    return {
        "success": result.returncode == 0,
        "exit_code": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "error": None,
    }
