"""Runtime events contracts: bounded streaming, follow reconnect and rejection.

Author: DawsonLin
"""

import json
from pathlib import Path
import socket
import time
from unittest.mock import Mock

import pytest

from cli_topsailai import runtime_cli as cli
from cli_topsailai import runtime_events as events
from cli_topsailai import runtime_target


class FakeSocket:
    """Serve scripted frames and record what the client sent."""

    def __init__(self, frames, timeout_after=None):
        """Initialize the scripted frame list and the sent-frame log."""
        self.frames = list(frames)
        self.sent = []
        self.closed = False
        self.timeout_after = timeout_after
        self.reads = 0

    def sendall(self, data):
        """Record one encoded frame."""
        self.sent.append(data)

    def recv(self, size):
        """Return the next scripted chunk, or raise a read timeout."""
        self.reads += 1
        if self.timeout_after is not None and self.reads > self.timeout_after:
            raise socket.timeout()
        if not self.frames:
            return b""
        return self.frames.pop(0)

    def close(self):
        """Mark the socket closed."""
        self.closed = True


def frame(**fields):
    """Encode one protocol frame as a JSONL chunk."""
    return (json.dumps(fields) + "\n").encode()


def subscribed():
    """Return the server's subscription confirmation chunk."""
    return frame(type="subscribed", subscriber_id="s1")


def event(name):
    """Return one event chunk carrying the given type.

    The key is ``event_type`` because that is what the real protocol sends:
    ``Event.to_dict()`` serializes the dataclass field, and the server encodes
    that dictionary verbatim. A fixture using ``type`` would let every filter
    test pass vacuously, because the production filter reads ``event_type``.
    """
    return frame(type="event", event={"event_type": name, "payload": {}})


def make_request(**overrides):
    """Build a normalized request with the fields the tests care about."""
    fields = dict(session_id="sess", pid=4242, is_task=False,
                  event_types=None, max_events=None, follow=False,
                  heartbeat_interval=10.0, timeout=5.0)
    fields.update(overrides)
    return events.RuntimeEventsRequest(**fields)


def patch_target(monkeypatch, socket_path="/tmp/x.session.events.sock"):
    """Replace target resolution so no real process or socket is needed."""
    target = Mock()
    target.task_dir = Path("/tmp")
    target.session_id = "sess"
    target.pid = 4242
    monkeypatch.setattr(events, "_resolve_socket_path",
                        lambda request, task_dir: (target, socket_path))
    return target


class TestStreamSocket:
    """One connection reports why it stopped and emits every event."""

    def test_emits_events_until_the_limit(self):
        """A limit stops the stream after exactly that many events."""
        sock = FakeSocket([subscribed(), event("a"), event("b"), event("c")])
        emitted = []
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", max_events=2,
            emit=emitted.append, connect=lambda path, timeout: sock)
        assert (count, reason) == (2, events.STOP_LIMIT)
        assert [json.loads(line)["event_type"] for line in emitted] == ["a", "b"]
        assert sock.closed is True

    def test_closed_link_is_reported_as_closed(self):
        """An empty read ends the stream as a closed link."""
        sock = FakeSocket([subscribed()])
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", emit=lambda line: None,
            connect=lambda path, timeout: sock)
        assert (count, reason) == (0, events.STOP_CLOSED)

    def test_rejected_subscription_is_not_a_normal_end(self):
        """A server error frame is a rejection, not a clean close."""
        sock = FakeSocket([frame(type="error", message="denied")])
        warnings = []
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", emit=lambda line: None,
            warn=warnings.append, connect=lambda path, timeout: sock)
        assert (count, reason) == (0, events.STOP_REJECTED)
        assert "denied" in warnings[0]

    def test_unreachable_endpoint_is_reported(self):
        """A refused connection is unreachable rather than closed."""
        def refuse(path, timeout):
            raise OSError("refused")

        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", emit=lambda line: None,
            warn=lambda message: None, connect=refuse)
        assert (count, reason) == (0, events.STOP_UNREACHABLE)

    def test_deadline_stops_an_idle_live_target(self):
        """An idle target never sends or closes, so the deadline must stop it.

        This is the regression that hung a bounded command forever against a
        live but silent agent. The subscription must succeed first, otherwise
        the confirmation read would stop the call and the main loop would never
        be exercised.
        """
        class IdleForever(FakeSocket):
            """Confirm the subscription, then idle until a wall-clock window ends.

            The idle window is finite so a missing deadline fails the assertion
            instead of hanging the suite. It is measured in wall-clock time
            rather than in read count because reads complete far faster than the
            deadline below, so a read-count window would close the link first
            and the deadline check would never be exercised.
            """

            def __init__(self, frames):
                """Start with only the confirmation frame available."""
                super().__init__(frames)
                self.idle_until = time.monotonic() + 2.0

            def recv(self, size):
                """Serve the confirmation, then idle, then report a close."""
                if self.frames:
                    return self.frames.pop(0)
                if time.monotonic() < self.idle_until:
                    raise socket.timeout()
                return b""

        sock = IdleForever([subscribed()])
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", emit=lambda line: None,
            deadline=time.monotonic() + 0.05,
            connect=lambda path, timeout: sock)
        assert (count, reason) == (0, events.STOP_TIMEOUT)

    def test_no_deadline_keeps_streaming(self):
        """Without a deadline an idle link is not stopped by a time budget."""
        class IdleThenClosed(FakeSocket):
            """Confirm the subscription, then idle a few reads and close."""

            def __init__(self):
                """Start with only the confirmation frame available."""
                super().__init__([subscribed()])
                self.idle_reads = 0

            def recv(self, size):
                """Serve the confirmation first, then idle and close."""
                if self.frames:
                    return self.frames.pop(0)
                self.idle_reads += 1
                if self.idle_reads <= 3:
                    raise socket.timeout()
                return b""

        sock = IdleThenClosed()
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", emit=lambda line: None,
            connect=lambda path, timeout: sock)
        assert (count, reason) == (0, events.STOP_CLOSED)
        assert sock.idle_reads > 3


class TestRunEvents:
    """The command exits on its own budget and follows until the target dies."""

    def test_bounded_mode_returns_zero_on_deadline(self, monkeypatch):
        """A bounded call ends normally when its budget expires."""
        patch_target(monkeypatch)
        sock = FakeSocket([subscribed()], timeout_after=0)
        code = events.run_events(
            make_request(timeout=0.05), Path("/tmp"), emit=lambda line: None,
            warn=lambda message: None, connect=lambda path, timeout: sock)
        assert code == 0

    def test_bounded_mode_returns_transport_code_when_unreachable(self, monkeypatch):
        """An unreachable endpoint is a transport failure, not a clean end."""
        patch_target(monkeypatch)

        def refuse(path, timeout):
            raise OSError("refused")

        code = events.run_events(
            make_request(), Path("/tmp"), emit=lambda line: None,
            warn=lambda message: None, connect=refuse)
        assert code == events.TRANSPORT_EXIT_CODE

    def test_follow_reconnects_while_the_target_lives(self, monkeypatch):
        """A dropped link reconnects instead of ending the command."""
        target = patch_target(monkeypatch)
        monkeypatch.setattr(runtime_target, "revalidate_runtime_target",
                            lambda resolved: None)
        sockets = [FakeSocket([subscribed()]), FakeSocket([subscribed()])]
        opened = []

        def connect(path, timeout):
            opened.append(path)
            return sockets[len(opened) - 1]

        sleeps = []

        def stop_after_two(delay):
            sleeps.append(delay)
            if len(sleeps) >= 2:
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            events.run_events(
                make_request(follow=True), Path("/tmp"),
                emit=lambda line: None, warn=lambda message: None,
                sleep=stop_after_two, connect=connect)
        assert len(opened) == 2

    def test_follow_exits_when_the_target_is_gone(self, monkeypatch):
        """An agent that exits ends the command, which is the requested rule."""
        patch_target(monkeypatch)

        def gone(resolved):
            raise runtime_target.RuntimeTargetError("target_not_found", "gone")

        monkeypatch.setattr(runtime_target, "revalidate_runtime_target", gone)
        sock = FakeSocket([subscribed()])
        code = events.run_events(
            make_request(follow=True), Path("/tmp"), emit=lambda line: None,
            warn=lambda message: None, sleep=lambda delay: None,
            connect=lambda path, timeout: sock)
        assert code == 0

    def test_resolution_failure_returns_the_target_exit_code(self, monkeypatch):
        """An unprovable target fails before any socket is opened."""
        def missing(request, task_dir):
            raise runtime_target.RuntimeTargetError("target_not_found", "gone")

        monkeypatch.setattr(events, "_resolve_socket_path", missing)
        warnings = []
        code = events.run_events(
            make_request(), Path("/tmp"), emit=lambda line: None,
            warn=warnings.append, connect=lambda path, timeout: None)
        assert code == 3
        assert "target_not_found" in warnings[0]


class TestParseEventTypes:
    """The filter accepts comma-separated patterns and rejects empty input."""

    def test_splits_and_strips(self):
        """Whitespace around patterns is removed."""
        assert events.parse_event_types(" tool_call.* , llm.* ") == [
            "tool_call.*", "llm.*"]

    def test_omitted_means_every_type(self):
        """An absent filter is None, which the server reads as no filter."""
        assert events.parse_event_types(None) is None

    def test_empty_text_is_rejected(self):
        """An empty filter is a usage error rather than a silent no-filter."""
        with pytest.raises(ValueError):
            events.parse_event_types("  ,  ")


class TestNormalize:
    """Every rejected option is rejected explicitly, never ignored."""

    def parse(self, argv):
        """Drive the real parser and normalizer."""
        parser = cli.build_parser()
        return cli.normalize(parser.parse_intermixed_args(argv))

    def test_accepts_both_selectors(self):
        """A session and a PID produce an events request."""
        request = self.parse(["events", "-s", "sess", "-p", "42"])
        assert isinstance(request, events.RuntimeEventsRequest)
        assert (request.session_id, request.pid) == ("sess", 42)

    def test_requires_a_pid(self):
        """A session alone cannot name one process's event socket."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-s", "sess"])

    def test_requires_a_session(self):
        """A PID alone is rejected for the same reason."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-p", "42"])

    @pytest.mark.parametrize("extra", [
        ["--json"], ["-m", "hi"], ["-a", "{}"], ["-i", "/send hi"],
        ["-n", "5"], ["--stdin"], ["--graceful"], ["--all"],
    ])
    def test_rejects_foreign_options(self, extra):
        """A delivery or log option means the caller wanted another action."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-s", "sess", "-p", "42"] + extra)

    def test_rejects_follow_with_a_limit(self):
        """One option says never exit, the other says exit after N."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-s", "sess", "-p", "42", "-f", "--max-events", "5"])

    @pytest.mark.parametrize("value", ["0", "-1", "abc"])
    def test_rejects_a_bad_event_limit(self, value):
        """The limit must be a positive integer."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-s", "sess", "-p", "42", "--max-events", value])

    @pytest.mark.parametrize("value", ["0", "-1", "nan"])
    def test_rejects_a_bad_heartbeat(self, value):
        """The heartbeat must be positive and finite."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-s", "sess", "-p", "42",
                        "--heartbeat-interval", value])

    def test_follow_is_accepted(self):
        """Follow mode is a valid bounded-free request."""
        request = self.parse(["events", "-s", "sess", "-p", "42", "-f"])
        assert request.follow is True


class TestDispatch:
    """The command returns before the delivery envelope is built."""

    def test_events_dispatch_streams_and_returns(self, monkeypatch):
        """An events request reaches run_events and returns its exit code."""
        called = {}

        def fake_run(request, task_dir, **kwargs):
            called["request"] = request
            called["task_dir"] = task_dir
            return 0

        monkeypatch.setattr(cli, "run_events", fake_run)
        code = cli.run_runtime_cli(
            ["events", "-s", "sess", "-p", "42"],
            home_resolver=lambda: "/tmp/home")
        assert code == 0
        assert isinstance(called["request"], events.RuntimeEventsRequest)
        assert called["task_dir"] == Path("/tmp/home/workspace/task")

    def test_events_never_builds_a_result_envelope(self, monkeypatch):
        """The delivery executor must not run for an events request."""
        executor = Mock(side_effect=AssertionError("executor must not run"))
        monkeypatch.setattr(cli, "run_events", lambda request, task_dir, **kw: 0)
        code = cli.run_runtime_cli(
            ["events", "-s", "sess", "-p", "42"], executor=executor,
            home_resolver=lambda: "/tmp/home")
        assert code == 0
        assert executor.call_count == 0


class TestExclusionFiltering:
    """Excluded events are dropped before they are printed or counted."""

    def test_excludes_matching_types(self):
        """A wildcard exclusion drops the matching events and keeps the rest."""
        sock = FakeSocket([
            subscribed(),
            event("tool_call.start"), event("llm.response.raw"),
            event("tool_call.end"),
        ])
        emitted = []
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1",
            exclude_event_types=["tool_call.*"],
            emit=emitted.append, connect=lambda path, timeout: sock)
        assert (count, reason) == (1, events.STOP_CLOSED)
        assert [json.loads(line)["event_type"] for line in emitted] == [
            "llm.response.raw"]

    def test_exclusion_keeps_thought_content(self):
        """Excluding tool calls must not touch the thought carried by llm events.

        The thought lives in ``llm.response.raw``'s ``content`` field, so a
        ``tool_call.*`` exclusion cannot reach it. This pins the user-visible
        promise that suppressing tool traffic keeps reasoning visible.
        """
        sock = FakeSocket([
            subscribed(),
            frame(type="event", event={
                "event_type": "llm.response.raw",
                "payload": {"content": "topsailai.thought\nplan the work"},
            }),
            event("tool_call.end"),
        ])
        emitted = []
        events.stream_socket(
            "/tmp/x", subscriber_id="s1",
            exclude_event_types=["tool_call.*"],
            emit=emitted.append, connect=lambda path, timeout: sock)
        assert len(emitted) == 1
        payload = json.loads(emitted[0])["payload"]
        assert "topsailai.thought" in payload["content"]

    def test_limit_counts_only_printed_events(self):
        """``max_events`` counts visible events, never suppressed ones.

        This is the trap the filter ordering exists for: counting before the
        exclusion check would end the stream after N suppressed events and
        print nothing at all.
        """
        sock = FakeSocket([
            subscribed(),
            event("tool_call.start"), event("tool_call.end"),
            event("llm.request.start"), event("llm.request.end"),
        ])
        emitted = []
        count, reason = events.stream_socket(
            "/tmp/x", subscriber_id="s1", max_events=2,
            exclude_event_types=["tool_call.*"],
            emit=emitted.append, connect=lambda path, timeout: sock)
        assert (count, reason) == (2, events.STOP_LIMIT)
        assert [json.loads(line)["event_type"] for line in emitted] == [
            "llm.request.start", "llm.request.end"]

    def test_no_exclusion_keeps_every_event(self):
        """An absent exclusion list must not behave like "exclude everything".

        ``matches_event_type`` treats an empty pattern list as a match, so the
        guard in ``is_excluded`` is what keeps the default path intact.
        """
        sock = FakeSocket([subscribed(), event("a"), event("b")])
        emitted = []
        count, _ = events.stream_socket(
            "/tmp/x", subscriber_id="s1", exclude_event_types=None,
            emit=emitted.append, connect=lambda path, timeout: sock)
        assert count == 2
        assert len(emitted) == 2

    def test_empty_pattern_list_keeps_every_event(self):
        """An empty list is the same as no exclusion, not a blanket drop."""
        sock = FakeSocket([subscribed(), event("a")])
        emitted = []
        count, _ = events.stream_socket(
            "/tmp/x", subscriber_id="s1", exclude_event_types=[],
            emit=emitted.append, connect=lambda path, timeout: sock)
        assert count == 1
        assert len(emitted) == 1


class TestIsExcluded:
    """The matcher reuses the server's wildcard semantics."""

    @pytest.mark.parametrize("event_type,patterns,expected", [
        ("tool_call.start", ["tool_call.*"], True),
        ("tool_call.end", ["tool_call.*"], True),
        ("tool_call.warning", ["tool_call.*"], True),
        ("llm.response.raw", ["tool_call.*"], False),
        ("llm.response.raw", ["llm.response.raw"], True),
        ("llm.response.raw", ["llm.*"], True),
        ("anything", ["*"], True),
        ("anything", None, False),
        ("anything", [], False),
        (None, ["tool_call.*"], False),
    ])
    def test_matches_like_the_server(self, event_type, patterns, expected):
        """Exclusion uses the same wildcard rules the server filter uses."""
        assert events.is_excluded(event_type, patterns) is expected

    def test_shorthand_spares_the_diagnostic(self):
        """The shorthand drops payload events but keeps the warning.

        ``tool_call.warning`` reports repeated tool use; it is a diagnostic, not
        a payload, so the shorthand must not silence it. ``tool_call.denied``
        carries the refused call's arguments, so it is a payload and must be
        dropped like the other two.
        """
        assert events.is_excluded(
            "tool_call.start", list(events.NO_TOOL_CALL_EXCLUSIONS)) is True
        assert events.is_excluded(
            "tool_call.end", list(events.NO_TOOL_CALL_EXCLUSIONS)) is True
        assert events.is_excluded(
            "tool_call.denied", list(events.NO_TOOL_CALL_EXCLUSIONS)) is True
        assert events.is_excluded(
            "tool_call.warning", list(events.NO_TOOL_CALL_EXCLUSIONS)) is False


class TestParseExcludeEventTypes:
    """The exclusion filter accepts comma-separated patterns and rejects empty."""

    def test_splits_and_strips(self):
        """Whitespace around patterns is removed."""
        assert events.parse_exclude_event_types(" tool_call.* , llm.* ") == [
            "tool_call.*", "llm.*"]

    def test_omitted_means_exclude_nothing(self):
        """An absent filter is None, which excludes nothing."""
        assert events.parse_exclude_event_types(None) is None

    @pytest.mark.parametrize("text", ["", "  ", ",", " , , "])
    def test_empty_text_is_rejected(self, text):
        """An empty filter is a usage error, never a silent exclude-nothing."""
        with pytest.raises(ValueError):
            events.parse_exclude_event_types(text)


class TestExclusionOptions:
    """The two exclusion options are parsed, merged, and validated."""

    def parse(self, argv):
        """Drive the real parser and normalizer."""
        parser = cli.build_parser()
        return cli.normalize(parser.parse_intermixed_args(argv))

    def test_explicit_patterns_are_kept(self):
        """An explicit exclusion list reaches the request unchanged."""
        request = self.parse([
            "events", "-s", "sess", "-p", "42",
            "--exclude-event-types", "tool_call.*"])
        assert request.exclude_event_types == ["tool_call.*"]

    def test_shorthand_expands_to_the_payload_types(self):
        """The shorthand names the payload events explicitly."""
        request = self.parse([
            "events", "-s", "sess", "-p", "42", "--no-tool-calls"])
        assert request.exclude_event_types == [
            "tool_call.start", "tool_call.end", "tool_call.denied"]

    def test_shorthand_adds_to_an_explicit_list(self):
        """The shorthand extends an explicit list instead of replacing it."""
        request = self.parse([
            "events", "-s", "sess", "-p", "42", "--no-tool-calls",
            "--exclude-event-types", "llm.response.raw"])
        assert request.exclude_event_types == [
            "llm.response.raw", "tool_call.start", "tool_call.end",
            "tool_call.denied"]

    def test_shorthand_and_explicit_overlap_once(self):
        """A pattern named twice appears once."""
        request = self.parse([
            "events", "-s", "sess", "-p", "42", "--no-tool-calls",
            "--exclude-event-types", "tool_call.start"])
        assert request.exclude_event_types == [
            "tool_call.start", "tool_call.end", "tool_call.denied"]

    @pytest.mark.parametrize("text", ["", "  ", ",,,", " , "])
    def test_rejects_an_empty_exclusion(self, text):
        """An empty exclusion is a usage error rather than a silent no-op."""
        with pytest.raises(cli.RuntimeUsageError):
            self.parse(["events", "-s", "sess", "-p", "42",
                        "--exclude-event-types", text])

    def test_exclusion_works_with_follow(self):
        """Client-side filtering is orthogonal to reconnect mode."""
        request = self.parse([
            "events", "-s", "sess", "-p", "42", "-f",
            "--exclude-event-types", "tool_call.*"])
        assert request.follow is True
        assert request.exclude_event_types == ["tool_call.*"]


class TestConflictingRepeats:
    """A repeated option with a different value is rejected, as documented."""

    @pytest.mark.parametrize("option,first,second", [
        ("--event-types", "tool_call.*", "llm.*"),
        ("--exclude-event-types", "tool_call.*", "llm.*"),
        ("--max-events", "5", "9"),
        ("--heartbeat-interval", "3", "4"),
    ])
    def test_conflicting_values_are_rejected(self, option, first, second):
        """Silently keeping the last value would hide a caller mistake."""
        parser = cli.build_parser()
        with pytest.raises(cli.RuntimeUsageError):
            cli.normalize(parser.parse_intermixed_args([
                "events", "-s", "sess", "-p", "42",
                option, first, option, second]))

    @pytest.mark.parametrize("option,value", [
        ("--event-types", "tool_call.*"),
        ("--exclude-event-types", "tool_call.*"),
        ("--max-events", "5"),
        ("--heartbeat-interval", "3"),
    ])
    def test_identical_repeats_are_permitted(self, option, value):
        """Repeating the same value is harmless and stays allowed."""
        parser = cli.build_parser()
        request = cli.normalize(parser.parse_intermixed_args([
            "events", "-s", "sess", "-p", "42",
            option, value, option, value]))
        assert isinstance(request, events.RuntimeEventsRequest)


class TestEventOptionLeakGuard:
    """Event options belong to events and are rejected everywhere else."""

    @pytest.mark.parametrize("action", [
        ["info", "-s", "sess", "-p", "42"],
        ["stop", "-s", "sess", "-p", "42"],
        ["logs", "-s", "sess", "-p", "42"],
        ["send", "-s", "sess", "-p", "42", "-m", "hi"],
        ["btw", "-s", "sess", "-p", "42", "-m", "hi"],
        ["control", "heartbeat", "-s", "sess", "-p", "42"],
    ])
    @pytest.mark.parametrize("extra", [
        ["--event-types", "tool_call.*"],
        ["--exclude-event-types", "tool_call.*"],
        ["--no-tool-calls"],
        ["--max-events", "5"],
        ["--heartbeat-interval", "3"],
    ])
    def test_event_options_are_rejected(self, action, extra):
        """An event option on another action means the caller wanted events."""
        parser = cli.build_parser()
        with pytest.raises(cli.RuntimeUsageError):
            cli.normalize(parser.parse_intermixed_args(action + extra))

    @pytest.mark.parametrize("action", [
        ["info", "-s", "sess", "-p", "42"],
        ["stop", "-s", "sess", "-p", "42"],
        ["logs", "-s", "sess", "-p", "42"],
        ["send", "-s", "sess", "-p", "42", "-m", "hi"],
    ])
    def test_actions_still_work_without_event_options(self, action):
        """The guard must not reject a legitimate call."""
        parser = cli.build_parser()
        request = cli.normalize(parser.parse_intermixed_args(action))
        assert request is not None
