"""Human-decision prompt before boundary regressions.

Author: DawsonLin

``ask_decision`` is the one state where the agent is already blocked and has no
other way to reach the Human, so its prompt must announce itself exactly as a
complete message and a confirmation do. These tests pin the dispatch, the
ordering, the suppression guards, and the promise that the answer path is
unchanged.
"""

from unittest.mock import Mock

import pytest

from topsailai.hooks.points.workspace import before_input_decision as point
from topsailai.tools import human_tool


@pytest.fixture
def entry(monkeypatch):
    """Replace only the public Hook Point, not decision semantics."""
    call = Mock(return_value=())
    monkeypatch.setattr(point, "hook__workspace__before__input_decision", call)
    return call


@pytest.fixture
def usable_input(monkeypatch):
    """Provide a usable input source so the guards do not short-circuit."""
    monkeypatch.setattr(human_tool, "_is_sub_agent_context", lambda: False)
    monkeypatch.setattr(human_tool, "_has_usable_input_source", lambda *a, **k: True)
    monkeypatch.setattr(human_tool, "_resolve_input_funcs", lambda: (None, lambda *a: "yes"))


def test_hook_fires_once_with_the_prompt(entry, usable_input):
    """Invoke the point once, carrying the exact prompt the Human will see."""
    result = human_tool.ask_decision("Deploy to prod?", options=["yes", "no"])
    assert result["status"] == "answered"
    assert result["answer"] == "yes"
    entry.assert_called_once()
    assert "Deploy to prod?" in entry.call_args.kwargs["tips"]


def test_hook_runs_before_the_answer_is_read(entry, usable_input, monkeypatch):
    """The announcement precedes the read, so a blocked agent is visible first."""
    trace = []
    entry.side_effect = lambda **kwargs: trace.append("hook")
    monkeypatch.setattr(
        human_tool, "_resolve_input_funcs",
        lambda: (None, lambda *a: trace.append("read") or "yes"),
    )
    human_tool.ask_decision("Deploy to prod?")
    assert trace == ["hook", "read"]


def test_invalid_request_does_not_announce(entry, usable_input):
    """A rejected request never reaches a prompt, so it must not announce one."""
    result = human_tool.ask_decision("")
    assert result["status"] == "invalid_request"
    entry.assert_not_called()


def test_sub_agent_context_does_not_announce(entry, monkeypatch):
    """A nested agent cannot prompt, so announcing would describe an invisible prompt."""
    monkeypatch.setattr(human_tool, "_is_sub_agent_context", lambda: True)
    result = human_tool.ask_decision("Blocked?", default="d")
    assert result["status"] == "unavailable"
    entry.assert_not_called()


def test_missing_input_source_does_not_announce(entry, monkeypatch):
    """Without a usable channel the prompt is never shown, so it must not announce."""
    monkeypatch.setattr(human_tool, "_is_sub_agent_context", lambda: False)
    monkeypatch.setattr(human_tool, "_has_usable_input_source", lambda *a, **k: False)
    result = human_tool.ask_decision("Blocked?", default="d")
    assert result["status"] == "unavailable"
    entry.assert_not_called()


def test_hook_failure_does_not_break_the_decision(entry, usable_input):
    """An operator notice is an observation, never a gate on the Human's answer."""
    entry.side_effect = RuntimeError("fixture hook failure")
    result = human_tool.ask_decision("Deploy to prod?")
    assert result["status"] == "answered"
    assert result["answer"] == "yes"


@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit()])
def test_hook_interrupt_propagates(entry, usable_input, error):
    """Host interruption before the read propagates unchanged."""
    entry.side_effect = error
    with pytest.raises(type(error)) as caught:
        human_tool.ask_decision("Deploy to prod?")
    assert caught.value is error


def test_message_checkpoint_is_not_dispatched(entry, usable_input, monkeypatch):
    """A decision does not dispatch the complete-message checkpoint."""
    message_point = Mock()
    monkeypatch.setattr(
        "topsailai.hooks.points.workspace.before_input_message."
        "hook__workspace__before__input_message", message_point)
    human_tool.ask_decision("Deploy to prod?")
    message_point.assert_not_called()


def test_timeout_path_still_announces(entry, monkeypatch):
    """A prompt that times out was still shown, so it must have announced."""
    monkeypatch.setattr(human_tool, "_is_sub_agent_context", lambda: False)
    monkeypatch.setattr(human_tool, "_has_usable_input_source", lambda *a, **k: True)
    monkeypatch.setattr(
        human_tool, "_resolve_input_funcs",
        lambda: (None, Mock(side_effect=TimeoutError)),
    )
    result = human_tool.ask_decision("Deploy to prod?", timeout_seconds=1, default="no")
    assert result["status"] == "timeout"
    entry.assert_called_once()
