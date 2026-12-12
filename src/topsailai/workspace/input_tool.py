'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2025-12-19
  Purpose: Input handling utilities for TopsailAI system
'''
import contextvars
import json
import logging
import os
import sys

# DONOT DELETE THIS FOR FUNCTION 'input'
import readline
from topsailai.utils import (
    env_tool,
    file_tool,
    input_tool as utils_input_tool,
    thread_local_tool,
)
from topsailai.utils.instruction_tool import (
    hook_message as _hook_message,
)
from topsailai.workspace.folder_constants import (
    FILE_INPUT_COMPLETIONS,
    FILE_INPUT_HISTORY_JSONL,
    FOLDER_WORKSPACE_TASK,
)
from topsailai.workspace.hook_instruction import (
    HookInstruction,
)
from topsailai.workspace.task.cleanup import (
    register_cleanup_file,
    unregister_cleanup_file,
)

logger = logging.getLogger(__name__)

SPLIT_LINE = "--------------------------------------------------------------------------------"
INPUT_TIPS = f">>> Your Turn: (pid={os.getpid()}) "

# Upper bound on how many times one prompt may be re-issued before the input
# source is treated as unusable. Every retry is expected to consume a real user
# action (an empty line, a hook command, or a new message), so a source that
# keeps returning unusable input is not going to produce a message. The bound
# exists so a defect in the input source degrades into a clean end of input
# instead of an unbounded prompt loop.
MAX_INPUT_RETRY_COUNT = 999


def _load_input_history_jsonl(history_file: str | None = None) -> None:
    """Load previous input history from the JSONL file into readline.

    Each line in the history file is expected to be a JSON object with a
    ``text`` field.  The ``text`` values are added to the in-process readline
    history so the user can recall previous messages with the UP/DOWN arrow
    keys in direct terminal input mode.

    Only the most recent ``TOPSAILAI_HISTORY_LOAD_MAX_ENTRIES`` records are
    loaded (default 100).  Older records are kept on disk but are not added to
    the in-memory readline history.

    Args:
        history_file: Path to the JSONL history file. Defaults to
            ``FILE_INPUT_HISTORY_JSONL``.
    """
    if history_file is None:
        history_file = FILE_INPUT_HISTORY_JSONL
    entries = utils_input_tool.load_input_history_jsonl(history_file)
    for entry in entries:
        text = entry.get("text", "")
        if text:
            readline.add_history(text)


def _append_input_history_jsonl(message: str) -> None:
    """Append a submitted message to the JSONL history file.

    The entry is written as ``{"ts": ..., "session_id": ..., "text": ...}``.
    Empty messages are ignored.
    """
    if not message:
        return
    session_id = env_tool.get_session_id() or ""
    utils_input_tool.append_input_history_jsonl(
        FILE_INPUT_HISTORY_JSONL, session_id, message
    )


# Load JSONL history into readline on module import.
_load_input_history_jsonl()


def hook_message(message: str, hook: HookInstruction) -> bool:
    """Process a message through workspace hook instructions.

    This is a thin wrapper around
    :func:`topsailai.utils.instruction_tool.hook_message` that additionally
    persists hook-triggered messages to the JSONL input history. Normal text
    messages are intentionally *not* recorded here; callers such as
    :func:`input_one_line` and :func:`input_multi_line` append those
    themselves after ``hook_message`` returns ``False``, which avoids
    duplicate history entries.

    Args:
        message: The input message to process.
        hook: Hook instruction manager instance.

    Returns:
        ``True`` if a hook was triggered and the message was recorded to
        history, ``False`` otherwise.
    """
    result = _hook_message(message=message, hook=hook)
    if result:
        # Record only hook-triggered messages here. Callers record normal
        # text themselves, so skipping the False case prevents duplicates.
        _append_input_history_jsonl(message)
    return result


def _input(tips: str = "", on_idle=None, idle_interval=None) -> str:
    """Unified line input: read from a named pipe or fall back to stdin.

    When ``TOPSAILAI_INPUT_PIPE_ENABLED`` is set, this function reads
    a complete message from the session-scoped named pipe in single-line
    mode, or buffered message lines in multi-line mode. Otherwise it delegates
    to the built-in ``input()`` function.

    Args:
        tips: Prompt text passed to ``input()`` in interactive mode.
            Ignored when pipe input is enabled.
        on_idle: Optional callback invoked while the pipe wait is idle. It is
            forwarded only when it is not ``None``, so the direct ``input()``
            path and every existing caller keep their current behaviour.
        idle_interval: Optional length in seconds of one idle slice.

    Returns:
        A single line of input (without the trailing newline).

    Raises:
        InputWakeup: When *on_idle* reports that work is waiting elsewhere.
    """
    if env_tool.is_input_pipe_enabled():
        kwargs = {}
        if on_idle is not None:
            kwargs["on_idle"] = on_idle
            kwargs["idle_interval"] = idle_interval
        return input_from_pipe_session(
            timeout=env_tool.get_input_pipe_timeout(),
            single_line=env_tool.is_chat_multi_line(),
            raise_eof_error=env_tool.is_chat_multi_line(),
            prompt=tips,
            history_file=FILE_INPUT_HISTORY_JSONL,
            completion_file=FILE_INPUT_COMPLETIONS,
            **kwargs,
        )
    return input(tips)


def input_one_line(
    tips: str = "",
    hook: HookInstruction = None,
    *,
    on_idle=None,
    idle_interval=None,
) -> str:
    """
    Get single line input from user with hook processing.

    Continuously prompts the user for input until a non-empty, non-hook
    message is received. Handles hook instructions if provided.

    Args:
        tips (str, optional): Prompt message to display. Defaults to INPUT_TIPS.
        hook (HookInstruction, optional): Hook instruction manager. Defaults to None.
        on_idle (callable, optional): Callback invoked while the pipe wait is
            idle. Returning ``True`` raises :class:`InputWakeup`, which is not
            caught here: a wakeup must reach the caller's turn boundary, and
            swallowing it would turn it into another prompt.
        idle_interval (float, optional): Length in seconds of one idle slice.

    Returns:
        str: User input message

    Raises:
        InputWakeup: When *on_idle* reports that work is waiting elsewhere.

    Example:
        >>> message = input_one_line("Enter your name: ")
        Enter your name: John
        >>> print(message)
        'John'
    """
    if not tips:
        tips = INPUT_TIPS

    message = ""
    kwargs = {}
    if on_idle is not None:
        kwargs["on_idle"] = on_idle
        kwargs["idle_interval"] = idle_interval
    for _ in range(MAX_INPUT_RETRY_COUNT):
        try:
            message = _input(tips, **kwargs)
        except EOFError:
            # A pipe EOF marker ends one message and more may still arrive, so
            # the loop reprompts and blocks on the pipe. Without a pipe,
            # EOFError means the input channel is closed (Ctrl+D, /dev/null, a
            # closed stdin); reprompting can never succeed and would print the
            # prompt without bound, so the condition is propagated instead.
            if not env_tool.is_input_pipe_enabled():
                raise
            message = ""
        message = message.strip()
        if not message:
            continue
        if hook_message(message, hook):
            continue
        break
    else:
        # Every retry produced an unusable message, so the input source is not
        # going to yield one. EOFError is raised rather than returning an empty
        # message because the callers already treat it as "the input channel
        # ended", and returning empty would only move the retry loop one level
        # up instead of stopping it.
        raise EOFError(
            f"no usable input after {MAX_INPUT_RETRY_COUNT} attempts"
        )
    if message.lower() == "/noop":
        return ""
    _append_input_history_jsonl(message)
    return message


def input_multi_line(
    tips: str = "",
    hook: HookInstruction = None,
    *,
    on_idle=None,
    idle_interval=None,
) -> str:
    """
    Get multi-line input from user with hook processing.

    Allows user to enter multiple lines of text terminated by EOF (Ctrl+D)
    or the string "EOF". Processes hooks after first line is entered.

    When pipe-based input is enabled, each call to ``_input`` returns one
    line from the pipe. The pipe reader strips a trailing ``\\nEOF`` marker
    and signals end-of-input with an empty line; an embedded ``\\nEOF``
    marker in a multi-line payload is also handled here so that everything
    from the marker onward is discarded and the marker itself is never
    returned as content.

    Args:
        tips (str, optional): Prompt message to display. Defaults to INPUT_TIPS.
        hook (HookInstruction, optional): Hook instruction manager. Defaults to None.
        on_idle (callable, optional): Callback invoked while the pipe wait is
            idle. Returning ``True`` raises :class:`InputWakeup`, which is not
            caught here: a wakeup must reach the caller's turn boundary, and
            swallowing it would turn it into another prompt.
        idle_interval (float, optional): Length in seconds of one idle slice.

    Returns:
        str: Combined multi-line user input

    Raises:
        InputWakeup: When *on_idle* reports that work is waiting elsewhere.

    Example:
        >>> message = input_multi_line("Enter your message: ")
        Enter your message: Press 'CTRL D' or Enter 'EOF' for end
        Line 1
        Line 2
        EOF
        >>> print(message)
        'Line 1\nLine 2'
    """
    if not tips:
        tips = INPUT_TIPS
    kwargs = {}
    if on_idle is not None:
        kwargs["on_idle"] = on_idle
        kwargs["idle_interval"] = idle_interval

    for _attempt in range(MAX_INPUT_RETRY_COUNT):
        # The prompt belongs to every attempt, not only to the first one. A
        # message consumed by a hook requests a fresh message, and the user must
        # see that a new message is expected. Printing it once before the loop
        # left the CLI silent after a slash command, so the waiting state became
        # invisible. The retry count still bounds the total number of prints, so
        # a closed input channel cannot reprint the prompt without end.
        print(tips + " Press 'CTRL D' or Enter 'EOF' for end")
        sys.stdout.flush()
        message = ""
        count = 0
        hook_triggered = False
        channel_closed = False
        # The line count is bounded as well: a source that never emits an EOF
        # marker would otherwise accumulate lines without end. Reaching the
        # bound simply ends the message, so the text collected so far is kept.
        for _line_no in range(MAX_INPUT_RETRY_COUNT):
            count += 1

            try:
                line = _input("", **kwargs)
                # A single read may contain a multi-line payload with an EOF
                # marker (e.g. a pipe source returning more than one line at
                # once).  Strip the marker and everything after it, then stop
                # reading so the marker is never returned as content.
                if "\nEOF\n" in line or line.endswith("\nEOF"):
                    line = line.split("\nEOF", 1)[0]
                    message += line + "\n"
                    break
                if line == "EOF":
                    break
                message += line + "\n"
            except EOFError:
                channel_closed = True
                break
            if count == 1 or '\n' not in message.strip():
                if hook_message(message, hook):
                    message = ""
                    hook_triggered = True
                    break
                if message.strip().lower() == "/noop":
                    return ""

        message = message.strip()

        if message:
            if not hook_message(message, hook):
                _append_input_history_jsonl(message)
                return message
            # A hook consumed the message, so a fresh message is required.
            continue
        if hook_triggered:
            # The hook consumed the message, so a fresh message is required.
            continue
        if channel_closed:
            # The input channel itself ended. With a pipe this means the
            # current message is complete, so the caller decides what an empty
            # message means. Without a pipe it means stdin is closed (Ctrl+D,
            # /dev/null, a closed stdin); reprompting can never succeed and
            # would print the prompt without bound, so the condition is
            # propagated instead.
            if not env_tool.is_input_pipe_enabled():
                raise EOFError("multi-line input ended without content")
            return ""
        # The user deliberately ended an empty message with an EOF token. That
        # is an interactive action, not a closed channel, so a fresh message is
        # requested.
        continue
    else:
        # Every retry produced an unusable message, so the input source is not
        # going to yield one. EOFError is raised rather than returning an empty
        # message because the callers already treat it as "the input channel
        # ended", and returning empty would only move the retry loop one level
        # up instead of stopping it.
        raise EOFError(
            f"no usable multi-line input after {MAX_INPUT_RETRY_COUNT} attempts"
        )


# The idle-wakeup callback travels in a context variable instead of a
# parameter. ``input_message`` is a public seam with an exact-arity contract
# test, and every caller and test double depends on that shape, so the callback
# is carried beside the call rather than widening it. A context variable is
# per-thread and per-task, so two concurrent agents cannot observe each other's
# callback.
_IDLE_WAKEUP = contextvars.ContextVar("topsailai_input_idle_wakeup", default=None)


def set_idle_wakeup(on_idle, idle_interval=None):
    """Install the idle-wakeup callback for the current context.

    Args:
        on_idle (callable | None): Callback consulted while the pipe wait is
            idle. ``None`` restores the original single blocking read.
        idle_interval (float | None): Length in seconds of one idle slice.

    Returns:
        contextvars.Token: Token to pass to ``reset_idle_wakeup``.
    """
    return _IDLE_WAKEUP.set((on_idle, idle_interval))


def reset_idle_wakeup(token) -> None:
    """Restore the idle-wakeup callback that was active before the set.

    Args:
        token (contextvars.Token): Token returned by ``set_idle_wakeup``.
    """
    try:
        _IDLE_WAKEUP.reset(token)
    except ValueError:
        # The token belongs to another context, which happens when the set and
        # the reset run on different threads. Clearing the current value is
        # safer than raising during cleanup, because a leftover callback would
        # keep waking a wait that nobody owns.
        _IDLE_WAKEUP.set(None)


def input_message(tips: str = "", hook: HookInstruction = None) -> str:
    """
    Get user input based on environment configuration.

    Uses either single-line or multi-line input based on the system's
    environment configuration. Displays a separator line before prompting.

    The signature is deliberately fixed at ``(tips, hook)``: it is a public
    seam with an exact-arity contract test. An idle-wakeup callback is installed
    with ``set_idle_wakeup`` instead of being passed here.

    Args:
        tips (str, optional): Prompt message to display. Defaults to empty string.
        hook (HookInstruction, optional): Hook instruction manager. Defaults to None.

    Returns:
        str: User input message

    Raises:
        InputWakeup: When an installed idle-wakeup callback reports that work is
            waiting elsewhere. It is deliberately not caught here: the caller's
            turn boundary owns that decision.

    Example:
        >>> message = input_message("What would you like to do? ")
        --------------------------------------------------------------------------------
        What would you like to do?
    """
    print(SPLIT_LINE)
    multiline = env_tool.is_chat_multi_line()
    from topsailai.hooks.points.workspace.before_input_message import (
        hook__workspace__before__input_message,
    )

    hook__workspace__before__input_message(tips=tips)
    on_idle, idle_interval = _IDLE_WAKEUP.get() or (None, None)
    kwargs = {}
    if on_idle is not None:
        kwargs["on_idle"] = on_idle
        kwargs["idle_interval"] = idle_interval
    try:
        if multiline:
            return input_multi_line(tips, hook, **kwargs)
        return input_one_line(tips, hook, **kwargs)
    except KeyboardInterrupt:
        if input_yes("Quit Your Turn? [yes/no] "):
            raise Exception("User Quit!")
    return ""

def call_hook_get_message_for_task_from_file():
    """ user message is a file """
    if not env_tool.EnvReaderInstance.get("TOPSAILAI_CONTEXT_MESSAGES_HEAD_OFFSET_TO_KEEP", formatter=int):
        os.environ["TOPSAILAI_CONTEXT_MESSAGES_HEAD_OFFSET_TO_KEEP"] = "1"
    return

def get_message(hook: HookInstruction = None, need_input=True) -> str:
    """
    Get message from command line arguments or user input.

    First attempts to get message from command line arguments. If no arguments
    are provided or if the argument is "-", reads from stdin or falls back
    to interactive input.

    Args:
        hook (HookInstruction, optional): Hook instruction manager. Defaults to None.

    Returns:
        str: Message content from arguments, stdin, or user input

    Example:
        # When called with: python script.py "Hello World"
        >>> message = get_message()
        >>> print(message)
        'Hello World'

        # When called with: python script.py -
        # and stdin contains "From stdin"
        >>> message = get_message()
        >>> print(message)
        'From stdin'
    """
    # check if sub_agent
    if thread_local_tool.get_agent_object():
        return ""

    # all of argvs are files
    _flag_all_files, all_files = file_tool.get_all_files(sys.argv[1:])
    message = ""
    if _flag_all_files and all_files:
        for _file_path in all_files:
            with open(_file_path, encoding='utf-8') as fd:
                _head = "\n---\n" + f"\n> File: {_file_path} > START\n"
                _tail = "\n---\n" + f"\n> File: {_file_path} > END\n"
                message += _head + fd.read().strip() + _tail
        message += "\n---\n"
        if message:
            call_hook_get_message_for_task_from_file()

            msg_more = ""
            if env_tool.is_interactive_mode() and need_input:
                print(message)
                print("")
                msg_more = input_message("", hook=hook)

            return message + msg_more

    message = ' '.join(sys.argv[1:]) if len(sys.argv) > 1 else ""

    # message from file
    file_path = message
    if len(sys.argv) > 1 and sys.argv[1] == '-':
        file_path = "/dev/stdin"
    if file_path and os.path.exists(file_path):
        with open(file_path, encoding='utf-8') as fd:
            message = fd.read()
        # hook for message from file
        call_hook_get_message_for_task_from_file()

    message = message.strip()
    if not message and need_input:
        message = input_message(hook=hook)
    return message


def input_yes(tips: str = "Continue [yes/no] ") -> bool:
    """
    Get yes/no confirmation from user.

    Prompts the user for a yes/no response and returns True only if the
    response is exactly "yes" (case-insensitive, stripped). Invalid input
    prints a hint and the prompt is repeated until a valid answer is given.

    Args:
        tips (str, optional): Prompt message. Defaults to "Continue [yes/no] ".

    Returns:
        bool: True if user entered "yes", False if the user entered "no"

    Example:
        >>> should_continue = input_yes("Proceed with deletion? ")
        Proceed with deletion? yes
        >>> print(should_continue)
        True
    """
    from topsailai.hooks.points.workspace.before_input_yes import (
        hook__workspace__before__input_yes,
    )

    hook__workspace__before__input_yes(tips=tips)
    return utils_input_tool.input_yes_or_no(tips, input_func=input_one_line)


def _build_pipe_path(session_id: str | None = None) -> str:
    """Build the pipe path for the current session.

    The path follows the convention:
    ``FOLDER_WORKSPACE_TASK/{session_id}.{pid}.session.pipe``.  When no
    session identifier is provided, the prefix ``topsailai`` is used so the
    filename becomes ``topsailai.{pid}.session.pipe``.

    Args:
        session_id: Optional session identifier. When omitted,
            ``env_tool.get_session_id()`` is used, falling back to
            ``"topsailai"`` when no session is configured.

    Returns:
        Absolute path to the session pipe.
    """
    if not session_id:
        session_id = env_tool.get_session_id() or "topsailai"
    return os.path.join(
        FOLDER_WORKSPACE_TASK,
        f"{session_id}.{os.getpid()}.session.pipe",
    )


def input_from_pipe_session(
    session_id: str | None = None,
    *,
    timeout: float | None = None,
    encoding: str = "utf-8",
    eof_marker: str = "EOF",
    raise_eof_error: bool = True,
    single_line: bool = False,
    prompt: str = "",
    history_file: str = FILE_INPUT_HISTORY_JSONL,
    completion_file: str = FILE_INPUT_COMPLETIONS,
    on_idle=None,
    idle_interval=None,
) -> str:
    """Read a message from a session-scoped named pipe.

    This is a convenience wrapper around
    :func:`topsailai.utils.input_tool.input_from_pipe` that constructs the
    pipe path from the current session and process ID, then delegates to the
    utility function.

    The FIFO is kept alive across calls so that multi-line pipe input (and
    multiple single-line messages sent to the same session) can be read from
    the same pipe. The pipe is registered for removal when the process exits.

    By default *raise_eof_error* is ``True`` so that the EOF marker is
    signaled to the workspace input loop via :class:`EOFError` rather than
    being returned as an empty string. This keeps multi-line input logic
    free of pipe-specific EOF detection.

    Parameters
    ----------
    session_id:
        Optional session identifier. Defaults to the value returned by
        :func:`topsailai.utils.env_tool.get_session_id`.
    timeout:
        Maximum time in seconds to wait for a writer. ``None`` waits
        indefinitely.
    encoding:
        Encoding used to decode bytes read from the pipe.
    eof_marker:
        Optional marker that terminates input when seen on its own line.
    raise_eof_error:
        When ``True`` (the default), an EOF marker raises :class:`EOFError`.
    single_line:
        When ``True``, return the first line of input (everything before
        the first ``\\n``). Any remaining content is discarded.
    prompt:
        Prompt displayed to the user when terminal input is used.
    history_file:
        Optional JSONL history file path used to preload readline history
        in the terminal helper subprocess.
    completion_file:
        Optional JSON file path used to configure TAB completion
        candidates in the terminal helper subprocess.
    on_idle:
        Optional callback invoked while the pipe wait is idle. Forwarded only
        when it is not ``None``, so existing callers keep their behaviour.
    idle_interval:
        Optional length in seconds of one idle slice.

    Returns
    -------
    The decoded message read from the pipe.

    Raises
    ------
    NotImplementedError:
        If the platform does not support named pipes.
    TimeoutError:
        If *timeout* seconds pass without receiving any data.
    EOFError:
        If *raise_eof_error* is ``True`` and the EOF marker is reached.
    InputWakeup:
        When *on_idle* reports that work is waiting elsewhere.
    """
    pipe_path = _build_pipe_path(session_id)
    abs_path = os.path.abspath(pipe_path)
    register_cleanup_file(abs_path)
    kwargs = {}
    if on_idle is not None:
        kwargs["on_idle"] = on_idle
        kwargs["idle_interval"] = idle_interval
    try:
        return utils_input_tool.input_from_pipe(
            pipe_path,
            timeout=timeout,
            encoding=encoding,
            eof_marker=eof_marker,
            raise_eof_error=raise_eof_error,
            single_line=single_line,
            prompt=prompt,
            cleanup_pipe=False,
            history_file=history_file,
            completion_file=completion_file,
            **kwargs,
        )
    finally:
        unregister_cleanup_file(abs_path)
