#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the launch memory gate in topsailai_launch_agent.

The gate refuses an agent launch when the memory available for new work is
below a floor (300 MiB by default, configurable through
``TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB``). Context-only output and the
dry-run preview return before the gate, so inspecting what would be launched is
never refused.

Author: DawsonLin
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
from cli_topsailai import launch_memory_gate as gate

_ENV_KEY = gate.MIN_AVAILABLE_MEMORY_ENV
_MIB = 1024 * 1024


def _write_settings(workspace, driver="/bin/true"):
    """Write a minimal settings.yaml into ``workspace``."""
    settings_dir = os.path.join(workspace, ".topsailai")
    os.makedirs(settings_dir, exist_ok=True)
    with open(
        os.path.join(settings_dir, "settings.yaml"), "w", encoding="utf-8"
    ) as handle:
        handle.write(f'ai_agent_driver: "{driver}"\n')
        handle.write('workspace: "."\n')
        handle.write("context:\n")
        handle.write("  _: []\n")
        handle.write("environment:\n")
        handle.write("  _: {}\n")


class _EnvMixin(unittest.TestCase):
    """Isolate the gate's environment variable for every test."""

    def setUp(self):
        self._saved = os.environ.pop(_ENV_KEY, None)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(_ENV_KEY, None)
        else:
            os.environ[_ENV_KEY] = self._saved


class TestResolveMinAvailableMemory(_EnvMixin):
    """Verify resolution of TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB."""

    def test_unset_returns_default_300_mib(self):
        self.assertEqual(
            gate.resolve_min_available_memory_bytes(),
            gate.DEFAULT_MIN_AVAILABLE_MEMORY_MB * _MIB,
        )
        self.assertEqual(gate.DEFAULT_MIN_AVAILABLE_MEMORY_MB, 300)

    def test_valid_value_is_converted_to_bytes(self):
        os.environ[_ENV_KEY] = "512"
        self.assertEqual(gate.resolve_min_available_memory_bytes(), 512 * _MIB)

    def test_zero_disables_the_gate(self):
        os.environ[_ENV_KEY] = "0"
        self.assertEqual(gate.resolve_min_available_memory_bytes(), 0)

    def test_invalid_value_warns_and_uses_default(self):
        os.environ[_ENV_KEY] = "abc"
        err = StringIO()
        with mock.patch.object(sys, "stderr", err):
            result = gate.resolve_min_available_memory_bytes()
        self.assertEqual(result, 300 * _MIB)
        self.assertIn("Invalid", err.getvalue())

    def test_negative_value_warns_and_uses_default(self):
        os.environ[_ENV_KEY] = "-5"
        err = StringIO()
        with mock.patch.object(sys, "stderr", err):
            result = gate.resolve_min_available_memory_bytes()
        self.assertEqual(result, 300 * _MIB)
        self.assertIn("negative", err.getvalue())


class TestReadAvailableMemory(unittest.TestCase):
    """Verify the measurement source and its fallback."""

    def test_reads_mem_available_from_meminfo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "meminfo")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("MemTotal:       16000000 kB\n")
                handle.write("MemAvailable:    1200000 kB\n")
            available, source = gate.read_available_memory_bytes(path)
        self.assertEqual(available, 1200000 * 1024)
        self.assertEqual(source, path)

    def test_missing_meminfo_falls_back_to_psutil(self):
        with mock.patch.object(gate, "_read_psutil_available", return_value=42):
            available, source = gate.read_available_memory_bytes(
                "/nonexistent/meminfo"
            )
        self.assertEqual(available, 42)
        self.assertEqual(source, "psutil")

    def test_no_source_returns_none(self):
        with mock.patch.object(gate, "_read_psutil_available", return_value=None):
            available, source = gate.read_available_memory_bytes(
                "/nonexistent/meminfo"
            )
        self.assertIsNone(available)
        self.assertIsNone(source)


class TestCheckLaunchMemory(_EnvMixin):
    """Verify the gate decision and its refusal text."""

    def test_below_threshold_returns_refusal_with_measured_value(self):
        with mock.patch.object(
            gate, "read_available_memory_bytes", return_value=(100 * _MIB, "/proc/meminfo")
        ):
            refusal = gate.check_launch_memory()
        self.assertIsNotNone(refusal)
        self.assertIn("100.0M", refusal)
        self.assertIn("300.0M", refusal)
        self.assertIn("/proc/meminfo", refusal)
        self.assertIn(_ENV_KEY, refusal)

    def test_above_threshold_allows_the_launch(self):
        with mock.patch.object(
            gate, "read_available_memory_bytes", return_value=(500 * _MIB, "/proc/meminfo")
        ):
            self.assertIsNone(gate.check_launch_memory())

    def test_exactly_at_threshold_allows_the_launch(self):
        with mock.patch.object(
            gate, "read_available_memory_bytes", return_value=(300 * _MIB, "/proc/meminfo")
        ):
            self.assertIsNone(gate.check_launch_memory())

    def test_disabled_gate_skips_the_measurement(self):
        os.environ[_ENV_KEY] = "0"
        with mock.patch.object(
            gate, "read_available_memory_bytes", side_effect=AssertionError("measured")
        ):
            self.assertIsNone(gate.check_launch_memory())

    def test_unmeasurable_memory_warns_and_allows_the_launch(self):
        with mock.patch.object(
            gate, "read_available_memory_bytes", return_value=(None, None)
        ):
            err = StringIO()
            with mock.patch.object(sys, "stderr", err):
                self.assertIsNone(gate.check_launch_memory())
        self.assertIn("could not measure available memory", err.getvalue())


class TestLauncherGate(_EnvMixin):
    """Verify the gate sits on the launch path only."""

    def setUp(self):
        super().setUp()
        self._original_dir = os.getcwd()
        self._original_argv = sys.argv
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = self._tmp.name
        os.chdir(self.workspace)
        _write_settings(self.workspace)

    def tearDown(self):
        os.chdir(self._original_dir)
        sys.argv = self._original_argv
        self._tmp.cleanup()
        super().tearDown()

    def _run_main(self, argv, available_bytes):
        """Run main() with a fixed available-memory measurement.

        A path that returns instead of exiting reports exit code ``0``.
        """
        stdout = StringIO()
        stderr = StringIO()
        sys.argv = argv
        with mock.patch.object(
            gate, "read_available_memory_bytes", return_value=(available_bytes, "/proc/meminfo")
        ), mock.patch.object(
            launcher, "_scan_workspace_files", return_value=""
        ), mock.patch.object(
            launcher, "_reset_tmp_dir"
        ), mock.patch.object(
            launcher, "_ensure_session_id"
        ), mock.patch.object(
            launcher.subprocess, "run", return_value=SimpleNamespace(returncode=0)
        ) as run, mock.patch.object(
            launcher.os, "system", return_value=0
        ) as system, mock.patch("sys.stdout", stdout), mock.patch(
            "sys.stderr", stderr
        ):
            try:
                launcher.main()
                code = 0
            except SystemExit as raised:
                code = raised.code
        return code, stdout.getvalue(), stderr.getvalue(), run, system

    def test_below_threshold_refuses_the_launch(self):
        code, _, err, run, system = self._run_main(
            ["topsailai_launch_agent.py", "--subprocess"], 100 * _MIB
        )
        self.assertEqual(code, 1)
        self.assertIn("refusing to launch", err)
        self.assertIn("100.0M", err)
        self.assertIn("300.0M", err)
        run.assert_not_called()
        system.assert_not_called()

    def test_above_threshold_proceeds_to_launch(self):
        code, _, err, run, _ = self._run_main(
            ["topsailai_launch_agent.py", "--subprocess"], 500 * _MIB
        )
        self.assertEqual(code, 0)
        self.assertNotIn("refusing to launch", err)
        run.assert_called_once()

    def test_print_context_is_not_gated(self):
        code, out, err, run, system = self._run_main(
            ["topsailai_launch_agent.py", "--print-context"], 1 * _MIB
        )
        self.assertEqual(code, 0)
        self.assertNotIn("refusing to launch", err)
        run.assert_not_called()
        system.assert_not_called()

    def test_dry_run_is_not_gated(self):
        code, out, err, run, system = self._run_main(
            ["topsailai_launch_agent.py", "--dry-run"], 1 * _MIB
        )
        self.assertEqual(code, 0)
        self.assertIn("Dry Run Mode", out)
        self.assertNotIn("refusing to launch", err)
        run.assert_not_called()
        system.assert_not_called()


if __name__ == "__main__":
    unittest.main()
