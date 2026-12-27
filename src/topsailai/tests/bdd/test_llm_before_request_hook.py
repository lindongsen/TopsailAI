"""Final provider-request Hook acceptance. Author: DawsonLin."""

from types import SimpleNamespace

import pytest
from pytest_bdd import given, when, then, scenarios

import topsailai.hooks as hooks
import topsailai.ai_base.llm_base as llm_base
from topsailai.hooks.points.llm import before_request

scenarios("features/llm_before_request_hook.feature")


@pytest.fixture
def request_case(tmp_path, monkeypatch):
    """Isolate real Hook discovery and a fake provider boundary."""
    monkeypatch.setattr(hooks, "_point_configuration", ())
    events = []
    marker = tmp_path / "observer.marker"
    params = {"model": "test", "messages": [{"role": "user", "content": "hello"}]}

    class Adapter:
        """Record the exact final provider boundary."""

        @staticmethod
        def create_response(chat_model, actual_params):
            """Record provider entry after the Hook Module marker exists."""
            events.append(("provider", marker.exists(), actual_params))
            return actual_params

    model = object.__new__(llm_base.LLMModel)
    model.provider_backend = SimpleNamespace(response_adapter=Adapter)
    model.models = []
    model.model = object()
    return SimpleNamespace(root=tmp_path, events=events, marker=marker,
                           params=params, model=model, result=None)


def configure(request_case, behavior):
    """Create one real configured Module for the final request point."""
    marker = request_case.marker
    body = (
        "from pathlib import Path\n"
        "def main(**payload):\n"
        f"    Path({str(marker)!r}).write_text(repr(payload))\n"
    )
    if behavior == "failing":
        body += "    raise RuntimeError('observer failed')\n"
    else:
        body += "    return payload\n"
    module = request_case.root / "observer.py"
    module.write_text(body)
    hooks.initialize_hook_points({before_request.NAME: {"modules": str(module)}})


@given("a configured final LLM request observer")
def configured_observer(request_case):
    """Configure one successful observation Module."""
    configure(request_case, "success")


@given("a failing final LLM request observer")
def failing_observer(request_case):
    """Configure one ordinarily failing observation Module."""
    configure(request_case, "failing")


@when("the final provider request boundary is crossed")
def cross_boundary(request_case):
    """Call the production final-send seam."""
    request_case.result = request_case.model._create_first_byte_response(request_case.params)


@then("the observer runs before the provider with no request payload")
def observer_before_provider(request_case):
    """The Module sees no request data and completes before provider entry."""
    assert request_case.marker.read_text() == "{}"
    assert request_case.events == [("provider", True, request_case.params)]


@then("the provider receives the unchanged request parameters")
def unchanged_parameters(request_case):
    """The provider and return path retain exact parameter identity."""
    assert request_case.events == [("provider", True, request_case.params)]
    assert request_case.events[0][2] is request_case.params
    assert request_case.result is request_case.params


@then("the provider still receives the unchanged request parameters")
def provider_after_failure(request_case):
    """An ordinary Module error remains report-only."""
    unchanged_parameters(request_case)
