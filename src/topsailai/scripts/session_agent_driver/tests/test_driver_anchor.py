"""Tests for the driver's self-location anchor and the compiled reaper dispatch.

A compiled entry embeds a *relative* ``__file__``, which resolves against the
current working directory. The launcher starts the driver from
``{TOPSAILAI_HOME}``, so a relative anchor computes wrong package roots and the
entry dies with ``ModuleNotFoundError``. These tests pin the anchor precedence
and the reaper command shape that make a compiled install work.

Author: DawsonLin
"""

import sys
from pathlib import Path
from unittest import mock

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import driver_reaper as reaper  # noqa: E402
import session_agent_driver as sad  # noqa: E402


@pytest.fixture(autouse=True)
def clean_tracking(monkeypatch):
    """Reset module tracking so tests cannot leak state into each other."""
    monkeypatch.setattr(reaper, "_TRACKED", set())
    monkeypatch.setattr(reaper, "_REGISTERED", False)
    monkeypatch.setenv(reaper.REAPER_ENABLED_ENV, "1")


class TestAnchorPrecedence:
    """An absolute ``__file__`` wins; a relative one defers to ``argv[0]``."""

    def test_absolute_file_wins_over_unrelated_argv0(self, monkeypatch):
        """An importer must resolve to the module, not to the host program.

        Under pytest ``sys.argv[0]`` is the pytest binary, so preferring it
        would make every imported module believe it lives in the venv.
        """
        monkeypatch.setattr(reaper, "__file__", str(SCRIPT_DIR / "driver_reaper.py"))
        monkeypatch.setattr(sys, "argv", ["/usr/local/bin/pytest", "-q"])
        assert reaper._resolve_module_path() == (SCRIPT_DIR / "driver_reaper.py").resolve()

    def test_relative_file_defers_to_absolute_argv0(self, monkeypatch, tmp_path):
        """A compiled entry has a relative ``__file__`` and must use argv0."""
        anchor = tmp_path / "session_agent_driver"
        anchor.write_text("", encoding="utf-8")
        monkeypatch.setattr(reaper, "__file__", "topsailai/scripts/driver_reaper.py")
        monkeypatch.setattr(sys, "argv", [str(anchor), "--reaper"])
        assert reaper._resolve_module_path() == anchor.resolve()

    def test_missing_file_uses_argv0(self, monkeypatch, tmp_path):
        """A frozen runtime may expose no ``__file__`` at all."""
        anchor = tmp_path / "driver_reaper"
        anchor.write_text("", encoding="utf-8")
        monkeypatch.delattr(reaper, "__file__", raising=False)
        monkeypatch.setattr(sys, "argv", [str(anchor)])
        assert reaper._resolve_module_path() == anchor.resolve()
    def test_unusable_anchors_do_not_raise(self, monkeypatch, tmp_path):
        """Neither anchor resolving to a real file must still return a path."""
        monkeypatch.setattr(reaper, "__file__", "does/not/exist.py")
        monkeypatch.setattr(sys, "argv", ["/nonexistent/entry"])
        monkeypatch.chdir(tmp_path)
        resolved = reaper._resolve_module_path()
        assert isinstance(resolved, Path)
        assert resolved.is_absolute()

    def test_entry_anchor_matches_module_path(self):
        """The entry resolves to its own file when imported by a test runner."""
        assert sad._SCRIPT_PATH == Path(sad.__file__).resolve()

    def test_entry_script_dir_is_the_driver_directory(self):
        """``SCRIPT_DIR`` must be the driver directory, not the cwd."""
        assert sad.SCRIPT_DIR == SCRIPT_DIR
        assert (sad.SCRIPT_DIR / "prompts" / "analysis_prompt.md").is_file()

    def test_entry_relative_file_defers_to_absolute_argv0(self, monkeypatch, tmp_path):
        """The entry uses the same precedence as the reaper."""
        anchor = tmp_path / "session_agent_driver"
        anchor.write_text("", encoding="utf-8")
        monkeypatch.setattr(sad, "__file__", "topsailai/scripts/session_agent_driver.py")
        monkeypatch.setattr(sys, "argv", [str(anchor)])
        assert sad._resolve_script_path() == anchor.resolve()


class TestCompiledReaperCommand:
    """The reaper child must be launchable from a compiled entry."""

    def test_source_mode_passes_the_script_path(self, tmp_path, monkeypatch):
        monkeypatch.setattr(reaper, "_runtime_is_compiled", lambda: False)
        command = reaper.build_reaper_command(4242, tmp_path, ["sad-a"])
        assert command[0] == sys.executable
        assert command[1] == str(reaper._resolve_module_path())
        assert "--reaper" not in command

    def test_compiled_mode_uses_the_entry_flag(self, tmp_path, monkeypatch):
        """A compiled runtime has no script path to hand to the interpreter.

        Passing one would make the entry receive ``.../driver_reaper.py`` as an
        argument, which argparse rejects with exit status 2.
        """
        monkeypatch.setattr(reaper, "_runtime_is_compiled", lambda: True)
        command = reaper.build_reaper_command(4242, tmp_path, ["sad-a"])
        assert command[0] == sys.executable
        assert command[1] == "--reaper"
        assert command[command.index("--parent-pid") + 1] == "4242"
        assert command[command.index("--home") + 1] == str(tmp_path)

    def test_compiled_mode_never_passes_a_python_path(self, tmp_path, monkeypatch):
        monkeypatch.setattr(reaper, "_runtime_is_compiled", lambda: True)
        command = reaper.build_reaper_command(1, tmp_path, [])
        assert not any(item.endswith(".py") for item in command)

    def test_runtime_is_compiled_detects_non_python_executable(self, monkeypatch):
        """A compiled runtime exposes its own binary as ``sys.executable``."""
        monkeypatch.setattr(sys, "executable", "/opt/topsailai/session_agent_driver")
        assert reaper._runtime_is_compiled() is True

    def test_runtime_is_compiled_rejects_python_executable(self, monkeypatch):
        monkeypatch.setattr(sys, "executable", "/usr/local/bin/python3.13")
        assert reaper._runtime_is_compiled() is False

    def test_runtime_is_compiled_handles_missing_executable(self, monkeypatch):
        monkeypatch.setattr(sys, "executable", "")
        assert reaper._runtime_is_compiled() is False


class TestReaperDispatch:
    """``--reaper`` must reach the reaper instead of argparse."""

    def test_normal_invocation_does_not_dispatch(self):
        assert sad._dispatch_reaper(["--session-id", "sad-a"]) is None

    def test_reaper_flag_dispatches_and_strips_the_flag(self, monkeypatch):
        seen = {}

        def fake_main(argv):
            seen["argv"] = argv
            return 0

        monkeypatch.setattr(reaper, "main", fake_main)
        result = sad._dispatch_reaper(["--reaper", "--parent-pid", "7"])
        assert result == 0
        assert seen["argv"] == ["--parent-pid", "7"]

    def test_reaper_flag_is_removed_only_once(self, monkeypatch):
        seen = {}

        def fake_main(argv):
            seen["argv"] = argv
            return 0

        monkeypatch.setattr(reaper, "main", fake_main)
        sad._dispatch_reaper(["--reaper", "--home", "/tmp"])
        assert seen["argv"].count("--reaper") == 0
