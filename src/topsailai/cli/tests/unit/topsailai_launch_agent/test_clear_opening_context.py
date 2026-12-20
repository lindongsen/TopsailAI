#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the launcher's --clear-opening-context resume option.

A resume must replace the session's persisted opening observation instead of
duplicating it. The launcher delegates that deletion to the
``topsailai_session_clear_opening_context`` child, runs it with the merged
environment before the fresh startup context is written, aborts the launch when
the child fails, and keeps the workspace ``.tmp/`` contents on a resume.
"""

import os
import sys
import tempfile
import unittest
from io import StringIO
from types import SimpleNamespace
from unittest import mock

CLI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, CLI_DIR)

import topsailai_launch_agent as launcher

_CLEAR_PROGRAM = "topsailai_session_clear_opening_context"


class TestClearOpeningContext(unittest.TestCase):
    """Verify the resume clear option's validation, ordering, and failure path."""

    def setUp(self):
        self._original_dir = os.getcwd()
        self._original_argv = sys.argv
        self._original_context_file = launcher._CONTEXT_MESSAGE_FILE
        self._original_task_file = launcher._TASK_MESSAGE_FILE
        temporary_root = os.path.join(CLI_DIR, ".tmp")
        os.makedirs(temporary_root, exist_ok=True)
        self._workspace = tempfile.TemporaryDirectory(dir=temporary_root)
        self.workspace = self._workspace.name
        os.chdir(self.workspace)
        settings_dir = os.path.join(self.workspace, ".topsailai")
        os.makedirs(settings_dir, exist_ok=True)
        with open(
            os.path.join(settings_dir, "settings.yaml"), "w", encoding="utf-8"
        ) as settings_file:
            settings_file.write(
                'ai_agent_driver: "/bin/true"\n'
                'workspace: "."\n'
                "context:\n"
                "  _: []\n"
                "environment:\n"
                "  _: {}\n"
            )

    def tearDown(self):
        launcher._cleanup_message_files()
        launcher._CONTEXT_MESSAGE_FILE = self._original_context_file
        launcher._TASK_MESSAGE_FILE = self._original_task_file
        os.chdir(self._original_dir)
        sys.argv = self._original_argv
        self._workspace.cleanup()

    def _run_main(self, argv, clear_return_code=0, driver_return_code=0):
        """Run main() with the clear child and the driver both stubbed."""
        stdout = StringIO()
        stderr = StringIO()
        calls = []

        def run_child(*args, **kwargs):
            command = args[0]
            calls.append((command, kwargs))
            if command and command[0] == _CLEAR_PROGRAM:
                return SimpleNamespace(
                    returncode=clear_return_code,
                    stdout='{"ok": true, "removed_rows": 1}',
                    stderr="clear failed" if clear_return_code else "",
                )
            return SimpleNamespace(returncode=driver_return_code)

        sys.argv = argv
        with mock.patch.object(launcher, "_scan_workspace_files", return_value=""), \
                mock.patch.object(launcher, "_driver_exists", return_value=True), \
                mock.patch.object(launcher.subprocess, "run", side_effect=run_child), \
                mock.patch("sys.stdout", stdout), \
                mock.patch("sys.stderr", stderr):
            with self.assertRaises(SystemExit) as raised:
                launcher.main()
        return raised.exception.code, stdout.getvalue(), stderr.getvalue(), calls

    def test_clear_flag_without_session_id_is_a_parser_error(self):
        """The clear option needs an explicit identity to target."""
        exit_code, _, stderr, calls = self._run_main(
            ["topsailai_launch_agent.py", "--clear-opening-context"]
        )
        self.assertEqual(exit_code, 2)
        self.assertIn("--clear-opening-context requires --session-id", stderr)
        self.assertEqual(calls, [])

    def test_clear_child_runs_with_merged_env_before_the_context_file(self):
        """The clear child sees the merged environment and precedes the context."""
        exit_code, stdout, _, calls = self._run_main(
            [
                "topsailai_launch_agent.py",
                "--session-id",
                "resume-1",
                "--clear-opening-context",
                "--subprocess",
            ]
        )
        self.assertEqual(exit_code, 0)
        self.assertEqual(len(calls), 2)
        clear_command, clear_kwargs = calls[0]
        self.assertEqual(
            clear_command, [_CLEAR_PROGRAM, "-s", "resume-1", "--json"]
        )
        self.assertEqual(clear_kwargs["env"]["TOPSAILAI_SESSION_ID"], "resume-1")
        self.assertEqual(clear_kwargs["cwd"], self.workspace)
        driver_command, _ = calls[1]
        self.assertEqual(driver_command, ["/bin/true"])
        self.assertIn("Opening context cleared", stdout)

    def test_clear_child_failure_aborts_the_launch(self):
        """A failed clear stops the launch instead of duplicating the context."""
        exit_code, _, stderr, calls = self._run_main(
            [
                "topsailai_launch_agent.py",
                "--session-id",
                "resume-1",
                "--clear-opening-context",
                "--subprocess",
            ],
            clear_return_code=1,
        )
        self.assertEqual(exit_code, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("failed to clear opening context", stderr)

    def test_resume_skips_the_tmp_reset(self):
        """A resume keeps the workspace .tmp/ contents."""
        with mock.patch.object(launcher, "_reset_tmp_dir") as reset:
            exit_code, _, _, _ = self._run_main(
                [
                    "topsailai_launch_agent.py",
                    "--session-id",
                    "resume-1",
                    "--clear-opening-context",
                    "--subprocess",
                ]
            )
        self.assertEqual(exit_code, 0)
        reset.assert_not_called()

    def test_fresh_launch_still_resets_the_tmp_dir(self):
        """A launch without the clear option keeps the historical cleanup."""
        with mock.patch.object(launcher, "_reset_tmp_dir") as reset:
            exit_code, _, _, _ = self._run_main(
                ["topsailai_launch_agent.py", "--subprocess"]
            )
        self.assertEqual(exit_code, 0)
        reset.assert_called_once_with(self.workspace)


if __name__ == "__main__":
    unittest.main()
