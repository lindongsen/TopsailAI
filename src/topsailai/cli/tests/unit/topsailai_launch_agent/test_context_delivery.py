"""Tests for static and dynamic launcher context delivery.

Author: DawsonLin
"""

import shlex
import sys
from pathlib import Path
from unittest import mock

import pytest

import topsailai_launch_agent as launcher
from topsailai.context import prompt_env

_LAUNCHER_PATH = Path(launcher.__file__).resolve()


def _write_settings(workspace, driver, mode=None, item="default", script=None):
    """Write settings with distinct base and selected-item context markers.

    ``script`` overrides the configured context-delivery command; ``None`` keeps
    the launcher command, and an empty string exercises the default fallback.
    """
    (workspace / "base.md").write_text("BASE-CONTEXT", encoding="utf-8")
    (workspace / "item.md").write_text("ITEM-CONTEXT", encoding="utf-8")
    lines = [
        f"ai_agent_driver: {str(driver)!r}",
        'workspace: "."',
    ]
    if mode is not None:
        if script is None:
            script = f"{shlex.quote(sys.executable)} {shlex.quote(str(_LAUNCHER_PATH))}"
        lines.extend([
            "context_delivery:",
            f"  mode: {mode}",
            f"  script: {script!r}",
        ])
    lines.extend([
        "context:",
        "  _:",
        '    - "base.md"',
        f"  {item}:",
        '    - "item.md"',
        "environment:",
        "  _: {}",
        f"  {item}: {{}}",
    ])
    settings_dir = workspace / ".topsailai"
    settings_dir.mkdir()
    (settings_dir / "settings.yaml").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def _run_launcher(monkeypatch, workspace, extra_args=None):
    """Prepare one launcher process using a captured subprocess driver call."""
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "topsailai_launch_agent.py",
            "--subprocess",
            "--item",
            "default",
            *(extra_args or []),
        ],
    )
    monkeypatch.setattr(launcher, "_driver_exists", lambda _driver: True)


def test_unset_delivery_keeps_static_opening_observation(monkeypatch, tmp_path):
    """An absent setting keeps the existing user-observation environment contract."""
    _write_settings(tmp_path, "fake-driver")
    observed = {}

    def capture_run(command, **kwargs):
        context_path = kwargs["env"]["TOPSAILAI_CONTEXT_USER_MESSAGE"]
        observed.update(kwargs["env"])
        observed["context"] = Path(context_path).read_text(encoding="utf-8")
        return mock.Mock(returncode=0)

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    assert observed["TOPSAILAI_CONTEXT_USER_MESSAGE"]
    assert "BASE-CONTEXT" in observed["context"]
    assert "ITEM-CONTEXT" in observed["context"]
    assert "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT" not in observed


def test_dynamic_delivery_reassembles_context_on_each_refresh(
    monkeypatch, tmp_path
):
    """Dynamic delivery re-runs the context assembly on every Environment refresh."""
    _write_settings(tmp_path, "fake-driver", mode="dynamic")
    observed = {}

    def capture_run(command, **kwargs):
        env = kwargs["env"]
        observed.update(env)
        monkeypatch.setenv(
            "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT",
            env["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"],
        )
        first = prompt_env.generate_prompt_for_env()
        (tmp_path / "item.md").write_text("ITEM-CONTEXT-EDITED", encoding="utf-8")
        second = prompt_env.generate_prompt_for_env()
        observed["first"] = first
        observed["second"] = second
        return mock.Mock(returncode=0)

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    assert observed["TOPSAILAI_CONTEXT_USER_MESSAGE"] == ""
    assert "# Environment" in observed["first"]
    assert "BASE-CONTEXT" in observed["first"]
    assert "ITEM-CONTEXT" in observed["first"]
    assert "ITEM-CONTEXT-EDITED" in observed["second"]
    assert observed["first"] != observed["second"]


def test_dynamic_command_preserves_item_and_base_selection(monkeypatch, tmp_path):
    """The dynamic command preserves the normal launch selection and carries no cache."""
    _write_settings(tmp_path, "fake-driver", mode="dynamic")
    observed = {}

    def capture_run(command, **kwargs):
        observed.update(kwargs["env"])
        return mock.Mock(returncode=0)

    _run_launcher(
        monkeypatch,
        tmp_path,
        extra_args=["--no-base-context"],
    )
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    command = shlex.split(observed["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"])
    assert command[command.index("--project-workspace") + 1] == str(tmp_path)
    assert command[command.index("--item") + 1] == "default"
    assert "--no-base-context" in command
    assert "--context-cache" not in command
    monkeypatch.setenv(
        "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT",
        observed["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"],
    )
    output = prompt_env.get_prompt_by_env_script()
    assert "BASE-CONTEXT" not in output
    assert "ITEM-CONTEXT" in output


def test_dynamic_empty_context_disables_the_script(monkeypatch, tmp_path):
    """An empty dynamic context does not replace an existing prompt with a failing command."""
    settings_dir = tmp_path / ".topsailai"
    settings_dir.mkdir()
    settings_dir.joinpath("settings.yaml").write_text(
        "\n".join([
            "ai_agent_driver: 'fake-driver'",
            'workspace: "."',
            "context_delivery:",
            "  mode: dynamic",
            "context:",
            "  _: []",
            "  default: []",
            "environment:",
            "  _: {}",
            "  default: {}",
        ]) + "\n",
        encoding="utf-8",
    )
    observed = {}

    def capture_run(command, **kwargs):
        observed.update(kwargs["env"])
        return mock.Mock(returncode=0)

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher, "_scan_workspace_files", lambda *args, **kwargs: "")
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    assert observed["TOPSAILAI_CONTEXT_USER_MESSAGE"] == ""
    assert observed["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"] == ""


def test_empty_script_defaults_to_the_launcher_command(monkeypatch, tmp_path):
    """An empty script keeps the default launcher command and its arguments."""
    _write_settings(tmp_path, "fake-driver", mode="dynamic", script="")
    observed = {}

    def capture_run(command, **kwargs):
        observed.update(kwargs["env"])
        return mock.Mock(returncode=0)

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    command = shlex.split(observed["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"])
    assert command[0] == "topsailai_launch_agent"
    assert "--print-context" in command
    assert command[command.index("--item") + 1] == "default"


def test_custom_script_is_used_verbatim_without_launcher_arguments(
    monkeypatch, tmp_path
):
    """A custom script owns its arguments and reads the workspace from the env."""
    _write_settings(
        tmp_path, "fake-driver", mode="dynamic", script="echo CUSTOM-CONTEXT"
    )
    observed = {}

    def capture_run(command, **kwargs):
        observed.update(kwargs["env"])
        return mock.Mock(returncode=0)

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    assert observed["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"] == "echo CUSTOM-CONTEXT"
    assert observed["TOPSAILAI_CONTEXT_ITEM"] == "default"
    keys = observed["TOPSAILAI_CMD_ENV_KEYS"].split(";")
    assert "TOPSAILAI_PROJECT_WORKSPACE" in keys
    assert "TOPSAILAI_CONTEXT_ITEM" in keys


def test_empty_dynamic_context_warns_before_launch(monkeypatch, tmp_path, capsys):
    """An empty dynamic context emits a warning before the agent starts."""
    settings_dir = tmp_path / ".topsailai"
    settings_dir.mkdir()
    settings_dir.joinpath("settings.yaml").write_text(
        "\n".join([
            "ai_agent_driver: 'fake-driver'",
            'workspace: "."',
            "context_delivery:",
            "  mode: dynamic",
            "context:",
            "  _: []",
            "  default: []",
            "environment:",
            "  _: {}",
            "  default: {}",
        ]) + "\n",
        encoding="utf-8",
    )

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher, "_scan_workspace_files", lambda *args, **kwargs: "")
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: mock.Mock(returncode=0))

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    assert "[TopsailAI-Launcher] Warning:" in capsys.readouterr().err


def test_probe_warns_when_the_command_prints_nothing(capsys):
    """A command that exits zero without output is reported as empty content."""
    assert launcher._probe_dynamic_context_command("true", ".", {}) is False
    assert "produced no content" in capsys.readouterr().err
