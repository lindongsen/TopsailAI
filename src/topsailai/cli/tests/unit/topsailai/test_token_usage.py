"""Unit tests for the ``topsailai token-usage`` report.

Author: DawsonLin
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from cli_topsailai import token_usage  # noqa: E402


def _record(*, pid=100, model_id="m1", model="model-a", seq=1,
            prompt=0, completion=0, cached=0, stamp="2026-12-29T10:00:00+08:00"):
    """Build one per-attempt statistics record with the fields the reader uses."""
    return {
        "pid": pid,
        "model_name": model,
        "attempt_seq": seq,
        "current_time": stamp,
        "sources": {"model_instance_id": model_id},
        "token_stat": {
            "total_prompt_tokens": prompt,
            "total_completion_tokens": completion,
            "total_cached_tokens": cached,
        },
    }


def _write_jsonl(path: Path, records):
    """Write records as JSON Lines, one object per line."""
    lines = [json.dumps(record) for record in records]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_model_doc(stats_dir: Path, model: str, prompt: int, completion: int,
                     cached: int = 0):
    """Write one cumulative per-model document."""
    stats_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "model_name": model,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cached_tokens": cached,
        "first_seen": "2026-12-01T00:00:00+08:00",
        "last_updated": "2026-12-29T10:00:00+08:00",
    }
    (stats_dir / f"{model}.model.stats.json").write_text(
        json.dumps(payload), encoding="utf-8")


class TestParseTime:
    """Time parsing accepts the documented forms and rejects the rest."""

    def test_iso_timestamp_with_offset(self):
        parsed = token_usage._parse_time("2026-12-29T10:00:00+08:00")
        assert parsed.isoformat() == "2026-12-29T10:00:00+08:00"

    def test_bare_date_is_local_midnight(self):
        parsed = token_usage._parse_time("2026-12-29")
        assert parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0
        assert parsed.tzinfo is not None

    def test_naive_timestamp_is_local(self):
        parsed = token_usage._parse_time("2026-12-29T10:00:00")
        assert parsed.tzinfo is not None

    @pytest.mark.parametrize("value", ["", "   ", "not-a-time", "2026-13-45"])
    def test_invalid_value_raises(self, value):
        with pytest.raises(token_usage.TokenUsageError):
            token_usage._parse_time(value)


class TestAggregateWindow:
    """Windowed attribution converts cumulative chain counters into deltas."""

    def test_delta_is_measured_against_the_previous_record(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=1, prompt=100, completion=10, stamp="2026-12-29T10:00:00+08:00"),
            _record(seq=2, prompt=250, completion=30, stamp="2026-12-29T10:05:00+08:00"),
        ])
        result = token_usage.aggregate_window(task_dir)
        assert result["models"]["model-a"]["prompt"] == 250
        assert result["models"]["model-a"]["completion"] == 30
        assert result["record_count"] == 2

    def test_window_excludes_earlier_records_but_keeps_their_baseline(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=1, prompt=100, completion=10, stamp="2026-12-28T10:00:00+08:00"),
            _record(seq=2, prompt=250, completion=30, stamp="2026-12-29T10:00:00+08:00"),
        ])
        since = token_usage._parse_time("2026-12-29")
        result = token_usage.aggregate_window(task_dir, since=since)
        assert result["models"]["model-a"]["prompt"] == 150
        assert result["models"]["model-a"]["completion"] == 20
        assert result["record_count"] == 1

    def test_until_bounds_the_window(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=1, prompt=100, stamp="2026-12-29T10:00:00+08:00"),
            _record(seq=2, prompt=250, stamp="2026-12-30T10:00:00+08:00"),
        ])
        until = token_usage._parse_time("2026-12-29T23:59:59")
        result = token_usage.aggregate_window(task_dir, until=until)
        assert result["models"]["model-a"]["prompt"] == 100
        assert result["record_count"] == 1

    def test_chain_without_attempt_seq_one_is_partial(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=5, prompt=100, stamp="2026-12-29T10:00:00+08:00"),
        ])
        result = token_usage.aggregate_window(task_dir)
        assert result["partial_models"] == ["model-a"]

    def test_chain_starting_at_attempt_seq_one_is_not_partial(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=1, prompt=100, stamp="2026-12-29T10:00:00+08:00"),
        ])
        result = token_usage.aggregate_window(task_dir)
        assert result["partial_models"] == []

    def test_two_model_instances_are_attributed_separately(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(model_id="m1", model="model-a", seq=1, prompt=100),
            _record(model_id="m2", model="model-b", seq=1, prompt=40),
        ])
        result = token_usage.aggregate_window(task_dir)
        assert result["models"]["model-a"]["prompt"] == 100
        assert result["models"]["model-b"]["prompt"] == 40

    def test_damaged_lines_are_skipped(self, tmp_path):
        task_dir = tmp_path / "task"
        task_dir.mkdir()
        path = task_dir / "s.1.session.stats.jsonl"
        path.write_text(
            json.dumps(_record(seq=1, prompt=100)) + "\n"
            + "{not json\n"
            + json.dumps(_record(seq=2, prompt=200)) + "\n",
            encoding="utf-8",
        )
        result = token_usage.aggregate_window(task_dir)
        assert result["models"]["model-a"]["prompt"] == 200

    def test_missing_task_directory_is_empty(self, tmp_path):
        result = token_usage.aggregate_window(tmp_path / "absent")
        assert result["models"] == {}
        assert result["record_count"] == 0


class TestReadModelDocuments:
    """Cumulative documents are read into one row per model, sorted by total."""

    def test_rows_are_sorted_by_total_descending(self, tmp_path):
        stats_dir = tmp_path / "stats"
        _write_model_doc(stats_dir, "small", 10, 1)
        _write_model_doc(stats_dir, "large", 1000, 100)
        rows = token_usage._read_model_documents(stats_dir)
        assert [row["model"] for row in rows] == ["large", "small"]

    def test_non_model_files_are_ignored(self, tmp_path):
        stats_dir = tmp_path / "stats"
        stats_dir.mkdir()
        (stats_dir / "other.json").write_text("{}", encoding="utf-8")
        assert token_usage._read_model_documents(stats_dir) == []

    def test_missing_directory_is_empty(self, tmp_path):
        assert token_usage._read_model_documents(tmp_path / "absent") == []


class TestCli:
    """The command renders both modes and maps failures onto exit codes."""

    def test_cumulative_table_lists_models(self, tmp_path, capsys):
        _write_model_doc(tmp_path / "workspace" / "stats", "model-a", 100, 10)
        code = token_usage.run_token_usage_cli(["--home", str(tmp_path)])
        assert code == 0
        out = capsys.readouterr().out
        assert "model-a" in out
        assert "110" in out

    def test_cumulative_json_is_one_document(self, tmp_path, capsys):
        _write_model_doc(tmp_path / "workspace" / "stats", "model-a", 100, 10)
        code = token_usage.run_token_usage_cli(["--home", str(tmp_path), "--json"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["mode"] == "cumulative"
        assert payload["models"][0]["model"] == "model-a"

    def test_window_json_reports_partial_models(self, tmp_path, capsys):
        task_dir = tmp_path / "workspace" / "task"
        task_dir.mkdir(parents=True)
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=3, prompt=100, stamp="2026-12-29T10:00:00+08:00"),
        ])
        code = token_usage.run_token_usage_cli(
            ["--home", str(tmp_path), "--since", "2026-12-29", "--json"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["mode"] == "window"
        assert payload["partial_models"] == ["model-a"]

    def test_invalid_since_is_a_usage_error(self, tmp_path, capsys):
        code = token_usage.run_token_usage_cli(
            ["--home", str(tmp_path), "--since", "not-a-time"])
        assert code == 2
        assert "usage_error" in capsys.readouterr().err

    def test_since_after_until_is_a_usage_error(self, tmp_path, capsys):
        code = token_usage.run_token_usage_cli(
            ["--home", str(tmp_path), "--since", "2026-12-30", "--until", "2026-12-29"])
        assert code == 2
        assert "usage_error" in capsys.readouterr().err

    def test_help_returns_zero(self, capsys):
        assert token_usage.run_token_usage_cli(["--help"]) == 0
        assert "token-usage" in capsys.readouterr().out

    def test_window_table_marks_a_rotated_window(self, tmp_path, capsys):
        """A window that starts before the retained records is not exact."""
        task_dir = tmp_path / "workspace" / "task"
        task_dir.mkdir(parents=True)
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=3, prompt=100, stamp="2026-12-29T10:00:00+08:00"),
        ])
        code = token_usage.run_token_usage_cli(
            ["--home", str(tmp_path), "--since", "2026-12-01"])
        assert code == 0
        out = capsys.readouterr().out
        assert "approximate" in out
        assert "model-a *" in out

    def test_window_table_does_not_mark_an_exact_window(self, tmp_path, capsys):
        """A window whose chains all start at attempt 1 is reported exactly."""
        task_dir = tmp_path / "workspace" / "task"
        task_dir.mkdir(parents=True)
        _write_jsonl(task_dir / "s.1.session.stats.jsonl", [
            _record(seq=1, prompt=100, stamp="2026-12-29T10:00:00+08:00"),
        ])
        code = token_usage.run_token_usage_cli(
            ["--home", str(tmp_path), "--since", "2026-12-29"])
        assert code == 0
        out = capsys.readouterr().out
        assert "approximate" not in out
        assert "model-a *" not in out

    def test_cumulative_table_without_a_window_has_no_marker(self, tmp_path, capsys):
        """The cumulative mode never carries a partial marker."""
        _write_model_doc(tmp_path / "workspace" / "stats", "model-a", 100, 10)
        code = token_usage.run_token_usage_cli(["--home", str(tmp_path)])
        assert code == 0
        out = capsys.readouterr().out
        assert "approximate" not in out
        assert "model-a *" not in out
