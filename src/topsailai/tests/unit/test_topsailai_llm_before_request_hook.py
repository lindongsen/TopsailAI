"""Final provider-request Hook integration. Author: DawsonLin."""

from types import SimpleNamespace

import pytest

import topsailai.ai_base.llm_base as llm_base


def model_with_adapter(adapter):
    """Build the smallest LLMModel instance needed by the final send seam."""
    model = object.__new__(llm_base.LLMModel)
    model.provider_backend = SimpleNamespace(response_adapter=adapter)
    model.models = []
    model.model = object()
    return model


def test_hook_is_the_immediate_operation_before_provider_send(monkeypatch):
    """The provider receives the same parameters immediately after the Hook returns."""
    events = []
    params = {"model": "test", "messages": [{"role": "user", "content": "hello"}]}
    response = object()

    class Adapter:
        """Record the provider boundary without contacting a service."""

        @staticmethod
        def create_response(chat_model, actual_params):
            """Assert no business processing occurs between Hook and send."""
            events.append(("provider", chat_model, actual_params))
            return response

    monkeypatch.setattr(
        llm_base,
        "hook__llm__before__request",
        lambda: events.append(("hook",)),
    )
    model = model_with_adapter(Adapter)

    assert model._create_first_byte_response(params) is response
    assert events == [("hook",), ("provider", model.chat_model, params)]
    assert events[1][2] is params


def test_ordinary_hook_failure_stays_report_only(monkeypatch):
    """A report-only Hook failure does not suppress or change the provider call."""
    params = {"stream": False}
    calls = []

    class Adapter:
        """Capture one provider request."""

        @staticmethod
        def create_response(chat_model, actual_params):
            """Return the exact request object for identity verification."""
            calls.append((chat_model, actual_params))
            return actual_params

    def fail_open():
        """Model the named entry after it has isolated an ordinary failure."""
        return None

    monkeypatch.setattr(llm_base, "hook__llm__before__request", fail_open)
    model = model_with_adapter(Adapter)

    assert model._create_first_byte_response(params) is params
    assert calls == [(model.chat_model, params)]


def test_host_control_stops_before_provider_send(monkeypatch):
    """Host control retains authority and prevents a request from starting."""
    calls = []
    error = KeyboardInterrupt()

    class Adapter:
        """Fail the test if the provider boundary is crossed."""

        @staticmethod
        def create_response(*args):
            """Record an unauthorized provider call."""
            calls.append(args)

    def interrupt():
        """Raise the exact host-control object."""
        raise error

    monkeypatch.setattr(llm_base, "hook__llm__before__request", interrupt)
    model = model_with_adapter(Adapter)

    with pytest.raises(KeyboardInterrupt) as caught:
        model._create_first_byte_response({})
    assert caught.value is error
    assert calls == []
