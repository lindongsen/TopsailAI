"""Strict noninteractive runtime boundary, with literal message preservation.

Author: DawsonLin
"""

import argparse
import json
import math
from pathlib import Path
import re
import sys

from cli_topsailai.paths import get_topsailai_home
from cli_topsailai import runtime_channel
from cli_topsailai.runtime_events import (
    DEFAULT_HEARTBEAT_INTERVAL, NO_TOOL_CALL_EXCLUSIONS, RuntimeEventsRequest,
    parse_event_types, parse_exclude_event_types, run_events,
)
from cli_topsailai.runtime_info import RuntimeInfoRequest, run_info
from cli_topsailai.runtime_operations import (
    MESSAGE_LIMIT, RuntimeRequest, RuntimeResult, execute_log_follow,
    execute_runtime_request,
)
from cli_topsailai.runtime_stop import RuntimeStopRequest, run_stop


class RuntimeUsageError(ValueError):
    """Reject syntax without exposing submitted values in diagnostics."""


class RuntimeInputError(Exception):
    """Classify stdin device failures separately from invalid arguments."""


class RuntimeParser(argparse.ArgumentParser):
    """Keep parser failures within the same structured output contract."""

    def __init__(self, *args, **kwargs):
        """Keep epilog examples readable rather than filling terminal width."""
        kwargs.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        super().__init__(*args, **kwargs)

    def error(self, message):
        """Avoid argparse diagnostics that could echo message or JSON values."""
        raise RuntimeUsageError("Invalid runtime arguments")


class UniqueValue(argparse.Action):
    """Permit identical repeated options, but reject conflicting values."""

    def __call__(self, parser, namespace, values, option_string=None):
        """Store explicit values once in the shared parser namespace."""
        if hasattr(namespace, self.dest) and getattr(namespace, self.dest) != values:
            raise RuntimeUsageError("Conflicting runtime options")
        setattr(namespace, self.dest, values)


_FALLBACK_CONTROL_ACTIONS = (
    "call_instruction", "clear_interrupt", "clear_pause",
    "get_agent_stats", "get_llm_request_stats", "get_runtime_messages",
    "get_session_messages", "hard_interrupt",
    "heartbeat", "llm_control", "pause", "soft_interrupt", "stop",
)


def _help_control_actions():
    """Best-effort registry lookup; retain usable help when it is unavailable."""
    try:
        from cli_topsailai.runtime_control import get_control_actions
        actions = get_control_actions()
        if actions:
            return sorted(set(actions))
    except Exception:
        pass
    return _FALLBACK_CONTROL_ACTIONS


def build_parser(control_actions=None):
    """Build the runtime parser and include known control handlers in help."""
    handlers = tuple(control_actions if control_actions is not None
                     else _FALLBACK_CONTROL_ACTIONS)
    handler_list = ", ".join(handlers)
    parser = RuntimeParser(
        prog="topsailai runtime", allow_abbrev=False,
        description="Execute one exact send, btw, control, logs, events, info or stop operation",
        epilog=(
            "Examples:\n"
            "  topsailai runtime send -s SESSION -p PID -m 'hello'\n"
            "  topsailai runtime btw -s SESSION --stdin < message.txt\n"
            "  topsailai runtime control get_session_messages -s SESSION -a '{}' --json\n"
            "  topsailai runtime logs -s SESSION -p PID -n 100 --json\n"
            "  topsailai runtime logs -s SESSION -p PID -n 100 -f\n"
            "  topsailai runtime events -s SESSION -p PID --max-events 20\n"
            "  topsailai runtime events -s SESSION -p PID -f --event-types 'tool_call.*'\n"
            "  topsailai runtime info -s SESSION -p PID\n"
            "  topsailai runtime stop -s SESSION -p PID\n"
            "  topsailai runtime stop -s SESSION --all --json\n"
            "  topsailai runtime -s SESSION -i '/send hello'\n\n"
            f"Supported control handlers: {handler_list}\n"
            "The list is queried from the live registry when help is requested; "
            "if unavailable, this help uses the built-in handler list.\n"
            "Handler payloads, results and errors: "
            "topsailai docs read topsailai_send_control.md\n"
            "List every usage document with: topsailai docs list"
        ),
    )
    for flags, dest, kind, text in [
        (("-s", "--session-id", "--session_id"), "session_id", str,
         "session identity the target process belongs to"),
        (("-p", "--pid"), "pid", int,
         "exact process id; one session may run several agents"),
        (("--timeout",), "timeout", float,
         "transport budget in seconds (default 5.0); events: total budget for "
         "a bounded stream, ignored by --follow"),
        (("-n", "--lines"), "lines", int,
         "logs: number of trailing records to print (default 20)"),
        (("-i", "--instruction"), "instruction", str,
         "one slash instruction such as '/send hello'"),
        (("-m", "--message"), "message", str,
         "message body for send or btw"),
        (("-a", "--args"), "payload_text", str,
         "control: JSON object payload"),
        (("--event-types",), "event_types", str,
         "events: comma-separated inclusion patterns such as "
         "'tool_call.*,llm.*'; omitted means every type"),
        (("--exclude-event-types",), "exclude_event_types", str,
         "events: comma-separated exclusion patterns applied before printing, "
         "such as 'tool_call.*'; an excluded event is neither printed nor "
         "counted by --max-events"),
        (("--max-events",), "max_events", int,
         "events: exit after this many printed events; mutually exclusive "
         "with --follow"),
        (("--heartbeat-interval",), "heartbeat_interval", float,
         f"events: seconds between heartbeats (default {DEFAULT_HEARTBEAT_INTERVAL})"),
    ]:
        parser.add_argument(*flags, dest=dest, type=kind, action=UniqueValue,
                            default=argparse.SUPPRESS, help=text)
    parser.add_argument("--json", action="store_true", help="emit one public JSON result")
    parser.add_argument("--is-task", action="store_true",
                        help=("select the task stdout kind instead of the session "
                              "stdout kind; a task agent writes only .task.stdout"))
    parser.add_argument("--graceful", action="store_true",
                        help=("stop: require the /exit path and never fall back "
                              "to SIGTERM. Without this flag, stop tries /exit "
                              "first and uses SIGTERM only when graceful shutdown "
                              "is unavailable"))
    parser.add_argument("--all", dest="all_pids", action="store_true",
                        help=("stop: stop every verified instance of the session "
                              "instead of the one named by --pid. Mutually "
                              "exclusive with --pid"))
    parser.add_argument("--stdin", action="store_true", help="read bounded non-TTY UTF-8 input")
    parser.add_argument("--pipe", action="store_true",
                        help=("send: force the session FIFO and skip the busy-agent "
                              "check. By default send observes the target and leaves "
                              "the message in the agent2llm injection queue when the "
                              "agent is working instead of waiting for input"))
    parser.add_argument("-f", "--follow", action="store_true",
                        help=("logs: keep printing appended records until "
                              "interrupted. events: reconnect after a link drop "
                              "and keep streaming until the target process exits"))
    parser.add_argument("--no-tool-calls", dest="no_tool_calls", action="store_true",
                        help=("events: shorthand for excluding tool_call.start, "
                              "tool_call.end and tool_call.denied. tool_call.warning "
                              "is a diagnostic and is still printed"))
    parser.add_argument(
        "positionals", nargs="*", metavar="ACTION",
        help="send, btw, control ACTION_NAME, logs, events, info, or stop",
    )
    return parser


def _json_requested(argv):
    """Recognize option tokens without mistaking consumed values for flags."""
    value_flags = {"-s", "--session-id", "--session_id", "-p", "--pid",
                   "--timeout", "-n", "--lines", "-i", "--instruction", "-m", "--message", "-a", "--args",
                   "--event-types", "--exclude-event-types", "--max-events",
                   "--heartbeat-interval"}
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            return False
        if token == "--json":
            return True
        index += 2 if token in value_flags else 1
    return False


def _split_token(text):
    """Consume exactly one command delimiter and retain the remaining text."""
    match = re.match(r"([^\s]+)(?:\s([\s\S]*))?\Z", text)
    if not match:
        raise RuntimeUsageError("Invalid runtime instruction")
    return match.group(1), match.group(2)


def _payload(text):
    """Require an encodable JSON object without nonfinite constants."""
    try:
        value = json.loads(text)
        if not isinstance(value, dict):
            raise RuntimeUsageError("Control arguments must be an object")
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
        return value
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise RuntimeUsageError("Invalid control arguments") from exc


def _reject_event_options(args):
    """Reject event-stream options for an action that does not stream events.

    ``--event-types``, ``--exclude-event-types``, ``--max-events``,
    ``--heartbeat-interval`` and ``--no-tool-calls`` describe an event stream.
    Accepting one for ``send``, ``btw``, ``control``, ``logs``, ``info`` or
    ``stop`` would silently ignore it, so a caller who asked to filter events
    would believe a filter was applied to an operation that never produced any.

    Args:
        args: Parsed namespace.

    Raises:
        RuntimeUsageError: When any event-stream option was supplied.
    """
    if (hasattr(args, "event_types") or hasattr(args, "exclude_event_types")
            or hasattr(args, "max_events") or hasattr(args, "heartbeat_interval")
            or args.no_tool_calls):
        raise RuntimeUsageError("Event options apply only to events")


def normalize(args):
    """Validate syntax and selectors before any stdin read or target access."""
    session_id, pid = getattr(args, "session_id", None), getattr(args, "pid", None)
    timeout = getattr(args, "timeout", 5.0)
    if (session_id is None and pid is None) or (pid is not None and pid <= 0):
        raise RuntimeUsageError("Supply a session or positive PID")
    if session_id is not None and (not session_id or session_id in (".", "..") or re.search(r"[\s/\\\x00]", session_id)):
        raise RuntimeUsageError("Invalid session identifier")
    if not math.isfinite(timeout) or timeout <= 0:
        raise RuntimeUsageError("Timeout must be positive and finite")
    instruction = getattr(args, "instruction", None)
    message = getattr(args, "message", None)
    payload_text = getattr(args, "payload_text", None)
    if args.positionals and args.positionals[0] == "events":
        # ``events`` streams one process's event channel, so it accepts the two
        # selectors, the stdout kind, the filter, the event limit, the follow
        # switch and the transport budget. Every delivery and log option is
        # rejected instead of being silently ignored, because a caller who
        # passed a message or a line count expected a different operation.
        # ``--json`` is rejected as well: events are already one JSON object per
        # line, so a single-result envelope would be a second, contradictory
        # format. Both selectors are required, including in follow mode, because
        # one session may run several agents and each owns its own event socket;
        # a PID that is pinned also makes "the agent exited" a decidable event.
        if (len(args.positionals) != 1 or instruction is not None
                or message is not None or payload_text is not None
                or args.stdin or hasattr(args, "lines")
                or args.graceful or args.all_pids or args.json or args.pipe):
            raise RuntimeUsageError("Invalid events arguments")
        if session_id is None or pid is None:
            raise RuntimeUsageError("events requires both a session and a PID")
        max_events = getattr(args, "max_events", None)
        if max_events is not None and (type(max_events) is not int or max_events <= 0):
            raise RuntimeUsageError("Event limit must be a positive integer")
        if args.follow and max_events is not None:
            # One option says "never exit", the other says "exit after N"; a
            # caller who passed both expected neither behavior.
            raise RuntimeUsageError("Follow and an event limit are mutually exclusive")
        heartbeat = getattr(args, "heartbeat_interval", None)
        if heartbeat is not None and (not math.isfinite(heartbeat) or heartbeat <= 0):
            raise RuntimeUsageError("Heartbeat interval must be positive and finite")
        try:
            event_types = parse_event_types(getattr(args, "event_types", None))
            exclude_event_types = parse_exclude_event_types(
                getattr(args, "exclude_event_types", None))
        except ValueError as exc:
            # A filter that names no pattern is a usage error, not a silent
            # request for every type, and the same holds for an exclusion that
            # names nothing.
            raise RuntimeUsageError(str(exc)) from exc
        if args.no_tool_calls:
            # The shorthand adds to an explicit exclusion list rather than
            # replacing it, so a caller can hide tool payloads and one more
            # noisy type in a single invocation.
            exclude_event_types = list(dict.fromkeys(
                (exclude_event_types or []) + list(NO_TOOL_CALL_EXCLUSIONS)))
        return RuntimeEventsRequest(
            session_id=session_id, pid=pid, is_task=args.is_task,
            event_types=event_types,
            exclude_event_types=exclude_event_types,
            max_events=max_events, follow=args.follow,
            heartbeat_interval=(heartbeat if heartbeat is not None
                                else DEFAULT_HEARTBEAT_INTERVAL),
            timeout=timeout)
    if args.positionals and args.positionals[0] == "info":
        # ``info`` publishes one workspace item, so it accepts only the two
        # selectors and the transport budget. Every delivery and log option is
        # rejected instead of being silently ignored. Both selectors are
        # required because one session may run several agents, so a session
        # alone does not name the process whose runtime is reported.
        _reject_event_options(args)
        if (len(args.positionals) != 1 or instruction is not None
                or message is not None or payload_text is not None
                or args.stdin or hasattr(args, "lines") or args.follow
                or args.is_task or args.graceful or args.all_pids or args.pipe):
            raise RuntimeUsageError("Invalid info arguments")
        if session_id is None or pid is None:
            raise RuntimeUsageError("info requires both a session and a PID")
        return RuntimeInfoRequest(session_id=session_id, pid=pid,
                                  timeout=getattr(args, "timeout", None))
    if args.positionals and args.positionals[0] == "stop":
        # ``stop`` acts on verified agent instances, so it accepts only the
        # selectors plus the two action modifiers. Every delivery, log and
        # transport option is rejected instead of being silently ignored,
        # because a caller who passed a message or a timeout expected a
        # different operation. ``--is-task`` is rejected too: the stdout kind is
        # decided by the row that authorized the target, so a global override
        # would address a different file than the evidence came from. A single
        # stop requires both selectors: one session may run several agents, so a
        # session alone does not name the process to stop, and a PID alone does
        # not prove which session the caller meant. ``--all`` replaces the PID
        # selector with every verified instance of the session, so it forbids a
        # PID rather than widening a request that named one process.
        _reject_event_options(args)
        if (len(args.positionals) != 1 or instruction is not None
                or message is not None or payload_text is not None
                or args.stdin or hasattr(args, "lines") or args.follow
                or args.is_task or args.pipe or hasattr(args, "timeout")):
            raise RuntimeUsageError("Invalid stop arguments")
        if args.all_pids:
            if pid is not None:
                raise RuntimeUsageError("A PID and --all are mutually exclusive")
            if session_id is None:
                raise RuntimeUsageError("stop --all requires a session")
            return RuntimeStopRequest(session_id=session_id, pid=None,
                                      graceful=args.graceful, all_pids=True)
        if session_id is None or pid is None:
            raise RuntimeUsageError("stop requires both a session and a PID")
        return RuntimeStopRequest(session_id=session_id, pid=pid,
                                  graceful=args.graceful)
    control_action = None
    if args.positionals and args.positionals[0] == "logs":
        _reject_event_options(args)
        count = getattr(args, "lines", 20)
        if (len(args.positionals) != 1 or instruction is not None or message is not None or
                payload_text is not None or args.stdin or hasattr(args, "timeout") or
                args.graceful or args.all_pids or args.pipe or
                not 1 <= count <= 10000 or (args.follow and args.json)):
            raise RuntimeUsageError("Invalid logs arguments")
        return RuntimeRequest("logs", lines=count, follow=args.follow,
                              is_task=args.is_task)
    if hasattr(args, "lines") or args.follow:
        raise RuntimeUsageError("Log options apply only to logs")
    _reject_event_options(args)
    if args.graceful:
        # ``--graceful`` is a stop modifier. Rejecting it here keeps a caller who
        # passed it to send/btw/control from believing a cooperative exit was
        # requested while a plain delivery ran instead.
        raise RuntimeUsageError("Graceful applies only to stop")
    if args.all_pids:
        # ``--all`` is a stop selector. Rejecting it here keeps a caller who
        # passed it to send/btw/control from believing every agent of the
        # session was addressed while one delivery ran instead.
        raise RuntimeUsageError("--all applies only to stop")
    if instruction is not None:
        if args.positionals or message is not None or payload_text is not None:
            raise RuntimeUsageError("Conflicting instruction sources")
        token, body = _split_token(instruction)
        if token in ("/send", "/ctx.btw"):
            action, message = ("send" if token == "/send" else "btw"), body
        elif token == "/control":
            if body is None:
                raise RuntimeUsageError("Missing control action")
            control_action, payload_text = _split_token(body)
            action = "control"
        elif token.startswith("/control.") and len(token) > len("/control."):
            action, control_action, payload_text = "control", token[len("/control."):], body
        else:
            raise RuntimeUsageError("Unsupported runtime instruction")
    else:
        if not args.positionals or args.positionals[0] not in ("send", "btw", "control"):
            raise RuntimeUsageError("Missing runtime action")
        action = args.positionals[0]
        expected = 2 if action == "control" else 1
        if len(args.positionals) != expected:
            raise RuntimeUsageError("Invalid runtime action arguments")
        if action == "control":
            control_action = args.positionals[1]
    if args.pipe:
        # ``--pipe`` names the transport ``send`` forces. Rejecting it for every
        # other action keeps a caller who passed it to btw/control from believing
        # a transport was selected for an operation that has no such choice.
        # ``/ctx.btw`` is rejected too: it already names the injection transport,
        # so forcing the pipe would contradict the instruction the caller wrote.
        if action != "send":
            raise RuntimeUsageError("--pipe applies only to send")
    if action == "control":
        if args.stdin or message is not None:
            raise RuntimeUsageError("Control does not accept message input")
        return RuntimeRequest(action, control_action=control_action,
                              payload=_payload(payload_text if payload_text is not None else "{}"),
                              timeout=timeout, is_task=args.is_task)
    if payload_text is not None or (message is not None) == args.stdin:
        raise RuntimeUsageError("Select exactly one message source")
    return RuntimeRequest(action, message=message, timeout=timeout,
                          is_task=args.is_task,
                          channel=(runtime_channel.CHANNEL_PIPE if args.pipe
                                   else runtime_channel.CHANNEL_AUTO))


def _read_stdin(stream):
    """Read at most limit plus one bytes and decode strictly, never prompt."""
    try:
        is_tty = stream.isatty()
    except OSError as exc:
        raise RuntimeInputError("Unable to read stdin") from exc
    if is_tty:
        raise RuntimeUsageError("Interactive stdin is not supported")
    binary = getattr(stream, "buffer", stream)
    chunks, size = [], 0
    while size <= MESSAGE_LIMIT:
        try:
            chunk = binary.read(MESSAGE_LIMIT + 1 - size)
        except OSError as exc:
            raise RuntimeInputError("Unable to read stdin") from exc
        if not chunk:
            break
        if not isinstance(chunk, bytes):
            raise RuntimeUsageError("stdin must provide UTF-8 bytes")
        chunks.append(chunk)
        size += len(chunk)
    if size > MESSAGE_LIMIT:
        raise RuntimeUsageError("Message exceeds input limit")
    try:
        text = b"".join(chunks).decode("utf-8")
    except UnicodeError as exc:
        raise RuntimeUsageError("Invalid UTF-8 stdin") from exc
    if not text.strip():
        raise RuntimeUsageError("Empty stdin message")
    return text


def public_result(result):
    """Select stable fields explicitly; never serialize an exception or body."""
    return {name: getattr(result, name) for name in (
        "ok", "exit_code", "action", "session_id", "pid", "delivery_state",
        "error_code", "message", "bytes_written", "request_id", "response",
        "delivery_unknown",
    )}


def run_runtime_cli(argv, *, stdin=None, executor=None, home_resolver=None,
                    follow_executor=None):
    """Normalize once, execute once and keep help registry lookup best-effort."""
    help_requested = not argv or "--help" in argv
    parser = build_parser(_help_control_actions() if help_requested else None)
    if not argv:
        # A bare invocation is a request for guidance, not an incomplete
        # operation: show the same help as --help and succeed.
        parser.print_help()
        return 0
    json_mode = _json_requested(argv)
    follow_mode = False
    try:
        args = parser.parse_intermixed_args(argv)
        json_mode = args.json
        request = normalize(args)
        if isinstance(request, RuntimeInfoRequest):
            # ``info`` prints the session record document itself, so it returns
            # before the delivery envelope is built. Its document is always
            # JSON, which makes ``--json`` a no-op rather than a second format.
            return run_info(request, home=(home_resolver or get_topsailai_home)())
        if isinstance(request, RuntimeStopRequest):
            # ``stop`` signals one verified instance and prints its own receipt,
            # so it returns before the delivery envelope is built. It reuses the
            # workspace-kill evidence chain, which is why the exit codes and the
            # failure vocabulary are the same as that command's.
            return run_stop(
                request.session_id, request.pid,
                home=(home_resolver or get_topsailai_home)(),
                json_mode=json_mode, graceful=request.graceful,
                all_pids=request.all_pids,
            )
        follow_mode = request.follow
        if isinstance(request, RuntimeEventsRequest):
            # ``events`` streams one JSON line per event, so it has no single
            # result envelope and returns before one is built. With ``follow``
            # it reconnects until the target process is gone, which makes an
            # interrupt its normal exit, exactly like ``logs -f``.
            home = (home_resolver or get_topsailai_home)()
            return run_events(
                request, Path(home) / "workspace" / "task",
                emit=print,
                warn=lambda message: print(message, file=sys.stderr))
        if args.stdin:
            request.message = _read_stdin(sys.stdin if stdin is None else stdin)
        home = (home_resolver or get_topsailai_home)()
        task_dir = Path(home) / "workspace" / "task"
        selectors = {"session_id": getattr(args, "session_id", None),
                     "pid": getattr(args, "pid", None)}
        if follow_mode:
            result = (follow_executor or execute_log_follow)(
                request, task_dir, emit=print,
                warn=lambda message: print(message, file=sys.stderr), **selectors)
        else:
            result = (executor or execute_runtime_request)(request, task_dir, **selectors)
    except RuntimeInputError as exc:
        result = RuntimeResult(
            False, 5, request.action, getattr(args, "session_id", None),
            getattr(args, "pid", None), error_code="input_read_failed",
            message="Unable to read stdin", cause=exc.__cause__)
    except RuntimeUsageError:
        result = RuntimeResult(False, 2, "", error_code="usage_error",
                               message="Invalid runtime arguments")
    except KeyboardInterrupt:
        # A followed log has no bounded end, so an interrupt is its normal exit.
        if follow_mode:
            return 0
        raise
    if json_mode:
        print(json.dumps(public_result(result), ensure_ascii=True))
    elif result.ok and result.action == "logs" and not follow_mode:
        for line in result.response["lines"]:
            print(line)
        if result.response["scan_limited"]:
            print("Log scan limit reached; output is partial", file=sys.stderr)
    elif result.ok and follow_mode:
        # Followed records were already streamed as they arrived.
        pass
    elif result.ok:
        print(f"Runtime {result.action}: {result.delivery_state}")
    else:
        print(f"Runtime failed: {result.error_code} (exit {result.exit_code})", file=sys.stderr)
    return result.exit_code
