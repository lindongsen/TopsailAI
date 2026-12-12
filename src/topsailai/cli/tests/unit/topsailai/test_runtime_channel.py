"""Channel selection: which transport a runtime message delivery uses.

Author: DawsonLin

Every case here pins one observable fact and the transport it must select, so a
future change that reorders the observations or invents a third signal fails a
named test instead of silently rerouting a message.
"""

import pytest

from cli_topsailai import runtime_channel as channel


def probe(held):
    """Build a descriptor probe that always answers *held*."""
    return lambda pid, pipe: held


def lock(status):
    """Build a lock query that always answers *status*."""
    return lambda session_id: {"status": status}


def raising_lock(error):
    """Build a lock query that always raises *error*."""
    def query(session_id):
        raise error
    return query


def select(**kwargs):
    """Select with the fixture identity, allowing per-case overrides."""
    args = {"pid": 123, "pipe_path": "/task/session.x.123.session.pipe",
            "session_id": "session.x"}
    args.update(kwargs)
    return channel.select_channel(**args)


def test_pipe_held_and_idle_uses_fifo():
    """A waiting agent with a free session consumes the FIFO."""
    decision = select(pipe_probe=probe(True), lock_query=lock("idle"))
    assert decision.channel == channel.CHANNEL_PIPE
    assert decision.reason == channel.REASON_PIPE_WAITING
    assert decision.session_status == "idle"


def test_pipe_held_but_processing_uses_injection():
    """A held pipe with a busy session still leaves the message durable."""
    decision = select(pipe_probe=probe(True), lock_query=lock("processing"))
    assert decision.channel == channel.CHANNEL_INJECTION
    assert decision.reason == channel.REASON_LOCK_PROCESSING
    assert decision.session_status == "processing"


def test_pipe_not_held_uses_injection_without_consulting_lock():
    """A busy agent is decided by the pipe alone, so no child process runs."""
    consulted = []

    def record(session_id):
        consulted.append(session_id)
        return {"status": "idle"}

    decision = select(pipe_probe=probe(False), lock_query=record)
    assert decision.channel == channel.CHANNEL_INJECTION
    assert decision.reason == channel.REASON_PIPE_BUSY
    # The lock state is a second opinion, never the sole rule, and it is only
    # worth its subprocess cost when the pipe already proved usable.
    assert decision.session_status is None
    assert consulted == []


def test_pipe_held_and_unknown_lock_still_uses_fifo():
    """An unobservable second opinion must not block a usable transport."""
    decision = select(pipe_probe=probe(True), lock_query=lock(None))
    assert decision.channel == channel.CHANNEL_PIPE
    assert decision.reason == channel.REASON_LOCK_UNAVAILABLE
    assert decision.session_status is None


def test_pipe_held_and_unexpected_lock_status_still_uses_fifo():
    """A status outside the vocabulary is absent, not a new signal."""
    decision = select(pipe_probe=probe(True), lock_query=lock("weird"))
    assert decision.channel == channel.CHANNEL_PIPE
    assert decision.reason == channel.REASON_LOCK_UNAVAILABLE


def test_pipe_held_and_lock_failure_still_uses_fifo():
    """A failing lock query degrades to the transport the pipe proved."""
    decision = select(pipe_probe=probe(True), lock_query=raising_lock(OSError("no such command")))
    assert decision.channel == channel.CHANNEL_PIPE
    assert decision.reason == channel.REASON_LOCK_UNAVAILABLE


def test_pipe_held_and_lock_returns_non_record_still_uses_fifo():
    """A record that is not a mapping is an absent observation."""
    decision = select(pipe_probe=probe(True), lock_query=lambda session_id: "processing")
    assert decision.channel == channel.CHANNEL_PIPE
    assert decision.reason == channel.REASON_LOCK_UNAVAILABLE


def test_pipe_probe_receives_the_verified_identity():
    """The probe is asked about this target, never a guessed one."""
    seen = []

    def record(pid, pipe):
        seen.append((pid, pipe))
        return True

    select(pipe_probe=record, lock_query=lock("idle"))
    assert seen == [(123, "/task/session.x.123.session.pipe")]


def test_missing_lock_query_falls_back_to_the_existing_command(monkeypatch):
    """The default lock source is the existing command, not a new probe."""
    import cli_topsailai.workspace_session_status as wss

    calls = []
    monkeypatch.setattr(wss, "query_session_status",
                        lambda session_id: calls.append(session_id) or {"status": "idle"})
    decision = select(pipe_probe=probe(True))
    assert calls == ["session.x"]
    assert decision.channel == channel.CHANNEL_PIPE


def test_policies_are_declared_once():
    """The validator and the module cannot drift apart on accepted values."""
    assert channel.CHANNEL_POLICIES == (channel.CHANNEL_AUTO, channel.CHANNEL_PIPE)
    assert channel.CHANNEL_AUTO == "auto"
    assert channel.CHANNEL_PIPE == "pipe"
    assert channel.CHANNEL_INJECTION == "injection"


def test_decision_is_immutable():
    """A published decision cannot be rewritten by a caller."""
    decision = select(pipe_probe=probe(False))
    with pytest.raises(Exception):
        decision.channel = channel.CHANNEL_PIPE


def test_pipe_probe_failure_keeps_fifo_without_a_second_opinion():
    """An unobservable descriptor is not evidence that the agent is working."""
    def boom(pid, pipe):
        raise OSError("proc unreadable")

    decision = select(pipe_probe=boom, lock_query=lock(None))
    assert decision.channel == channel.CHANNEL_PIPE
    assert decision.reason == channel.REASON_PIPE_UNOBSERVABLE
    assert decision.session_status is None


def test_pipe_probe_failure_still_honours_a_processing_lock():
    """A busy session reroutes the message even when the probe cannot answer."""
    def boom(pid, pipe):
        raise OSError("proc unreadable")

    decision = select(pipe_probe=boom, lock_query=lock("processing"))
    assert decision.channel == channel.CHANNEL_INJECTION
    assert decision.reason == channel.REASON_LOCK_PROCESSING
    assert decision.session_status == "processing"


def test_reason_vocabulary_is_stable():
    """Callers branch on these strings, so their values are part of the contract."""
    assert channel.REASON_FORCED_PIPE == "forced_pipe"
    assert channel.REASON_FORCED_BTW == "forced_btw"
    assert channel.REASON_PIPE_WAITING == "pipe_waiting"
    assert channel.REASON_PIPE_BUSY == "pipe_not_held"
    assert channel.REASON_LOCK_PROCESSING == "lock_processing"
    assert channel.REASON_LOCK_UNAVAILABLE == "lock_unavailable"
    assert channel.REASON_PIPE_UNOBSERVABLE == "pipe_unobservable"