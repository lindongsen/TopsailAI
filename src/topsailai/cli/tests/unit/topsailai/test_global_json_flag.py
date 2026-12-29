#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the global ``--json`` non-interactive flag.

The flag is global, so it is accepted before the subcommand
(``topsailai --json workspace list``) as well as after it. Every command that
can produce a structured document emits JSON; a command that cannot is refused
with a JSON error document instead of printing a human table.
"""

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parents[3]
SRC_DIR = CLI_DIR.parent / "src"
sys.path.insert(0, str(SRC_DIR))
sys.path.insert(0, str(CLI_DIR))

import cli_topsailai.core as cli_core


def _run(argv):
    """Run ``main`` and return its exit code and captured stdout."""
    buffer = io.StringIO()
    code = None
    try:
        with contextlib.redirect_stdout(buffer):
            cli_core.main(argv)
    except SystemExit as exc:
        code = exc.code
    return code, buffer.getvalue()


def _is_json(text):
    """Report whether the captured output is exactly one JSON document."""
    try:
        json.loads(text)
    except (ValueError, TypeError):
        return False
    return True


class TestExtractGlobalJsonFlag:
    """The raw-argv scan recognises the flag in every accepted position."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["--json", "workspace", "list"],
            ["workspace", "--json", "list"],
            ["workspace", "list", "--json"],
        ],
    )
    def test_flag_is_recognised_before_and_after_subcommand(self, argv):
        remaining, requested = cli_core.extract_global_json_flag(argv)

        assert requested is True
        assert cli_core.GLOBAL_JSON_FLAG not in remaining

    def test_absent_flag_is_not_reported(self):
        remaining, requested = cli_core.extract_global_json_flag(["workspace", "list"])

        assert requested is False
        assert remaining == ["workspace", "list"]

    def test_token_after_terminator_is_positional_data(self):
        remaining, requested = cli_core.extract_global_json_flag(["--", "--json"])

        assert requested is False
        assert remaining == ["--", "--json"]

    def test_value_of_a_value_consuming_option_is_not_a_flag(self):
        remaining, requested = cli_core.extract_global_json_flag(
            ["--agent-mode", "--json", "workspace", "list"],
            value_options=("--agent-mode",),
        )

        assert requested is False
        assert remaining == ["--agent-mode", "--json", "workspace", "list"]

    def test_reinjection_is_idempotent(self):
        assert cli_core._reinject_global_json_flag(["list", "--json"]) == [
            "list", "--json",
        ]
        assert cli_core._reinject_global_json_flag(["list"]) == ["list", "--json"]


class TestGlobalJsonConsumed:
    """A command that can serve the request is told apart from one that cannot."""

    def test_remainder_means_the_command_cannot_consume_it(self):
        args = argparse.Namespace(subcommand="project", json_output=False)

        assert cli_core._global_json_consumed(args, ["--json"]) is False

    def test_remainder_argument_forwards_the_flag(self):
        args = argparse.Namespace(kill_args=["session-1", "--json"])

        assert cli_core._global_json_consumed(args, []) is True

    def test_json_destination_is_recognised(self):
        args = argparse.Namespace(subcommand="workspace", json=True)

        assert cli_core._global_json_consumed(args, []) is True

    def test_json_output_destination_is_recognised(self):
        args = argparse.Namespace(subcommand="docs", json_output=True)

        assert cli_core._global_json_consumed(args, []) is True

    def test_unset_destination_is_not_consumed(self):
        args = argparse.Namespace(subcommand="project", json_output=False)

        assert cli_core._global_json_consumed(args, []) is False


class TestGlobalJsonOutput:
    """A covered command emits one JSON document under the global flag."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["--json", "workspace", "list"],
            ["workspace", "list", "--json"],
            ["--json", "docs", "list"],
            ["--json", "models", "list"],
            ["--json", "project", "list"],
        ],
    )
    def test_covered_command_emits_valid_json(self, argv):
        code, output = _run(argv)

        assert code == 0
        assert _is_json(output), output[:200]

    def test_global_flag_matches_trailing_flag(self):
        _, before = _run(["--json", "workspace", "list"])
        _, after = _run(["workspace", "list", "--json"])

        assert json.loads(before)["total"] == json.loads(after)["total"]

    def test_human_output_is_unchanged_without_the_flag(self):
        _, output = _run(["workspace", "list"])

        assert not _is_json(output)
        assert "TopsailAI Task Watcher" in output


class TestGlobalJsonRefusal:
    """A command with no structured form fails loudly instead of printing."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["--json", "project", "add", "/tmp/ledger-893"],
            ["--json", "project", "del", "ledger-893"],
            ["--json", "project", "launch", "ledger-893"],
        ],
    )
    def test_uncovered_command_is_refused_with_json(self, argv):
        code, output = _run(argv)

        assert code == 2
        assert _is_json(output), output[:200]
        receipt = json.loads(output)
        assert receipt["ok"] is False
        assert receipt["error_code"] == "json_output_unsupported"
    def test_refusal_does_not_run_the_command(self):
        """The refusal is terminal, so no human line follows the receipt."""
        code, output = _run(["--json", "project", "add", "/tmp/ledger-893"])

        assert code == 2
        # One JSON document and nothing else: a trailing newline from the
        # receipt printer is expected, a second content line is not.
        assert [line for line in output.splitlines() if line.strip()] == [
            json.dumps(json.loads(output)),
        ]
        assert "[ERROR]" not in output