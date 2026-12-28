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


def _write_settings(workspace, driver, mode=None, item="default"):
    """Write settings with distinct base and selected-item context markers."""
    (workspace / "base.md").write_text("BASE-CONTEXT", encoding="utf-8")
    (workspace / "item.md").write_text("ITEM-CONTEXT", encoding="utf-8")
    lines = [
        f"ai_agent_driver: {str(driver)!r}",
        'workspace: "."',
    ]
    if mode is not None:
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


def test_dynamic_delivery_uses_cached_context_in_environment_prompt(
    monkeypatch, tmp_path
):
    """Dynamic delivery emits one cached command whose output enters the Environment prompt."""
    _write_settings(tmp_path, "fake-driver", mode="dynamic")
    observed = {}
    context_reads = 0
    original_read = launcher._read_context_blocks

    def count_context_reads(sources, workspace):
        nonlocal context_reads
        context_reads += 1
        return original_read(sources, workspace)

    def capture_run(command, **kwargs):
        env = kwargs["env"]
        observed.update(env)
        monkeypatch.setenv(
            "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT",
            env["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"],
        )
        first = prompt_env.generate_prompt_for_env()
        second = prompt_env.generate_prompt_for_env()
        observed["first"] = first
        observed["second"] = second
        return mock.Mock(returncode=0)

    _run_launcher(monkeypatch, tmp_path)
    monkeypatch.setattr(launcher, "_read_context_blocks", count_context_reads)
    monkeypatch.setattr(launcher.subprocess, "run", capture_run)

    with pytest.raises(SystemExit) as error:
        launcher.main()

    assert error.value.code == 0
    assert observed["TOPSAILAI_CONTEXT_USER_MESSAGE"] == ""
    assert "# Environment" in observed["first"]
    assert "BASE-CONTEXT" in observed["first"]
    assert "ITEM-CONTEXT" in observed["first"]
    assert observed["first"] == observed["second"]
    assert context_reads == 1


def test_dynamic_command_preserves_item_and_base_selection(monkeypatch, tmp_path):
    """The cached content and command preserve the normal launch selection."""
    _write_settings(tmp_path, "fake-driver", mode="dynamic")
    observed = {}

    def capture_run(command, **kwargs):
        observed.update(kwargs["env"])
        dynamic_command = shlex.split(
            kwargs["env"]["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"]
        )
        cache_path = dynamic_command[dynamic_command.index("--context-cache") + 1]
        observed["context"] = Path(cache_path).read_text(encoding="utf-8")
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
    assert "--context-cache" in command
    assert "BASE-CONTEXT" not in observed["context"]
    assert "ITEM-CONTEXT" in observed["context"]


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
