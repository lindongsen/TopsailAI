"""Dynamic context delivery for a plan-tasks subagent created in-process.

The plan-tasks entry point enables ``subagent_tool`` and the subagent is built
by ``get_agent_chat`` inside the same process (a thread), so it inherits the
manager's ``TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`` and re-assembles the context
on every refresh. This test proves the subagent's Environment system message
carries the re-assembled context and reflects a source document edited after
the launch.

Author: DawsonLin
"""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


SRC_ROOT = Path(__file__).resolve().parents[3]
CLI_ROOT = SRC_ROOT / "topsailai" / "cli"
LAUNCHER_PATH = CLI_ROOT / "topsailai_launch_agent.py"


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


def _fake_agent_chat(system_prompt: str, **kwargs):
    """Build a subagent whose messages come from a real PromptBase."""
    from topsailai.ai_base.prompt_base import PromptBase

    prompt = PromptBase(system_prompt=system_prompt)
    agent = MagicMock()
    agent.messages = prompt.messages
    agent._run.return_value = "subagent answer"
    return agent


def test_subagent_in_process_reassembles_dynamic_context(monkeypatch, tmp_path):
    """A plan-tasks subagent shares the process and re-assembles the context."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _write_workspace(workspace)

    monkeypatch.setenv("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", _dynamic_command(workspace))
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join([str(SRC_ROOT), str(CLI_ROOT)]),
    )
    monkeypatch.setenv("TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS", "0")

    from topsailai.tools import subagent_tool

    created = []
    pids = []

    def fake_get_agent_chat(system_prompt: str, **kwargs):
        agent = _fake_agent_chat(system_prompt, **kwargs)
        created.append(agent)
        pids.append(os.getpid())
        return agent

    with patch(
        "topsailai.workspace.agent_shell.get_agent_chat",
        side_effect=fake_get_agent_chat,
    ):
        first = subagent_tool.call_assistant("work")

        assert first == "subagent answer"
        assert pids == [os.getpid()], "the subagent must share the process"
        assert len(created) == 1
        first_env = created[0].messages[1]["content"]
        assert "BASE-CONTEXT" in first_env
        assert "ITEM-CONTEXT" in first_env

        (workspace / "item.md").write_text("ITEM-CONTEXT-EDITED", encoding="utf-8")

        second = subagent_tool.call_assistant("work")

        assert second == "subagent answer"
        assert len(created) == 2
        second_env = created[1].messages[1]["content"]
        assert "ITEM-CONTEXT-EDITED" in second_env
        assert second_env != first_env
