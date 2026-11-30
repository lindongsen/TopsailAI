"""Streaming session helpers for the TopsailAI CLI."""

import json
import os
import re
import select
import stat
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

from typing import Any, Callable, Dict, List, Optional

from cli_topsailai.env_compat import get_env

try:
    import termios
    import tty
except ImportError:
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]

_DEBUG_INPUT = get_env("TOPSAILAI_CLI_DEBUG_INPUT")

from cli_topsailai.colors import (
    Colors,
    colored,
    print_error,
    print_info,
    print_success,
    print_warning,
)
from cli_topsailai.constants import DEFAULT_TIMEOUT_SECONDS, RUNTIME_COMMAND_ALIASES
from cli_topsailai.formatting import print_header
from cli_topsailai.log_files import (
    _build_pipe_path,
    _find_session_stdout_file,
    _get_pid_from_stdout_path,
    _parse_stdout_filename,
    _resolve_send_target_from_arg,
    get_file_pid,
    is_task_stdout_path,
)
from cli_topsailai.paths import get_topsailai_home
from cli_topsailai.process_liveness import is_pid_alive
from cli_topsailai.runtime_pipe import PipeDeliveryError, format_pipe_payload, send_to_pipe
from cli_topsailai.shell_commands import execute_shell_command
from cli_topsailai.process import register_process, unregister_process
from cli_topsailai import yaml_commands
from cli_topsailai import runtime_broadcast
from cli_topsailai.runtime_operations import MESSAGE_LIMIT
import cli_topsailai.state as state
from cli_topsailai import help_text
from cli_topsailai import completer

def _debug_input(msg: str) -> None:
    if _DEBUG_INPUT:
        debug_log = os.path.join(get_topsailai_home(), ".tmp", "read_input_debug.log")
        os.makedirs(os.path.dirname(debug_log), exist_ok=True)
        with open(debug_log, "a", encoding="utf-8") as f:
            f.write(f"{time.time():.6f} {msg}\n")


def _extract_session_id_from_path(path: str) -> Optional[str]:
    """Extract the session_id from a stdout file path, if possible."""
    session_id, _ = _parse_stdout_filename(os.path.basename(path))
    return session_id


def _append_runtime_history(text: str, session_id: Optional[str] = None) -> None:
    """Persist a runtime-scope command/message to the shared history manager."""
    manager = getattr(state, "history_manager", None)
    if manager is None or not text:
        return
    try:
        manager.append("runtime", session_id or "", text)
    except Exception:
        pass


def _load_runtime_history(session_id: Optional[str]) -> List[str]:
    """Load persisted runtime history for *session_id*, newest-first."""
    manager = getattr(state, "history_manager", None)
    if manager is None:
        return []
    try:
        return list(reversed(manager.filter_entries("runtime", session_id)))
    except Exception:
        return []


def _persist_runtime_command(
    text: str, session_id: Optional[str], runtime_history: List[str]
) -> None:
    """Persist a non-empty, non-duplicate runtime command to history.

    *runtime_history* is updated in place so the in-memory list stays in sync
    with the persisted file.  The list is kept newest-first.
    """
    if not text:
        return
    if runtime_history and runtime_history[0] == text:
        return
    runtime_history.insert(0, text)
    _append_runtime_history(text, session_id)


def _is_session_alive(
    stdout_path: Optional[str] = None, pid: Optional[int] = None
) -> bool:
    """Return True if the watched session still appears to be alive.

    A session is considered alive when its stdout file still exists (if
    provided) and its PID is still running (if provided). A zombie has already
    terminated, so it is not alive. When no identifier is available, or the OS
    refuses to answer, the answer is False: an unverifiable session must not
    keep the viewer waiting forever.
    """
    if stdout_path is not None and not os.path.exists(stdout_path):
        return False
    if pid is not None:
        return is_pid_alive(pid)
    return stdout_path is not None


def _maybe_exit_on_dead_session(
    stdout_path: Optional[str] = None, pid: Optional[int] = None
) -> bool:
    """Check session liveness and print a message if it has exited.

    Returns True when the session is still alive; False when it has exited
    and the caller should leave runtime scope.
    """
    if _is_session_alive(stdout_path, pid):
        return True
    print("\n[session has exited, leaving runtime scope]")
    return False


def stream_sessions(
    command: List[str],
    env: Optional[Dict[str, str]] = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    poll_interval: float = 1.0,
) -> int:
    """
    Run a command and stream its stdout/stderr line by line.

    Args:
        command: Command and arguments to execute.
        env: Environment variables for the subprocess.
        timeout: Maximum runtime in seconds.
        poll_interval: Interval between output polls.

    Returns:
        Subprocess return code.
    """
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    start = time.time()
    try:
        while proc.poll() is None:
            if time.time() - start > timeout:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                print_error("Streaming timed out")
                return 1
            line = proc.stdout.readline() if proc.stdout else ""
            if line:
                print(line, end="")
            else:
                time.sleep(poll_interval)
        # Drain remaining output
        if proc.stdout:
            for line in proc.stdout:
                print(line, end="")
        return proc.returncode or 0
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise


def tail_session_log(
    session_id: str,
    lines: int = 20,
    follow: bool = False,
    log_dir: Optional[str] = None,
) -> int:
    """
    Tail the log file for a session.

    Args:
        session_id: Session identifier.
        lines: Number of trailing lines to display.
        follow: Whether to keep following new output.
        log_dir: Directory containing session logs.

    Returns:
        Exit code.
    """
    if log_dir is None:
        log_dir = os.path.join(get_topsailai_home(), "logs")
    log_path = os.path.join(log_dir, f"{session_id}.log")
    if not os.path.isfile(log_path):
        print_error(f"Log not found: {log_path}")
        return 1

    cmd = ["tail"]
    if follow:
        cmd.append("-f")
    cmd.extend(["-n", str(lines), log_path])
    try:
        return subprocess.call(cmd)
    except FileNotFoundError:
        # Fallback pure-Python tail when `tail` is unavailable.
        with open(log_path, "r", encoding="utf-8") as fh:
            all_lines = fh.readlines()
        for line in all_lines[-lines:]:
            print(line, end="")
        if follow:
            print_warning("'tail' not available; follow mode is not supported")
        return 0


def _can_use_curses() -> bool:
    """Return True if the two-pane curses UI can be used."""
    from cli_topsailai.tui import is_curses_available

    return is_curses_available()


def stream_file(
    filepath: str,
    task_dir: str = "",
    log_files: Optional[List[dict]] = None,
    default_session_id: Optional[str] = None,
    default_stdout_path: Optional[str] = None,
    default_pid: Optional[int] = None,
    runtime_raw: bool = False,
    tail_lines: int = 300,
    default_session_pid: Optional[int] = None,
) -> None:
    """
    Stream a log file in real-time, similar to ``tail -f``.

    Shows the last 100 lines, then follows new writes.  Supports ``q`` to
    quit, ``send [message]`` to send a message to the watched session,
    ``ctx.btw [message]`` to inject an agent2llm message, ``ctx.btw-all [message]``
    to broadcast to discoverable same-session PIDs, ``control`` to
    send a control request to the watched PID, or Ctrl+C for graceful exit.
    The leading "/" is optional for every runtime command.

    When ``runtime_raw`` is True, a simple curses-free raw streaming mode is
    used instead of the two-pane curses UI or legacy single-pane fallback.
    The last ``tail_lines`` lines are echoed on startup.

    When the terminal supports it and ``runtime_raw`` is False, a two-pane
    curses UI is used so that the log scrolls in the top pane while a fixed
    input bar stays at the bottom.  In non-TTY environments or when curses is
    unavailable, the legacy single-pane mode is used instead.

    While streaming, the interactive scope is temporarily set to
    ``"runtime"`` so that scope-aware YAML commands target the watched
    session automatically.

    Args:
        filepath: Path to the log file to stream.
        task_dir: Task directory for resolving session targets.
        log_files: Current list of discovered log files.
        default_session_id: Session ID associated with the watched file.
        default_stdout_path: Exact stdout path for the watched session.
        default_pid: PID from the watched file's filename.  For task stdout
            entries this is the child task PID, which is the PID that opens
            the session's named pipe.
        runtime_raw: Use the simple curses-free raw streaming mode.
        tail_lines: Number of recent log lines to echo on startup.
        default_session_pid: Parent session PID, used only as a fallback when the
            watched file carries no PID of its own; the watched file's own PID
            owns its metadata and history.
    """
    previous_scope = state.current_scope
    previous_session_id = state.current_session_id
    if default_session_id is not None:
        state.current_scope = "runtime"
        state.current_session_id = default_session_id

    try:
        if runtime_raw:
            _stream_file_raw(
                filepath,
                task_dir,
                log_files or [],
                default_session_id,
                default_stdout_path,
                default_pid,
                tail_lines=tail_lines,
                default_session_pid=default_session_pid,
            )
        elif _can_use_curses():
            _run_curses_ui(
                filepath,
                task_dir,
                log_files or [],
                default_session_id,
                default_stdout_path,
                default_pid,
                default_session_pid=default_session_pid,
            )
        else:
            _stream_file_legacy(
                filepath,
                task_dir,
                log_files or [],
                default_session_id,
                default_stdout_path,
                default_pid,
                default_session_pid=default_session_pid,
            )
    finally:
        state.current_scope = previous_scope
        state.current_session_id = previous_session_id


def _run_curses_ui(
    filepath: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    default_session_pid: Optional[int] = None,
) -> None:
    """Run the two-pane curses UI for streaming."""
    from cli_topsailai.tui import CursesStreamUI

    ui: Any = None  # type: ignore[assignment]
    real_handler: Callable[[str], bool] = lambda _: True

    def command_handler(cmd_line: str) -> bool:
        return real_handler(cmd_line)

    ui = CursesStreamUI(
        filepath=filepath,
        task_dir=task_dir,
        log_files=log_files,
        default_session_id=default_session_id,
        default_stdout_path=default_stdout_path,
        default_pid=default_pid,
        command_handler=command_handler,
    )
    real_handler = _build_stream_command_handler(
        ui,
        task_dir,
        log_files,
        default_session_id,
        default_stdout_path,
        default_pid,
        default_session_pid=default_session_pid,
    )
    ui.run()

class _CursesOutputCapture:
    """Capture stdout/stderr writes and forward them to a curses UI."""

    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self._buffer: List[str] = []
        self._original_stdout = sys.stdout
        self._original_stderr = sys.stderr

    def write(self, text: str) -> None:
        self._buffer.append(text)
        if "\n" in text:
            self._flush()

    def flush(self) -> None:
        self._flush()
        if hasattr(self._original_stdout, "flush"):
            self._original_stdout.flush()

    def _flush(self) -> None:
        if not self._buffer:
            return
        data = "".join(self._buffer)
        self._buffer = []
        for line in data.splitlines():
            if line:
                self.ui.append_status(line)

    def __enter__(self) -> "_CursesOutputCapture":
        sys.stdout = self  # type: ignore[assignment]
        sys.stderr = self  # type: ignore[assignment]
        return self

    def __exit__(self, *args: Any) -> None:
        self._flush()
        sys.stdout = self._original_stdout
        sys.stderr = self._original_stderr


# Runtime commands implemented by the streaming layer itself. They are listed
# here so a bare spelling is recognized without the leading "/".
_RUNTIME_BUILTIN_COMMANDS = ("send", "ctx.btw-all", "meta", "help", "messages")


def _runtime_command_line(cmd_line: str, task_dir: str) -> Optional[str]:
    """Return the "/"-prefixed command line when *cmd_line* names a command.

    The leading "/" is optional in runtime scope, so ``send hello`` and
    ``/send hello`` are the same command. Input that names no command returns
    ``None``, which keeps the existing send-as-message behavior.

    A declared runtime alias is expanded to its canonical command here, so every
    downstream handler keeps receiving exactly one spelling. The expansion keeps
    the remainder of the line unchanged, so ``btw hello`` and ``/btw hello`` both
    become ``/ctx.btw hello``.

    Input that already starts with "/" is returned with its surrounding
    whitespace removed, so an unknown slash command is still reported as an
    unknown command instead of being silently sent as a message, and a
    downstream handler that slices a fixed prefix length still finds the
    command at offset 0.
    """
    text = cmd_line.strip()
    if not text:
        return None
    token = text.split(None, 1)[0]
    canonical = RUNTIME_COMMAND_ALIASES.get(token.lower().lstrip("/"))
    if canonical is not None:
        # Keep the remainder byte-for-byte so a message body, a JSON payload or
        # a path is never rewritten by the alias expansion.
        return "/" + canonical + text[len(token):]
    if text.startswith("/"):
        return text
    lowered = token.lower()
    if lowered in _RUNTIME_BUILTIN_COMMANDS:
        return "/" + text
    if lowered == "control" or lowered.startswith(("control.", "agent.")):
        return "/" + text
    # Every YAML command available in runtime scope is recognized in its bare
    # form too; the matcher already normalizes a leading "/". The match runs
    # under the runtime scope so the answer never depends on the ambient scope,
    # and the scope check keeps a command that is not available while streaming
    # from being promoted to a runtime command.
    previous_scope = state.current_scope
    try:
        state.current_scope = "runtime"
        matched = yaml_commands.match_yaml_command(text, task_dir)
    finally:
        state.current_scope = previous_scope
    if matched is not None and "runtime" in matched[0].get("scopes", []):
        return "/" + text
    return None


def _build_stream_command_handler(
    ui: Any,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    default_session_pid: Optional[int] = None,
) -> Any:
    """Build the command callback used by the curses UI."""

    def _multi_line_input_provider(prompt: str) -> Optional[str]:
        return ui.read_multi_line_blocking(prompt)

    def handler(cmd_line: str) -> bool:
        lower = cmd_line.lower()
        if lower in ("q", "quit", "cd", "/cd"):
            return False
        with _CursesOutputCapture(ui):
            if cmd_line.startswith("!"):
                execute_shell_command(cmd_line)
            else:
                command_line = _runtime_command_line(cmd_line, task_dir)
                if command_line is not None:
                    _handle_stream_command(
                        command_line,
                        task_dir,
                        log_files,
                        default_session_id,
                        default_stdout_path,
                        default_pid,
                        input_provider=_multi_line_input_provider,
                        default_session_pid=default_session_pid,
                    )
                else:
                    _prompt_send_as_message(
                        cmd_line,
                        task_dir,
                        log_files,
                        default_session_id,
                        default_stdout_path,
                        default_pid,
                        input_provider=_multi_line_input_provider,
                        output_callback=ui.append_status,
                        input_callback=ui.read_multi_line_blocking,
                    )
        return True

    return handler


def _prompt_send_as_message(
    raw_input: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    input_provider: Optional[Callable[[str], Optional[str]]] = None,
    output_callback: Optional[Callable[[str], None]] = None,
    input_callback: Optional[Callable[[str], Optional[str]]] = None,
) -> bool:
    """
    Ask the user whether to send unrecognized runtime input as a message.

    If the user confirms, the raw input is forwarded to the existing ``/send``
    mechanism.  If the user declines, the original "Unknown command" behavior
    is preserved.

    Returns ``True`` if the input was handled (sent or declined), ``False``
    when the user cancels the prompt.
    """
    prompt = "Send as message? [y/N]: "
    if input_callback is not None:
        answer = input_callback(prompt)
    else:
        try:
            answer = input(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            return False

    if answer is None:
        return False

    answer_lower = answer.strip().lower()
    if answer_lower in ("y", "yes"):
        _handle_stream_command(
            f"/send {raw_input}",
            task_dir,
            log_files,
            default_session_id,
            default_stdout_path,
            default_pid,
            input_provider=input_provider,
        )
        return True

    if output_callback is not None:
        output_callback(
            f"[ERROR] Unknown streaming command: {raw_input}. "
            f"Use '/send [message]', '/ctx.btw [message]' (alias '/btw'), '/ctx.btw-all [message]', '/control <command>', '/agent.<instruction> [args...]' (alias '/model'), '/meta', '/messages', '/help', 'q', 'quit', 'exit', or 'cd'. "
            f"The leading '/' is optional."
        )
    else:
        print(
            f"{Colors.RED}[ERROR] Unknown streaming command: {raw_input}. "
            f"Use '/send [message]', '/ctx.btw [message]' (alias '/btw'), '/ctx.btw-all [message]', '/control <command>', '/agent.<instruction> [args...]' (alias '/model'), '/meta', '/messages', '/help', 'q', 'quit', 'exit', or 'cd'. "
            f"The leading '/' is optional.{Colors.RESET}"
        )
    return True


def _tail_file(path: str, tail_lines: int, raw_mode: bool = False) -> None:
    """Print the most recent ``tail_lines`` lines of ``path`` to stdout.
    When ``raw_mode`` is True the TTY is in raw mode (``ONLCR`` is disabled),
    so newlines are translated to ``\\r\\n`` to avoid stair-stepped output.
    """
    n = max(0, tail_lines)
    if not raw_mode:
        try:
            subprocess.run(
                ["tail", "-n", str(n), path],
                check=False,
            )
            return
        except FileNotFoundError:
            pass
        except Exception:
            pass

    # Fallback pure-Python tail when the system ``tail`` is unavailable or
    # when the TTY is raw and we must control line endings.
    try:
        with open(path, "rb") as fh:
            all_lines = fh.read().splitlines()
        for line in all_lines[-n:]:
            if raw_mode and hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(line + b"\r\n")
                sys.stdout.buffer.flush()
            else:
                print(line.decode("utf-8", errors="replace") + "\n", end="")
    except Exception:
        pass

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from text for display-width calculation."""
    return _ANSI_ESCAPE_RE.sub("", text)


def _display_width_str(text: str) -> int:
    """Return the display width of a string, ignoring ANSI escape sequences."""
    return sum(_char_display_width(ch) for ch in _strip_ansi(text))


def _char_display_width(ch: str) -> int:
    """Return the non-negative display width of a single character.

    Uses ``wcwidth`` when available; otherwise falls back to
    ``unicodedata.east_asian_width`` so CJK characters are counted as two
    columns.
    """
    if not ch:
        return 0
    try:
        import wcwidth

        return max(0, wcwidth.wcwidth(ch))
    except Exception:
        pass
    if unicodedata.category(ch).startswith("C"):
        return 0
    ea = unicodedata.east_asian_width(ch)
    if ea in ("F", "W"):
        return 2
    return 1


def _display_position(text: str, width: int) -> tuple[int, int]:
    """Return the row and column after rendering text at the given width."""
    row = 0
    column = 0
    for ch in _strip_ansi(text):
        char_width = _char_display_width(ch)
        if char_width <= 0:
            continue
        if column and column + char_width > width:
            row += 1
            column = 0
        column += char_width
        if column >= width:
            row += 1
            column = 0
    return row, column


def _wrap_display_text(text: str, width: int) -> List[str]:
    """Wrap text by terminal columns while preserving ANSI escape sequences."""
    lines: List[str] = []
    current_line = ""
    current_width = 0
    pos = 0
    while pos < len(text):
        match = _ANSI_ESCAPE_RE.match(text, pos)
        if match:
            current_line += match.group(0)
            pos = match.end()
            continue
        ch = text[pos]
        char_width = _char_display_width(ch)
        if current_width and current_width + char_width > width:
            lines.append(current_line)
            current_line = ""
            current_width = 0
        current_line += ch
        current_width += char_width
        pos += 1
        if current_width >= width:
            lines.append(current_line)
            current_line = ""
            current_width = 0
    lines.append(current_line)
    return lines


def _read_input_line(
    prompt: str = "",
    already_raw: bool = False,
    session_id: Optional[str] = None,
    history: Optional[List[str]] = None,
) -> Optional[str]:
    """Read a single line from stdin, returning None on EOF/KeyboardInterrupt.

    In an interactive terminal we put the TTY into raw mode and implement a
    tiny ANSI line editor so that arrow keys, backspace, and multi-byte UTF-8
    characters (including CJK) work correctly while the raw stream loop is
    using ``select.select``.  The standard ``input()``/readline path conflicts
    with that loop and leaks escape sequences or miscalculates display widths
    for wide characters.

    The raw editor is only used when the caller has already placed the TTY in
    raw mode (``already_raw=True``).  In all other cases we keep the original
    ``input()`` behaviour so that existing tests and non-raw callers continue
    to work.

    When ``history`` is provided, Up/Down arrow keys cycle through previous
    and next entries.  The list is expected newest-first; index -1 means the
    user is editing a fresh line.
    """
    try:
        if not sys.stdin.isatty() or not already_raw:
            print(prompt, end="", flush=True)
            return input().strip()
        return _read_input_line_tty(
            prompt, already_raw=already_raw, session_id=session_id, history=history
        )
    except (EOFError, KeyboardInterrupt):
        return None


def _read_input_line_tty(
    prompt: str,
    already_raw: bool = False,
    session_id: Optional[str] = None,
    history: Optional[List[str]] = None,
) -> Optional[str]:
    """TTY-aware line editor using raw byte reads.

    Puts the terminal into raw mode so keystrokes are available one byte at a
    time, parses UTF-8 incrementally, handles ANSI escape sequences for arrow
    keys/home/end/delete, and maintains the display using ``\\r`` and
    backspaces.  Returns ``None`` on Ctrl+C, Ctrl+D at empty line, or EOF.

    When ``already_raw`` is True the caller manages the TTY mode and this
    function only reads and interprets keystrokes.

    When ``history`` is provided, Up/Down arrow keys recall previous and next
    entries.  The list is expected newest-first; index -1 means a fresh line.
    """
    _debug_input(f"_read_input_line_tty start prompt={prompt!r} already_raw={already_raw}")
    if termios is None or tty is None:
        print(prompt, end="", flush=True)
        return input().strip()

    fd = sys.stdin.fileno()
    old_settings = None
    if not already_raw:
        try:
            old_settings = termios.tcgetattr(fd)
        except termios.error:
            print(prompt, end="", flush=True)
            return input().strip()

    # Read raw bytes from the binary buffer.  Python's TextIOWrapper can
    # buffer and decode multi-byte UTF-8 sequences into a single character,
    # which breaks our incremental parser.  Reading from the binary buffer
    # gives us the true raw bytes.
    stdin_buffer = getattr(sys.stdin, "buffer", None)
    if stdin_buffer is None:
        print(prompt, end="", flush=True)
        return input().strip()

    buffer: List[str] = []
    cursor = 0
    history_index = -1
    history_list: List[str] = list(history) if history else []

    last_total_rows = 1
    pending_redraw = False

    def terminal_columns() -> int:
        """Return a positive terminal width for wrapping calculations."""
        try:
            return max(1, os.get_terminal_size().columns)
        except OSError:
            return 80

    def cursor_position() -> tuple[int, int]:
        """Return the cursor row and column for the current input buffer."""
        text_before_cursor = prompt + "".join(buffer[:cursor])
        return _display_position(text_before_cursor, terminal_columns())

    def input_available() -> bool:
        """Return True if stdin has bytes waiting without blocking."""
        try:
            ready, _, _ = select.select([fd], [], [], 0)
            return fd in ready
        except (OSError, ValueError):
            return False

    def request_redraw() -> None:
        nonlocal pending_redraw
        pending_redraw = True

    def maybe_redraw() -> None:
        """Redraw only when no more input is waiting.

        This batches screen updates during a paste so the whole pasted chunk
        is processed before repainting once, instead of redrawing after every
        single byte.
        """
        nonlocal pending_redraw
        if pending_redraw and not input_available():
            redraw()
            pending_redraw = False

    def move_cursor(old_cursor: int) -> None:
        """Move the visible cursor without repainting unchanged input text."""
        old_position = cursor_position_for(old_cursor)
        new_position = cursor_position()
        row_delta = new_position[0] - old_position[0]
        if row_delta < 0:
            sys.stdout.write(f"\033[{-row_delta}A")
        elif row_delta > 0:
            sys.stdout.write(f"\033[{row_delta}B")
        sys.stdout.write(f"\033[{new_position[1] + 1}G")
        sys.stdout.flush()

    def cursor_position_for(index: int) -> tuple[int, int]:
        """Return the displayed cursor position for a buffer index."""
        text_before_cursor = prompt + "".join(buffer[:index])
        return _display_position(text_before_cursor, terminal_columns())

    def redraw() -> None:
        # Repaint the prompt and input buffer, wrapping long input across
        # multiple terminal lines manually.  Auto-wrap is disabled during the
        # repaint, so exact-width lines are followed by explicit line breaks.
        nonlocal last_total_rows
        cols = terminal_columns()
        full_text = prompt + "".join(buffer)
        lines = _wrap_display_text(full_text, cols)
        cursor_row, cursor_col = cursor_position()

        sys.stdout.write("\033[?7l")
        try:
            sys.stdout.write("\r")
            if last_total_rows > 1:
                sys.stdout.write(f"\033[{last_total_rows - 1}A")
            for i, line in enumerate(lines):
                if i > 0:
                    sys.stdout.write("\r\n")
                sys.stdout.write(line)
            sys.stdout.write("\033[J")
            rows_up = len(lines) - 1 - cursor_row
            if rows_up > 0:
                sys.stdout.write(f"\033[{rows_up}A")
            sys.stdout.write(f"\033[{cursor_col + 1}G")
            sys.stdout.flush()
        finally:
            sys.stdout.write("\033[?7h")
            sys.stdout.flush()
            last_total_rows = len(lines)

    def read_byte() -> Optional[int]:
        data = stdin_buffer.read(1)
        if not data:
            return None
        return data[0]

    def recall_history(direction: int) -> None:
        """Recall previous (direction=1) or next (direction=-1) history entry."""
        nonlocal history_index, buffer, cursor
        if not history_list:
            return
        new_index = history_index + direction
        new_index = max(-1, min(new_index, len(history_list) - 1))
        if new_index == history_index:
            return
        history_index = new_index
        if history_index == -1:
            buffer = []
        else:
            buffer = list(history_list[history_index])
        cursor = len(buffer)
        redraw()

    completion_index = -1

    def complete() -> None:
        """Cycle through command completions for the current input prefix.

        Pressing TAB repeatedly cycles through the matching candidates.  The
        completion index is reset whenever the input buffer changes, so the
        next TAB press starts a fresh cycle.
        """
        nonlocal completion_index, buffer, cursor
        prefix = "".join(buffer[:cursor])
        candidates = completer.get_completion_candidates(prefix)
        if not candidates:
            completion_index = -1
            return
        completion_index = (completion_index + 1) % len(candidates)
        completion = candidates[completion_index]
        buffer = list(completion) + buffer[cursor:]
        cursor = len(completion)
        redraw()

    try:
        if not already_raw:
            tty.setraw(fd)
        redraw()
        while True:
            byte = read_byte()
            _debug_input(f"read byte byte={byte}")
            if byte is None:
                _debug_input("EOF on read, returning None")
                return None

            if byte in (0x0A, 0x0D):
                result = "".join(buffer).strip()
                _debug_input(f"Enter pressed, returning result={result!r}")
                sys.stdout.write("\r\n")
                sys.stdout.flush()
                return result

            # Ctrl+C
            if byte == 0x03:
                _debug_input("Ctrl+C, returning None")
                sys.stdout.write("\r\n")
                sys.stdout.flush()
                return None

            # Ctrl+D
            if byte == 0x04:
                if not buffer:
                    _debug_input("Ctrl+D on empty buffer, returning None")
                    sys.stdout.write("\r\n")
                    sys.stdout.flush()
                    return None
                _debug_input("Ctrl+D ignored (non-empty buffer)")
                continue

            # Backspace / DEL / Ctrl+H
            if byte in (0x08, 0x7F):
                if cursor > 0:
                    cursor -= 1
                    deleted = buffer[cursor]
                    del buffer[cursor]
                    completion_index = -1
                    _debug_input(f"Backspace deleted={deleted!r} cursor={cursor} buffer={''.join(buffer)!r}")
                    redraw()
                else:
                    _debug_input("Backspace ignored at cursor=0")
                continue

            # Ctrl+A (home)
            if byte == 0x01:
                old_cursor = cursor
                cursor = 0
                _debug_input("Ctrl+A home")
                move_cursor(old_cursor)
                continue

            # Ctrl+E (end)
            if byte == 0x05:
                old_cursor = cursor
                cursor = len(buffer)
                _debug_input("Ctrl+E end")
                move_cursor(old_cursor)
                continue

            # TAB completion
            if byte == 0x09:
                _debug_input("TAB pressed")
                complete()
                continue
            # Escape sequences
            if byte == 0x1B:
                seq1 = read_byte()
                _debug_input(f"ESC seq1={seq1}")
                if seq1 == 0x5B:  # '['
                    seq2 = read_byte()
                    _debug_input(f"ESC [ seq2={seq2}")
                    if seq2 == 0x44:  # 'D' left
                        if cursor > 0:
                            old_cursor = cursor
                            cursor -= 1
                            _debug_input(f"Left cursor={cursor}")
                            move_cursor(old_cursor)
                    elif seq2 == 0x43:  # 'C' right
                        if cursor < len(buffer):
                            old_cursor = cursor
                            cursor += 1
                            _debug_input(f"Right cursor={cursor}")
                            move_cursor(old_cursor)
                    elif seq2 == 0x48:  # 'H' home
                        old_cursor = cursor
                        cursor = 0
                        _debug_input("Home")
                        move_cursor(old_cursor)
                    elif seq2 == 0x46:  # 'F' end
                        old_cursor = cursor
                        cursor = len(buffer)
                        _debug_input("End")
                        move_cursor(old_cursor)
                    elif seq2 == 0x33:  # '3' delete
                        seq3 = read_byte()
                        _debug_input(f"Delete seq3={seq3}")
                        if seq3 == 0x7E and cursor < len(buffer):  # '~'
                            del buffer[cursor]
                            _debug_input(f"Delete cursor={cursor} buffer={''.join(buffer)!r}")
                            redraw()
                    elif seq2 == 0x41:  # 'A' up arrow
                        _debug_input("Up arrow")
                        recall_history(1)
                    elif seq2 == 0x42:  # 'B' down arrow
                        _debug_input("Down arrow")
                        recall_history(-1)
                elif seq1 == 0x4F:  # 'O'
                    seq2 = read_byte()
                    _debug_input(f"ESC O seq2={seq2}")
                    if seq2 == 0x44:  # 'D' left
                        if cursor > 0:
                            old_cursor = cursor
                            cursor -= 1
                            _debug_input(f"SS3 Left cursor={cursor}")
                            move_cursor(old_cursor)
                    elif seq2 == 0x43:  # 'C' right
                        if cursor < len(buffer):
                            old_cursor = cursor
                            cursor += 1
                            _debug_input(f"SS3 Right cursor={cursor}")
                            move_cursor(old_cursor)
                    elif seq2 == 0x48:  # home
                        old_cursor = cursor
                        cursor = 0
                        move_cursor(old_cursor)
                    elif seq2 == 0x46:  # end
                        old_cursor = cursor
                        cursor = len(buffer)
                        move_cursor(old_cursor)
                    elif seq2 == 0x41:  # 'A' up arrow
                        _debug_input("SS3 Up arrow")
                        recall_history(1)
                    elif seq2 == 0x42:  # 'B' down arrow
                        _debug_input("SS3 Down arrow")
                        recall_history(-1)
                continue

            # Ignore other control characters
            if byte < 0x20:
                _debug_input(f"Ignoring control byte {byte:#x}")
                continue

            # Decode UTF-8 character
            if byte < 0x80:
                char = chr(byte)
            else:
                if byte < 0xC0:
                    _debug_input(f"Invalid UTF-8 start byte {byte:#x}")
                    continue
                elif byte < 0xE0:
                    num_bytes = 2
                elif byte < 0xF0:
                    num_bytes = 3
                elif byte < 0xF8:
                    num_bytes = 4
                else:
                    _debug_input(f"Invalid UTF-8 start byte {byte:#x}")
                    continue

                bytes_data = [byte]
                valid = True
                for _ in range(num_bytes - 1):
                    next_byte = read_byte()
                    if next_byte is None:
                        _debug_input("EOF in middle of UTF-8 sequence")
                        return None
                    if next_byte & 0xC0 != 0x80:
                        valid = False
                        _debug_input(f"Invalid UTF-8 continuation {next_byte:#x}")
                        break
                    bytes_data.append(next_byte)
                if not valid:
                    continue
                try:
                    char = bytes(bytes_data).decode("utf-8")
                except UnicodeDecodeError:
                    _debug_input(f"UTF-8 decode error bytes={bytes_data!r}")
                    continue

            appending = cursor == len(buffer)
            old_position = cursor_position()
            buffer.insert(cursor, char)
            cursor += 1
            history_index = -1
            completion_index = -1
            _debug_input(f"Inserted char={char!r} cursor={cursor} buffer={''.join(buffer)!r}")
            new_position = cursor_position()
            if appending and not pending_redraw and old_position[0] == new_position[0]:
                sys.stdout.write(char)
                sys.stdout.flush()
            else:
                request_redraw()
                maybe_redraw()
    finally:
        _debug_input("_read_input_line_tty finally")
        if old_settings is not None:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            except termios.error:
                pass


class _RawStdoutBufferWrapper:
    """Binary buffer companion for ``_RawStdoutWrapper``.

    In raw TTY mode the terminal's ``ONLCR`` output processing is disabled,
    so ``\n`` bytes must be converted to ``\r\n`` to keep output aligned.
    This wrapper performs the same normalization as ``_RawStdoutWrapper``
    but on byte strings.
    """

    def __init__(self, buffer: Any) -> None:
        self._buffer = buffer

    def write(self, data: bytes) -> None:
        self._buffer.write(data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))

    def flush(self) -> None:
        self._buffer.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._buffer, name)


class _RawStdoutWrapper:
    """Wrap a text stream so that lone ``\\n`` characters are emitted as ``\\r\\n``.

    In raw TTY mode the terminal's ``ONLCR`` output processing is disabled,
    so normal ``print()`` calls would produce stair-stepped output.  This
    wrapper normalizes any existing ``\\r\\n`` first and then converts remaining
    ``\\n`` characters to ``\\r\\n``.
    """

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        if hasattr(stream, "buffer"):
            self.buffer = _RawStdoutBufferWrapper(stream.buffer)

    def write(self, text: str) -> None:
        self._stream.write(text.replace("\r\n", "\n").replace("\n", "\r\n"))

    def flush(self) -> None:
        self._stream.flush()

    def isatty(self) -> bool:
        return getattr(self._stream, "isatty", lambda: False)()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)

def _restore_tty_for_command(
    fd: Optional[int],
    old_settings: Optional[Any],
    original_stdout: Any,
    raw_mode_active: bool,
) -> None:
    """Restore cooked TTY mode and original stdout while handling a command.

    Raw mode is great for the single-line ANSI editor, but commands such as
    ``/send`` may drop into multi-line ``input()`` loops.  Those need the
    terminal back in cooked mode and stdout unwrapped so ``\n`` is handled
    normally.
    """
    if not raw_mode_active:
        return
    sys.stdout = original_stdout
    if fd is not None and old_settings is not None and termios is not None:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        except termios.error:
            pass


def _enter_raw_tty_for_input(
    fd: Optional[int],
    original_stdout: Any,
    raw_mode_active: bool,
) -> None:
    """Re-enable raw TTY mode and wrap stdout after command handling."""
    if not raw_mode_active:
        return
    if fd is not None and tty is not None:
        try:
            tty.setraw(fd)
        except termios.error:
            pass
    sys.stdout = _RawStdoutWrapper(original_stdout)


def _dispatch_input(
    cmd_line: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    default_session_pid: Optional[int] = None,
) -> bool:
    """Handle a single raw-mode user command.

    Returns ``False`` when the user wants to leave the stream (q/quit/exit/cd).
    """
    lower = cmd_line.lower()
    if lower in ("q", "quit", "exit"):
        print(f"\n{Colors.YELLOW}[INFO] Quit requested.{Colors.RESET}")
        return False
    if lower in ("cd", "/cd"):
        print(
            f"\n{Colors.YELLOW}[INFO] Return to workspace scope requested.{Colors.RESET}"
        )
        return False
    if cmd_line.startswith("!"):
        execute_shell_command(cmd_line)
        return True
    command_line = _runtime_command_line(cmd_line, task_dir)
    if command_line is not None:
        _handle_stream_command(
            command_line,
            task_dir,
            log_files,
            default_session_id,
            default_stdout_path,
            default_pid,
            default_session_pid=default_session_pid,
        )
        return True
    return _prompt_send_as_message(
        cmd_line,
        task_dir,
        log_files,
        default_session_id,
        default_stdout_path,
        default_pid,
        input_provider=None,
        output_callback=None,
        input_callback=None,
    )


def _build_runtime_prompt(session_id: Optional[str]) -> str:
    """Build the colored runtime-scope input prompt.

    The prompt text matches the curses UI (``[runtime:<session_id>]>``) but
    is wrapped in ANSI cyan so it is colored in raw and legacy streaming
    modes.  Curses mode applies its own color pair and does not use this
    helper.
    """
    display = session_id or "(temp)"
    return colored(f"[runtime:{display}]> ", color=Colors.CYAN)


def _stream_file_raw(
    filepath: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    tail_lines: int = 300,
    default_session_pid: Optional[int] = None,
) -> None:
    """Raw curses-free stream implementation used when ``--runtime-raw`` is set."""
    filename = os.path.basename(filepath)
    print_header(f"Streaming: {filename}")
    print(
        f"{Colors.YELLOW}[INFO] Press 'q' then Enter to quit, "
        f"type 'send [message]' to send a message, "
        f"'ctx.btw [message]' (alias 'btw') or 'ctx.btw-all [message]' to inject agent2llm messages, "
        f"'messages' to print this session's history, "
        f"'control <command>' to send a control request, or Ctrl+C to exit. "
        f"The leading '/' is optional.{Colors.RESET}\n"
    )
    prompt = _build_runtime_prompt(default_session_id)
    fd = None
    if sys.stdin.isatty():
        try:
            fd = sys.stdin.fileno()
        except (OSError, ValueError):
            fd = None
    old_settings = None
    raw_mode_active = False
    original_stdout = sys.stdout
    runtime_history: List[str] = []
    try:
        try:
            if fd is not None and termios is not None and tty is not None:
                try:
                    old_settings = termios.tcgetattr(fd)
                    tty.setraw(fd)
                    raw_mode_active = True
                except Exception:
                    pass

            if raw_mode_active:
                sys.stdout = _RawStdoutWrapper(sys.stdout)

            if raw_mode_active:
                _tail_file(filepath, tail_lines, raw_mode=True)
            else:
                _tail_file(filepath, tail_lines)

            runtime_history = _load_runtime_history(default_session_id)

            with open(filepath, "rb") as f:
                f.seek(0, 2)
                while state.running:
                    chunk = f.read(4096)
                    if chunk:
                        if raw_mode_active:
                            chunk = chunk.replace(b"\r\n", b"\n").replace(
                                b"\n", b"\r\n"
                            )
                        if hasattr(sys.stdout, "buffer"):
                            sys.stdout.buffer.write(chunk)
                            sys.stdout.buffer.flush()
                        else:
                            print(chunk.decode("utf-8", errors="replace"), end="")
                            sys.stdout.flush()
                    else:
                        if sys.stdin.isatty():
                            readable, _, _ = select.select([sys.stdin], [], [], 0.05)
                            if readable:
                                cmd_line = _read_input_line(
                                    prompt,
                                    already_raw=raw_mode_active,
                                    session_id=default_session_id,
                                    history=runtime_history,
                                )
                                if cmd_line is None:
                                    break
                                if not cmd_line:
                                    continue
                                _restore_tty_for_command(
                                    fd,
                                    old_settings,
                                    original_stdout,
                                    raw_mode_active,
                                )
                                keep_running = True
                                try:
                                    keep_running = _dispatch_input(
                                        cmd_line,
                                        task_dir,
                                        log_files,
                                        default_session_id,
                                        default_stdout_path,
                                        default_pid,
                                        default_session_pid,
                                    )
                                finally:
                                    if keep_running:
                                        _persist_runtime_command(
                                            cmd_line, default_session_id, runtime_history
                                        )
                                        _enter_raw_tty_for_input(
                                            fd,
                                            original_stdout,
                                            raw_mode_active,
                                        )
                                if not keep_running:
                                    break
                        else:
                            time.sleep(0.05)
        finally:
            sys.stdout = original_stdout
            if old_settings is not None:
                try:
                    termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                except termios.error:
                    pass
    except FileNotFoundError:
        print(f"{Colors.RED}[ERROR] File not found: {filepath}{Colors.RESET}")
    except PermissionError:
        print(f"{Colors.RED}[ERROR] Permission denied: {filepath}{Colors.RESET}")
    except KeyboardInterrupt:
        print(f"\n{Colors.YELLOW}[INFO] Interrupted by user.{Colors.RESET}")
    except Exception as e:
        print(f"{Colors.RED}[ERROR] Failed to stream file: {e}{Colors.RESET}")

    print(f"\n{Colors.CYAN}[INFO] Streaming stopped.{Colors.RESET}")

def _stream_file_legacy(
    filepath: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    default_session_pid: Optional[int] = None,
) -> None:
    """Legacy single-pane stream implementation for non-TTY environments."""

    filename = os.path.basename(filepath)
    print_header(f"Streaming: {filename}")
    print(
        f"{Colors.YELLOW}[INFO] Press 'q' then Enter to quit, "
        f"type 'send [message]' to send a message, "
        f"'ctx.btw [message]' (alias 'btw') or 'ctx.btw-all [message]' to inject agent2llm messages, "
        f"'messages' to print this session's history, "
        f"'control <command>' to send a control request, or Ctrl+C to exit. "
        f"The leading '/' is optional.{Colors.RESET}\n"
    )

    prompt = _build_runtime_prompt(default_session_id)
    runtime_history: List[str] = _load_runtime_history(default_session_id)

    try:
        subprocess.run(["tail", "-n", "100", filepath], check=False)
    except Exception:
        pass

    try:
        with open(filepath, "rb") as f:
            f.seek(0, 2)
            while state.running:
                chunk = f.read(4096)
                if chunk:
                    if hasattr(sys.stdout, "buffer"):
                        sys.stdout.buffer.write(chunk)
                        sys.stdout.buffer.flush()
                    else:
                        print(chunk.decode("utf-8", errors="replace"), end="")
                        sys.stdout.flush()
                else:
                    if sys.stdin.isatty():
                        readable, _, _ = select.select([sys.stdin], [], [], 0.05)
                        if readable:
                            cmd_line = _read_input_line(
                                prompt,
                                session_id=default_session_id,
                                history=runtime_history,
                            )
                            if cmd_line is None:
                                break
                            if not cmd_line:
                                continue
                            lower = cmd_line.lower()
                            if lower in ("q", "quit", "exit"):
                                print(
                                    f"\n{Colors.YELLOW}[INFO] Quit requested.{Colors.RESET}"
                                )
                                break
                            if lower in ("cd", "/cd"):
                                print(
                                    f"\n{Colors.YELLOW}[INFO] Return to workspace scope requested.{Colors.RESET}"
                                )
                                break
                            if cmd_line.startswith("!"):
                                execute_shell_command(cmd_line)
                            else:
                                command_line = _runtime_command_line(
                                    cmd_line, task_dir
                                )
                                if command_line is not None:
                                    _handle_stream_command(
                                        command_line,
                                        task_dir,
                                        log_files,
                                        default_session_id,
                                        default_stdout_path,
                                        default_pid,
                                        default_session_pid=default_session_pid,
                                    )
                                else:
                                    _prompt_send_as_message(
                                        cmd_line,
                                        task_dir,
                                        log_files,
                                        default_session_id,
                                        default_stdout_path,
                                        default_pid,
                                        input_provider=None,
                                        output_callback=None,
                                        input_callback=None,
                                    )
                            _persist_runtime_command(
                                cmd_line, default_session_id, runtime_history
                            )
                    else:
                        time.sleep(0.05)
    except FileNotFoundError:
        print(f"{Colors.RED}[ERROR] File not found: {filepath}{Colors.RESET}")
    except PermissionError:
        print(f"{Colors.RED}[ERROR] Permission denied: {filepath}{Colors.RESET}")
    except KeyboardInterrupt:
        print(f"\n{Colors.YELLOW}[INFO] Interrupted by user.{Colors.RESET}")
    except Exception as e:
        print(f"{Colors.RED}[ERROR] Failed to stream file: {e}{Colors.RESET}")

    print(f"\n{Colors.CYAN}[INFO] Streaming stopped.{Colors.RESET}")


def _watched_owner_pid(
    default_pid: Optional[int],
    default_session_pid: Optional[int],
    default_stdout_path: Optional[str],
) -> Optional[int]:
    """Return the PID of the process that wrote the watched log file.

    A task agent runs with session tee disabled, so it writes only
    ``{session}.{pid}[.{task_id}].task.stdout`` and never a session stdout file.
    The PID embedded in the watched filename is therefore the task agent itself,
    and it is the only process that can answer for that row. Substituting the
    parent session PID would print the manager's metadata or history under the
    member's row, which is the defect this helper prevents.

    The parent session PID is used only when the watched file carries no PID of
    its own, which keeps a legacy or generic log resolvable instead of failing
    closed on a value the file never carried.
    """
    if type(default_pid) is int and default_pid > 0:
        return default_pid
    if default_stdout_path:
        parsed = _get_pid_from_stdout_path(default_stdout_path)
        if type(parsed) is int and parsed > 0:
            return parsed
    if type(default_session_pid) is int and default_session_pid > 0:
        return default_session_pid
    return None


def _handle_stream_command(
    cmd_line: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    input_provider: Optional[Callable[[str], Optional[str]]] = None,
    default_session_pid: Optional[int] = None,
) -> None:
    """
    Execute a command entered while streaming a log file.

    Supports ``/send`` (defaulting to the watched session), ``/ctx.btw``
    (inject an agent2llm message), ``/ctx.btw-all`` (broadcast an agent2llm
    message to discoverable PIDs in the watched session), ``/control``,
    ``/meta`` and ``/messages`` (print the watched session's history). Other
    runtime YAML commands remain available.

    Args:
        input_provider: Optional callable used to collect multi-line input
            in environments where ``input()`` is not available (e.g. the
            curses UI). Receives a prompt string and returns the collected
            text, or ``None`` if the user cancelled.
    """
    if not cmd_line:
        return

    parts = cmd_line.split(None, 1)
    cmd = parts[0].lower()
    if cmd == "/driver":
        print("[ERROR] /driver is only available in the ordinary workspace task list.")
        return
    if cmd == "/send":
        _handle_stream_send(
            cmd_line, task_dir, log_files, default_session_id,
            default_stdout_path, default_pid, input_provider=input_provider,
        )
        return
    if cmd == "/ctx.btw-all":
        _handle_stream_ctx_btw_all(
            cmd_line, task_dir, default_session_id, input_provider=input_provider,
        )
        return
    if cmd == "/ctx.btw":
        _handle_stream_ctx_btw(
            cmd_line, task_dir, default_pid=default_pid,
            input_provider=input_provider,
        )
        return
    if cmd == "/control" or cmd.startswith("/control."):
        _handle_stream_control(cmd_line, task_dir, default_stdout_path, default_pid)
        return
    if cmd.startswith("/agent."):
        _handle_stream_agent_instruction(
            cmd_line, task_dir, default_session_id,
            default_stdout_path, default_pid,
        )
        return
    if cmd == "/meta":
        _handle_stream_meta(
            task_dir, default_session_id, _watched_owner_pid(
                default_pid, default_session_pid, default_stdout_path
            )
        )
        return
    if cmd == "/messages":
        _handle_stream_messages(
            cmd_line, task_dir, default_session_id,
            _watched_owner_pid(default_pid, default_session_pid, default_stdout_path),
            is_task=is_task_stdout_path(default_stdout_path),
        )
        return
    if cmd == "/help":
        keyword = parts[1].strip() if len(parts) > 1 else None
        help_text.print_help(state.yaml_commands, state.current_scope, keyword=keyword)
        return
    matched = yaml_commands.match_yaml_command(cmd_line, task_dir)
    if matched is not None:
        instruction, variables = matched
        yaml_commands.handle_yaml_command(instruction, variables)
        return

    print(
        f"{Colors.RED}[ERROR] Unknown streaming command: {cmd_line}. "
        f"Use '/send [message]', '/ctx.btw [message]' (alias '/btw'), "
        f"'/ctx.btw-all [message]', '/control <command>', "
        f"'/agent.<instruction> [args...]' (alias '/model'), '/meta', "
        f"'/messages', '/help', "
        f"'q', 'quit', 'exit', or 'cd'. The leading '/' is optional.{Colors.RESET}"
    )


def _handle_stream_control(
    cmd_line: str,
    task_dir: str,
    default_stdout_path: Optional[str],
    default_pid: Optional[int],
) -> None:
    """Dispatch a runtime control command to the PID from the watched file."""
    matched = yaml_commands.match_yaml_command(cmd_line, task_dir)
    if matched is None:
        print(f"{Colors.RED}[ERROR] Could not match runtime control command.{Colors.RESET}")
        return

    pid = default_pid
    if pid is None and default_stdout_path:
        pid = get_file_pid(default_stdout_path)
    if pid is None:
        print(
            f"{Colors.RED}[ERROR] Could not resolve the watched session PID from the log file.{Colors.RESET}"
        )
        return

    instruction, variables = matched
    instruction = dict(instruction)
    instruction["shell"] = f"{instruction.get('shell', '')} -p '{{pid}}'"
    variables = dict(variables)
    variables["pid"] = str(pid)
    yaml_commands.handle_yaml_command(instruction, variables)

def _handle_stream_agent_instruction(
    cmd_line: str,
    task_dir: str,
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int],
) -> None:
    """Forward ``/agent.<instruction> [args...]`` through the control channel.

    This is a runtime-scope shortcut for
    ``/control.call_instruction {"instruction":"agent.<name>","args":[...]}``.
    Positional arguments are split on whitespace; keyword arguments are not
    supported. The watched session PID is required, matching ``/control``.
    """
    body = cmd_line[len("/agent."):].strip()
    parts = body.split()
    if not parts:
        print(
            f"{Colors.RED}[ERROR] Usage: /agent.<instruction> [args...]{Colors.RESET}"
        )
        return

    instruction_name = parts[0]
    args = parts[1:]

    pid = default_pid
    if pid is None and default_stdout_path:
        pid = get_file_pid(default_stdout_path)
    if pid is None:
        print(
            f"{Colors.RED}[ERROR] Could not resolve the watched session PID from the log file.{Colors.RESET}"
        )
        return

    matched = yaml_commands.match_yaml_command("/control.call_instruction", task_dir)
    if matched is None:
        print(
            f"{Colors.RED}[ERROR] Could not match runtime control command.{Colors.RESET}"
        )
        return

    payload = {"instruction": f"agent.{instruction_name}"}
    if args:
        payload["args"] = args

    instruction, variables = matched
    instruction = dict(instruction)
    instruction["shell"] = f"{instruction.get('shell', '')} -p '{{pid}}'"
    variables = dict(variables)
    if default_session_id:
        variables["session_id"] = default_session_id
    variables["args"] = json.dumps(payload, ensure_ascii=False)
    variables["pid"] = str(pid)
    yaml_commands.handle_yaml_command(instruction, variables)


def _handle_stream_meta(
    task_dir: str,
    session_id: Optional[str],
    session_pid: Optional[int],
) -> None:
    """Print the metadata file for the watched process.

    The watched file's own PID is used, so a task agent prints its own metadata
    rather than its manager's. The parent session PID is only a fallback for a
    log that carries no PID of its own.
    """
    if not session_id or session_pid is None:
        print(f"{Colors.RED}[ERROR] Session metadata is unavailable for this log.{Colors.RESET}")
        return

    meta_path = os.path.join(task_dir, f"{session_id}.{session_pid}.session.meta")
    try:
        with open(meta_path, "r", encoding="utf-8", errors="replace") as meta_file:
            content = meta_file.read()
    except OSError as exc:
        print(f"{Colors.RED}[ERROR] Could not read session metadata {meta_path}: {exc}{Colors.RESET}")
        return

    print(content, end="" if content.endswith("\n") else "\n")


def _handle_stream_messages(
    cmd_line: str,
    task_dir: str,
    session_id: Optional[str],
    session_pid: Optional[int],
    is_task: bool = False,
) -> None:
    """Print the watched process's history, exactly as workspace scope does.

    Runtime scope already knows which session is being watched, so the command
    takes no argument. The retrieval itself is delegated to
    ``retrieve.show_session_history``, the same function the workspace-scope
    ``messages`` alias uses, so both scopes print identical output for the same
    session. The row carries the watched file's own PID and its real kind, so a
    task agent resolves its own control channel instead of its manager's.
    """
    from cli_topsailai.retrieve import show_session_history

    parts = cmd_line.split(None, 1)
    if len(parts) > 1 and parts[1].strip():
        print(
            f"{Colors.RED}[ERROR] Usage: /messages (alias: messages). "
            f"Runtime scope already targets the watched session, so no "
            f"argument is accepted.{Colors.RESET}"
        )
        return

    if not session_id:
        print(
            f"{Colors.RED}[ERROR] No session is associated with this log file."
            f"{Colors.RESET}"
        )
        return

    row = None
    if session_pid is not None:
        row = {
            "session_id": session_id,
            "is_task": is_task,
            "pid": session_pid,
            "session_pid": session_pid,
        }
    show_session_history(
        session_id,
        task_dir,
        row=row,
        no_channel_message="No session ID available for this log file.",
    )


def _handle_stream_send(
    cmd_line: str,
    task_dir: str,
    log_files: List[dict],
    default_session_id: Optional[str],
    default_stdout_path: Optional[str],
    default_pid: Optional[int] = None,
    input_provider: Optional[Callable[[str], Optional[str]]] = None,
) -> None:
    """
    Handle ``/send`` while streaming, defaulting to the watched session.

    In runtime scope the watched session is already known, so any text after
    ``/send`` is treated as the message body.  When no message is provided,
    multi-line input is collected through the available input provider.
    """
    if default_session_id is None:
        print(
            f"{Colors.RED}[ERROR] No session associated with this log file.{Colors.RESET}"
        )
        return

    message: Optional[str] = cmd_line[len("/send"):].strip() or None

    if message is None:
        if input_provider is not None:
            message = input_provider(
                f"{Colors.CYAN}[INFO] Enter /send message (Ctrl+D to finish):{Colors.RESET}"
            )
        else:
            message = _read_multiline_input_for_send()
        if message is None:
            return

    send_message_to_session(
        default_session_id,
        message,
        task_dir,
        stdout_path=default_stdout_path,
        pid=default_pid,
    )
def _read_multiline_input_for_send() -> Optional[str]:
    """
    Read multi-line input until a standalone 'EOF' line is entered.

    Returns ``None`` if the user cancels with Ctrl+C.
    """
    print(
        f"{Colors.CYAN}[INFO] Enter message (type EOF on its own line to finish):{Colors.RESET}"
    )
    lines: List[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        except KeyboardInterrupt:
            print(f"\n{Colors.YELLOW}[INFO] Cancelled.{Colors.RESET}")
            return None
        if line == "EOF":
            break
        lines.append(line)
    return "\n".join(lines)


def _read_multiline_input_for_ctx_btw(prompt_command: str = "/ctx.btw") -> Optional[str]:
    """Read multi-line context input using the command-specific prompt."""
    print(
        f"{Colors.CYAN}[INFO] Enter {prompt_command} message (type EOF on its own line or Ctrl+D to finish):{Colors.RESET}"
    )
    lines: List[str] = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        except KeyboardInterrupt:
            print(f"\n{Colors.YELLOW}[INFO] Cancelled.{Colors.RESET}")
            return None
        if line == "EOF":
            break
        lines.append(line)
    return "\n".join(lines)

def _handle_stream_ctx_btw(
    cmd_line: str,
    task_dir: str,
    default_pid: Optional[int] = None,
    input_provider: Optional[Callable[[str], Optional[str]]] = None,
) -> None:
    """
    Handle ``/ctx.btw`` while streaming by delegating to the YAML command.

    The ``runtime`` scope and watched session ID are already set by
    ``stream_file``, so ``match_yaml_command`` can resolve the target
    session automatically.  Supports inline arguments as well as
    interactive multi-line input when no argument is provided.
    """
    matched = yaml_commands.match_yaml_command(cmd_line, task_dir)
    if matched is None:
        print(
            f"{Colors.RED}[ERROR] Could not match /ctx.btw command. "
            f"Is there a session associated with this log file?{Colors.RESET}"
        )
        return
    instruction, variables = matched

    # When no inline message is provided, collect multi-line input.  Use the
    # external provider (e.g. the curses UI) when available; otherwise fall
    # back to standard input so raw/legacy streaming modes also support
    # multi-line messages.
    if not variables.get("message", "").strip() and instruction.get("shell", ""):
        if input_provider is not None:
            message = input_provider(
                f"{Colors.CYAN}[INFO] Enter /ctx.btw message (Ctrl+D to finish):{Colors.RESET}"
            )
        else:
            message = _read_multiline_input_for_ctx_btw()
        if message is None:
            print(f"\n{Colors.YELLOW}[INFO] Cancelled.{Colors.RESET}")
            return
        message = message.strip()
        if not message:
            print(f"{Colors.RED}[ERROR] Message cannot be empty.{Colors.RESET}")
            return
        variables = dict(variables)
        variables["message"] = message

    # In runtime scope deliver only to the watched session PID so the agent2llm
    # message never broadcasts across other PIDs sharing the same session id.
    if default_pid is not None:
        variables = dict(variables)
        variables["pid"] = str(default_pid)

    yaml_commands.handle_yaml_command(instruction, variables)
def _handle_stream_ctx_btw_all(
    cmd_line: str,
    task_dir: str,
    default_session_id: Optional[str],
    input_provider: Optional[Callable[[str], Optional[str]]] = None,
) -> None:
    """Broadcast a validated runtime context message to named-session PIDs."""
    if not default_session_id or default_session_id in ("topsailai", "(temp)"):
        print(f"{Colors.RED}[ERROR] Broadcast requires a named session.{Colors.RESET}")
        return
    message = cmd_line[len("/ctx.btw-all"):].strip() or None
    if message is None:
        if input_provider is not None:
            message = input_provider(
                f"{Colors.CYAN}[INFO] Enter /ctx.btw-all message (Ctrl+D to finish):{Colors.RESET}"
            )
        else:
            message = _read_multiline_input_for_ctx_btw("/ctx.btw-all")
        if message is None:
            print(f"\n{Colors.YELLOW}[INFO] Cancelled.{Colors.RESET}")
            return
    if not message.strip():
        print(f"{Colors.RED}[ERROR] Message cannot be empty.{Colors.RESET}")
        return
    try:
        message.encode("utf-8")
    except UnicodeEncodeError:
        print(f"{Colors.RED}[ERROR] Message must be valid UTF-8.{Colors.RESET}")
        return
    if len(message.encode("utf-8")) > MESSAGE_LIMIT:
        print(f"{Colors.RED}[ERROR] Message exceeds the 1 MiB limit.{Colors.RESET}")
        return

    def report(kind, value):
        if kind == "snapshot":
            print(f"[INFO] Broadcast snapshot for session '{default_session_id}': {value} candidate(s).")
            return
        detail = f": {value.detail}" if value.detail else ""
        print(f"[INFO] PID {value.pid}: {value.status}{detail}")

    result = runtime_broadcast.broadcast_message(
        task_dir, default_session_id, message, progress_callback=report
    )
    counts = result.counts
    if not result.outcomes or (len(result.outcomes) == 1 and result.outcomes[0].pid == 0):
        status = result.outcomes[0].status if result.outcomes else "no_live_pids"
        print(f"{Colors.RED}[ERROR] Broadcast failed for session '{default_session_id}': {status}.{Colors.RESET}")
    print(
        f"[INFO] Broadcast summary: queued={counts['queued']}, skipped={counts['skipped']}, "
        f"failed={counts['failed']}, uncertain={counts['uncertain']}, "
        f"incomplete={str(result.incomplete).lower()}; "
        f"queueing does not confirm message consumption."
    )


def _format_pipe_payload(message: str) -> bytes:
    """Return the shared FIFO payload for compatibility with existing callers."""
    return format_pipe_payload(message)


def send_message_to_session(
    session_id: str,
    message: str,
    task_dir: str,
    timeout: float = 5.0,
    stdout_path: Optional[str] = None,
    pid: Optional[int] = None,
) -> bool:
    """
    Send a message to a running session through its named pipe.

    Session and task stdout files follow the conventions documented in
    README.md:
      - Session stdout: ``{session_id}.{pid}.session.stdout``
      - Task stdout: ``{session_id}.{pid}[.{other}].task.stdout``
      - ``topsailai`` as ``{session_id}`` means the session id is undefined
        and is displayed as ``(temp)``.

    PID resolution priority:
      1. ``pid`` argument when provided (e.g. from the task list entry).
      2. PID parsed from the stdout filename.
      3. PID discovered by scanning processes that currently have the stdout
         file open (``lsof`` / ``fuser``).

    Multi-line messages and payloads of at least 64 KiB are staged under the
    CLI workspace's ``.tmp`` directory before their bytes are streamed through
    the existing pipe protocol. The staged file is removed after every send
    attempt.

    Args:
        session_id: Target session identifier.
        message: Message text to send.
        task_dir: Task directory containing stdout/pipe files.
        timeout: Maximum seconds for opening and writing to the pipe.
        stdout_path: Exact stdout file path when known (e.g. from numeric
            selection), used to target temporary sessions precisely.
        pid: Optional process PID known to own the session. When provided,
            this takes precedence over filename parsing and process scanning.

    Returns:
        ``True`` if the message was sent, ``False`` otherwise.
    """
    if "EOF" in message.splitlines():
        print(
            f"{Colors.RED}[ERROR] Message contains a standalone 'EOF' line, "
            f"which conflicts with the session pipe terminator and would truncate "
            f"the message. Remove or alter that line before sending.{Colors.RESET}"
        )
        return False

    if stdout_path is None:
        stdout_path = _find_session_stdout_file(task_dir, session_id)
        if stdout_path is None:
            print(
                f"{Colors.RED}[ERROR] No stdout file found for session '{session_id}'.{Colors.RESET}"
            )
            return False
    elif not os.path.isfile(stdout_path):
        print(
            f"{Colors.RED}[ERROR] Stdout file not found: {stdout_path}.{Colors.RESET}"
        )
        return False

    # Resolve the session PID using the documented priority:
    #   1. Caller-supplied pid (e.g. from the task list entry).
    #   2. PID embedded in the stdout filename.
    #   3. PID from scanning open files (lsof / fuser).
    pipe_path: Optional[str] = None
    candidate_pipe: Optional[str] = None

    if pid is not None:
        candidate_pipe = _build_pipe_path(task_dir, session_id, pid)
        if os.path.exists(candidate_pipe):
            pipe_path = candidate_pipe

    if pipe_path is None:
        pid = _get_pid_from_stdout_path(stdout_path)
        if pid is not None:
            candidate_pipe = _build_pipe_path(task_dir, session_id, pid)
            if os.path.exists(candidate_pipe):
                pipe_path = candidate_pipe

    if pipe_path is None:
        pid = get_file_pid(stdout_path)
        if pid is not None:
            candidate_pipe = _build_pipe_path(task_dir, session_id, pid)
            if os.path.exists(candidate_pipe):
                pipe_path = candidate_pipe

    if pipe_path is None:
        if candidate_pipe is None:
            candidate_pipe = _build_pipe_path(task_dir, session_id, 0)
        print(
            f"{Colors.RED}[ERROR] Session '{session_id}' does not appear to be running "
            f"(no process owns its stdout file): {candidate_pipe}.{Colors.RESET}"
        )
        return False

    try:
        result = send_to_pipe(Path(os.path.abspath(pipe_path)), message, timeout=timeout)
        print(
            f"{Colors.GREEN}[INFO] Message sent to session '{session_id}' via "
            f"{pipe_path} ({result.bytes_written} bytes).{Colors.RESET}"
        )
        return True
    except PipeDeliveryError as exc:
        detail = str(exc)
        if exc.error_code == "timeout" and not exc.bytes_written:
            detail = "Timed out waiting for session to open the pipe for reading or writing"
        print(
            f"{Colors.RED}[ERROR] Failed to write to pipe {pipe_path}: {detail}"
            f"{Colors.RESET}"
        )
        return False


def handle_send_command(
    user_input: str, task_dir: str, log_files: List[dict]
) -> None:
    """
    Parse and execute the ``/send`` command.

    In session scope, the argument is the message.  In workspace scope, the
    first argument is a session ID or 1-based index, and the remainder is the
    message.  When no message is provided, interactive multi-line input is used.
    """
    stdout_path: Optional[str] = None
    pid: Optional[int] = None
    parts = user_input.split(None, 1)
    if len(parts) < 2:
        if state.current_scope == "session" and state.current_session_id:
            session_id = state.current_session_id
            message: Optional[str] = None
        else:
            print(
                f"{Colors.RED}[ERROR] Usage: /send <session_id_or_index> [message...] "
                f"or enter a session scope first with /cd.{Colors.RESET}"
            )
            return
    else:
        arg = parts[1]
        if state.current_scope == "session" and state.current_session_id:
            session_id = state.current_session_id
            message = arg
        else:
            sub_parts = arg.split(None, 1)
            target = _resolve_send_target_from_arg(sub_parts[0], log_files)
            if target is None:
                print(
                    f"{Colors.RED}[ERROR] Could not resolve session from "
                    f"'{sub_parts[0]}'.{Colors.RESET}"
                )
                return
            session_id, stdout_path, pid = target
            message = sub_parts[1] if len(sub_parts) > 1 else None

    if message is None:
        message = _read_multiline_input_for_send()
        if message is None:
            return

    if stdout_path is not None:
        send_message_to_session(
            session_id, message, task_dir, stdout_path=stdout_path, pid=pid
        )
    else:
        send_message_to_session(session_id, message, task_dir, pid=pid)
