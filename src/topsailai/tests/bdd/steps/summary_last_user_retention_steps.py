"""BDD steps for the last-user-message retention switch over real HTTP and SQLite."""

import pytest
from pytest_bdd import given, parsers, then, when

from tests.bdd.summary_last_user_retention_harness import (
    ASSISTANT_TEXT,
    LAST_USER_TEXT,
    OBSERVATION_TEXT,
    SUMMARY_MARKER,
    SummaryLastUserRetentionScenario,
)


@pytest.fixture
def retention_ctx(monkeypatch, tmp_path):
    """Yield one isolated real-HTTP scenario and stop its exact resources."""
    context = SummaryLastUserRetentionScenario(monkeypatch, tmp_path)
    try:
        yield context
    finally:
        context.close()


@given(
    parsers.parse("the last user message retention switch is {value}"),
    target_fixture="retention_case",
)
def given_switch(retention_ctx, value):
    """Start the provider, the database and the production runtime.

    The literal ``unset`` is the only way to exercise the built-in default;
    setting the variable to the same value would pass even if the default were
    wrong.
    """
    retention_ctx.start(keep_last_user=None if value == "unset" else value)
    return retention_ctx


@given("a seeded conversation with an opening observation and a human task")
def given_seed(retention_case):
    """The default seed already carries the reported conversation shape."""
    persisted = retention_case.persisted_texts()
    assert OBSERVATION_TEXT in persisted[0], persisted
    assert ASSISTANT_TEXT in persisted[1], persisted
    assert LAST_USER_TEXT in persisted[2], persisted


@when("the user-facing summarization completes")
def when_summary_completes(retention_case):
    """Run the production persisted-branch summarization path."""
    retention_case.run_summary(force=True)


@when("the user-facing summarization completes without a session")
def when_summary_completes_without_session(retention_case):
    """Run the in-memory branch, the second User2Agent call site."""
    retention_case.run_in_memory_summary(force=True)


@when("the agent-layer summarization completes")
def when_agent_summary_completes(retention_case):
    """Run the agent-layer path, which is a separate reconstruction."""
    retention_case.run_agent_summary(force=True)


@when("the summary partitions are built")
def when_partitions_built(retention_case):
    """Build the partitions without running the summary."""


@then("the last user message is kept in memory")
def then_kept_in_memory(retention_case):
    """The in-memory result must still end with the human message."""
    assert retention_case.last_user_survives_in_memory(), retention_case.memory_texts()


@then("the last user message is dropped from memory")
def then_dropped_from_memory(retention_case):
    """The in-memory result must no longer carry the human message."""
    assert not retention_case.last_user_survives_in_memory(), (
        retention_case.memory_texts()
    )


@then("the last user message is kept in agent memory")
def then_kept_in_agent_memory(retention_case):
    """The agent-layer result must still carry the human message."""
    assert retention_case.last_user_survives_in_agent_memory(), (
        retention_case.agent_memory_texts()
    )


@then("the last user message is dropped from agent memory")
def then_dropped_from_agent_memory(retention_case):
    """The agent-layer result must no longer carry the human message."""
    assert not retention_case.last_user_survives_in_agent_memory(), (
        retention_case.agent_memory_texts()
    )


@then("the last user message is kept in storage")
def then_kept_in_storage(retention_case):
    """A kept row must survive, or a reload resurrects nothing to keep."""
    assert retention_case.last_user_survives_in_storage(), (
        retention_case.persisted_texts()
    )


@then("the last user message is deleted from storage")
def then_deleted_from_storage(retention_case):
    """The persisted row must be removed, or a reload brings it back."""
    assert not retention_case.last_user_survives_in_storage(), (
        retention_case.persisted_texts()
    )


@then("the summary is kept in memory")
def then_summary_kept_in_memory(retention_case):
    """The summary must have replaced the summarized content."""
    assert retention_case.summary_survives_in_memory(), retention_case.memory_texts()


@then("the summary is kept in storage")
def then_summary_kept_in_storage(retention_case):
    """The durable replacement must exist before any row is deleted."""
    assert retention_case.summary_survives_in_storage(), (
        retention_case.persisted_texts()
    )


@then("the summary request reached the provider exactly once")
def then_provider_count_once(retention_case):
    """Prove the summary really ran over the wire, exactly one request."""
    assert retention_case.provider_request_count() == 1


@then("the opening observation is kept in memory")
def then_observation_kept(retention_case):
    """The intrinsic head must survive in every scenario."""
    assert any(OBSERVATION_TEXT in text for text in retention_case.memory_texts()), (
        retention_case.memory_texts()
    )


@then("the User2Agent partitions preserve the last user message")
def then_u2a_partitions_preserve(retention_case):
    """The feasibility half must agree with the reconstruction half."""
    preserved, _compressible = retention_case.user2agent_partitions()
    assert any(LAST_USER_TEXT in text for text in preserved), preserved


@then("the User2Agent partitions compress the last user message")
def then_u2a_partitions_compress(retention_case):
    """With the switch off the human message must be compressible."""
    _preserved, compressible = retention_case.user2agent_partitions()
    assert any(LAST_USER_TEXT in text for text in compressible), compressible


@then("the Agent2LLM partitions preserve the last user message")
def then_a2l_partitions_preserve(retention_case):
    """The agent-layer feasibility half must agree too."""
    preserved, _compressible = retention_case.agent2llm_partitions()
    assert any(LAST_USER_TEXT in text for text in preserved), preserved


@then("the Agent2LLM partitions compress the last user message")
def then_a2l_partitions_compress(retention_case):
    """With the switch off the agent layer must compress it as well."""
    _preserved, compressible = retention_case.agent2llm_partitions()
    assert any(LAST_USER_TEXT in text for text in compressible), compressible


@then("the summary answer is the only assistant message added")
def then_summary_is_the_added_assistant(retention_case):
    """The reconstruction must add exactly one assistant summary message."""
    texts = retention_case.memory_texts()
    assert sum(1 for text in texts if SUMMARY_MARKER in text) == 1, texts