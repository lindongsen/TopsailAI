"""Acceptance of opt-in ai_tool plugin discovery; author: DawsonLin."""

from pytest_bdd import given, when, then, parsers, scenarios

from plugin_harness import inspect_plugin

scenarios("features/ai_tool_plugin.feature")


@given(parsers.parse('ai_tool plugin configuration is "{configuration}"'),
       target_fixture="configuration")
def plugin_configuration(configuration):
    """Select an operator's explicit configuration."""
    return configuration


@when("the tool registry starts in a fresh process", target_fixture="registry")
def start_registry(configuration, tmp_path):
    """Discover actual tools without calling an external model."""
    return inspect_plugin(tmp_path, configuration != "absent",
                          enabled="" if configuration == "default-flag" else "*",
                          disabled="ai_tool" if configuration == "disabled" else "")


@then(parsers.parse('ai_tool availability is "{availability}"'))
def assert_availability(registry, availability):
    """Assert exact names, registration source, and typed schema presence."""
    expected = sorted(("ai_tool-execute_topsailai_command", "ai_tool-list_agents"))
    assert registry["names"] == (expected if availability == "present" else [])
    if availability == "present":
        assert registry["source"] == "plugins.tools.ai_tool.plugin_ai_tool.ai_tool"
        assert registry["schema_present"]
