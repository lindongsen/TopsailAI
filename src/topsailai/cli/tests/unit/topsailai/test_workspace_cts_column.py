"""Verify the workspace table CTS column rendering.

The CTS column shows the current turn runtime reported by the live process,
rendering ``-`` when no turn is active or the runtime data is unavailable.
Author: DawsonLin
"""

import json
import re

import pytest

from cli_topsailai import formatting
from cli_topsailai import runtime_control, session_driver
from cli_topsailai import session_info
from cli_topsailai.process_liveness import ProcessState


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    """Disable unrelated observations and reject any control-channel work."""
    monkeypatch.setattr(formatting, "pid_state", lambda pid: ProcessState.ALIVE)
    monkeypatch.setattr(formatting, "is_session_pipe_open", lambda *a, **k: False)
    monkeypatch.setattr(session_driver, "observe_driver", lambda *a, **k: None)
    monkeypatch.setattr(session_info, "_SESSION_INFO_CACHE", session_info._SessionInfoCache())
    for name in ("send_to_control", "build_socket_path"):
        monkeypatch.setattr(runtime_control, name,
                            lambda *a, **k: (_ for _ in ()).throw(
                                AssertionError("control path invoked")))


def row(pid=123, sid="sample"):
    """Build a standard session row without using the live process."""
    return dict(filename=f"{sid}.{pid}.session.stdout", session_id=sid, pid=pid,
                session_pid=pid, is_task=False, ctime=1)


def write_meta(home, pid=123, sid="sample", **fields):
    """Write an exact test-owned session record."""
    directory = home / "workspace" / "task"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{sid}.{pid}.session.meta"
    path.write_text(json.dumps(dict(session_id=sid, pid=pid, status="running") | fields))
    return path


def cells(rows, runtime_by_filename=None):
    """Return plain rendered header and first data row cells."""
    output = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "",
                    formatting.format_file_table(rows, runtime_by_filename=runtime_by_filename))
    lines = output.splitlines()
    return ([cell.strip() for cell in lines[0].split("|")],
            [cell.strip() for cell in lines[2].split("|")])


def runtime_ok(turn_started_at=100.0, current_turn_seconds=1.5):
    """Build a runtime record that resolved to ok with the given turn runtime."""
    return {"state": "ok", "error_code": None, "pid": 123, "is_task": False,
            "data": {"ok": True,
                     "session": {"id": "sample", "ephemeral": False,
                                 "runtime": {"turn_started_at": turn_started_at,
                                             "current_turn_seconds": current_turn_seconds}},
                     "model": {"name": "a-model", "max_tokens": 0}}}


def test_cts_column_present_after_model(tmp_path):
    """The header carries a CTS column immediately after Model."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert header[7] == "Model"
    assert header[8] == "CTS"
    assert len(header) == len(rendered) == 11


def test_active_turn_shows_seconds(tmp_path):
    """An active turn renders its current runtime in seconds."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok(100.0, 1.5)}
    header, rendered = cells(rows, runtime)
    assert rendered[8] == "1.5s"


def test_turn_over_a_minute_uses_minutes_and_seconds(tmp_path):
    """A turn runtime of a minute or more renders as minutes and seconds."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok(100.0, 75.0)}
    header, rendered = cells(rows, runtime)
    assert rendered[8] == "1m15s"


def test_no_active_turn_renders_dash(tmp_path):
    """A null turn_started_at means no active turn, so the cell is '-'."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok(None, 0.0)}
    header, rendered = cells(rows, runtime)
    assert rendered[8] == "-"


def test_runtime_unavailable_renders_dash(tmp_path):
    """A runtime record that did not resolve to ok renders '-'."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: {"state": "unavailable", "error_code": "endpoint_missing",
                                     "pid": 123, "is_task": False, "data": None}}
    header, rendered = cells(rows, runtime)
    assert rendered[8] == "-"


def test_missing_runtime_record_renders_dash(tmp_path):
    """A row with no runtime record renders '-'."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert rendered[8] == "-"


@pytest.mark.parametrize("seconds", [None, "1.5", True, -1.0, float("nan"), float("inf")])
def test_invalid_turn_seconds_renders_dash(tmp_path, seconds):
    """A non-numeric, boolean, negative, or non-finite runtime renders '-'."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok(100.0, seconds)}
    header, rendered = cells(rows, runtime)
    assert rendered[8] == "-"


def test_malformed_runtime_payload_renders_dash(tmp_path):
    """A runtime payload without the session runtime mapping renders '-'."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: {"state": "ok", "error_code": None, "pid": 123,
                                     "is_task": False, "data": {"ok": True}}}
    header, rendered = cells(rows, runtime)
    assert rendered[8] == "-"


def test_cts_cell_is_ansi_free(tmp_path):
    """The CTS cell carries no terminal escape sequences."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok(100.0, 1.5)}
    header, rendered = cells(rows, runtime)
    assert "\x1b" not in rendered[8]


def test_separator_aligns_with_header(tmp_path):
    """The separator has the same number of boundary markers as the header."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    output = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "",
                    formatting.format_file_table(rows))
    lines = output.splitlines()
    header, sep, rendered = lines[0], lines[1], lines[2]
    assert header.count("|") == sep.count("+") == rendered.count("|")
