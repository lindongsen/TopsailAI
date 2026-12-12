"""Unit tests for the agent-info CLI.

Author: DawsonLin

The tests pin the contracts that make the command safe and useful:

* the agent is built through ``get_ai_agent`` and never through the chat factory,
  so no session, lock, prompt or history write can happen;
* the report carries the model, prompt, tool and skill data a live agent sees;
* ``--json`` is the only thing on stdout and is parseable;
* no secret value is ever published;
* the agent is always closed.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

CLI_ROOT = Path(__file__).resolve().parents[3]
if str(CLI_ROOT) not in sys.path:
    sys.path.insert(0, str(CLI_ROOT))

from cli_topsailai import agent_info  # noqa: E402


class _FakeThreshold:
    """Stand-in for the agent's context threshold object."""

    token_max = 500000
    token_ratio = 0.8
    slim_len = 43
    uncached_token_max = 37000


class _FakeModel:
    """Stand-in for the agent's LLM model."""

    def __init__(self, api_key="sk-secret-value-1234567890"):
        self.model_name = "test-model"
        self.provider = "openai"
        self.model_config = {"api_key": api_key, "api_base": "http://127.0.0.1:7000"}
        self.models = [{"api_key": "route-secret", "api_base": "http://b", "_model": object()}]
        self.max_tokens = 30000
        self.temperature = 0.3
        self.top_p = 0.97
        self.frequency_penalty = 0.0

    def get_api_base(self, default=None):
        """Return the configured API base."""
        return self.model_config.get("api_base") or default

    def get_api_key(self, default=""):
        """Return the configured API key."""
        return self.model_config.get("api_key") or default


class _FakeAgent:
    """Stand-in for the agent object returned by ``get_ai_agent``."""

    def __init__(self):
        self.agent_name = "TopsailAI"
        self.agent_type = "AgentReAct"
        self.agent_role = "worker"
        self.threshold_ctx_history = _FakeThreshold()
        self.llm_model = _FakeModel()
        self.system_prompt = "system prompt text"
        self.tool_prompt_raw = ""
        self.tool_prompt = "tool prompt with Skill Registry inside"
        self.messages = [
            {"role": "system", "content": "system prompt text"},
            {"role": "system", "content": "env prompt"},
            {"role": "system", "content": "tool prompt with Skill Registry inside"},
        ]
        self.available_tools = {"tool_a": object(), "tool_b": object()}
        self.hooks_ctx_history = [MagicMock()]
        self.hooks_after_init_prompt = []
        self.hooks_pre_chat = []
        self.closed = False

    def close(self):
        """Record that the agent was closed."""
        self.closed = True


class _FakeSkill:
    """Stand-in for one cached ``SkillInfo``."""

    def __init__(self, name, folder, description="desc"):
        self.name = name
        self.folder = folder
        self.description = description


@pytest.fixture()
def fake_agent():
    """Patch agent construction and the skill cache, and yield the fake agent."""
    agent = _FakeAgent()
    skills = [_FakeSkill("beta", "/skills/beta"), _FakeSkill("alpha", "/skills/alpha")]
    with patch(
        "topsailai.workspace.agent_shell.get_ai_agent", return_value=agent
    ) as builder, patch(
        "topsailai.skill_hub.skill_tool.get_skills_from_cache", return_value=skills
    ):
        yield agent, builder


def test_build_report_uses_get_ai_agent_and_never_the_chat_factory(fake_agent):
    """The report must be built from the agent factory, not the chat factory."""
    agent, builder = fake_agent
    with patch(
        "topsailai.workspace.agent_shell.get_agent_chat",
        side_effect=AssertionError("chat factory must not be used"),
    ):
        report = agent_info.build_report()

    assert builder.call_count == 1
    assert report["session_id"] == ""
    assert agent.closed is True


def test_build_report_passes_no_session_identity_to_the_agent(fake_agent):
    """The agent must be built with identity kwargs only, never a session id.

    This asserts the call the module actually makes. Patching a session helper the
    module never imports would pass even if a session were created, so the
    contract is pinned at the call site instead.
    """
    _, builder = fake_agent
    agent_info.build_report(agent_type="AgentReAct", agent_role="worker")

    assert builder.call_count == 1
    kwargs = builder.call_args.kwargs
    assert set(kwargs) == {"agent_type", "agent_role", "agent_name"}
    assert not any("session" in name for name in kwargs)


def test_report_carries_model_prompt_tools_and_skills(fake_agent):
    """Every reported section must carry the data a live agent sees."""
    report = agent_info.build_report()

    assert report["agent"]["agent_name"] == "TopsailAI"
    assert report["agent"]["threshold"]["token_max"] == 500000

    assert report["model"]["model_name"] == "test-model"
    assert report["model"]["provider"] == "openai"
    assert report["model"]["api_base"] == "http://127.0.0.1:7000"
    assert report["model"]["models_count"] == 1

    assert report["prompt"]["message_count"] == 3
    assert report["prompt"]["total_chars"] > 0
    assert report["prompt"]["skill_registry_in_tool_prompt"] is True
    assert [m["index"] for m in report["prompt"]["messages"]] == [0, 1, 2]

    assert report["tools"]["count"] == 2
    assert report["tools"]["names"] == ["tool_a", "tool_b"]

    assert report["skills"]["count"] == 2
    assert [item["name"] for item in report["skills"]["items"]] == ["alpha", "beta"]


def test_report_never_publishes_a_secret_value(fake_agent):
    """The API key must be reported as presence only, never as a value."""
    report = agent_info.build_report()
    document = json.dumps(report)

    assert "sk-secret-value-1234567890" not in document
    assert "route-secret" not in document
    assert report["model"]["api_key_configured"] is True
    assert report["model"]["failover_routes"] == [
        {"api_key": "<redacted>", "api_base": "http://b"}
    ]


def test_prompt_content_is_omitted_unless_requested(fake_agent):
    """Full prompt text must be opt-in, because the tool prompt is very large."""
    without = agent_info.build_report()
    with_content = agent_info.build_report(include_prompt_content=True)

    assert all("content" not in message for message in without["prompt"]["messages"])
    assert with_content["prompt"]["messages"][0]["content"] == "system prompt text"


def test_agent_is_closed_even_when_collection_fails(fake_agent):
    """A rendering failure must not leak the agent's leases or visualizer thread."""
    agent, _ = fake_agent
    with patch.object(
        agent_info, "_collect_tools_section", side_effect=RuntimeError("boom")
    ):
        with pytest.raises(RuntimeError):
            agent_info.build_report()

    assert agent.closed is True


def test_json_output_is_a_single_parseable_document(fake_agent, capsys):
    """``--json`` must put one parseable document on stdout and nothing else."""
    exit_code = agent_info.main(["--json"])
    captured = capsys.readouterr()

    assert exit_code == agent_info.EXIT_OK
    document = json.loads(captured.out)
    assert set(document) == {
        "generated_at",
        "pid",
        "session_id",
        "workspace",
        "agent",
        "model",
        "prompt",
        "tools",
        "skills",
        "hooks",
        "startup_output",
    }


def test_json_mode_closes_the_skill_print_gate(fake_agent):
    """The skill-load banner must be suppressed so it cannot corrupt JSON."""
    previous = os.environ.pop(agent_info._SKILL_PRINT_ENV, None)
    try:
        agent_info.main(["--json"])
        assert os.environ[agent_info._SKILL_PRINT_ENV] == "0"
    finally:
        if previous is None:
            os.environ.pop(agent_info._SKILL_PRINT_ENV, None)
        else:
            os.environ[agent_info._SKILL_PRINT_ENV] = previous


def test_section_selection_narrows_the_report(fake_agent, capsys):
    """``--section`` must report only the requested section."""
    exit_code = agent_info.main(["--json", "--section", "model"])
    document = json.loads(capsys.readouterr().out)

    assert exit_code == agent_info.EXIT_OK
    assert "model" in document
    assert "tools" not in document
    assert "skills" not in document


def test_text_output_contains_the_key_numbers(fake_agent, capsys):
    """The text report must show the numbers an operator diagnoses from."""
    exit_code = agent_info.main([])
    output = capsys.readouterr().out

    assert exit_code == agent_info.EXIT_OK
    assert "model_name: test-model" in output
    assert "api_key_configured: yes" in output
    assert "total_tokens:" in output
    assert "count: 2" in output
    assert "sk-secret-value-1234567890" not in output


def test_build_failure_reports_a_clear_message(capsys):
    """A construction failure must exit non-zero with guidance, not a traceback."""
    with patch(
        "topsailai.workspace.agent_shell.get_ai_agent",
        side_effect=RuntimeError("no api key"),
    ):
        exit_code = agent_info.main([])
    captured = capsys.readouterr()

    assert exit_code == agent_info.EXIT_FAILURE
    assert "failed to build the agent" in captured.err
    assert "TOPSAILAI_MODEL_SETTINGS" in captured.err
    assert "Traceback" not in captured.err


def test_invocation_directory_is_captured_before_the_import():
    """The invocation directory must be a module-level constant, not a live cwd."""
    assert isinstance(agent_info._INVOCATION_PWD, str)
    assert os.path.isabs(agent_info._INVOCATION_PWD)


def test_secret_key_detection_covers_common_names():
    """Secret-bearing key names must be recognised, ordinary names must not."""
    for name in ("api_key", "token", "client_secret", "password", "credential"):
        assert agent_info._is_secret_key(name) is True
    for name in ("api_base", "model", "temperature"):
        assert agent_info._is_secret_key(name) is False
