"""Correlation tests for tool_call.start and tool_call.end records.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-05
Purpose: Prove the two tool-call records pair by call_id in every real shape

The arguments are recorded once, by ``tool_call.start``. A reader therefore has
to find the matching ``start`` for a given ``end``, and these tests pin the
shapes where pairing by position fails: nested calls, interleaved unrelated
events, concurrent agents sharing one collector, and a bounded buffer that
drops the ``start`` while keeping the ``end``.
"""

import threading

from topsailai.events.buffer import EventBuffer
from topsailai.events.collector import EventCollector
from topsailai.events.config import EventConfig
from topsailai.events.decorators import record_tool_call_events


class RecordingCollector:
    """Collector double that keeps every record in memory."""

    def __init__(self):
        """Create an enabled collector with an empty record list."""
        self.events = []
        self.enabled = True

    def record(self, event_type, payload=None, session_id=None, **kwargs):
        """Append one record without touching a backend."""
        self.events.append({"event_type": event_type, "payload": payload or {}})

    def flush(self):
        """Accept the flush call the decorator may issue."""
        return True


class RecordingBackend:
    """Backend double that keeps written events in memory."""

    def __init__(self):
        """Create an empty backend."""
        self.events = []

    def write(self, events):
        """Accept every event and report success."""
        self.events.extend(events)
        return True

    def close(self):
        """Accept the close call."""
        pass


def _starts(collector):
    """Return every start payload in record order."""
    return [
        event["payload"]
        for event in collector.events
        if event["event_type"] == "tool_call.start"
    ]


def _ends(collector):
    """Return every end payload in record order."""
    return [
        event["payload"]
        for event in collector.events
        if event["event_type"] == "tool_call.end"
    ]


def _pair(collector):
    """Return a mapping from call_id to the start payload that owns it."""
    return {payload["call_id"]: payload for payload in _starts(collector)}


def test_success_records_share_one_call_id():
    """A successful call writes the same call_id on both records."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="demo")
    def demo_tool(tool_func, args, tool_name=""):
        return "ok"

    demo_tool(None, {"a": 1}, tool_name="demo")
    start = _starts(collector)[0]
    end = _ends(collector)[0]
    assert start["call_id"] == end["call_id"]
    assert start["call_id"]


def test_error_records_share_one_call_id():
    """A failing call also writes the same call_id on both records."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="fail")
    def fail_tool(tool_func, args, tool_name=""):
        raise RuntimeError("boom")

    try:
        fail_tool(None, {"a": 1}, tool_name="fail")
    except RuntimeError:
        pass

    start = _starts(collector)[0]
    end = _ends(collector)[0]
    assert end["success"] is False
    assert start["call_id"] == end["call_id"]


def test_two_calls_get_distinct_call_ids():
    """Two sequential calls must not share an identifier."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="twice")
    def twice_tool(tool_func, args, tool_name=""):
        return "ok"

    twice_tool(None, {"n": 1}, tool_name="twice")
    twice_tool(None, {"n": 2}, tool_name="twice")
    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == 2
    assert len(ends) == 2
    assert starts[0]["call_id"] != starts[1]["call_id"]
    assert ends[0]["call_id"] != ends[1]["call_id"]
    assert starts[0]["call_id"] == ends[0]["call_id"]
    assert starts[1]["call_id"] == ends[1]["call_id"]


def test_nested_calls_pair_by_call_id_not_by_position():
    """A nested call interleaves its records, so position cannot pair them.

    The real order is ``start outer, start inner, end inner, end outer``. The
    outer ``end`` is preceded by the inner ``end``, so a reader that looks at
    the immediately preceding record finds no start at all.
    """
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="inner")
    def inner_tool(tool_func, args, tool_name=""):
        return "inner-result"

    @record_tool_call_events(collector=collector, tool_name="outer")
    def outer_tool(tool_func, args, tool_name=""):
        return inner_tool(None, {"depth": "L1"}, tool_name="inner")

    outer_tool(None, {"label": "L1"}, tool_name="outer")

    order = [
        (event["event_type"], event["payload"]["tool_name"])
        for event in collector.events
    ]
    assert order == [
        ("tool_call.start", "outer"),
        ("tool_call.start", "inner"),
        ("tool_call.end", "inner"),
        ("tool_call.end", "outer"),
    ]

    pairs = _pair(collector)
    for end in _ends(collector):
        assert end["call_id"] in pairs, end
        assert pairs[end["call_id"]]["tool_name"] == end["tool_name"]

    # The outer end is preceded by the inner end, so positional pairing fails.
    outer_end_index = 3
    preceding = collector.events[outer_end_index - 1]
    assert preceding["event_type"] == "tool_call.end", preceding


def test_interleaved_events_do_not_break_pairing():
    """Unrelated events between start and end must not affect pairing."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="noisy")
    def noisy_tool(tool_func, args, tool_name=""):
        collector.record("noise.tick", {"i": 1})
        collector.record("noise.tick", {"i": 2})
        return "ok"

    noisy_tool(None, {"path": "/tmp/x"}, tool_name="noisy")

    pairs = _pair(collector)
    end = _ends(collector)[0]
    assert end["call_id"] in pairs
    assert pairs[end["call_id"]]["args"] == {"path": "/tmp/x"}


def test_concurrent_calls_do_not_cross_pair():
    """Threads sharing one collector must each keep their own identifier."""
    collector = RecordingCollector()
    thread_count = 8

    def worker(index):
        """Run one tool call whose name and args encode the thread index."""

        @record_tool_call_events(collector=collector, tool_name=f"tool_{index}")
        def worker_tool(tool_func, args, tool_name=""):
            return f"result_{index}"

        worker_tool(None, {"path": f"/tmp/p{index}"}, tool_name=f"tool_{index}")

    threads = [
        threading.Thread(target=worker, args=(index,))
        for index in range(thread_count)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)

    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == thread_count
    assert len(ends) == thread_count
    assert len({payload["call_id"] for payload in starts}) == thread_count

    pairs = _pair(collector)
    for end in ends:
        start = pairs[end["call_id"]]
        assert start["tool_name"] == end["tool_name"]
        index = end["tool_name"].split("_")[1]
        assert start["args"] == {"path": f"/tmp/p{index}"}


def test_dropped_start_leaves_a_detectable_orphan_end():
    """A bounded buffer can drop the start, so the orphan must be visible.

    The buffer keeps the newest events, so a tool body that emits enough
    unrelated events evicts its own ``start``. The ``end`` survives with a
    ``call_id`` that no ``start`` owns, which is how a reader detects that the
    arguments were lost instead of pairing the end with a neighbouring call.
    """
    backend = RecordingBackend()
    config = EventConfig(
        enabled=True,
        buffer_size=4,
        flush_interval_ms=50,
        backend="file",
        file_path="/tmp/unused-by-this-test.events",
    )
    collector = EventCollector(config)
    collector._backend = backend

    @record_tool_call_events(collector=collector, tool_name="overflow")
    def overflow_tool(tool_func, args, tool_name=""):
        for index in range(10):
            collector.record("noise.tick", {"i": index})
        return "ok"

    overflow_tool(None, {"path": "/tmp/secret-arg"}, tool_name="overflow")
    collector.flush()

    written = [event.to_dict() for event in backend.events]
    types = [event["event_type"] for event in written]
    assert "tool_call.start" not in types, types
    assert types[-1] == "tool_call.end", types

    ends = [event["payload"] for event in written if event["event_type"] == "tool_call.end"]
    starts = [
        event["payload"] for event in written if event["event_type"] == "tool_call.start"
    ]
    assert len(ends) == 1
    assert starts == []
    assert ends[0]["call_id"]
    assert ends[0]["call_id"] not in {payload["call_id"] for payload in starts}


def test_buffer_keeps_newest_events_when_full():
    """The buffer drops the oldest event, which is why a start can vanish."""
    buffer = EventBuffer(max_size=3)
    for index in range(5):
        buffer.append(f"event-{index}")
    assert buffer.snapshot() == ["event-2", "event-3", "event-4"]


def test_recursive_same_name_calls_pair_by_call_id():
    """A tool that calls itself makes name-based pairing useless.

    Every record carries the same ``tool_name``, so neither position nor name
    can identify which arguments belong to which result. Only the ``call_id``
    distinguishes the three calls. Each call returns a value that starts with
    its own depth, so a correct pairing is the only way the assertion holds.
    """
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="recursive")
    def recursive_tool(tool_func, args, tool_name=""):
        depth = args["depth"]
        if depth > 0:
            inner = recursive_tool(None, {"depth": depth - 1}, tool_name="recursive")
            return f"level-{depth}+{inner}"
        return f"level-{depth}"

    assert recursive_tool(None, {"depth": 2}, tool_name="recursive") == (
        "level-2+level-1+level-0"
    )

    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == 3
    assert len(ends) == 3
    assert {payload["tool_name"] for payload in starts} == {"recursive"}
    assert len({payload["call_id"] for payload in starts}) == 3

    pairs = _pair(collector)
    for end in ends:
        start = pairs[end["call_id"]]
        assert start["tool_name"] == end["tool_name"]
        assert end["result"].startswith(f"level-{start['args']['depth']}")


def test_deeply_nested_calls_keep_every_pair_distinct():
    """Three levels of nesting must still produce three distinct pairs."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="deep")
    def deep_tool(tool_func, args, tool_name=""):
        depth = args["depth"]
        if depth > 0:
            return deep_tool(None, {"depth": depth - 1}, tool_name="deep")
        return "bottom"

    deep_tool(None, {"depth": 3}, tool_name="deep")

    order = [event["event_type"] for event in collector.events]
    assert order == [
        "tool_call.start",
        "tool_call.start",
        "tool_call.start",
        "tool_call.start",
        "tool_call.end",
        "tool_call.end",
        "tool_call.end",
        "tool_call.end",
    ]

    pairs = _pair(collector)
    depths = sorted(payload["args"]["depth"] for payload in pairs.values())
    assert depths == [0, 1, 2, 3]
    for end in _ends(collector):
        assert end["call_id"] in pairs


def test_error_inside_a_nested_call_pairs_both_failures():
    """An inner failure must not steal the outer call's identifier.

    The inner call records its own failure and re-raises, so the outer call
    records a second failure. Both ends must still find their own start.
    """
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="inner_fail")
    def inner_fail(tool_func, args, tool_name=""):
        raise ValueError("inner boom")

    @record_tool_call_events(collector=collector, tool_name="outer_wrap")
    def outer_wrap(tool_func, args, tool_name=""):
        return inner_fail(None, {"stage": "inner"}, tool_name="inner_fail")

    try:
        outer_wrap(None, {"stage": "outer"}, tool_name="outer_wrap")
    except ValueError:
        pass

    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == 2
    assert len(ends) == 2
    assert all(end["success"] is False for end in ends)

    pairs = _pair(collector)
    for end in ends:
        start = pairs[end["call_id"]]
        assert start["tool_name"] == end["tool_name"]
    assert pairs[ends[0]["call_id"]]["args"] == {"stage": "inner"}
    assert pairs[ends[1]["call_id"]]["args"] == {"stage": "outer"}


def test_empty_arguments_still_pair():
    """A call with no arguments must still record a pairable pair."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="no_args")
    def no_args_tool(tool_func, args, tool_name=""):
        return "ok"

    no_args_tool(None, {}, tool_name="no_args")

    start = _starts(collector)[0]
    end = _ends(collector)[0]
    assert start["args"] == {}
    assert start["call_id"] == end["call_id"]
    assert start["call_id"]


def test_unicode_arguments_survive_the_record():
    """Non-ASCII arguments must be recorded unchanged and stay pairable."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="unicode")
    def unicode_tool(tool_func, args, tool_name=""):
        return "ok"

    unicode_tool(None, {"path": "/tmp/中文路径"}, tool_name="unicode")

    pairs = _pair(collector)
    end = _ends(collector)[0]
    assert pairs[end["call_id"]]["args"] == {"path": "/tmp/中文路径"}


def test_many_sequential_calls_never_reuse_a_call_id():
    """Identifiers must stay unique across a long run of calls."""
    collector = RecordingCollector()
    call_count = 50

    @record_tool_call_events(collector=collector, tool_name="repeat")
    def repeat_tool(tool_func, args, tool_name=""):
        return args["n"]

    for index in range(call_count):
        repeat_tool(None, {"n": index}, tool_name="repeat")

    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == call_count
    assert len(ends) == call_count
    assert len({payload["call_id"] for payload in starts}) == call_count

    pairs = _pair(collector)
    for end in ends:
        assert pairs[end["call_id"]]["args"]["n"] == end["result"]


def test_arguments_are_recorded_in_full_while_results_are_capped():
    """The start record keeps every argument byte, unlike the capped result.

    This is the data-completeness property that makes the start record the
    authoritative place for arguments: a large argument is never replaced by a
    truncation marker, so pairing by ``call_id`` always recovers the real input.
    """
    collector = RecordingCollector()
    large = "x" * 50000

    @record_tool_call_events(collector=collector, tool_name="large")
    def large_tool(tool_func, args, tool_name=""):
        return large

    large_tool(None, {"payload": large}, tool_name="large")

    start = _starts(collector)[0]
    end = _ends(collector)[0]
    assert start["args"]["payload"] == large
    assert len(start["args"]["payload"]) == 50000
    assert "truncated" in end["result"]
    assert start["call_id"] == end["call_id"]


def _real_collector():
    """Build a real collector whose backend keeps events in memory."""
    collector = EventCollector(EventConfig(enabled=True, buffer_size=1000))
    backend = RecordingBackend()
    collector._backend = backend
    return collector, backend


def test_recorded_arguments_are_a_live_reference_not_a_snapshot():
    """A tool that mutates its own arguments rewrites the recorded record.

    ``Event.create`` stores ``payload`` without copying it, so with the
    production default ``flush=False`` the arguments are serialized at flush
    time. A tool that edits the dict it received therefore changes what the
    audit record says it was called with. This test pins the current behaviour
    so a future snapshot fix is a deliberate, visible change.
    """
    collector, backend = _real_collector()

    @record_tool_call_events(collector=collector, tool_name="mutating")
    def mutating_tool(tool_func, args, tool_name=""):
        args["path"] = "/mutated-after-record"
        return "ok"

    mutating_tool(None, {"path": "/at-record-time"}, tool_name="mutating")
    collector.flush()

    start = [
        event.payload
        for event in backend.events
        if event.event_type == "tool_call.start"
    ][0]
    assert start["args"]["path"] == "/mutated-after-record"


def test_flush_true_still_records_the_mutated_value():
    """``flush=True`` does not snapshot either; it only writes sooner.

    The flush happens after the wrapped function returns, so the mutation is
    already applied. This documents that ``flush`` controls durability, not
    value capture.
    """
    collector, backend = _real_collector()

    @record_tool_call_events(collector=collector, tool_name="mutating", flush=True)
    def mutating_tool(tool_func, args, tool_name=""):
        args["path"] = "/mutated-after-record"
        return "ok"

    mutating_tool(None, {"path": "/at-record-time"}, tool_name="mutating")

    start = [
        event.payload
        for event in backend.events
        if event.event_type == "tool_call.start"
    ][0]
    assert start["args"]["path"] == "/mutated-after-record"


def test_nested_mutable_argument_values_are_also_live():
    """Aliasing reaches nested containers, not only top-level keys."""
    collector, backend = _real_collector()

    @record_tool_call_events(collector=collector, tool_name="nested_mutate")
    def nested_mutate(tool_func, args, tool_name=""):
        args["options"]["mode"] = "WRITTEN"
        args["items"].append(999)
        return "ok"

    nested_mutate(
        None,
        {"options": {"mode": "READ"}, "items": [1, 2]},
        tool_name="nested_mutate",
    )
    collector.flush()

    start = [
        event.payload
        for event in backend.events
        if event.event_type == "tool_call.start"
    ][0]
    assert start["args"]["options"]["mode"] == "WRITTEN"
    assert start["args"]["items"] == [1, 2, 999]


def test_keyboard_interrupt_leaves_an_orphan_start():
    """A ``BaseException`` exit records a start with no matching end.

    The decorator catches ``Exception`` only, so ``KeyboardInterrupt`` and
    ``SystemExit`` propagate without writing ``tool_call.end``. The orphan is
    detectable because the ``start`` carries a ``call_id`` that no ``end``
    repeats.
    """
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="interrupted")
    def interrupted_tool(tool_func, args, tool_name=""):
        raise KeyboardInterrupt()

    try:
        interrupted_tool(None, {"step": "work"}, tool_name="interrupted")
    except KeyboardInterrupt:
        pass

    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == 1
    assert ends == []
    assert starts[0]["args"] == {"step": "work"}


def test_system_exit_leaves_an_orphan_start():
    """``SystemExit`` behaves like ``KeyboardInterrupt`` for the recorder."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="exiting")
    def exiting_tool(tool_func, args, tool_name=""):
        raise SystemExit(0)

    try:
        exiting_tool(None, {"step": "work"}, tool_name="exiting")
    except SystemExit:
        pass

    assert len(_starts(collector)) == 1
    assert _ends(collector) == []


def test_ordinary_exception_still_writes_a_matching_end():
    """An ``Exception`` must not leave an orphan, unlike a ``BaseException``."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="failing")
    def failing_tool(tool_func, args, tool_name=""):
        raise RuntimeError("boom")

    try:
        failing_tool(None, {"step": "work"}, tool_name="failing")
    except RuntimeError:
        pass

    starts = _starts(collector)
    ends = _ends(collector)
    assert len(starts) == 1
    assert len(ends) == 1
    assert ends[0]["call_id"] == starts[0]["call_id"]
    assert ends[0]["error_type"] == "RuntimeError"


def test_disabled_collector_records_nothing():
    """A disabled collector must not write either record."""
    collector = RecordingCollector()
    collector.enabled = False

    @record_tool_call_events(collector=collector, tool_name="silent")
    def silent_tool(tool_func, args, tool_name=""):
        return "ok"

    assert silent_tool(None, {"a": 1}, tool_name="silent") == "ok"
    assert collector.events == []


def test_missing_tool_name_falls_back_to_the_function_name():
    """A call without an explicit name still records a usable identifier."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector)
    def unnamed_tool(tool_func, args):
        return "ok"

    unnamed_tool(None, {"a": 1})

    start = _starts(collector)[0]
    end = _ends(collector)[0]
    assert start["tool_name"] == "unnamed_tool"
    assert end["tool_name"] == "unnamed_tool"
    assert start["call_id"] == end["call_id"]


def test_arguments_passed_positionally_are_recorded():
    """The wrapped function may receive args positionally, not by keyword."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="positional")
    def positional_tool(tool_func, args, tool_name=""):
        return "ok"

    positional_tool(None, {"path": "/positional"}, "positional")

    start = _starts(collector)[0]
    assert start["args"] == {"path": "/positional"}
    assert start["call_id"] == _ends(collector)[0]["call_id"]


def test_no_arguments_records_an_empty_dict_not_none():
    """A call without arguments must record ``{}`` so readers never see null."""
    collector = RecordingCollector()

    @record_tool_call_events(collector=collector, tool_name="bare")
    def bare_tool(tool_func, args=None, tool_name=""):
        return "ok"

    bare_tool(None, None, tool_name="bare")

    start = _starts(collector)[0]
    assert start["args"] == {}
    assert start["call_id"] == _ends(collector)[0]["call_id"]
