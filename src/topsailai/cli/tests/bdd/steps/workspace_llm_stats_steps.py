"""Step definitions for workspace LLM statistics behavior.

Author: DawsonLin
"""

import json
import re
from pathlib import Path

import pytest
from pytest_bdd import given, then, when

from cli_topsailai import core, formatting, paths, workspace_llm_stats


@pytest.fixture
def workspace_llm_context(tmp_path, monkeypatch):
    """Provide one isolated task row and a deterministic live snapshot."""
    home = tmp_path / "home"
    task_dir = home / "workspace" / "task"
    task_dir.mkdir(parents=True)
    stdout = task_dir / "sample.901.member.task.stdout"
    stdout.touch()
    monkeypatch.setattr(paths, "get_topsailai_home", lambda: str(home))
    monkeypatch.setattr(core, "_driver_authority", lambda _environment: None)
    snapshot = {
        "state": "available", "total_requests": 12,
        "requests_per_minute": 7, "request_duration_p95_sec": 1.25,
        "request_failures_5m": 2, "content_mistakes": 5,
        "content_mistakes_5m": 4, "pid": 901, "is_task": True,
    }
    bundle = {
        "token_stat": {"state": "available", "total_usage_tokens": 1200,
                       "pid": 901, "is_task": True},
        "tool_stat": {"state": "available", "total_calls": 8,
                      "tool_call_failures_5m": 3,
                      "pid": 901, "is_task": True},
        "llm_request_stat": snapshot,
        "turn_stat": {"state": "available", "total_count": 0,
                      "pid": 901, "is_task": True},
    }
    monkeypatch.setattr(
        workspace_llm_stats, "collect_workspace_agent_stats",
        lambda rows, directory: {rows[0]["filename"]: bundle},
    )
    return {"home": home, "snapshot": snapshot, "bundle": bundle}


@given("a workspace member agent with live LLM request statistics")
def member_agent(workspace_llm_context):
    """Retain the isolated member fixture for later steps."""
    assert workspace_llm_context["snapshot"]["is_task"] is True


@when("I render the workspace list as JSON with LLM statistics")
def render_json(workspace_llm_context, capsys):
    """Render the real workspace JSON producer."""
    core._print_workspace_json()
    workspace_llm_context["json"] = json.loads(capsys.readouterr().out)


@then("the member JSON row contains its complete nonduplicated live statistics")
def member_json(workspace_llm_context):
    """Require four top-level member-owned blocks and no duplicate container."""
    item = workspace_llm_context["json"]["items"][0]
    assert item["is_task"] is True
    assert item["last_stats"] is None
    for key, expected in workspace_llm_context["bundle"].items():
        assert item[key] == expected
    assert "agent_stats" not in item
    assert list(item).count("llm_request_stat") == 1


@when("I render the workspace list table with the same LLM statistics")
def render_table(workspace_llm_context, capsys):
    """Render the real table formatter with the same snapshot mapping."""
    row = {
        "filename": "sample.901.member.task.stdout", "session_id": "sample",
        "pid": 901, "is_task": True, "ctime": 1,
    }
    formatting.enrich_workspace_rows([row], str(workspace_llm_context["home"]))
    formatting.print_table(
        [row], agent_stats_by_filename={
            row["filename"]: workspace_llm_context["bundle"]
        })
    workspace_llm_context["table"] = re.sub(
        r"\x1b\[[0-9;]*[a-zA-Z]", "", capsys.readouterr().out)


@then("the LLM column shows requests per minute and request p95")
def table_values(workspace_llm_context):
    """Require RPM and whole-second p95 in the compact LLM column."""
    lines = workspace_llm_context["table"].splitlines()
    header = [cell.strip() for cell in lines[0].split("|")]
    row = [cell.strip() for cell in lines[2].split("|")]
    index = header.index("LLM")
    assert row[index] == "7/m 1s ERR/5m:2,3,4"
