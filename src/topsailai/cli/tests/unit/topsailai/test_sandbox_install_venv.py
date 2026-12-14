"""Contract tests for the sandbox install-root layout values.

The workspace tokens resolve from the project the agent works in, which says
nothing about where the program itself is installed. When the two differ, the
install root's own project root, virtualenv and interpreter store must still be
reported, or the confined process cannot import its own dependencies.

These tests pin the positional contract of the layout function, the walk-up
derivation of the install project root, and the rule that drops a value the
workspace already provides.

Author: DawsonLin
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest


CLI_ROOT = Path(__file__).resolve().parents[3]
SANDBOX_HELPER = CLI_ROOT.parent / "bin" / "_sandbox_exec.sh"

# The layout function prints one value per line, in this order. The count is
# part of the contract: the caller reads the values positionally, so a short
# output would shift the install-root values onto the wrong names.
LAYOUT_FIELDS = (
    "repo",
    "git_dir",
    "git_common",
    "venv",
    "uv_python",
    "install_root",
    "install_project_root",
    "install_venv",
    "install_uv_python",
)


def _layout(workspace: str, bin_dir: Path | None = None) -> dict[str, str]:
    """Run the layout function and return its values keyed by field name."""
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    script = f'source "{SANDBOX_HELPER}"\n'
    if bin_dir is not None:
        # The install directory is read from this variable rather than from the
        # caller's $0, so a synthetic tree can stand in for a real install.
        script += f'_SANDBOX_BIN_DIR="{bin_dir}"\n'
    script += f'_sandbox_layout "{workspace}"\n'

    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    lines = result.stdout.split("\n")
    # A trailing newline produces one empty element; the values themselves are
    # never empty in the middle, because an absent value is printed as an empty
    # line and must still occupy its position.
    if lines and lines[-1] == "":
        lines.pop()
    assert len(lines) == len(LAYOUT_FIELDS), (
        f"expected {len(LAYOUT_FIELDS)} values, got {len(lines)}: {lines!r}"
    )
    return dict(zip(LAYOUT_FIELDS, lines))


def _make_install_tree(
    root: Path, *, with_venv: bool = True, with_project: bool = True
) -> Path:
    """Create a synthetic install root and return its bin directory.

    The tree is ``<root>/bin`` plus, by default, ``<root>/pyproject.toml``, and
    optionally a virtualenv whose interpreter is a symlink into a store
    directory, which is the shape a uv-created virtualenv has.

    ``with_project=False`` leaves the install root without a project file, which
    is the shape of a packaged install nested inside a larger project: the
    directory holding ``pyproject.toml`` then sits above the install root and can
    only be found by walking up.
    """
    (root / "bin").mkdir(parents=True)
    if with_project:
        (root / "pyproject.toml").write_text(
            "[project]\nname = 'fake'\n", encoding="utf-8"
        )

    if with_venv:
        store = root / "store" / "bin"
        store.mkdir(parents=True)
        interpreter = store / "python3.13"
        interpreter.write_text("", encoding="utf-8")
        venv_bin = root / ".venv" / "bin"
        venv_bin.mkdir(parents=True)
        os.symlink(interpreter, venv_bin / "python")

    return root / "bin"


def test_layout_reports_nine_values_for_a_real_workspace() -> None:
    """The positional contract holds for the workspace this checkout uses."""
    values = _layout(str(CLI_ROOT))

    assert set(values) == set(LAYOUT_FIELDS)
    assert values["repo"], "a git checkout must report a repository"


def test_install_project_root_is_found_by_walking_up(tmp_path: Path) -> None:
    """The nearest pyproject.toml above the install root is the project root."""
    install = tmp_path / "installed" / "package"
    bin_dir = _make_install_tree(install)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    values = _layout(str(workspace), bin_dir=bin_dir)

    assert values["install_root"] == str(install)
    assert values["install_project_root"] == str(install)


def test_install_project_root_is_found_several_levels_above(
    tmp_path: Path,
) -> None:
    """The walk-up must climb past intermediate directories, not probe once.

    A packaged install sits deep inside its project, for example
    ``<project>/src/<package>/bin``, so the directory holding ``pyproject.toml``
    is several levels above the install root. A single probe of the install root
    finds nothing and leaves all three install values empty, which reproduces the
    original defect: the project root and its virtualenv stay outside every mount
    and the confined process cannot import its own dependencies.

    The install root is built without its own project file, so the only candidate
    is the one above it.
    """
    project = tmp_path / "project"
    install = project / "src" / "package"
    bin_dir = _make_install_tree(install, with_project=False)
    # The project root is two levels above the install root and carries the
    # virtualenv the confined process needs.
    (project / "pyproject.toml").write_text(
        "[project]\nname = 'fake'\n", encoding="utf-8"
    )
    (project / ".venv" / "bin").mkdir(parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    values = _layout(str(workspace), bin_dir=bin_dir)

    assert values["install_root"] == str(install)
    assert values["install_project_root"] == str(project)
    assert values["install_venv"] == str(project / ".venv")


def test_install_venv_and_store_follow_the_install_project_root(
    tmp_path: Path,
) -> None:
    """The virtualenv beside the project root and its store are both reported."""
    install = tmp_path / "installed" / "package"
    bin_dir = _make_install_tree(install)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    values = _layout(str(workspace), bin_dir=bin_dir)

    assert values["install_venv"] == str(install / ".venv")
    assert values["install_uv_python"] == str(install / "store")


def test_install_values_stay_empty_without_a_project_root(
    tmp_path: Path,
) -> None:
    """A packaged install has no project root, so all three values stay empty."""
    install = tmp_path / "installed" / "package"
    (install / "bin").mkdir(parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    values = _layout(str(workspace), bin_dir=install / "bin")

    assert values["install_project_root"] == ""
    assert values["install_venv"] == ""
    assert values["install_uv_python"] == ""


def test_install_values_stay_empty_without_a_virtualenv(
    tmp_path: Path,
) -> None:
    """A project root with no virtualenv reports the root but not a venv."""
    install = tmp_path / "installed" / "package"
    bin_dir = _make_install_tree(install, with_venv=False)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    values = _layout(str(workspace), bin_dir=bin_dir)

    assert values["install_project_root"] == str(install)
    assert values["install_venv"] == ""
    assert values["install_uv_python"] == ""


def test_install_root_is_dropped_when_it_is_the_workspace(
    tmp_path: Path,
) -> None:
    """A read-only bind on the writable workspace bind would make it unwritable."""
    install = tmp_path / "installed"
    bin_dir = _make_install_tree(install)

    values = _layout(str(install), bin_dir=bin_dir)

    assert values["install_root"] == ""


def test_install_project_root_is_dropped_when_it_is_the_repo(
    tmp_path: Path,
) -> None:
    """The repo root is already mounted, so reporting it again is redundant."""
    # A git repository whose top level holds pyproject.toml, with the workspace
    # in a subdirectory and the install root in a different subdirectory. The
    # walk-up from the install root therefore finds the repo root, which is
    # already a writable mount.
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    install = repo / "installed"
    (install / "bin").mkdir(parents=True)

    values = _layout(str(repo / "sub"), bin_dir=install / "bin")

    assert values["repo"] == str(repo)
    assert values["install_root"] == str(install)
    assert values["install_project_root"] == ""


def test_install_venv_is_dropped_when_it_equals_the_workspace_venv(
    tmp_path: Path,
) -> None:
    """One virtualenv must not be mounted twice under two tokens.

    The workspace virtualenv is derived from the workspace git directory, so the
    only way both tokens name the same path is an install root nested inside a
    checkout that carries ``pyproject.toml`` and ``.venv`` but no virtualenv of
    its own. The walk-up then climbs out of the install root to the checkout, and
    ``install_venv`` names the very same virtualenv the workspace token already
    carries. The dedup rule is what empties it, which matters because a duplicate
    entry would place a read-only bind on top of the writable workspace bind.
    """
    repo = tmp_path / "proj"
    (repo / ".venv" / "bin").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    # The install root is nested inside the checkout and carries neither a
    # project file nor a virtualenv, so the walk-up must climb to the checkout.
    install = repo / "installed"
    bin_dir = _make_install_tree(install, with_venv=False, with_project=False)

    values = _layout(str(repo), bin_dir=bin_dir)

    # Both tokens name the checkout virtualenv, so the install value is dropped.
    assert values["venv"] == str(repo / ".venv")
    assert values["install_project_root"] == ""
    assert values["install_venv"] == ""


def test_empty_workspace_still_prints_nine_values() -> None:
    """An absent workspace yields nine empty values, not a short output.

    The caller reads the values positionally, so a short output would shift the
    install-root values onto the wrong names.
    """
    values = _layout("")

    assert set(values) == set(LAYOUT_FIELDS)
    assert all(value == "" for value in values.values())


def _render(
    template: Path, workspace: str, bin_dir: Path | None = None,
    output: Path | None = None,
) -> str:
    """Render a template and return the resulting configuration text.

    ``output`` is the staging file the wrapper writes to. It defaults to a
    caller-supplied path rather than a fixed one, because two tests rendering at
    the same time would otherwise overwrite each other's configuration.
    """
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    if output is None:
        raise ValueError("output must be supplied by the caller")

    script = f'source "{SANDBOX_HELPER}"\n'
    if bin_dir is not None:
        script += f'_SANDBOX_BIN_DIR="{bin_dir}"\n'
    script += f'_sandbox_render "{template}" "{output}"\n'
    script += f'cat "{output}"\n'

    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={**os.environ, "TOPSAILAI_PROJECT_WORKSPACE": workspace},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _mount_sources(config: str) -> list[str]:
    """Return every bind source in a rendered configuration, in order."""
    sources = []
    for line in config.splitlines():
        if line.startswith("src = "):
            sources.append(line[len('src = "') : -1])
    return sources


def test_install_mounts_are_appended_without_a_template_token(
    tmp_path: Path,
) -> None:
    """A template that names no install token still gets the three mounts.

    This is the contract that makes the fix work for an existing project: the
    mounts belong to the program, so a project template written before the
    requirement existed must not have to change for the program to import its own
    dependencies.
    """
    install = tmp_path / "install"
    bin_dir = _make_install_tree(install)
    template = tmp_path / "pnut.toml"
    template.write_text(
        '[[mount]]\ntype = "bind"\nsrc = "@REPO_ROOT@"\n'
        'dst = "@REPO_ROOT@"\nread_only = false\n',
        encoding="utf-8",
    )

    config = _render(
        template, str(tmp_path / "ws"), bin_dir, output=tmp_path / "out.toml"
    )
    sources = _mount_sources(config)

    assert str(install) in sources
    assert str(install / ".venv") in sources
    assert str(install / "store") in sources


def test_install_mounts_come_after_the_template_mounts(
    tmp_path: Path,
) -> None:
    """An appended read-only bind must not shadow the writable workspace bind.

    Order is the whole safety property here: a read-only bind placed before the
    workspace bind would be overridden, and one placed after it would make the
    project silently unwritable.
    """
    install = tmp_path / "install"
    bin_dir = _make_install_tree(install)
    template = tmp_path / "pnut.toml"
    template.write_text(
        '[[mount]]\ntype = "bind"\nsrc = "@REPO_ROOT@"\n'
        'dst = "@REPO_ROOT@"\nread_only = false\n',
        encoding="utf-8",
    )

    config = _render(
        template, str(tmp_path / "ws"), bin_dir, output=tmp_path / "out.toml"
    )
    sources = _mount_sources(config)

    assert sources.index(str(tmp_path / "ws")) < sources.index(str(install))


def test_install_mounts_are_dropped_when_the_workspace_provides_them(
    tmp_path: Path,
) -> None:
    """The install root inside the workspace adds no duplicate mount.

    A second bind on the same path would replace one permission with the other
    depending on order, so the value is dropped rather than repeated.
    """
    repo = tmp_path / "ws"
    repo.mkdir()
    # A real repository, not an empty ".git" directory: git does not treat an
    # empty directory as a repository boundary, so it walks up and reports the
    # checkout that happens to contain the temporary tree. The workspace would
    # then resolve to that outer repository and this test would assert about a
    # path the fixture never created.
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    bin_dir = _make_install_tree(repo)
    template = tmp_path / "pnut.toml"
    template.write_text(
        '[[mount]]\ntype = "bind"\nsrc = "@REPO_ROOT@"\n'
        'dst = "@REPO_ROOT@"\nread_only = false\n',
        encoding="utf-8",
    )

    config = _render(template, str(repo), bin_dir, output=tmp_path / "out.toml")
    sources = _mount_sources(config)

    assert sources.count(str(repo)) == 1


def test_install_mounts_are_read_only(tmp_path: Path) -> None:
    """The program's dependencies are not something the agent may rewrite."""
    install = tmp_path / "install"
    bin_dir = _make_install_tree(install)
    template = tmp_path / "pnut.toml"
    template.write_text(
        '[[mount]]\ntype = "bind"\nsrc = "@REPO_ROOT@"\n'
        'dst = "@REPO_ROOT@"\nread_only = false\n',
        encoding="utf-8",
    )

    config = _render(
        template, str(tmp_path / "ws"), bin_dir, output=tmp_path / "out.toml"
    )

    blocks = config.split("[[mount]]")
    install_blocks = [b for b in blocks if f'src = "{install}"' in b]
    assert install_blocks, config
    for block in install_blocks:
        assert "read_only = true" in block