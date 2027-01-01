"""Hook directive adoption contract regressions. Author: DawsonLin."""

import pytest

import topsailai.hooks as hooks
from topsailai.hooks import HookDirective, HookPointResult, point_entry
from topsailai.hooks.contracts import ValidationError
from topsailai.hooks.result_contracts import (
    HandlerIdentity,
    HandlerResult,
    ResultDiagnostic,
    ReturnedValue,
    adopted_directive,
)
from topsailai.hooks.points.workspace.before_input_message import NAME


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """Restore configuration and isolate debt observations without global switches."""
    monkeypatch.setattr(hooks, "_point_configuration", ())
    monkeypatch.setattr(point_entry, "_cleanup_records", {})


def handler(name="a", status="success", value=None, present=True):
    """Build one correlated handler result with an optional normal return."""
    return HandlerResult(
        "execution", NAME, 0, HandlerIdentity(f"module:{name}", name, "module"),
        status=status, not_run_reason="skip" if status == "not_run" else None,
        returned=ReturnedValue(present, "direct", value) if present
        else ReturnedValue(),
        error=ResultDiagnostic("failure", "") if status == "error" else None,
    )


def terminal():
    """Build the unique terminal default Script Hook."""
    return HandlerResult(
        "execution", NAME, 0,
        HandlerIdentity("hook_script", "hook_script", "default_script_hook"),
    )


def test_directive_requires_at_least_one_effect():
    """An empty directive is rejected instead of silently doing nothing."""
    with pytest.raises(ValidationError, match="^directive requests no effect$"):
        HookDirective()
    with pytest.raises(ValidationError, match="^directive requests no effect$"):
        HookDirective(reason="only a reason")


@pytest.mark.parametrize("kwargs", [
    {"inject_message": 1},
    {"inject_message": "x" * 8193},
    {"request_retry": 1},
    {"reason": 1},
    {"reason": "x" * 129},
])
def test_directive_rejects_malformed_fields(kwargs):
    """Exact types and bounds are validated before any caller reads the directive."""
    values = {"inject_message": "continue"}
    values.update(kwargs)
    with pytest.raises(ValidationError):
        HookDirective(**values)


def test_first_successful_directive_is_lifted_in_handler_order():
    """Handler order decides which directive is reported, not truthiness."""
    first = HookDirective(inject_message="first")
    second = HookDirective(inject_message="second")
    handlers = (handler("a", value=first), handler("b", value=second), terminal())
    assert adopted_directive(handlers) is first


def test_failed_and_unrun_handlers_cannot_supply_a_directive():
    """A handler without a normal return has no directive to adopt."""
    directive = HookDirective(inject_message="continue")
    failed = handler("a", status="error", present=False)
    unrun = handler("b", status="not_run", present=False)
    assert adopted_directive((failed, unrun, terminal())) is None
    assert adopted_directive((failed, handler("c", value=directive), terminal())) is directive


def test_ordinary_return_values_are_not_directives():
    """Only an exact HookDirective is adopted; lookalikes stay opaque payloads."""
    for value in (None, False, {"inject_message": "continue"}, "continue"):
        handlers = (handler("a", value=value), terminal())
        assert adopted_directive(handlers) is None


def test_point_result_reports_the_adopted_directive():
    """The aggregate carries the lifted directive without applying it."""
    directive = HookDirective(inject_message="continue", request_retry=True)
    result = HookPointResult(
        "execution", NAME, 0,
        handlers=(handler("a", value=directive), terminal()),
    )
    assert result.adopted is directive
    assert result.decision.action == "continue" and result.decision.authority is None


def test_point_result_without_a_directive_reports_none():
    """An ordinary observation keeps the field empty."""
    result = HookPointResult("execution", NAME, 0, handlers=(terminal(),))
    assert result.adopted is None


def test_explicit_adopted_value_is_preserved():
    """A caller-supplied directive is not overwritten by handler inference."""
    explicit = HookDirective(inject_message="explicit")
    result = HookPointResult(
        "execution", NAME, 0,
        handlers=(handler("a", value=HookDirective(inject_message="other")), terminal()),
        adopted=explicit,
    )
    assert result.adopted is explicit


def test_adopted_rejects_a_lookalike():
    """The field validates its exact type before dependent access."""
    with pytest.raises(ValidationError, match="^invalid adopted directive$"):
        HookPointResult("execution", NAME, 0, handlers=(terminal(),), adopted={"a": 1})


def test_named_entry_reports_a_module_directive(tmp_path):
    """A real Module return reaches the caller through the named entry result."""
    module = tmp_path / "directive.py"
    module.write_text(
        "from topsailai.hooks import HookDirective\n"
        "def main(**payload):\n"
        "    return HookDirective(inject_message='continue', request_retry=True)\n"
    )
    points = point_entry.decode_points({NAME: {"modules": [str(module)]}})
    result = point_entry.execute_point(
        NAME, points, payload={}, internal_root=tmp_path / "empty",
    )
    assert result.status == "success"
    assert result.adopted == HookDirective(inject_message="continue", request_retry=True)
    assert result.handlers[0].returned.value is result.adopted


def test_named_entry_ignores_a_failing_module_directive(tmp_path):
    """A Module that raises has no normal return, so nothing is adopted."""
    module = tmp_path / "failing.py"
    module.write_text(
        "from topsailai.hooks import HookDirective\n"
        "def main(**payload):\n"
        "    raise RuntimeError('boom')\n"
    )
    points = point_entry.decode_points({NAME: {"modules": [str(module)]}})
    result = point_entry.execute_point(
        NAME, points, payload={}, internal_root=tmp_path / "empty",
    )
    assert result.status == "completed_with_errors"
    assert result.adopted is None


def test_directive_is_publicly_exported():
    """The directive contract is reachable from the package root."""
    assert "HookDirective" in hooks.__all__
    assert hooks.HookDirective is HookDirective
