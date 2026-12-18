"""Verify live per-agent LLM request statistics in workspace listings.

Author: DawsonLin
"""

import os
import socket
from unittest.mock import Mock

from cli_topsailai import formatting, workspace_llm_stats
from cli_topsailai.runtime_control import ControlDeliveryError


def row(session_id="sample", pid=123, *, is_task=False, session_pid=None):
    """Build one process-owned workspace row."""
    item = {
        "session_id": session_id,
        "pid": pid,
        "is_task": is_task,
        "filename": (
            f"{session_id}.{pid}.member.task.stdout" if is_task
            else f"{session_id}.{pid}.session.stdout"
        ),
    }
    if session_pid is not None:
        item["session_pid"] = session_pid
    return item


def make_socket(task_dir, session_id, pid):
    """Create a real Unix Socket pathname for endpoint validation."""
    path = os.path.join(task_dir, f"{session_id}.{pid}.session.sock")
    endpoint = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    endpoint.bind(path)
    endpoint.close()
    return path


def available_bundle(rpm=7, p95=1.25):
    """Build the complete non-duplicated control response."""
    return Mock(response={"status": "ok", "result": {
        "token_stat": {"state": "available", "total_usage_tokens": 1200},
        "tool_stat": {"state": "available", "total_calls": 8},
        "llm_request_stat": {
            "state": "available", "total_requests": 12,
            "requests_per_minute": rpm, "request_duration_p95_sec": p95,
        },
        "turn_stat": {"state": "available", "total_count": 0},
    }})


def test_member_agent_uses_its_own_control_channel(tmp_path):
    """A task row publishes its own live statistics, never its parent's."""
    make_socket(str(tmp_path), "sample", 901)
    make_socket(str(tmp_path), "sample", 900)
    calls = []

    def send(socket_path, action, payload, *, timeout):
        calls.append((socket_path, action, payload, timeout))
        return available_bundle()

    item = row(pid=901, is_task=True, session_pid=900)
    collected = workspace_llm_stats.collect_workspace_llm_request_stats(
        [item], str(tmp_path), sender=send,
    )

    assert calls == [(os.path.join(str(tmp_path), "sample.901.session.sock"),
                      "get_agent_stats", {}, 2.0)]
    assert collected[item["filename"]] == {
        "state": "available", "total_requests": 12,
        "requests_per_minute": 7, "request_duration_p95_sec": 1.25,
        "pid": 901, "is_task": True,
    }
    complete = workspace_llm_stats.collect_workspace_agent_stats(
        [item], str(tmp_path), sender=send,
    )[item["filename"]]
    assert set(complete) == set(workspace_llm_stats.STAT_KEYS)
    assert "agent_stats" not in complete
    assert complete["llm_request_stat"] == collected[item["filename"]]


def test_missing_member_channel_is_explicitly_unavailable(tmp_path):
    """A worker never borrows its parent's tracker when its endpoint is absent."""
    make_socket(str(tmp_path), "sample", 900)
    sender = Mock(side_effect=AssertionError("must not contact parent"))
    item = row(pid=901, is_task=True, session_pid=900)

    record = workspace_llm_stats.collect_workspace_llm_request_stats(
        [item], str(tmp_path), sender=sender,
    )[item["filename"]]

    assert record == {
        "state": "unavailable", "reason": "endpoint_missing",
        "pid": 901, "is_task": True,
    }
    sender.assert_not_called()


def test_transport_and_invalid_payload_fail_per_row(tmp_path):
    """One broken endpoint must not fail or corrupt the complete listing."""
    make_socket(str(tmp_path), "bad", 1)
    make_socket(str(tmp_path), "invalid", 2)

    def send(socket_path, action, payload, *, timeout):
        if "bad.1" in socket_path:
            raise ControlDeliveryError("timed out", "timeout", 5)
        return Mock(response={"status": "ok", "result": {"rpm": 5}})

    collected = workspace_llm_stats.collect_workspace_llm_request_stats(
        [row("bad", 1), row("invalid", 2)], str(tmp_path), sender=send,
    )

    assert collected["bad.1.session.stdout"]["state"] == "timeout"
    assert collected["bad.1.session.stdout"]["reason"] == "timeout"
    assert collected["invalid.2.session.stdout"]["reason"] == "invalid_payload"


def test_llm_table_cell_shows_rpm_and_whole_second_p95():
    """The compact table rounds request p95 to whole seconds."""
    snapshot = {
        "state": "available", "requests_per_minute": 9,
        "request_duration_p95_sec": 2.75,
    }
    assert formatting._llm_stat_display(snapshot) == "9/m 3s"
    snapshot["request_duration_p95_sec"] = None
    assert formatting._llm_stat_display(snapshot) == "9/m -"
    assert formatting._llm_stat_display({"state": "unavailable"}) == "-"
    assert formatting._llm_stat_display(None) == "-"


def test_same_process_is_queried_once_and_reused_for_two_rows(tmp_path):
    """A subagent row sharing its manager process adds no duplicate request."""
    make_socket(str(tmp_path), "sample", 900)
    sender = Mock(return_value=available_bundle())
    rows = [
        row(pid=900),
        row(pid=900, is_task=True, session_pid=900),
    ]
    rows[1]["filename"] = "sample.900.member.task.stdout"

    collected = workspace_llm_stats.collect_workspace_llm_request_stats(
        rows, str(tmp_path), sender=sender,
    )

    assert sender.call_count == 1
    assert set(collected) == {
        "sample.900.session.stdout", "sample.900.member.task.stdout",
    }
    assert collected[rows[0]["filename"]] == collected[rows[1]["filename"]]


def test_json_item_carries_the_live_snapshot_for_a_task_row():
    """The machine-readable row exposes the member's own LLM statistics."""
    from cli_topsailai.core import _workspace_json_item

    snapshot = {
        "state": "available", "requests_per_minute": 4,
        "request_duration_p95_sec": 3.5, "pid": 901, "is_task": True,
    }
    token = {"state": "available", "total_usage_tokens": 1200}
    tool = {"state": "available", "total_calls": 8}
    turn = {"state": "available", "total_count": 0}
    item = _workspace_json_item(
        {"filename": "sample.901.member.task.stdout", "session_id": "sample",
         "pid": 901, "is_task": True},
        1, llm_request_stat=snapshot, token_stat=token,
        tool_stat=tool, turn_stat=turn,
    )
    assert item["llm_request_stat"] == snapshot
    assert item["token_stat"] == token
    assert item["tool_stat"] == tool
    assert item["turn_stat"] == turn
    assert "agent_stats" not in item
