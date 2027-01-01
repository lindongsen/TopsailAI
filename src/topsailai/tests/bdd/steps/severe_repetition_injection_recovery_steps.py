"""BDD steps for bounded severe-repetition injection recovery over real HTTP/SSE.

Author: DawsonLin
"""

import pytest
from pytest_bdd import given, parsers, then, when

from topsailai.ai_base.llm_control.exception import LLMSevereRepetitionError
from tests.bdd.severe_repetition_injection_recovery_harness import (
    DEFAULT_RECOVERY_MESSAGE,
    SUCCESS_RESPONSE,
    SevereRepetitionInjectionScenario,
)


@pytest.fixture
def repetition_recovery_ctx(monkeypatch):
    """Yield one isolated real-HTTP scenario and stop its exact resources."""
    context = SevereRepetitionInjectionScenario(monkeypatch)
    yield context
    context.close()


@given(
    "a severe repetition recovery request with one repetitive response before success"
)
def given_one_repetition_then_success(repetition_recovery_ctx):
    """Script one repetitive response followed by a usable completion."""
    repetition_recovery_ctx.script_retry_once_then_success()


@given("a severe repetition recovery request whose repetitive responses repeat")
def given_repetition_repeats(repetition_recovery_ctx):
    """Script two repetitive responses so the retry also fails."""
    repetition_recovery_ctx.script_retry_once_then_fail()


@given("a severe repetition recovery request with recovery disabled")
def given_disabled(repetition_recovery_ctx):
    """Disable only recovery injection while keeping the verdict active."""
    repetition_recovery_ctx.script_disabled()


@given(
    parsers.parse('a severe repetition recovery request configured with "{configured}"')
)
def given_configured_message(repetition_recovery_ctx, configured):
    """Configure custom or blank recovery content for this request."""
    configured_values = {"<empty>": "", "<whitespace>": "   "}
    value = configured_values.get(configured, configured)
    repetition_recovery_ctx.script_configured(value)


@when("the severe repetition recovery request is sent")
def when_request_sent(repetition_recovery_ctx):
    """Send the caller-owned conversation through the real provider boundary."""
    repetition_recovery_ctx.run()


@then("the first request contains no temporary recovery message")
def then_first_request_unchanged(repetition_recovery_ctx):
    """Verify the first provider request contains only caller content."""
    requests = repetition_recovery_ctx.request_messages()
    assert len(requests) == 2
    assert requests[0] == repetition_recovery_ctx.initial_messages


@then("the retried request contains exactly one temporary recovery message")
def then_retry_has_one_message(repetition_recovery_ctx):
    """Verify the retried request carries exactly one injected message."""
    requests = repetition_recovery_ctx.request_messages()
    assert len(requests) == 2
    retried = requests[1]
    assert len(retried) == len(repetition_recovery_ctx.initial_messages) + 1
    assert repetition_recovery_ctx.temporary_message_count(retried) == 1


@then("no request contains a temporary recovery message")
def then_no_request_has_message(repetition_recovery_ctx):
    """Verify disabled recovery never changes the provider request."""
    requests = repetition_recovery_ctx.request_messages()
    assert len(requests) == 1
    assert requests[0] == repetition_recovery_ctx.initial_messages


@then("the request ends with a severe repetition error")
def then_request_fails(repetition_recovery_ctx):
    """Verify the second verdict escapes as the specialized error."""
    assert isinstance(
        repetition_recovery_ctx.error, LLMSevereRepetitionError
    ), repr(repetition_recovery_ctx.error)


@then("the successful request restores the caller-owned conversation")
def then_success_restores_conversation(repetition_recovery_ctx):
    """Verify the injected message is removed after a successful request."""
    assert repetition_recovery_ctx.error is None
    assert repetition_recovery_ctx.result == SUCCESS_RESPONSE
    assert repetition_recovery_ctx.messages == repetition_recovery_ctx.initial_messages


@then("the failed request restores the caller-owned conversation")
def then_failure_restores_conversation(repetition_recovery_ctx):
    """Verify the injected message is removed after a failed request."""
    assert repetition_recovery_ctx.messages == repetition_recovery_ctx.initial_messages


@then(parsers.parse('the retried request contains exactly one "{expected}" message'))
def then_configured_message(repetition_recovery_ctx, expected):
    """Verify the configured recovery content reaches the provider."""
    requests = repetition_recovery_ctx.request_messages()
    assert len(requests) == 2
    retried = requests[1]
    assert len(retried) == len(repetition_recovery_ctx.initial_messages) + 1
    assert repetition_recovery_ctx.temporary_message_count(
        retried, content=expected
    ) == 1
