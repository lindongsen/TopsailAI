"""Contract tests for the sandbox skill mounts.

A skill root is a directory of symlinks whose targets usually live outside every
mount. The home itself is mounted, so the link files are visible in the sandbox
but each link dangles, and a dangling link is not an error to the skill loader:
``os.path.isdir()`` returns ``False`` and ``list_skills()`` skips the entry
silently. The agent then starts with no skills and nothing reports why.

The remedy is to mount each link target at its own path, so the link that already
exists in the sandbox resolves through it. These tests pin that rule, the
following of a multi-hop chain, the refusal to bind the skill root itself, and
the read-only mode of every skill mount.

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
# writable, so a second read-only bind on one of them would make it unwritable.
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


def _render(
    tmp_path: Path,
    home: Path,
    *,
    seed_home_mount: bool = True,
    extra_mounts: tuple[tuple[str, str, bool], ...] = (),
) -> list[dict[str, str]]:
    """Run the skill-mount appender and return the resulting mount entries.

    ``seed_home_mount`` reproduces the real template, which always mounts the
    home writable. Without it the skill root itself would be a candidate, which
    is a state the product never renders.
    """
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    output = tmp_path / "pnut.toml"
    seeded: list[str] = []
    if seed_home_mount:
        seeded.append(
            f'[[mount]]\ntype = "bind"\nsrc = "{home}"\ndst = "{home}"\n'
            "read_only = false\n"
        )
    for src, dst, read_only in extra_mounts:
        seeded.append(
            f'[[mount]]\ntype = "bind"\nsrc = "{src}"\ndst = "{dst}"\n'
            f"read_only = {'true' if read_only else 'false'}\n"
        )
    output.write_text("\n".join(seeded), encoding="utf-8")

    script = (
        f'source "{SANDBOX_HELPER}"\n'
        f'TOPSAILAI_HOME="{home}"\n'
        f'_sandbox_append_skill_mounts "{output}" "{REPO}" "{WS}" "{VENV}"\n'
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


def _destinations(entries: list[dict[str, str]]) -> list[str]:
    """Return the destination of every mount entry."""
    return [entry.get("dst", "") for entry in entries]


def _make_skill_root(home: Path, name: str = "skill") -> Path:
    """Create a skill root directory under the home and return it."""
    root = home / name
    root.mkdir(parents=True)
    return root


def test_link_target_is_mounted_at_its_own_path(tmp_path: Path) -> None:
    """The target is bound at the target's path, so the existing link resolves.

    The link file is already visible through the writable home mount, so binding
    the target at its own path is enough: the link then resolves to a real
    directory instead of dangling. Binding the link path instead would fail,
    because pnut refuses a bind whose destination is itself a symlink.
    """
    home = tmp_path / "home"
    root = _make_skill_root(home)
    shared = tmp_path / "shared" / "skills-dev"
    shared.mkdir(parents=True)
    os.symlink(shared, root / "skills-dev")

    entries = _render(tmp_path, home)

    by_dst = {entry["dst"]: entry for entry in entries}
    target = str(shared.resolve())
    assert target in by_dst, _destinations(entries)
    assert by_dst[target]["src"] == target
    assert by_dst[target]["read_only"] == "true"
    # The link path is never a destination, because it is a symlink.
    assert str(root / "skills-dev") not in by_dst, _destinations(entries)


def test_skill_root_itself_is_not_bound(tmp_path: Path) -> None:
    """The root is already visible through the writable home mount.

    A read-only bind on the root would make skill installation fail, because
    installing a skill writes a new directory under it.
    """
    home = tmp_path / "home"
    root = _make_skill_root(home)
    shared = tmp_path / "shared"
    shared.mkdir()
    os.symlink(shared, root / "one")

    entries = _render(tmp_path, home)

    assert str(root) not in _destinations(entries)


def test_nested_link_chain_is_followed_to_the_end(tmp_path: Path) -> None:
    """A link inside a linked directory is followed too.

    The chain does not stop at the first hop: a shared skills tree contains its
    own links, and a one-level resolution leaves them dangling. Measured on a
    real host, a one-level resolution recovered 9 of 10 skills.
    """
    home = tmp_path / "home"
    root = _make_skill_root(home)
    first = tmp_path / "first"
    first.mkdir()
    second = tmp_path / "second"
    second.mkdir()
    os.symlink(second, first / "inner")
    os.symlink(first, root / "outer")

    entries = _render(tmp_path, home)

    destinations = _destinations(entries)
    assert str(first.resolve()) in destinations, destinations
    assert str(second.resolve()) in destinations, destinations


def test_dangling_link_is_skipped_without_failing(tmp_path: Path) -> None:
    """A link whose target is absent contributes nothing and does not abort.

    A stale link is a normal state on a host whose shared tree moved, so it must
    not turn a render into a failure.
    """
    home = tmp_path / "home"
    root = _make_skill_root(home)
    os.symlink(tmp_path / "does-not-exist", root / "stale")

    entries = _render(tmp_path, home)

    assert _destinations(entries) == [str(home)]


def test_both_skill_roots_are_scanned(tmp_path: Path) -> None:
    """The loader treats ``skill`` and ``skills`` as discovery roots."""
    home = tmp_path / "home"
    _make_skill_root(home, "skill")
    plural = _make_skill_root(home, "skills")
    shared = tmp_path / "shared"
    shared.mkdir()
    os.symlink(shared, plural / "one")

    entries = _render(tmp_path, home)

    assert str(shared.resolve()) in _destinations(entries)


def test_absent_skill_root_adds_nothing(tmp_path: Path) -> None:
    """A host with no skill directories renders exactly what it had before."""
    home = tmp_path / "home"
    home.mkdir()

    entries = _render(tmp_path, home)

    assert _destinations(entries) == [str(home)]


def test_destination_already_covered_is_not_bound_again(tmp_path: Path) -> None:
    """A target inside an existing mount needs no second bind.

    A second bind would replace the existing permission depending on order, so
    the entry is skipped rather than duplicated.
    """
    home = tmp_path / "home"
    root = _make_skill_root(home)
    covered = root / "covered"
    covered.mkdir()
    shared = tmp_path / "shared"
    shared.mkdir()
    os.symlink(shared, covered / "one")

    entries = _render(
        tmp_path,
        home,
        extra_mounts=((str(covered), str(covered), True),),
    )

    destinations = _destinations(entries)
    assert destinations.count(str(covered)) == 1, destinations
    assert str(shared.resolve()) not in destinations, destinations


def test_intermediate_link_outside_every_mount_is_made_reachable(
    tmp_path: Path,
) -> None:
    """A target path whose own component is a link needs that component bound.

    This is the shape that recovered the last skill on a real host: the target
    path contains a component that is itself a link to another link, and the
    final hop is a real directory. Binding only the final target leaves the
    intermediate link dangling, so the intermediate component is bound at its
    own path first.
    """
    home = tmp_path / "home"
    root = _make_skill_root(home)
    mounted = tmp_path / "mounted"
    mounted.mkdir()
    realroot = tmp_path / "realroot"
    (realroot / "alias" / "sub").mkdir(parents=True)
    chain = tmp_path / "chain"
    os.symlink(realroot, chain)
    os.symlink(chain / "alias", mounted / "alias")
    os.symlink(mounted / "alias" / "sub", root / "one")

    entries = _render(
        tmp_path,
        home,
        extra_mounts=((str(mounted), str(mounted), False),),
    )

    by_dst = {entry["dst"]: entry for entry in entries}
    # The intermediate link is bound at its own path, pointing at the real
    # directory it names, so the final destination resolves through it.
    assert str(chain) in by_dst, _destinations(entries)
    assert by_dst[str(chain)]["src"] == str(realroot.resolve())
    assert str(mounted / "alias" / "sub") in by_dst, _destinations(entries)


def test_every_skill_mount_is_read_only(tmp_path: Path) -> None:
    """A writable bind on a shared skills tree would let one project rewrite it."""
    home = tmp_path / "home"
    root = _make_skill_root(home)
    shared = tmp_path / "shared"
    shared.mkdir()
    os.symlink(shared, root / "one")

    entries = _render(tmp_path, home)

    skill_entries = [entry for entry in entries if entry["dst"] != str(home)]
    assert skill_entries, _destinations(entries)
    assert all(entry["read_only"] == "true" for entry in skill_entries)


def test_mount_never_targets_the_workspace_or_its_ancestor(tmp_path: Path) -> None:
    """A read-only bind above the writable workspace would make it unwritable."""
    home = tmp_path / "home"
    root = _make_skill_root(home)
    os.symlink(WS, root / "workspace-link")

    entries = _render(tmp_path, home)

    destinations = _destinations(entries)
    assert WS not in destinations, destinations
    assert str(root / "workspace-link") not in destinations, destinations
