"""
Unit tests for the ``tool_call.denied`` record.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-06
Purpose: Prove a refused call's arguments reach the events file

A denied call never reaches ``record_tool_call_events``, because that decorator
sits inside ``with_tool_approval`` and the denial raises before it runs. These
tests pin the replacement record: its exact field set, the ``instance_id`` join
to the approval records, the ``decision_by`` channel that separates a human
refusal from a policy timeout, and the guarantee that telemetry can never change
the approval outcome.
"""

import threading

import pytest

from topsailai.ai_base.tool_approval import matcher
from topsailai.ai_base.tool_approval.exceptions import ToolApprovalDeniedError
from topsailai.ai_base.tool_approval.instance import ApprovalDecision, ToolApprovalInstance
from tests.unit.test_topsailai_ai_base_tool_approval_decorator import (
    MockTransport,
    make_wrapped,
)

DENIED_EVENT = "tool_call.denied"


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


@pytest.fixture
def mock_collector(monkeypatch):
    """Replace the global event collector so records stay in memory.

    The ``mock_collector`` fixture in ``tests/unit/events/conftest.py`` is scoped
    to that directory, so this file defines its own instead of importing a
    fixture pytest cannot see.
    """
    from topsailai.events import collector as collector_module

    mock = RecordingCollector()
    original = getattr(collector_module, "_collector_instance", None)
    collector_module._collector_instance = mock
    yield mock
    collector_module._collector_instance = original


def _configure(monkeypatch, rules: str) -> None:
    """Enable approval with the given rules and drop the cached rule set."""
    monkeypatch.setenv("TOPSAILAI_TOOL_APPROVAL_ENABLED", "1")
    monkeypatch.setenv("TOPSAILAI_TOOL_APPROVAL_RULES", rules)
    matcher.clear_approval_rules_cache()


def _denied_records(collector) -> list:
    """Return only the ``tool_call.denied`` payloads from a mock collector."""
    return [e["payload"] for e in collector.events if e["event_type"] == DENIED_EVENT]


def _records_of(collector, event_type: str) -> list:
    """Return every payload of one event type from a mock collector."""
    return [e["payload"] for e in collector.events if e["event_type"] == event_type]


def run_cmd(cmd):
    """Stand-in tool body; it must never run when approval refuses the call."""
    return f"ran {cmd}"


class TestDeniedRecordPayload:
    """The record must carry the arguments and the correlation key."""

    def test_human_denial_records_arguments(self, monkeypatch, mock_collector):
        """A human refusal records the arguments that were refused."""
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "policy": "deny"}]',
        )
        transport = MockTransport()
        wrapped, calls = make_wrapped(transport)

        def resolve_later():
            if not transport.request_ready.wait(timeout=1):
                return
            transport.resolve(transport.instances[0].id, "deny")

        threading.Thread(target=resolve_later).start()
        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "rm -rf /data"}, tool_name="cmd_tool-exec_cmd")

        assert calls == []
        records = _denied_records(mock_collector)
        assert len(records) == 1
        assert records[0]["args"] == {"cmd": "rm -rf /data"}
        assert records[0]["tool_name"] == "cmd_tool-exec_cmd"

    def test_payload_field_set_is_exact(self, monkeypatch, mock_collector):
        """The payload holds exactly the documented fields and no call_id.

        A refused call produces neither ``tool_call.start`` nor
        ``tool_call.end``, so a generated ``call_id`` would pair with nothing.
        ``instance_id`` is the join key instead.
        """
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "policy": "deny"}]',
        )
        transport = MockTransport()
        wrapped, _ = make_wrapped(transport)

        def resolve_later():
            if not transport.request_ready.wait(timeout=1):
                return
            transport.resolve(transport.instances[0].id, "deny")

        threading.Thread(target=resolve_later).start()
        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "ls"}, tool_name="cmd_tool-exec_cmd")

        payload = _denied_records(mock_collector)[0]
        assert set(payload) == {
            "tool_name",
            "args",
            "instance_id",
            "rule_name",
            "status",
            "decision_by",
        }
        assert "call_id" not in payload

    def test_instance_id_joins_the_approval_records(self, monkeypatch, mock_collector):
        """One instance_id links the refusal to its request and decision."""
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "policy": "deny"}]',
        )
        transport = MockTransport()
        wrapped, _ = make_wrapped(transport)

        def resolve_later():
            if not transport.request_ready.wait(timeout=1):
                return
            transport.resolve(transport.instances[0].id, "deny")

        threading.Thread(target=resolve_later).start()
        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "ls"}, tool_name="cmd_tool-exec_cmd")

        denied = _denied_records(mock_collector)[0]
        request = _records_of(mock_collector, "tool_approval.request")[0]
        decision = _records_of(mock_collector, "tool_approval.decision")[0]

        assert denied["instance_id"] == request["instance_id"] == decision["instance_id"]
        assert denied["rule_name"] == request["rule_name"] == decision["rule_name"]

    def test_empty_arguments_are_recorded_as_empty_mapping(self, monkeypatch, mock_collector):
        """A refused call with no arguments still records an empty mapping."""
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "policy": "deny"}]',
        )
        transport = MockTransport()
        wrapped, _ = make_wrapped(transport)

        def resolve_later():
            if not transport.request_ready.wait(timeout=1):
                return
            transport.resolve(transport.instances[0].id, "deny")

        threading.Thread(target=resolve_later).start()
        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {}, tool_name="cmd_tool-exec_cmd")

        assert _denied_records(mock_collector)[0]["args"] == {}


class TestDecisionByChannel:
    """``decision_by`` must separate a human refusal from a policy timeout."""

    def test_human_denial_is_attributed_to_user(self, monkeypatch, mock_collector):
        """A human refusal records ``decision_by == 'user'``."""
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "policy": "deny"}]',
        )
        transport = MockTransport()
        wrapped, _ = make_wrapped(transport)

        def resolve_later():
            if not transport.request_ready.wait(timeout=1):
                return
            transport.resolve(transport.instances[0].id, "deny")

        threading.Thread(target=resolve_later).start()
        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "ls"}, tool_name="cmd_tool-exec_cmd")

        payload = _denied_records(mock_collector)[0]
        assert payload["decision_by"] == "user"
        assert payload["status"] == "denied"

    def test_policy_timeout_is_attributed_to_policy(self, monkeypatch, mock_collector):
        """A timeout resolved by policy records ``decision_by == 'policy'``.

        ``wait_for_decision`` converts a timeout into ``denied``, so ``status``
        alone cannot tell the two apart. This is the case that proves
        ``decision_by`` is the real discriminator.
        """
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "timeout": 0.05, "policy": "deny"}]',
        )
        transport = MockTransport()
        wrapped, calls = make_wrapped(transport)

        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "ls"}, tool_name="cmd_tool-exec_cmd")

        assert calls == []
        payload = _denied_records(mock_collector)[0]
        assert payload["decision_by"] == "policy"
        assert payload["status"] == "denied"


class TestFailClosedGuard:
    """An action outside the reachable set must be refused and recorded."""

    def test_unexpected_action_is_refused_and_recorded(self, monkeypatch, mock_collector):
        """A DENY action is refused immediately and still records its arguments.

        ``decide()`` never returns DENY today, so this guard is unreachable in
        production. It exists because falling through to the approval wait would
        let a ``policy='allow'`` timeout auto-approve a call that was meant to be
        denied.
        """
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "policy": "allow"}]',
        )

        def fake_decide(self):
            """Return a DENY action the real matcher never produces."""
            return ApprovalDecision(action=ApprovalDecision.DENY)

        monkeypatch.setattr(ToolApprovalInstance, "decide", fake_decide)
        transport = MockTransport()
        wrapped, calls = make_wrapped(transport)

        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "ls"}, tool_name="cmd_tool-exec_cmd")

        assert calls == []
        assert transport.instances == []
        records = _denied_records(mock_collector)
        assert len(records) == 1
        assert records[0]["args"] == {"cmd": "ls"}
        assert records[0]["status"] == "denied"


class TestTelemetryCannotChangeOutcome:
    """A recording failure must not alter the approval result."""

    def test_recording_failure_keeps_the_denial(self, monkeypatch):
        """A failing recorder still raises the original denial."""
        _configure(
            monkeypatch,
            '[{"match": "cmd_tool-exec_cmd", "mode": "require", "timeout": 0.05, "policy": "deny"}]',
        )

        def broken_record_event(event_type, payload, **kwargs):
            """Simulate a backend that cannot accept the record."""
            raise RuntimeError("backend unavailable")

        monkeypatch.setattr(
            "topsailai.ai_base.tool_approval.decorator.record_event",
            broken_record_event,
        )
        transport = MockTransport()
        wrapped, calls = make_wrapped(transport)

        with pytest.raises(ToolApprovalDeniedError):
            wrapped(run_cmd, {"cmd": "ls"}, tool_name="cmd_tool-exec_cmd")

        assert calls == []
