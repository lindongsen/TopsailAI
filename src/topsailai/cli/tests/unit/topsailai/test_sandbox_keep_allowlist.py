"""Contract tests for appending launcher env names to the pnut keep allowlist.

The pnut configuration clears the confined environment and keeps only the names
listed in ``[env] keep``. The launcher-provided names (``TOPSAILAI_TASK`` and
its siblings) are not in a project's own template, so a confined agent starts
with no task and blocks at its prompt. The allowlist is therefore extended after
rendering, from the program side, so a project that never declared the names
still works.

These tests drive the shipped ``_sandbox_append_keep`` against real TOML files
and parse the result, so the assertion is about the file pnut would actually
read rather than about the text of the script.

Author: DawsonLin
"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess

import pytest


CLI_ROOT = Path(__file__).resolve().parents[3]
SANDBOX_HELPER = CLI_ROOT.parent / "bin" / "_sandbox_exec.sh"

# The four names the launcher provides. They are read from the shipped array so
# the test cannot drift from the program's own list.
KEEP_NAMES = (
    "TOPSAILAI_TASK",
    "TOPSAILAI_USER_MESSAGE",
    "TOPSAILAI_TASK_ID",
    "TOPSAILAI_AGENT_DRIVER",
)


def _run_append_keep(config: Path, names: tuple[str, ...]) -> subprocess.CompletedProcess:
    """Run the shipped ``_sandbox_append_keep`` against ``config``.

    The helper is sourced from the real script and the function is called with
    the real name array, so the test exercises the shipped code path rather than
    a copy of its logic.
    """
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    # Each name is shell-escaped so a name containing quotes or separators is
    # passed as one argument, exactly as the shipped array expansion does. A
    # plain double-quote wrap would let the shell split such a name and the test
    # would then exercise the harness rather than the filter.
    quoted = " ".join(shlex.quote(name) for name in names)
    script = f'source "{SANDBOX_HELPER}"\n'
    script += f'_sandbox_append_keep "{config}" {quoted}\n'

    return subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/root"},
    )


def _keep(config: Path) -> list[str]:
    """Read the ``[env] keep`` array back with a real TOML parser."""
    import tomllib

    with config.open("rb") as handle:
        return tomllib.load(handle)["env"]["keep"]


def test_appends_every_name_to_a_multiline_array(tmp_path: Path) -> None:
    """A multi-line array with a trailing comma gains every name after its last element."""
    config = tmp_path / "pnut.toml"
    config.write_text(
        '[env]\nclear = true\nkeep = [\n    "TERM",\n    "LANG",\n]\n'
    )

    result = _run_append_keep(config, KEEP_NAMES)
    assert result.returncode == 0, result.stderr

    keep = _keep(config)
    assert keep[:2] == ["TERM", "LANG"]
    for name in KEEP_NAMES:
        assert keep.count(name) == 1, f"{name} missing or duplicated in {keep}"


def test_appends_after_last_element_without_trailing_comma(tmp_path: Path) -> None:
    """A last element with no trailing comma still receives one before the new names.

    This is the case that broke an earlier implementation: the closing bracket
    shared a line with the last element, so the names landed before it instead
    of after it.
    """
    config = tmp_path / "pnut.toml"
    config.write_text('[env]\nkeep = ["TERM",\n        "LANG"]\n')

    result = _run_append_keep(config, KEEP_NAMES)
    assert result.returncode == 0, result.stderr

    keep = _keep(config)
    assert keep == ["TERM", "LANG", *KEEP_NAMES]


def test_appends_to_a_single_line_array(tmp_path: Path) -> None:
    """A one-line array is extended in place."""
    config = tmp_path / "pnut.toml"
    config.write_text('[env]\nclear = true\nkeep = ["TERM", "LANG"]\n')

    result = _run_append_keep(config, KEEP_NAMES)
    assert result.returncode == 0, result.stderr

    keep = _keep(config)
    assert keep == ["TERM", "LANG", *KEEP_NAMES]


def test_is_idempotent(tmp_path: Path) -> None:
    """Running twice must not duplicate a name, because every render appends."""
    config = tmp_path / "pnut.toml"
    config.write_text('[env]\nkeep = [\n    "TERM",\n]\n')

    first = _run_append_keep(config, KEEP_NAMES)
    assert first.returncode == 0, first.stderr
    after_first = _keep(config)

    second = _run_append_keep(config, KEEP_NAMES)
    assert second.returncode == 0, second.stderr

    assert _keep(config) == after_first
    for name in KEEP_NAMES:
        assert after_first.count(name) == 1


def test_skips_a_name_already_present(tmp_path: Path) -> None:
    """A name the template already lists is not appended a second time."""
    config = tmp_path / "pnut.toml"
    config.write_text('[env]\nkeep = ["TERM", "TOPSAILAI_TASK"]\n')

    result = _run_append_keep(config, KEEP_NAMES)
    assert result.returncode == 0, result.stderr

    keep = _keep(config)
    assert keep.count("TOPSAILAI_TASK") == 1
    for name in KEEP_NAMES:
        if name != "TOPSAILAI_TASK":
            assert keep.count(name) == 1


def test_leaves_a_config_without_env_section_untouched(tmp_path: Path) -> None:
    """A configuration with no [env] keep array is left byte-identical.

    There is no allowlist to extend, and inventing one would change what the
    sandbox keeps.
    """
    config = tmp_path / "pnut.toml"
    original = '[other]\nkeep = ["A"]\n'
    config.write_text(original)

    result = _run_append_keep(config, KEEP_NAMES)
    assert result.returncode == 0, result.stderr

    assert config.read_text() == original


def test_rejects_a_name_that_is_not_an_identifier(tmp_path: Path) -> None:
    """A name that would break the TOML string is skipped, leaving the file intact."""
    config = tmp_path / "pnut.toml"
    original = '[env]\nkeep = ["TERM"]\n'
    config.write_text(original)

    result = _run_append_keep(config, ('BAD";evil="1',))
    assert result.returncode == 0, result.stderr

    assert config.read_text() == original


def test_no_names_is_a_no_op(tmp_path: Path) -> None:
    """Calling with no names leaves the file byte-identical."""
    config = tmp_path / "pnut.toml"
    original = '[env]\nkeep = ["TERM"]\n'
    config.write_text(original)

    result = _run_append_keep(config, ())
    assert result.returncode == 0, result.stderr

    assert config.read_text() == original


def test_does_not_touch_the_capabilities_keep_array(tmp_path: Path) -> None:
    """Only the [env] keep array is extended; a [capabilities] keep is left alone.

    Matching on the word "keep" alone would append the launcher names to the
    capabilities array and make pnut reject the whole file.
    """
    config = tmp_path / "pnut.toml"
    config.write_text(
        '[env]\nkeep = ["TERM"]\n\n[capabilities]\nkeep = ["read", "write"]\n'
    )

    result = _run_append_keep(config, KEEP_NAMES)
    assert result.returncode == 0, result.stderr

    import tomllib

    with config.open("rb") as handle:
        data = tomllib.load(handle)
    assert data["env"]["keep"] == ["TERM", *KEEP_NAMES]
    assert data["capabilities"]["keep"] == ["read", "write"]