"""Unit tests for the ``topsailai session input-history`` query action.

Author: DawsonLin
"""

from __future__ import annotations

import json
import os
from unittest.mock import patch

import pytest

from cli_topsailai import input_history
from cli_topsailai import session_cli as cli


def _write_history(home, entries):
    """Write *entries* as JSONL into the isolated home directory."""
    path = os.path.join(str(home), ".input_history.jsonl")
    with open(path, "w", encoding="utf-8") as stream:
        for entry in entries:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


def _entry(index, session_id="s1"):
    return {
        "ts": f"2026-12-21T10:00:{index:02d}+0800",
        "session_id": session_id,
        "text": f"message {index}",
    }


class TestLimitResolution:
    """The query limit defaults to 1000 and is overridden by one variable."""

    def test_default_limit_is_one_thousand(self):
        assert input_history.DEFAULT_INPUT_HISTORY_LIMIT == 1000
        assert input_history.resolve_input_history_limit(environ={}) == 1000

    def test_env_var_overrides_limit(self):
        env = {input_history.INPUT_HISTORY_LIMIT_ENV: "25"}
        assert input_history.resolve_input_history_limit(environ=env) == 25

    def test_empty_env_falls_back_to_default(self):
        env = {input_history.INPUT_HISTORY_LIMIT_ENV: ""}
        assert input_history.resolve_input_history_limit(environ=env) == 1000

    def test_invalid_env_falls_back_with_warning(self, capsys):
        env = {input_history.INPUT_HISTORY_LIMIT_ENV: "abc"}
        assert input_history.resolve_input_history_limit(environ=env) == 1000
        assert "TOPSAILAI_CLI_INPUT_HISTORY_LIMIT" in capsys.readouterr().err

    def test_non_positive_env_falls_back_with_warning(self, capsys):
        env = {input_history.INPUT_HISTORY_LIMIT_ENV: "0"}
        assert input_history.resolve_input_history_limit(environ=env) == 1000
        assert "TOPSAILAI_CLI_INPUT_HISTORY_LIMIT" in capsys.readouterr().err

    def test_core_history_load_default_is_not_used(self):
        """The internal load API keeps its 100 default; the query does not."""
        from topsailai.utils.env_tool import get_history_load_max_entries

        with patch.dict(os.environ, {}, clear=True):
            assert get_history_load_max_entries() == 100
        assert input_history.DEFAULT_INPUT_HISTORY_LIMIT != 100


class TestQuery:
    """Streaming query keeps the newest matches and honours every filter."""

    def test_missing_file_is_empty(self, tmp_path):
        assert input_history.query_input_history(str(tmp_path)) == []

    def test_newest_first(self, tmp_path):
        _write_history(tmp_path, [_entry(1), _entry(2), _entry(3)])
        entries = input_history.query_input_history(str(tmp_path))
        assert [e["text"] for e in entries] == [
            "message 3", "message 2", "message 1",
        ]

    def test_session_filter(self, tmp_path):
        _write_history(tmp_path, [
            _entry(1, "s1"), _entry(2, "s2"), _entry(3, "s1"),
        ])
        entries = input_history.query_input_history(
            str(tmp_path), session_id="s1"
        )
        assert [e["text"] for e in entries] == ["message 3", "message 1"]

    def test_keyword_filter_is_case_insensitive(self, tmp_path):
        _write_history(tmp_path, [
            {"ts": "t1", "session_id": "s", "text": "Fix the Login"},
            {"ts": "t2", "session_id": "s", "text": "other text"},
        ])
        entries = input_history.query_input_history(
            str(tmp_path), keyword="login"
        )
        assert [e["text"] for e in entries] == ["Fix the Login"]

    def test_limit_applies_after_filter(self, tmp_path):
        entries = [_entry(i) for i in range(1, 11)]
        _write_history(tmp_path, entries)
        result = input_history.query_input_history(str(tmp_path), limit=3)
        assert [e["text"] for e in result] == [
            "message 10", "message 9", "message 8",
        ]

    def test_offset_skips_newest_matches(self, tmp_path):
        _write_history(tmp_path, [_entry(i) for i in range(1, 6)])
        result = input_history.query_input_history(
            str(tmp_path), limit=2, offset=1
        )
        assert [e["text"] for e in result] == ["message 4", "message 3"]

    def test_malformed_lines_are_skipped(self, tmp_path):
        path = _write_history(tmp_path, [_entry(1)])
        with open(path, "a", encoding="utf-8") as stream:
            stream.write("not json\n")
            stream.write('{"session_id": "s1"}\n')
        result = input_history.query_input_history(str(tmp_path))
        assert [e["text"] for e in result] == ["message 1"]


class TestAction:
    """The ``input-history`` action wires the parser to the query."""

    def test_parser_defaults(self):
        args = cli.build_parser().parse_args(["input-history"])
        assert args.session is None if hasattr(args, "session") else True
        assert getattr(args, "limit", None) is None

    def test_json_output_shape(self, tmp_path, capsys):
        _write_history(tmp_path, [_entry(1), _entry(2)])
        with patch.dict(os.environ, {}, clear=False):
            code = cli.run_session_cli(
                ["input-history", "--home", str(tmp_path), "--json"]
            )
        assert code == 0
        document = json.loads(capsys.readouterr().out)
        assert document["ok"] is True
        assert document["action"] == "input-history"
        assert document["entry_count"] == 2
        assert document["entries"][0]["text"] == "message 2"

    def test_env_var_limits_output(self, tmp_path, capsys):
        _write_history(tmp_path, [_entry(i) for i in range(1, 6)])
        with patch.dict(
            os.environ, {"TOPSAILAI_CLI_INPUT_HISTORY_LIMIT": "2"}, clear=False
        ):
            code = cli.run_session_cli(
                ["input-history", "--home", str(tmp_path), "--json"]
            )
        assert code == 0
        document = json.loads(capsys.readouterr().out)
        assert document["limit"] == 2
        assert document["entry_count"] == 2

    def test_session_and_keyword_filters(self, tmp_path, capsys):
        _write_history(tmp_path, [
            {"ts": "t1", "session_id": "s1", "text": "keep me"},
            {"ts": "t2", "session_id": "s2", "text": "keep me"},
        ])
        code = cli.run_session_cli([
            "input-history", "--home", str(tmp_path),
            "--session", "s1", "--keyword", "keep", "--json",
        ])
        assert code == 0
        document = json.loads(capsys.readouterr().out)
        assert document["entry_count"] == 1
        assert document["entries"][0]["session_id"] == "s1"

    def test_missing_file_succeeds_with_empty_result(self, tmp_path, capsys):
        code = cli.run_session_cli(
            ["input-history", "--home", str(tmp_path), "--json"]
        )
        assert code == 0
        document = json.loads(capsys.readouterr().out)
        assert document["entry_count"] == 0

    def test_non_positive_limit_is_usage_error(self, tmp_path):
        assert cli.run_session_cli([
            "input-history", "--home", str(tmp_path), "--limit", "0",
        ]) == 2

    def test_negative_offset_is_usage_error(self, tmp_path):
        assert cli.run_session_cli([
            "input-history", "--home", str(tmp_path), "--offset", "-1",
        ]) == 2
