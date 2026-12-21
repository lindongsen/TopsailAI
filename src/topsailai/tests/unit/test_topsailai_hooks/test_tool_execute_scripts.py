"""Bundled tool-execute Hook scripts Module regressions.

Author: DawsonLin

The Module mirrors ``TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_MESSAGE`` at the three
tool-execution checkpoints. These tests prove the operator contract: an unset
variable costs nothing, a configured script really runs as a child process and
receives the bounded payload through its environment, and no script outcome can
interrupt the tool.
"""

import importlib.util
import json
import logging
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

import topsailai.hooks as hooks
from topsailai.hooks.hook_point_catalog import HookPointCatalog
from topsailai.hooks.points.aibase.tool_execute_scripts import (
    ARGUMENT_COUNT_ENV,
    ARGUMENT_VALUES_ENV,
    DURATION_ENV,
    ERROR_CATEGORY_ENV,
    TOOL_NAME_ENV,
    build_script_env,
)
from topsailai.utils import hook_tool

PHASES = ("before", "after", "error")
MODULE_NAME = "run_hook_scripts.py"


@pytest.fixture(autouse=True)
def isolated_points():
    """Restore the process-wide point snapshot around every test."""
    hooks.initialize_hook_points({})
    yield
    hooks.initialize_hook_points({})


def phase_module(phase):
    """Return the entry package and bundled Module for one phase."""
    package = __import__(
        f"topsailai.hooks.points.aibase.{phase}_tool_execute", fromlist=["point"]
    )
    path = (Path(hooks.__file__).parent / "points" / "aibase"
            / f"{phase}_tool_execute" / "modules" / MODULE_NAME)
    spec = importlib.util.spec_from_file_location(
        f"probe_{phase}_tool_execute_scripts", path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return package, module


def script(path, output, text="ran"):
    """Create one real executable Script writing a single marker."""
    path.write_text(f"#!/bin/sh\nprintf '{text}' >> '{output}'\n")
    path.chmod(0o755)
    return path


def capture_script(path, output, variable):
    """Create one real executable Script writing one environment value."""
    path.write_text(f'#!/bin/sh\nprintf \'%s\' "${variable}" > \'{output}\'\n')
    path.chmod(0o755)
    return path


def payload(**overrides):
    """Return one minimal bounded payload with the documented field names."""
    value = {
        "tool_name": "operate_task_pool",
        "argument_count": 2,
        "argument_keys": ("action", "timeout_seconds"),
        "argument_values": {"action": "wait", "timeout_seconds": 5},
    }
    value.update(overrides)
    return value


@pytest.mark.parametrize("phase", PHASES)
def test_env_key_matches_documented_name(phase):
    """Each Module owns exactly one documented variable name."""
    _, module = phase_module(phase)
    assert module.ENV_KEY == f"TOPSAILAI_HOOK_SCRIPTS_{phase.upper()}_TOOL_EXECUTE"


@pytest.mark.parametrize("phase", PHASES)
def test_unset_variable_runs_no_child(phase, monkeypatch):
    """An unset variable returns immediately without spawning a process."""
    _, module = phase_module(phase)
    monkeypatch.delenv(module.ENV_KEY, raising=False)
    launch = Mock()
    monkeypatch.setattr(hook_tool.cmd_tool, "exec_cmd", launch)
    assert module.main(**payload()) == {"scripts": 0}
    launch.assert_not_called()


@pytest.mark.parametrize("phase", PHASES)
def test_configured_script_runs_as_child(phase, tmp_path, monkeypatch):
    """A configured script really executes and its marker proves the run."""
    _, module = phase_module(phase)
    output = tmp_path / "trace"
    monkeypatch.setenv(module.ENV_KEY, str(script(tmp_path / "notify", output)))
    assert module.main(**payload()) == {"scripts": 1}
    assert output.read_text() == "ran"


@pytest.mark.parametrize("phase", PHASES)
def test_hook_tool_failure_is_logged(phase, monkeypatch, caplog):
    """An unexpected dispatch failure is logged and converted to a safe result."""
    _, module = phase_module(phase)
    monkeypatch.setattr(hook_tool, "call_hook_scripts",
                        Mock(side_effect=RuntimeError("fixture dispatch failure")))
    with caplog.at_level(logging.WARNING):
        assert module.main(**payload()) == {"scripts": 0}
    assert f"{phase}_tool_execute_hook_scripts_failed" in caplog.text


@pytest.mark.parametrize("phase", PHASES)
def test_argument_values_reach_script_environment(phase, tmp_path, monkeypatch):
    """The bounded argument values reach a real Script child as JSON."""
    _, module = phase_module(phase)
    output = tmp_path / "values"
    monkeypatch.setenv(module.ENV_KEY,
                       str(capture_script(tmp_path / "capture", output, ARGUMENT_VALUES_ENV)))
    assert module.main(**payload()) == {"scripts": 1}
    assert json.loads(output.read_text()) == {"action": "wait", "timeout_seconds": 5}


@pytest.mark.parametrize("phase", PHASES)
def test_tool_name_and_count_reach_script_environment(phase, tmp_path, monkeypatch):
    """The scalar metadata fields are exported as their own variables."""
    _, module = phase_module(phase)
    name_out = tmp_path / "name"
    count_out = tmp_path / "count"
    script_path = tmp_path / "capture_all"
    script_path.write_text(
        f'#!/bin/sh\nprintf \'%s\' "$TOPSAILAI_TOOL_NAME" > \'{name_out}\'\n'
        f'printf \'%s\' "$TOPSAILAI_TOOL_ARGUMENT_COUNT" > \'{count_out}\'\n'
    )
    script_path.chmod(0o755)
    monkeypatch.setenv(module.ENV_KEY, str(script_path))
    assert module.main(**payload()) == {"scripts": 1}
    assert name_out.read_text() == "operate_task_pool"
    assert count_out.read_text() == "2"


def test_masked_value_stays_masked_in_environment(tmp_path, monkeypatch):
    """The builder already masked credentials; the bridge never re-exposes them."""
    _, module = phase_module("before")
    output = tmp_path / "values"
    monkeypatch.setenv(module.ENV_KEY,
                       str(capture_script(tmp_path / "capture", output, ARGUMENT_VALUES_ENV)))
    module.main(**payload(argument_values={"api_key": "***", "action": "wait"}))
    assert json.loads(output.read_text()) == {"api_key": "***", "action": "wait"}
    assert "SECRET" not in output.read_text()


def test_oversized_environment_value_is_truncated(tmp_path, monkeypatch):
    """Enormous values are truncated by the single hook_tool budget."""
    _, module = phase_module("before")
    marker = tmp_path / "truncated"
    script_path = tmp_path / "capture_oversized"
    script_path.write_text(
        '#!/bin/sh\n'
        'case "$TOPSAILAI_TOOL_ARGUMENT_VALUES" in\n'
        f'  *"(force to truncate)") printf truncated > \'{marker}\';;\n'
        f'  *) printf full > \'{marker}\';;\n'
        'esac\n'
    )
    script_path.chmod(0o755)
    monkeypatch.setenv(module.ENV_KEY, str(script_path))
    module.main(**payload(argument_values={"text": "x" * 70_000}))
    assert marker.read_text() == "truncated"


def test_duration_and_error_category_are_phase_specific():
    """Only the success phase exports duration and only the error phase a category."""
    common = payload()
    assert set(build_script_env(common)) == {
        TOOL_NAME_ENV, ARGUMENT_COUNT_ENV, ARGUMENT_VALUES_ENV,
    }
    assert DURATION_ENV not in build_script_env(common)
    assert ERROR_CATEGORY_ENV not in build_script_env(common)
    success = build_script_env(payload(duration_sec=1.5))
    assert success[DURATION_ENV] == "1.5"
    assert ERROR_CATEGORY_ENV not in success
    failure = build_script_env(payload(error_category="ValueError"))
    assert failure[ERROR_CATEGORY_ENV] == "ValueError"
    assert DURATION_ENV not in failure


def test_null_fields_render_as_empty_environment_strings():
    """Absent tool name or count become an empty string, not 'None'."""
    env = build_script_env({"tool_name": None, "argument_count": None,
                            "argument_values": {}})
    assert env[TOOL_NAME_ENV] == ""
    assert env[ARGUMENT_COUNT_ENV] == ""
    assert env[ARGUMENT_VALUES_ENV] == "{}"


@pytest.mark.parametrize("phase", PHASES)
def test_bundled_module_is_a_permanent_point_member(phase):
    """The Module is discovered from the bundled folder without configuration."""
    package, _ = phase_module(phase)
    entry = getattr(package, f"hook__aibase__{phase}__tool_execute")
    result = entry(**payload())
    assert [item.handler.name for item in result.handlers] == [MODULE_NAME, "hook_script"]


@pytest.mark.parametrize("phase", PHASES)
def test_bundled_module_runs_through_real_entry(phase, tmp_path, monkeypatch):
    """The real named entry executes the bundled Module and the operator script."""
    package, module = phase_module(phase)
    output = tmp_path / "trace"
    monkeypatch.setenv(module.ENV_KEY, str(script(tmp_path / "notify", output)))
    entry = getattr(package, f"hook__aibase__{phase}__tool_execute")
    result = entry(**payload())
    assert result.status == "success"
    bundled = [item for item in result.handlers if item.handler.name == MODULE_NAME]
    assert len(bundled) == 1
    assert bundled[0].status == "success"
    assert bundled[0].returned.value == {"scripts": 1}
    assert output.read_text() == "ran"


@pytest.mark.parametrize("phase", PHASES)
def test_declarations_match_names_and_validate(phase):
    """Each point has a declaration whose name and phase agree with its entry."""
    package, _ = phase_module(phase)
    point = package.POINT
    assert point.name == package.NAME == point.definition.name
    assert point.phase == {"before": "before", "after": "success", "error": "error"}[phase]
    assert point.mode == "sync"
    assert point.owner == "ai_base.tool_execute"
    assert point.failure_policy == "report"
    assert point.latency_budget_ms == 1_000
    assert point.definition.payload_limit_bytes == 65_536
    catalog_point = HookPointCatalog((point,)).get(package.NAME)
    assert catalog_point is not None and catalog_point.name == point.name
    assert catalog_point.phase == point.phase
    with pytest.raises(ValueError):
        replace(point, phase="error" if phase != "error" else "before")
    with pytest.raises(ValueError):
        replace(point, definition=replace(point.definition, name="other"))


def test_declaration_properties_match_the_payload_contract():
    """The declared properties are exactly the payload fields the builder emits."""
    before_pkg, _ = phase_module("before")
    after_pkg, _ = phase_module("after")
    error_pkg, _ = phase_module("error")
    assert set(before_pkg.POINT.definition.payload_schema["properties"]) == {
        "tool_name", "argument_count", "argument_keys", "argument_values",
    }
    assert set(after_pkg.POINT.definition.payload_schema["properties"]) == {
        "tool_name", "argument_count", "argument_keys", "argument_values",
        "duration_sec",
    }
    assert set(error_pkg.POINT.definition.payload_schema["properties"]) == {
        "tool_name", "argument_count", "argument_keys", "argument_values",
        "error_category",
    }
