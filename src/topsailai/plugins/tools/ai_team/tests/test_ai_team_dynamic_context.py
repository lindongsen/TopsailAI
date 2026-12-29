"""Dynamic context delivery for an ai-team member launched as its own process.

The manager runs with ``TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`` pointing at the
launcher's context-only assembly command. A member is a separate process, so
the test proves the member inherits that command and that its Environment
system message carries the re-assembled context, including a source document
edited after the launch.

Author: DawsonLin
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).parents[1]
MODULE_PATH = PROJECT_ROOT / "plugin_ai_team" / "ai_team_tool.py"
SRC_ROOT = Path(__file__).resolve().parents[5]
CLI_ROOT = SRC_ROOT / "topsailai" / "cli"
LAUNCHER_PATH = CLI_ROOT / "topsailai_launch_agent.py"
SPEC = importlib.util.spec_from_file_location(
    "ai_team_tool_dynamic_context", MODULE_PATH
)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def _write_workspace(workspace: Path) -> None:
    """Write a workspace whose launcher context has base and item sources."""
    (workspace / "base.md").write_text("BASE-CONTEXT", encoding="utf-8")
    (workspace / "item.md").write_text("ITEM-CONTEXT", encoding="utf-8")
    settings_dir = workspace / ".topsailai"
    settings_dir.mkdir(exist_ok=True)
    (settings_dir / "settings.yaml").write_text(
        "\n".join(
            [
                'ai_agent_driver: "fake-driver"',
                'workspace: "."',
                "context:",
                "  _:",
                '    - "base.md"',
                "  default:",
                '    - "item.md"',
                "environment:",
                "  _: {}",
                "  default: {}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def _dynamic_command(workspace: Path) -> str:
    """Build the launcher's context-only command for one workspace."""
    return " ".join(
        [
            sys.executable,
            str(LAUNCHER_PATH),
            "--print-context",
            "--project-workspace",
            str(workspace),
            "--item",
            "default",
        ]
    )


def _write_member(tmp_path: Path) -> Path:
    """Create a member whose agent dumps its Environment system message."""
    member_file = tmp_path / "worker.member"
    member_file.write_text("worker", encoding="utf-8")
    dumper = tmp_path / "dump_env_message.py"
    dumper.write_text(
        "import os\n"
        "from topsailai.ai_base.prompt_base import PromptBase\n"
        "prompt = PromptBase(system_prompt='member')\n"
        "with open(os.environ['TOPSAILAI_SAVE_RESULT_TO_FILE'], 'w', encoding='utf-8') as fd:\n"
        "    fd.write(prompt.messages[1]['content'])\n",
        encoding="utf-8",
    )
    agent_file = tmp_path / "worker.agent"
    agent_file.write_text(
        "#!/bin/bash\n"
        f'exec "{sys.executable}" "{dumper}"\n',
        encoding="utf-8",
    )
    agent_file.chmod(0o700)
    return member_file


def test_member_process_inherits_dynamic_command_and_reassembles(
    monkeypatch, tmp_path
):
    """A member launched as its own process carries the re-assembled context."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _write_workspace(workspace)
    member_file = _write_member(tmp_path)

    monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", _dynamic_command(workspace))
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join([str(SRC_ROOT), str(CLI_ROOT)]),
    )
    monkeypatch.setattr(MODULE, "get_member_prompt", lambda member_name: "")
    monkeypatch.setenv("TOPSAILAI_TEAM_PROMPT_CONTENT", "")

    first = MODULE._execute_agent(str(member_file), "work")

    assert first.status == "succeeded", first.error
    assert "BASE-CONTEXT" in first.result
    assert "ITEM-CONTEXT" in first.result

    (workspace / "item.md").write_text("ITEM-CONTEXT-EDITED", encoding="utf-8")

    second = MODULE._execute_agent(str(member_file), "work")

    assert second.status == "succeeded", second.error
    assert "ITEM-CONTEXT-EDITED" in second.result
    assert second.result != first.result


def test_member_environment_keeps_the_dynamic_command(monkeypatch, tmp_path):
    """The member environment carries the manager's dynamic command unchanged."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _write_workspace(workspace)
    command = _dynamic_command(workspace)
    monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", command)

    environment = MODULE._build_agent_environment(
        "worker", "/p", "/tmp/topsailai.123", "/tmp/r"
    )

    assert environment["TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT"] == command
