"""Gherkin steps for the command-produced environment prompt fragment."""

from pathlib import Path

import pytest
from pytest_bdd import given, then, when

from tests.bdd.env_prompt_script_harness import EnvPromptScriptScenario

FIRST_FRAGMENT = "SCRIPT-FRAGMENT-ONE"
SECOND_FRAGMENT = "SCRIPT-FRAGMENT-TWO"


@pytest.fixture
def env_prompt_script_ctx(bdd_tmp_path: Path):
    """Hold one scenario-owned real HTTP harness."""
    context = {"scenario": None}
    yield context
    if context["scenario"] is not None:
        context["scenario"].close()


@given("an environment prompt script scenario with a private mock LLM server")
def given_env_prompt_script_scenario(env_prompt_script_ctx, monkeypatch, bdd_tmp_path):
    """Configure a command-backed environment fragment and a mock provider."""
    env_prompt_script_ctx["scenario"] = EnvPromptScriptScenario(monkeypatch, bdd_tmp_path)


@when("the agent sends one real LLM request with the environment message refreshed")
def when_agent_sends_request(env_prompt_script_ctx):
    """Drive the production direct-chat request path."""
    env_prompt_script_ctx["scenario"].send()


@when("the script source is rewritten to a new fragment")
def when_script_source_is_rewritten(env_prompt_script_ctx):
    """Change the command output before the next regeneration."""
    env_prompt_script_ctx["scenario"].rewrite_source(SECOND_FRAGMENT)


@when("the agent sends a second real LLM request on the same chat")
def when_agent_sends_second_request(env_prompt_script_ctx):
    """Refresh the environment message on the same chat instance."""
    env_prompt_script_ctx["scenario"].send_again()


@then("the environment prompt mock server received exactly 1 completion request")
def then_one_request(env_prompt_script_ctx):
    """Assert one captured provider request."""
    state = env_prompt_script_ctx["scenario"].state()
    assert state["total_requests"] == 1
    assert len(state["request_bodies"]) == 1


@then("the environment prompt mock server received exactly 2 completion requests")
def then_two_requests(env_prompt_script_ctx):
    """Assert both real provider requests completed successfully."""
    state = env_prompt_script_ctx["scenario"].state()
    assert state["total_requests"] == 2
    assert len(state["request_bodies"]) == 2


@then("the captured request contains the script fragment in a system message")
def then_fragment_in_system_message(env_prompt_script_ctx):
    """Assert the fragment lands in the environment system message."""
    body = env_prompt_script_ctx["scenario"].state()["request_bodies"][0]["body"]
    system_contents = [
        message.get("content", "")
        for message in body["messages"]
        if message.get("role") == "system"
    ]
    assert any(FIRST_FRAGMENT in content for content in system_contents)


@then("the captured request contains no script fragment in a user message")
def then_fragment_absent_from_user_messages(env_prompt_script_ctx):
    """Assert the fragment is not duplicated into a user message."""
    body = env_prompt_script_ctx["scenario"].state()["request_bodies"][0]["body"]
    user_contents = [
        message.get("content", "")
        for message in body["messages"]
        if message.get("role") == "user"
    ]
    assert all(FIRST_FRAGMENT not in content for content in user_contents)


@then("the second captured request contains the new script fragment")
def then_second_contains_new_fragment(env_prompt_script_ctx):
    """Assert the refreshed output reaches the model."""
    assert SECOND_FRAGMENT in env_prompt_script_ctx["scenario"].request_text(1)


@then("the second captured request omits the previous script fragment")
def then_second_omits_previous_fragment(env_prompt_script_ctx):
    """Assert the stale output is replaced rather than accumulated."""
    assert FIRST_FRAGMENT not in env_prompt_script_ctx["scenario"].request_text(1)
