"""Verify the workspace table Model column resolution and safe rendering.

The Model column prefers the live process's runtime model name and falls back
to the row's own session metadata record, rendering ``-`` when neither has a
value. Author: DawsonLin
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


def runtime_ok(name):
    """Build a runtime record that resolved to ok with the given model name."""
    return {"state": "ok", "error_code": None, "pid": 123, "is_task": False,
            "data": {"ok": True, "model": {"name": name, "max_tokens": 0}}}


def test_model_column_present_after_llm(tmp_path):
    """The header carries a Model column immediately after LLM."""
    write_meta(tmp_path, model_name="meta-model")
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert header[6] == "LLM"
    assert header[7] == "Model"
    assert len(header) == len(rendered) == 10


def test_runtime_model_preferred_over_metafile(tmp_path):
    """A resolved runtime model name wins over the metadata record."""
    write_meta(tmp_path, model_name="meta-model")
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok("live-model")}
    header, rendered = cells(rows, runtime)
    assert rendered[7] == "live-model"


def test_metafile_fallback_when_no_runtime(tmp_path):
    """Without a runtime record the row shows its own metadata model name."""
    write_meta(tmp_path, model_name="meta-model")
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert rendered[7] == "meta-model"


def test_metafile_fallback_when_runtime_unavailable(tmp_path):
    """A runtime record that did not resolve to ok falls back to metadata."""
    write_meta(tmp_path, model_name="meta-model")
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: {"state": "unavailable", "error_code": "endpoint_missing",
                                     "pid": 123, "is_task": False, "data": None}}
    header, rendered = cells(rows, runtime)
    assert rendered[7] == "meta-model"


def test_runtime_unavailable_literal_falls_back_to_metafile(tmp_path):
    """The runtime payload's literal 'unavailable' is treated as no value."""
    write_meta(tmp_path, model_name="meta-model")
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    runtime = {rows[0]["filename"]: runtime_ok("unavailable")}
    header, rendered = cells(rows, runtime)
    assert rendered[7] == "meta-model"


def test_dash_when_no_source_has_a_model(tmp_path):
    """A row with neither runtime nor metadata model name renders '-'."""
    write_meta(tmp_path)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert rendered[7] == "-"


def test_non_string_metafile_model_name_renders_dash(tmp_path):
    """A non-string metadata model name is treated as absent."""
    write_meta(tmp_path, model_name=12345)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert rendered[7] == "-"


def test_model_cell_is_ansi_free_and_bounded(tmp_path):
    """A control-laden model name is sanitized and bounded like the hostname."""
    write_meta(tmp_path, model_name="x" * 1000)
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    header, rendered = cells(rows)
    assert "\x1b" not in rendered[7]
    assert sum(formatting._character_display_width(c) for c in rendered[7]) <= 32


def test_separator_aligns_with_header(tmp_path):
    """The separator has the same number of boundary markers as the header."""
    write_meta(tmp_path, model_name="a-model")
    rows = [row()]
    formatting.enrich_workspace_rows(rows, str(tmp_path))
    output = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "",
                    formatting.format_file_table(rows))
    lines = output.splitlines()
    header, sep, rendered = lines[0], lines[1], lines[2]
    # Header and data rows use '|' as column boundary; separator uses '+'.
    # All three must have the same number of column boundaries.
    assert header.count("|") == sep.count("+") == rendered.count("|")