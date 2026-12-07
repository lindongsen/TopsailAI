"""
Input utilities with timeout support.

This module provides helpers for reading user input in interactive
environments while respecting a timeout and preserving terminal echo.
"""

from __future__ import annotations

import atexit
import contextlib
import errno
import functools
import io
import json
import logging
import os
import readline
import subprocess
import select
import sys
import termios
import textwrap
import time
import typing

from topsailai.utils.env_tool import get_history_load_max_entries, resolve_python_interpreter
from topsailai.utils.print_tool import print_warning

logger = logging.getLogger(__name__)

# Upper bound on how many times one prompt may be re-issued before the input
# source is treated as unusable. Every retry is expected to consume a real user
# action (an empty line, a hook command, or a new message), so a source that
# keeps returning unusable input is not going to produce a message. The bound
# exists so a defect in the input source degrades into a clean end of input
# instead of an unbounded prompt loop.
MAX_INPUT_RETRY_COUNT = 999

# Length of one select() slice while an idle wakeup callback is installed, and
# the terminal helper's watchdog tick. The two values are deliberately equal:
# the helper reports the typing state once per tick, so the parent must poll at
# the same cadence to observe a change within one tick. A shorter slice would
# only add wakeups without new information.
AUTO_CONTINUE_POLL_INTERVAL_SECONDS = 0.2

# Upper bound on how many status bytes are drained per poll. The value is the
# kernel pipe capacity, so one drain always empties a full pipe.
STATUS_DRAIN_LIMIT = 65536


class InputTimeoutError(TimeoutError):
    """Raised when :func:`input_with_timeout` exceeds the requested timeout."""


class InputWakeup(Exception):
    """Raised when an idle input wait must hand control back to the caller.

    :func:`input_from_pipe` raises this instead of returning a value, because
    no input arrived: the caller's ``on_idle`` callback reported that work is
    waiting elsewhere. Returning an empty string would be indistinguishable
    from a closed channel, and every caller already treats an empty result as
    "no message", so the condition needs its own type.

    The exception is intentionally not a subclass of :class:`EOFError`: a
    caller that catches ``EOFError`` ends the session, while a wakeup must
    continue it.
    """


if typing.TYPE_CHECKING:
    TextIO = typing.TextIO
else:
    TextIO = typing.Any


@contextlib.contextmanager
def _configure_terminal(fd: int):
    """
    Context manager that enables canonical mode and echo on a terminal fd.

    Yields the original terminal settings so callers can compare or restore
    them manually. If the fd is invalid or not a terminal, yields None and
    does not modify the terminal.
    """
    old_settings = None
    try:
        old_settings = termios.tcgetattr(fd)
        new_settings = termios.tcgetattr(fd)
        # Ensure canonical mode and echo are enabled so typed characters are
        # visible without relying on the readline library state.
        new_settings[3] |= termios.ICANON | termios.ECHO
        # Without IUTF8 the kernel erases one byte per backspace in canonical
        # mode, so deleting a multi-byte character leaves a broken fragment.
        new_settings[0] |= getattr(termios, "IUTF8", 0)
        termios.tcsetattr(fd, termios.TCSADRAIN, new_settings)
    except Exception as exc:  # pragma: no cover - fd may not be a real tty
        logger.debug("Could not configure terminal for input_with_timeout: %s", exc)

    try:
        yield old_settings
    finally:
        if old_settings is not None:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
            except Exception as exc:  # pragma: no cover
                logger.debug(
                    "Could not restore terminal for input_with_timeout: %s", exc
                )


def input_with_timeout(
    prompt: str = "",
    timeout: float | None = None,
    default: str | None = None,
    stream: TextIO | None = None,
    output: TextIO | None = None,
    raise_on_timeout: bool = False,
) -> str | None:
    """
    Read a single line from *stream* with an optional timeout.

    On POSIX systems where *stream* is backed by a real terminal, this
    function explicitly enables canonical mode and echo so that the prompt
    and typed characters are visible, then waits up to *timeout* seconds for
    the user to press Enter.

    On non-POSIX systems, on streams without a file descriptor, or on
    non-interactive streams, the function returns *default* immediately so
    that callers do not block indefinitely.

    Parameters
    ----------
    prompt:
        Text to display before reading input.
    timeout:
        Maximum time to wait in seconds. ``None`` means wait indefinitely.
    default:
        Value returned when the timeout expires or when input is unavailable.
    stream:
        Input stream to read from. Defaults to ``sys.stdin``.
    output:
        Output stream to print the prompt to. Defaults to ``sys.stdout``.
    raise_on_timeout:
        If ``True``, raise :class:`InputTimeoutError` instead of returning
        *default* when the timeout expires.

    Returns
    -------
    The input line without the trailing newline, or *default* if the timeout
    expired or the stream cannot be used for interactive input.

    Raises
    ------
    InputTimeoutError:
        If *raise_on_timeout* is ``True`` and no input was received in time.
    """
    if stream is None:
        stream = sys.stdin
    if output is None:
        output = sys.stdout

    if prompt:
        output.write(prompt)
        output.flush()

    # No timeout requested: use a simple blocking readline.
    if timeout is None:
        try:
            line = stream.readline()
        except EOFError:
            return default
        if not line:
            return default
        return line.rstrip("\n")

    # Determine whether we can use POSIX terminal/select machinery.
    fd: int | None = None
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        fd = None

    is_tty = False
    if fd is not None:
        try:
            is_tty = stream.isatty()
        except Exception:
            is_tty = False

    if fd is None or not is_tty:
        # We cannot enforce a timeout safely on this stream without blocking
        # the caller. Return the default immediately.
        logger.debug(
            "input_with_timeout: stream is not a POSIX tty (fd=%s, isatty=%s); "
            "returning default",
            fd,
            is_tty,
        )
        return default

    # POSIX tty path: configure terminal for visible echo and canonical mode.
    line = ""
    deadline = time.monotonic() + float(timeout)
    with _configure_terminal(fd):
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                # In canonical mode select returns readable only after the user
                # presses Enter, so readline() will return immediately.
                readable, _, _ = select.select(
                    [stream], [], [], min(remaining, 0.1)
                )
                if readable:
                    try:
                        line = stream.readline()
                    except EOFError:
                        break
                    if line:
                        break
        except Exception as exc:  # pragma: no cover - stdin may be unavailable
            logger.debug("input_with_timeout read failed: %s", exc)

    if not line:
        if raise_on_timeout:
            raise InputTimeoutError(
                f"No input received within {timeout} seconds"
            )
        return default

    return line.rstrip("\n")


def _safe_unlink(path: str) -> None:
    """Remove *path* if it exists, ignoring errors."""
    abs_path = os.path.abspath(path)
    try:
        os.unlink(path)
        logger.info("Removed pipe file: %s", abs_path)
    except FileNotFoundError:
        logger.info("Pipe file already removed: %s", abs_path)
    except OSError as exc:  # pragma: no cover - defensive cleanup
        logger.error("Failed to remove pipe file %s: %s", abs_path, exc)


def _get_input_history_max_backup() -> int:
    """Return the maximum number of JSONL history backup files to keep.

    Reads ``TOPSAILAI_INPUT_HISTORY_MAX_BACKUP``. Defaults to ``1``.
    Values below ``0`` are treated as ``0`` (no backups kept).
    """
    value = os.getenv("TOPSAILAI_INPUT_HISTORY_MAX_BACKUP", "1")
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 1
    return max(count, 0)


def input_yes_or_no(tips: str, input_func=None) -> bool:
    """Prompt the user for a yes/no answer and return a boolean.

    ``input_func`` is the callable used to read user input. It is typically
    the agent-runtime input function (``get_agent_runtime_input()``) with a
    fallback to the builtin ``input()``. The caller is responsible for
    resolving it so that lower layers stay decoupled from thread-local
    storage.

    Only ``"yes"`` or ``"no"`` (case-insensitive, whitespace stripped) are
    accepted. Invalid input prints a hint and loops until a valid answer is
    given.

    Parameters
    ----------
    tips:
        Text to display before reading input.
    input_func:
        Callable used to read one line of input. If ``None``, the builtin
        ``input()`` is used.

    Returns
    -------
    ``True`` if the user entered ``"yes"``, ``False`` if the user entered
    ``"no"``.
    """
    if input_func is None:
        input_func = input

    while True:
        try:
            line = input_func(tips)
        except EOFError:
            # A closed input channel cannot answer, so it is treated as "no"
            # exactly like the ``None`` contract below. Callers invoke this
            # from inside ``except (KeyboardInterrupt, EOFError)`` handlers, so
            # letting the condition escape would replace a clean abort with a
            # traceback.
            return False
        if line is None:
            # Treat EOF / pipe close as "no" so callers do not loop forever.
            return False
        decision = line.strip().lower()
        if decision == "yes":
            return True
        if decision == "no":
            return False
        print("Please enter 'yes' or 'no'.")


def _stdin_is_tty() -> bool:
    """Return True when ``sys.stdin`` is an interactive terminal."""
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def _normalize_yes_no_default(default) -> bool:
    """Return the boolean applied when no answer arrives.

    Only ``"no"`` (case-insensitive, whitespace stripped) selects ``False``.
    Any other value, including ``None`` and invalid types, falls back to
    ``True`` so an unusable default never blocks a caller.
    """
    if isinstance(default, str) and default.strip().lower() == "no":
        return False
    return True


def _normalize_poll_interval(poll_interval) -> float:
    """Return a positive per-slice wait budget in seconds."""
    if isinstance(poll_interval, bool) or not isinstance(poll_interval, (int, float)):
        return 1.0
    value = float(poll_interval)
    if value != value or value <= 0:
        return 1.0
    return value


def _read_one_slice(reader, seconds: float) -> str | None:
    """Read at most one line within *seconds*, returning None when none arrived.

    ``reader`` is an optional ``(tips, timeout)`` callable. When it is None the
    terminal path of :func:`input_with_timeout` is used. A slice timeout and an
    end-of-input condition both yield None so the caller can keep polling.
    """
    if reader is None:
        return input_with_timeout(prompt="", timeout=seconds, default=None)
    try:
        return reader("", seconds)
    except (TimeoutError, EOFError):
        return None


def input_yes_or_no_with_timeout(
    tips: str,
    timeout: float | None = None,
    default: str = "yes",
    input_func=None,
    poll_interval: float = 1.0,
    on_poll=None,
) -> bool:
    """Prompt for a yes/no answer within an overall time budget.

    This is the timeout-aware counterpart of :func:`input_yes_or_no`. It is
    deliberately generic: it knows only the words ``yes`` and ``no`` and never
    interprets what the answer means to a caller.

    The wait is sliced into short polls of *poll_interval* seconds. After every
    slice that produced no answer, *on_poll* is invoked. A caller can therefore
    keep a long wait responsive to unrelated signals by passing a callback that
    raises or otherwise reacts between slices.

    Parameters
    ----------
    tips:
        Banner printed once before the first read. It is printed with a plain
        ``print(..., flush=True)`` so it stays visible when framework display
        output is disabled.
    timeout:
        Overall budget in seconds. ``None``, ``0``, negative, or invalid values
        wait indefinitely.
    default:
        ``"yes"`` or ``"no"``, applied when the budget expires or when no
        interactive input channel exists. Any other value means ``"yes"``.
    input_func:
        Optional ``(tips, timeout) -> str | None`` callable, typically the
        agent-runtime input-with-timeout function. When omitted, the terminal
        path of :func:`input_with_timeout` is used if ``sys.stdin`` is a TTY.
    poll_interval:
        Per-slice wait budget in seconds. Non-positive or invalid values fall
        back to ``1.0``.
    on_poll:
        Optional callable invoked between slices that produced no answer.

    Returns
    -------
    ``True`` for ``yes``, ``False`` for ``no``. The configured *default* is
    returned when the budget expires or no input channel is available.
    """
    fallback = _normalize_yes_no_default(default)
    if tips:
        print(tips, flush=True)

    base_slice = _normalize_poll_interval(poll_interval)

    deadline = None
    if timeout is not None:
        try:
            budget = float(timeout)
        except (TypeError, ValueError):
            budget = 0.0
        if budget > 0:
            deadline = time.monotonic() + budget

    reader = input_func
    if reader is None and not _stdin_is_tty():
        logger.warning(
            "input_yes_or_no_with_timeout: no interactive input channel "
            "available; applying default '%s'",
            "yes" if fallback else "no",
        )
        return fallback

    while True:
        slice_seconds = base_slice
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning(
                    "input_yes_or_no_with_timeout: no answer within %s seconds; "
                    "applying default '%s'",
                    timeout,
                    "yes" if fallback else "no",
                )
                return fallback
            slice_seconds = min(base_slice, remaining)

        line = _read_one_slice(reader, slice_seconds)
        if line is not None:
            decision = line.strip().lower()
            if decision in ("yes", "y"):
                return True
            if decision in ("no", "n"):
                return False
            if decision:
                print("Please enter 'yes' or 'no'.")

        if on_poll is not None:
            on_poll()


def _get_input_history_max_size() -> int:
    """Return the maximum JSONL history file size in bytes before rotation.

    Reads ``TOPSAILAI_INPUT_HISTORY_MAX_SIZE``. Defaults to ``1048576``
    (1 MiB). Values below ``0`` disable size-based rotation.
    """
    value = os.getenv("TOPSAILAI_INPUT_HISTORY_MAX_SIZE", "1048576")
    try:
        size = int(value)
    except (TypeError, ValueError):
        size = 1048576
    return max(size, 0)


def _rotate_input_history_jsonl(history_file: str) -> None:
    """Rotate *history_file* when it exceeds the configured size limit.

    Existing backups are shifted by one index (``.1`` -> ``.2``, ...) and
    backups beyond ``TOPSAILAI_INPUT_HISTORY_MAX_BACKUP`` are removed.
    If rotation fails, the error is logged and the caller continues with
    the original file.
    """
    if not history_file or not os.path.exists(history_file):
        return

    max_size = _get_input_history_max_size()
    if max_size <= 0:
        return

    try:
        current_size = os.path.getsize(history_file)
    except OSError as exc:
        logger.debug("Could not stat JSONL history %s: %s", history_file, exc)
        return

    if current_size <= max_size:
        return

    max_backup = _get_input_history_max_backup()
    base, ext = os.path.splitext(history_file)

    try:
        # Remove the oldest backup if it exists.
        oldest = f"{base}.{max_backup}{ext}"
        if max_backup > 0 and os.path.exists(oldest):
            os.remove(oldest)
            logger.info("Removed oldest JSONL history backup: %s", oldest)

        # Shift existing backups upward.
        for i in range(max_backup - 1, 0, -1):
            src = f"{base}.{i}{ext}"
            dst = f"{base}.{i + 1}{ext}"
            if os.path.exists(src):
                os.replace(src, dst)
                logger.info("Rotated JSONL history backup: %s -> %s", src, dst)

        # Move the current file to .1 (only if we keep at least one backup).
        if max_backup > 0:
            dst = f"{base}.1{ext}"
            os.replace(history_file, dst)
            logger.info("Rotated JSONL history: %s -> %s", history_file, dst)
        else:
            os.remove(history_file)
            logger.info("Removed oversized JSONL history: %s", history_file)
    except OSError as exc:
        logger.error("Failed to rotate JSONL history %s: %s", history_file, exc)


def load_input_history_jsonl(
    history_file: str, *, max_entries: int | None = None
) -> list[dict]:
    """Load JSONL input history from *history_file*.

    Each line must be a JSON object. Lines that cannot be parsed are skipped.
    Only the most recent ``max_entries`` records are returned. When
    ``max_entries`` is not provided, the value from
    ``get_history_load_max_entries()`` is used.

    Returns a list of history entries ordered from oldest to newest.
    """
    if max_entries is None:
        max_entries = get_history_load_max_entries()
    entries: list[dict] = []
    if not history_file or not os.path.exists(history_file):
        return entries
    try:
        with open(history_file, "r", encoding="utf-8") as fd:
            for line in fd:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    if isinstance(entry, dict) and "text" in entry:
                        entries.append(entry)
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.debug("Could not load JSONL history %s: %s", history_file, exc)
    if max_entries > 0 and len(entries) > max_entries:
        entries = entries[-max_entries:]
    return entries


def append_input_history_jsonl(
    history_file: str, session_id: str, text: str
) -> None:
    """Append a single message to the JSONL history file.

    The entry is written as ``{"ts": <ISO8601>, "session_id": ..., "text": ...}``.
    The parent directory is created if it does not exist. When the file
    exceeds ``TOPSAILAI_INPUT_HISTORY_MAX_SIZE`` bytes, it is rotated and
    the oldest backup beyond ``TOPSAILAI_INPUT_HISTORY_MAX_BACKUP`` is
    removed.
    """
    if not history_file or not text:
        return
    # A lone surrogate reaches this point when terminal input was decoded from
    # a partial multi-byte sequence. It cannot be encoded as UTF-8, so replace
    # it instead of losing the whole history entry.
    safe_text = text.encode("utf-8", "replace").decode("utf-8")
    try:
        parent = os.path.dirname(history_file)
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)
        _rotate_input_history_jsonl(history_file)
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
            "session_id": session_id or "",
            "text": safe_text,
        }
        with open(history_file, "a", encoding="utf-8") as fd:
            fd.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except (OSError, UnicodeEncodeError) as exc:
        logger.debug("Could not append JSONL history %s: %s", history_file, exc)



def _flatten_completion_data(data: typing.Any) -> list[str]:
    """Flatten completion definitions into a sorted string list.

    Supports:
    - A flat list of strings
    - A dict with a ``completions`` key containing a list of completion
      entries.  Each entry may be a plain string or a dict with at least a
      ``text`` key.  Dict entries may also provide ``aliases`` (a list of
      alternative strings that expand to ``text``).
    - A flat dict whose values are completion entry dicts.
    """
    items: set[str] = set()

    def _collect_entry(entry: typing.Any) -> None:
        if isinstance(entry, str):
            items.add(entry)
        elif isinstance(entry, dict):
            text = entry.get("text")
            if isinstance(text, str):
                items.add(text)
            for alias in entry.get("aliases", []):
                if isinstance(alias, str):
                    items.add(alias)

    def _collect(value: typing.Any) -> None:
        if isinstance(value, list):
            for item in value:
                _collect_entry(item)
        elif isinstance(value, dict):
            if "completions" in value:
                _collect(value["completions"])
            else:
                for item in value.values():
                    _collect_entry(item)

    if isinstance(data, dict) and "completions" in data:
        _collect(data["completions"])
    elif isinstance(data, dict):
        _collect(data)
    elif isinstance(data, list):
        _collect(data)
    return sorted(items)


def load_input_completions(completion_file: str | None) -> list[str]:
    """Load TAB completion items from a JSON file.

    The JSON file may define completions as either a flat list of strings or
    an object with a ``completions`` key containing entry dicts.  Each entry
    dict has a ``text`` field and optionally ``aliases``.  Missing or
    malformed files are ignored.
    """
    completions: list[str] = []
    if not completion_file or not os.path.exists(completion_file):
        return completions
    try:
        with open(completion_file, "r", encoding="utf-8") as fd:
            data = json.load(fd)
        completions = _flatten_completion_data(data)
    except Exception as exc:
        logger.debug("Could not load input completions %s: %s", completion_file, exc)
    return completions


def _ensure_fifo(pipe_path: str) -> None:
    """Create a FIFO at *pipe_path*, ensuring the parent directory exists."""
    parent = os.path.dirname(pipe_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        os.mkfifo(pipe_path)
    except FileExistsError:
        import stat
        if not stat.S_ISFIFO(os.lstat(pipe_path).st_mode):
            raise ValueError(f"Pipe endpoint is not a FIFO: {pipe_path}")


def _strip_eof_marker(text: str, eof_marker: str) -> str:
    """Return *text* with the first standalone *eof_marker* line removed."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line == eof_marker:
            lines = lines[:i]
            break
    return "\n".join(lines)


def _has_eof_marker(decoded: str, eof_marker: str) -> bool:
    """Check whether *decoded* ends with a standalone EOF marker line."""
    return decoded.endswith(f"\n{eof_marker}")


# Buffer for leftover content read from a pipe when single_line=True.
# Keyed by pipe path so that multiple _input() calls in Strategy A can
# return one line at a time from a multi-line pipe message.
_pipe_leftover_buffer: dict[str, list[str]] = {}


def _get_buffered_line(pipe_path: str, eof_marker: str = "EOF") -> str | None:
    """Return and consume the next buffered line for *pipe_path*.

    The EOF marker line is consumed and returned as an empty string so that
    callers can detect end-of-input while still receiving genuine empty lines
    as content when *raise_eof_error* is not enabled.

    Returns ``None`` when no buffered lines remain.
    """
    lines = _pipe_leftover_buffer.get(pipe_path)
    if not lines:
        return None
    line = lines.pop(0)
    if not lines:
        del _pipe_leftover_buffer[pipe_path]
    if line == eof_marker:
        return ""
    return line


def _strip_eof_suffix(text: str, eof_marker: str) -> tuple[str, bool]:
    """Strip the first standalone EOF marker and everything after it.

    The marker is recognized when:
    - the text contains ``\\n{eof_marker}\\n`` (marker on its own line
      followed by more content), or
    - the text ends with ``\\n{eof_marker}`` (marker as the final line).

    After stripping, the result is ``str.strip()``-ed so callers receive
    clean input.
    """
    marker_prefix = "\n" + eof_marker
    embedded = marker_prefix + "\n"
    idx = text.find(embedded)
    if idx != -1:
        return text[:idx].strip(), True
    eof_seen = text.endswith(marker_prefix)
    if eof_seen:
        text = text[: -len(marker_prefix)]
    return text.strip(), eof_seen


def _buffer_leftover(pipe_path: str, text: str) -> None:
    """Store leftover lines from *text* for later single-line reads."""
    if not text:
        return
    lines = text.splitlines()
    if not lines:
        return
    _pipe_leftover_buffer[pipe_path] = lines


def _clear_leftover_buffer(pipe_path: str) -> None:
    """Discard any buffered lines for *pipe_path*."""
    _pipe_leftover_buffer.pop(pipe_path, None)


def _set_nonblocking(fd: int) -> int:
    """Set *fd* to non-blocking mode and return the original flags.

    Returns -1 if the fd cannot be configured (e.g. on platforms without
    ``fcntl`` or when the fd is invalid).
    """
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows fallback
        return -1
    try:
        original = fcntl.fcntl(fd, fcntl.F_GETFL)
        fcntl.fcntl(fd, fcntl.F_SETFL, original | os.O_NONBLOCK)
        return original
    except OSError:
        return -1


def _restore_fd_flags(fd: int, original: int) -> None:
    """Restore *fd* flags to *original* if possible."""
    if original < 0:
        return
    try:
        import fcntl
        fcntl.fcntl(fd, fcntl.F_SETFL, original)
    except OSError:  # pragma: no cover - fd may have been closed
        pass


def _is_stdout_terminal() -> bool:
    """Return whether stdout is a terminal.

    Readline only enters its editing mode when stdout is a terminal, so
    ``readline.get_line_buffer()`` stays empty when stdout is redirected. The
    typing report depends on that buffer, so this predicate decides whether the
    suppression can work at all. Any failure to inspect stdout is treated as
    "not a terminal", because that is the safe answer: it warns rather than
    silently claiming a capability that may not exist.
    """
    try:
        return bool(sys.stdout.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def _read_available(fd: int) -> bytes:
    """Read available data from a non-blocking file descriptor."""
    try:
        return os.read(fd, 4096)
    except BlockingIOError:
        return b""
    except OSError as exc:
        if exc.errno == errno.EAGAIN:
            return b""
        raise


def _drain_status(fd: int) -> tuple[bytes | None, bool]:
    """Drain every pending status byte and report the newest one plus EOF.

    The helper reports its typing state once per tick, so a poll that arrives
    late finds several reports queued. Only the last one describes the present,
    and keeping an older byte would leave the state one or more ticks behind.
    Reading a single byte per poll has the same defect in the other direction:
    the backlog then grows without bound while the state stays stale.

    Returns:
        A ``(newest, eof)`` pair. ``newest`` is the last byte read, or ``None``
        when nothing was pending. ``eof`` is ``True`` when the pipe reported
        end-of-file, which means the helper exited: the caller must stop
        watching this descriptor, because leaving it in the select set makes
        ``select()`` return immediately forever. EOF is reported separately
        from ``newest`` because a drain can read a final report and then hit
        EOF in the same call, and both facts must reach the caller.
    """
    newest: bytes | None = None
    for _ in range(STATUS_DRAIN_LIMIT):
        try:
            data = os.read(fd, STATUS_DRAIN_LIMIT)
        except BlockingIOError:
            break
        except OSError as exc:
            if exc.errno == errno.EAGAIN:
                break
            raise
        if not data:
            return newest, True
        newest = data[-1:]
    return newest, False


def _spawn_terminal_input_subprocess(
    prompt: str,
    *,
    timeout: float | None = None,
    stdin_fd: int | None = None,
    history_file: str | None = None,
    completion_file: str | None = None,
    max_entries: int | None = None,
    output: TextIO | None = None,
    status_write_fd: int | None = None,
) -> tuple[subprocess.Popen | None, int]:
    """Spawn a helper process that reads a terminal line and forwards it.

    The helper reads from the caller's terminal *stdin_fd* (which must be a
    terminal), calls ``input(prompt)`` (enabling GNU readline / arrow keys),
    and writes the collected line to an anonymous pipe.  The parent monitors
    the read end of that pipe, so terminal input never blocks pipe input and
    vice versa.

    If *history_file* is provided, it is treated as a JSONL file where each
    line is ``{"ts": ..., "session_id": ..., "text": ...}``.  The ``text``
    values are loaded into readline history so the user can navigate previous
    messages with the UP/DOWN arrow keys. Only the most recent
    *max_entries* history items are loaded; when ``None`` the value from
    ``get_history_load_max_entries()`` is used.

    If *completion_file* is provided, it is treated as a JSON file containing
    completion entries.  Each entry may be a plain string or an object with
    ``text`` and optional ``aliases``.  Aliases expand to ``text`` when
    completed.

    Parameters
    ----------
    prompt:
        Prompt string displayed by the helper's ``input()`` call.
    timeout:
        Maximum time in seconds to wait for terminal input. ``None`` waits
        indefinitely.
    stdin_fd:
        File descriptor of the terminal to read from.  When ``None``, the
        helper inherits the parent's fd 0.
    history_file:
        Optional path to a JSONL history file to preload into readline.
    completion_file:
        Optional path to a JSON file containing TAB completion candidates.
    max_entries:
        Maximum number of recent history entries to load. ``None`` uses the
        configured default.
    status_write_fd:
        Optional write end of a pipe the helper uses to report whether the
        human is currently typing. The caller creates the pipe and keeps the
        read end, because the helper's return shape is a two-tuple that
        existing callers unpack positionally. When ``None`` the helper reports
        nothing and the parent never learns the typing state.

    Returns
    -------
    A ``(Popen, read_fd)`` tuple, or ``(None, None)`` if the platform is not
    POSIX or the helper cannot be spawned.
    """
    if sys.platform == "win32" or not hasattr(os, "mkfifo"):
        return None, None

    if max_entries is None:
        max_entries = get_history_load_max_entries()

    if output is None:
        output = sys.stdout

    if prompt:
        output.write(prompt)
        output.write("\n")
        output.flush()
        prompt = ""

    read_fd, write_fd = os.pipe()
    expected_parent_pid = os.getpid()
    watchdog_interval = AUTO_CONTINUE_POLL_INTERVAL_SECONDS

    if status_write_fd is not None:
        # The helper writes from inside a signal handler, so a blocking write
        # would freeze the terminal once the pipe fills. Non-blocking makes a
        # full pipe drop the byte instead, and the next tick resends it.
        _set_nonblocking(status_write_fd)
        # Typing detection reads readline's line buffer, and readline only
        # enters its editing mode when stdout is a terminal. With stdout
        # redirected to a pipe or a file the buffer stays empty forever, so the
        # helper reports idle on every tick and the wakeup fires while the human
        # is typing. Nothing else reports that, so warn once here rather than
        # let the suppression fail silently.
        if not _is_stdout_terminal():
            print_warning(
                "Typing detection is unavailable because stdout is not a "
                "terminal; an idle wakeup may interrupt an in-progress line"
            )

    helper = textwrap.dedent(
        f'''import json
import os
import readline
import signal
import sys
import termios

write_fd = {write_fd}
status_write_fd = {status_write_fd}
prompt = {prompt!r}
timeout = {timeout!r}
history_file = {history_file!r}
completion_file = {completion_file!r}
max_entries = {max_entries!r}
expected_parent_pid = {expected_parent_pid}
watchdog_interval = {watchdog_interval!r}

def _restore_termios():
    try:
        termios.tcsetattr(0, termios.TCSADRAIN, old_termios)
    except Exception:
        pass

def _exit_helper():
    _restore_termios()
    sys.exit(0)

def _report_typing():
    # Report the typing state once per tick, unconditionally. Reporting only
    # on change would make "helper alive but silent" indistinguishable from
    # "human stopped typing", so the parent could never tell a stale state
    # from a current one. A dropped byte is harmless because the next tick
    # sends the state again.
    if status_write_fd is None:
        return
    try:
        typing = bool(readline.get_line_buffer())
        os.write(status_write_fd, b"1" if typing else b"0")
    except OSError:
        # A full pipe (EAGAIN) or a closed reader (EPIPE) must never block or
        # kill the helper: blocking here would freeze the terminal inside a
        # signal handler, and the next tick resends the state anyway.
        pass

def _alarm_handler(signum, frame):
    if timeout is not None:
        _exit_helper()
    if os.getppid() != expected_parent_pid:
        _exit_helper()
    try:
        termios.tcgetattr(0)
    except Exception:
        _exit_helper()
    _report_typing()
    signal.setitimer(signal.ITIMER_REAL, watchdog_interval)

def _term_handler(signum, frame):
    _exit_helper()

old_termios = None
try:
    old_termios = termios.tcgetattr(0)
except Exception:
    pass

signal.signal(signal.SIGALRM, _alarm_handler)
signal.signal(signal.SIGTERM, _term_handler)

# Preload JSONL history so UP/DOWN arrow keys recall previous messages.
if history_file:
    try:
        history_entries = []
        with open(history_file, "r", encoding="utf-8") as fd:
            for line in fd:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    text = entry.get("text", "")
                    if text:
                        history_entries.append(text)
                except Exception:
                    continue
        if max_entries > 0 and len(history_entries) > max_entries:
            history_entries = history_entries[-max_entries:]
        for text in history_entries:
            readline.add_history(text)
    except Exception:
        pass
# Load TAB completion candidates from JSON.  Aliases expand to text.
_completion_map = {{}}

def _register(entry):
    if isinstance(entry, str):
        _completion_map[entry] = entry
    elif isinstance(entry, dict):
        text = entry.get("text")
        if isinstance(text, str):
            _completion_map[text] = text
            for alias in entry.get("aliases", []):
                if isinstance(alias, str):
                    _completion_map[alias] = text

def _load_completions(value):
    if isinstance(value, list):
        for item in value:
            _register(item)
    elif isinstance(value, dict):
        if "completions" in value:
            _load_completions(value["completions"])
        else:
            for item in value.values():
                _register(item)

if completion_file:
    try:
        with open(completion_file, "r", encoding="utf-8") as fd:
            data = json.load(fd)
        if data is not None:
            _load_completions(data)
    except Exception:
        pass

_candidates = sorted(set(_completion_map.keys()))

def _completer(text, state):
    matches = [_completion_map[c] for c in _candidates if c.startswith(text)]
    matches = sorted(set(matches))
    if state < len(matches):
        return matches[state]
    return None

if _candidates:
    readline.set_completer(_completer)
    readline.parse_and_bind("tab: complete")
    # Keep leading '/' as part of the completion word so slash
    # commands like /help can be completed from "/h".
    readline.set_completer_delims(
        readline.get_completer_delims().replace("/", "")
    )

eof_or_interrupt = False
try:
    alarm_delay = (
        max(float(timeout), 0.001)
        if timeout is not None
        else watchdog_interval
    )
    signal.setitimer(signal.ITIMER_REAL, alarm_delay)
    try:
        line = input(prompt)
    except (TimeoutError, EOFError, KeyboardInterrupt, OSError):
        eof_or_interrupt = True
finally:
    signal.alarm(0)
    _restore_termios()

if eof_or_interrupt:
    # Signal EOF/interrupt by closing the write end without writing.
    try:
        os.close(write_fd)
    except Exception:
        pass
else:
    try:
        # Write explicit UTF-8 bytes: the parent decodes this pipe as UTF-8,
        # while text mode would use the helper's locale encoding and silently
        # drop the line when that locale is ASCII.
        with os.fdopen(write_fd, "wb", closefd=True) as fifo:
            fifo.write((line + chr(10)).encode("utf-8"))
    except Exception:
        pass
'''
    )
    try:
        # The helper must decode its stdin as UTF-8 regardless of the parent's
        # locale. Under an ASCII locale Python decodes each input byte as a lone
        # surrogate, so CJK text reaches the parent already corrupted.
        helper_env = dict(os.environ)
        helper_env["PYTHONIOENCODING"] = "utf-8"
        popen_kwargs: dict[str, typing.Any] = {
            "stdout": None,
            "stderr": None,
            "pass_fds": [write_fd],
            "env": helper_env,
        }
        if status_write_fd is not None:
            popen_kwargs["pass_fds"].append(status_write_fd)
        if stdin_fd is not None:
            popen_kwargs["stdin"] = stdin_fd
        proc = subprocess.Popen(
            [resolve_python_interpreter(), "-c", helper],
            **popen_kwargs,
        )
        os.close(write_fd)
        if status_write_fd is not None:
            # The helper owns the only remaining write end, so a closed status
            # pipe is exactly the signal that the helper has exited.
            os.close(status_write_fd)
        return proc, read_fd
    except OSError:  # pragma: no cover - process spawn may fail in restricted envs
        os.close(read_fd)
        os.close(write_fd)
        return None, None

def input_from_pipe(
    pipe_path: str,
    *,
    timeout: float | None = None,
    encoding: str = "utf-8",
    eof_marker: str = "EOF",
    raise_eof_error: bool = False,
    single_line: bool = False,
    prompt: str = "",
    cleanup_pipe: bool = True,
    history_file: str | None = None,
    completion_file: str | None = None,
    on_idle: typing.Callable[[], bool] | None = None,
    idle_interval: float | None = None,
) -> str:
    """Read a message from a named pipe (FIFO).

    Creates the FIFO at *pipe_path* and waits for input.  When the caller's
    ``sys.stdin`` is a real terminal, a small helper process is spawned that
    calls ``input()`` on the terminal (enabling GNU readline / arrow keys) and
    forwards the collected line through a separate anonymous pipe.  The main
    loop monitors both the FIFO and the helper pipe, so pipe input remains
    non-blocking and takes priority over terminal input.

    By default the FIFO is removed before returning.  Pass
    *cleanup_pipe=False* when the caller wants to keep the FIFO alive for
    subsequent reads (for example, session-scoped pipes that receive multiple
    messages during the process lifetime).

    When *single_line* is ``True`` and the pipe delivers more than one line,
    the first line is returned and the remaining lines are buffered under
    *pipe_path* for subsequent calls. This makes multi-line pipe input work
    when a sender writes several lines at once.

    If *history_file* is provided, it is treated as a JSONL file where each
    line is ``{"ts": ..., "session_id": ..., "text": ...}``.  The ``text``
    values are loaded into the helper's readline history so the user can
    navigate previous messages with the UP/DOWN arrow keys.

    If *completion_file* is provided, it is treated as a JSON file containing
    completion entries.  Each entry may be a plain string or an object with
    ``text`` and optional ``aliases``.  These strings are registered as TAB
    completion candidates in the helper's readline completer.

    Parameters
    ----------
    pipe_path:
        Absolute path to the FIFO to create and read from.
    timeout:
        Maximum time in seconds to wait for input. ``None`` waits
        indefinitely.
    encoding:
        Encoding used to decode bytes read from the pipe.
    eof_marker:
        Optional marker that terminates input when seen on its own line.
        The marker line and anything after it is stripped from the result.
        The marker is recognized when it appears as a standalone line
        preceded by a newline (``\\n{eof_marker}``), either at the end of
        the input or followed by another newline (``\\n{eof_marker}\\n``).
    raise_eof_error:
        When ``True`` and the EOF marker is detected, raise :class:`EOFError`
        instead of returning the stripped content. Defaults to ``False`` for
        backward compatibility.
        When ``True``, return the first line of input (everything before
        the first ``\\n``). Any remaining content is buffered for the next
        call with the same *pipe_path*.
    prompt:
        Prompt displayed to the user when terminal input is used.
    cleanup_pipe:
        When ``True`` (the default), the FIFO is removed before returning.
        When ``False``, the caller is responsible for cleanup.
    history_file:
        Optional path to a JSONL history file to preload into the terminal
        helper's readline history.
    completion_file:
        Optional path to a JSON file containing TAB completion candidates.
    on_idle:
        Optional callback invoked when one *idle_interval* slice passes with no
        input and the human is not typing. Returning ``True`` raises
        :class:`InputWakeup` so the caller can act on work that is waiting
        elsewhere instead of blocking until the human types. When ``None`` the
        wait is a single blocking ``select()`` and behaviour is unchanged.
    idle_interval:
        Length in seconds of one idle slice. Only used when *on_idle* is set.
        ``None`` uses :data:`AUTO_CONTINUE_POLL_INTERVAL_SECONDS`.

    Returns
    -------
    The decoded message read from the pipe or from the terminal helper.

    Raises
    ------
    NotImplementedError:
        If the platform does not support named pipes.
    TimeoutError:
        If *timeout* seconds pass without receiving any data.
    EOFError:
        If *raise_eof_error* is ``True`` and the EOF marker is detected.
    InputWakeup:
        If *on_idle* reports that work is waiting elsewhere.
    """
    if getattr(os, "mkfifo", None) is None:
        raise NotImplementedError("Named pipes are not supported on this platform")

    buffered_lines = _pipe_leftover_buffer.get(pipe_path)
    buffered_eof = bool(buffered_lines and buffered_lines[0] == eof_marker)
    buffered = _get_buffered_line(pipe_path, eof_marker)
    if buffered is not None:
        if raise_eof_error and buffered_eof:
            raise EOFError(f"EOF marker '{eof_marker}' reached")
        return buffered

    _ensure_fifo(pipe_path)

    cleanup = functools.partial(_safe_unlink, pipe_path)
    if cleanup_pipe:
        atexit.register(cleanup)

    pipe_fd: int | None = None
    terminal_helper: subprocess.Popen | None = None
    helper_read_fd: int | None = None
    status_read_fd: int | None = None
    status_write_fd: int | None = None

    def _maybe_return_single_line(
        decoded: str, eof_seen: bool = False
    ) -> str | None:
        """Return the first line and buffer the rest when applicable.

        When *eof_seen* is True and *decoded* contains no newline, the entire
        decoded content is treated as a single line terminated by the EOF
        marker and is returned as-is. The EOF marker itself is buffered so
        that the next single-line read can detect end-of-input.
        """
        newline_pos = decoded.find("\n")
        if newline_pos != -1:
            first_line = decoded[:newline_pos]
            leftover = decoded[newline_pos + 1 :]
            if eof_seen:
                # Preserve the EOF marker as a terminator for subsequent
                # single-line reads.
                leftover = leftover + "\n" + eof_marker
            _buffer_leftover(pipe_path, leftover)
            return first_line
        # No newline in the payload.
        if eof_seen:
            # The whole decoded content is the only line. Buffer the EOF
            # marker so the next single-line read signals end-of-input.
            _buffer_leftover(pipe_path, eof_marker)
            return decoded
        return None

    def _process_chunks(chunks: list[bytes]) -> str | None:
        """Decode accumulated chunks and return if a complete result is ready."""
        try:
            decoded = b"".join(chunks).decode(encoding)
        except UnicodeDecodeError:
            return None

        cleaned, eof_seen = _strip_eof_suffix(decoded, eof_marker)
        if eof_seen:
            if single_line:
                result = _maybe_return_single_line(cleaned, eof_seen=True)
                if result is not None:
                    return result
                if raise_eof_error:
                    raise EOFError(f"EOF marker '{eof_marker}' reached")
                return cleaned
            if raise_eof_error:
                raise EOFError(f"EOF marker '{eof_marker}' reached")
            return cleaned

        # A body newline is not a message boundary. Keep the read descriptor
        # open until the terminator arrives or the writer closes.
        return None

    try:
        # Open the FIFO non-blocking so select can poll it.
        pipe_fd = os.open(pipe_path, os.O_RDONLY | os.O_NONBLOCK)

        # The status pipe carries one byte per helper tick describing whether
        # the human is typing. The caller creates it so the helper's return
        # shape stays a two-tuple, which existing callers unpack positionally.
        if on_idle is not None:
            status_read_fd, status_write_fd = os.pipe()

        # If stdin is a real terminal, spawn a helper that owns terminal input.
        # The helper writes to a separate pipe, so the main loop can monitor
        # both the FIFO and the terminal without blocking on either.
        try:
            stdin_fd = sys.stdin.fileno()
            if os.isatty(stdin_fd):
                terminal_helper, helper_read_fd = _spawn_terminal_input_subprocess(
                    prompt=prompt,
                    timeout=timeout,
                    stdin_fd=stdin_fd,
                    history_file=history_file,
                    completion_file=completion_file,
                    status_write_fd=status_write_fd,
                )
                # The helper now owns the only write end. Keeping a copy here
                # would hide the helper's exit, because the pipe would never
                # report EOF.
                status_write_fd = None
        except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
            pass

        if helper_read_fd is not None:
            _set_nonblocking(helper_read_fd)
        elif prompt:
            # No terminal helper was spawned (stdin is not a TTY), so nothing
            # has displayed the prompt yet. Echo it directly so the waiting
            # state stays observable in logs and tee output. A plain print is
            # required here: print_info() is gated by is_print_enabled(),
            # which is false in exactly this non-interactive case.
            print(prompt, flush=True)

        if status_read_fd is not None:
            _set_nonblocking(status_read_fd)

        chunks: list[bytes] = []
        # Bytes received from the terminal helper. A long line arrives in
        # several reads, so they are accumulated until the newline is seen.
        helper_chunks: list[bytes] = []
        deadline = None if timeout is None else time.monotonic() + float(timeout)
        pipe_closed = False
        # Typing state reported by the helper. It is only meaningful while the
        # status pipe is open: once the helper exits, its last report is no
        # longer evidence of anything, so the state is reset to idle.
        typing = False
        slice_seconds = (
            _normalize_poll_interval(idle_interval)
            if idle_interval is not None
            else AUTO_CONTINUE_POLL_INTERVAL_SECONDS
        )

        while True:
            remaining = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _clear_leftover_buffer(pipe_path)
                    raise TimeoutError(
                        f"No data received from pipe within {timeout} seconds"
                    )
                remaining = max(remaining, 0.0)

            # The idle slice applies only when no deadline is configured. A
            # caller that asked for a timeout keeps its original single-wait
            # semantics, so it receives a TimeoutError rather than a wakeup.
            slice_wait = remaining
            if on_idle is not None and deadline is None:
                slice_wait = slice_seconds

            fds = []
            if not pipe_closed:
                fds.append(pipe_fd)
            if helper_read_fd is not None:
                fds.append(helper_read_fd)
            if status_read_fd is not None:
                fds.append(status_read_fd)
            # Only the FIFO and the terminal helper can deliver a message. The
            # status pipe reports typing, so it must never keep the loop alive
            # on its own once every input channel has closed.
            if pipe_closed and helper_read_fd is None:
                break

            try:
                ready, _, _ = select.select(fds, [], [], slice_wait)
            except OSError as exc:  # pragma: no cover - fd closed unexpectedly
                _clear_leftover_buffer(pipe_path)
                raise TimeoutError(
                    f"No data received from pipe within {timeout} seconds"
                ) from exc

            # The typing state is observed before any wakeup decision in the
            # same iteration, because it decides whether that decision may run.
            if status_read_fd is not None and status_read_fd in ready:
                newest, status_eof = _drain_status(status_read_fd)
                if newest is not None:
                    typing = newest == b"1"
                if status_eof:
                    # The helper exited, so its last report is no longer
                    # evidence of anything. Resetting here, before the wakeup
                    # check below, is what lets the feature recover: a state
                    # left stuck at "typing" would disable the check for the
                    # rest of the session. The descriptor is closed and dropped
                    # because a readable EOF descriptor makes select() return
                    # immediately forever.
                    typing = False
                    try:
                        os.close(status_read_fd)
                    except OSError:
                        pass
                    status_read_fd = None

            # Pipe input has priority.  If data arrived, accumulate it and
            # return immediately when a complete result is ready.
            if not pipe_closed and pipe_fd in ready:
                data = _read_available(pipe_fd)
                if data:
                    chunks.append(data)
                    result = _process_chunks(chunks)
                    if result is not None:
                        print(result)
                        return result
                elif chunks:
                    # Writer closed after sending data; return what we have.
                    break
                elif helper_read_fd is not None:
                    # The writer opened and closed without sending data, but
                    # terminal input is still available, so stop watching the
                    # closed pipe and keep waiting for the helper.
                    pipe_closed = True
                    continue
                else:
                    # select() reports the FIFO readable only after a writer has
                    # connected, so a readable descriptor that yields no bytes
                    # means the writer opened and closed without sending data.
                    # Retrying can never produce data, so this is a closed
                    # channel rather than a pending one; sleeping here would
                    # spin forever when no timeout is configured.
                    if raise_eof_error:
                        raise EOFError("Pipe writer closed without sending data")
                    return ""

            # Terminal input: the helper wrote a completed line.
            if helper_read_fd in ready:
                line_bytes = _read_available(helper_read_fd)
                if line_bytes:
                    helper_chunks.append(line_bytes)
                    # A long line arrives in several reads, so only decode once
                    # the newline terminator is present. Decoding a partial
                    # chunk would split a multi-byte character.
                    pending = b"".join(helper_chunks)
                    if b"\n" in pending:
                        line = pending.decode(encoding).rstrip("\n")
                        return line
                    continue
                # Helper closed its write end without producing a line.
                # This means the user pressed Ctrl+D / EOF on the terminal.
                try:
                    os.close(helper_read_fd)
                except OSError:
                    pass
                helper_read_fd = None
                if helper_chunks:
                    # The helper died mid-write, so the trailing bytes may end
                    # inside a multi-byte character. Replace rather than raise.
                    return b"".join(helper_chunks).decode(
                        encoding, "replace"
                    ).rstrip("\n")
                if raise_eof_error:
                    raise EOFError("Terminal input closed (EOF or interrupt)")
                # Return empty string for normal EOF.
                return ""

            # Idle wakeup. It runs only when no input arrived in this slice and
            # the human is not typing, because a wakeup would otherwise
            # interrupt an in-progress line: the helper owns the terminal and
            # the typed text is only delivered on Enter.
            #
            # The test is "no input descriptor was ready", not "nothing was
            # ready": the status pipe reports on every tick, so it is ready
            # almost always and would otherwise suppress this check forever.
            #
            # A half-received message also disables the check. The pipe branch
            # above returns as soon as a complete message is ready, so reaching
            # here with accumulated chunks means the writer is mid-message; a
            # wakeup would abandon that message and the caller would start a
            # turn while the rest of the payload is still arriving.
            #
            # A configured timeout also disables the check. That caller asked
            # for one bounded wait and expects TimeoutError, so handing control
            # back with a different exception would change its contract.
            input_ready = (
                (not pipe_closed and pipe_fd in ready)
                or (helper_read_fd is not None and helper_read_fd in ready)
            )
            if on_idle is not None and deadline is None and not input_ready:
                if not typing and not chunks and not helper_chunks:
                    if on_idle():
                        raise InputWakeup(
                            "idle input wait handed control back to the caller"
                        )

        # Pipe EOF: return whatever we have.
        result = _process_chunks(chunks)
        if result is not None:
            print(result)
            return result
        # The writer closed mid-character, so the trailing bytes may end inside
        # a multi-byte sequence. Replace rather than raise, because a truncated
        # tail is still the message the user sent.
        decoded = b"".join(chunks).decode(encoding, "replace")
        cleaned, eof_seen = _strip_eof_suffix(decoded, eof_marker)
        if eof_seen and raise_eof_error:
            raise EOFError(f"EOF marker '{eof_marker}' reached")
        if single_line:
            result = _maybe_return_single_line(cleaned)
            if result is not None:
                print(result)
                return result
        if cleaned:
            print(cleaned)
        return cleaned
    finally:
        if terminal_helper is not None:
            try:
                terminal_helper.terminate()
                terminal_helper.wait(timeout=1)
            except Exception:  # pragma: no cover - cleanup best-effort
                pass
        if helper_read_fd is not None:
            try:
                os.close(helper_read_fd)
            except OSError:  # pragma: no cover - fd may already be closed
                pass
        if status_read_fd is not None:
            try:
                os.close(status_read_fd)
            except OSError:  # pragma: no cover - fd may already be closed
                pass
        if status_write_fd is not None:
            # Only still open when no helper was spawned, so nothing else
            # holds the write end.
            try:
                os.close(status_write_fd)
            except OSError:  # pragma: no cover - fd may already be closed
                pass
        if pipe_fd is not None:
            try:
                os.close(pipe_fd)
            except OSError:  # pragma: no cover - fd may already be closed
                pass
        if cleanup_pipe:
            atexit.unregister(cleanup)
            cleanup()
