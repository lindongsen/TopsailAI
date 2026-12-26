"""Contract tests for the pnut keep allowlist extension.

The pnut configuration clears the confined environment and keeps only the names
listed in ``[env] keep``. The launcher-provided names (``TOPSAILAI_TASK`` and
its siblings) are not in a project's own template, so a confined agent starts
with no task and blocks at its prompt. The allowlist is therefore extended after
rendering, from the program side, so a project that never declared the names
still works.

The names are discovered from the environment rather than kept in a hand-written
list: a list is a second copy of a contract the launcher owns, and a name the
launcher adds but the list omits fails silently. The discovery must exclude the
``TOPSAILAI_SANDBOX_*`` control plane, because ``TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT``
carries the whole confinement configuration and forwarding it would hand the
confined process its own policy.

These tests drive the shipped ``_sandbox_discover_keep_names`` and
``_sandbox_append_keep`` against real TOML files and parse the result, so the
assertion is about the file pnut would actually read rather than about the text
of the script.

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

# Representative launcher-provided names, used as the argument list for the
# append tests. The shipped code no longer keeps a hand-written list; these are
# simply the names the launcher is known to provide, so the append tests exercise
# a realistic multi-name input.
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


def _run_discover(env: dict[str, str]) -> list[str]:
    """Run the shipped ``_sandbox_discover_keep_names`` with a controlled environment.

    The helper is sourced from the real script and the function is called with
    the given environment, so the test exercises the shipped discovery logic
    rather than a copy of it. The environment is built from scratch so the
    result depends only on the names the test sets.
    """
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    script = f'source "{SANDBOX_HELPER}"\n'
    script += "_sandbox_discover_keep_names\n"

    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    return [line for line in result.stdout.splitlines() if line]


def test_discovery_emits_only_topsailai_prefixed_names() -> None:
    """Only ``TOPSAILAI_*`` names are discovered; foreign names are ignored."""
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/root",
        "TOPSAILAI_TASK": "do the thing",
        "TOPSAILAI_AGENT_DRIVER": "topsailai_agent_chats",
        "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST": '{"version":1,"names":[]}',
        "NOT_TOPSAILAI": "no",
        "PATH_EXTRA": "yes",
    }

    names = _run_discover(env)

    assert "TOPSAILAI_TASK" in names
    assert "TOPSAILAI_AGENT_DRIVER" in names
    assert "TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST" in names
    assert "NOT_TOPSAILAI" not in names
    assert "PATH_EXTRA" not in names
    assert "PATH" not in names
    assert "HOME" not in names


def test_discovery_excludes_the_sandbox_control_plane() -> None:
    """``TOPSAILAI_SANDBOX_*`` names are never discovered, even though they match the prefix.

    ``TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT`` carries the whole confinement
    configuration; forwarding it would hand the confined process its own policy.
    """
    env = {
        "PATH": "/usr/bin:/bin",
        "TOPSAILAI_TASK": "do the thing",
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[env]\nsecret = 1\n",
        "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": "/tmp/x.toml",
        "TOPSAILAI_SANDBOX_ACTIVE": "1",
        "TOPSAILAI_SANDBOX_MOUNTS": "a:b",
    }

    names = _run_discover(env)

    assert "TOPSAILAI_TASK" in names
    for leaked in (
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT",
        "TOPSAILAI_SANDBOX_PNUT_TOML_FILE",
        "TOPSAILAI_SANDBOX_ACTIVE",
        "TOPSAILAI_SANDBOX_MOUNTS",
    ):
        assert leaked not in names, f"{leaked} leaked into the keep allowlist"


def test_discovery_skips_names_that_are_not_identifiers() -> None:
    """A ``TOPSAILAI_`` name that is not a valid identifier is skipped.

    Such a name would break the TOML string when appended, so discovery must
    not emit it. A dash is a legal environment-variable name but not a legal
    shell identifier, so it exercises the filter without needing a name that
    ``execve`` would reject.
    """
    env = {
        "PATH": "/usr/bin:/bin",
        "TOPSAILAI_TASK": "ok",
        "TOPSAILAI_BAD-NAME": "x",
    }

    names = _run_discover(env)

    assert "TOPSAILAI_TASK" in names
    assert not any("-" in name or '"' in name or "=" in name for name in names)


def test_discovery_with_no_topsailai_names_is_empty() -> None:
    """An environment with no ``TOPSAILAI_*`` name yields no output."""
    env = {"PATH": "/usr/bin:/bin", "HOME": "/root", "LANG": "C"}

    assert _run_discover(env) == []


def test_discovery_then_append_passes_a_new_launcher_var_through(tmp_path: Path) -> None:
    """End to end: a discovered name lands in the rendered keep allowlist.

    This is the contract the whole change exists for: a variable the launcher
    sets is passed to the confined agent without anyone editing a list or a
    project template.
    """
    config = tmp_path / "pnut.toml"
    config.write_text('[env]\nclear = true\nkeep = [\n    "TERM",\n]\n')

    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/root",
        "TOPSAILAI_TASK": "do the thing",
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "secret",
    }
    quoted = " ".join(shlex.quote(name) for name in _run_discover(env))
    script = f'source "{SANDBOX_HELPER}"\n'
    script += f'_sandbox_append_keep "{config}" {quoted}\n'

    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr

    keep = _keep(config)
    assert "TOPSAILAI_TASK" in keep
    assert not any(name.startswith("TOPSAILAI_SANDBOX_") for name in keep)
