"""Thin interactive loop for the TopsailAI CLI.

The implementation logic has been split into sibling modules under
``cli_topsailai/``.  This module contains only the interactive prompt,
command dispatch loop, and ``main()`` entry point.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from datetime import datetime
import json
import os
import re
import select
import signal
import sys
import shutil
import socket
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Any, Callable, List, Optional, Tuple

import cli_topsailai.state as state
from cli_topsailai.colors import Colors
from cli_topsailai.constants import (
    MANAGED_PROJECT_SPELLINGS,
    PROJECT_LIST_SESSIONS_ALIASES,
    PROJECT_LIST_SESSIONS_SPELLINGS,
    PROJECT_RECENT_SPELLINGS,
    QUIT_COMMAND_SPELLINGS,
    REFRESH_ALL_COMMAND_SPELLINGS,
    REFRESH_COMMAND_SPELLINGS,
    SESSION_COMMAND_SPELLINGS,
    WATCH_COMMAND_SPELLINGS,
)
from cli_topsailai.doc_scope import (
    build_doc_list,
    get_docs_dir,
    print_doc_table,
    resolve_doc,
)
from cli_topsailai.models_cli import (
    _register_models_subcommands,
)
from cli_topsailai.projects import (
    add_project,
    build_managed_project_list,
    delete_project_by_index,
    delete_project_by_path,
    load_projects,
    print_project_table,
)
from cli_topsailai.version import (
    emit_version,
    handle_version_request,
    parse_version_request,
)

# The build identity comes from the packaging-generated ``version`` record, so
# this module never hardcodes a version. See ``cli_topsailai.version``.

# Option spellings that consume a following value are derived from the parser
# by ``value_consuming_options`` and ``positional_skip_options`` below, so a
# newly declared option is covered by the raw-argv scans without a second edit.

# Tracks whether the project scope is showing session-based projects
# ("sessions") or the managed project list ("managed").
_project_scope_mode: str = "sessions"

# Holds the top-level ``models`` argparse subparser so bare ``topsailai models``
# can print help without relying on namespace attributes.
_MODELS_PARSER: Optional[argparse.ArgumentParser] = None

# Match ANSI escape sequences (e.g. "\033[32m") so they can be marked as
# non-printing when a prompt is passed to readline-based input().
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

# readline non-printing marker bytes.  Wrapping ANSI escape sequences with
# these prevents readline from counting invisible color codes when computing
# cursor position and backspace boundaries.
_RL_PROMPT_START_IGNORE = "\x01"
_RL_PROMPT_END_IGNORE = "\x02"

# Interval between automatic list refreshes in the workspace "watch" command.
# The request names one interval, so it is a fixed constant instead of an
# option that would add a second contract to document and test.
WATCH_REFRESH_INTERVAL_SECONDS = 5

# Lookup-record keys that describe the session rather than one process inside
# it. A task row is a different process in the same session, so it may receive
# only these keys: the remaining fields are the session process's own lifetime,
# liveness, model and usage counters, and publishing them on a worker row would
# report the manager's numbers as the worker's own. A worker's real model is
# available from its own ``metafile`` record instead.
SESSION_SCOPED_RECORD_KEYS = frozenset({
    "session_id",
    "session_name",
    "category",
    "task",
    "project_workspace",
    "pwd",
    "topsailai_home",
})


def _make_readline_safe_prompt(prompt: str) -> str:
    """Wrap ANSI escape sequences so readline ignores them for width calculations.

    Without these markers readline treats invisible color codes as visible
    characters, which causes backspace to cross the prompt boundary and
    produces cursor/line-wrap glitches.
    """
    return _ANSI_ESCAPE_RE.sub(
        lambda m: f"{_RL_PROMPT_START_IGNORE}{m.group(0)}{_RL_PROMPT_END_IGNORE}",
        prompt,
    )



def _resume_from_workspace_log(value, log_files, agent_mode, *, driver=None):
    """Resume an idle session selected from the workspace task list.

    Validates the 1-based row number, resolves the session ID, and delegates to
    the strict resume boundary. The strict path re-reads the persisted record
    and re-checks liveness instead of trusting the list snapshot, so a session
    that started after the list was built is refused rather than resumed twice.
    Returns True when the resume succeeded, False otherwise.
    """
    from cli_topsailai.project_scope import resume_session_result

    if not value.isdigit():
        print(f"\n{Colors.RED}[ERROR] Usage: /resume <number>{Colors.RESET}")
        return False
    idx = int(value) - 1
    if not (0 <= idx < len(log_files)):
        print(
            f"\n{Colors.RED}[ERROR] Invalid number. Please enter 1-{len(log_files)}.{Colors.RESET}"
        )
        return False
    selected_file = log_files[idx]
    session_id = selected_file.get("session_id", "")
    if not session_id or session_id == "(temp)":
        print(
            f"\n{Colors.RED}[ERROR] Selected entry has no resumable session ID.{Colors.RESET}"
        )
        return False
    resume_options = {
        "agent_mode": agent_mode, "emit_status": False,
        # The interactive resume is the same defect class as the strict resume:
        # it must go through the launcher and replace the opening observation.
        "clear_opening_context": True,
    }
    if driver is not None:
        resume_options["driver"] = driver
    return resume_session_result(session_id, **resume_options) == 0


def _read_input_with_prompt(prompt: str) -> str:
    """Read a line, using readline when possible so the prompt is protected.

    In an interactive TTY with readline available, the prompt is passed
    directly to ``input()`` after wrapping ANSI escapes with readline's
    non-printing markers.  This lets the terminal line editor know the
    visible prompt length, so backspace stops at the prompt boundary.

    When readline is unavailable or stdin is not a TTY, the prompt is printed
    explicitly and ``input()`` is called with an empty prompt, preserving the
    previous fallback behavior.
    """
    try:
        import readline
    except (NameError, ImportError):
        readline = None

    if readline is not None and sys.stdin.isatty():
        return input(_make_readline_safe_prompt(prompt)).strip()

    sys.stdout.write(prompt)
    sys.stdout.flush()
    return input("").strip()


def _try_handle_project_subcommand(
    argv: Optional[List[str]], agent_mode: str = "dtach"
) -> Optional[int]:
    """Handle non-interactive project CLI invocations.

    Returns an exit code when the subcommand is recognized and processed,
    otherwise ``None`` so normal interactive startup continues.
    """
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) < 1 or argv[0].lower() != "project":
        return None
    subcmd = argv[1].lower() if len(argv) > 1 else ""
    if subcmd == "list":
        json_output = len(argv) > 2 and argv[2:] == ["--json"]
        if len(argv) > 2 and not json_output:
            print(
                f"{Colors.RED}[ERROR] Usage: topsailai project list [--json]{Colors.RESET}"
            )
            return 2
        projects = build_managed_project_list()
        if json_output:
            print(json.dumps(projects, ensure_ascii=False))
            return 0
        if not projects:
            print(
                f"{Colors.YELLOW}[WARN] No managed projects found.{Colors.RESET}"
            )
            return 0
        print_project_table(projects)
        return 0
    if subcmd in PROJECT_LIST_SESSIONS_SPELLINGS:
        from cli_topsailai.project_scope import (
            build_project_list,
            print_project_table as print_project_session_table,
        )

        json_output = len(argv) > 2 and argv[2:] == ["--json"]
        if len(argv) > 2 and not json_output:
            print(
                f"{Colors.RED}[ERROR] Usage: topsailai project list_sessions [--json] "
                f"(alias: history){Colors.RESET}"
            )
            return 2
        entries = build_project_list(limit=30)
        if json_output:
            print(json.dumps(entries, ensure_ascii=False))
        elif not entries:
            print(
                f"\n{Colors.YELLOW}[WARN] No sessions with project_workspace found.{Colors.RESET}"
            )
        else:
            print_project_session_table(entries)
        return 0
    if subcmd not in ("add", "del", "launch", "resume"):
        print(
            f"{Colors.RED}[ERROR] Unknown project subcommand: {subcmd!r}. "
            f"Use: topsailai project add <path> [name], "
            f"topsailai project del <path>, topsailai project list, "
            f"topsailai project list_sessions (alias: history), "
            f"topsailai project launch <folder>, or "
            f"topsailai project resume <session>{Colors.RESET}"
        )
        return 1
    if len(argv) < 3:
        argument = "session" if subcmd == "resume" else "path"
        print(
            f"{Colors.RED}[ERROR] Usage: topsailai project {subcmd} "
            f"<{argument}>{Colors.RESET}"
        )
        return 1

    target = argv[2]
    driver = None
    if subcmd == "resume":
        from cli_topsailai.legacy_resume_cli import parse_args

        parsed = parse_args(argv[2:], target_name="session_id")
        if parsed is None:
            return 2
        target = parsed.session_id
        driver = parsed.driver
    if subcmd == "launch":
        from cli_topsailai.project_scope import launch_agent_in_folder

        launch_agent_in_folder(target, agent_mode=agent_mode)
        return 0
    if subcmd == "resume":
        from cli_topsailai.project_scope import resume_session_result

        resume_options = {"agent_mode": agent_mode, "clear_opening_context": True}
        if driver is not None:
            resume_options["driver"] = driver
        return resume_session_result(target, **resume_options)
    if subcmd == "add":
        name = " ".join(argv[3:]).strip() or None
        if add_project(target, name=name):
            print(f"{Colors.GREEN}[INFO] Project added: {target}{Colors.RESET}")
            return 0
        return 1
    if delete_project_by_path(target):
        return 0
    return 1

def _detect_agent_mode() -> str:
    """Auto-select the best available agent launch mode.

    Preference order: tmux > dtach > raw.  This mirrors the user's mental
    model (prefer terminal multiplexers, but fall back to raw mode when
    neither is installed).
    """
    if shutil.which("tmux"):
        return "tmux"
    if shutil.which("dtach"):
        return "dtach"
    return "raw"


def _preprocess_agent_mode(argv: List[str]) -> List[str]:
    """Normalize agent-mode options so they can be used without a value.

    When an agent-mode option is passed alone, argparse with ``nargs="?"``
    would consume the next positional token (e.g. a subcommand) as the value.
    To avoid ambiguity, we rewrite the argument list so that a bare option
    becomes ``--agent-mode=auto`` and explicit values are preserved.
    """
    result: List[str] = []
    valid_modes = {"raw", "dtach", "tmux"}
    subcommands = {"workspace", "docs", "project", "session"}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-m", "--agent-mode"):
            if i + 1 < len(argv):
                next_arg = argv[i + 1]
                if next_arg.startswith("-") or next_arg in subcommands:
                    result.append("--agent-mode=auto")
                elif next_arg in valid_modes:
                    result.append(f"--agent-mode={next_arg}")
                    i += 1
                else:
                    # Could be an invalid explicit value or a positional arg.
                    # Preserve it and let argparse validate the choice.
                    result.append(f"--agent-mode={next_arg}")
                    i += 1
            else:
                result.append("--agent-mode=auto")
        elif arg.startswith(("-m=", "--agent-mode=")):
            _, value = arg.split("=", 1)
            result.append(f"--agent-mode={value}")
        else:
            result.append(arg)
        i += 1
    return result



def _warn_deprecated(old_flag: str, new_cmd: str) -> None:
    """Print a deprecation warning for a legacy CLI option."""
    print(
        f"{Colors.YELLOW}[WARN] {old_flag} is deprecated and will be removed in a future release. "
        f"Use '{new_cmd}' instead.{Colors.RESET}",
        file=sys.stderr,
    )


class _UniqueResumeDriver(argparse.Action):
    """Reject conflicting repeated resume drivers while allowing identical values."""

    def __call__(self, parser, namespace, values, option_string=None):
        current = getattr(namespace, self.dest, None)
        if current is not None and current != values:
            raise argparse.ArgumentError(self, f"conflicting {option_string} values")
        setattr(namespace, self.dest, values)


def _handle_workspace_subcommand(args: argparse.Namespace) -> int:
    """Handle the non-interactive ``workspace`` subcommand."""
    workspace_command = getattr(args, "workspace_command", None)
    if workspace_command == "agent":
        from cli_topsailai.workspace_agent_cli import run_workspace_agent_cli
        return run_workspace_agent_cli(
            args.agent_args, startup_cwd=getattr(args, "startup_cwd", None),
        )
    if workspace_command == "kill":
        from cli_topsailai.workspace_kill_cli import run_workspace_kill_cli
        kill_args = list(args.kill_args)
        if getattr(args, "kill_help", False):
            kill_args.insert(0, "--help")
        if kill_args and kill_args[0] == "--":
            kill_args = kill_args[1:]
        return run_workspace_kill_cli(kill_args)
    if workspace_command == "resume":
        from cli_topsailai.workspace_resume_cli import run_workspace_resume_cli
        resume_args = ["-s", args.session_id]
        if args.agent_mode is not None:
            resume_args.extend(["--agent-mode", args.agent_mode])
        if args.background:
            resume_args.append("--background")
        if args.driver is not None:
            resume_args.extend(["--driver", args.driver])
        return run_workspace_resume_cli(
            resume_args, startup_cwd=getattr(args, "startup_cwd", None),
        )
    if workspace_command == "clean":
        from cli_topsailai.workspace_clean_cli import run_workspace_clean_cli
        clean_args = list(getattr(args, "clean_args", []) or [])
        if getattr(args, "clean_help", False):
            clean_args.insert(0, "--help")
        if clean_args and clean_args[0] == "--":
            clean_args = clean_args[1:]
        return run_workspace_clean_cli(clean_args)
    if workspace_command == "reclaim":
        from cli_topsailai.workspace_reclaim_cli import run_workspace_reclaim_cli
        reclaim_args = list(getattr(args, "reclaim_args", []) or [])
        if getattr(args, "reclaim_help", False):
            reclaim_args.insert(0, "--help")
        if reclaim_args and reclaim_args[0] == "--":
            reclaim_args = reclaim_args[1:]
        return run_workspace_reclaim_cli(reclaim_args)
    if workspace_command == "delete-task-records":
        from cli_topsailai.workspace_delete_task_records_cli import (
            run_workspace_delete_task_records_cli,
        )
        record_args = list(getattr(args, "delete_task_records_args", []) or [])
        if getattr(args, "delete_task_records_help", False):
            record_args.insert(0, "--help")
        if record_args and record_args[0] == "--":
            record_args = record_args[1:]
        return run_workspace_delete_task_records_cli(record_args)
    output_format = getattr(args, "format", None)
    include_runtime = bool(getattr(args, "include_runtime", False))
    include_session_status = bool(getattr(args, "include_session_status", False))
    if workspace_command == "list" and getattr(args, "json", False):
        output_format = "json"
    # Runtime data has no table representation, so asking for it selects the
    # JSON document instead of being rejected or silently dropped. The flag is
    # therefore a request for the data, not a modifier of an already-chosen
    # format.
    if workspace_command == "list" and include_runtime:
        output_format = "json"
    # The lock state has no table column either, so the same rule applies: the
    # flag requests data that only the JSON document can carry.
    if workspace_command == "list" and include_session_status:
        output_format = "json"
    include_completed = bool(getattr(args, "all", False))
    local_only = bool(getattr(args, "local", False))
    from cli_topsailai.log_files import SessionSelectorError, parse_session_selector

    try:
        session_ids = parse_session_selector(getattr(args, "session", None))
    except SessionSelectorError as error:
        print(
            f"{Colors.RED}[ERROR] Invalid session selector: {error}. "
            f"Usage: topsailai workspace list [-s ID1,ID2] [--local] [--json] "
            f"[--include-runtime] [--include-session-status]{Colors.RESET}",
            file=sys.stderr,
        )
        return 2
    if output_format == "json":
        _print_workspace_json(
            include_completed=include_completed, session_ids=session_ids,
            local_only=local_only, include_runtime=include_runtime,
            include_session_status=include_session_status,
        )
    else:
        color_enabled = (
            not bool(getattr(args, "no_color", False))
            and not bool(os.getenv("NO_COLOR"))
            and sys.stdout.isatty()
        )
        if color_enabled:
            _print_workspace_table(
                include_completed=include_completed, session_ids=session_ids,
                local_only=local_only,
            )
        else:
            import io

            captured = io.StringIO()
            with redirect_stdout(captured):
                _print_workspace_table(
                    include_completed=include_completed, session_ids=session_ids,
                    local_only=local_only,
                )
            print(_ANSI_ESCAPE_RE.sub("", captured.getvalue()), end="")
    return 0


def _handle_docs_list_subcommand(args: argparse.Namespace) -> int:
    """Handle the non-interactive ``docs list`` subcommand."""
    docs = build_doc_list()
    if getattr(args, "json_output", False):
        print(json.dumps(docs, ensure_ascii=True))
        return 0
    print_doc_table(docs)
    return 0


def _handle_docs_read_subcommand(args: argparse.Namespace) -> int:
    """Handle the non-interactive ``docs read <name>`` subcommand."""
    name = args.name
    result = resolve_doc(name)
    if getattr(args, "json_output", False):
        print(json.dumps(result, ensure_ascii=True))
        return 0 if result["status"] == "ok" else 1
    if result["status"] == "not_found":
        print(f"Doc not found: {name}")
        return 1
    if result["status"] == "conflict":
        print(f"Ambiguous doc name: {name}")
        print("Please use the precise folder/document.md format:")
        for option in result["options"]:
            print(f"  {option}")
        return 1
    print(result["content"])
    return 0


def _handle_models_subcommand(args: argparse.Namespace) -> int:
    """Delegate ``models`` subcommands to the models CLI module."""
    if getattr(args, "models_command", None) is None:
        if _MODELS_PARSER is not None:
            _MODELS_PARSER.print_help()
        return 1
    if getattr(args, "func", None) is None:
        if _MODELS_PARSER is not None:
            _MODELS_PARSER.print_help()
        return 1
    return args.func(args)


def _handle_project_subcommand(args: argparse.Namespace) -> int:
    """Delegate project subcommands to the existing handler."""
    argv = ["project", args.project_subcommand]
    if getattr(args, "json_output", False):
        argv.append("--json")
    project_path = getattr(args, "project_path", None)
    project_name = getattr(args, "project_name", None)
    session_id = getattr(args, "session_id", None)
    if project_path is not None:
        argv.append(project_path)
    if session_id is not None:
        argv.append(session_id)
    if getattr(args, "driver", None) is not None:
        argv.extend(["--driver", args.driver])
    if project_name is not None:
        argv.append(project_name)
    code = _try_handle_project_subcommand(argv, agent_mode=args.agent_mode)
    return 0 if code is None else code


def _prompt_project_workspace(entries: List[dict]) -> Optional[str]:
    """Prompt for a project row and return its normalized workspace path."""
    from cli_topsailai.models import (
        ModelConfigurationError,
        normalize_project_workspace,
    )

    if not entries:
        print(f"{Colors.RED}[ERROR] No project entries are available.{Colors.RESET}")
        return None
    try:
        answer = _read_input_with_prompt("Project number (q to cancel): ")
    except (EOFError, KeyboardInterrupt):
        return None
    if answer.lower() in ("q", "quit"):
        return None
    if not answer.isdigit() or not 1 <= int(answer) <= len(entries):
        print(
            f"{Colors.RED}[ERROR] Invalid project number. "
            f"Please enter 1-{len(entries)}.{Colors.RESET}"
        )
        return None
    entry = entries[int(answer) - 1]
    workspace = entry.get("project_workspace") or entry.get("path")
    if not workspace:
        print(
            f"{Colors.RED}[ERROR] Selected entry has no project workspace."
            f"{Colors.RESET}"
        )
        return None
    try:
        return normalize_project_workspace(workspace)
    except ModelConfigurationError as error:
        print(f"{Colors.RED}[ERROR] {error}{Colors.RESET}")
        return None


def _parse_start_folder(user_input: str) -> Optional[str]:
    """Return the folder named by ``-f/--folder`` on a ``start`` line.

    The folder is the whole remainder of the line, so a path containing spaces
    needs no quoting. ``-f=PATH`` and ``--folder=PATH`` are accepted as single
    tokens. ``None`` means the line carries no folder option, so the caller
    shows the managed project list and asks for a row number instead.

    Raises:
        ValueError: The line is malformed or the option has no value, so a typo
            never launches an agent in an unintended folder.
    """
    parts = user_input.split(None, 2)
    if len(parts) == 1:
        return None
    option = parts[1]
    if option in ("-f", "--folder"):
        if len(parts) < 3 or not parts[2].strip():
            raise ValueError("Usage: start [-f <folder>]")
        return parts[2].strip()
    if option.startswith(("-f=", "--folder=")):
        value = user_input.split("=", 1)[1].strip()
        if not value:
            raise ValueError("Usage: start [-f <folder>]")
        return value
    raise ValueError("Usage: start [-f <folder>]")


def _resolve_start_folder(folder: str) -> Optional[str]:
    """Return the absolute folder named by ``-f/--folder``.

    The path is expanded and made absolute, then required to be an existing
    directory, so a typo is reported instead of launching an agent in a folder
    that does not exist.
    """
    target = os.path.abspath(os.path.expanduser(folder.strip()))
    if not os.path.isdir(target):
        print(f"{Colors.RED}[ERROR] Folder is not a directory: {target}{Colors.RESET}")
        return None
    return target


def _handle_start_command(folder: Optional[str], agent_mode: str = "dtach") -> None:
    """Launch an agent in a chosen project folder.

    Without a folder the managed project list is displayed and one row number
    is requested, so the operator picks from exactly the list ``p`` shows. With
    a folder the list is skipped entirely and no prompt is issued.
    """
    from cli_topsailai.project_scope import (
        build_managed_project_list,
        launch_agent_in_folder,
        print_managed_project_table,
        resolve_agent_folder,
    )

    if folder is None:
        entries = build_managed_project_list()
        print_managed_project_table(entries)
        if not entries:
            return
        try:
            answer = _read_input_with_prompt("Project number (q to cancel): ")
        except (EOFError, KeyboardInterrupt):
            return
        if answer.lower() in ("q", "quit"):
            return
        # A non-numeric answer must never be read as a folder path, so the row
        # number is validated here instead of being forwarded to the resolver.
        if not answer.isdigit() or not 1 <= int(answer) <= len(entries):
            print(
                f"{Colors.RED}[ERROR] Invalid project number. "
                f"Please enter 1-{len(entries)}.{Colors.RESET}"
            )
            return
        target = resolve_agent_folder(answer, entries)
        if target is None:
            return
    else:
        target = _resolve_start_folder(folder)
        if target is None:
            return
    launch_agent_in_folder(target, agent_mode=agent_mode)


def _handle_models_action(
    command: str,
    project_workspace: Optional[str] = None,
) -> None:
    """List, inspect, select, or clear model configuration for one scope."""
    from cli_topsailai.models import (
        ModelConfigurationError,
        clear_selected_model,
        format_model_summary,
        load_models,
        resolve_effective_model,
        set_selected_model,
        validate_selectable_model,
    )

    registry = load_models()
    for error in registry.errors:
        print(f"{Colors.YELLOW}[WARN] {error}{Colors.RESET}")

    if command == "clear":
        changed = clear_selected_model(project_workspace)
        scope_name = "project" if project_workspace else "workspace"
        if changed:
            print(
                f"{Colors.GREEN}[INFO] Cleared {scope_name} model selection."
                f"{Colors.RESET}"
            )
        else:
            print(
                f"{Colors.YELLOW}[INFO] No {scope_name} model selection was set."
                f"{Colors.RESET}"
            )
        return

    if command == "current":
        try:
            effective = resolve_effective_model(
                registry.models,
                project_workspace=project_workspace,
            )
        except ModelConfigurationError as error:
            print(f"{Colors.RED}[ERROR] {error}{Colors.RESET}")
            return
        if effective.model is None:
            print(
                f"{Colors.YELLOW}[INFO] No persisted model selection; "
                f"agent launches inherit the current environment.{Colors.RESET}"
            )
            return
        print(
            f"{Colors.GREEN}[INFO] Effective model ({effective.source}): "
            f"{format_model_summary(effective.model)}{Colors.RESET}"
        )
        return

    if not registry.models:
        print(f"{Colors.RED}[ERROR] No model configurations are available.{Colors.RESET}")
        return

    selected_model_id = None
    try:
        selected_model_id = resolve_effective_model(
            registry.models,
            project_workspace=project_workspace,
        ).model_id
    except ModelConfigurationError as error:
        print(f"{Colors.YELLOW}[WARN] {error}{Colors.RESET}")

    print("\nAvailable model configurations:")
    for index, model in enumerate(registry.models, start=1):
        name = model.name
        if model.id == selected_model_id:
            name = f"{Colors.GREEN}{name}{Colors.RESET}"
        print(f"  {index}. {name}")
    try:
        answer = _read_input_with_prompt("Select model (q to cancel): ")
    except (EOFError, KeyboardInterrupt):
        return
    if answer.lower() in ("q", "quit"):
        return
    if not answer.isdigit() or not 1 <= int(answer) <= len(registry.models):
        print(
            f"{Colors.RED}[ERROR] Invalid model number. "
            f"Please enter 1-{len(registry.models)}.{Colors.RESET}"
        )
        return
    model = registry.models[int(answer) - 1]
    try:
        validate_selectable_model(model)
    except ModelConfigurationError as error:
        print(f"{Colors.RED}[ERROR] {error}.{Colors.RESET}")
        return
    try:
        set_selected_model(model.id, project_workspace=project_workspace)
    except (OSError, ModelConfigurationError) as error:
        print(f"{Colors.RED}[ERROR] Cannot save model selection: {error}{Colors.RESET}")
        return
    if model.environment:
        for env_name, env_value in model.environment.items():
            os.environ[env_name] = str(env_value)
            print(
                f"{Colors.GREEN}[INFO] Set environment variable: "
                f"{env_name}={env_value}{Colors.RESET}"
            )
    scope_name = "project" if project_workspace else "workspace"
    print(
        f"{Colors.GREEN}[INFO] Selected {scope_name} model: "
        f"{format_model_summary(model)}{Colors.RESET}"
    )


def setup_signal_handlers() -> None:
    """Register SIGINT/SIGTERM handlers for graceful shutdown."""
    from cli_topsailai.process import signal_handler

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)


def get_prompt() -> str:
    """Generate dynamic prompt based on current scope."""
    if state.current_scope == "project":
        return f"\n{Colors.GREEN}[project]{Colors.RESET}> "
    if state.current_scope == "session" and state.current_session_id:
        return (
            f"\n{Colors.GREEN}[session:{state.current_session_id}]{Colors.RESET}> "
        )
    if state.current_scope == "doc" and state.current_doc_filename:
        return f"\n{Colors.GREEN}[doc:{state.current_doc_filename}]{Colors.RESET}> "
    if state.current_scope == "doc":
        return f"\n{Colors.GREEN}[doc]{Colors.RESET}> "
    return f"\n{Colors.GREEN}[workspace]{Colors.RESET}> "


def _driver_authority(environment):
    """Resolve validated defaults and optional overrides at the CLI boundary."""
    from cli_topsailai.session_driver_config import resolve_driver_authority

    try:
        return resolve_driver_authority(environment)
    except (ValueError, OSError) as error:
        print(f"[ERROR] Driver configuration unavailable: {error}")
        return None


def _enrich_driver_rows(rows, home, authority):
    """Use the same resolved entry authority for table, JSON and status reads."""
    from cli_topsailai.formatting import enrich_workspace_rows

    if authority is None:
        enrich_workspace_rows(rows, home)
    else:
        enrich_workspace_rows(rows, home, driver_entry=authority.entry)


def _handle_driver_action(action, index, rows, home, authority, environment, discover):
    """Dispatch workspace-only operations without publishing CLI runtime records."""
    from pathlib import Path
    from cli_topsailai.session_driver_launcher import launch_driver, _row_identity

    if action == "driver_log":
        from cli_topsailai.session_driver_logs import print_driver_log
        print_driver_log(home, rows, index, discover)
        return None
    if action == "driver_meta":
        from cli_topsailai.session_driver_meta import print_driver_meta
        print_driver_meta(home, rows, index, discover)
        return None

    if action == "driver_start":
        result = launch_driver(rows, index, topsailai_home=Path(home),
                               authority=authority, environment=environment,
                               discover=discover)
        if result.reason == "authority_unavailable":
            print("[ERROR] Driver launch blocked: configuration unavailable; "
                  "check TOPSAILAI_CLI_SESSION_DRIVER_ENTRY and "
                  "TOPSAILAI_CLI_SESSION_DRIVER_PYTHON diagnostics and restart the CLI")
        else:
            print(f"[INFO] Driver: {result.outcome}; reason={result.reason}; "
                  f"exit_code={result.exit_code}")
        observation = result.observation
        child = result.child
    elif action == "driver_stop":
        from cli_topsailai.session_driver_stopper import stop_driver

        result = stop_driver(rows, index, topsailai_home=Path(home),
                             authority=authority, discover=discover)
        level = "INFO" if result.outcome in ("stopped", "already_stopped") else "ERROR"
        print(f"[{level}] Driver stop: {result.outcome}; reason={result.reason}")
        observation = result.observation
        child = None
    else:
        child = None
        try:
            if type(index) is not int or index < 1 or index > len(rows):
                raise ValueError("invalid_row_index")
            identity = _row_identity(rows[index - 1], Path(home))
            fresh = discover()
            _enrich_driver_rows(fresh, home, authority)
            matches = [row for row in fresh
                       if row.get("session_id") == identity[0]
                       and row.get("pid") == identity[1]
                       and row.get("filename") == rows[index - 1].get("filename")]
            if not matches or matches[0].get("driver_observation") is None:
                raise ValueError("ineligible_or_changed_row")
            observation = matches[0]["driver_observation"]
        except (ValueError, TypeError):
            print("[ERROR] Driver status rejected: ineligible_or_changed_row")
            return None
    if observation is not None:
        print(f"[INFO] Driver state={observation.state}; reason={observation.reason}; "
              f"pid={observation.driver_pid}; run_id={observation.run_id}; "
              f"verification={observation.verification.value}")
    return child


def _reap_driver_children(children):
    """Reap only exited detached children; never signal a resident driver."""
    for child in tuple(children):
        if child.poll() is not None:
            child.wait()
            children.remove(child)


def _show_selected_session_history(row: dict, task_dir: str) -> None:
    """Show one selected row's history, using its control channel when needed.

    A row with a real session id keeps the database retrieval path unchanged.
    A row without one (a temporary session displayed as ``(temp)``) is served
    through its existing control socket by invoking ``ctx.history``. When no
    control channel exists the previous message is kept, because the absence of
    a channel is not a transport failure.

    The retrieval itself lives in ``retrieve.show_session_history`` so runtime
    scope prints exactly the same history through exactly the same path.
    """
    from cli_topsailai.retrieve import show_session_history

    show_session_history(
        row.get("session_id"),
        task_dir,
        row=row,
        no_channel_message="No session ID available for this file.",
    )


def _show_literal_session_history(session_id: str, task_dir: str) -> None:
    """Show history for a literal session argument, including ``(temp)``.

    The literal temporary identity has no session id, so it is resolved to the
    single control socket that belongs to it. Several matching sockets are
    reported as ambiguous instead of being guessed.
    """
    from cli_topsailai.constants import TEMP_SESSION_MARKER
    from cli_topsailai.retrieve import show_session_history

    show_session_history(
        session_id,
        task_dir,
        no_channel_message=(
            f"No session ID available for session '{TEMP_SESSION_MARKER}'."
        ),
    )


def _stdin_has_pending_input() -> bool:
    """Return True when stdin already holds input that has not been read.

    The watch loop must stop as soon as the operator types anything, without
    consuming the line, because the caller returns to the normal prompt which
    reads that input itself. A stream that cannot be polled (no file
    descriptor, or a platform where ``select`` rejects it) reports True so the
    loop stops instead of running unattended forever.
    """
    try:
        fileno = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return True
    try:
        readable, _, _ = select.select([fileno], [], [], 0)
    except (OSError, ValueError):
        return True
    return bool(readable)


def _wait_for_watch_input(interval: float, *, poll_interval: float = 0.1) -> bool:
    """Wait up to *interval* seconds, returning True as soon as input arrives.

    The wait is polled in short slices so a typed key stops the loop promptly
    instead of after a full interval. A closed or unpollable stdin also
    reports True, so an unattended run cannot spin forever.
    """
    deadline = time.monotonic() + interval
    while True:
        if _stdin_has_pending_input():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(poll_interval, remaining))


def _watch_workspace_list(
    refresh: Callable[[], None],
    *,
    interval: float = WATCH_REFRESH_INTERVAL_SECONDS,
    wait: Callable[[float], bool] = _wait_for_watch_input,
) -> None:
    """Refresh the workspace task list every *interval* seconds until input.

    Each cycle prints one hint line stating that the list is being watched, so
    the operator can tell automatic refreshes from a frozen screen, and then
    refreshes the list. Any typed input stops the loop and is left unread, so
    the normal prompt consumes it as the next command.
    """
    while state.running:
        print(
            f"{Colors.DIM}[WATCH] Watching the workspace task list; "
            f"refreshing every {interval:g}s. "
            f"Press Enter or type a command to stop.{Colors.RESET}"
        )
        sys.stdout.flush()
        refresh()
        if wait(interval):
            print(f"{Colors.DIM}[WATCH] Stopped watching.{Colors.RESET}")
            sys.stdout.flush()
            return


def prompt_selection(
    files: List[dict], task_dir: str
) -> Tuple[str, Optional[Any]]:
    """
    Prompt user to select a file by number or enter a command.
    Returns (action, value).
    """
    from cli_topsailai.process import cleanup_children
    from cli_topsailai.yaml_commands import (
        find_yaml_command_for_help,
        handle_yaml_command,
        match_yaml_command,
    )
    from cli_topsailai.help_text import print_instruction_help

    _MAX_CONSECUTIVE_UNRECOGNIZED = 10
    _MAX_PROMPT_ITERATIONS = 100
    _consecutive_unrecognized = 0
    _iterations = 0

    while True:
        _iterations += 1
        if _iterations > _MAX_PROMPT_ITERATIONS:
            print(
                f"{Colors.RED}[ERROR] Maximum prompt iterations exceeded; "
                f"exiting to prevent an infinite loop.{Colors.RESET}"
            )
            return ("quit", None)
        try:
            prompt_text = get_prompt()
            # In an interactive TTY, pass the colored prompt to readline via
            # input() after wrapping ANSI escapes with RL_PROMPT_START_IGNORE
            # / RL_PROMPT_END_IGNORE markers.  This tells readline the visible
            # prompt length so backspace stops at the prompt boundary instead
            # of erasing it.  When readline is unavailable or stdin is not a
            # TTY, the prompt is printed explicitly and input() is called with
            # an empty prompt as a fallback.
            user_input = _read_input_with_prompt(prompt_text)
            if user_input:
                try:
                    import readline

                    readline.add_history(user_input)
                except (NameError, AttributeError, ImportError):
                    pass
                if state.history_manager is not None:
                    state.history_manager.append(
                        state.current_scope,
                        state.current_session_id or "",
                        user_input,
                    )

            if not user_input:
                continue
            lower_input = user_input.lower()

            if lower_input in QUIT_COMMAND_SPELLINGS:
                if state.current_scope == "doc":
                    return ("leave_scope", None)
                return ("quit", None)

            if user_input.startswith("!"):
                from cli_topsailai.shell_commands import execute_shell_command

                execute_shell_command(user_input)
                continue

            # A leading '/' is optional for the workspace task-list commands
            # below, so "meta 1" and "/meta 1" are equivalent.
            first_token = lower_input.split()[0] if lower_input.split() else ""

            if first_token in ("/meta", "meta") and state.current_scope != "runtime":
                if state.current_scope != "workspace" or state.workspace_showing_managed_projects:
                    print("[ERROR] /meta is only available in the ordinary workspace task list.")
                    continue
                parts = user_input.split()
                if (len(parts) != 2 or len(parts[1]) > 9
                        or re.fullmatch(r"[0-9]+", parts[1]) is None or int(parts[1]) < 1):
                    print("[ERROR] Usage: /meta <number> (--json is not supported)")
                    continue
                number = int(parts[1])
                if not 1 <= number <= len(files):
                    print(f"[ERROR] Invalid number. Please enter 1-{len(files)}.")
                    continue
                return ("meta", number - 1)

            if first_token in ("/kill", "kill"):
                if state.current_scope != "workspace" or state.workspace_showing_managed_projects:
                    print("[ERROR] /kill is only available in the ordinary workspace task list.")
                    continue
                parts = lower_input.split()
                if (len(parts) != 2 or len(parts[1]) > 9
                        or re.fullmatch(r"[0-9]+", parts[1]) is None or int(parts[1]) < 1):
                    print("[ERROR] Usage: /kill <number>")
                    continue
                number = int(parts[1])
                if not 1 <= number <= len(files):
                    print(f"[ERROR] Invalid number. Please enter 1-{len(files)}.")
                    continue
                return ("kill", number - 1)

            if first_token in ("/driver", "driver"):
                if state.current_scope != "workspace" or state.workspace_showing_managed_projects:
                    print("[ERROR] /driver is only available in the ordinary workspace task list.")
                    continue
                parts = lower_input.split()
                method = parts[1] if len(parts) > 1 and parts[1] in ("start", "status", "stop", "log", "meta") else None
                number = parts[-1]
                expected = 3 if method else 2
                if len(parts) != expected or len(number) > 9 or not re.fullmatch(r"[0-9]+", number) or int(number) < 1:
                    print("[ERROR] Usage: /driver <number>, /driver start <number>, /driver status <number>, /driver stop <number>, /driver log <number>, or /driver meta <number>")
                    continue
                # The bare form reads driver metadata, so "/driver 3" and
                # "/driver meta 3" are the same command. Launching requires the
                # explicit "start" method.
                return ("driver_" + method if method else "driver_meta", int(number))

            # Workspace scope: "watch" refreshes the task list on a fixed
            # interval until the operator types anything. It is a list-level
            # command like /meta and /kill, so it is checked before the
            # managed-project restricted block: that block would otherwise
            # answer with its generic "In projects list" message instead of
            # naming the scope which does accept this command.
            if lower_input in WATCH_COMMAND_SPELLINGS:
                if (
                    state.current_scope != "workspace"
                    or state.workspace_showing_managed_projects
                ):
                    print(
                        f"{Colors.RED}[ERROR] /watch is only available in the "
                        f"ordinary workspace task list.{Colors.RESET}"
                    )
                    continue
                return ("watch_list", None)

            # Restricted command set when workspace is showing the managed
            # project list. Only r/recent, p/projects, q/quit/cd, and
            # p agent <number> are accepted; everything else is rejected.
            # A leading '/' is optional for every accepted command.
            if (
                state.current_scope == "workspace"
                and state.workspace_showing_managed_projects
            ):
                if lower_input in PROJECT_RECENT_SPELLINGS:
                    return ("refresh", None)
                if lower_input in MANAGED_PROJECT_SPELLINGS:
                    return ("show_managed_projects", None)
                if lower_input in ("cd", "/cd"):
                    return ("refresh", None)
                if lower_input.startswith(("p ", "/p ")):
                    parts = user_input.split(None, 2)
                    subcmd = parts[1].lower() if len(parts) > 1 else ""
                    if subcmd == "agent":
                        if len(parts) < 3:
                            print(
                                f"{Colors.RED}[ERROR] Usage: p agent <number>{Colors.RESET}"
                            )
                            continue
                        arg = parts[2].strip()
                        if not arg.isdigit() or int(arg) <= 0:
                            print(
                                f"{Colors.RED}[ERROR] Usage: p agent <number>{Colors.RESET}"
                            )
                            continue
                        return ("agent_managed_project", arg)
                print(
                    f"{Colors.RED}[ERROR] In projects list; supported commands: "
                    f"r/recent, p/projects, q/quit/exit, cd, p agent <number>"
                    f"{Colors.RESET}"
                )
                continue

            # Workspace scope: "start" launches an agent in a project folder.
            # Without a folder it shows the managed project list and asks for a
            # row number, so the operator picks from exactly the list "p" shows.
            # With -f/--folder the list is skipped and no prompt is issued.
            if first_token in ("/start", "start"):
                if state.current_scope != "workspace":
                    print(
                        f"{Colors.RED}[ERROR] /start is only available in "
                        f"workspace scope.{Colors.RESET}"
                    )
                    continue
                try:
                    folder = _parse_start_folder(user_input)
                except ValueError as error:
                    print(f"{Colors.RED}[ERROR] {error}{Colors.RESET}")
                    continue
                return ("start", folder)

            # Project scope: r/recent shows recent session/project history.
            # This must be checked before the global r/refresh binding.
            if state.current_scope == "project" and (
                lower_input in PROJECT_RECENT_SPELLINGS
                or lower_input.startswith(
                    tuple(spelling + " " for spelling in PROJECT_RECENT_SPELLINGS)
                )
            ):
                parts = user_input.split(None, 1)
                if len(parts) > 1:
                    arg = parts[1].strip()
                    if arg.isdigit():
                        limit = int(arg)
                        if limit > 0:
                            state.project_scope_limit = limit
                        else:
                            print(
                                f"{Colors.RED}[ERROR] Limit must be a positive integer. "
                                f"Usage: r [limit] or recent [limit]{Colors.RESET}"
                            )
                            continue
                    else:
                        print(
                            f"{Colors.RED}[ERROR] Invalid limit: {arg!r}. "
                            f"Usage: r [limit] or recent [limit]{Colors.RESET}"
                        )
                        continue
                return ("show_recent_projects", None)

            # Workspace scope: "r all" / "refresh all" opts in to showing rows
            # whose exact session metadata records status=completed. This must
            # be checked before the plain r/refresh binding below.
            if (
                state.current_scope == "workspace"
                and lower_input in REFRESH_ALL_COMMAND_SPELLINGS
            ):
                return ("refresh", "all")

            if lower_input in REFRESH_COMMAND_SPELLINGS:
                return ("refresh", None)
            if lower_input.startswith("/clean") or lower_input.startswith("clean"):
                parts = user_input.split()
                if len(parts) == 1:
                    return ("clean", None)
                try:
                    indices = [int(p) - 1 for p in parts[1:]]
                    return ("clean_numbers", indices)
                except ValueError:
                    print(
                        f"{Colors.RED}[ERROR] Usage: /clean or /clean {{number}} "
                        f"[{{number}} ...]{Colors.RESET}"
                    )
                    continue

            if lower_input.startswith("/send") or lower_input.startswith("send"):
                if state.current_scope == "workspace":
                    print("[ERROR] /send is not available in workspace scope. Select a log to enter runtime scope first.")
                    continue
                return ("send", user_input)

            if lower_input in ("/retrieve", "retrieve"):
                return ("retrieve", None)

            if lower_input in ("/stream", "stream"):
                return ("stream", None)

            if state.current_scope == "workspace" and lower_input in ("scopes", "/scopes"):
                return ("scopes", None)

            if lower_input in ("/help", "help"):
                return ("help", None)

            if lower_input.startswith(("/help ", "help ")):
                keyword = user_input.split(None, 1)[1].strip()
                return ("help", keyword)

            # Per-command help: /cmd -h or /cmd --help
            help_match = re.match(r"^(.*?)\s+(-h|--help)$", user_input)
            if help_match:
                base_cmd = help_match.group(1).strip()
                instruction = find_yaml_command_for_help(base_cmd)
                if instruction:
                    # Only treat as help when the command does not consume
                    # arbitrary args, otherwise --help may be intended for the
                    # underlying external command.
                    if "{args}" not in instruction.get("cmd", ""):
                        return ("help_cmd", instruction)

            # Scope switching: cd doc enters the documentation scope.
            cd_match = re.match(r"^/?cd\s+(.+)$", user_input)
            if cd_match:
                target = cd_match.group(1).strip().lower()
                if target in ("doc", "docs", "usage", "memo"):
                    return ("enter_doc", None)

            # Bare cd returns to workspace scope from doc scope.
            if state.current_scope == "doc" and lower_input in ("cd", "/cd"):
                return ("leave_scope", None)
            # Project scope: cd {session_id|number} enters session scope using
            # the displayed entries, matching the behavior of bare numbers.
            if state.current_scope == "project":
                cd_match = re.match(r"^/?cd\s+(.+)$", user_input)
                if cd_match:
                    arg = cd_match.group(1).strip()
                    if arg.isdigit():
                        idx = int(arg) - 1
                        if 0 <= idx < len(files):
                            session_id = files[idx].get("session_id")
                            if not session_id:
                                print(
                                    f"{Colors.RED}[ERROR] Selected entry has no "
                                    f"session ID.{Colors.RESET}"
                                )
                                continue
                            if session_id == "(temp)":
                                print(
                                    f"{Colors.RED}[ERROR] No session ID available "
                                    f"for entry {idx + 1}.{Colors.RESET}"
                                )
                                continue
                            return ("enter_session", session_id)
                        print(
                            f"{Colors.RED}[ERROR] Invalid number. "
                            f"Please enter 1-{len(files)}.{Colors.RESET}"
                        )
                        continue
                    # Non-numeric argument is treated as a literal session ID.
                    return ("enter_session", arg)

            # Managed project list commands (available in workspace and project scopes).
            if state.current_scope in ("workspace", "project"):
                if lower_input in MANAGED_PROJECT_SPELLINGS:
                    return ("show_managed_projects", None)
                if lower_input.startswith(("p ", "/p ")):
                    parts = user_input.split(None, 2)
                    subcmd = parts[1].lower() if len(parts) > 1 else ""
                    if subcmd == "add":
                        args = parts[2] if len(parts) > 2 else ""
                        return ("add_managed_project", args)
                    if subcmd == "del":
                        if len(parts) < 3:
                            print(
                                f"{Colors.RED}[ERROR] Usage: p del <number>{Colors.RESET}"
                            )
                            continue
                        return ("delete_managed_project", parts[2].strip())
                    print(
                        f"{Colors.RED}[ERROR] Unknown project sub-command: "
                        f"'{subcmd}'. Use p add or p del.{Colors.RESET}"
                    )
                    continue
            if lower_input in ("/models", "models"):
                if state.current_scope in ("workspace", "project"):
                    return ("models", "select")
                print(
                    f"{Colors.RED}[ERROR] /models is only available in workspace "
                    f"or project scope.{Colors.RESET}"
                )
                continue
            if lower_input in (
                "/models current",
                "models current",
                "/models clear",
                "models clear",
            ):
                if state.current_scope in ("workspace", "project"):
                    return ("models", lower_input.split()[1])
                print(
                    f"{Colors.RED}[ERROR] /models is only available in workspace "
                    f"or project scope.{Colors.RESET}"
                )
                continue
            if lower_input.startswith(("/models ", "models ")):
                print(
                    f"{Colors.RED}[ERROR] Usage: /models, /models current, "
                    f"or /models clear{Colors.RESET}"
                )
                continue
            # Try YAML command matching first
            yaml_match = match_yaml_command(user_input, task_dir)
            if yaml_match:
                instruction, variables = yaml_match
                action = handle_yaml_command(instruction, variables)
                return (action, None)

            if first_token in SESSION_COMMAND_SPELLINGS:
                parts = user_input.split(None, 1)
                if len(parts) < 2:
                    print(
                        f"{Colors.RED}[ERROR] Usage: /session {{number|session_id}} "
                        f"(alias: /messages){Colors.RESET}"
                    )
                    continue
                arg = parts[1].strip()
                if arg.isdigit():
                    num = int(arg)
                    if 1 <= num <= len(files):
                        return ("session", num - 1)
                    print(
                        f"{Colors.RED}[ERROR] Invalid number. "
                        f"Please enter 1-{len(files)}.{Colors.RESET}"
                    )
                else:
                    # Literal session ID: resolve (temp) marker and retrieve.
                    from cli_topsailai.log_files import _resolve_literal_session_id

                    session_id = _resolve_literal_session_id(arg)
                    if not session_id:
                        print(
                            f"{Colors.RED}[ERROR] Invalid session ID.{Colors.RESET}"
                        )
                        continue
                    return ("session_id", session_id)
                continue

            if (
                lower_input == "/agent"
                or lower_input.startswith("/agent ")
                or lower_input.startswith("agent ")
                or (state.current_scope == "project" and lower_input == "agent")
            ):
                parts = user_input.split(None, 1)
                if len(parts) < 2:
                    print(
                        f"{Colors.RED}[ERROR] Usage: /agent {{number}} or /agent {{folder}}{Colors.RESET}"
                    )
                    continue
                return ("agent", parts[1].strip())

            if (
                lower_input == "/resume"
                or lower_input.startswith("/resume ")
                or lower_input.startswith("resume ")
                or (state.current_scope == "project" and lower_input == "resume")
            ):
                parts = user_input.split(None, 1)
                if len(parts) < 2:
                    print(
                        f"{Colors.RED}[ERROR] Usage: /resume {{number}}{Colors.RESET}"
                    )
                    continue
                return ("resume", parts[1].strip())
            try:
                selected = int(user_input)
                if (
                    state.current_scope == "workspace"
                    and state.workspace_showing_managed_projects
                ):
                    print(
                        f"\n{Colors.YELLOW}[INFO] In projects list; press 'r' "
                        f"to return to the workspace task list.{Colors.RESET}"
                    )
                    continue
                if state.current_scope == "doc":
                    if 1 <= selected <= len(files):
                        return ("read_doc", selected - 1)
                    print(
                        f"{Colors.RED}[ERROR] Invalid number. "
                        f"Please enter 1-{len(files)}.{Colors.RESET}"
                    )
                    continue
                if 1 <= selected <= len(files):
                    if state.current_scope == "project":
                        session_id = files[selected - 1].get("session_id")
                        if not session_id:
                            print(
                                f"{Colors.RED}[ERROR] Selected entry has no "
                                f"session ID.{Colors.RESET}"
                            )
                            continue
                        return ("enter_session", session_id)
                    return ("watch", selected - 1)
                print(
                    f"{Colors.RED}[ERROR] Invalid number. "
                    f"Please enter 1-{len(files)}.{Colors.RESET}"
                )
                continue
            except ValueError:
                if state.current_scope == "project":
                    print(
                        f"{Colors.RED}[ERROR] Unknown command: '{user_input}'. "
                        f"Please enter a number, r [limit], recent [limit], /refresh "
                        f"(alias: /list, /l), /session {{number}} (alias: /messages), "
                        f"/agent {{number|folder}}, /resume {{number}}, /clean, /send, /help, or 'q'.{Colors.RESET}"
                    )
                else:
                    print(
                        f"{Colors.RED}[ERROR] Unknown command: '{user_input}'. "
                        f"Please enter a number, /refresh (alias: /list, /l), r all, "
                        f"/session {{number}} (alias: /messages), "
                        f"/agent {{number|folder}}, /resume {{number}}, "
                        f"{'/kill <number>, /meta <number>, /watch, /driver <number>, /driver start <number>, /driver status <number>, /driver stop <number>, /driver log <number>, /driver meta <number>, ' if state.current_scope == 'workspace' else ''}"
                        f"/clean, {'/send, ' if state.current_scope != 'workspace' else ''}/help, or 'q'.{Colors.RESET}"
                    )
                _consecutive_unrecognized += 1
                if _consecutive_unrecognized >= _MAX_CONSECUTIVE_UNRECOGNIZED:
                    print(
                        f"{Colors.RED}[ERROR] Too many unrecognized commands; "
                        f"exiting to prevent an infinite loop.{Colors.RESET}"
                    )
                    return ("quit", None)

        except (EOFError, KeyboardInterrupt):
            print(f"\n{Colors.YELLOW}[INFO] Exiting...{Colors.RESET}")
            cleanup_children()
            return ("quit", None)


def _print_workspace_table(
    include_completed: bool = False,
    session_ids: Optional[List[str]] = None,
    local_only: bool = False,
) -> None:
    """Print the workspace task list and return.

    This helper is used by the ``-w`` / ``--workspace`` flag to display the
    same table that normally appears at the ``[workspace]>`` prompt without
    entering interactive mode. ``include_completed`` mirrors ``r all``,
    ``session_ids`` restricts the table to the named sessions, and
    ``local_only`` keeps only rows produced on this host.
    """
    from cli_topsailai.formatting import print_header, print_table
    from cli_topsailai.log_files import discover_workspace_log_files as discover_log_files
    from cli_topsailai.paths import get_topsailai_home
    from cli_topsailai.session_info import enrich_files_with_session_names
    from cli_topsailai.workspace_hostname import filter_workspace_rows_by_hostname

    topsailai_home = get_topsailai_home()
    driver_authority = _driver_authority(os.environ)
    task_dir = os.path.join(topsailai_home, "workspace", "task")

    print_header("TopsailAI Task Watcher")
    print(f"{Colors.DIM}HOST: {socket.gethostname()}{Colors.RESET}")
    print(f"{Colors.DIM}PWD:  {os.getcwd()}{Colors.RESET}")
    print(f"{Colors.DIM}HOME: {topsailai_home}{Colors.RESET}")
    print(f"{Colors.DIM}DIR:  {task_dir}{Colors.RESET}")

    log_files = discover_log_files(
        task_dir, include_completed=include_completed, session_ids=session_ids,
    )
    enrich_files_with_session_names(log_files)
    _enrich_driver_rows(log_files, topsailai_home, driver_authority)
    if local_only:
        # The filter runs after enrichment so it reads the same resolved
        # hostname the table renders, never a partially populated row.
        log_files = filter_workspace_rows_by_hostname(log_files, socket.gethostname())
    if log_files:
        from cli_topsailai.workspace_llm_stats import collect_workspace_agent_stats

        agent_stats = collect_workspace_agent_stats(log_files, task_dir)
        runtime_by_filename = _collect_workspace_runtime_for_table(log_files, task_dir)
        print_table(log_files, agent_stats_by_filename=agent_stats,
                    runtime_by_filename=runtime_by_filename)
    elif session_ids is not None:
        print(
            f"\n{Colors.YELLOW}[WARN] No log files found for the selected "
            f"sessions: {', '.join(session_ids)}{Colors.RESET}"
        )
        print(f"  {task_dir}")
    elif local_only:
        # Files may exist while every one of them came from another host, so
        # this warning names the host instead of claiming the directory is empty.
        print(
            f"\n{Colors.YELLOW}[WARN] No log files found for this host: "
            f"{socket.gethostname()}{Colors.RESET}"
        )
        print(f"  {task_dir}")
    else:
        print(f"\n{Colors.YELLOW}[WARN] No .stdout log files found in:{Colors.RESET}")
        print(f"  {task_dir}")


def _resolve_namespace_host_pid(
        namespace_pid: int, session_id: Optional[str], evidence_path: str,
) -> Optional[int]:
    """Resolve a namespace-local PID to the caller-visible session owner.

    The implementation lives in ``pid_namespace`` so runtime operations and
    this listing share one authority. A PID already holding the evidence is the
    same-namespace owner. Otherwise Linux ``SO_PEERCRED`` supplies the server
    PID as visible to this caller; verified ``NSpid`` scanning is only the
    compatibility fallback when peer credentials are unavailable.
    """
    from cli_topsailai.pid_namespace import resolve_namespace_host_pid
    return resolve_namespace_host_pid(namespace_pid, session_id, evidence_path)



def _workspace_json_item(file_info: dict, index: int,
                         runtime: Optional[dict] = None,
                         session_status: Optional[dict] = None,
                         llm_request_stat: Optional[dict] = None,
                         token_stat: Optional[dict] = None,
                         tool_stat: Optional[dict] = None,
                         turn_stat: Optional[dict] = None) -> dict:
    """Build one stable JSON item with optional process-generation evidence.

    ``runtime`` is the row's collected runtime record, or ``None`` when the
    caller did not ask for it. The key is always present so the item schema
    never changes shape between invocations.

    ``llm_request_stat`` is the row's live request-statistics snapshot, or
    ``None`` only when collection itself was unavailable. It belongs to the
    exact process represented by the row, including task/member agents.

    ``session_status`` is the row's collected lock-based session state, or
    ``None`` when the caller did not ask for it. It is deliberately a separate
    field from ``status``: ``status`` describes the agent process (``input``,
    ``running``, ``idle``), while ``session_status`` describes the session lock
    (``processing`` when a task holds the session, ``idle`` when it is free).
    The two are independent, so neither may overwrite the other. The key is
    always present so the item schema never changes shape between invocations.
    """
    from cli_topsailai.agent_launch_process import _process_identity
    from cli_topsailai.log_files import is_process_holding_file
    from cli_topsailai.session_stats import row_last_stats
    from cli_topsailai.workspace_hostname import _row_owns_filename

    pid = file_info.get("workspace_display_pid", file_info.get("workspace_pid"))
    status = file_info.get("workspace_status", "idle")
    generation = None
    evidence_pid = file_info.get("pid")
    evidence_path = file_info.get("path")
    # The filename is the ownership evidence, and both stdout kinds carry the
    # writer's own PID: a session process writes ``{session}.{pid}.session.stdout``
    # while a task agent writes ``{session}.{pid}[.{task_id}].task.stdout``. The
    # shared helper already encodes both conventions, so a task row is authorized
    # by the same rule instead of a second copy of it. A task agent runs with
    # session tee disabled, so ``.task.stdout`` is the only file it ever writes
    # and the only evidence that can authorize it.
    if (_row_owns_filename(file_info) and type(evidence_pid) is int
            and isinstance(evidence_path, str)
            and is_process_holding_file(evidence_pid, evidence_path)):
        identity = _process_identity(evidence_pid)
        if identity is not None:
            generation = identity[1]
    elif (_row_owns_filename(file_info) and type(evidence_pid) is int
            and isinstance(evidence_path, str)):
        # The recorded PID is the writer's own, which is namespace-local when the
        # agent runs inside a PID namespace, so resolving it in this namespace can
        # name an unrelated process. The session control socket is the authority
        # that survives that boundary: it is addressed by filename, answered only
        # by the process that owns the session, and it never depends on a PID
        # meaning the same thing on both sides. A candidate host PID is therefore
        # accepted only when it both holds this row's evidence file and answers
        # the heartbeat, so an unrelated process that merely shares the recorded
        # number cannot mint a generation.
        host_pid = _resolve_namespace_host_pid(
            evidence_pid, file_info.get("session_id"), evidence_path)
        if host_pid is not None:
            identity = _process_identity(host_pid)
            if identity is not None:
                generation = identity[1]
    observation = file_info.get("driver_observation")
    driver = None
    if observation is not None:
        driver = {
            "state": observation.state,
            "reason": observation.reason,
            "driver_pid": observation.driver_pid,
            "run_id": observation.run_id,
            "metadata_status": observation.metadata.status if observation.metadata else None,
            "verification": observation.verification.value,
        }
    ctime = file_info.get("ctime")
    created_at = None
    if ctime is not None:
        created_at = datetime.fromtimestamp(ctime).astimezone().strftime(
            "%Y-%m-%dT%H:%M:%S%z"
        )
    # The origin hostname is metadata evidence only, so an absent or invalid
    # value stays empty instead of being replaced by the local hostname.
    hostname = file_info.get("hostname")
    if not isinstance(hostname, str):
        hostname = ""
    # A task row is a child process log rather than a session of its own, so the
    # qualifier mirrors the table's "(task)" prefix for machine consumers. The
    # key is always present and stays null for an ordinary session row, so the
    # item schema never changes shape between row kinds.
    is_task = bool(file_info.get("is_task", False))
    # The display layer rewrites the reserved ``topsailai`` prefix into the
    # ``(temp)`` label, but a machine consumer needs the absent identity rather
    # than a human escape. An empty string matches the existing convention used
    # by ``topsailai_session_info``, the JSON ``hostname`` field and a temporary
    # session's stored metadata record.
    from cli_topsailai.constants import TEMP_SESSION_MARKER

    json_session_id = file_info.get("session_id")
    if json_session_id == TEMP_SESSION_MARKER:
        json_session_id = ""
    # The exact session metadata file is already read and identity-validated by
    # the hostname enrichment, so exposing it costs no extra I/O, subprocess or
    # directory scan. A row without a usable record reports ``null`` rather than
    # an empty object, so a consumer can tell "no record" from "record with no
    # fields", and the key is always present so the item schema never changes
    # shape between row kinds.
    metafile = file_info.get("_workspace_session_meta_data")
    if not isinstance(metafile, dict):
        metafile = None
    # The stats file is an append-only log of cumulative snapshots, so only its
    # last complete record describes the current state. It is per-PID, so it is
    # the one source that describes this exact agent rather than the session it
    # belongs to: a task row receives its own counters here even though the
    # session lookup record is filtered to session-scoped keys. The read is one
    # bounded tail seek per row, so it costs no directory scan and never grows
    # with the file. A row without a usable record reports ``null`` rather than
    # an empty object, and the key is always present so the item schema never
    # changes shape between row kinds.
    last_stats = row_last_stats(file_info)
    item = {
        "no": index,
        "filename": file_info.get("filename", ""),
        "session_name": file_info.get("session_name"),
        "session_id": json_session_id,
        "is_task": is_task,
        "session_qualifier": "task" if is_task else None,
        "pid": pid,
        "process_generation": generation,
        "status": status,
        # The lock-based session state sits next to ``status`` so the two
        # different meanings are read together: ``status`` is the agent
        # process, ``session_status`` is the session lock.
        "session_status": session_status,
        "completed": bool(file_info.get("workspace_completed", False)),
        "driver": driver,
        "created_at": created_at,
        "project_workspace": file_info.get("project_workspace"),
        "hostname": hostname,
        "metafile": metafile,
        "last_stats": last_stats,
        "token_stat": token_stat,
        "tool_stat": tool_stat,
        "llm_request_stat": llm_request_stat,
        "turn_stat": turn_stat,
        "runtime": runtime,
    }
    # The lookup record describes the session's live state and is already in
    # memory, so it is merged into the item body instead of being nested. A task
    # row is a different process inside the same session, so it receives only the
    # session-scoped keys: the record's lifetime, liveness and usage counters
    # belong to the session process, and merging them would publish the
    # manager's numbers as the worker's own. The keys the body already owns are
    # skipped: three of them carry identical values, while the lookup's
    # ``status`` is coarser and capitalized, so it is exposed as ``status_raw``
    # rather than overwriting the finer-grained body value. When the lookup
    # failed there is no record, so these fields stay absent instead of
    # reporting a misleading ``null``.
    record = file_info.get("_workspace_session_record")
    if isinstance(record, dict):
        if is_task:
            record = {
                key: value for key, value in record.items()
                if key in SESSION_SCOPED_RECORD_KEYS
            }
        for key, value in record.items():
            if key not in item:
                item[key] = value
        if "status" in record:
            item["status_raw"] = record["status"]
    return item


def _collect_workspace_runtime_for_table(
    log_files: List[dict],
    task_dir: str,
) -> dict:
    """Best-effort runtime collection for the workspace table's Model column.

    The table shows the live model name when a row's runtime record resolved to
    ``ok`` and falls back to the row's own session metadata otherwise. Collection
    is display-only and never aborts the table: any failure yields an empty
    mapping so every row degrades to its metadata fallback. This lives in the
    command layer, not in ``print_table``, so the formatter stays free of any
    control-channel call.
    """
    try:
        from cli_topsailai.workspace_runtime import collect_workspace_runtime

        return collect_workspace_runtime(log_files, task_dir)
    except Exception:
        return {}


def _collect_workspace_item_enrichments(
    log_files: List[dict],
    task_dir: str,
    *,
    include_runtime: bool = False,
    include_session_status: bool = False,
    timeout: Optional[float] = None,
) -> tuple[dict, dict, dict]:
    """Collect the optional and always-on data used by workspace JSON items.

    This is the shared enrichment boundary for the workspace list and every
    command that projects one of its rows. Adding another process-owned field
    here therefore makes it available to those projections without duplicating
    collector calls at each command entry point.
    """
    runtime_by_filename = {}
    if include_runtime:
        try:
            from cli_topsailai.workspace_runtime import collect_workspace_runtime

            kwargs = {} if timeout is None else {"timeout": timeout}
            runtime_by_filename = collect_workspace_runtime(
                log_files, task_dir, **kwargs
            )
        except Exception:
            runtime_by_filename = {}

    agent_stats_by_filename = {}
    try:
        from cli_topsailai.workspace_llm_stats import collect_workspace_agent_stats

        kwargs = {} if timeout is None else {"timeout": timeout}
        agent_stats_by_filename = collect_workspace_agent_stats(
            log_files, task_dir, **kwargs
        )
    except Exception:
        agent_stats_by_filename = {}

    session_status_by_filename = {}
    if include_session_status:
        try:
            from cli_topsailai.workspace_session_status import (
                collect_workspace_session_status,
            )

            session_status_by_filename = collect_workspace_session_status(log_files)
        except Exception:
            session_status_by_filename = {}
    return runtime_by_filename, session_status_by_filename, agent_stats_by_filename


def _build_workspace_json_items(
    log_files: List[dict],
    task_dir: str,
    *,
    include_runtime: bool = False,
    include_session_status: bool = False,
    timeout: Optional[float] = None,
) -> List[dict]:
    """Build workspace JSON items through one shared enrichment pipeline."""
    runtime, session_status, agent_stats = _collect_workspace_item_enrichments(
        log_files,
        task_dir,
        include_runtime=include_runtime,
        include_session_status=include_session_status,
        timeout=timeout,
    )
    return [
        _workspace_json_item(
            file_info,
            index,
            runtime=runtime.get(file_info.get("filename")),
            session_status=session_status.get(file_info.get("filename")),
            **{
                key: (agent_stats.get(file_info.get("filename")) or {}).get(key)
                for key in ("token_stat", "tool_stat", "llm_request_stat", "turn_stat")
            },
        )
        for index, file_info in enumerate(log_files, start=1)
    ]


GLOBAL_JSON_FLAG = "--json"


def _global_json_consumed(args: argparse.Namespace, remainder: List[str]) -> bool:
    """Report whether the command already consumed the ``--json`` request.

    A command with a structured form takes the flag through its own ``--json``
    option, or through a ``REMAINDER`` argument that forwards it to a runner
    which parses it. Both leave the flag inside the parsed namespace. A command
    with no structured form leaves it in the remainder, which is the only case
    the global request has to refuse.

    The declared destinations differ per command (``json``, ``json_output``),
    so a destination counts when its name carries ``json`` as a whole word
    rather than only when it ends with it.
    """
    if GLOBAL_JSON_FLAG in remainder:
        return False
    for value in vars(args).values():
        if isinstance(value, (list, tuple)) and GLOBAL_JSON_FLAG in value:
            return True
    for name, value in vars(args).items():
        if value is True and "json" in name.split("_"):
            return True
    return False


def _enforce_global_json_request(
    args: argparse.Namespace,
    remainder: List[str],
    requested: bool,
    argv: List[str],
) -> None:
    """Fail loudly when a global ``--json`` request has no structured form.

    A command that cannot consume the flag would print a human table, so the
    request is refused with a JSON error document instead of silently breaking
    the machine-parseable contract.
    """
    if not requested:
        return
    if _global_json_consumed(args, remainder):
        return
    _fail_without_json(" ".join(argv[:2]) or "topsailai")


def extract_global_json_flag(
    argv: List[str],
    value_options: Optional[Tuple[str, ...]] = None,
) -> Tuple[List[str], bool]:
    """Split a global ``--json`` request out of the raw argument list.

    The flag is global, so it is accepted before the subcommand
    (``topsailai --json workspace list``) as well as after it. Every standalone
    occurrence is removed and reported once; the caller re-injects the flag into
    the argument list it forwards, so each command keeps parsing it through its
    own existing ``--json`` option.

    A token after a ``--`` terminator is positional data and never a flag, and a
    token that follows an option which always consumes one value is that
    option's value rather than a flag. Both rules mirror the raw-argv version
    scan used for ``--version``.
    """
    if GLOBAL_JSON_FLAG not in argv:
        return list(argv), False
    if value_options is None:
        value_options = value_consuming_options()
    value_options = set(value_options)
    remaining: List[str] = []
    requested = False
    expect_value = False
    terminated = False
    for token in argv:
        if not terminated and token == "--":
            terminated = True
            remaining.append(token)
            expect_value = False
            continue
        if not terminated and not expect_value and token == GLOBAL_JSON_FLAG:
            requested = True
            continue
        expect_value = terminated is False and token in value_options
        remaining.append(token)
    return remaining, requested


def _reinject_global_json_flag(argv: List[str]) -> List[str]:
    """Append the flag to an argument list forwarded to a command runner.

    Early-dispatch runners parse their own arguments, so the global request has
    to reach them as the ``--json`` token they already understand.
    """
    if GLOBAL_JSON_FLAG in argv:
        return list(argv)
    return [*argv, GLOBAL_JSON_FLAG]


def _fail_without_json(command: str) -> None:
    """Refuse a command that has no structured output form.

    A global ``--json`` request promises machine-parseable output. Printing a
    human table would break that promise silently, so an uncovered command
    fails loudly with a JSON error document instead.
    """
    from cli_topsailai.workspace_receipt import emit_failure

    emit_failure(
        action=command,
        exit_code=2,
        error_code="json_output_unsupported",
        message=(
            f"'{command}' has no JSON output form; the global --json flag "
            "covers only commands that declare a --json option"
        ),
    )
    # The refusal is terminal: continuing would run the command and print a
    # human line after the receipt, breaking the machine-parseable contract.
    sys.exit(2)


def _print_workspace_json(
    include_completed: bool = False,
    session_ids: Optional[List[str]] = None,
    local_only: bool = False,
    include_runtime: bool = False,
    include_session_status: bool = False,
) -> None:
    """Print the filtered workspace rows through the shared JSON-item pipeline."""
    from cli_topsailai.log_files import discover_workspace_log_files as discover_log_files
    from cli_topsailai.paths import get_topsailai_home
    from cli_topsailai.session_info import enrich_files_with_session_names
    from cli_topsailai.workspace_hostname import filter_workspace_rows_by_hostname

    topsailai_home = get_topsailai_home()
    driver_authority = _driver_authority(os.environ)
    task_dir = os.path.join(topsailai_home, "workspace", "task")
    log_files = discover_log_files(
        task_dir, include_completed=include_completed, session_ids=session_ids,
    )
    enrich_files_with_session_names(log_files)
    _enrich_driver_rows(log_files, topsailai_home, driver_authority)
    if local_only:
        log_files = filter_workspace_rows_by_hostname(log_files, socket.gethostname())
    items = _build_workspace_json_items(
        log_files,
        task_dir,
        include_runtime=include_runtime,
        include_session_status=include_session_status,
    )
    payload = {
        "host": socket.gethostname(),
        "pwd": os.getcwd(),
        "home": topsailai_home,
        "task_dir": task_dir,
        "items": items,
        "total": len(items),
    }
    print(json.dumps(payload, ensure_ascii=False))


def main(argv: Optional[List[str]] = None) -> None:
    """Main entry point for the TopsailAI CLI."""
    global _project_scope_mode
    if argv is None:
        argv = []

    # A global ``--json`` request is split out before any dispatch, because the
    # early branches below match on raw arguments and never reach argparse. The
    # flag is re-injected into every argument list that is forwarded, so each
    # command keeps producing output through the ``--json`` option it already
    # declares instead of a second global output contract.
    argv, global_json_requested = extract_global_json_flag(argv)
    if global_json_requested:
        argv = _reinject_global_json_flag(argv)

    # Answer a version request before any dispatch or configuration work, so a
    # binary with no configuration still reports its version and a version
    # request never becomes a configuration error. The scan reads the raw
    # arguments because argparse stops at the first positional argument, so
    # ``workspace -v`` never reaches the top-level flag set.
    handle_version_request("topsailai.py", argv, value_consuming_options())

    if argv and argv[0] == "runtime":
        from cli_topsailai.runtime_cli import run_runtime_cli

        sys.exit(run_runtime_cli(argv[1:]))

    if argv and argv[0] == "session":
        from cli_topsailai.session_cli import run_session_cli

        sys.exit(run_session_cli(argv[1:]))

    if argv and argv[0] == "token-usage":
        from cli_topsailai.token_usage import run_token_usage_cli

        sys.exit(run_token_usage_cli(argv[1:]))

    if argv and argv[0] == "--internal-workspace-agent-supervisor":
        from cli_topsailai.agent_launch_background import _supervisor_entry

        # The acknowledgement target is either an inherited descriptor number
        # (independent-process supervisor) or a private control socket path
        # (terminal-container supervisor); only the supervisor decides which.
        _supervisor_entry(argv[1], argv[2])
        return
    if argv[:2] == ["workspace", "agent"]:
        from cli_topsailai.workspace_agent_cli import run_workspace_agent_cli
        sys.exit(run_workspace_agent_cli(argv[2:], startup_cwd=getattr(main, "startup_cwd", None)))

    if argv[:2] == ["workspace", "resume"]:
        from cli_topsailai.workspace_resume_cli import run_workspace_resume_cli

        sys.exit(run_workspace_resume_cli(
            argv[2:], startup_cwd=getattr(main, "startup_cwd", None),
        ))

    if argv[:2] == ["workspace", "driver"]:
        from cli_topsailai.workspace_driver_cli import run_workspace_driver_cli

        sys.exit(run_workspace_driver_cli(argv[2:]))

    if argv[:2] == ["workspace", "clean"]:
        from cli_topsailai.workspace_clean_cli import run_workspace_clean_cli

        sys.exit(run_workspace_clean_cli(argv[2:]))

    if argv[:2] == ["workspace", "reclaim"]:
        from cli_topsailai.workspace_reclaim_cli import run_workspace_reclaim_cli

        sys.exit(run_workspace_reclaim_cli(argv[2:]))
    if argv[:2] == ["workspace", "delete-task-records"]:
        from cli_topsailai.workspace_delete_task_records_cli import (
            run_workspace_delete_task_records_cli,
        )

        sys.exit(run_workspace_delete_task_records_cli(argv[2:]))

    _TOP_LEVEL_COMMANDS = {"workspace", "docs", "project", "models", "runtime", "session", "token-usage"}
    _TOP_LEVEL_OPTIONS = {
        "-h", "--help", "--version", "-v", "-w", "--workspace",
        "--list-docs", "--read-doc", "-t", "--tui", "--runtime-tui",
        "-n", "--tail-lines", "-m", "--agent-mode",
    }

    # Detect an unknown top-level subcommand before argparse tries to parse
    # it. argparse exits on invalid subcommand choices, and the broad
    # ``except SystemExit`` below would swallow that and start the interactive
    # session instead of reporting the error.
    first_positional: Optional[str] = None
    skip_next = False
    positional_skip = positional_skip_options()
    for i, arg in enumerate(argv):
        if skip_next:
            skip_next = False
            continue
        if arg.startswith("-"):
            if arg in positional_skip:
                skip_next = True
            continue
        first_positional = arg
        break

    if (
        first_positional is not None
        and first_positional not in _TOP_LEVEL_COMMANDS
        and not first_positional.startswith("-")
    ):
        print(
            f"{Colors.RED}[ERROR] invalid subcommand: {first_positional}{Colors.RESET}",
            file=sys.stderr,
        )
        # Build a minimal parser just to print help. We cannot reuse the full
        # parser here because calling print_help() on it would require all
        # subparser setup to be duplicated or complete before this check.
        help_parser = argparse.ArgumentParser(
            prog="topsailai.py",
            description="TopsailAI interactive CLI",
            add_help=False,
        )
        help_parser.add_argument(
            "-h", "--help",
            action="store_true",
            dest="help",
            help="show this help message and exit",
        )
        help_parser.add_argument(
            "-v", "--version",
            action="store_true",
            dest="version",
            help="show program's version number and exit",
        )
        interactive_group = help_parser.add_argument_group(
            title="interactive mode options",
            description="these options only apply when no subcommand is given",
        )
        interactive_group.add_argument(
            "-t", "--tui", "--runtime-tui",
            action="store_true",
            dest="runtime_tui",
            help="use the two-pane curses UI when watching a log",
        )
        interactive_group.add_argument(
            "-n", "--tail-lines",
            type=int,
            default=300,
            dest="tail_lines",
            metavar="N",
            help="number of recent log lines to echo on startup in runtime mode (default: 300)",
        )
        interactive_group.add_argument(
            "-m", "--agent-mode",
            type=str,
            choices=["raw", "dtach", "tmux", "auto"],
            default="auto",
            const="auto",
            nargs="?",
            dest="agent_mode",
            metavar="MODE",
            help="agent launch mode: raw, dtach, tmux, or auto (default: auto; auto prefers tmux, then dtach, then raw)",
        )
        subparsers = help_parser.add_subparsers(dest="subcommand", help="non-interactive commands")
        workspace_help_parser = subparsers.add_parser(
            "workspace",
            help="display the workspace task list and exit",
            add_help=False,
        )
        workspace_help_subparsers = workspace_help_parser.add_subparsers(dest="workspace_command")
        workspace_help_subparsers.add_parser(
            "list", help="display the workspace task list and exit", add_help=False,
        )
        docs_parser = subparsers.add_parser(
            "docs",
            help="documentation commands",
            add_help=False,
        )
        docs_subparsers = docs_parser.add_subparsers(dest="docs_command")
        docs_subparsers.add_parser(
            "list",
            help="list documentation files and exit",
            add_help=False,
        )
        docs_subparsers.add_parser(
            "read",
            help="read a documentation file by folder/name.md or name and exit",
            add_help=False,
        )
        project_parser = subparsers.add_parser(
            "project",
            help="manage the project list",
            add_help=False,
        )
        project_subparsers = project_parser.add_subparsers(dest="project_subcommand")
        project_subparsers.add_parser(
            "list",
            help="list managed projects",
            add_help=False,
        )
        list_sessions_parser = project_subparsers.add_parser(
            "list_sessions",
            aliases=list(PROJECT_LIST_SESSIONS_ALIASES),
            help="list recent project sessions",
            add_help=False,
        )
        list_sessions_parser.add_argument(
            "--json", action="store_true", help="output the session list as JSON"
        )
        project_subparsers.add_parser(
            "add",
            help="add a project to the managed list",
            add_help=False,
        )
        project_subparsers.add_parser(
            "del",
            help="remove a project from the managed list",
            add_help=False,
        )
        project_subparsers.add_parser(
            "launch",
            help="launch an agent in a project folder",
            add_help=False,
        )
        project_subparsers.add_parser(
            "resume",
            help="resume an idle project session",
            add_help=False,
        )
        subparsers.add_parser(
            "models",
            help="manage the model registry",
            add_help=False,
        )
        subparsers.add_parser("runtime", help="send, inject, control or read recent session logs", add_help=False)
        subparsers.add_parser("session", help="inspect or update one session without entering session scope", add_help=False)
        subparsers.add_parser("token-usage", help="report total token usage grouped by LLM model", add_help=False)
        help_parser.print_help()
        sys.exit(1)

    parser = _get_parser()

    # Be tolerant of unknown arguments so tests that invoke main() with
    # arbitrary fake argv do not crash. Only help/version trigger an exit.
    # Normalize bare --agent-mode so it does not consume a following
    # subcommand or positional argument as its value.
    argv = _preprocess_agent_mode(argv)

    try:
        args, remainder = parser.parse_known_args(argv)
    except SystemExit as exc:
        # Let --help exits propagate so subcommand help is shown. Re-raise
        # argparse errors (e.g. invalid choices, missing required arguments)
        # so malformed CLI usage exits with the proper code instead of
        # falling back to interactive mode.
        if exc.code == 0:
            raise
        raise
    # Resolve auto-detection now that argparse has validated the choice.
    if args.agent_mode == "auto":
        args.agent_mode = _detect_agent_mode()

    if args.help:
        parser.print_help()
        sys.exit(0)
    if args.version:
        # The raw-argv scan above already answered every version request, so
        # this branch is unreachable in practice. It stays as a fallback for a
        # caller that builds a namespace directly, and it emits the same
        # document so the two paths cannot diverge.
        emit_version("topsailai.py", as_json=parse_version_request(argv)[1])

    # Backward-compatible deprecated options.
    if args.workspace:
        _warn_deprecated("--workspace", "topsailai workspace")
        sys.exit(_handle_workspace_subcommand(args))
    if args.list_docs:
        _warn_deprecated("--list-docs", "topsailai docs list")
        sys.exit(_handle_docs_list_subcommand(args))
    if args.read_doc:
        _warn_deprecated("--read-doc", "topsailai docs read <name>")
        sys.exit(_handle_docs_read_subcommand(args))
    # A global --json request must never fall through to a human table. Every
    # command that can consume the flag has already received it through the
    # re-injected argument list, so anything still unmatched here has no
    # structured form and is refused with a JSON error document.
    _enforce_global_json_request(args, remainder, global_json_requested, argv)

    # Fail-safe: any subcommand (valid or invalid) must be handled and must
    # never fall through to the interactive loop. Interactive mode is only
    # entered when no subcommand and no non-interactive flags are present.
    if args.subcommand is not None:
        if getattr(args, "func", None):
            sys.exit(args.func(args))
        # Subcommand provided but no handler selected (e.g. ``docs`` or
        # ``project`` without a nested subcommand): print the relevant help.
        if args.subcommand == "docs":
            _subparser(parser, "docs").print_help()
        elif args.subcommand == "project":
            _subparser(parser, "project").print_help()
        elif args.subcommand == "workspace":
            _subparser(parser, "workspace").print_help()
        else:
            parser.print_help()
        sys.exit(1)

    # No recognized subcommand and no non-interactive flags: start the
    # interactive session.
    # Heavy imports are deferred until after --help / --version are handled.
    from cli_topsailai.cleaning import clean_by_numbers, clean_expired_files
    from cli_topsailai.completer import setup_tab_completion
    from cli_topsailai.formatting import print_header, print_table
    from cli_topsailai.help_text import print_help, print_instruction_help, print_scopes
    from cli_topsailai.history import HistoryManager, load_readline_history
    from cli_topsailai.log_files import discover_workspace_log_files as discover_log_files
    from cli_topsailai.paths import get_topsailai_home
    from cli_topsailai.process import cleanup_children
    from cli_topsailai.project_scope import (
        build_managed_project_list,
        build_project_list,
        launch_agent_in_folder,
        load_project_workspace_lookup,
        print_managed_project_table,
        print_project_table,
        resolve_agent_folder,
        resume_session_result,
    )
    from cli_topsailai.session_info import (
        enrich_files_with_session_names,
        enrich_running_unnamed_sessions,
    )
    from cli_topsailai.streaming import handle_send_command, stream_file
    from cli_topsailai.yaml_commands import load_yaml_commands

    setup_signal_handlers()

    # Load YAML commands
    state.yaml_commands = load_yaml_commands()

    topsailai_home = get_topsailai_home()
    driver_authority = _driver_authority(os.environ)
    task_dir = os.path.join(topsailai_home, "workspace", "task")

    # Initialize command history
    history_path = os.path.join(topsailai_home, ".topsailai_cli.history.jsonl")
    state.history_manager = HistoryManager(history_path)
    state.history_manager.load_all()
    load_readline_history(
        state.history_manager, state.current_scope, state.current_session_id
    )
    setup_tab_completion()

    print_header("TopsailAI Task Watcher")
    print(f"{Colors.DIM}HOST: {socket.gethostname()}{Colors.RESET}")
    print(f"{Colors.DIM}PWD:  {os.getcwd()}{Colors.RESET}")
    print(f"{Colors.DIM}HOME: {topsailai_home}{Colors.RESET}")
    print(f"{Colors.DIM}DIR:  {task_dir}{Colors.RESET}")

    def _print_refresh_item(file_info: dict) -> None:
        """Print a single file as it is discovered during refresh."""
        session = file_info.get("session_id") or "-"
        filename = file_info.get("filename", "")
        print(
            f"{Colors.DIM}  Found {Colors.RESET}{session}"
            f"{Colors.DIM} {filename}{Colors.RESET}"
        )
        sys.stdout.flush()

    print(f"{Colors.DIM}Refreshing list...{Colors.RESET}")
    sys.stdout.flush()
    log_files = discover_log_files(
        task_dir,
        on_item=_print_refresh_item,
        include_completed=state.workspace_show_completed,
    )
    enrich_files_with_session_names(log_files)
    enrich_running_unnamed_sessions(log_files)
    _enrich_driver_rows(log_files, topsailai_home, driver_authority)
    driver_children = []
    project_entries: List[Dict[str, Any]] = []
    managed_project_entries: List[Dict[str, Any]] = []
    doc_entries: List[Dict[str, Any]] = []

    def _refresh_workspace(announce: bool = True) -> None:
        """Re-scan the task directory and print the workspace task list.

        ``announce`` controls the per-file "Found ..." progress lines and the
        "Refreshing list..." banner. The watch command turns it off because it
        prints its own hint line every cycle, and one progress line per file
        every few seconds would bury the table it is meant to refresh.
        """
        nonlocal log_files
        state.workspace_showing_managed_projects = False
        if announce:
            print(f"{Colors.DIM}Refreshing list...{Colors.RESET}")
            sys.stdout.flush()
        log_files = discover_log_files(
            task_dir,
            on_item=_print_refresh_item if announce else None,
            include_completed=state.workspace_show_completed,
        )
        enrich_files_with_session_names(log_files)
        enrich_running_unnamed_sessions(log_files)
        _enrich_driver_rows(log_files, topsailai_home, driver_authority)
        from cli_topsailai.workspace_llm_stats import collect_workspace_agent_stats

        agent_stats = collect_workspace_agent_stats(log_files, task_dir)
        runtime_by_filename = _collect_workspace_runtime_for_table(log_files, task_dir)
        print_table(log_files, agent_stats_by_filename=agent_stats,
                    runtime_by_filename=runtime_by_filename)

    def _refresh_managed_projects() -> None:
        nonlocal managed_project_entries
        managed_project_entries = build_managed_project_list()
        print_managed_project_table(managed_project_entries)

    def _refresh_project() -> None:
        nonlocal project_entries
        project_entries = build_project_list(
            limit=state.project_scope_limit,
        )
        if project_entries:
            print_project_table(project_entries)
        else:
            print(
                f"\n{Colors.YELLOW}[WARN] No sessions with project_workspace found.{Colors.RESET}"
            )

    def _refresh_project_scope() -> None:
        """Refresh whichever project-scope view is currently active."""
        if _project_scope_mode == "managed":
            _refresh_managed_projects()
        else:
            _refresh_project()

    def _handle_add_managed_project(args_str: str) -> None:
        """Parse arguments and add a managed project, prompting when needed."""
        global _project_scope_mode
        parts = args_str.strip().split(None, 1)
        if not parts:
            raw_path = input("Project path: ").strip()
        else:
            raw_path = parts[0].strip()
        if not raw_path:
            print(f"{Colors.RED}[ERROR] Project path is required.{Colors.RESET}")
            return
        name = parts[1].strip() if len(parts) > 1 else None
        if not name:
            name = input("Project name (optional): ").strip() or None
        if add_project(raw_path, name=name):
            print(f"{Colors.GREEN}[INFO] Project added.{Colors.RESET}")
            _project_scope_mode = "managed"
            _refresh_managed_projects()
        else:
            print(f"{Colors.RED}[ERROR] Failed to add project.{Colors.RESET}")

    def _handle_delete_managed_project(args_str: str) -> None:
        """Delete a managed project by its displayed row number."""
        global _project_scope_mode
        args_str = args_str.strip()
        if not args_str:
            print(
                f"{Colors.RED}[ERROR] Missing project number. Usage: p del <number>{Colors.RESET}"
            )
            return
        try:
            index = int(args_str)
        except ValueError:
            print(
                f"{Colors.RED}[ERROR] Invalid project number: '{args_str}'.{Colors.RESET}"
            )
            return
        if delete_project_by_index(index):
            print(f"{Colors.GREEN}[INFO] Project deleted.{Colors.RESET}")
            _project_scope_mode = "managed"
            _refresh_managed_projects()
        else:
            print(f"{Colors.RED}[ERROR] Failed to delete project.{Colors.RESET}")

    def _refresh_doc() -> None:
        nonlocal doc_entries
        doc_entries = build_doc_list()
        print_doc_table(doc_entries)

    if state.current_scope == "project":
        _project_scope_mode = "sessions"
        _refresh_project()
    elif state.current_scope == "doc":
        _refresh_doc()
    else:
        if log_files:
            from cli_topsailai.workspace_llm_stats import collect_workspace_agent_stats

            agent_stats = collect_workspace_agent_stats(log_files, task_dir)
            runtime_by_filename = _collect_workspace_runtime_for_table(log_files, task_dir)
            print_table(log_files, agent_stats_by_filename=agent_stats,
                        runtime_by_filename=runtime_by_filename)
        else:
            print(f"\n{Colors.YELLOW}[WARN] No .stdout log files found in:{Colors.RESET}")
            print(f"  {task_dir}")
    try:
        while state.running:
            _reap_driver_children(driver_children)
            if state.current_scope == "project":
                active_items = (
                    managed_project_entries
                    if _project_scope_mode == "managed"
                    else project_entries
                )
            elif state.current_scope == "doc":
                active_items = doc_entries
            else:
                active_items = log_files
            previous_scope = state.current_scope
            action, value = prompt_selection(active_items, task_dir)

            if action == "yaml_handled":
                if state.current_scope != previous_scope:
                    if state.current_scope == "project":
                        _project_scope_mode = "sessions"
                        _refresh_project()
                    elif state.current_scope == "doc":
                        _refresh_doc()
                    elif state.current_scope == "workspace":
                        _refresh_workspace()
                continue

            if action == "quit":
                break

            if action == "refresh":
                if state.current_scope == "workspace":
                    # "r all" opts in to completed rows; plain r/refresh resets.
                    state.workspace_show_completed = value == "all"
                if state.current_scope == "project":
                    _refresh_project_scope()
                elif state.current_scope == "doc":
                    _refresh_doc()
                else:
                    _refresh_workspace()
                continue

            if action == "watch_list":
                # The recognizer already rejected every scope that does not
                # accept /watch, so this branch only runs in the ordinary
                # workspace task list. The loop refreshes quietly because it
                # prints its own hint line on every cycle.
                _watch_workspace_list(lambda: _refresh_workspace(announce=False))
                continue

            if action == "kill":
                from cli_topsailai.workspace_kill import kill_workspace_row

                if state.current_scope != "workspace" or state.workspace_showing_managed_projects:
                    print("[ERROR] /kill is only available in the ordinary workspace task list.")
                    continue
                if kill_workspace_row(log_files, value, read_input=_read_input_with_prompt):
                    _refresh_workspace()
                continue

            if action == "meta":
                from cli_topsailai.session_meta import print_workspace_meta

                print_workspace_meta(topsailai_home, log_files[value])
                continue

            if action in ("driver_start", "driver_status", "driver_stop", "driver_log", "driver_meta"):
                if state.current_scope != "workspace" or state.workspace_showing_managed_projects:
                    print("[ERROR] /driver is only available in the ordinary workspace task list.")
                    continue
                child = _handle_driver_action(
                    action, value, log_files, topsailai_home, driver_authority,
                    dict(os.environ),
                    lambda: discover_log_files(
                        task_dir,
                        include_completed=state.workspace_show_completed,
                    ))
                if child is not None:
                    driver_children.append(child)
                _reap_driver_children(driver_children)
                if action not in ("driver_log", "driver_meta"):
                    _refresh_workspace()
                continue

            if action == "help":
                print_help(state.yaml_commands, state.current_scope, keyword=value)
                continue

            if action == "scopes":
                print_scopes()
                continue

            if action == "help_cmd":
                print_instruction_help(value)
                continue

            if action == "models":
                project_workspace = None
                if state.current_scope == "project":
                    project_workspace = _prompt_project_workspace(active_items)
                    if project_workspace is None:
                        continue
                _handle_models_action(value, project_workspace=project_workspace)
                continue

            if action == "clean":
                if state.current_scope == "project":
                    print(
                        f"\n{Colors.YELLOW}[INFO] /clean is not available in project scope.{Colors.RESET}"
                    )
                else:
                    clean_expired_files(task_dir, log_files)
                    print(f"\n{Colors.DIM}Refreshing file list...{Colors.RESET}")
                    _refresh_workspace()
                continue

            if action == "clean_numbers":
                if state.current_scope == "project":
                    print(
                        f"\n{Colors.YELLOW}[INFO] /clean is not available in project scope.{Colors.RESET}"
                    )
                else:
                    clean_by_numbers(task_dir, log_files, value)
                    print(f"\n{Colors.DIM}Refreshing file list...{Colors.RESET}")
                    _refresh_workspace()
                continue

            if action == "send":
                if state.current_scope == "workspace":
                    print("[ERROR] /send is not available in workspace scope. Select a log to enter runtime scope first.")
                    continue
                # /send operates on discovered log files. In project scope refresh
                # workspace files first so numeric targets resolve correctly.
                if state.current_scope == "project":
                    _refresh_workspace()
                handle_send_command(value, task_dir, log_files)
                continue

            if action == "agent":
                if state.current_scope == "project":
                    active_entries = (
                        managed_project_entries
                        if _project_scope_mode == "managed"
                        else project_entries
                    )
                else:
                    active_entries = log_files
                folder = resolve_agent_folder(value, active_entries)
                if folder is None:
                    print(
                        f"\n{Colors.RED}[ERROR] Invalid number or folder: '{value}'. "
                        f"Use /agent {{number}} or /agent {{folder}}.{Colors.RESET}"
                    )
                    continue
                launch_agent_in_folder(folder, agent_mode=args.agent_mode)
                continue

            if action == "agent_managed_project":
                folder = resolve_agent_folder(value, managed_project_entries)
                if folder is None:
                    print(
                        f"\n{Colors.RED}[ERROR] Invalid number: '{value}'. "
                        f"Use p agent <number> with a row from the managed project list.{Colors.RESET}"
                    )
                    continue
                launch_agent_in_folder(folder, agent_mode=args.agent_mode)
                continue

            if action == "start":
                _handle_start_command(value, agent_mode=args.agent_mode)
                continue

            if action == "resume":
                from cli_topsailai.legacy_resume_cli import parse_text

                parsed = parse_text(value, target_name="session_id")
                if parsed is None:
                    continue
                if state.current_scope == "project":
                    resume_session_result(
                        parsed.session_id,
                        agent_mode=args.agent_mode,
                        driver=parsed.driver,
                        emit_status=False,
                        clear_opening_context=True,
                    )
                elif state.current_scope == "workspace":
                    _resume_from_workspace_log(
                        parsed.session_id,
                        log_files,
                        agent_mode=args.agent_mode,
                        driver=parsed.driver,
                    )
                else:
                    print(
                        f"\n{Colors.RED}[ERROR] /resume is only available in workspace or project scope.{Colors.RESET}"
                    )
                continue

            if action == "session":
                if state.current_scope == "project" and _project_scope_mode == "managed":
                    print(
                        f"\n{Colors.YELLOW}[INFO] /session is not available for managed projects. "
                        f"Use /agent {{number}} to launch an agent.{Colors.RESET}"
                    )
                    continue
                active_entries = (
                    project_entries
                    if state.current_scope == "project"
                    else log_files
                )
                selected_file = active_entries[value]
                _show_selected_session_history(selected_file, task_dir)
                continue

            if action == "session_id":
                _show_literal_session_history(value, task_dir)
                continue

            if action == "enter_session":
                state.current_scope = "session"
                state.current_session_id = value
                print(
                    f"\n{Colors.GREEN}[INFO] Entered session scope: {value}{Colors.RESET}"
                )
                continue

            if action == "enter_doc":
                state.current_scope = "doc"
                state.current_doc_filename = None
                print(
                    f"\n{Colors.GREEN}[INFO] Entered doc scope. Docs under {get_docs_dir()}{Colors.RESET}"
                )
                _refresh_doc()
                continue

            if action == "read_doc":
                selected_doc = doc_entries[value]
                rel_path = selected_doc["rel_path"]
                state.current_doc_filename = rel_path
                result = resolve_doc(rel_path)
                if result["status"] == "ok":
                    print(f"\n{Colors.CYAN}{'=' * 80}{Colors.RESET}")
                    print(f"{Colors.BOLD}{Colors.CYAN}  {result['rel_path']}{Colors.RESET}")
                    print(f"{Colors.CYAN}{'=' * 80}{Colors.RESET}")
                    print(result["content"])
                elif result["status"] == "conflict":
                    print(
                        f"\n{Colors.YELLOW}[WARN] '{rel_path}' matches multiple docs. "
                        f"Please use the exact folder/document.md format:{Colors.RESET}"
                    )
                    for option in result["options"]:
                        print(f"  - {option}")
                else:
                    print(
                        f"\n{Colors.RED}[ERROR] Doc not found: {rel_path}{Colors.RESET}"
                    )
                continue

            if action == "leave_scope":
                if state.current_scope == "doc":
                    state.current_scope = "workspace"
                    state.current_doc_filename = None
                    print(
                        f"\n{Colors.GREEN}[INFO] Returned to workspace scope.{Colors.RESET}"
                    )
                    _refresh_workspace()
                continue

            if action == "watch":
                if state.current_scope == "workspace" and state.workspace_showing_managed_projects:
                    print(
                        f"\n{Colors.YELLOW}[INFO] In projects list; press 'r' "
                        f"to return to the workspace task list.{Colors.RESET}"
                    )
                    continue
                if state.current_scope == "project" and _project_scope_mode == "managed":
                    print(
                        f"\n{Colors.YELLOW}[INFO] Watching a log file is not available for managed projects. "
                        f"Use /agent {{number}} to launch an agent.{Colors.RESET}"
                    )
                    continue
                active_entries = (
                    project_entries
                    if state.current_scope == "project"
                    else log_files
                )
                selected_file = active_entries[value]
                session_id = selected_file.get("session_id")
                stdout_path = selected_file.get("path")
                file_pid = selected_file.get("pid")
                session_pid = selected_file.get("session_pid")
                if session_id == "(temp)":
                    session_id = "topsailai"
                stream_file(
                    selected_file["path"],
                    task_dir=task_dir,
                    log_files=log_files,
                    default_session_id=session_id,
                    default_stdout_path=stdout_path,
                    default_pid=file_pid,
                    runtime_raw=not args.runtime_tui,
                    tail_lines=args.tail_lines,
                    default_session_pid=session_pid,
                )
                if state.current_scope == "project":
                    _refresh_project_scope()
                else:
                    _refresh_workspace()
                continue

            if action == "show_managed_projects":
                _project_scope_mode = "managed"
                if state.current_scope == "workspace":
                    state.workspace_showing_managed_projects = True
                _refresh_managed_projects()
                continue

            if action == "show_recent_projects":
                _project_scope_mode = "sessions"
                _refresh_project()
                continue

            if action == "add_managed_project":
                _handle_add_managed_project(value)
                continue

            if action == "delete_managed_project":
                _handle_delete_managed_project(value)
                continue
    except KeyboardInterrupt:
        print(f"\n{Colors.YELLOW}[INFO] Interrupted by user.{Colors.RESET}")
    finally:
        _reap_driver_children(driver_children)
        cleanup_children()

    print(f"\n{Colors.CYAN}Goodbye!{Colors.RESET}\n")


def _build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser.

    The parser is the single declaration of every option spelling. The raw-argv
    scans derive their option sets from it instead of restating the spellings in
    a second list, so an option added here is covered by the scans without a
    second edit. Building it is side-effect free apart from caching the models
    subparser, so it is safe to call before any configuration work.
    """
    parser = argparse.ArgumentParser(
        prog="topsailai.py",
        description="TopsailAI interactive CLI",
        add_help=False,
    )
    parser.add_argument(
        "-h", "--help",
        action="store_true",
        dest="help",
        help="show this help message and exit",
    )
    parser.add_argument(
        "-v", "--version",
        action="store_true",
        dest="version",
        help="show program's version number and exit",
    )
    # Interactive-only options. They are shown in the top-level help but only
    # affect the default interactive mode (no subcommand).
    interactive_group = parser.add_argument_group(
        title="interactive mode options",
        description="these options only apply when no subcommand is given",
    )
    interactive_group.add_argument(
        "-t", "--tui", "--runtime-tui",
        action="store_true",
        dest="runtime_tui",
        help="use the two-pane curses UI when watching a log",
    )
    interactive_group.add_argument(
        "-n", "--tail-lines",
        type=int,
        default=300,
        dest="tail_lines",
        metavar="N",
        help="number of recent log lines to echo on startup in runtime mode (default: 300)",
    )
    interactive_group.add_argument(
        "-m", "--agent-mode",
        type=str,
        choices=["raw", "dtach", "tmux", "auto"],
        default="auto",
        const="auto",
        nargs="?",
        dest="agent_mode",
        metavar="MODE",
        help="agent launch mode: raw, dtach, tmux, or auto (default: auto; auto prefers tmux, then dtach, then raw)",
    )

    subparsers = parser.add_subparsers(dest="subcommand", help="non-interactive commands")

    subparsers.add_parser("runtime", help="send, inject, control or read recent session logs", add_help=False)
    subparsers.add_parser("session", help="inspect or update one session without entering session scope", add_help=False)
    subparsers.add_parser("token-usage", help="report total token usage grouped by LLM model", add_help=False)

    # Deprecated non-interactive options. They are kept for backward
    # compatibility and route to the new subcommand behavior with a warning.
    parser.add_argument(
        "-w", "--workspace",
        action="store_true",
        dest="workspace",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--list-docs",
        action="store_true",
        dest="list_docs",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--read-doc",
        type=str,
        default=None,
        dest="read_doc",
        metavar="NAME",
        help=argparse.SUPPRESS,
    )

    workspace_parser = subparsers.add_parser(
        "workspace",
        help="display the workspace task list and exit",
    )
    workspace_parser.add_argument(
        "-f", "--format",
        choices=["json"],
        default=None,
        dest="format",
        help="output format (supported: json)",
    )
    workspace_parser.add_argument(
        "-a", "--all",
        action="store_true",
        dest="all",
        help="include rows whose session metadata records status=completed",
    )
    workspace_parser.set_defaults(func=_handle_workspace_subcommand)
    workspace_subparsers = workspace_parser.add_subparsers(dest="workspace_command")
    workspace_list_parser = workspace_subparsers.add_parser(
        "list", help="display the workspace task list and exit",
    )
    workspace_list_parser.add_argument(
        "--json", action="store_true", help="output the list as JSON, overriding the workspace format",
    )
    workspace_list_parser.add_argument(
        "--no-color",
        action="store_true",
        dest="no_color",
        help="disable ANSI colors in table output",
    )
    workspace_list_parser.add_argument(
        "-s", "--session",
        default=None,
        dest="session",
        metavar="ID1,ID2",
        help="only show the listed comma-separated session IDs",
    )
    workspace_list_parser.add_argument(
        "--local",
        action="store_true",
        dest="local",
        help="only show rows produced on this host",
    )
    workspace_list_parser.add_argument(
        "--include-runtime",
        action="store_true",
        dest="include_runtime",
        help=(
            "collect each row's runtime data through its control channel and "
            "add it to the JSON document; implies JSON output"
        ),
    )
    workspace_list_parser.add_argument(
        "--include-session-status",
        action="store_true",
        dest="include_session_status",
        help=(
            "collect each row's lock-based session state and add it as "
            "session_status; 'processing' means a task currently holds the "
            "session lock and 'idle' means the session is free. This is not the "
            "row's status field, which reports the agent process as input, "
            "running or idle. One session is queried once however many rows it "
            "has; implies JSON output"
        ),
    )
    workspace_list_parser.set_defaults(func=_handle_workspace_subcommand)
    workspace_subparsers.add_parser(
        "agent", help="launch an agent in a folder (default: current directory)",
        add_help=False,
    ).add_argument("agent_args", nargs=argparse.REMAINDER)
    workspace_kill_parser = workspace_subparsers.add_parser(
        "kill", help="send SIGTERM to one exact session", add_help=False,
    )
    workspace_kill_parser.add_argument(
        "-h", "--help", action="store_true", dest="kill_help",
    )
    workspace_kill_parser.add_argument("kill_args", nargs=argparse.REMAINDER)
    workspace_kill_parser.set_defaults(func=_handle_workspace_subcommand)
    workspace_clean_parser = workspace_subparsers.add_parser(
        "clean", help="list or delete expired session files", add_help=False,
    )
    workspace_clean_parser.add_argument(
        "-h", "--help", action="store_true", dest="clean_help",
    )
    workspace_clean_parser.add_argument("clean_args", nargs=argparse.REMAINDER)
    workspace_clean_parser.set_defaults(func=_handle_workspace_subcommand)
    workspace_reclaim_parser = workspace_subparsers.add_parser(
        "reclaim",
        help="report which session owner records are reclaimable and why others are blocked",
        add_help=False,
    )
    workspace_reclaim_parser.add_argument(
        "-h", "--help", action="store_true", dest="reclaim_help",
    )
    workspace_reclaim_parser.add_argument(
        "reclaim_args", nargs=argparse.REMAINDER,
    )
    workspace_reclaim_parser.set_defaults(func=_handle_workspace_subcommand)
    workspace_delete_task_records_parser = workspace_subparsers.add_parser(
        "delete-task-records",
        help="delete expired task records and driver pidfiles",
        add_help=False,
    )
    workspace_delete_task_records_parser.add_argument(
        "-h", "--help", action="store_true", dest="delete_task_records_help",
    )
    workspace_delete_task_records_parser.add_argument(
        "delete_task_records_args", nargs=argparse.REMAINDER,
    )
    workspace_delete_task_records_parser.set_defaults(func=_handle_workspace_subcommand)
    workspace_resume_parser = workspace_subparsers.add_parser(
        "resume", help="resume an exact persisted session", allow_abbrev=False,
    )
    workspace_resume_parser.add_argument("-s", "--session", dest="session_id", required=True)
    workspace_resume_parser.add_argument(
        "-m", "--agent-mode", choices=("raw", "dtach", "tmux"), default=None,
    )
    workspace_resume_parser.add_argument("-b", "--background", action="store_true")
    workspace_resume_parser.add_argument(
        "-d", "--driver",
        choices=("topsailai_agent_chats", "topsailai_agent_plan_tasks", "ai-team-flow-dev"),
        default=None, action=_UniqueResumeDriver,
    )

    docs_parser = subparsers.add_parser(
        "docs",
        help="documentation commands",
    )
    docs_subparsers = docs_parser.add_subparsers(dest="docs_command")
    docs_list_parser = docs_subparsers.add_parser(
        "list",
        help="list documentation files and exit",
    )
    docs_list_parser.add_argument("--json", dest="json_output", action="store_true",
                                  help="emit one structured JSON result")
    docs_list_parser.set_defaults(func=_handle_docs_list_subcommand)
    docs_read_parser = docs_subparsers.add_parser(
        "read",
        help="read a documentation file by folder/name.md or name and exit",
    )
    docs_read_parser.add_argument("name", help="documentation file name")
    docs_read_parser.add_argument("--json", dest="json_output", action="store_true",
                                  help="emit one structured JSON result")
    docs_read_parser.set_defaults(func=_handle_docs_read_subcommand)

    project_parser = subparsers.add_parser(
        "project",
        help="manage the project list",
    )
    project_subparsers = project_parser.add_subparsers(dest="project_subcommand")
    project_list_parser = project_subparsers.add_parser(
        "list",
        help="list managed projects",
    )
    project_list_parser.add_argument(
        "--json", action="store_true", dest="json_output",
        help="output the managed project list as JSON",
    )
    project_list_parser.set_defaults(func=_handle_project_subcommand)
    project_sessions_parser = project_subparsers.add_parser(
        "list_sessions",
        aliases=list(PROJECT_LIST_SESSIONS_ALIASES),
        help="list recent project sessions",
    )
    project_sessions_parser.add_argument(
        "--json", action="store_true", dest="json_output",
        help="output the session list as JSON",
    )
    project_sessions_parser.set_defaults(func=_handle_project_subcommand)
    project_add_parser = project_subparsers.add_parser(
        "add",
        help="add a project to the managed list",
    )
    project_add_parser.add_argument("project_path", help="project path")
    project_add_parser.add_argument(
        "project_name",
        nargs="?",
        default=None,
        help="optional project name",
    )
    project_add_parser.set_defaults(func=_handle_project_subcommand)
    project_del_parser = project_subparsers.add_parser(
        "del",
        help="remove a project from the managed list",
    )
    project_del_parser.add_argument("project_path", help="project path")
    project_del_parser.set_defaults(func=_handle_project_subcommand)
    project_launch_parser = project_subparsers.add_parser(
        "launch",
        help="launch an agent in a project folder",
    )
    project_launch_parser.add_argument("project_path", help="project folder")
    project_launch_parser.set_defaults(func=_handle_project_subcommand)
    project_resume_parser = project_subparsers.add_parser(
        "resume",
        help="resume an idle project session",
        allow_abbrev=False,
    )
    project_resume_parser.add_argument("session_id", help="session ID")
    from cli_topsailai.legacy_resume_cli import add_driver_argument
    add_driver_argument(project_resume_parser)
    project_resume_parser.set_defaults(func=_handle_project_subcommand)
    models_parser = subparsers.add_parser(
        "models",
        help="manage the model registry",
    )
    models_subparsers = models_parser.add_subparsers(dest="models_command")
    _register_models_subcommands(models_subparsers, models_parser)
    global _MODELS_PARSER
    _MODELS_PARSER = models_parser
    models_parser.set_defaults(func=_handle_models_subcommand)
    return parser


def _get_parser() -> argparse.ArgumentParser:
    """Build and return a fresh CLI parser.

    The parser is deliberately not cached. ``_build_parser`` binds handlers
    with ``set_defaults(func=...)``, so a cached parser would keep the handler
    that existed when it was built and ignore a later rebinding of the module
    attribute. Building per call keeps the parser consistent with the current
    module state, which is what tests and plugin reloads rely on.
    """
    return _build_parser()


def _subparser(
    parser: argparse.ArgumentParser, name: str
) -> argparse.ArgumentParser:
    """Return the named subparser, so a caller never holds a stale local.

    The subparsers are created inside ``_build_parser``; a caller that kept its
    own reference would break the moment the parser is rebuilt or cached.
    """
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices[name]
    raise KeyError(f"no subparser named {name!r}")

def _iter_parser_actions(
    parser: argparse.ArgumentParser,
) -> Iterator[argparse.Action]:
    """Yield every action declared on the parser and on its subparsers."""
    seen = set()
    stack = [parser]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        for action in current._actions:
            yield action
            if isinstance(action, argparse._SubParsersAction):
                stack.extend(action.choices.values())


def _consumes_one_value(action: argparse.Action) -> bool:
    """Return True when the action takes exactly one following token as a value.

    ``nargs=None`` and ``nargs=1`` both mean exactly one value. ``nargs="?"`` is
    excluded on purpose: argparse never consumes an option-looking token as an
    optional value, so ``-m -v`` is a version request, not a value.
    """
    if not action.option_strings:
        return False
    if action.nargs is None:
        return True
    return action.nargs == 1


def value_consuming_options(
    parser: Optional[argparse.ArgumentParser] = None,
) -> Tuple[str, ...]:
    """Return every option spelling that always takes one following token.

    A ``-v`` in that position is another option's value, not a version request,
    so the version scan must skip it. The set is derived from the parser so a
    newly declared option is covered without a second edit.

    A spelling is included only when every declaration of it consumes exactly
    one value. ``-m/--agent-mode`` is declared ``nargs="?"`` at the top level
    and as a required value on ``workspace resume``; the raw-argv scan cannot
    tell which level applies, so an optional-value declaration anywhere makes
    the spelling ambiguous and it is excluded. That keeps ``-m -v`` a version
    request, which is what argparse does for the optional form.
    """
    if parser is None:
        parser = _get_parser()
    consumes: dict = {}
    for action in _iter_parser_actions(parser):
        if not action.option_strings:
            continue
        for name in action.option_strings:
            consumes[name] = consumes.get(name, True) and _consumes_one_value(action)
    return tuple(name for name, always in consumes.items() if always)


def positional_skip_options(
    parser: Optional[argparse.ArgumentParser] = None,
) -> Tuple[str, ...]:
    """Return the option spellings the positional scan must skip.

    This is the value-consuming set plus every ``nargs="?"`` option, because
    ``-m raw`` does consume a non-option token and ``raw`` must not be mistaken
    for a subcommand.
    """
    if parser is None:
        parser = _get_parser()
    names: List[str] = list(value_consuming_options(parser))
    for action in _iter_parser_actions(parser):
        if action.option_strings and action.nargs == "?":
            names.extend(action.option_strings)
    return tuple(dict.fromkeys(names))


if __name__ == "__main__":
    main(sys.argv[1:])
