"""Tests for the append-only terminal session summary.

Author: DawsonLin
"""

import json
from types import SimpleNamespace
from unittest.mock import Mock

from topsailai.workspace.agent import agent_shell_base
from topsailai.workspace.session_summary_writer import (
    _summary_endpoint,
    append_session_summary,
    build_session_summary,
)


def _record(session_id, wall_seconds):
    """Build one complete terminal summary fixture."""
    return {
        "session_id": session_id,
        "endpoint": "https://example.test/v1",
        "project_workspace": "/project",
        "model_name": "model-a",
        "started_at": "2026-12-28T00:00:00",
        "ended_at": "2026-12-28T00:00:07",
        "wall_seconds": wall_seconds,
        "active_seconds": 3.0,
        "waiting_seconds": 4.0,
        "turn_count": 2,
        "llm_requests": 5,
        "tokens": 89,
    }


def test_terminal_summary_appends_one_line_without_rewriting_earlier_lines(tmp_path):
    """Preserve the first record byte-for-byte while appending the next record."""
    first = _record("session-1", 7.0)
    second = _record("session-2", 9.0)

    path = append_session_summary(first, directory=tmp_path)
    first_bytes = path.read_bytes()
    append_session_summary(second, directory=tmp_path)

    lines = path.read_bytes().splitlines(keepends=True)
    assert lines[0] == first_bytes
    assert [json.loads(line) for line in lines] == [first, second]


def test_terminal_summary_record_contains_required_session_totals():
    """Collect identity, timing, request and token totals at terminal state."""
    runtime = {
        "started_at": "2026-12-28T00:00:00",
        "ended_at": "2026-12-28T00:00:07",
        "wall_seconds": 7.0,
        "active_seconds": 3.0,
        "waiting_seconds": 4.0,
        "turn_count": 2,
    }
    session_data = SimpleNamespace(
        project_workspace="/project",
        llm_request_count=5,
        total_tokens=55,
        total_completion_tokens=34,
    )
    context = SimpleNamespace(session_id="session-1", session_data=session_data)
    model = SimpleNamespace(
        model_name="model-a",
        model_config={"api_base": "https://example.test/v1?key=value#fragment"},
    )

    record = build_session_summary(
        context, SimpleNamespace(llm_model=model), runtime,
    )

    assert record == _record("session-1", 7.0)


def test_terminal_summary_endpoint_fails_closed_for_non_url_values():
    """Never preserve an unstructured endpoint that could contain a secret."""
    assert _summary_endpoint("opaque-secret-value") == ""
    assert _summary_endpoint("https://example.test:bad/v1") == ""


def test_terminal_lifecycle_appends_summary_only_once(monkeypatch):
    """Prevent duplicate rows when terminal handling is invoked more than once."""
    runtime_snapshot = _record("session-1", 7.0)
    runtime_snapshot["state"] = "completed"
    context = SimpleNamespace(
        session_id="session-1",
        session_data=SimpleNamespace(
            project_workspace="/project",
            llm_request_count=5,
            total_tokens=55,
            total_completion_tokens=34,
        ),
        session_runtime=SimpleNamespace(finish=lambda state: runtime_snapshot),
    )
    model = SimpleNamespace(
        model_name="model-a",
        model_config={"api_base": "https://example.test/v1"},
    )
    append = Mock()
    monkeypatch.setattr(agent_shell_base, "append_session_summary", append)
    monkeypatch.setattr(agent_shell_base, "update_session_meta_status", lambda *a, **k: None)

    for _ in range(2):
        agent_shell_base._update_terminal_meta(
            context, "completed", SimpleNamespace(llm_model=model),
        )

    append.assert_called_once()
