"""Explicit loading and registration-source regression tests; author: DawsonLin."""

import pytest

from plugin_harness import inspect_plugin

EXPECTED_NAMES = sorted([
    "ai_tool-execute_topsailai_command",
    "ai_tool-list_agents",
])


@pytest.mark.parametrize("configured,enabled,disabled,present", [
    (False, "*", "", False),
    (True, "*", "", True),
    (True, "ai_tool", "", True),
    (True, "*", "ai_tool", False),
    (True, "", "", False),
])
def test_explicit_loading(tmp_path, configured, enabled, disabled, present):
    """Configuration and existing enable/disable rules both govern availability."""
    result = inspect_plugin(tmp_path, configured, enabled, disabled)
    assert result["names"] == (EXPECTED_NAMES if present else [])
    if present:
        assert result["source"] == "plugins.tools.ai_tool.plugin_ai_tool.ai_tool"
        assert result["schema_present"] is True
    else:
        assert result["source"] is None


def test_workspace_has_no_package_initializers():
    """Only the plugin package carries __init__.py; discovery stays by folder."""
    workspace = __import__("plugin_harness").WORKSPACE_DIR
    assert (workspace / "plugin_ai_tool" / "__init__.py").exists()
    for folder in (workspace, workspace.parent, workspace.parent.parent):
        assert not (folder / "__init__.py").exists(), folder


def test_tools_constant_exports_both_tools():
    """The module exports the command tool and the inventory tool."""
    from plugin_ai_tool import ai_tool

    assert set(ai_tool.TOOLS) == {
        "execute_topsailai_command",
        "list_agents",
    }
    for name, func in ai_tool.TOOLS.items():
        assert callable(func), name


def test_tools_info_declares_typed_argv_and_timeout():
    """A typed schema keeps argv an array and timeout an integer."""
    from plugin_ai_tool import ai_tool

    spec = ai_tool.TOOLS_INFO["execute_topsailai_command"]["function"]["parameters"]
    assert spec["properties"]["argv"]["type"] == "array"
    assert spec["properties"]["argv"]["items"]["type"] == "string"
    assert spec["properties"]["timeout"]["type"] == "integer"
    assert spec["required"] == ["argv"]


def test_flag_tool_enabled_is_false():
    """A tool that drives agent lifecycle commands is granted explicitly."""
    from plugin_ai_tool import ai_tool

    assert ai_tool.FLAG_TOOL_ENABLED is False


def test_list_agents_returns_items_and_total(tmp_path, monkeypatch):
    """list_agents unwraps the workspace list document into items and total."""
    import json
    import stat

    from plugin_ai_tool import ai_tool

    cli_path = tmp_path / "list-cli"
    cli_path.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'items': [{'session_id': 'wa-1'}, {'session_id': 'wa-2'}],"
        " 'total': 2}))\n",
        encoding="utf-8",
    )
    cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", str(cli_path))

    result = ai_tool.list_agents()
    assert result["success"] is True
    assert result["total"] == 2
    assert [item["session_id"] for item in result["items"]] == ["wa-1", "wa-2"]


def test_list_agents_ignores_extra_arguments(tmp_path, monkeypatch):
    """A caller that passes arguments by mistake still gets the inventory."""
    import stat

    from plugin_ai_tool import ai_tool

    cli_path = tmp_path / "list-cli"
    cli_path.write_text(
        "#!/usr/bin/env python3\nimport json\nprint(json.dumps({'items': []}))\n",
        encoding="utf-8",
    )
    cli_path.chmod(cli_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("TOPSAILAI_CLI_PATH", str(cli_path))

    result = ai_tool.list_agents("ignored", unexpected=True)
    assert result["success"] is True
    assert result["items"] == []
    assert result["total"] == 0
