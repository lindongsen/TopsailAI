#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the top-level env_file key in topsailai_launch_agent.

The ``env_file`` key in ``.topsailai/settings.yaml`` names one path or a list of
paths to environment-variable files. A relative path resolves against the
configured ``workspace``. Values already present in the process environment are
never replaced, so a caller's exported value and ``self_environs`` keep their
precedence.
"""

import json
import os
import sys
import tempfile
import unittest
from io import StringIO
from unittest import mock

# Ensure the CLI source is importable.
CLI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, CLI_DIR)

import topsailai_launch_agent as launcher


class TestResolveEnvFilePaths(unittest.TestCase):
    """Unit tests for the _resolve_env_file_paths helper."""

    def test_single_relative_path_resolves_against_workspace(self):
        paths = launcher._resolve_env_file_paths(
            {"env_file": "path.env.local"}, "/work/project"
        )
        self.assertEqual(paths, ["/work/project/path.env.local"])

    def test_absolute_path_is_kept(self):
        paths = launcher._resolve_env_file_paths(
            {"env_file": "/etc/topsailai.env"}, "/work/project"
        )
        self.assertEqual(paths, ["/etc/topsailai.env"])

    def test_list_of_paths_is_resolved_in_order(self):
        paths = launcher._resolve_env_file_paths(
            {"env_file": ["a.env", "/abs/b.env"]}, "/work/project"
        )
        self.assertEqual(paths, ["/work/project/a.env", "/abs/b.env"])

    def test_missing_key_yields_no_path(self):
        self.assertEqual(launcher._resolve_env_file_paths({}, "/work"), [])

    def test_none_value_yields_no_path(self):
        self.assertEqual(
            launcher._resolve_env_file_paths({"env_file": None}, "/work"), []
        )

    def test_non_string_value_warns_and_yields_no_path(self):
        stderr = StringIO()
        with mock.patch("sys.stderr", stderr):
            paths = launcher._resolve_env_file_paths({"env_file": 42}, "/work")
        self.assertEqual(paths, [])
        self.assertIn("must be a path or a list", stderr.getvalue())

    def test_blank_entry_warns_and_is_skipped(self):
        stderr = StringIO()
        with mock.patch("sys.stderr", stderr):
            paths = launcher._resolve_env_file_paths(
                {"env_file": ["", "a.env"]}, "/work"
            )
        self.assertEqual(paths, ["/work/a.env"])
        self.assertIn("non-empty path strings", stderr.getvalue())


class TestApplyEnvFile(unittest.TestCase):
    """Unit tests for the _apply_env_file helper."""

    def test_loads_values_into_os_environ(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, "path.env.local")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/data\nWORKSPACE_CACHE=/cache\n")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("WORKSPACE_DATA", None)
                os.environ.pop("WORKSPACE_CACHE", None)
                launcher._apply_env_file({"env_file": "path.env.local"}, tmpdir)
                self.assertEqual(os.environ.get("WORKSPACE_DATA"), "/data")
                self.assertEqual(os.environ.get("WORKSPACE_CACHE"), "/cache")

    def test_existing_process_value_is_not_overridden(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, "path.env.local")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/from-file\n")
            with mock.patch.dict(
                os.environ, {"WORKSPACE_DATA": "/from-caller"}, clear=False
            ):
                launcher._apply_env_file({"env_file": "path.env.local"}, tmpdir)
                self.assertEqual(os.environ.get("WORKSPACE_DATA"), "/from-caller")

    def test_missing_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            stderr = StringIO()
            with mock.patch("sys.stderr", stderr):
                launcher._apply_env_file({"env_file": "absent.env"}, tmpdir)
            self.assertEqual(stderr.getvalue(), "")

    def test_load_failure_warns_and_continues(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, "path.env.local")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/data\n")
            stderr = StringIO()
            with mock.patch("sys.stderr", stderr), mock.patch(
                "dotenv.load_dotenv", side_effect=OSError("boom")
            ):
                launcher._apply_env_file({"env_file": "path.env.local"}, tmpdir)
            self.assertIn("Failed to load env file", stderr.getvalue())


class TestEnvFileViaMain(unittest.TestCase):
    """End-to-end verification that main() loads env_file at startup."""

    def setUp(self):
        self._original_dir = os.getcwd()
        self._original_argv = sys.argv
        self._stdout = StringIO()
        self._stderr = StringIO()

    def tearDown(self):
        os.chdir(self._original_dir)
        sys.argv = self._original_argv

    def _write_settings(self, workspace, extra=""):
        settings_dir = os.path.join(workspace, ".topsailai")
        os.makedirs(settings_dir, exist_ok=True)
        settings_path = os.path.join(settings_dir, "settings.yaml")
        with open(settings_path, "w", encoding="utf-8") as f:
            f.write('ai_agent_driver: "test-driver"\n')
            f.write('workspace: "."\n')
            f.write("context:\n")
            f.write("  _: []\n")
            f.write("environment:\n")
            f.write("  _: {}\n")
            f.write(extra)
        return settings_path

    def _run_dry_run(self):
        sys.argv = ["topsailai_launch_agent.py", "--dry-run"]
        with mock.patch("sys.stdout", self._stdout), mock.patch(
            "sys.stderr", self._stderr
        ), mock.patch.object(launcher, "_driver_exists", return_value=True):
            with self.assertRaises(SystemExit) as cm:
                launcher.main()
        return cm.exception.code

    def test_main_loads_env_file_into_os_environ(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            with open(os.path.join(tmpdir, "path.env.local"), "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/data\n")
            self._write_settings(tmpdir, extra='env_file: "path.env.local"\n')
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("WORKSPACE_DATA", None)
                exit_code = self._run_dry_run()
                self.assertEqual(exit_code, 0)
                self.assertEqual(os.environ.get("WORKSPACE_DATA"), "/data")

    def test_main_keeps_existing_process_value(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            with open(os.path.join(tmpdir, "path.env.local"), "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/from-file\n")
            self._write_settings(tmpdir, extra='env_file: "path.env.local"\n')
            with mock.patch.dict(
                os.environ, {"WORKSPACE_DATA": "/from-caller"}, clear=False
            ):
                exit_code = self._run_dry_run()
                self.assertEqual(exit_code, 0)
                self.assertEqual(os.environ.get("WORKSPACE_DATA"), "/from-caller")

    def test_main_resolves_relative_env_file_against_configured_workspace(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            sub = os.path.join(tmpdir, "sub")
            os.makedirs(sub)
            with open(os.path.join(sub, "path.env.local"), "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/from-sub\n")
            settings_dir = os.path.join(tmpdir, ".topsailai")
            os.makedirs(settings_dir, exist_ok=True)
            with open(
                os.path.join(settings_dir, "settings.yaml"), "w", encoding="utf-8"
            ) as f:
                f.write('ai_agent_driver: "test-driver"\n')
                f.write('workspace: "sub"\n')
                f.write("context:\n  _: []\n")
                f.write("environment:\n  _: {}\n")
                f.write('env_file: "path.env.local"\n')
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("WORKSPACE_DATA", None)
                exit_code = self._run_dry_run()
                self.assertEqual(exit_code, 0)
                self.assertEqual(os.environ.get("WORKSPACE_DATA"), "/from-sub")

    def test_main_ignores_missing_env_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            self._write_settings(tmpdir, extra='env_file: "absent.env"\n')
            exit_code = self._run_dry_run()
            self.assertEqual(exit_code, 0)
            self.assertNotIn("Failed to load env file", self._stderr.getvalue())

    def test_main_warns_on_malformed_env_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.chdir(tmpdir)
            self._write_settings(tmpdir, extra="env_file: 42\n")
            exit_code = self._run_dry_run()
            self.assertEqual(exit_code, 0)
            self.assertIn("must be a path or a list", self._stderr.getvalue())


class TestEnvFileReachesDriver(unittest.TestCase):
    """The loaded value reaches the launched driver, and environment still wins."""

    def test_env_file_value_reaches_child_and_environment_section_wins(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            record = os.path.join(tmpdir, "child-env.json")
            driver = os.path.join(tmpdir, "fake-driver.py")
            with open(driver, "w", encoding="utf-8") as f:
                f.write(
                    "#!/usr/bin/env python3\n"
                    "import json, os\n"
                    "with open(os.environ['OUTPUT_FILE'], 'w', encoding='utf-8') as h:\n"
                    "    json.dump({n: os.environ.get(n) for n in "
                    "('WORKSPACE_DATA', 'WORKSPACE_SHARED')}, h)\n"
                )
            os.chmod(driver, 0o700)
            with open(os.path.join(tmpdir, "path.env.local"), "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/data\nWORKSPACE_SHARED=from-file\n")
            settings_dir = os.path.join(tmpdir, ".topsailai")
            os.makedirs(settings_dir, exist_ok=True)
            with open(
                os.path.join(settings_dir, "settings.yaml"), "w", encoding="utf-8"
            ) as f:
                f.write(f"ai_agent_driver: {driver!r}\n")
                f.write('workspace: "."\n')
                f.write("context:\n  _: []\n")
                f.write("environment:\n")
                f.write("  _:\n")
                f.write(f"    OUTPUT_FILE: {record!r}\n")
                f.write("    WORKSPACE_SHARED: from-environment\n")
                f.write('env_file: "path.env.local"\n')

            original_dir = os.getcwd()
            original_argv = sys.argv
            try:
                os.chdir(tmpdir)
                sys.argv = ["topsailai_launch_agent.py", "--subprocess"]
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("WORKSPACE_DATA", None)
                    os.environ.pop("WORKSPACE_SHARED", None)
                    with open(os.devnull, "r", encoding="utf-8") as stdin:
                        with mock.patch.object(launcher.sys, "stdin", stdin):
                            with self.assertRaises(SystemExit) as cm:
                                launcher.main()
                self.assertEqual(cm.exception.code, 0)
            finally:
                os.chdir(original_dir)
                sys.argv = original_argv

            with open(record, "r", encoding="utf-8") as f:
                observed = json.load(f)
            self.assertEqual(observed["WORKSPACE_DATA"], "/data")
            self.assertEqual(observed["WORKSPACE_SHARED"], "from-environment")


class TestEnvFileOnScanPath(unittest.TestCase):
    """The --scan path honors env_file like it honors self_environs."""

    def test_scan_path_loads_env_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "path.env.local"), "w", encoding="utf-8") as f:
                f.write("WORKSPACE_DATA=/data\n")
            settings_dir = os.path.join(tmpdir, ".topsailai")
            os.makedirs(settings_dir, exist_ok=True)
            with open(
                os.path.join(settings_dir, "settings.yaml"), "w", encoding="utf-8"
            ) as f:
                f.write('workspace: "."\n')
                f.write('env_file: "path.env.local"\n')

            original_dir = os.getcwd()
            original_argv = sys.argv
            try:
                os.chdir(tmpdir)
                sys.argv = ["topsailai_launch_agent.py", "--scan", tmpdir]
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("WORKSPACE_DATA", None)
                    with mock.patch("sys.stdout", StringIO()):
                        launcher.main()
                    self.assertEqual(os.environ.get("WORKSPACE_DATA"), "/data")
            finally:
                os.chdir(original_dir)
                sys.argv = original_argv


if __name__ == "__main__":
    unittest.main()
