"""Final provider-request Hook Point contracts. Author: DawsonLin."""

import asyncio
from dataclasses import replace

import pytest

import topsailai.hooks as hooks
from topsailai.hooks.points.llm import before_request


def test_declaration():
    """The point has one stable unified before name and an empty payload."""
    assert before_request.NAME == "hook__llm__before__request"
    assert before_request.POINT.name == before_request.POINT.definition.name
    assert before_request.POINT.phase == "before"
    assert before_request.POINT.owner == "ai_base.llm_request"
    assert before_request.POINT.failure_policy == "report"
    assert dict(before_request.POINT.definition.payload_schema) == {
        "type": "object",
        "properties": {},
        "required": (),
    }
    with pytest.raises(ValueError):
        replace(before_request.POINT, phase="error")


def test_direct_entry_dispatches_without_request_payload(monkeypatch):
    """The named entry directly dispatches no mutable or sensitive request data."""
    calls = []
    sentinel = object()

    def invoke(name, **payload):
        """Capture the exact direct invocation."""
        calls.append((name, payload))
        return sentinel

    monkeypatch.setattr(hooks, "invoke_hook_point", invoke)
    assert before_request.hook__llm__before__request() is sentinel
    assert calls == [(before_request.NAME, {})]


def test_direct_entry_isolates_ordinary_failure(monkeypatch):
    """An ordinary observer failure cannot prevent the provider request."""
    def fail(*args, **kwargs):
        """Raise one ordinary observer failure."""
        raise RuntimeError("observer failed")

    monkeypatch.setattr(hooks, "invoke_hook_point", fail)
    assert before_request.hook__llm__before__request() is None


@pytest.mark.parametrize("kind", [KeyboardInterrupt, SystemExit, asyncio.CancelledError])
def test_direct_entry_preserves_host_control(kind, monkeypatch):
    """Genuine host control propagates by identity."""
    error = kind()

    def fail(*args, **kwargs):
        """Raise the exact host-control object."""
        raise error

    monkeypatch.setattr(hooks, "invoke_hook_point", fail)
    with pytest.raises(kind) as caught:
        before_request.hook__llm__before__request()
    assert caught.value is error
