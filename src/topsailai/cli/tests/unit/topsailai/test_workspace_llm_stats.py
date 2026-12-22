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
        "tool_stat": {"state": "available", "total_calls": 8,
                      "tool_call_failures_5m": 0},
        "llm_request_stat": {
            "state": "available", "total_requests": 12,
            "requests_per_minute": rpm, "request_duration_p95_sec": p95,
            "request_failures_5m": 0, "content_mistakes": 0,
            "content_mistakes_5m": 0,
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
        "request_failures_5m": 0, "content_mistakes": 0,
        "content_mistakes_5m": 0, "pid": 901, "is_task": True,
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


def test_llm_table_cell_shows_rpm_p95_and_recent_failures():
    """The plain formatter preserves p95 and appends all failure positions."""
    bundle = {
        "llm_request_stat": {
            "state": "available", "requests_per_minute": 9,
            "request_duration_p95_sec": 2.75,
            "request_failures_5m": 0, "content_mistakes_5m": 0,
        },
        "tool_stat": {
            "state": "available", "tool_call_failures_5m": 0,
        },
    }
    assert formatting._llm_stat_display(bundle) == "9/m 3s"
    bundle["tool_stat"]["tool_call_failures_5m"] = 3
    assert formatting._llm_stat_display(bundle) == "9/m 3s ERR/5m:0,3,0"
    bundle["llm_request_stat"].update({
        "request_failures_5m": 2, "content_mistakes_5m": 4,
    })
    assert formatting._llm_stat_display(bundle) == "9/m 3s ERR/5m:2,3,4"
    assert "\x1b" not in formatting._llm_stat_display(bundle)
    bundle["llm_request_stat"]["request_duration_p95_sec"] = None
    assert formatting._llm_stat_display(bundle) == "9/m - ERR/5m:2,3,4"
    assert formatting._llm_stat_display({
        "llm_request_stat": {"state": "unavailable"}
    }) == "-"
    assert formatting._llm_stat_display(None) == "-"


def test_table_colors_only_complete_failure_segment(capsys):
    """The failure segment is red and the row color resumes before padding."""
    item = row()
    item["ctime"] = 1
    item["workspace_status"] = "running"
    bundle = available_bundle().response["result"]
    bundle["llm_request_stat"]["request_failures_5m"] = 2
    bundle["llm_request_stat"]["content_mistakes_5m"] = 4
    bundle["tool_stat"]["tool_call_failures_5m"] = 3

    formatting.print_table(
        [item], agent_stats_by_filename={item["filename"]: bundle}
    )

    data_line = next(
        line for line in capsys.readouterr().out.splitlines()
        if "ERR/5m:" in line
    )
    assert f"{formatting.Colors.RED}ERR/5m:2,3,4" in data_line
    assert f"ERR/5m:2,3,4{formatting.Colors.GREEN}" in data_line
    assert "9/m" not in data_line
    assert f"{formatting.Colors.RED}7/m" not in data_line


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


def test_workspace_list_no_color_and_redirected_output_strip_ansi(monkeypatch, capsys):
    """Explicit no-color and redirected tables retain text without ANSI."""
    from argparse import Namespace
    from cli_topsailai import core

    def table(**_kwargs):
        print(f"{formatting.Colors.GREEN}3/m 18s "
              f"{formatting.Colors.RED}ERR/5m:2,3,4"
              f"{formatting.Colors.RESET}")

    monkeypatch.setattr(core, "_print_workspace_table", table)
    for no_color, is_tty in ((True, True), (False, False)):
        monkeypatch.setattr(core.sys.stdout, "isatty", lambda: is_tty)
        code = core._handle_workspace_subcommand(
            Namespace(
                workspace_command="list", format=None, json=False,
                no_color=no_color, session=None,
            )
        )
        output = capsys.readouterr().out
        assert code == 0
        assert output == "3/m 18s ERR/5m:2,3,4\n"
        assert "\x1b" not in output


def test_workspace_list_parser_accepts_no_color():
    """The public workspace list parser exposes the explicit no-color flag."""
    from cli_topsailai import core

    args = core._build_parser().parse_args(["workspace", "list", "--no-color"])

    assert args.no_color is True


def test_llm_summary_line_sums_rate_and_reports_p95_avg_max_min():
    """The summary sums the running rates and reports running p95 avg/max/min.

    The p95 values feed an arithmetic mean so the spread of the individual rows
    stays visible through the max and min beside it. Durations print as whole
    seconds, so the display rounds while the measured value keeps its precision.
    A component no running row measured is omitted instead of zero.
    """
    rows = [
        {"llm_metrics": (3, 18.2), "llm_running": True},
        {"llm_metrics": (10, 37.0), "llm_running": True},
        {"llm_metrics": (None, None), "llm_running": True},
    ]
    assert formatting._llm_summary_line(rows) == (
        "LLM(rpm=13,p95avg=28s,p95max=37s,p95min=18s)"
    )
    assert formatting._llm_summary_line(
        [{"llm_metrics": (None, None), "llm_running": True}]
    ) == ""
    assert formatting._llm_summary_line(
        [{"llm_metrics": (4, None), "llm_running": True}]
    ) == "LLM(rpm=4)"
    assert formatting._llm_summary_line(
        [{"llm_metrics": (None, 0.5), "llm_running": True}]
    ) == "LLM(p95avg=0s,p95max=0s,p95min=0s)"


def test_llm_summary_line_counts_only_running_rows():
    """A row that is not running contributes neither rate nor p95.

    Its last measured value would describe a process that is no longer issuing
    model requests, so a stopped or input-waiting row never enters the summary.
    """
    rows = [
        {"llm_metrics": (3, 18.2), "llm_running": True},
        {"llm_metrics": (10, 37.0), "llm_running": True},
        {"llm_metrics": (50, 90.0), "llm_running": False},
        {"llm_metrics": (7, 1.0), "llm_running": False},
    ]
    assert formatting._llm_summary_line(rows) == (
        "LLM(rpm=13,p95avg=28s,p95max=37s,p95min=18s)"
    )
    assert formatting._llm_summary_line(
        [{"llm_metrics": (9, 9.0), "llm_running": False}]
    ) == ""


def test_workspace_table_prints_llm_summary_below_the_table(capsys):
    """The summary is a dim line after the footer, never part of the header."""
    item = row()
    item["ctime"] = 1
    item["workspace_status"] = "running"
    bundle = available_bundle(rpm=3, p95=18.2).response["result"]
    second = row(session_id="other", pid=456)
    second["ctime"] = 1
    second["workspace_status"] = "running"
    other_bundle = available_bundle(rpm=10, p95=37.0).response["result"]

    formatting.print_table(
        [item, second],
        agent_stats_by_filename={
            item["filename"]: bundle, second["filename"]: other_bundle,
        },
    )

    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == (
        f"{formatting.Colors.DIM}LLM(rpm=13,p95avg=28s,p95max=37s,p95min=18s)"
        f"{formatting.Colors.RESET}"
    )
    assert "(Total: 2)" in lines[-2]
    header = next(line for line in lines if "Session Name" in line)
    assert "LLM" in header
    assert "rpm=" not in header
    assert "LLM(rpm=" not in "\n".join(lines[:-1])


def test_workspace_table_prints_no_llm_summary_without_measurements(capsys):
    """No row measured a statistic, so the summary line stays absent."""
    item = row()
    item["ctime"] = 1
    formatting.print_table([item], agent_stats_by_filename={})

    output = capsys.readouterr().out
    assert "LLM(rpm=" not in output
    assert output.splitlines()[-1].endswith(
        f"{formatting.Colors.DIM}(Total: 1){formatting.Colors.RESET}"
    )


def test_workspace_table_summary_excludes_non_running_rows(capsys):
    """Only running rows feed the summary, so an idle or input row never counts."""
    running = row(session_id="live", pid=123)
    running["ctime"] = 1
    running["workspace_status"] = "running"
    running_bundle = available_bundle(rpm=3, p95=18.2).response["result"]
    waiting = row(session_id="wait", pid=456)
    waiting["ctime"] = 2
    waiting["workspace_status"] = "input"
    waiting_bundle = available_bundle(rpm=50, p95=90.0).response["result"]

    formatting.print_table(
        [running, waiting],
        agent_stats_by_filename={
            running["filename"]: running_bundle,
            waiting["filename"]: waiting_bundle,
        },
    )

    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == (
        f"{formatting.Colors.DIM}LLM(rpm=3,p95avg=18s,p95max=18s,p95min=18s)"
        f"{formatting.Colors.RESET}"
    )


def test_workspace_table_prints_no_llm_summary_when_no_row_is_running(capsys):
    """A measured snapshot on a stopped row alone must not print a summary."""
    item = row()
    item["ctime"] = 1
    item["workspace_status"] = "input"
    bundle = available_bundle(rpm=3, p95=18.2).response["result"]

    formatting.print_table([item], agent_stats_by_filename={item["filename"]: bundle})

    output = capsys.readouterr().out
    assert "LLM(rpm=" not in output
    assert output.splitlines()[-1].endswith(
        f"{formatting.Colors.DIM}(Total: 1){formatting.Colors.RESET}"
    )
