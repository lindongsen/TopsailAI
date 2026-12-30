#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Send control messages to running TopsailAI sessions through UDS.

This script connects to a session's Unix Domain Socket control channel and
sends a raw action string. The protocol is JSONL-over-UDS using the
ControlRequest format:

    {"request_id": "...", "action": "...", "payload": {...}}

When --session_id and/or --pid are omitted, the script scans
{TOPSAILAI_HOME}/workspace/task/ for files matching
``{session_id}.{pid}.session.stdout`` or
``{session_id}.{pid}[.{other}].task.stdout`` and derives the control socket
path(s) from each match.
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
import re
import sys
from typing import Any, Callable, List, Optional, Tuple

import _import_topsailai  # noqa: F401

from cli_topsailai.colors import Colors, colored
from cli_topsailai.log_files import parse_stdout_filename
from cli_topsailai.process_liveness import ProcessState, pid_state
from cli_topsailai.runtime_control import (
    build_socket_path, get_control_actions, send_control_request,
)
from topsailai.workspace.control_channel.transport import is_socket_live
from topsailai.workspace.folder_constants import (
    FOLDER_WORKSPACE_TASK,
)


CONTROL_ACTIONS = get_control_actions()

#: Actions that only observe the target and change no state.
#:
#: Broadcast authorization is a property of the action's effect, not of its
#: name. These actions are harmless when they reach every socket, so they
#: keep working untargeted. Every other registered action changes state and is
#: therefore classified as mutating by exclusion, so a newly added action is
#: guarded without anyone remembering to extend a second list.
READ_ONLY_ACTIONS = (
    "get_agent_stats",
    "get_llm_request_stats",
    "get_runtime_messages",
    "get_session_messages",
    "heartbeat",
)

#: Actions that change state and must not fan out without authorization.
MUTATING_ACTIONS = tuple(
    action for action in CONTROL_ACTIONS if action not in READ_ONLY_ACTIONS
)

#: Actions this CLI refuses to send without ``--yes``.
#:
#: This is a different axis from the effect classification above: it records
#: which actions are destructive enough that a person must confirm them at the
#: surface they operate, not which actions change state. The confirmation is
#: entirely local. ``--yes`` authorizes the send and adds nothing to the payload,
#: because the control handler accepts no parameters: reaching it is the
#: authorization, and the socket is a privileged local channel. An action that
#: changes state without being listed here is authorized by naming a target or by
#: ``--all``, not by ``--yes``.
CONFIRMABLE_ACTIONS = ("stop",)


def _endpoint_is_reachable(socket_path: str, pid: Optional[str]) -> bool:
    """Return whether a discovered endpoint is worth a connection attempt.

    A socket file outlives its owner: it survives a crash, a ``SIGKILL`` and an
    ``os._exit``, so its existence says nothing about whether a server is
    listening. A missing file is still excluded, because no server can be
    reached through a path that does not exist.

    When the file exists but the probe fails, the endpoint is kept if the owning
    process is alive or cannot be classified: a probe can miss a server that is
    between ``bind()`` and ``listen()``, and dropping a live session is worse
    than one wasted connect. Only a failed probe together with a provably dead
    owner removes the candidate.
    """
    if not os.path.exists(socket_path):
        return False
    if is_socket_live(socket_path):
        return True
    try:
        owner_pid: Optional[int] = int(pid) if pid is not None else None
    except (TypeError, ValueError):
        return True
    return pid_state(owner_pid) is not ProcessState.DEAD


def _discover(
    task_folder: str,
    session_id: Optional[str] = None,
    pid: Optional[str] = None,
    probe: Optional[Callable[[str, Optional[str]], bool]] = None,
) -> Tuple[List[str], int, int]:
    """Discover reachable control endpoints and report what was filtered.

    Returns:
        ``(targets, matched, unreachable)``. ``matched`` counts stdout files
        that passed the identity filters, and ``unreachable`` counts those
        dropped because their endpoint is provably gone. The two counts let a
        caller distinguish "nothing matched" from "matched, but every endpoint
        is dead", which need different operator responses.
    """
    reachable = probe or _endpoint_is_reachable
    targets: List[Tuple[str, float]] = []
    matched = 0
    unreachable = 0
    if not os.path.isdir(task_folder):
        return [], matched, unreachable

    for entry in os.listdir(task_folder):
        if not (entry.endswith(".session.stdout") or entry.endswith(".task.stdout")):
            continue
        stdout_path = os.path.join(task_folder, entry)
        if not os.path.isfile(stdout_path):
            continue

        sid, spid = parse_stdout_filename(entry)
        if sid is None or spid is None:
            continue
        if session_id is not None and sid != session_id:
            continue
        if pid is not None and spid != pid:
            continue

        matched += 1
        socket_path = build_socket_path(task_folder, sid, spid)
        if not reachable(socket_path, spid):
            unreachable += 1
            continue

        try:
            mtime = os.path.getmtime(stdout_path)
        except OSError:
            continue

        targets.append((socket_path, mtime))

    targets.sort(key=lambda x: x[1], reverse=True)
    return [socket_path for socket_path, _ in targets], matched, unreachable


def discover_socket_paths(
    task_folder: str,
    session_id: Optional[str] = None,
    pid: Optional[str] = None,
) -> List[str]:
    """Discover control socket paths from stdout files in the task directory.

    Args:
        task_folder: Directory containing session/task stdout files.
        session_id: If provided, only match stdout files for this session.
        pid: If provided, only match stdout files for this PID.

    Returns:
        Sorted list of socket paths for each matching stdout file. The list is
        sorted by stdout file mtime descending so the most recently active
        session/task comes first. A socket whose file exists but whose owner is
        provably gone is excluded, so a stale endpoint is never reported as a
        target.
    """
    targets, _matched, _unreachable = _discover(task_folder, session_id, pid)
    return targets


_ANSI_ESCAPE_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _sanitize_text(text: str) -> str:
    """Strip ANSI escapes and control characters except newline and tab.

    Control responses originate from the agent process, so a result may carry
    terminal escape sequences. Removing them keeps a human-readable block from
    clearing or recoloring the terminal.
    """
    return _CONTROL_CHAR_RE.sub("", _ANSI_ESCAPE_RE.sub("", text))


def _is_empty_result(result: Any) -> bool:
    """Report whether a result carries nothing worth printing.

    Only an empty result may be hidden; every non-empty result is printed
    regardless of the response status.
    """
    if result is None:
        return True
    if isinstance(result, str):
        return not result.strip()
    if isinstance(result, (dict, list, tuple, set)):
        return len(result) == 0
    return False


def _render_result(result: Any) -> str:
    """Render a non-empty result, preserving real newlines in strings.

    A string result is printed verbatim so instruction help output keeps its
    own indentation and separator widths. Structured results are rendered as
    indented JSON, which is already multi-line.
    """
    if isinstance(result, str):
        return _sanitize_text(result)
    if isinstance(result, (dict, list)):
        return _sanitize_text(json.dumps(result, ensure_ascii=False, indent=2))
    return _sanitize_text(str(result))


def _color_enabled() -> bool:
    """Enable color only on a TTY with NO_COLOR unset."""
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _paint(text: str, color: str, enabled: bool) -> str:
    """Apply a color only when color output is enabled."""
    return colored(text, color=color) if enabled else text


def format_human_response(response: dict, color: Optional[bool] = None) -> str:
    """Format a control response as readable text.

    A non-empty ``result`` is always printed, whatever the status; only an
    empty result is omitted. ``color`` overrides TTY detection when given.
    """
    if not isinstance(response, dict):
        return _sanitize_text(str(response))
    enabled = _color_enabled() if color is None else color
    status = response.get("status", "unknown")
    request_id = _sanitize_text(str(response.get("request_id", "")))
    status_color = {"ok": Colors.GREEN, "error": Colors.RED}.get(status, Colors.YELLOW)
    lines = [
        f"{_paint('status:', Colors.GRAY, enabled)} "
        f"{_paint(str(status), status_color, enabled)}    "
        f"{_paint('request_id:', Colors.GRAY, enabled)} {request_id}"
    ]
    error = response.get("error")
    if error not in (None, ""):
        lines.append(
            f"{_paint('error:', Colors.GRAY, enabled)} {_sanitize_text(str(error))}"
        )
    result = response.get("result")
    if not _is_empty_result(result):
        lines.append("")
        lines.append(_render_result(result))
    return "\n".join(lines)


def _socket_override(value: Optional[str]) -> Optional[str]:
    """Normalize a ``--socket-path`` value into one meaning for every caller.

    The broadcast guard decides whether a request is targeted and the dispatcher
    decides whether to skip discovery, so both must agree about the same value.
    A blank value is rejected here instead of being read as "no override": an
    empty string is usually an unset shell variable, and treating it as absent
    would turn a request the caller believed was targeted into a broadcast to
    every discovered session.

    Args:
        value: The raw ``--socket-path`` argument, or ``None`` when omitted.

    Returns:
        ``None`` when the option was omitted, otherwise the path unchanged.

    Raises:
        SystemExit: when the option was supplied but is blank.
    """
    if value is None:
        return None
    if not value.strip():
        print(
            "[ERROR] --socket-path must be a non-empty path. A blank value "
            "would otherwise be read as no override and broadcast to every "
            "discovered session.",
            file=sys.stderr,
        )
        sys.exit(1)
    return value


def get_params() -> dict:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Send control messages to running TopsailAI sessions through UDS."
    )
    parser.add_argument(
        "-s",
        "--session_id",
        dest="session_id",
        type=str,
        default=None,
        help="Target session ID. If omitted, all sessions are scanned.",
    )
    parser.add_argument(
        "-p",
        "--pid",
        dest="pid",
        type=str,
        default=None,
        help="Target process ID. If omitted, all PIDs are scanned.",
    )
    parser.add_argument(
        "-c",
        "--command",
        dest="command",
        type=str,
        required=True,
        choices=CONTROL_ACTIONS,
        help=f"Control action name to send. Supported actions: {', '.join(CONTROL_ACTIONS)}.",
    )
    parser.add_argument(
        "-a",
        "--args",
        dest="args",
        type=str,
        default="{}",
        help='JSON string payload for the action. Default "{}".',
    )
    parser.add_argument(
        "--socket-path",
        dest="socket_path",
        type=str,
        default=None,
        help="Override the UDS socket path. When set, --session_id and --pid are ignored.",
    )
    parser.add_argument(
        "--timeout",
        dest="timeout",
        type=float,
        default=5.0,
        help="Socket connection timeout in seconds. Default 5.0.",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=False,
        help=(
            "Print the raw server response as JSON instead of readable text. "
            "Use this for scripts; the default output is for humans."
        ),
    )
    parser.add_argument(
        "--yes",
        dest="yes",
        action="store_true",
        default=False,
        help=(
            "Confirm a destructive action. Only 'stop' requires it: without "
            "--yes a stop request is a dry run that reports the target and "
            "terminates nothing. The confirmation is local to this command and "
            "adds nothing to the payload."
        ),
    )
    parser.add_argument(
        "--all",
        dest="all_targets",
        action="store_true",
        default=False,
        help=(
            "Authorize a broadcast to every discovered target. Required when "
            "--session_id, --pid and --socket-path are all omitted and the "
            "action changes state, because that combination would otherwise "
            "reach every agent on the host. Read-only actions "
            f"({', '.join(READ_ONLY_ACTIONS)}) need no --all. Mutually "
            "exclusive with those three targeting options."
        ),
    )

    args = parser.parse_args()

    args_value = args.args.strip()
    if not args_value:
        args_value = "{}"
    try:
        payload = json.loads(args_value)
    except json.JSONDecodeError as e:
        print(f"[ERROR] Invalid --args JSON {args_value!r}: {e}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(payload, dict):
        print(f"[ERROR] --args must be a JSON object, got {args_value!r}.", file=sys.stderr)
        sys.exit(1)

    payload = _apply_confirmation(args.command, payload, args.yes)
    socket_path = _socket_override(args.socket_path)
    dry_run = args.command in CONFIRMABLE_ACTIONS and not args.yes
    _guard_broadcast(
        args.command,
        dry_run,
        args.all_targets,
        args.session_id,
        args.pid,
        socket_path,
    )

    return {
        "session_id": args.session_id,
        "pid": args.pid,
        "command": args.command,
        "payload": payload,
        "socket_path": socket_path,
        "timeout": args.timeout,
        "json_output": args.json_output,
        "all_targets": args.all_targets,
        "dry_run": dry_run,
    }


def _apply_confirmation(command: str, payload: dict, yes: bool) -> dict:
    """Authorize a destructive action locally, without touching the payload.

    ``--yes`` is a gate on this command, not a protocol field. The control
    handler for ``stop`` accepts no parameters at all, so a confirmation key
    would be rejected as an invalid payload; the human-facing confirmation
    belongs to the surface a person operates, which is this CLI.

    ``--yes`` is deliberately not a silent no-op for other actions: a caller
    that passes a confirmation flag and sees a successful response would believe
    the action was confirmed. An unsupported combination therefore fails loudly
    instead of being ignored.

    Args:
        command: The control action being sent.
        payload: The parsed ``--args`` object.
        yes: Whether ``--yes`` was passed.

    Returns:
        The payload unchanged. This function never adds a key.

    Raises:
        SystemExit: when ``--yes`` is used with an action that has no
            confirmation step, or when ``--args`` still carries the retired
            ``confirm`` key.
    """
    if not yes:
        return payload

    if command not in CONFIRMABLE_ACTIONS:
        print(
            f"[ERROR] --yes is only supported for: {', '.join(CONFIRMABLE_ACTIONS)}. "
            f"Action {command!r} has no confirmation step.",
            file=sys.stderr,
        )
        sys.exit(1)

    if "confirm" in payload:
        print(
            "[ERROR] --args must not carry 'confirm'. The control handler "
            "accepts no payload keys; --yes is the confirmation and it is "
            "applied locally.",
            file=sys.stderr,
        )
        sys.exit(1)

    return payload


def _guard_broadcast(
    command: str,
    dry_run: bool,
    all_targets: bool,
    session_id: Optional[str],
    pid: Optional[str],
    socket_path: Optional[str],
) -> None:
    """Refuse an unauthorized broadcast before any socket is opened.

    Broadcast is a separate axis from confirmation. ``--yes`` states *what* the
    action does; whether it reaches one target or every target is decided by the
    targeting options. Omitting ``--session_id``, ``--pid`` and ``--socket-path``
    makes discovery return every socket on the host, so any state-changing
    action without a target would reach every agent at once. That combination
    therefore requires ``--all``.

    The rule is keyed on the action's effect rather than on its name. Guarding
    only ``stop`` left the other state-changing actions free to fan out, and a
    name-keyed list also silently exempts any action added later. Read-only
    actions stay untargeted because they change nothing, and a dry run stays
    untargeted because it sends nothing.

    The check runs before target discovery, so a refused request opens no socket
    and cannot partially succeed.

    Args:
        command: The control action being sent.
        dry_run: Whether the request only previews its targets.
        all_targets: Whether ``--all`` was passed.
        session_id: The requested session filter, if any.
        pid: The requested pid filter, if any.
        socket_path: The explicit socket override, if any.

    Raises:
        SystemExit: when a state-changing broadcast is not authorized, when
            ``--all`` is combined with an explicit target, or when the socket
            override is blank.
    """
    socket_path = _socket_override(socket_path)
    targeted = session_id is not None or pid is not None or socket_path is not None

    if all_targets and targeted:
        print(
            "[ERROR] --all conflicts with --session_id, --pid and --socket-path. "
            "Drop one of them.",
            file=sys.stderr,
        )
        sys.exit(1)

    if command not in MUTATING_ACTIONS or dry_run:
        return

    if not targeted and not all_targets:
        print(
            f"[ERROR] {command} without --session_id, --pid or --socket-path "
            "would reach every agent on this host. Name one target, or pass "
            "--all to confirm the broadcast.",
            file=sys.stderr,
        )
        sys.exit(1)


def _ensure_session_id_in_payload(params: dict) -> dict:
    """Copy CLI session_id into payload for get_session_messages if absent."""
    if params["command"] != "get_session_messages":
        return params
    session_id = params.get("session_id")
    if session_id is None:
        return params
    payload = params["payload"]
    if payload.get("session_id"):
        return params
    params["payload"] = {**payload, "session_id": session_id}
    return params


def _report_dry_run(targets: List[str], params: dict) -> int:
    """Report what a destructive request would reach without sending anything.

    A dry run must not open a socket. The handler now terminates on any accepted
    request, so sending one "to see what happens" would end the process instead
    of previewing it; the preview therefore has to happen entirely before the
    connection is opened.

    Args:
        targets: The socket paths discovery resolved.
        params: The parsed CLI parameters.

    Returns:
        0, because a preview that found its targets succeeded at previewing.
    """
    if params["json_output"]:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "command": params["command"],
                    "targets": targets,
                    "payload": params["payload"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    print(
        f"[DRY RUN] {params['command']} would be sent to {len(targets)} target(s). "
        "Nothing was sent."
    )
    for socket_path in targets:
        print(f"  - {socket_path}")
    print("Pass --yes to send it, and --all if it should reach every target.")
    return 0


def main() -> int:
    params = _ensure_session_id_in_payload(get_params())

    socket_path_override = _socket_override(params["socket_path"])
    matched = 0
    unreachable = 0
    if socket_path_override is not None:
        targets = [os.path.abspath(socket_path_override)]
    else:
        targets, matched, unreachable = _discover(
            FOLDER_WORKSPACE_TASK,
            session_id=params["session_id"],
            pid=params["pid"],
        )

    if not targets:
        if unreachable:
            print(
                f"[ERROR] Matched {matched} session/task stdout file(s) in "
                f"{FOLDER_WORKSPACE_TASK}, but every control endpoint is gone "
                f"(the owning process is no longer running).",
                file=sys.stderr,
            )
        else:
            print(
                f"[ERROR] No matching session/task stdout file found in {FOLDER_WORKSPACE_TASK}.",
                file=sys.stderr,
            )
        return 1
    if params["dry_run"]:
        return _report_dry_run(targets, params)


    success_count = 0
    errors: List[Tuple[str, str]] = []
    json_output = params["json_output"]
    multiple = len(targets) > 1
    for socket_path in targets:
        success, response = send_control_request(
            socket_path,
            params["command"],
            params["payload"],
            params["timeout"],
        )

        if json_output:
            print(json.dumps(response, ensure_ascii=False, indent=2))
        else:
            if multiple:
                print(f"=== {socket_path} ===")
            print(format_human_response(response))
            if multiple:
                print()

        if success and response.get("status") == "ok":
            success_count += 1
        else:
            errors.append((socket_path, response.get("error", "request failed")))

    if success_count == 0:
        if len(targets) > 1:
            print(
                f"[ERROR] All {len(targets)} targets failed:",
                file=sys.stderr,
            )
            for socket_path, error in errors:
                print(f"  - {socket_path}: {error}", file=sys.stderr)
        return 1

    if len(targets) > 1:
        print(f"[INFO] {success_count}/{len(targets)} targets succeeded.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
