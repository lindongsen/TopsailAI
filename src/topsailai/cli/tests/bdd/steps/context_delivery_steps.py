"""Step definitions for static and dynamic launcher context delivery.

Author: DawsonLin
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, then, when

from tests.bdd.context_delivery_harness import (
    CONTEXT_FILE_PATTERN,
    ContextDeliveryScenario,
)


@pytest.fixture
def context_delivery_ctx(tmp_path: Path) -> dict[str, Any]:
    """Provide one scenario-owned workspace and launcher harness."""
    return {"scenario": ContextDeliveryScenario(tmp_path)}


@given("a workspace whose launcher context is delivered in static mode")
def static_launch(context_delivery_ctx: dict[str, Any]) -> None:
    """Run the real launcher with context_delivery.mode static."""
    context_delivery_ctx["scenario"].launch("static")


@given("a workspace whose launcher context is delivered in dynamic mode")
def dynamic_launch(context_delivery_ctx: dict[str, Any]) -> None:
    """Run the real launcher with context_delivery.mode dynamic."""
    context_delivery_ctx["scenario"].launch("dynamic")


@given("the same workspace whose launcher context is delivered in dynamic mode")
def dynamic_launch_after_static(context_delivery_ctx: dict[str, Any]) -> None:
    """Run the dynamic launch in the workspace the static launch just used."""
    context_delivery_ctx["scenario"].launch("dynamic")


@when("the dynamic environment prompt command runs")
def run_dynamic_command(context_delivery_ctx: dict[str, Any]) -> None:
    """Execute the configured command exactly as the agent would."""
    scenario = context_delivery_ctx["scenario"]
    record = scenario.record("dynamic")
    assert record["script_returncode"] == 0, record["script_stderr"]


@then("the dynamic script output equals the static user observation content")
def outputs_are_identical(context_delivery_ctx: dict[str, Any]) -> None:
    """Require byte-identical content between the two delivery modes."""
    scenario = context_delivery_ctx["scenario"]
    static_content = scenario.record("static")["user_observation"]
    dynamic_output = scenario.record("dynamic")["env_script_fragment"]
    assert static_content, "static mode delivered no user observation"
    assert dynamic_output, "dynamic mode produced no script output"
    assert dynamic_output == static_content


@then("the dynamic script output reflects the current context sources")
def output_reflects_sources(context_delivery_ctx: dict[str, Any]) -> None:
    """Require the command to assemble the configured sources on each run."""
    record = context_delivery_ctx["scenario"].record("dynamic")
    assert "BASE-CONTEXT" in record["env_script_fragment"]
    assert "ITEM-CONTEXT" in record["env_script_fragment"]

@then("the dynamic script output equals the command stdout")
def stdout_matches_output(context_delivery_ctx: dict[str, Any]) -> None:
    """Require the command's own stdout to carry the same content."""
    record = context_delivery_ctx["scenario"].record("dynamic")
    assert record["script_stdout"].strip() == record["env_script_fragment"]


@then("the dynamic script output is part of the environment prompt")
def output_in_environment_prompt(context_delivery_ctx: dict[str, Any]) -> None:
    """Require the fragment to reach the Environment system prompt."""
    record = context_delivery_ctx["scenario"].record("dynamic")
    assert record["env_script_fragment"] in record["env_prompt"]


@then("the dynamic launch leaves the opening user observation empty")
def dynamic_observation_empty(context_delivery_ctx: dict[str, Any]) -> None:
    """Require dynamic mode to move the launcher context out of the observation."""
    record = context_delivery_ctx["scenario"].record("dynamic")
    assert record["context_user_message_env"] == ""
    assert record["user_observation"] == ""


@then("the static launch keeps the opening user observation and no script")
def static_observation_present(context_delivery_ctx: dict[str, Any]) -> None:
    """Require static mode to keep the historical observation contract."""
    record = context_delivery_ctx["scenario"].record("static")
    assert record["context_user_message_env"]
    assert record["obtain_env_prompt_script"] == ""
    assert record["env_script_fragment"] == ""


@then("the dynamic command carries no cached context file")
def command_carries_no_cache(context_delivery_ctx: dict[str, Any]) -> None:
    """Require the command to re-assemble the context instead of reading a cache."""
    scenario = context_delivery_ctx["scenario"]
    command = scenario.dynamic_command()
    assert "--context-cache" not in command
    assert command[command.index("--print-context")] == "--print-context"
    assert command[command.index("--project-workspace") + 1] == str(
        scenario.workspace
    )
    assert command[command.index("--item") + 1] == "default"


@when("a context source document is rewritten after the launch")
def rewrite_source_document(context_delivery_ctx: dict[str, Any]) -> None:
    """Change one context source document while the session is running."""
    context_delivery_ctx["scenario"].rewrite_source(
        "item.md", "ITEM-CONTEXT-EDITED"
    )


@when("the dynamic environment prompt command runs again")
def run_dynamic_command_again(context_delivery_ctx: dict[str, Any]) -> None:
    """Trigger one more Environment refresh through the same command."""
    scenario = context_delivery_ctx["scenario"]
    context_delivery_ctx["refreshed_output"] = scenario.run_dynamic_command()


@then("the refreshed output reflects the rewritten document")
def refreshed_output_reflects_rewrite(
    context_delivery_ctx: dict[str, Any]
) -> None:
    """Require the refreshed content to carry the edited source document."""
    output = context_delivery_ctx["refreshed_output"]
    assert "ITEM-CONTEXT-EDITED" in output
    assert "ITEM-CONTEXT" not in output.replace("ITEM-CONTEXT-EDITED", "")


@then("the launcher context file is removed after the driver exits")
def context_file_removed_after_exit(context_delivery_ctx: dict[str, Any]) -> None:
    """Require the launcher to clean up the context file it wrote for the launch."""
    scenario = context_delivery_ctx["scenario"]
    record = scenario.record("dynamic")
    assert record["tmp_context_files"], "no launcher context file was present"
    tmp_dir = scenario.workspace / ".tmp"
    leftovers = [
        name for name in os.listdir(tmp_dir)
        if CONTEXT_FILE_PATTERN.match(name)
    ] if tmp_dir.is_dir() else []
    assert leftovers == []
