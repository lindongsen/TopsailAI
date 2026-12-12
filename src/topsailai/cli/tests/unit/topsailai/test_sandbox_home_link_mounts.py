"""Contract tests for the sandbox first-level home link mounts.

The agent home is mounted, so a first-level symlink such as
``{TOPSAILAI_HOME}/memory`` is visible in the sandbox, but a link whose target
lives outside every mount dangles. A dangling link is not an error to its
consumer: ``os.path.isdir()`` returns ``False`` and the caller skips the entry
silently, so the agent runs against an empty directory and nothing reports why.

The remedy is to mount each directory link's target at the target's own path, so
the link that already exists in the sandbox resolves through it. These tests pin
that rule, the first-level-only scope, the exclusion of file links, the
resolution of a relative target, and the writable mode the memory directory
needs.

Author: DawsonLin
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest


CLI_ROOT = Path(__file__).resolve().parents[3]
SANDBOX_HELPER = CLI_ROOT.parent / "bin" / "_sandbox_exec.sh"

# The three paths the mount filter refuses to bind over. They stand for the
# repository, the workspace and the virtualenv, which are already mounted
# writable, so a second bind on one of them would replace its permission.
REPO = "/repo"
WS = "/ws"
VENV = "/venv"


def _mounts(text: str) -> list[dict[str, str]]:
    """Parse rendered TOML into a list of mount entries."""
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "[[mount]]":
            if current:
                entries.append(current)
            current = {}
            continue
        if "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        current[key.strip()] = value.strip().strip('"')
    if current:
        entries.append(current)
    return entries


def _render(tmp_path: Path, home: Path) -> list[dict[str, str]]:
    """Run the home-link appender and return the resulting mount entries.

    The home mount is seeded because the real template always mounts the home
    writable, and that mount is what makes the link files visible in the first
    place.
    """
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    output = tmp_path / "pnut.toml"
    output.write_text(
        f'[[mount]]\ntype = "bind"\nsrc = "{home}"\ndst = "{home}"\n'
        "read_only = false\n",
        encoding="utf-8",
    )

    script = (
        f'source "{SANDBOX_HELPER}"\n'
        f'TOPSAILAI_HOME="{home}"\n'
        f'_sandbox_append_home_link_mounts "{output}" "{REPO}" "{WS}" "{VENV}"\n'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return _mounts(output.read_text(encoding="utf-8"))


def _appended(entries: list[dict[str, str]], home: Path) -> list[dict[str, str]]:
    """Return the entries appended after the seeded home mount."""
    return [entry for entry in entries if entry.get("dst") != str(home)]


def test_directory_link_target_is_mounted_at_its_own_path(tmp_path: Path) -> None:
    """A directory link's target is bound at the target's own path.

    The link file is already visible through the writable home mount, so binding
    the target at its own path is enough: the link then resolves to a real
    directory instead of dangling. Binding the link path instead would fail,
    because pnut refuses a bind whose destination is itself a symlink.
    """
    home = tmp_path / "home"
    home.mkdir()
    shared = tmp_path / "shared" / "memory"
    shared.mkdir(parents=True)
    os.symlink(shared, home / "memory")

    appended = _appended(_render(tmp_path, home), home)

    assert [entry["dst"] for entry in appended] == [str(shared)]
    assert appended[0]["src"] == str(shared)


def test_directory_link_mount_is_writable(tmp_path: Path) -> None:
    """The memory directory is written by the memory tool, so it must be writable.

    A read-only bind would make every memory write fail, which is a worse
    outcome than the dangling link it replaces.
    """
    home = tmp_path / "home"
    home.mkdir()
    shared = tmp_path / "shared" / "memory"
    shared.mkdir(parents=True)
    os.symlink(shared, home / "memory")

    appended = _appended(_render(tmp_path, home), home)

    assert appended[0]["read_only"] == "false"


def test_file_link_is_skipped(tmp_path: Path) -> None:
    """A link to a file needs no mount and must not be bound.

    Binding a file target would shadow the real file, and the file is already
    reachable through the home mount.
    """
    home = tmp_path / "home"
    home.mkdir()
    target = tmp_path / "shared" / "env_template"
    target.parent.mkdir(parents=True)
    target.write_text("X=1\n", encoding="utf-8")
    os.symlink(target, home / ".env")

    appended = _appended(_render(tmp_path, home), home)

    assert appended == []


def test_relative_target_resolves_against_the_link_directory(tmp_path: Path) -> None:
    """A link may name its target relative to itself, so it must be resolved.

    The target is outside the home, which is the case that needs a mount. A
    relative target that stays inside the home is already visible through the
    home mount and is skipped by the coverage rule instead.
    """
    home = tmp_path / "home"
    home.mkdir()
    shared = tmp_path / "shared" / "approval"
    shared.mkdir(parents=True)
    os.symlink("../shared/approval", home / "approval_dir")

    appended = _appended(_render(tmp_path, home), home)

    assert [entry["dst"] for entry in appended] == [str(shared)]


def test_real_directory_is_skipped(tmp_path: Path) -> None:
    """A real directory is already visible through the home mount."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "log").mkdir()

    appended = _appended(_render(tmp_path, home), home)

    assert appended == []


def test_second_level_link_is_not_scanned(tmp_path: Path) -> None:
    """Only the first level is scanned, so a nested link contributes nothing.

    A deeper link belongs to the consumer that owns that subtree, and the skill
    roots already have their own appender.
    """
    home = tmp_path / "home"
    home.mkdir()
    outer = tmp_path / "shared" / "outer"
    outer.mkdir(parents=True)
    nested = tmp_path / "shared" / "nested"
    nested.mkdir(parents=True)
    os.symlink(nested, outer / "inner")
    os.symlink(outer, home / "outer")

    appended = _appended(_render(tmp_path, home), home)

    assert [entry["dst"] for entry in appended] == [str(outer)]


def test_absent_home_contributes_nothing(tmp_path: Path) -> None:
    """A host with no home directory renders no extra mount."""
    home = tmp_path / "missing"

    appended = _appended(_render(tmp_path, home), home)

    assert appended == []


def test_target_inside_an_existing_mount_is_skipped(tmp_path: Path) -> None:
    """A target already visible through a mount needs no second bind.

    A second bind on the same path would replace one permission with the other
    depending on order.
    """
    home = tmp_path / "home"
    home.mkdir()
    shared = tmp_path / "shared" / "memory"
    shared.mkdir(parents=True)
    os.symlink(shared, home / "memory")

    output = tmp_path / "pnut.toml"
    output.write_text(
        f'[[mount]]\ntype = "bind"\nsrc = "{home}"\ndst = "{home}"\n'
        "read_only = false\n"
        f'[[mount]]\ntype = "bind"\nsrc = "{shared}"\ndst = "{shared}"\n'
        "read_only = false\n",
        encoding="utf-8",
    )
    script = (
        f'source "{SANDBOX_HELPER}"\n'
        f'TOPSAILAI_HOME="{home}"\n'
        f'_sandbox_append_home_link_mounts "{output}" "{REPO}" "{WS}" "{VENV}"\n'
    )
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    entries = _mounts(output.read_text(encoding="utf-8"))
    assert [entry["dst"] for entry in entries] == [str(home), str(shared)]
