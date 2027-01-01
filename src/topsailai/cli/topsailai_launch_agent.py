#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI Agent TopsailAI-Launcher Script

Parse .topsailai/settings.yaml in the current working directory. If the file
is missing, the launcher falls back to a built-in default configuration and
continues launching without creating a settings file.

When no --item is provided, the launcher inspects the context section and
auto-selects the item: a single item is used directly, multiple items prompt
for selection (with "default" as the default choice), and an empty context
enters an interactive setup guide.

Assemble environment variables based on --item argument, read configured
context files into TOPSAILAI_CONTEXT_USER_MESSAGE, and launch the subprocess
via os.system (default) or subprocess.run (with --subprocess).

AGENTS.md, LEARN.md, and MEMORY.md are injected into the default context
automatically when they exist in the workspace (or in TOPSAILAI_PROJECT_FOLDER),
unless the same file is already configured in settings.yaml.

Pass --no-base-context to ignore the shared base context sources configured
under context._ (and the legacy context._default) together with the automatic
workspace instruction files, so only the selected item's own sources are
injected. Base environment variables are still merged.

Pass --non-interactive to run the launcher itself without any prompt: a missing
settings file uses the built-in default configuration, an existing configuration
uses the "default" context item when present, and any remaining ambiguity falls
back to the base item "_" so an agent is always launched. The flag affects only
this CLI's own prompting; it does not change the launched agent's
TOPSAILAI_INTERACTIVE_MODE.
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
import atexit
import copy
import json
import dataclasses
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
# DONOT REMOVE THIS
import readline
from cli_topsailai.env_compat import get_env
from cli_topsailai.launch_memory_gate import check_launch_memory
from cli_topsailai.launch_parameters import LaunchParameterError, parse_env_overrides

PWD = os.getenv("TOPSAILAI_PWD")
if PWD:
    os.chdir(PWD)
# Global references to temporary startup-message files used for cleanup on exit.
_CONTEXT_MESSAGE_FILE = None
_TASK_MESSAGE_FILE = None
# Context delivery modes supported by the top-level context_delivery setting.
_CONTEXT_DELIVERY_STATIC = "static"
_CONTEXT_DELIVERY_DYNAMIC = "dynamic"
_CONTEXT_DELIVERY_MODES = (_CONTEXT_DELIVERY_STATIC, _CONTEXT_DELIVERY_DYNAMIC)
_DEFAULT_CONTEXT_DELIVERY_SCRIPT = "topsailai_launch_agent"
# Names treated as the shared base configuration. "_" is the preferred alias;
# "_default" is kept for backward compatibility.
BASE_ITEM_NAMES = ("_", "_default")
# Versioned, names-only provenance for manager-owned settings environment.
_MANAGER_SETTINGS_ENV_MANIFEST = "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST"
# Default age threshold (days) for cleaning stale files in the workspace .tmp/ directory.
# Files older than this many days are removed on launch; fresher files are kept.
# Configurable via TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS (default: 1 day).
_TMP_CLEANUP_DEFAULT_MAX_AGE_DAYS = 1.0


def _resolve_tmp_cleanup_max_age_days():
    """Resolve the .tmp/ cleanup age threshold (days) from the environment.

    Reads TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS at call time so values supplied
    at runtime (e.g. via self_environs) take effect. Falls back to the default
    of 1 day when the variable is unset, non-numeric, or not greater than zero.
    """
    raw = get_env("TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS") or ""
    if raw:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            print(
                f"[TopsailAI-Launcher] Warning: Invalid TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS "
                f"({raw!r}); using default {_TMP_CLEANUP_DEFAULT_MAX_AGE_DAYS}.",
                file=sys.stderr,
            )
            return _TMP_CLEANUP_DEFAULT_MAX_AGE_DAYS
        if value > 0:
            return value
        print(
            f"[TopsailAI-Launcher] Warning: TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS ({value}) "
            f"must be positive; using default {_TMP_CLEANUP_DEFAULT_MAX_AGE_DAYS}.",
            file=sys.stderr,
        )
    return _TMP_CLEANUP_DEFAULT_MAX_AGE_DAYS


def _tmp_top_level_kinds(tmp_dir):
    """Classify each depth-1 entry of .tmp/ as a file or a directory.

    The classification is captured before cleanup so a top-level directory that
    is removed during cleanup is still reported as a directory. A symlink is
    classified by its target type, which keeps directory symlinks in the
    directory group even though only the link itself is ever removed.
    """
    kinds = {}
    try:
        with os.scandir(tmp_dir) as entries:
            for entry in entries:
                try:
                    if entry.is_symlink():
                        is_dir = entry.is_dir()
                    else:
                        is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                kinds[entry.name] = "dir" if is_dir else "file"
    except OSError as exc:
        print(
            f"[TopsailAI-Launcher] Warning: Failed to inspect temporary directory '{tmp_dir}': {exc}",
            file=sys.stderr,
        )
    return kinds


def _tmp_top_level_name(tmp_dir, path):
    """Return the depth-1 entry name that owns an arbitrary path inside .tmp/."""
    relative = os.path.relpath(path, tmp_dir)
    return relative.split(os.sep, 1)[0]


def _collect_tmp_cleanup(tmp_dir, cutoff):
    """Remove stale entries under .tmp/ and aggregate removals by depth-1 name.

    Returns a tuple of (kinds, removed, top_removed). `kinds` maps each depth-1
    entry name to "file" or "dir"; `removed` counts the removed files and
    symlinks beneath each depth-1 name; `top_removed` holds the depth-1 names
    whose own entry was removed. Directories pruned only because they became
    empty are not counted, so a folder holding one stale file reports one
    removal instead of one per pruned ancestor. Success output is deferred to
    `_report_tmp_cleanup` so repeated depth-1 names collapse into a single line;
    failures keep their full path for diagnosis.
    """
    kinds = _tmp_top_level_kinds(tmp_dir)
    removed = {}
    top_removed = set()
    for root, dirs, files in os.walk(tmp_dir, topdown=False):
        for name in files:
            file_path = os.path.join(root, name)
            top_name = _tmp_top_level_name(tmp_dir, file_path)
            try:
                # For a symlink, remove only the link itself (never its
                # target); for a regular file, remove it when stale.
                if os.path.islink(file_path) or os.path.getmtime(file_path) < cutoff:
                    os.remove(file_path)
                    removed[top_name] = removed.get(top_name, 0) + 1
            except OSError as exc:
                print(
                    f"[TopsailAI-Launcher] Warning: Failed to remove temporary file '{file_path}': {exc}",
                    file=sys.stderr,
                )
        for name in dirs:
            dir_path = os.path.join(root, name)
            top_name = _tmp_top_level_name(tmp_dir, dir_path)
            try:
                if os.path.islink(dir_path):
                    # Remove only the directory symlink, never its target.
                    os.remove(dir_path)
                    removed[top_name] = removed.get(top_name, 0) + 1
                else:
                    os.rmdir(dir_path)
                if root == tmp_dir:
                    top_removed.add(top_name)
            except OSError:
                # Directory is not empty; keep it.
                pass
    return kinds, removed, top_removed


def _report_tmp_cleanup(kinds, removed, top_removed):
    """Print one aggregated line per depth-1 entry that had removals.

    Files are reported by relative name only. Directories report how many
    entries were removed beneath them; a depth-1 directory that was removed
    while holding no stale file counts itself as one removed entry. Entries
    without removals are skipped and lines are sorted by name so the output is
    deterministic.
    """
    for name in sorted(set(removed) | top_removed):
        count = removed.get(name, 0)
        if count <= 0 and name in top_removed:
            count = 1
        if count <= 0:
            continue
        if kinds.get(name, "file") == "dir":
            print(
                f"[TopsailAI-Launcher] Removed stale temporary entries: {name}/ ({count} removed)"
            )
        else:
            print(f"[TopsailAI-Launcher] Removed stale temporary file: {name}")


def _reset_tmp_dir(workspace):
    """Remove stale entries (older than the configured age) from workspace .tmp/.

    Fresh files are preserved so ongoing work is not lost on relaunch. Empty
    subdirectories left behind after removing stale files are pruned, and the
    .tmp/ directory itself is recreated if missing.

    Reporting is aggregated to the first level of .tmp/: each depth-1 file is
    printed once, and each depth-1 directory is printed once with the number of
    entries removed beneath it. Cleanup itself still walks every depth.

    Symlinks are handled safely so cleanup never overreaches: if the .tmp/
    directory itself is a symlink, only the symlink is removed (never the data
    it points to), and if any entry inside .tmp/ is a symlink, only the symlink
    itself is removed, never its target. This prevents deleting files that live
    outside the workspace.
    """
    tmp_dir = os.path.join(workspace, ".tmp")
    max_age_days = _resolve_tmp_cleanup_max_age_days()
    cutoff = time.time() - (max_age_days * 86400)

    # If .tmp/ itself is a symlink, remove only the link and recreate a real
    # directory below. Never walk into the symlink target, which may live
    # outside the workspace.
    if os.path.islink(tmp_dir):
        try:
            os.remove(tmp_dir)
            print(
                f"[TopsailAI-Launcher] Removed stale temporary directory symlink: {tmp_dir}"
            )
        except OSError as exc:
            print(
                f"[TopsailAI-Launcher] Warning: Failed to remove temporary directory symlink '{tmp_dir}': {exc}",
                file=sys.stderr,
            )

    if os.path.isdir(tmp_dir):
        print(
            f"[TopsailAI-Launcher] Cleaning stale files in temporary directory: {tmp_dir}"
        )
        kinds, removed, top_removed = _collect_tmp_cleanup(tmp_dir, cutoff)
        _report_tmp_cleanup(kinds, removed, top_removed)
    try:
        os.makedirs(tmp_dir, exist_ok=True)
    except OSError as exc:
        print(
            f"[TopsailAI-Launcher] Warning: Failed to create temporary directory '{tmp_dir}': {exc}",
            file=sys.stderr,
        )


def _is_base_item(name):
    """Return True if the item name is a base/shared configuration key."""
    return name in BASE_ITEM_NAMES


def _get_base_context(context_map):
    """Return the merged base context file list.

    Both "_default" and "_" are treated as base keys. If both are present,
    "_default" files come first and "_" files are appended afterward.
    """
    default_context = list(context_map.get("_default", []) or [])
    underscore_context = list(context_map.get("_", []) or [])
    return default_context + underscore_context


def _resolve_base_context(context_map, ignore_base_context=False):
    """Return the base context sources that will actually be injected.

    ``ignore_base_context`` implements ``--no-base-context``: the shared
    ``_``/``_default`` sources are dropped so only the selected item's own
    sources are read. Base environment variables are unaffected.
    """
    if ignore_base_context:
        return []
    return _get_base_context(context_map)


def _get_base_env(env_map):
    """Return the merged base environment variables.

    "_default" variables are applied first, then "_" variables override them.
    """
    default_env = dict(env_map.get("_default", {}) or {})
    underscore_env = dict(env_map.get("_", {}) or {})
    merged = dict(default_env)
    merged.update(underscore_env)
    return merged


def _build_manager_settings_env_manifest(base_env, item_env):
    """Return the versioned, names-only settings ownership manifest."""
    payload = {"version": 1, "names": sorted(set(base_env) | set(item_env))}
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _is_default_context_delivery_script(script):
    """Return True when the configured script is the default launcher command.

    The default may be spelled as the bare command name or as an interpreter
    followed by the launcher file, so the check compares the basename of every
    token instead of the whole string. Only the launcher keeps the appended
    arguments; any other value is a custom command that owns its own arguments
    and reads the workspace and item from the environment instead.
    """
    names = (
        _DEFAULT_CONTEXT_DELIVERY_SCRIPT,
        f"{_DEFAULT_CONTEXT_DELIVERY_SCRIPT}.py",
        f"topsailai.cli.{_DEFAULT_CONTEXT_DELIVERY_SCRIPT}",
    )
    for part in shlex.split(script or ""):
        if os.path.basename(part) in names:
            return True
    return False


def _resolve_context_delivery(settings):
    """Return the configured context delivery mode and launcher command.

    ``context_delivery`` is a top-level mapping with ``mode`` (``static`` or
    ``dynamic``) and optional ``script``. The absent setting preserves the
    historical static opening-observation path. An empty or omitted ``script``
    means the default launcher command, so a configuration that only selects
    the mode keeps working. Invalid values fail loudly so a misspelling cannot
    silently move context to the wrong message role.

    Args:
        settings: Parsed settings.yaml mapping.

    Returns:
        tuple[str, str]: Normalized mode and the configured launcher command.

    Raises:
        ValueError: If the section, mode or script is invalid.
    """
    raw = settings.get("context_delivery") if isinstance(settings, dict) else None
    if raw is None:
        return _CONTEXT_DELIVERY_STATIC, _DEFAULT_CONTEXT_DELIVERY_SCRIPT
    if not isinstance(raw, dict):
        raise ValueError("'context_delivery' must be a mapping")

    mode = str(raw.get("mode", _CONTEXT_DELIVERY_STATIC)).strip().lower()
    if mode not in _CONTEXT_DELIVERY_MODES:
        expected = ", ".join(_CONTEXT_DELIVERY_MODES)
        raise ValueError(
            f"'context_delivery.mode' must be one of: {expected}"
        )

    script = raw.get("script", _DEFAULT_CONTEXT_DELIVERY_SCRIPT)
    if script is None:
        script = _DEFAULT_CONTEXT_DELIVERY_SCRIPT
    if not isinstance(script, str):
        raise ValueError("'context_delivery.script' must be a string command")
    script = script.strip()
    if not script:
        script = _DEFAULT_CONTEXT_DELIVERY_SCRIPT
    return mode, script


def _build_dynamic_context_command(script, project_workspace, item_name,
                                   no_base_context=False):
    """Build the command that re-assembles the launcher's dynamic context.

    The default launcher command receives the explicit item and base-context
    choice, which preserve the normal launch's selection even though
    ``--print-context`` itself is non-interactive. A custom script is returned
    verbatim: it owns its own arguments and reads the workspace and item from
    the environment instead. The command carries no cache path, so every
    environment-prompt refresh runs the context-only assembly path again and
    picks up source changes made after the launch.
    """
    parts = shlex.split(script)
    if not parts:
        raise ValueError("'context_delivery.script' must be a non-empty command")
    if not _is_default_context_delivery_script(script):
        return script.strip()
    parts.extend([
        "--print-context",
        "--project-workspace",
        project_workspace,
        "--item",
        item_name,
    ])
    if no_base_context:
        parts.append("--no-base-context")
    return " ".join(shlex.quote(part) for part in parts)


def _extend_cmd_env_keys(existing, names):
    """Return a ``TOPSAILAI_CMD_ENV_KEYS`` value that also forwards ``names``.

    The command-execution tool builds a whitelist environment, so a custom
    context script only sees a variable that is named here. Existing entries
    are preserved and a name already present is not repeated.
    """
    keys = [
        key.strip()
        for key in (existing or "").replace(",", ";").split(";")
        if key.strip()
    ]
    for name in names:
        if name not in keys:
            keys.append(name)
    return ";".join(keys)


def _dynamic_command_env(merged_env):
    """Return the environment the agent's command tool gives the context script.

    The command tool builds a whitelist environment rather than inheriting the
    process environment, so the launcher's pre-launch probe uses the same
    whitelist. Otherwise the probe could succeed on a variable the agent's run
    never sees, or fail on one it does.
    """
    whitelist = [
        "HOME",
        "PYTHONPATH",
        "PATH",
        "HOSTNAME",
        "SHELL",
        "GOCACHE",
        "GOPATH",
        "GOMODCACHE",
    ]
    extra = _extend_cmd_env_keys(
        merged_env.get("TOPSAILAI_CMD_ENV_KEYS", ""), []
    )
    names = whitelist + [key for key in extra.split(";") if key]
    env = {name: merged_env[name] for name in names if merged_env.get(name)}
    if not env.get("HOME"):
        env["HOME"] = os.path.abspath(os.curdir)
    return env


def _probe_dynamic_context_command(command, workspace, env, timeout=60):
    """Run the dynamic context command once and report whether it has content.

    The launcher runs the same command the agent will run on every Environment
    refresh, so a missing executable, a non-zero exit or an empty result is
    reported before the agent starts instead of silently leaving the
    Environment prompt without context.

    The probe uses ``Popen`` rather than ``subprocess.run`` because the driver
    launch owns that seam: a caller or test that replaces ``subprocess.run`` to
    observe the launched driver must not intercept this check, and a probe that
    went through the same seam would recurse into itself.

    Args:
        command: The command string stored in ``TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT``.
        workspace: Working directory for the command.
        env: Environment for the command.
        timeout: Seconds allowed for the probe run.

    Returns:
        bool: True when the command exited zero and printed non-whitespace text.
    """
    if not command:
        return False
    try:
        process = subprocess.Popen(
            command,
            shell=True,
            env=env,
            cwd=workspace,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except Exception as exc:
        print(
            f"[TopsailAI-Launcher] Warning: dynamic context command failed: {exc}",
            file=sys.stderr,
        )
        return False
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        # Bound the drain as well: a descendant that escaped the process group
        # can keep the pipes open after the direct child is killed, and an
        # unbounded communicate() would then block the launcher forever.
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            for stream in (process.stdout, process.stderr):
                if stream:
                    stream.close()
            process.wait()
        print(
            "[TopsailAI-Launcher] Warning: dynamic context command timed out "
            f"after {timeout}s: {command}",
            file=sys.stderr,
        )
        return False
    if process.returncode != 0:
        detail = (stderr or "").strip()
        print(
            "[TopsailAI-Launcher] Warning: dynamic context command exited with "
            f"{process.returncode}: {detail or command}",
            file=sys.stderr,
        )
        return False
    if not (stdout or "").strip():
        print(
            "[TopsailAI-Launcher] Warning: dynamic context command produced no "
            f"content: {command}",
            file=sys.stderr,
        )
        return False
    return True


def _warn_if_dynamic_context_empty(command, workspace, env):
    """Warn on stderr when the dynamic context command yields no content."""
    if not command:
        print(
            "[TopsailAI-Launcher] Warning: dynamic context is empty; "
            "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT is cleared.",
            file=sys.stderr,
        )
        return False
    return _probe_dynamic_context_command(command, workspace, env)


def _resolve_launch_base_dir(args):
    """Return the directory that owns the launcher's configuration lookup.

    ``--project-workspace`` selects another project workspace, so its
    ``.topsailai/settings.yaml`` is read and every relative path inside that
    configuration resolves against it. Without the option the current working
    directory keeps its existing meaning.
    """
    project_workspace = getattr(args, "project_workspace", None)
    if project_workspace:
        return os.path.abspath(project_workspace)
    return os.getcwd()


def _resolve_project_folder(env_map, item_name, base_dir=None):
    """Return the absolute ``TOPSAILAI_PROJECT_FOLDER`` value, or "" when unset.

    The value is read with the same precedence as the merged environment: the
    selected item wins over the base ``_``/``_default`` section, which wins over
    the OS environment. A relative value is resolved against ``base_dir`` (the
    launch base directory), matching the launcher's other relative-path handling.
    """
    base_env = _get_base_env(env_map)
    item_env = env_map.get(item_name, {}) if not _is_base_item(item_name) else {}
    value = (
        item_env.get("TOPSAILAI_PROJECT_FOLDER")
        or base_env.get("TOPSAILAI_PROJECT_FOLDER")
        or os.environ.get("TOPSAILAI_PROJECT_FOLDER")
    )
    if not value:
        return ""
    if value[0] != "/":
        value = os.path.abspath(os.path.join(base_dir or os.getcwd(), value))
    return value


def _apply_self_environs(settings):
    """Load the top-level ``self_environs`` section into the process environment.

    ``self_environs`` is a flat mapping of environment-variable name to value.
    Its variables are applied to ``os.environ`` at startup as initial settings
    for the launcher process itself. Unlike the ``environment`` section, these
    variables are NOT merged into the launched driver's environment; they only
    seed the launcher's own process environment.
    """
    self_environs = settings.get("self_environs", {}) or {}
    if not isinstance(self_environs, dict):
        print(
            "[TopsailAI-Launcher] Warning: 'self_environs' must be a mapping; ignoring.",
            file=sys.stderr,
        )
        return
    for key, value in self_environs.items():
        os.environ[str(key)] = str(value)


def _resolve_workspace(settings, base_dir=None):
    """Return the absolute workspace directory configured in settings.yaml.

    A relative ``workspace`` value resolves against ``base_dir`` (the launch
    base directory), which defaults to the current working directory.
    """
    base_dir = base_dir or os.getcwd()
    workspace = settings.get("workspace", base_dir) or "."
    if not os.path.isabs(workspace):
        workspace = os.path.abspath(os.path.join(base_dir, workspace))
    return workspace


def _resolve_env_file_paths(settings, workspace):
    """Return the absolute env-file paths named by the top-level ``env_file`` key.

    ``env_file`` accepts one path string or a list of path strings. A relative
    path is resolved against ``workspace``, matching the launcher's rule for
    context file paths. A malformed value warns and yields no path.
    """
    raw = settings.get("env_file") if isinstance(settings, dict) else None
    if raw is None:
        return []
    if isinstance(raw, str):
        entries = [raw]
    elif isinstance(raw, list):
        entries = raw
    else:
        print(
            "[TopsailAI-Launcher] Warning: 'env_file' must be a path or a list "
            "of paths; ignoring.",
            file=sys.stderr,
        )
        return []
    paths = []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip():
            print(
                "[TopsailAI-Launcher] Warning: 'env_file' entries must be "
                "non-empty path strings; ignoring entry.",
                file=sys.stderr,
            )
            continue
        path = entry.strip()
        if not os.path.isabs(path):
            path = os.path.join(workspace, path)
        paths.append(os.path.abspath(path))
    return paths


def _apply_env_file(settings, workspace):
    """Load the top-level ``env_file`` files into the process environment.

    Values already present in the process environment are never replaced, so a
    caller's exported value outranks the file and ``self_environs`` (applied
    earlier) keeps its precedence. A missing file is ignored and a load failure
    warns, matching the project's script-env convention.
    """
    for path in _resolve_env_file_paths(settings, workspace):
        if not os.path.isfile(path):
            continue
        try:
            from dotenv import load_dotenv
        except ImportError:
            print(
                "[TopsailAI-Launcher] Warning: python-dotenv is required to "
                "load 'env_file'; ignoring.",
                file=sys.stderr,
            )
            return
        try:
            load_dotenv(path, override=False)
        except Exception as exc:
            print(
                f"[TopsailAI-Launcher] Warning: Failed to load env file "
                f"'{path}': {exc}",
                file=sys.stderr,
            )

_SKILL_SCHEME = "skill://"


def _import_context_skill_source():
    """Lazily import the skill:// context helper module."""
    import context_skill_source

    return context_skill_source


def _is_skill_source(value) -> bool:
    """Return True when a context source string uses the skill:// scheme."""
    return isinstance(value, str) and value.startswith(_SKILL_SCHEME)


@dataclasses.dataclass(frozen=True)
class ContextSource:
    """A single context source: either a file path or a shell command."""

    type: str  # "file" or "command"
    value: str  # file path or command string
    shell: bool = True
    timeout: float = 30.0
    label: str = ""
    on_error: str = "abort"  # "include", "skip", or "abort"
    cwd: str = ""
    environ: dict = dataclasses.field(default_factory=dict)


def _normalize_context_source(source, workspace=""):
    """Convert a raw context entry into a ContextSource object.

    Supports:
      - plain string -> file path or skill:// source
      - dict with type == "command" -> command source
      - dict with type == "file"   -> file source
      - dict with type == "skill"  -> skill source
    """
    if isinstance(source, str):
        if _is_skill_source(source):
            return ContextSource(type="skill", value=source)
        return ContextSource(type="file", value=source)

    if not isinstance(source, dict):
        raise ValueError(
            f"Invalid context source type: {type(source).__name__!r}. "
            "Expected a string or a dict."
        )

    source_type = source.get("type", "file")
    if source_type not in ("file", "command", "skill"):
        raise ValueError(
            f"Invalid context source type: {source_type!r}. "
            "Expected 'file', 'command', or 'skill'."
        )

    if source_type == "skill":
        value = source.get("path") or source.get("value") or source.get("skill")
        if not value:
            raise ValueError("Skill context source must specify a path.")
        value = str(value)
        if not _is_skill_source(value):
            value = _SKILL_SCHEME + value.lstrip("/")
        return ContextSource(
            type="skill",
            value=value,
            label=source.get("label", ""),
        )

    if source_type == "file":
        value = source.get("path") or source.get("value") or source.get("file")
        if not value:
            raise ValueError("File context source must specify a path.")
        return ContextSource(
            type="file",
            value=value,
            label=source.get("label", ""),
        )

    command = source.get("command") or source.get("value")
    if not command:
        raise ValueError("Command context source must specify a command.")

    timeout = source.get("timeout", 30)
    try:
        timeout = float(timeout)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid command timeout: {timeout!r}") from exc

    on_error = source.get("on_error", "abort")
    if on_error not in ("include", "skip", "abort"):
        raise ValueError(
            f"Invalid on_error value: {on_error!r}. "
            "Expected 'include', 'skip', or 'abort'."
        )

    cwd = source.get("cwd", workspace)
    return ContextSource(
        type="command",
        value=command,
        shell=bool(source.get("shell", True)),
        timeout=timeout,
        label=source.get("label", ""),
        on_error=on_error,
        cwd=cwd,
        environ=dict(source.get("environ", {}) or {}),
    )

# Project instruction files that are injected automatically when they exist in
# the workspace (or in TOPSAILAI_PROJECT_FOLDER). They are part of the default
# context, so --no-base-context suppresses them together with the shared base
# sources. The order is fixed so the agent always reads them in the same order.
_AUTO_CONTEXT_FILENAMES = ("AGENTS.md", "LEARN.md", "MEMORY.md")


def _auto_context_roots(workspace, project_folder=None):
    """Return the directories searched for automatic context files.

    The workspace root is searched first, then ``project_folder`` when it names
    a different directory. Roots are compared by real path so a project folder
    that is the workspace (or a symlink to it) is never searched twice.
    """
    roots = []
    for candidate in (workspace, project_folder):
        if not candidate:
            continue
        resolved = os.path.realpath(candidate)
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _configured_file_paths(sources, workspace):
    """Return the real paths of every file source already configured.

    Relative paths are resolved against ``workspace`` exactly like
    ``_read_context_blocks`` does, and symlinks are resolved so two different
    spellings of the same file are recognized as one file.
    """
    paths = set()
    for source in sources:
        if source.type != "file":
            continue
        path = source.value
        if not os.path.isabs(path):
            path = os.path.join(workspace, path)
        paths.add(os.path.realpath(path))
    return paths


def _discover_auto_context_files(workspace, project_folder=None, existing_sources=()):
    """Return context sources for workspace instruction files not yet configured.

    ``AGENTS.md``, ``LEARN.md``, and ``MEMORY.md`` are project-level instruction
    files, so an agent should always receive them. Each one is injected only
    when it exists as a regular file in a searched root and is not already
    configured in ``settings.yaml``; deduplication uses the resolved real path,
    so a relative path, an absolute path, and a symlink to the same file all
    count as one source and the file is never injected twice.

    Args:
        workspace (str): Workspace root, already absolute.
        project_folder (str|None): Optional ``TOPSAILAI_PROJECT_FOLDER`` value.
        existing_sources (iterable): Already-normalized context sources.

    Returns:
        list: New ``ContextSource`` objects, in ``_AUTO_CONTEXT_FILENAMES`` order.
    """
    configured = _configured_file_paths(existing_sources, workspace)
    discovered = []
    for root in _auto_context_roots(workspace, project_folder):
        for name in _AUTO_CONTEXT_FILENAMES:
            path = os.path.join(root, name)
            if not os.path.isfile(path):
                continue
            real_path = os.path.realpath(path)
            if real_path in configured:
                continue
            configured.add(real_path)
            discovered.append(ContextSource(type="file", value=path))
    return discovered


def _merge_auto_context_sources(sources, workspace, project_folder=None):
    """Append discovered workspace instruction files to ``sources``.

    Returns:
        tuple: ``(merged, added)`` where ``merged`` is the original list plus the
        discovered sources and ``added`` holds only the new ones, so the caller
        can report exactly what was injected automatically.
    """
    added = _discover_auto_context_files(workspace, project_folder, sources)
    return list(sources) + added, added


def _execute_context_command(source, workspace):
    """Execute a command context source and return its formatted output block."""
    command = source.value
    label = source.label or command
    cwd = source.cwd or workspace

    env = os.environ.copy()
    env.update(source.environ)

    try:
        result = subprocess.run(
            command if source.shell else shlex.split(command),
            shell=source.shell,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=source.timeout,
        )
    except subprocess.TimeoutExpired as exc:
        message = (
            f"Command timed out after {source.timeout}s:\n"
            f"  {command}\n"
            f"Partial stdout before timeout:\n{exc.stdout or ''}"
        )
        if source.on_error == "abort":
            raise RuntimeError(message) from exc
        if source.on_error == "skip":
            print(
                f"Warning: Skipping command context '{label}' due to timeout.",
                file=sys.stderr,
            )
            return ""
        return (
            f"> Command: {label} > START\n"
            f"Error: {message}\n"
            f"> Command: {label} > END"
        )
    except OSError as exc:
        message = f"Failed to execute command '{command}': {exc}"
        if source.on_error == "abort":
            raise RuntimeError(message) from exc
        if source.on_error == "skip":
            print(
                f"Warning: Skipping command context '{label}' due to execution error.",
                file=sys.stderr,
            )
            return ""
        return (
            f"> Command: {label} > START\n"
            f"Error: {message}\n"
            f"> Command: {label} > END"
        )

    if result.returncode != 0:
        if source.on_error == "abort":
            raise RuntimeError(
                f"Command '{command}' exited with code {result.returncode}.\n"
                f"stderr:\n{result.stderr}"
            )
        if source.on_error == "skip":
            print(
                f"Warning: Skipping command context '{label}' due to non-zero exit code {result.returncode}.",
                file=sys.stderr,
            )
            return ""
        output = (
            f"Warning: command exited with code {result.returncode}.\n"
            f"stderr:\n{result.stderr}\n"
            f"stdout:\n{result.stdout}"
        )
    else:
        output = result.stdout

    return f"> Command: {label} > START\n{output}\n> Command: {label} > END"


def _read_context_blocks(sources, workspace):
    """Read each context source and return formatted blocks."""
    blocks = []
    for source in sources:
        if source.type == "command":
            block = _execute_context_command(source, workspace)
            if block:
                blocks.append(block)
            continue

        if source.type == "skill":
            label = source.label or source.value
            try:
                content = _import_context_skill_source().read_skill_context(
                    source.value
                )
            except ValueError as exc:
                raise ValueError(f"Failed to read skill context '{label}': {exc}")
            blocks.append(
                f"> Skill: {label} > START\n{content}\n> Skill: {label} > END"
            )
            continue

        # File source
        path = source.value
        if not os.path.isabs(path):
            path = os.path.join(workspace, path)
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            print(
                f"Warning: Failed to read context file '{path}': {exc}",
                file=sys.stderr,
            )
            continue
        blocks.append(f"> File: {path} > START\n{content}\n> File: {path} > END")
    return "\n\n".join(blocks)


def _cleanup_message_file(path, label):
    """Remove one launcher-owned temporary message file if it exists."""
    if not path or not os.path.isfile(path):
        return
    try:
        os.remove(path)
        print(f"[TopsailAI-Launcher] Removed temporary {label} file: {path}")
    except OSError as exc:
        print(
            f"[TopsailAI-Launcher] Warning: Failed to remove temporary {label} file '{path}': {exc}",
            file=sys.stderr,
        )


def _cleanup_message_files():
    """Remove temporary context and task message files owned by this launch."""
    global _CONTEXT_MESSAGE_FILE, _TASK_MESSAGE_FILE
    _cleanup_message_file(_CONTEXT_MESSAGE_FILE, "context")
    _cleanup_message_file(_TASK_MESSAGE_FILE, "task")
    _CONTEXT_MESSAGE_FILE = None
    _TASK_MESSAGE_FILE = None


def _signal_handler(signum, frame):
    """Handle SIGINT/SIGTERM by cleaning up temporary files and exiting."""
    print(
        f"\n[TopsailAI-Launcher] Received signal {signum}, cleaning up and exiting...",
        file=sys.stderr,
    )
    _cleanup_message_files()
    sys.exit(128 + signum)


# Register cleanup hooks so temporary files are removed on normal exit,
# uncaught exceptions, and common termination signals.
atexit.register(_cleanup_message_files)
signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)


# Built-in agent drivers offered by the interactive driver menu. The launcher
# stays a standalone script, so this list is duplicated from
# cli_topsailai.legacy_resume_cli.RESUME_DRIVER_OPTIONS; a unit test asserts the
# two stay identical so the inventory cannot drift.
_DRIVER_MENU_OPTIONS = (
    "topsailai_agent_chats",
    "topsailai_agent_plan_tasks",
    "ai-team-flow-dev",
)

DEFAULT_CONFIG = {
    "ai_agent_driver": "topsailai_agent_chats",
    "workspace": ".",
    "scan": {
        "include_files": False,
        "preferred_extensions": [".md"],
    },
    "context": {
        "_": [],
        "default": [],
        "memo": [],
    },
    "environment": {
        "_": {
            "TOPSAILAI_INTERACTIVE_MODE": "1",
        },
        "default": {},
        "memo": {
            "TOPSAILAI_AGENT_DRIVER": "topsailai_agent_chats",
        },
    },
}


CONFIG_TEMPLATE = """# AI Agent TopsailAI-Launcher Configuration
# This file tells topsailai_launch_agent.py which driver to run, which files
# to inject into the agent context, and which environment variables to set.

# AI Agent driver path or command.
# Resolution order (first match wins):
#   1. --driver CLI argument
#   2. TOPSAILAI_AGENT_DRIVER environment variable from this file (item-specific or _)
#   3. ai_agent_driver field below
#   4. TOPSAILAI_AGENT_DRIVER from the OS environment
ai_agent_driver: "topsailai_agent_chats"

# Working directory for the launched driver.
workspace: "."

# Optional environment-variable file(s) loaded at startup. One path or a list
# of paths; a relative path is resolved against `workspace`. Values already in
# the process environment are never replaced, and `self_environs` outranks the
# file. A missing file is ignored.
# env_file: "path.env.local"

# How launcher-produced context is delivered:
#   static  (default): persisted opening user observation, current behavior.
#   dynamic: Environment system prompt via TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT.
# The command is configurable for packaged or wrapped installations. Dynamic
# context is assembled once per launch, cached until the driver exits, and
# rebuilt on the next launch.
context_delivery:
  mode: static
  script: "topsailai_launch_agent"

# Workspace scan configuration for the folder tree appended to the agent context.
#   include_files:         when true, list files as well as folders. Default: false
#                          (folders only), which keeps the first-turn context small.
#   preferred_extensions:  while include_files is false, also list files whose
#                          extension matches one of these entries (case-insensitive).
#                          A leading dot is optional. Default: [".md"] (markdown
#                          files stay visible); set [] to list no extra files.
scan:
  include_files: false
  preferred_extensions: [".md"]

# Context configuration: each item corresponds to a set of context sources.
# Each source is either a file path (string) or a dict describing a command
# whose stdout will be captured and included as context.
#
# "_" is the base configuration shared by all items; item-specific
# sources are appended after the base configuration sources. File paths are relative to
# `workspace` unless they start with `/`.
#
# Command source example:
#   - type: command
#     command: "git log --oneline -10"
#     timeout: 5
#     label: "recent-commits"
#
# IMPORTANT: `context._` is currently empty. Fill it with the sources
# you want every agent run to receive (e.g. project.yaml, docs, features).
context:
  _: []
  default: []
  memo: []

# Environment variable configuration: each item can define its own variables.
# "_" variables are the base configuration and are applied first,
# then item-specific variables override them. System environment variables are
# inherited and can be overridden here.
environment:
  _:
    TOPSAILAI_INTERACTIVE_MODE: "1"
  default: {}
  memo:
    TOPSAILAI_AGENT_DRIVER: "topsailai_agent_chats"
"""


def _write_default_settings(path):
    """Write the commented default configuration to .topsailai/settings.yaml.

    The generated file includes detailed comments so users can understand each
    section without reading external documentation.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(CONFIG_TEMPLATE)


def _yaml_quote(value):
    """Return a YAML-safe quoted string using JSON-style escaping."""
    return json.dumps(str(value))


def _render_yaml_list(items, base_indent=2):
    """Render a list of context sources as an inline [] or a YAML block list.

    Each item may be a plain string (file path) or a dict (command source).
    """
    if not items:
        return " []"
    spaces = " " * (base_indent + 2)
    lines = []
    for item in items:
        if isinstance(item, dict):
            lines.append(f"{spaces}- type: command")
            for key in ("command", "shell", "timeout", "label", "on_error", "cwd"):
                if key in item:
                    value = item[key]
                    if isinstance(value, bool):
                        rendered = "true" if value else "false"
                    elif isinstance(value, (int, float)):
                        rendered = str(value)
                    else:
                        rendered = _yaml_quote(value)
                    lines.append(f"{spaces}  {key}: {rendered}")
            if item.get("environ"):
                lines.append(f"{spaces}  environ:")
                env_spaces = " " * (base_indent + 4)
                for env_key, env_value in item["environ"].items():
                    lines.append(f"{env_spaces}{env_key}: {_yaml_quote(env_value)}")
        else:
            lines.append(f"{spaces}- {_yaml_quote(item)}")
    return "\n" + "\n".join(lines)


def _render_env_lines(env_vars, base_indent=2):
    """Render extra environment variables as indented YAML lines.

    TOPSAILAI_INTERACTIVE_MODE is always written by the caller, so it is
    skipped here to avoid duplication.
    """
    if not env_vars:
        return ""
    spaces = " " * (base_indent + 2)
    lines = []
    for key, value in sorted(env_vars.items()):
        if key == "TOPSAILAI_INTERACTIVE_MODE":
            continue
        lines.append(f"{spaces}{key}: {_yaml_quote(value)}")
    if not lines:
        return ""
    return "\n" + "\n".join(lines) + "\n"


INTERACTIVE_CONFIG_TEMPLATE = """# AI Agent TopsailAI-Launcher Configuration
# This file tells topsailai_launch_agent.py which driver to run, which files
# to inject into the agent context, and which environment variables to set.

# AI Agent driver path or command.
# Resolution order (first match wins):
#   1. --driver CLI argument
#   2. TOPSAILAI_AGENT_DRIVER environment variable from this file (item-specific or _)
#   3. ai_agent_driver field below
#   4. TOPSAILAI_AGENT_DRIVER from the OS environment
ai_agent_driver: {ai_agent_driver}

# Working directory for the launched driver.
workspace: {workspace}

# Optional environment-variable file(s) loaded at startup. One path or a list
# of paths; a relative path is resolved against `workspace`. Values already in
# the process environment are never replaced, and `self_environs` outranks the
# file. A missing file is ignored.
# env_file: "path.env.local"

# How launcher-produced context is delivered. Dynamic mode assembles and
# caches it once per launch, then exposes it through the Environment prompt.
context_delivery:
  mode: static
  script: "topsailai_launch_agent"

# Workspace scan configuration for the folder tree appended to the agent context.
#   include_files:         when true, list files as well as folders. Default: false
#                          (folders only), which keeps the first-turn context small.
#   preferred_extensions:  while include_files is false, also list files whose
#                          extension matches one of these entries (case-insensitive).
#                          A leading dot is optional. Default: [".md"] (markdown
#                          files stay visible); set [] to list no extra files.
scan:
  include_files: false
  preferred_extensions: [".md"]

# Context configuration: each item corresponds to a set of context sources.
# Each source is either a file path (string) or a dict describing a command
# whose stdout will be captured and included as context.
#
# "_" is the base configuration shared by all items; item-specific
# sources are appended after the base configuration sources. File paths are relative to
# `workspace` unless they start with `/`.
#
# Command source example:
#   - type: command
#     command: "git log --oneline -10"
#     timeout: 5
#     label: "recent-commits"
#
# IMPORTANT: `context._` is currently empty. Fill it with the sources
# you want every agent run to receive (e.g. project.yaml, docs, features).
context:
  _:{context_default}
  default: []

# Environment variable configuration: each item can define its own variables.
# "_" variables are the base configuration and are applied first,
# then item-specific variables override them. System environment variables are
# inherited and can be overridden here.
#
# TOPSAILAI_INTERACTIVE_MODE enables interactive behavior in the agent driver.
# Set to "1" to enable, "0" to disable.
environment:
  _:
    TOPSAILAI_INTERACTIVE_MODE: "1"
{extra_env}  default: {{}}
"""

def _prompt(question, default=""):
    """Prompt the user for a single line of input."""
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{question}{suffix}: ")
    except EOFError:
        answer = ""
    return answer.strip() or default


def _timed_input(prompt, default="", timeout=10.0):
    """Read a line from stdin with a timeout.

    If no input is received within ``timeout`` seconds, ``default`` is
    returned. When stdin is not a TTY, the function returns ``default``
    immediately so non-interactive callers do not block.

    On POSIX systems the prompt is written to stdout and ``select.select``
    is used to wait for input without spawning a background thread. This
    keeps the timeout path clean and avoids leaving a blocked thread behind.
    On platforms without a selectable stdin, a daemon thread fallback is
    used; the thread may remain blocked until the process exits.
    """
    if not sys.stdin.isatty():
        return default

    # Write the prompt to stdout explicitly. Wrappers such as uv run may
    # strip ANSI escape sequences from the prompt argument of input().
    sys.stdout.write(prompt)
    sys.stdout.flush()

    # POSIX path: use select for a thread-free timeout.
    if hasattr(select, "select"):
        try:
            ready, _, _ = select.select([sys.stdin], [], [], timeout)
            if ready:
                try:
                    line = sys.stdin.readline()
                except EOFError:
                    line = ""
                if not line:
                    return default
                return line.rstrip("\n").rstrip("\r")
            print(
                f"\nTimeout after {timeout}s, using default: {default!r}",
                file=sys.stderr,
            )
            return default
        except (OSError, ValueError):
            # Fall back to the threaded implementation if select is not usable
            # for this stdin (e.g. certain emulators or restricted environments).
            pass

    # Fallback for Windows and other platforms without selectable stdin.
    result = [default]

    def _reader():
        try:
            result[0] = input("")
        except EOFError:
            pass

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        print(
            f"\nTimeout after {timeout}s, using default: {default!r}",
            file=sys.stderr,
        )
    return result[0]


def _timed_prompt(question, default="", timeout=10.0):
    """Prompt the user for a single line of input with a timeout."""
    suffix = f" [{default}]" if default else ""
    answer = _timed_input(
        f"{question}{suffix}: ", default=default, timeout=timeout
    )
    return answer.strip() or default


def _timed_prompt_yn(question, default=True, timeout=10.0):
    """Prompt the user for a yes/no answer with a timeout."""
    default_text = "Y/n" if default else "y/N"
    answer = _timed_prompt(question, default_text, timeout=timeout).lower()
    if answer in ("y", "yes"):
        return True
    if answer in ("n", "no"):
        return False
    return default


def _prompt_yn(question, default=True):
    """Prompt the user for a yes/no answer."""
    default_text = "Y/n" if default else "y/N"
    answer = _prompt(question, default_text).lower()
    if answer in ("y", "yes"):
        return True
    if answer in ("n", "no"):
        return False
    return default


def _prompt_list(question):
    """Prompt the user for a list of values until an empty line is entered."""
    print(question)
    values = []
    while True:
        line = _prompt("", default="")
        if not line:
            break
        values.append(line)
    return values


def _prompt_context_sources(question):
    """Prompt the user for context sources until an empty line is entered.

    Lines starting with 'command:' are converted to command source dictionaries.
    Other lines are treated as file paths.
    """
    print(question)
    values = []
    while True:
        line = _prompt("", default="")
        if not line:
            break
        if line.startswith("command:"):
            values.append({
                "type": "command",
                "command": line[len("command:"):].strip(),
            })
        else:
            values.append(line)
    return values

def _run_interactive_setup(settings_path):
    """Guide the user through creating a minimal settings.yaml interactively."""
    print(
        "\n=== TopsailAI Launcher Interactive Setup ===",
        file=sys.stderr,
    )
    print(
        "The settings file is missing. Let's create one together.\n",
        file=sys.stderr,
    )

    ai_agent_driver = _prompt(
        "AI agent driver command",
        default=DEFAULT_CONFIG["ai_agent_driver"],
    )

    workspace = _prompt(
        "Working directory for the driver",
        default=DEFAULT_CONFIG["workspace"],
    )

    print(
        "\nContext sources are injected into every agent run. "
        "Paths are relative to the workspace unless they start with '/'. "
        "You can also add command sources by typing 'command: <shell command>'.",
        file=sys.stderr,
    )
    context_default = []
    if _prompt_yn("Would you like to add context sources for the '_' item now?", default=True):
        context_default = _prompt_context_sources(
            "Enter context file paths or 'command: <shell command>' one per line (empty line to finish):"
        )

    print(
        "\nEnvironment variables are merged before launching the driver. "
        "TOPSAILAI_INTERACTIVE_MODE is set to \"1\" by default.",
        file=sys.stderr,
    )
    extra_env = {}
    if _prompt_yn("Would you like to add extra environment variables for the '_' item now?", default=False):
        extra_env = {}
        print("Enter KEY=VALUE pairs one per line (empty line to finish):")
        while True:
            try:
                line = input("> ").strip()
            except EOFError:
                break
            if not line:
                break
            if "=" not in line:
                print(
                    f"Warning: Ignoring invalid env line (expected KEY=VALUE): {line}",
                    file=sys.stderr,
                )
                continue
            key, value = line.split("=", 1)
            extra_env[key.strip()] = value.strip()

    content = INTERACTIVE_CONFIG_TEMPLATE.format(
        ai_agent_driver=_yaml_quote(ai_agent_driver),
        workspace=_yaml_quote(workspace),
        context_default=_render_yaml_list(context_default, base_indent=2),
        extra_env=_render_env_lines(extra_env, base_indent=2),
    )
    os.makedirs(os.path.dirname(settings_path), exist_ok=True)
    with open(settings_path, "w", encoding="utf-8") as f:
        f.write(content)
    print(
        f"\nConfiguration saved to: {settings_path}",
        file=sys.stderr,
    )
    print(
        "You can edit this file later or re-run this setup by deleting it.\n",
        file=sys.stderr,
    )


def _handle_missing_settings(settings_path, args):
    """Decide what to do when .topsailai/settings.yaml is missing.

    - If --setup is passed, run the guided interactive setup and load the
      newly created configuration.
    - With --non-interactive, fall back to the built-in default configuration
      without creating a file and without prompting, even on a TTY.
    - In an interactive terminal, prompt the user to choose between running
      with the default driver or entering the guided setup.
    - In a non-interactive terminal, fall back to the built-in default
      configuration without creating a file.

    Returns a tuple of (settings, settings_from_default).
    """
    if args.setup:
        print(
            f"[TopsailAI-Launcher] Settings file not found: {settings_path}",
            file=sys.stderr,
        )
        print(
            "[TopsailAI-Launcher] --setup requested, launching guided setup.",
            file=sys.stderr,
        )
        _run_interactive_setup(settings_path)
        return load_yaml(settings_path), False

    # --non-interactive must win over the TTY branch below: the caller asked
    # for a prompt-free run, so the default configuration is used directly.
    if getattr(args, "non_interactive", False):
        print(
            f"[TopsailAI-Launcher] Settings file not found: {settings_path}",
            file=sys.stderr,
        )
        print(
            "[TopsailAI-Launcher] --non-interactive requested, using the "
            "built-in default configuration without creating a settings file.",
            file=sys.stderr,
        )
        return copy.deepcopy(DEFAULT_CONFIG), True

    if sys.stdin.isatty():
        print(
            f"[TopsailAI-Launcher] Settings file not found: {settings_path}",
            file=sys.stderr,
        )
        print(
            "[TopsailAI-Launcher] Choose how to proceed:",
            file=sys.stderr,
        )
        print("  [r] Run with the default agent driver", file=sys.stderr)
        print(
            "  [s] Run guided setup to create .topsailai/settings.yaml",
            file=sys.stderr,
        )
        choice = _timed_prompt(
            "Your choice", default="r", timeout=args.select_timeout
        ).lower()
        if choice in ("s", "setup"):
            _run_interactive_setup(settings_path)
            return load_yaml(settings_path), False

    print(
        f"[TopsailAI-Launcher] Settings file not found: {settings_path}",
        file=sys.stderr,
    )
    print(
        "[TopsailAI-Launcher] Using default configuration and continuing.",
        file=sys.stderr,
    )
    return copy.deepcopy(DEFAULT_CONFIG), True


def load_yaml(path):
    """Load a YAML file, and provide a friendly hint if PyYAML is not installed."""
    try:
        import yaml
    except ImportError as exc:
        print(
            "Error: PyYAML is required. Install it via: pip install pyyaml",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _load_settings_if_exists(settings_path):
    """Load settings.yaml if it exists, otherwise return an empty dict.

    Lightweight loader used by paths that must honor ``self_environs`` without
    triggering interactive setup or the missing-settings prompt (e.g. --scan).
    """
    if os.path.isfile(settings_path):
        return load_yaml(settings_path) or {}
    return {}


def print_available_items(context_map):
    """Print the list of available items in the configuration (excluding base items)."""
    items = [k for k in context_map.keys() if not _is_base_item(k)]
    if not items:
        print("No items configured in context section.")
        return

    print("Available items in context configuration:")
    for item in items:
        print(f"  - {item}")
    print(f"\nUse: python3 {sys.argv[0]} --item <item_name>")


def _get_context_items(context_map):
    """Return non-base context item names in their configured order."""
    return [k for k in context_map.keys() if not _is_base_item(k)]


def _resolve_non_interactive_item(items):
    """Choose a context item without prompting.

    Preference order:
      1. ``default`` when it is configured, because it is the documented
         pre-selected choice of the interactive item page.
      2. The only configured non-base item, which the interactive flow also
         selects automatically.
      3. The base item ``_``, so an agent is still launched when several items
         exist and none of them is ``default``.

    Returns a tuple of (item_name, used_fallback). ``used_fallback`` is True
    only for case 3, where the caller should warn that the choice was
    arbitrary.
    """
    if "default" in items:
        return "default", False
    if len(items) == 1:
        return items[0], False
    return "_", True


def _format_item_config(item_name, context_map, env_map, ignore_base_context=False):
    """Return a human-readable summary of an item's effective configuration.

    The summary merges the `_`/`_default` context sources and environment
    variables with the item-specific values so the user sees exactly what
    will be used for each option. When ``ignore_base_context`` is set (the
    ``--no-base-context`` flag), base context sources are omitted from the
    summary because they will not be injected.
    """
    base_context = _resolve_base_context(context_map, ignore_base_context)
    item_context = list(context_map.get(item_name, []) or [])
    merged_context = base_context + item_context

    base_env = _get_base_env(env_map)
    item_env = dict(env_map.get(item_name, {}) or {})
    merged_env = dict(base_env)
    merged_env.update(item_env)

    def _source_label(source):
        if isinstance(source, dict):
            if source.get("type") == "skill":
                label = source.get("label") or source.get("path") or source.get("value") or ""
                return f"skill: {label}"
            label = source.get("label") or source.get("command", "")
            return f"command: {label}"
        return str(source)

    def _is_base_source(source):
        if isinstance(source, dict):
            return any(
                source == base for base in base_context
            ) and source not in item_context
        return source in base_context and source not in item_context

    lines = [f"{item_name}"]
    if merged_context:
        lines.append("    context sources:")
        for source in merged_context:
            prefix = "      [base] " if _is_base_source(source) else "      "
            lines.append(f"{prefix}- {_source_label(source)}")
    else:
        lines.append("    context sources: (none)")
    if merged_env:
        lines.append("    environment variables:")
        for key, value in sorted(merged_env.items()):
            source = "[base]" if key in base_env and key not in item_env else "[item]"
            lines.append(f"      {source} {key}={value}")
    else:
        lines.append("    environment variables: (none)")
    return "\n".join(lines)


@dataclasses.dataclass
class SelectionState:
    """Carry the interactive selection results out of the item prompt.

    ``_select_context_item`` keeps returning the item name so existing callers
    and tests are unaffected; the driver chosen from the item page is reported
    through this carrier instead of changing the return type.
    """

    item: str = ""
    driver_override: str = ""


def _driver_menu_options(current_driver):
    """Return the driver candidates shown in the menu, current driver first."""
    options = []
    if current_driver:
        options.append(current_driver)
    for driver in _DRIVER_MENU_OPTIONS:
        if driver not in options:
            options.append(driver)
    return options


def _render_item_page(
    items, context_map, env_map, ignore_base_context=False, current_driver=""
):
    """Render the interactive context-item page.

    Called on first entry and again after the driver menu returns, so the user
    always sees the same page they left.
    """
    print(
        "\nMultiple context items are configured. Please select one:",
        file=sys.stderr,
    )
    for idx, item in enumerate(items, start=1):
        print(
            f"\n  {idx}. "
            f"{_format_item_config(item, context_map, env_map, ignore_base_context)}",
            file=sys.stderr,
        )

    print("\nContext Items:", file=sys.stderr)
    for idx, item in enumerate(items, start=1):
        print(f"  {idx}. {item}", file=sys.stderr)

    if current_driver:
        print(f"\nCurrent driver: {current_driver}", file=sys.stderr)
    print("  d. Select the agent driver", file=sys.stderr)
    print(flush=True)


def _select_driver(current_driver, options, timeout=10.0):
    """Prompt for a driver; return the chosen command or "" to go back.

    The choice is validated with ``_driver_exists`` immediately so an
    unresolvable driver is rejected here instead of being silently replaced by
    the later degrade-to-default path in ``main``. Empty input, ``b``, and a
    prompt timeout all return "" so the caller keeps the current driver and
    returns to the context-item page.
    """
    options = list(options)
    print("\nSelect the agent driver to launch:", file=sys.stderr)
    for idx, driver in enumerate(options, start=1):
        marker = " (current)" if driver == current_driver else ""
        print(f"  {idx}. {driver}{marker}", file=sys.stderr)
    print("  c. Custom driver command", file=sys.stderr)
    print("  b. Back to context item selection", file=sys.stderr)
    print(flush=True)

    prompt_text = (
        f"Select driver (1-{len(options)}, c: custom, b: back)"
        if options
        else "Select driver (c: custom, b: back)"
    )
    max_attempts = 100
    for _ in range(max_attempts):
        answer = _timed_prompt(prompt_text, default="b", timeout=timeout)
        if not answer or answer.lower() in ("b", "back"):
            return ""
        if answer.lower() in ("c", "custom"):
            custom = _timed_prompt(
                "Driver command", default="", timeout=timeout
            ).strip()
            if not custom:
                print(
                    "No driver command entered. Returning to the driver list.",
                    file=sys.stderr,
                )
                continue
            if not _driver_exists(custom):
                print(
                    f"Driver not found: {custom}. Please choose another driver.",
                    file=sys.stderr,
                )
                continue
            return custom
        if answer in options:
            if not _driver_exists(answer):
                print(
                    f"Driver not found: {answer}. Please choose another driver.",
                    file=sys.stderr,
                )
                continue
            return answer
        try:
            idx = int(answer)
        except ValueError:
            idx = 0
        if 1 <= idx <= len(options):
            chosen = options[idx - 1]
            if not _driver_exists(chosen):
                print(
                    f"Driver not found: {chosen}. Please choose another driver.",
                    file=sys.stderr,
                )
                continue
            return chosen
        print(
            f"Invalid selection. Please enter a number 1-{len(options)}, "
            "'c' for a custom command, or 'b' to go back.",
            file=sys.stderr,
        )

    print("Too many invalid selections. Keeping the current driver.", file=sys.stderr)
    return ""


def _select_context_item(
    context_map,
    env_map,
    timeout=10.0,
    ignore_base_context=False,
    state=None,
    current_driver="",
):
    """Select a context item based on configuration and interactivity.

    - 0 non-base items: use the base item name if present, otherwise None.
    - 1 non-base item: use it automatically.
    - 2+ non-base items: prompt interactively with a timeout; "default" is
      the default choice when configured. If the prompt times out, the
      default item is used. In non-interactive mode, "default" is used if
      present, otherwise the launcher exits with an error.

    ``ignore_base_context`` is forwarded to the item summary so the prompt
    never advertises base context sources that ``--no-base-context`` drops.

    ``state`` receives the selected item and any driver chosen from the item
    page. When it is omitted a local instance is used, so the return value
    stays the item name for every existing caller.
    """
    if state is None:
        state = SelectionState()

    items = _get_context_items(context_map)
    if len(items) <= 1:
        state.item = items[0] if items else "_"
        return state.item

    if not sys.stdin.isatty():
        if "default" in items:
            state.item = "default"
            return state.item
        print(
            "Error: Multiple context items are configured but no default is set. "
            "Use --item to select one of the following:",
            file=sys.stderr,
        )
        for item in items:
            print(f"  - {item}", file=sys.stderr)
        sys.exit(1)

    default_item = "default" if "default" in items else None
    prompt_text = (
        f"Select context item (1-{len(items)}, default: {default_item})"
        if default_item
        else f"Select context item (1-{len(items)})"
    )

    _render_item_page(
        items, context_map, env_map, ignore_base_context, current_driver
    )

    # Invalid answers are bounded separately from the loop so opening the
    # driver menu does not consume an attempt; the iteration cap is a hard
    # guard against an unbounded interactive loop.
    max_invalid = 100
    max_iterations = 1000
    invalid = 0
    for _ in range(max_iterations):
        answer = _timed_prompt(
            prompt_text, default=default_item or "", timeout=timeout
        )
        # An exact item name or a valid number always wins, so an item that is
        # literally named "d" is never shadowed by the driver command.
        if answer in items:
            state.item = answer
            return answer
        try:
            idx = int(answer)
        except ValueError:
            idx = 0
        if 1 <= idx <= len(items):
            state.item = items[idx - 1]
            return state.item
        if answer in ("d", "driver"):
            effective_driver = state.driver_override or current_driver
            chosen = _select_driver(
                effective_driver,
                _driver_menu_options(effective_driver),
                timeout=timeout,
            )
            if chosen:
                state.driver_override = chosen
                print(
                    f"[TopsailAI-Launcher] Driver selected: {chosen}",
                    file=sys.stderr,
                )
            _render_item_page(
                items,
                context_map,
                env_map,
                ignore_base_context,
                state.driver_override or current_driver,
            )
            continue
        invalid += 1
        if invalid >= max_invalid:
            break
        print(
            f"Invalid selection. Please enter a number 1-{len(items)}, "
            "an item name, or 'd' to select the agent driver.",
            file=sys.stderr,
        )

    print(
        "Too many invalid selections. Please use --item to select a context item.",
        file=sys.stderr,
    )
    sys.exit(1)

def _run_context_setup(settings_path, settings):
    """Guide the user through configuring context when it is empty."""
    print(
        "\n=== TopsailAI Launcher Context Setup ===",
        file=sys.stderr,
    )
    print(
        "No context is configured. Context files help the agent understand your project.\n",
        file=sys.stderr,
    )

    workspace = settings.get("workspace", ".")
    settings["context"] = settings.get("context") or {}
    settings["environment"] = settings.get("environment") or {}
    context_map = settings["context"]
    env_map = settings["environment"]
    if "_" not in context_map:
        context_map["_"] = []
    if "_" not in env_map:
        env_map["_"] = {"TOPSAILAI_INTERACTIVE_MODE": "1"}

    print(
        "Context files are injected into every agent run. "
        "Paths are relative to the workspace unless they start with '/'.",
        file=sys.stderr,
    )
    if _prompt_yn(
        "Would you like to add files to the '_' context now?", default=True
    ):
        context_map["_"] = _prompt_list(
            "Enter context file paths one per line (empty line to finish):"
        )

    while _prompt_yn(
        "Would you like to add another context item (e.g., 'memo', 'test')?",
        default=False,
    ):
        item_name = _prompt("Context item name")
        if not item_name or _is_base_item(item_name):
            print("Invalid item name. Skipping.", file=sys.stderr)
            continue
        context_map[item_name] = _prompt_list(
            f"Enter context file paths for '{item_name}' one per line (empty line to finish):"
        )
        if _prompt_yn(
            f"Would you like to add environment variables for '{item_name}'?",
            default=False,
        ):
            env_vars = {}
            print("Enter KEY=VALUE pairs one per line (empty line to finish):")
            while True:
                try:
                    line = input("> ").strip()
                except EOFError:
                    break
                if not line:
                    break
                if "=" not in line:
                    print(
                        f"Warning: Ignoring invalid env line (expected KEY=VALUE): {line}",
                        file=sys.stderr,
                    )
                    continue
                key, value = line.split("=", 1)
                env_vars[key.strip()] = value.strip()
            env_map[item_name] = env_vars

    try:
        import yaml
    except ImportError as exc:
        print(
            "Error: PyYAML is required. Install it via: pip install pyyaml",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc

    with open(settings_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(settings, f, sort_keys=False, allow_unicode=True)
    print(
        f"\nConfiguration saved to: {settings_path}",
        file=sys.stderr,
    )


_BUILTIN_GITIGNORE_PATTERNS = [
    ".git", ".venv", "__pycache__",
    ".log", ".db", ".env", ".env.*",
    ".tmp", ".task",
    ".DS_Store", ".cache", ".pnp",
    "node_modules", "__mocks__",
]


def _strip_gitignore_line(raw_line):
    """Strip a raw .gitignore line, dropping comments and blanks.

    Returns the cleaned pattern string, or None when the line is blank or a
    comment. Inline comments are removed but escaped \\# is preserved.
    """
    line = raw_line.rstrip("\n\r")
    cleaned = []
    escape = False
    for ch in line:
        if escape:
            cleaned.append(ch)
            escape = False
        elif ch == "\\":
            escape = True
            cleaned.append(ch)
        elif ch == "#":
            break
        else:
            cleaned.append(ch)
    line = "".join(cleaned).rstrip()
    if not line:
        return None
    return line


def _load_gitignore_patterns(workspace):
    """Load .gitignore patterns from workspace root.

    Returns a list of ``(origin_dir, pattern)`` tuples. Built-in patterns are
    rooted at ``workspace`` so they apply everywhere beneath it.
    """
    patterns = [(workspace, p) for p in _BUILTIN_GITIGNORE_PATTERNS]
    gitignore_path = os.path.join(workspace, ".gitignore")
    if not os.path.isfile(gitignore_path):
        return patterns

    with open(gitignore_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = _strip_gitignore_line(raw_line)
            if line is None:
                continue
            patterns.append((workspace, line))
    return patterns


def _load_dir_gitignore(dir_path):
    """Load patterns from a nested ``.gitignore`` in ``dir_path``.

    Returns a list of ``(dir_path, pattern)`` tuples, or an empty list when no
    ``.gitignore`` exists in ``dir_path``.
    """
    gitignore_path = os.path.join(dir_path, ".gitignore")
    if not os.path.isfile(gitignore_path):
        return []
    patterns = []
    with open(gitignore_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = _strip_gitignore_line(raw_line)
            if line is None:
                continue
            patterns.append((dir_path, line))
    return patterns


def _match_gitignore_pattern(full_path, name, is_dir, origin_dir, pattern):
    """Check if a path matches a single gitignore pattern.

    ``pattern`` originates from ``origin_dir``; the path is matched relative
    to that directory so nested ``.gitignore`` rules anchor correctly.
    """
    import fnmatch

    negation = False
    if pattern.startswith("!"):
        negation = True
        pattern = pattern[1:]

    if not pattern:
        return False, negation

    dir_only = pattern.endswith("/")
    if dir_only:
        pattern = pattern[:-1]
        if not is_dir:
            return False, negation

    pattern = pattern.replace("\\", "/")

    rel_path = os.path.relpath(full_path, origin_dir).replace("\\", "/")

    if "/" in pattern:
        # Anchored pattern: match against relative path
        if pattern.startswith("/"):
            pattern = pattern[1:]
        if fnmatch.fnmatch(rel_path, pattern):
            return True, negation
        if is_dir and fnmatch.fnmatch(rel_path, pattern + "/*"):
            return True, negation
    else:
        # Unanchored pattern: match basename anywhere
        if fnmatch.fnmatch(name, pattern):
            return True, negation

    return False, negation


def _is_ignored(full_path, name, is_dir, patterns):
    """Check if a path is ignored by gitignore patterns."""
    ignored = False
    for origin_dir, pattern in patterns:
        matched, negation = _match_gitignore_pattern(
            full_path, name, is_dir, origin_dir, pattern
        )
        if matched:
            ignored = not negation
    return ignored


def _parse_csv_names(value):
    """Split a comma-separated env value into stripped non-empty names."""
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _matches_any(name, patterns):
    """Return True if ``name`` matches any fnmatch pattern."""
    import fnmatch

    return any(fnmatch.fnmatch(name, p) for p in patterns)


def _load_scan_exclusions(extra_all=None):
    """Load scan-filter exclusions from environment variables.

    Three comma-separated variables control which names are filtered out of
    the scanned folder tree:

    - ``TOPSAILAI_CLI_SCAN_EXCLUDE``: names excluded for both files and dirs.
    - ``TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS``: directory names excluded.
    - ``TOPSAILAI_CLI_SCAN_EXCLUDE_FILES``: file names excluded.

    Values support fnmatch wildcards (e.g. ``*.log``, ``build*``).

    ``extra_all`` optionally adds more names for both files and dirs (used by
    the ``--exclude`` command-line option). CLI-provided names are merged with
    the environment-based list so both sources stay effective; duplicates and
    empty entries are dropped while the original order is preserved.
    """
    excl_all = _parse_csv_names(get_env("TOPSAILAI_CLI_SCAN_EXCLUDE"))
    excl_dirs = _parse_csv_names(get_env("TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS"))
    excl_files = _parse_csv_names(get_env("TOPSAILAI_CLI_SCAN_EXCLUDE_FILES"))
    return (_merge_exclusions(excl_all, extra_all), excl_dirs, excl_files)


def _merge_exclusions(patterns, extra):
    """Return ``patterns`` extended with ``extra`` entries, order-preserving.

    ``extra`` may be a single comma-separated string or a list of such strings
    (as produced by an argparse ``append`` option).
    """
    if isinstance(extra, (list, tuple)):
        extra_names = [n for item in extra for n in _parse_csv_names(item)]
    else:
        extra_names = _parse_csv_names(extra)

    merged = list(patterns or [])
    for name in extra_names:
        if name not in merged:
            merged.append(name)
    return merged


# Default token budget for the scanned workspace folder tree. The tree is the
# largest single contributor to the agent's first-turn context, so it must not
# grow without bound on large repositories.
# Configurable via TOPSAILAI_CLI_SCAN_MAX_TOKENS (0 or negative disables the limit).
_SCAN_DEFAULT_MAX_TOKENS = 20000
# Approximate characters per token used when tiktoken is unavailable.
_SCAN_FALLBACK_CHARS_PER_TOKEN = 4


def _resolve_scan_max_tokens():
    """Resolve the folder-tree token budget from TOPSAILAI_CLI_SCAN_MAX_TOKENS.

    Reads the variable at call time so values supplied at runtime (e.g. via
    ``self_environs``) take effect. Returns the default of 20000 when the
    variable is unset or non-numeric; a valid value of zero or less disables
    the limit and is returned as ``0``.

    Returns:
        int: Maximum tokens for the scanned tree, or 0 when unlimited.
    """
    raw = get_env("TOPSAILAI_CLI_SCAN_MAX_TOKENS") or ""
    if not raw:
        return _SCAN_DEFAULT_MAX_TOKENS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        print(
            f"[TopsailAI-Launcher] Warning: Invalid TOPSAILAI_CLI_SCAN_MAX_TOKENS "
            f"({raw!r}); using default {_SCAN_DEFAULT_MAX_TOKENS}.",
            file=sys.stderr,
        )
        return _SCAN_DEFAULT_MAX_TOKENS
    if value < 0:
        return 0
    return value


# Accepted truthy/falsy spellings for TOPSAILAI_CLI_SCAN_INCLUDE_FILES. Any other
# value warns and falls back to the folders-only default.
_SCAN_INCLUDE_FILES_TRUE = ("1", "true", "yes", "y", "on")
_SCAN_INCLUDE_FILES_FALSE = ("", "0", "false", "no", "n", "off")


def _normalize_preferred_extensions(raw):
    """Normalize a preferred-extension list from settings.yaml.

    Accepts a list of strings (or a single comma-separated string). Each entry
    is stripped, lowercased, and given a leading dot when missing so matching
    is case-insensitive and tolerant of both ``py`` and ``.py`` spellings.
    Blank entries are dropped while the original order is preserved.
    """
    if raw is None:
        return []
    if isinstance(raw, str):
        candidates = _parse_csv_names(raw)
    elif isinstance(raw, (list, tuple)):
        candidates = []
        for item in raw:
            candidates.extend(_parse_csv_names(str(item)))
    else:
        print(
            f"[TopsailAI-Launcher] Warning: 'scan.preferred_extensions' must be "
            f"a list of strings; ignoring {type(raw).__name__!r}.",
            file=sys.stderr,
        )
        return []

    normalized = []
    for name in candidates:
        value = name.strip().lower()
        if not value:
            continue
        if not value.startswith("."):
            value = "." + value
        if value not in normalized:
            normalized.append(value)
    return normalized


def _resolve_scan_settings(settings):
    """Read the optional top-level ``scan`` section from settings.yaml.

    Returns a ``(include_files, preferred_extensions)`` tuple:

    - ``include_files`` is ``True``/``False`` when ``scan.include_files`` is a
      boolean, or ``None`` when the section or key is absent so callers can
      fall back to the environment variable and then the folders-only default.
    - ``preferred_extensions`` is the normalized extension list; it is only
      meaningful while ``include_files`` is false.

    A malformed ``scan`` section or ``include_files`` value warns and is
    ignored rather than aborting the launch.
    """
    scan_section = settings.get("scan") if isinstance(settings, dict) else None
    if scan_section is None:
        return None, []
    if not isinstance(scan_section, dict):
        print(
            "[TopsailAI-Launcher] Warning: 'scan' must be a mapping; ignoring.",
            file=sys.stderr,
        )
        return None, []

    include_files = scan_section.get("include_files")
    if include_files is None:
        include_setting = None
    elif isinstance(include_files, bool):
        include_setting = include_files
    else:
        print(
            f"[TopsailAI-Launcher] Warning: 'scan.include_files' must be a "
            f"boolean; ignoring {include_files!r}.",
            file=sys.stderr,
        )
        include_setting = None

    preferred = _normalize_preferred_extensions(
        scan_section.get("preferred_extensions")
    )
    return include_setting, preferred


def _resolve_scan_include_files(cli_flag=None, environ=None, settings_flag=None):
    """Return True when the scanned tree should list files as well as folders.

    Listing every file makes the tree far larger, so folders-only is the
    default and files must be requested explicitly.

    Priority: an explicit ``--include-files`` / ``--folders-only`` flag wins,
    then ``TOPSAILAI_CLI_SCAN_INCLUDE_FILES`` read from ``environ`` (falling back to
    the process environment), then ``scan.include_files`` from settings.yaml,
    then the folders-only default.

    Args:
        cli_flag (bool|None): Value resolved from the CLI flags, or ``None``
            when neither flag was given.
        environ (dict|None): Environment mapping to read the variable from.
        settings_flag (bool|None): Value resolved from ``scan.include_files``,
            or ``None`` when the setting is absent.

    Returns:
        bool: True to list files, False to list folders only.
    """
    if cli_flag is not None:
        return bool(cli_flag)
    source = environ if environ is not None else os.environ
    raw = get_env("TOPSAILAI_CLI_SCAN_INCLUDE_FILES", environ=source)
    if raw is not None:
        value = str(raw).strip().lower()
        if value in _SCAN_INCLUDE_FILES_TRUE:
            return True
        if value in _SCAN_INCLUDE_FILES_FALSE:
            return False
        print(
            f"[TopsailAI-Launcher] Warning: Invalid TOPSAILAI_CLI_SCAN_INCLUDE_FILES "
            f"({raw!r}); using the default folders-only scan.",
            file=sys.stderr,
        )
        return False
    if settings_flag is not None:
        return bool(settings_flag)
    return False


# Preferred extensions applied when the scan is in folders-only mode and the
# user did not configure ``scan.preferred_extensions`` at all. Markdown files
# are a project's documentation surface, so they stay visible in the compact
# tree instead of disappearing with every other file.
_SCAN_DEFAULT_PREFERRED_EXTENSIONS = (".md",)


def _scan_preferred_extensions_configured(settings):
    """Return True when settings.yaml explicitly configures preferred_extensions.

    This distinguishes "the key is absent" (the built-in default applies) from
    an explicit empty list (the user opted out of every extra file), which a
    plain ``[]`` return value cannot express.
    """
    scan_section = settings.get("scan") if isinstance(settings, dict) else None
    if not isinstance(scan_section, dict):
        return False
    return "preferred_extensions" in scan_section


def _resolve_scan_preferred_extensions(settings, include_files, preferred=None):
    """Return the effective preferred-extension list for the scanned tree.

    The built-in default ``[".md"]`` applies only when both conditions hold:
    the scan is in folders-only mode and ``scan.preferred_extensions`` is
    absent from settings.yaml. An explicit value always wins, including an
    explicit empty list, which is the documented way to opt out. The default is
    irrelevant while files are listed anyway, so ``include_files`` short
    circuits to an empty list.

    Args:
        settings (dict|None): Parsed settings.yaml content.
        include_files (bool): Effective include-files mode after the CLI flag,
            environment variable, and settings priority chain.
        preferred (list|None): Already-normalized value from
            ``_resolve_scan_settings``.

    Returns:
        list: Normalized extensions to keep in folders-only mode.
    """
    if include_files:
        return []
    if _scan_preferred_extensions_configured(settings):
        return _normalize_preferred_extensions(preferred)
    return list(_SCAN_DEFAULT_PREFERRED_EXTENSIONS)


def _scan_token_counter():
    """Return a callable that counts tokens for a string.

    Prefers tiktoken through the project's ``topsailai.context.token`` helper
    so the budget matches the counting used elsewhere. The import is lazy and
    failures are tolerated: when tiktoken is unavailable, a character-based
    estimate is used instead so scanning never breaks.

    Returns:
        callable: Function mapping a string to its token count.
    """
    def _fallback(text):
        """Estimate tokens from character count when tiktoken is unusable."""
        return max(1, -(-len(text) // _SCAN_FALLBACK_CHARS_PER_TOKEN))

    try:
        # Importing the parent package may change the process working
        # directory, so the current directory is restored afterwards to keep
        # relative scan paths resolving against the caller's cwd.
        original_cwd = os.getcwd()
        try:
            import _import_topsailai  # noqa: F401  (adds the source tree to sys.path)
            from topsailai.context.token import count_tokens
        finally:
            if os.getcwd() != original_cwd:
                os.chdir(original_cwd)
    except Exception:
        return _fallback

    def _count(text):
        """Count tokens with tiktoken, falling back to an estimate on failure."""
        try:
            tokens = count_tokens(text)
        except Exception:
            return _fallback(text)
        if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens <= 0:
            return _fallback(text)
        return tokens

    return _count


class _ScanTokenBudget:
    """Token budget that bounds the scanned folder tree.

    The budget is charged one complete line at a time, which guarantees that
    emitted folder and file names are always whole. Once a line does not fit,
    ``allows`` returns False and ``stop`` becomes True so the walker abandons
    the remaining folders instead of continuing to traverse the tree.
    """

    def __init__(self, max_tokens, counter):
        """Store the budget limit and the token counting function.

        Args:
            max_tokens (int): Token ceiling; 0 or None means unlimited.
            counter (callable|None): Token counting function for one string.
        """
        self.max_tokens = max_tokens or 0
        self._counter = counter
        self.used = 0
        self.emitted = 0
        self.stop = False
        self.truncated = False

    def _tokens(self, line):
        """Return the token cost of a single tree line including its newline."""
        if not self.max_tokens:
            return 0
        return self._counter(line + "\n")

    def allows(self, line):
        """Return True when ``line`` fits the budget, charging it if so.

        When the line does not fit, the budget is marked as stopped so callers
        abandon the rest of the scan rather than skipping only that entry.
        """
        if not self.max_tokens:
            self.emitted += 1
            return True
        cost = self._tokens(line)
        if self.used + cost > self.max_tokens:
            self.truncated = True
            self.stop = True
            return False
        self.used += cost
        self.emitted += 1
        return True

    def charge(self, line):
        """Charge ``line`` unconditionally so essential headers are preserved."""
        if not self.max_tokens:
            return
        self.used += self._tokens(line)
        self.emitted += 1

    def truncation_notice(self):
        """Return a one-line notice when the tree was truncated, else ''."""
        if not self.truncated:
            return ""
        return (
            f"[... folder tree truncated at {self.max_tokens} tokens "
            f"({self.used} used, {self.emitted} entries listed); "
            f"raise TOPSAILAI_CLI_SCAN_MAX_TOKENS or exclude folders to see more]"
        )


def _scan_folder(folder, exclude_names=None, include_files=False, preferred_extensions=None):
    """Scan a specific folder and print its tree structure.

    This reuses the same scanning logic used for agent context so that the
    output is consistent with the workspace folder tree shown to the agent.

    ``exclude_names`` is an optional list of comma-separated name patterns
    (fnmatch wildcards) that are skipped for both files and directories.

    ``include_files`` defaults to False, which lists folders only; pass True to
    list files as well.

    ``preferred_extensions`` optionally lists file extensions that are kept
    even in folders-only mode (case-insensitive).
    """
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        print(f"Error: --scan target is not a directory: {folder}", file=sys.stderr)
        sys.exit(1)
    print(
        _scan_workspace_files(
            folder,
            folder,
            exclude_names=exclude_names,
            include_files=include_files,
            preferred_extensions=preferred_extensions,
        )
    )


def _matches_preferred_extension(name, extensions):
    """Return True when ``name`` ends with one of the normalized extensions.

    ``extensions`` entries are expected to be lowercase and dot-prefixed (as
    produced by ``_normalize_preferred_extensions``); the comparison is
    case-insensitive so ``README.MD`` matches ``.md``.
    """
    if not extensions:
        return False
    lowered = name.lower()
    return any(lowered.endswith(ext) for ext in extensions)


def _scan_workspace_files(
    workspace,
    project_folder=None,
    exclude_names=None,
    include_files=False,
    preferred_extensions=None,
):
    """Scan workspace and return folder structure as a tree string.

    If ``project_folder`` is provided and is a child of ``workspace`` (or
    equals it), only that folder is scanned. This lets the agent focus on the
    active project when ``TOPSAILAI_PROJECT_FOLDER`` is set.

    If ``project_folder`` is provided but lies outside ``workspace``, both
    ``workspace`` and ``project_folder`` are scanned so the agent still sees
    the full workspace context alongside the external project folder.

    ``exclude_names`` optionally adds name patterns (comma-separated strings
    or a list of them, fnmatch wildcards supported) that are skipped for both
    files and directories, on top of the ``TOPSAILAI_CLI_SCAN_EXCLUDE*`` filters.

    ``include_files`` controls which entries the tree lists. It defaults to
    False (folders only), which keeps the tree compact; pass True to list files
    as well as folders.

    ``preferred_extensions`` optionally lists file extensions (case-insensitive,
    leading dot optional) that are kept even in folders-only mode. It has no
    effect when ``include_files`` is True, because every file is already listed.

    Symbolic links are not followed: symlinked files are listed as leaf
    entries and symlinked directories are not recursed into.

    The tree is bounded by ``TOPSAILAI_CLI_SCAN_MAX_TOKENS`` (default 20000,
    shared by every scanned root). As soon as the next entry would exceed the
    budget, scanning stops there: no deeper folder is visited and no sibling is
    listed. Only complete lines are emitted, so folder and file names are never
    cut in half. A trailing notice records the truncation.
    """
    # Resolve paths before any lazy import so relative paths keep resolving
    # against the caller's working directory.
    workspace = os.path.abspath(workspace)
    if project_folder:
        project_folder = os.path.abspath(project_folder)

    preferred_extensions = _normalize_preferred_extensions(preferred_extensions)

    max_tokens = _resolve_scan_max_tokens()
    budget = _ScanTokenBudget(max_tokens, _scan_token_counter() if max_tokens else None)

    def _build_tree(scan_root):
        """Build a tree string for a single root directory."""
        scan_root = os.path.abspath(scan_root)
        patterns = _load_gitignore_patterns(scan_root)
        excl_all, excl_dirs, excl_files = _load_scan_exclusions(exclude_names)

        entries = []

        def walk(current_dir, prefix="", inherited_patterns=None):
            if budget.stop:
                return
            if inherited_patterns is None:
                inherited_patterns = []
            try:
                items = sorted(os.listdir(current_dir))
            except (PermissionError, OSError):
                return

            # Patterns that apply within this directory come from ancestors
            # plus any nested .gitignore located here.
            local_patterns = list(inherited_patterns)
            if current_dir != scan_root:
                local_patterns.extend(_load_dir_gitignore(current_dir))

            visible_items = []
            for name in items:
                # Skip hidden files and directories by default (names starting
                # with a dot). This keeps the generated context tree focused on
                # project-visible content.
                if name.startswith("."):
                    continue
                full_path = os.path.join(current_dir, name)
                is_symlink = os.path.islink(full_path)
                is_dir = os.path.isdir(full_path) and not is_symlink
                # Folders-only mode (the default) drops every non-directory
                # entry except files whose extension is in the preferred list.
                # os.path.isdir follows symlinks, so a symlinked folder stays
                # visible as a leaf entry while a symlinked file is hidden
                # unless its extension is preferred.
                if not include_files and not os.path.isdir(full_path):
                    if not _matches_preferred_extension(name, preferred_extensions):
                        continue
                if _is_ignored(full_path, name, is_dir, local_patterns):
                    continue
                # Filter out names excluded via environment variables.
                if _matches_any(name, excl_all):
                    continue
                if is_dir and _matches_any(name, excl_dirs):
                    continue
                if not is_dir and _matches_any(name, excl_files):
                    continue
                visible_items.append((name, full_path, is_dir))

            count = len(visible_items)
            for idx, (name, full_path, is_dir) in enumerate(visible_items):
                is_last = idx == count - 1
                connector = "└── " if is_last else "├── "
                line = f"{prefix}{connector}{name}"
                # Stop scanning entirely when the complete line no longer fits;
                # the budget covers whole lines only, never partial names.
                if not budget.allows(line):
                    return
                entries.append(line)
                if is_dir:
                    extension = "    " if is_last else "│   "
                    walk(full_path, prefix + extension, local_patterns)

        header = "> " + scan_root
        # The header and the root marker are always kept so the tree stays
        # attributable, and they are charged to the shared budget like any
        # other line.
        budget.charge(header)
        entries.append(header)
        budget.charge(".")
        entries.append(".")
        walk(scan_root, inherited_patterns=patterns)
        return "\n".join(entries)

    if not project_folder:
        tree = _build_tree(workspace)
    else:
        if project_folder == workspace or project_folder.startswith(workspace + os.sep):
            tree = _build_tree(project_folder)
        else:
            # Project folder is outside the workspace: include both trees.
            parts = [_build_tree(workspace)]
            if os.path.isdir(project_folder):
                parts.append(_build_tree(project_folder))
            tree = "\n\n".join(parts)

    notice = budget.truncation_notice()
    if notice:
        print(f"[TopsailAI-Launcher] Warning: {notice}", file=sys.stderr)
        tree = f"{tree}\n{notice}"
    return tree


def _driver_exists(driver):
    """Return True if the driver command is resolvable as an executable.

    The driver may include arguments (e.g. "python app.py"), so only the
    leading executable token is inspected. ``shutil.which`` resolves both
    bare command names through PATH and explicit paths.
    """
    if not driver:
        return False
    try:
        executable = shlex.split(driver)[0]
    except ValueError:
        return False
    return shutil.which(executable) is not None


def _ensure_session_id(environ):
    """Ensure both supported session-id environment variables share one value."""
    session_id = environ.get("TOPSAILAI_SESSION_ID") or environ.get("SESSION_ID")
    if not session_id:
        session_id = time.strftime("%Y%m%d%H%M%S", time.localtime())
    environ["TOPSAILAI_SESSION_ID"] = session_id
    environ["SESSION_ID"] = session_id
    return session_id


def _write_task_message_file(workspace, session_id, task):
    """Write an initial task to a unique workspace temporary file."""
    tmp_dir = os.path.join(workspace, ".tmp")
    safe_session_id = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "session")
    descriptor, path = tempfile.mkstemp(
        prefix=f"TOPSAILAI_TASK.{safe_session_id}.",
        suffix=".data",
        dir=tmp_dir,
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as task_file:
            task_file.write(task)
    except BaseException:
        _cleanup_message_file(path, "task")
        raise
    return path



def _progress_print(message, context_only=False):
    """Print a launcher progress line, keeping stdout clean in context-only mode.

    Context-only mode promises that stdout carries only the assembled context,
    so progress lines move to stderr there while normal launches keep printing
    them to stdout.
    """
    print(message, file=sys.stderr if context_only else sys.stdout)


def _emit_context_only(context_message, output_file=None):
    """Deliver the assembled context and return, without launching an agent.

    With ``output_file`` the context is written to that file as UTF-8 text; a
    relative path resolves against the caller's working directory and the parent
    directory must already exist, matching shell redirection semantics. Without
    it the context is printed to stdout. A write failure is reported on stderr
    and exits non-zero instead of leaving a partial file behind silently.
    """
    if output_file:
        path = os.path.abspath(output_file)
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(context_message)
        except OSError as exc:
            print(
                f"[TopsailAI-Launcher] Error: failed to write context file "
                f"'{path}': {exc}",
                file=sys.stderr,
            )
            sys.exit(1)
        print(f"[TopsailAI-Launcher] Context written to: {path}", file=sys.stderr)
        return
    print(context_message)


def main():
    parser = argparse.ArgumentParser(
        description="Launch AI Agent Driver based on .topsailai/settings.yaml"
    )
    parser.add_argument(
        "--session-id",
        default=None,
        help="Use this validated session identifier for the launched agent.",
    )
    parser.add_argument(
        "--env",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        dest="env_overrides",
        help=(
            "Set one environment variable for the launched driver. May be "
            "repeated. These values are applied after the base and item "
            "sections of settings.yaml, so a caller-supplied value wins over "
            "the project configuration. The identity aliases are rejected "
            "because --session-id owns them."
        ),
    )
    parser.add_argument(
        "--task",
        default=None,
        metavar="MESSAGE",
        help=(
            "Provide the initial user task to the launched agent so execution "
            "starts without waiting for manual input."
        ),
    )
    parser.add_argument(
        "--item",
        default=None,
        help=(
            "Item name defined in settings.yaml context/environment sections. "
            "If omitted, the launcher auto-selects based on context configuration."
        ),
    )
    parser.add_argument(
        "--nbc", "--no-base-context",
        action="store_true",
        dest="no_base_context",
        help=(
            "Ignore the shared base context sources configured under context._ "
            "(and the legacy context._default), and skip the automatic workspace "
            "instruction files (AGENTS.md, LEARN.md, MEMORY.md). Only the selected "
            "item's own context sources are injected. Base environment variables "
            "are still merged."
        ),
    )
    parser.add_argument(
        "--clear-opening-context",
        action="store_true",
        dest="clear_opening_context",
        help=(
            "Before launching, delete the session's leading contiguous user-observation "
            "messages so the startup context injected by this launch replaces the "
            "previous one instead of duplicating it. Requires --session-id."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="Only print the command line and environment variables that would be executed, without actually running",
    )
    parser.add_argument(
        "--subprocess",
        action="store_true",
        dest="use_subprocess",
        help="Use subprocess.run() to launch the command instead of os.system (default)",
    )
    parser.add_argument(
        "--driver",
        default=None,
        help="Override the ai_agent_driver defined in settings.yaml",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        dest="setup",
        help="Force the guided interactive setup to create .topsailai/settings.yaml when it is missing",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        dest="non_interactive",
        help=(
            "Never prompt. A missing .topsailai/settings.yaml uses the built-in "
            "default configuration, an existing configuration uses the 'default' "
            "context item when present, and any remaining ambiguity falls back to "
            "the base item '_' so an agent is always launched. Cannot be combined "
            "with --setup or --select-driver."
        ),
    )
    parser.add_argument(
        "--select-timeout",
        type=float,
        default=60.0,
        metavar="SECONDS",
        help="Timeout in seconds for interactive context selection prompts (default: 60)",
    )
    parser.add_argument(
        "--select-driver",
        action="store_true",
        dest="select_driver",
        help=(
            "Open the interactive agent-driver menu before launching, even when "
            "the context-item page is not shown. The chosen driver overrides "
            "--driver and every settings.yaml source for this run."
        ),
    )
    parser.add_argument(
        "--scan",
        default=None,
        metavar="FOLDER",
        help=(
            "Scan the specified folder and print its folder tree, then exit. "
            "Only folders are listed unless files are explicitly included."
        ),
    )
    scan_content = parser.add_mutually_exclusive_group()
    scan_content.add_argument(
        "--include-files",
        action="store_true",
        default=None,
        dest="include_files",
        help=(
            "List files as well as folders in the scanned tree. "
            "Overrides TOPSAILAI_CLI_SCAN_INCLUDE_FILES."
        ),
    )
    scan_content.add_argument(
        "--folders-only",
        action="store_false",
        dest="include_files",
        help=(
            "List only folders in the scanned tree (the default). "
            "Overrides TOPSAILAI_CLI_SCAN_INCLUDE_FILES."
        ),
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=None,
        metavar="NAMES",
        dest="exclude",
        help=(
            "Ignore these file or folder names when scanning the workspace tree. "
            "Accepts comma-separated names with fnmatch wildcards (e.g. 'build,dist,*.log'). "
            "May be repeated. Merged with TOPSAILAI_CLI_SCAN_EXCLUDE."
        ),
    )
    parser.add_argument(
        "--project-workspace",
        default=None,
        metavar="PATH",
        dest="project_workspace",
        help=(
            "Read .topsailai/settings.yaml from this project workspace instead of "
            "the current working directory, and resolve the configuration's "
            "relative paths against it."
        ),
    )
    parser.add_argument(
        "--print-context",
        action="store_true",
        dest="print_context",
        help=(
            "Assemble the context message and print it to stdout, then exit. "
            "No agent is launched: no process is spawned, no session is created "
            "and no state is written. Launcher progress lines go to stderr so "
            "stdout carries only the context."
        ),
    )
    # Retained so a session launched by an older launcher, whose environment
    # prompt command still carries this flag, keeps refreshing instead of
    # failing on an unknown argument. The launcher no longer emits it.
    parser.add_argument(
        "--context-cache",
        default=None,
        dest="context_cache",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--output-file",
        default=None,
        metavar="PATH",
        dest="output_file",
        help=(
            "Write the assembled context message to this file instead of stdout. "
            "Implies --print-context: no agent is launched."
        ),
    )
    args = parser.parse_args()
    if args.session_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", args.session_id):
        parser.error("--session-id must be a safe session identifier")
    if args.clear_opening_context and args.session_id is None:
        parser.error("--clear-opening-context requires --session-id")
    try:
        env_overrides = parse_env_overrides(args.env_overrides)
    except LaunchParameterError as error:
        parser.error(str(error))
    if args.task is not None and not args.task.strip():
        parser.error("--task must contain a non-whitespace message")
    if args.project_workspace is not None and not os.path.isdir(args.project_workspace):
        parser.error("--project-workspace must be an existing directory")
    if args.context_cache is not None:
        if not args.print_context or args.output_file is not None:
            parser.error("--context-cache requires --print-context without --output-file")
        if not os.path.isfile(args.context_cache):
            parser.error("--context-cache must be an existing regular file")
    # Context-only mode assembles the context and exits, so every option that
    # exists only to launch, prompt or mutate a session contradicts it.
    context_only = args.print_context or args.output_file is not None
    if context_only:
        for flag, value in (
            ("--setup", args.setup),
            ("--select-driver", args.select_driver),
            ("--clear-opening-context", args.clear_opening_context),
            ("--dry-run", args.dry_run),
            ("--task", args.task is not None),
            ("--scan", args.scan is not None),
        ):
            if value:
                parser.error(f"{flag} cannot be combined with --print-context/--output-file")
        # Context-only mode never prompts: it must be usable from a script.
        args.non_interactive = True
    # --non-interactive promises that no prompt is ever shown, so reject the
    # flags that exist only to open an interactive flow instead of silently
    # ignoring one of the two contradictory requests.
    if args.non_interactive and args.setup:
        parser.error("--non-interactive cannot be combined with --setup")
    if args.non_interactive and args.select_driver:
        parser.error("--non-interactive cannot be combined with --select-driver")
    # The launch base directory owns the configuration lookup. It is the
    # current working directory unless --project-workspace names another
    # project workspace.
    base_dir = _resolve_launch_base_dir(args)
    if args.context_cache is not None:
        try:
            with open(args.context_cache, "r", encoding="utf-8") as cache_file:
                cached_context = cache_file.read()
        except OSError as exc:
            print(
                f"[TopsailAI-Launcher] Error: failed to read context cache "
                f"'{args.context_cache}': {exc}",
                file=sys.stderr,
            )
            sys.exit(1)
        if not cached_context:
            print(
                f"[TopsailAI-Launcher] Error: context cache is empty: "
                f"{args.context_cache}",
                file=sys.stderr,
            )
            sys.exit(1)
        _emit_context_only(cached_context)
        return

    # Resolve the scan content mode after self_environs are applied, so a value
    # seeded from settings.yaml is honored by both --scan and the context tree.
    if args.scan is not None:
        # Honor the top-level self_environs section so scan exclusions
        # (e.g. TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS) take effect without requiring
        # the full launch flow. Silently skip when settings.yaml is absent.
        scan_settings = _load_settings_if_exists(
            os.path.join(base_dir, ".topsailai", "settings.yaml")
        )
        _apply_self_environs(scan_settings)
        _apply_env_file(scan_settings, _resolve_workspace(scan_settings, base_dir))
        scan_include_setting, scan_preferred = _resolve_scan_settings(scan_settings)
        scan_include_files = _resolve_scan_include_files(
            args.include_files, settings_flag=scan_include_setting
        )
        _scan_folder(
            args.scan,
            exclude_names=args.exclude,
            include_files=scan_include_files,
            preferred_extensions=_resolve_scan_preferred_extensions(
                scan_settings, scan_include_files, scan_preferred
            ),
        )
        return

    # 1. Locate and parse .topsailai/settings.yaml in the launch base directory
    settings_path = os.path.join(base_dir, ".topsailai", "settings.yaml")
    settings_from_default = False
    if not os.path.isfile(settings_path):
        settings, settings_from_default = _handle_missing_settings(settings_path, args)
    else:
        settings = load_yaml(settings_path)

    try:
        context_delivery_mode, context_delivery_script = _resolve_context_delivery(
            settings
        )
    except ValueError as exc:
        parser.error(str(exc))

    # Load the top-level self_environs section into the launcher's own process
    # environment as initial settings (they are not merged into the driver env).
    _apply_self_environs(settings)

    workspace = _resolve_workspace(settings, base_dir)
    # Load the optional top-level env_file files after self_environs, so an
    # inline self_environs value outranks a value from the file.
    _apply_env_file(settings, workspace)

    env_map = settings.get("environment", {}) or {}
    # Interactive selection results. The driver chosen from the item page or
    # from --select-driver is carried here so it can take precedence over every
    # settings.yaml source without changing _select_context_item's return type.
    selection = SelectionState()

    # Resolve the context item to use when --item is not provided.
    if args.item is None:
        context_map = settings.get("context", {}) or {}
        non_default_items = _get_context_items(context_map)

        if not context_map:
            # --non-interactive never offers the context-setup prompt; the
            # launch continues with the base item and no context sources.
            if args.non_interactive:
                print(
                    "[TopsailAI-Launcher] Warning: context is empty. "
                    "Continuing without context files (--non-interactive).",
                    file=sys.stderr,
                )
            elif sys.stdin.isatty():
                if _timed_prompt_yn(
                    "No context is configured. Would you like to configure context now?",
                    default=True,
                    timeout=args.select_timeout,
                ):
                    _run_context_setup(settings_path, settings)
                    settings = load_yaml(settings_path)
                    context_map = settings.get("context", {}) or {}
                    non_default_items = _get_context_items(context_map)
            else:
                print(
                    "[TopsailAI-Launcher] Warning: context is empty. "
                    "Continuing without context files.",
                    file=sys.stderr,
                )

        # Provisional driver shown on the item page. The item-specific
        # environment cannot be included yet because the item is not chosen.
        provisional_driver = (
            args.driver
            or _get_base_env(env_map).get("TOPSAILAI_AGENT_DRIVER")
            or settings.get("ai_agent_driver", "")
            or os.getenv("TOPSAILAI_AGENT_DRIVER", "")
        )

        if settings_from_default:
            args.item = "_"
        elif args.non_interactive:
            # No prompt is allowed, so resolve the item deterministically and
            # warn when the choice had to fall back to the base item.
            args.item, used_fallback = _resolve_non_interactive_item(
                non_default_items
            )
            if used_fallback:
                print(
                    "[TopsailAI-Launcher] Warning: multiple context items are "
                    f"configured ({', '.join(non_default_items)}) and none is "
                    "'default'. Using the base item '_' (--non-interactive). "
                    "Pass --item to choose one explicitly.",
                    file=sys.stderr,
                )
        elif len(non_default_items) <= 1:
            args.item = non_default_items[0] if non_default_items else "_"
        else:
            args.item = _select_context_item(
                context_map,
                env_map,
                timeout=args.select_timeout,
                ignore_base_context=args.no_base_context,
                state=selection,
                current_driver=provisional_driver,
            )

    # Resolve driver with the following priority:
    # 1. Driver chosen from the interactive menu (item page or --select-driver)
    # 2. --driver CLI argument
    # 3. TOPSAILAI_AGENT_DRIVER from settings.environment (item-specific or base)
    # 4. ai_agent_driver from settings.yaml
    # 5. TOPSAILAI_AGENT_DRIVER from the OS environment
    base_env = _get_base_env(env_map)
    item_env = env_map.get(args.item, {}) if not _is_base_item(args.item) else {}
    settings_env_driver = item_env.get(
        "TOPSAILAI_AGENT_DRIVER"
    ) or base_env.get("TOPSAILAI_AGENT_DRIVER")

    # --select-driver opens the driver menu even when the context-item page was
    # not shown (zero or one non-base item, or the built-in default settings).
    if args.select_driver and not selection.driver_override:
        if sys.stdin.isatty():
            effective_driver = (
                args.driver
                or settings_env_driver
                or settings.get("ai_agent_driver", "")
                or os.getenv("TOPSAILAI_AGENT_DRIVER", "")
            )
            chosen = _select_driver(
                effective_driver,
                _driver_menu_options(effective_driver),
                timeout=args.select_timeout,
            )
            if chosen:
                selection.driver_override = chosen
                print(
                    f"[TopsailAI-Launcher] Driver selected: {chosen}",
                    file=sys.stderr,
                )
        else:
            print(
                "[TopsailAI-Launcher] Warning: --select-driver ignored because "
                "stdin is not a terminal. Using the resolved driver.",
                file=sys.stderr,
            )

    ai_agent_driver = (
        selection.driver_override
        or args.driver
        or settings_env_driver
        or settings.get("ai_agent_driver", "")
        or os.getenv("TOPSAILAI_AGENT_DRIVER", "")
    )

    # If the resolved driver does not exist, degrade to the default driver so
    # the launcher can still start an agent instead of failing outright.
    if ai_agent_driver and not context_only and not _driver_exists(ai_agent_driver):
        fallback = DEFAULT_CONFIG["ai_agent_driver"]
        print(
            f"[TopsailAI-Launcher] Warning: driver '{ai_agent_driver}' not found. "
            f"Degrading to '{fallback}'.",
            file=sys.stderr,
        )
        ai_agent_driver = fallback

    context_map = settings.get("context", {}) or {}

    # Context-only mode never launches a driver, so a missing driver definition
    # must not block printing the context.
    if not ai_agent_driver and not context_only:
        print("Error: 'ai_agent_driver' is not defined in settings.yaml", file=sys.stderr)
        sys.exit(1)

    item_name = args.item
    _progress_print(f"[TopsailAI-Launcher] Context item: {item_name}", context_only)

    # 2. Assemble context: base items first, then the specified item.
    # --no-base-context drops the shared "_"/"_default" sources so only the
    # selected item's own sources are injected.
    base_context = _resolve_base_context(context_map, args.no_base_context)
    item_context = context_map.get(item_name, []) if not _is_base_item(item_name) else []

    if not _is_base_item(item_name) and item_name not in context_map:
        print(f"Error: Item '{item_name}' not found in context section", file=sys.stderr)
        print("\n", file=sys.stderr)
        print_available_items(context_map)
        sys.exit(1)

    if args.no_base_context:
        _progress_print(
            "[TopsailAI-Launcher] Base context ignored (--no-base-context): "
            f"{len(_get_base_context(context_map))} base source(s) skipped.",
            context_only,
        )

    merged_context = list(base_context)
    merged_context.extend(item_context)

    # Resolve TOPSAILAI_PROJECT_FOLDER before context assembly so the automatic
    # workspace instruction files can be discovered in the active project too.
    project_folder = _resolve_project_folder(env_map, item_name, base_dir)

    # Normalize sources and resolve relative file paths against workspace.
    normalized_context = []
    for ctx in merged_context:
        source = _normalize_context_source(ctx, workspace)
        if source.type == "file" and not os.path.isabs(source.value):
            source = dataclasses.replace(
                source, value=os.path.join(workspace, source.value)
            )
        normalized_context.append(source)

    # 2.1 Inject AGENTS.md / LEARN.md / MEMORY.md when they exist in the
    # workspace (or the project folder) and are not already configured in
    # settings.yaml. They belong to the default context, so --no-base-context
    # suppresses them together with the shared base sources.
    if args.no_base_context:
        auto_context = []
    else:
        normalized_context, auto_context = _merge_auto_context_sources(
            normalized_context, workspace, project_folder
        )
        if auto_context:
            _progress_print(
                "[TopsailAI-Launcher] Auto context files: "
                + ", ".join(source.value for source in auto_context),
                context_only,
            )

    # 2.5 Read context source contents and format them (skipped in dry-run mode
    # so commands are not actually executed).
    if args.dry_run:
        context_content = ""
    else:
        context_content = _read_context_blocks(normalized_context, workspace)
    # 3. Assemble environment variables: system env <- base <- item <- caller
    # (each later source overrides the former). A caller-supplied value is
    # applied last so it is deterministic regardless of the target project's
    # settings.yaml, which is the whole point of the --env option.
    base_env = _get_base_env(env_map)
    item_env = env_map.get(item_name, {}) if not _is_base_item(item_name) else {}

    os.environ["TOPSAILAI_PROJECT_WORKSPACE"] = workspace

    merged_env = os.environ.copy()
    merged_env.update(base_env)
    merged_env.update(item_env)
    merged_env.update(env_overrides)
    # Set after caller overrides so callers cannot forge settings ownership.
    # The manifest carries variable names only and never includes their values.
    merged_env[_MANAGER_SETTINGS_ENV_MANIFEST] = (
        _build_manager_settings_env_manifest(base_env, item_env)
    )
    # Keep the child environment consistent with the driver actually launched.
    # Without this, an interactive override would start the chosen driver while
    # the child still advertised the overridden TOPSAILAI_AGENT_DRIVER value.
    # The driver override is the one value that outranks a caller-supplied one,
    # because the child must describe the driver that is really running.
    if selection.driver_override:
        merged_env["TOPSAILAI_AGENT_DRIVER"] = selection.driver_override
    if "TOPSAILAI_AGENT_DRIVER" in env_overrides:
        # A caller may name this variable, but the child must advertise the
        # driver that is really running, so the resolved driver wins over the
        # caller's value instead of letting the child describe another driver.
        merged_env["TOPSAILAI_AGENT_DRIVER"] = ai_agent_driver
    # Context-only mode never creates a session, so it must not mint a session
    # id either: the id is a launch side effect and would leak into the caller's
    # environment for a run that launches nothing.
    session_id = "" if context_only else _ensure_session_id(merged_env)
    if args.session_id is not None:
        session_id = args.session_id
        merged_env["TOPSAILAI_SESSION_ID"] = session_id
        merged_env["SESSION_ID"] = session_id
        os.environ["TOPSAILAI_SESSION_ID"] = session_id
        os.environ["SESSION_ID"] = session_id

    # 3.4 A resume replaces the session's opening observation instead of
    # duplicating it: delete the persisted leading contiguous user-observation
    # span before the fresh startup context is injected below. The child runs
    # with the merged environment so it sees the same context history managers
    # as the agent it precedes. A failure aborts the launch: launching without
    # the clear would duplicate the context.
    if args.clear_opening_context and not args.dry_run:
        clear_result = subprocess.run(
            ["topsailai_session_clear_opening_context", "-s", session_id, "--json"],
            env=merged_env,
            cwd=workspace,
            capture_output=True,
            text=True,
        )
        if clear_result.returncode != 0:
            print(
                "[TopsailAI-Launcher] Error: failed to clear opening context: "
                f"{clear_result.stderr.strip() or clear_result.stdout.strip()}",
                file=sys.stderr,
            )
            sys.exit(1)
        print(
            "[TopsailAI-Launcher] Opening context cleared: "
            f"{clear_result.stdout.strip()}"
        )

    # 3.5 Append context file contents and workspace folder structure to
    # TOPSAILAI_CONTEXT_USER_MESSAGE. When TOPSAILAI_PROJECT_FOLDER is set
    # (either in the OS environment or in the merged environment), restrict
    # the scanned folder tree to that project folder. The value was already
    # resolved above for automatic context discovery, so it is reused here
    # instead of being recomputed from a different source order.
    original_user_message = merged_env.get("TOPSAILAI_CONTEXT_USER_MESSAGE", "")
    if project_folder:
        merged_env["TOPSAILAI_PROJECT_FOLDER"] = project_folder
        os.environ["TOPSAILAI_PROJECT_FOLDER"] = project_folder
    # Resolve whether the scanned tree lists files as well as folders. The CLI
    # flag wins, then TOPSAILAI_CLI_SCAN_INCLUDE_FILES from the merged environment,
    # then scan.include_files from settings.yaml; the default lists folders
    # only. scan.preferred_extensions adds selected files in folders-only mode,
    # and defaults to [".md"] when the key is absent.
    scan_include_setting, scan_preferred = _resolve_scan_settings(settings)
    include_files = _resolve_scan_include_files(
        args.include_files, merged_env, settings_flag=scan_include_setting
    )
    folder_structure = _scan_workspace_files(
        workspace,
        project_folder,
        exclude_names=args.exclude,
        include_files=include_files,
        preferred_extensions=_resolve_scan_preferred_extensions(
            settings, include_files, scan_preferred
        ),
    )
    message_parts = []
    if context_content:
        message_parts.append(context_content)
    if folder_structure:
        message_parts.append(f"# Workspace Folder Structure\n{folder_structure}")

    if original_user_message:
        if message_parts:
            context_message = (
                f"{original_user_message}\n\n---\n\n"
                + "\n\n---\n\n".join(message_parts)
            )
        else:
            context_message = original_user_message
    else:
        context_message = "\n\n---\n\n".join(message_parts)
    # Context-only mode stops here: the context is assembled and delivered, and
    # no launch side effect runs afterwards (no .tmp reset, no message file, no
    # session id, no token count subprocess, no driver process).
    if context_only:
        _emit_context_only(context_message, args.output_file)
        return
    # Reset the workspace temporary directory so each fresh launch starts with a
    # clean .tmp/ folder. A resume keeps the existing .tmp/ contents: the session
    # is long-lived and its .tmp/ files may still be referenced by the running
    # conversation, so the age-based cleanup must not run on a resume.
    if not args.clear_opening_context:
        _reset_tmp_dir(workspace)

    # Write large context messages to files to avoid environment-size limits.
    # Static delivery passes the file as the opening user observation. Dynamic
    # delivery exposes a command that re-assembles the context into the
    # Environment system prompt on every refresh, so a source change made after
    # the launch reaches the model at the next refresh point. The file written
    # here is only used for the launch-time token count and is removed when the
    # driver exits.
    global _CONTEXT_MESSAGE_FILE, _TASK_MESSAGE_FILE
    _CONTEXT_MESSAGE_FILE = None
    _TASK_MESSAGE_FILE = None
    if context_message:
        tmp_dir = os.path.join(workspace, ".tmp")
        timestamp = time.strftime("%Y%m%d%H%M%S", time.localtime())
        _CONTEXT_MESSAGE_FILE = os.path.join(
            tmp_dir, f"TOPSAILAI_CONTEXT_USER_MESSAGE.{timestamp}.data"
        )
        with open(_CONTEXT_MESSAGE_FILE, "w", encoding="utf-8") as f:
            f.write(context_message)

    if context_delivery_mode == _CONTEXT_DELIVERY_DYNAMIC:
        merged_env["TOPSAILAI_CONTEXT_USER_MESSAGE"] = ""
        merged_env["TOPSAILAI_CONTEXT_ITEM"] = item_name
        if _CONTEXT_MESSAGE_FILE:
            dynamic_command = _build_dynamic_context_command(
                context_delivery_script,
                base_dir,
                item_name,
                no_base_context=args.no_base_context,
            )
            merged_env["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"] = dynamic_command
            if not _is_default_context_delivery_script(context_delivery_script):
                # A custom script owns its own arguments, so the workspace and
                # item reach it through the environment. The command tool
                # builds a whitelist environment, so both names must be listed
                # in TOPSAILAI_CMD_ENV_KEYS for the script to see them.
                merged_env["TOPSAILAI_CMD_ENV_KEYS"] = _extend_cmd_env_keys(
                    merged_env.get("TOPSAILAI_CMD_ENV_KEYS", ""),
                    ("TOPSAILAI_PROJECT_WORKSPACE", "TOPSAILAI_CONTEXT_ITEM"),
                )
            if not args.dry_run:
                _warn_if_dynamic_context_empty(
                    dynamic_command,
                    workspace,
                    _dynamic_command_env(merged_env),
                )
        else:
            merged_env["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"] = ""
            if not args.dry_run:
                _warn_if_dynamic_context_empty("", workspace, {})
    elif _CONTEXT_MESSAGE_FILE:
        merged_env["TOPSAILAI_CONTEXT_USER_MESSAGE"] = _CONTEXT_MESSAGE_FILE
    else:
        merged_env["TOPSAILAI_CONTEXT_USER_MESSAGE"] = ""

    if args.task is not None:
        if args.dry_run:
            merged_env["TOPSAILAI_TASK"] = "<configured by --task>"
        else:
            _TASK_MESSAGE_FILE = _write_task_message_file(
                workspace, session_id, args.task
            )
            merged_env["TOPSAILAI_TASK"] = _TASK_MESSAGE_FILE

    # 4. Assemble command line: ai_agent_driver only (context is passed via env)
    driver_parts = shlex.split(ai_agent_driver)
    cmd = driver_parts

    # 5. Print execution info
    print(f"[TopsailAI-Launcher] Command: {' '.join(cmd)}")
    print(f"[TopsailAI-Launcher] Workspace: {workspace}")
    print(f"[TopsailAI-Launcher] Session ID: {session_id}")
    if args.task is not None:
        print(
            "[TopsailAI-Launcher] Initial task: configured "
            f"({len(args.task)} characters)"
        )
    print(
        f"[TopsailAI-Launcher] Merged env keys: {sorted(set(list(base_env.keys()) + list(item_env.keys())))}"
    )

    # 5.1 Print context token count using topsailai_count_tokens.
    # This is informational only; failures are intentionally ignored.
    if _CONTEXT_MESSAGE_FILE:
        try:
            token_count = subprocess.check_output(
                ["topsailai_count_tokens", _CONTEXT_MESSAGE_FILE],
                text=True,
                timeout=30,
            ).strip()
            print(
                f"[TopsailAI-Launcher] Context token count: {token_count}"
            )
        except Exception as exc:
            print(
                f"[TopsailAI-Launcher] Warning: Failed to count context tokens: {exc}",
                file=sys.stderr,
            )

    # In dry-run mode, only print the details and exit without execution
    if args.dry_run:
        print("\n--- Dry Run Mode (no actual execution) ---")
        print(f"\nCommand line:\n  {' '.join(shlex.quote(c) for c in cmd)}")
        print(f"\nWorking directory:\n  {workspace}")
        if args.no_base_context:
            print("\nContext sources (selected item only; base ignored):")
        else:
            print("\nContext sources (base + selected item + auto workspace files):")
        if auto_context:
            print(
                "  auto: "
                + ", ".join(os.path.basename(source.value) for source in auto_context)
            )
        if normalized_context:
            for source in normalized_context:
                if source.type == "command":
                    label = source.label or source.value
                    shell_str = "true" if source.shell else "false"
                    print(
                        f"  [command] {label}\n"
                        f"    command: {source.value}\n"
                        f"    shell: {shell_str}, timeout: {source.timeout}s, "
                        f"on_error: {source.on_error}"
                    )
                elif source.type == "skill":
                    print(f"  [skill] {source.label or source.value}")
                else:
                    print(f"  [file] {source.value}")
        else:
            print("  (none)")
        print("\nEnvironment variables (merged from base, item and caller):")
        config_env_keys = set(base_env) | set(item_env) | set(env_overrides)
        if args.task is not None:
            config_env_keys.add("TOPSAILAI_TASK")
        for key in sorted(config_env_keys):
            if key == "TOPSAILAI_TASK" or key in env_overrides:
                # A caller-supplied value is redacted like the task text: the
                # preview names what will be set without disclosing a value the
                # caller may have supplied as a credential.
                value = "<configured>"
            else:
                value = merged_env.get(key, "")
            print(f"  {key}={value}")
        sys.exit(0)

    # Refuse the launch when the machine has too little memory left for a new
    # agent. Context-only output and the dry-run preview returned above, so
    # inspecting what would be launched is never refused.
    refusal = check_launch_memory()
    if refusal:
        print(refusal, file=sys.stderr)
        sys.exit(1)

    try:
        if args.use_subprocess:
            # Optional: subprocess.run mode (inherit stdin/stdout/stderr for interactive and real-time output)
            print("[TopsailAI-Launcher] Subprocess mode (--subprocess)")
            result = subprocess.run(
                cmd,
                env=merged_env,
                stdin=sys.stdin,
                stdout=sys.stdout,
                stderr=sys.stderr,
                cwd=workspace,
            )
            exit_code = result.returncode
        else:
            # Default: os.system mode - set environment variables via os.environ,
            # then launch the driver directly without changing directory.
            for key, val in merged_env.items():
                os.environ[key] = str(val)

            cmd_str = ' '.join(shlex.quote(c) for c in cmd)

            print("[TopsailAI-Launcher] Default os.system mode")
            print(f"[TopsailAI-Launcher] Shell command: {cmd_str}")
            ret = os.system(cmd_str)
            # Convert wait-status to exit code (Python 3.9+)
            if hasattr(os, 'waitstatus_to_exitcode'):
                exit_code = os.waitstatus_to_exitcode(ret)
            elif os.name == 'posix':
                exit_code = os.WEXITSTATUS(ret) if os.WIFEXITED(ret) else 1
            else:
                exit_code = ret

        if exit_code == 0:
            print(f"[TopsailAI-Launcher] Task completed successfully, exit code: {exit_code}")
        else:
            print(f"[TopsailAI-Launcher] Task failed, exit code: {exit_code}")
    finally:
        # Clean up launcher-owned startup message files after the driver exits.
        _cleanup_message_files()

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
