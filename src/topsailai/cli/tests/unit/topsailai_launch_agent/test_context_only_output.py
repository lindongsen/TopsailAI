#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the context-only output options in topsailai_launch_agent.

``--print-context`` assembles the context message and prints it to stdout, and
``--output-file PATH`` writes the same message to a file. Both imply context-only
mode: no agent is launched, no session id is generated, no workspace ``.tmp``
reset runs and no launcher message file is written. ``--project-workspace PATH``
selects which project workspace's ``.topsailai/settings.yaml`` supplies the
context configuration.
"""

import os
import sys
import tempfile
import unittest
from io import StringIO
from unittest import mock

CLI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, CLI_DIR)

import topsailai_launch_agent as launcher


def _write(path, content):
    """Write ``content`` to ``path``, creating parent directories."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


class ContextOnlyTestBase(unittest.TestCase):
    """Shared harness for context-only launcher tests."""

    def setUp(self):
        self._original_dir = os.getcwd()
        self._original_argv = sys.argv
        self._stdout = StringIO()
        self._stderr = StringIO()

    def tearDown(self):
        os.chdir(self._original_dir)
        sys.argv = self._original_argv

    def _write_settings(self, workspace, context=None, driver="test-driver"):
        """Write a minimal settings.yaml and return its path."""
        settings_dir = os.path.join(workspace, ".topsailai")
        os.makedirs(settings_dir, exist_ok=True)
        settings_path = os.path.join(settings_dir, "settings.yaml")
        with open(settings_path, "w", encoding="utf-8") as handle:
            handle.write(f'ai_agent_driver: "{driver}"\n')
            handle.write('workspace: "."\n')
            handle.write("context:\n")
            if context is None:
                handle.write("  _: []\n")
            else:
                for key, value in context.items():
                    if not value:
                        handle.write(f"  {key}: []\n")
                    else:
                        handle.write(f"  {key}:\n")
                        for path in value:
                            handle.write(f'    - "{path}"\n')
            handle.write("environment:\n")
            handle.write("  _: {}\n")
        return settings_path

    def _run_main(self, argv, expect_exit=False):
        """Run main() with captured streams and no reachable launch side effect."""
        sys.argv = argv
        reset_tmp = mock.patch.object(launcher, "_reset_tmp_dir")
        ensure_session = mock.patch.object(launcher, "_ensure_session_id")
        os_system = mock.patch.object(launcher.os, "system")
        subprocess_run = mock.patch.object(launcher.subprocess, "run")
        patches = [
            mock.patch("sys.stdout", self._stdout),
            mock.patch("sys.stderr", self._stderr),
            mock.patch.object(launcher, "_scan_workspace_files", return_value=""),
            reset_tmp,
            ensure_session,
            os_system,
            subprocess_run,
        ]
        started = [patch.start() for patch in patches]
        self._reset_tmp = started[3]
        self._ensure_session = started[4]
        self._os_system = started[5]
        self._subprocess_run = started[6]
        try:
            if expect_exit:
                with self.assertRaises(SystemExit) as raised:
                    launcher.main()
                return raised.exception.code
            launcher.main()
            return 0
        finally:
            for patch in reversed(patches):
                patch.stop()


class TestPrintContext(ContextOnlyTestBase):
    """--print-context prints the assembled context and launches nothing."""

    def test_prints_context_to_stdout_and_launches_nothing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]})

            exit_code = self._run_main(
                ["topsailai_launch_agent.py", "--print-context"]
            )

            self.assertEqual(exit_code, 0)
            self.assertIn("NOTE-CONTENT", self._stdout.getvalue())
            self._os_system.assert_not_called()
            self._subprocess_run.assert_not_called()
            self._ensure_session.assert_not_called()
            self._reset_tmp.assert_not_called()
            self.assertFalse(os.path.exists(os.path.join(tmpdir, ".tmp")))

    def test_progress_lines_go_to_stderr_so_stdout_is_only_context(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]})

            self._run_main(["topsailai_launch_agent.py", "--print-context"])

            self.assertNotIn("[TopsailAI-Launcher]", self._stdout.getvalue())
            self.assertIn("[TopsailAI-Launcher]", self._stderr.getvalue())

    def test_context_only_does_not_require_a_defined_driver(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]}, driver="")

            exit_code = self._run_main(
                ["topsailai_launch_agent.py", "--print-context"]
            )

            self.assertEqual(exit_code, 0)
            self.assertIn("NOTE-CONTENT", self._stdout.getvalue())


class TestOutputFile(ContextOnlyTestBase):
    """--output-file writes the context to a file and implies context-only."""

    def test_writes_context_to_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]})
            os.makedirs(os.path.join(tmpdir, "out"))
            target = os.path.join(tmpdir, "out", "context.txt")

            exit_code = self._run_main(
                ["topsailai_launch_agent.py", "--output-file", target]
            )

            self.assertEqual(exit_code, 0)
            self.assertTrue(os.path.isfile(target))
            with open(target, encoding="utf-8") as handle:
                self.assertIn("NOTE-CONTENT", handle.read())
            self.assertNotIn("NOTE-CONTENT", self._stdout.getvalue())
            self._os_system.assert_not_called()
            self._ensure_session.assert_not_called()

    def test_relative_output_file_resolves_against_caller_cwd(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]})

            exit_code = self._run_main(
                ["topsailai_launch_agent.py", "--output-file", "context.txt"]
            )

            self.assertEqual(exit_code, 0)
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, "context.txt")))

    def test_combined_with_print_context_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]})
            target = os.path.join(tmpdir, "context.txt")

            exit_code = self._run_main(
                [
                    "topsailai_launch_agent.py",
                    "--print-context",
                    "--output-file",
                    target,
                ]
            )

            self.assertEqual(exit_code, 0)
            with open(target, encoding="utf-8") as handle:
                self.assertIn("NOTE-CONTENT", handle.read())

    def test_write_failure_exits_non_zero_with_stderr_message(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            _write(os.path.join(tmpdir, "note.md"), "NOTE-CONTENT")
            self._write_settings(tmpdir, context={"_": ["note.md"]})
            target = os.path.join(tmpdir, "missing-dir", "context.txt")

            exit_code = self._run_main(
                ["topsailai_launch_agent.py", "--output-file", target],
                expect_exit=True,
            )

            self.assertEqual(exit_code, 1)
            self.assertIn("failed to write context file", self._stderr.getvalue())


class TestProjectWorkspace(ContextOnlyTestBase):
    """--project-workspace selects the workspace whose settings are read."""

    def test_reads_settings_from_the_given_project_workspace(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            caller_dir = os.path.join(tmpdir, "caller")
            project_dir = os.path.join(tmpdir, "project")
            os.makedirs(caller_dir)
            os.makedirs(project_dir)
            _write(os.path.join(project_dir, "note.md"), "PROJECT-CONTENT")
            self._write_settings(project_dir, context={"_": ["note.md"]})
            os.chdir(caller_dir)

            exit_code = self._run_main(
                [
                    "topsailai_launch_agent.py",
                    "--project-workspace",
                    project_dir,
                    "--print-context",
                ]
            )

            self.assertEqual(exit_code, 0)
            self.assertIn("PROJECT-CONTENT", self._stdout.getvalue())

    def test_relative_workspace_in_settings_resolves_against_project_workspace(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            caller_dir = os.path.join(tmpdir, "caller")
            project_dir = os.path.join(tmpdir, "project")
            os.makedirs(caller_dir)
            os.makedirs(project_dir)
            _write(os.path.join(project_dir, "note.md"), "PROJECT-CONTENT")
            settings_dir = os.path.join(project_dir, ".topsailai")
            os.makedirs(settings_dir, exist_ok=True)
            with open(
                os.path.join(settings_dir, "settings.yaml"), "w", encoding="utf-8"
            ) as handle:
                handle.write('ai_agent_driver: "test-driver"\n')
                handle.write('workspace: "."\n')
                handle.write("context:\n")
                handle.write("  _:\n")
                handle.write('    - "note.md"\n')
                handle.write("environment:\n")
                handle.write("  _: {}\n")
            os.chdir(caller_dir)

            exit_code = self._run_main(
                [
                    "topsailai_launch_agent.py",
                    "--project-workspace",
                    project_dir,
                    "--print-context",
                ]
            )

            self.assertEqual(exit_code, 0)
            self.assertIn("PROJECT-CONTENT", self._stdout.getvalue())

    def test_missing_project_workspace_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)

            exit_code = self._run_main(
                [
                    "topsailai_launch_agent.py",
                    "--project-workspace",
                    os.path.join(tmpdir, "does-not-exist"),
                    "--print-context",
                ],
                expect_exit=True,
            )

            self.assertEqual(exit_code, 2)
            self.assertIn("--project-workspace", self._stderr.getvalue())


class TestContextOnlyRejectsLaunchOptions(ContextOnlyTestBase):
    """Launch-only options contradict context-only mode."""

    def test_rejects_launch_only_flags(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            self._write_settings(tmpdir, context={"_": []})

            for flag in (
                "--setup",
                "--select-driver",
                "--clear-opening-context",
                "--dry-run",
                "--task",
                "--scan",
            ):
                argv = ["topsailai_launch_agent.py", "--print-context", flag]
                if flag == "--task":
                    argv.append("do something")
                if flag == "--scan":
                    argv.append(tmpdir)
                if flag == "--clear-opening-context":
                    argv.extend(["--session-id", "abc123"])
                with self.subTest(flag=flag):
                    self._stdout = StringIO()
                    self._stderr = StringIO()
                    exit_code = self._run_main(argv, expect_exit=True)
                    self.assertEqual(exit_code, 2)
                    self.assertIn(flag, self._stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
