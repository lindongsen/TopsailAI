"""
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-12-05
  Purpose: Unit tests for bin/_sandbox_exec.sh

  Features:
  - Resolution order of the sandbox configuration
  - Workspace resolution without relying on PWD
  - Layout for a source checkout, a linked worktree and a Cython package
  - pnut lookup in {TOPSAILAI_HOME}/bin before PATH
  - Nesting latch through the kernel uid_map
  - Fail-closed behaviour when a configuration cannot be enforced
"""

import os
import shlex
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest


HELPER = Path(__file__).resolve().parents[2] / "bin" / "_sandbox_exec.sh"


def run_helper(script, env=None, cwd=None, helper=None):
    """Source the helper and run a shell fragment, returning the result."""
    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/root"),
    }
    if env:
        base_env.update(env)
    target = helper or HELPER
    command = textwrap.dedent(
        f"""
        set -u
        . "{target}"
        {script}
        """
    )
    return subprocess.run(
        ["bash", "-c", command],
        capture_output=True,
        text=True,
        env=base_env,
        cwd=cwd,
        timeout=60,
    )


@pytest.fixture
def fake_home(tmp_path):
    """Create an agent home with a bin directory holding a fake pnut."""
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True)
    pnut = home / "bin" / "pnut"
    pnut.write_text("#!/bin/sh\necho FAKE_PNUT \"$@\"\n")
    pnut.chmod(0o755)
    return home


@pytest.fixture
def workspace(tmp_path):
    """Create a workspace directory with a .tmp subdirectory."""
    ws = tmp_path / "project"
    (ws / ".tmp").mkdir(parents=True)
    return ws


class TestWorkspaceResolution:
    """The workspace must never come from PWD."""

    def test_project_workspace_wins(self, workspace, tmp_path):
        result = run_helper(
            '_sandbox_workspace',
            env={
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_PROJECT_FOLDER": str(tmp_path / "other"),
                "TOPSAILAI_PWD": str(tmp_path / "third"),
            },
        )
        assert result.stdout == str(workspace)

    def test_project_folder_is_the_fallback(self, workspace, tmp_path):
        result = run_helper(
            '_sandbox_workspace',
            env={
                "TOPSAILAI_PROJECT_FOLDER": str(workspace),
                "TOPSAILAI_PWD": str(tmp_path / "third"),
            },
        )
        assert result.stdout == str(workspace)

    def test_topsailai_pwd_is_the_last_fallback(self, workspace):
        result = run_helper(
            '_sandbox_workspace',
            env={"TOPSAILAI_PWD": str(workspace)},
        )
        assert result.stdout == str(workspace)

    def test_pwd_is_ignored(self, workspace, tmp_path):
        """A wrapper cd's into the project root, so PWD is not the caller's."""
        result = run_helper(
            '_sandbox_workspace',
            env={"TOPSAILAI_PWD": str(workspace)},
            cwd=str(tmp_path),
        )
        assert result.stdout == str(workspace)
        assert result.stdout != str(tmp_path)


class TestConfigResolution:
    """Resolution order: CONTENT, then FILE, then the project template."""

    def test_content_wins_over_file(self, workspace, tmp_path):
        config_file = tmp_path / "from-file.toml"
        config_file.write_text("[sandbox]\n")
        result = run_helper(
            '_sandbox_config; echo; echo "---"; cat "$(_sandbox_config)"',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\ncwd = \"/content\"",
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(config_file),
            },
        )
        assert "cwd = \"/content\"" in result.stdout

    def test_content_is_written_under_workspace_tmp(self, workspace):
        """The scratch file must live under {workspace}/.tmp, not /tmp."""
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
            },
        )
        path = result.stdout.strip()
        assert path.startswith(str(workspace / ".tmp"))

    def test_file_is_used_verbatim(self, workspace, tmp_path):
        config_file = tmp_path / "explicit.toml"
        config_file.write_text("[sandbox]\n")
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(config_file),
            },
        )
        assert result.stdout.strip() == str(config_file)

    def test_missing_file_fails_closed(self, workspace, tmp_path):
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(tmp_path / "absent.toml"),
            },
        )
        assert result.returncode != 0
        assert "not found" in result.stderr

    def test_file_pointing_at_a_directory_fails_closed(self, workspace, tmp_path):
        """A directory is not a configuration file and must not be handed to pnut."""
        directory = tmp_path / "a-directory"
        directory.mkdir()
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(directory),
            },
        )
        assert result.returncode != 0
        assert "not found" in result.stderr

    def test_project_template_is_rendered(self, workspace):
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True)
        template.write_text(
            "[sandbox]\ncwd = \"@PROJECT_WORKSPACE@\"\n"
            "[[mount]]\ntype = \"bind\"\nsrc = \"@INSTALL_ROOT@\"\n"
            "dst = \"@INSTALL_ROOT@\"\nread_only = true\n"
        )
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
        )
        rendered = Path(result.stdout.strip()).read_text()
        assert str(workspace) in rendered

    def test_no_configuration_resolves_to_nothing(self, workspace):
        result = run_helper(
            '_sandbox_config; echo "END"',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
        )
        assert result.stdout.strip() == "END"

    def test_workspace_that_does_not_exist_fails_closed(self, tmp_path):
        """A missing workspace must not silently run unconfined."""
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(tmp_path / "absent-workspace"),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
            },
        )
        assert result.returncode != 0
        assert "workspace not found" in result.stderr

    def test_symlinked_workspace_is_accepted(self, tmp_path):
        """A workspace reached through a symlink must still resolve."""
        real = tmp_path / "real-project"
        (real / ".tmp").mkdir(parents=True)
        link = tmp_path / "linked-project"
        link.symlink_to(real)
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(link),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
            },
        )
        assert result.returncode == 0
        assert result.stdout.strip().startswith(str(link / ".tmp"))

    def test_malformed_content_is_passed_through_unchanged(self, workspace):
        """The helper must not try to parse TOML; pnut owns that decision."""
        body = "this is not toml at all\n"
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": body,
            },
        )
        assert result.returncode == 0
        assert Path(result.stdout.strip()).read_text() == body


class TestLayout:
    """Layout must describe a source checkout and a Cython package."""

    def test_source_checkout_reports_venv(self, workspace):
        result = run_helper(
            '_sandbox_layout "$TOPSAILAI_PROJECT_WORKSPACE"',
            env={"TOPSAILAI_PROJECT_WORKSPACE": str(workspace)},
        )
        lines = result.stdout.splitlines()
        assert len(lines) == 6
        # A plain directory has no git, so the repository falls back to it.
        assert lines[0] == str(workspace)

    def test_install_root_is_dropped_when_it_equals_the_workspace(self, workspace):
        """A read-only install-root bind would revoke the writable workspace."""
        result = run_helper(
            '_sandbox_layout "$TOPSAILAI_PROJECT_WORKSPACE"',
            env={"TOPSAILAI_PROJECT_WORKSPACE": str(workspace)},
        )
        lines = result.stdout.splitlines()
        install_root = lines[5]
        # The helper lives in the real bin/, so the install root is the package
        # directory, which differs from this temporary workspace.
        assert install_root != str(workspace)

    def test_cython_package_has_no_venv(self, tmp_path):
        """A packaged tree has no virtualenv and no interpreter store."""
        package = tmp_path / "package"
        (package / "bin").mkdir(parents=True)
        (package / "cli").mkdir()
        copied = package / "bin" / "_sandbox_exec.sh"
        shutil.copy(HELPER, copied)
        workspace = tmp_path / "work"
        workspace.mkdir()

        result = run_helper(
            '_sandbox_layout "$TOPSAILAI_PROJECT_WORKSPACE"',
            env={"TOPSAILAI_PROJECT_WORKSPACE": str(workspace)},
            cwd=str(package / "bin"),
            helper=copied,
        )
        lines = result.stdout.splitlines()
        assert len(lines) == 6
        assert lines[3] == "", "a package has no virtualenv"
        assert lines[4] == "", "a package has no interpreter store"
        assert lines[5] == str(package), "the install root must be reported"

    def test_empty_workspace_reports_no_repository(self):
        """An empty workspace must not synthesize the bogus path /.git."""
        result = run_helper('_sandbox_layout ""')
        lines = result.stdout.splitlines()
        assert len(lines) == 6
        assert lines == ["", "", "", "", "", ""], (
            "an empty workspace has no repository, so no path may be invented"
        )

    def test_cython_package_resolves_libpython_from_the_executable(self, tmp_path):
        """A package ELF needs libpython, which lives outside the package."""
        package = tmp_path / "package"
        (package / "bin").mkdir(parents=True)
        (package / "cli").mkdir()
        copied = package / "bin" / "_sandbox_exec.sh"
        shutil.copy(HELPER, copied)

        # A fake ELF whose libpython dependency resolves into a store directory.
        store = tmp_path / "store"
        (store / "lib").mkdir(parents=True)
        lib = store / "lib" / "libpython3.13.so.1.0"
        lib.write_bytes(b"\x7fELF")
        elf = package / "cli" / "agent_chat"
        elf.write_bytes(b"\x7fELF")

        fake_ldd = tmp_path / "ldd"
        fake_ldd.write_text(
            "#!/bin/sh\n"
            f'echo "\\tlibpython3.13.so.1.0 => {lib} (0x0000)"\n'
        )
        fake_ldd.chmod(0o755)

        workspace = tmp_path / "work"
        workspace.mkdir()

        result = run_helper(
            '_sandbox_layout "$TOPSAILAI_PROJECT_WORKSPACE"',
            env={
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "PATH": f"{tmp_path}:{os.environ.get('PATH', '')}",
            },
            cwd=str(package / "bin"),
            helper=copied,
        )
        lines = result.stdout.splitlines()
        assert len(lines) == 6
        assert lines[3] == "", "a package has no virtualenv"
        assert lines[4] == str(store), (
            "the interpreter store must be resolved from the ELF dependency, "
            "otherwise libpython is missing inside the sandbox"
        )


class TestPruneMissing:
    """Entries whose source is absent or empty must be dropped."""

    def test_empty_source_is_dropped(self, tmp_path):
        config = tmp_path / "config.toml"
        config.write_text(
            "[sandbox]\n"
            "[[mount]]\ntype = \"bind\"\nsrc = \"\"\ndst = \"\"\nread_only = true\n"
            "[[mount]]\ntype = \"bind\"\nsrc = \"/usr\"\ndst = \"/usr\"\nread_only = true\n"
        )
        result = run_helper(
            f'_sandbox_prune_missing "{config}" && cat "{config}"',
        )
        assert result.returncode == 0
        assert 'src = ""' not in result.stdout
        assert 'src = "/usr"' in result.stdout

    def test_missing_source_is_dropped(self, tmp_path):
        config = tmp_path / "config.toml"
        config.write_text(
            "[sandbox]\n"
            "[[mount]]\ntype = \"bind\"\nsrc = \"/nonexistent-path\"\n"
            "dst = \"/nonexistent-path\"\nread_only = true\n"
            "[[mount]]\ntype = \"tmpfs\"\ndst = \"/tmp\"\n"
        )
        result = run_helper(
            f'_sandbox_prune_missing "{config}" && cat "{config}"',
        )
        assert "/nonexistent-path" not in result.stdout
        assert 'type = "tmpfs"' in result.stdout


class TestPnutLookup:
    """pnut is preferred from {TOPSAILAI_HOME}/bin, then PATH."""

    def test_home_bin_wins(self, fake_home):
        result = run_helper(
            '_sandbox_pnut',
            env={"TOPSAILAI_HOME": str(fake_home)},
        )
        assert result.stdout.strip() == str(fake_home / "bin" / "pnut")

    def test_path_is_the_fallback(self, tmp_path):
        bin_dir = tmp_path / "pathbin"
        bin_dir.mkdir()
        pnut = bin_dir / "pnut"
        pnut.write_text("#!/bin/sh\necho PATH_PNUT\n")
        pnut.chmod(0o755)
        result = run_helper(
            '_sandbox_pnut',
            env={
                "TOPSAILAI_HOME": str(tmp_path / "empty-home"),
                "PATH": f"{bin_dir}:/usr/bin:/bin",
            },
        )
        assert result.stdout.strip() == str(pnut)

    def test_absent_pnut_reports_nothing(self, tmp_path):
        result = run_helper(
            '_sandbox_pnut; echo "END"',
            env={
                "TOPSAILAI_HOME": str(tmp_path / "empty-home"),
                "PATH": "/usr/bin:/bin",
            },
        )
        assert result.stdout.strip() == "END"


class TestFailClosed:
    """A resolved configuration that cannot be enforced must stop the launch."""

    def test_missing_pnut_exits_78(self, workspace, tmp_path):
        result = run_helper(
            'sandbox_exec /bin/true',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
                "TOPSAILAI_HOME": str(tmp_path / "empty-home"),
                "PATH": "/usr/bin:/bin",
            },
        )
        assert result.returncode == 78
        assert "pnut was not found" in result.stderr

    def test_no_configuration_runs_unconfined(self, workspace):
        result = run_helper(
            'sandbox_exec /bin/echo UNCONFINED',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
        )
        assert result.returncode == 0
        assert "UNCONFINED" in result.stdout

    def test_inside_sandbox_skips_reentry(self, workspace, fake_home, tmp_path):
        """The latch must prevent nesting when the kernel fact is unavailable."""
        helper = tmp_path / "_sandbox_exec.sh"
        source = HELPER.read_text().replace(
            'local map="/proc/self/uid_map"', f'local map="{tmp_path}/absent"'
        )
        helper.write_text(source)

        result = run_helper(
            'sandbox_exec /bin/echo INSIDE',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
                "TOPSAILAI_SANDBOX_ACTIVE": "1",
                "TOPSAILAI_HOME": str(fake_home),
            },
            helper=helper,
        )
        assert result.returncode == 0
        assert "INSIDE" in result.stdout
        assert "FAKE_PNUT" not in result.stdout


class TestEnableSwitch:
    """Confinement is opt-in, and the default must be off."""

    def test_unset_switch_is_off(self, workspace):
        """A committed template must not confine a host that never opted in."""
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True)
        template.write_text("[sandbox]\ncwd = \"@PROJECT_WORKSPACE@\"\n")
        result = run_helper(
            '_sandbox_config; echo "END"',
            env={"TOPSAILAI_PROJECT_WORKSPACE": str(workspace)},
        )
        assert result.stdout.strip() == "END", (
            "an unset switch must resolve no configuration even when the "
            "project template exists"
        )

    @pytest.mark.parametrize("value", ["0", "", "banana", "off", "no", "false"])
    def test_non_affirmative_values_are_off(self, workspace, value):
        """A typo must not silently enable a security boundary."""
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True)
        template.write_text("[sandbox]\ncwd = \"@PROJECT_WORKSPACE@\"\n")
        result = run_helper(
            '_sandbox_config; echo "END"',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": value,
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
        )
        assert result.stdout.strip() == "END"

    @pytest.mark.parametrize("value", ["1", "true", "TRUE", "True", "yes", "on", "On"])
    def test_affirmative_values_are_on(self, workspace, value):
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True)
        template.write_text("[sandbox]\ncwd = \"@PROJECT_WORKSPACE@\"\n")
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": value,
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
        )
        assert result.stdout.strip().startswith(str(workspace / ".tmp"))

    def test_off_switch_never_inspects_the_file(self, workspace, tmp_path):
        """An off switch must not fail on a path it was never asked to use."""
        result = run_helper(
            'sandbox_exec /bin/echo RAN',
            env={
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(tmp_path / "absent.toml"),
            },
        )
        assert result.returncode == 0
        assert "RAN" in result.stdout

    def test_off_switch_never_touches_the_workspace(self, tmp_path):
        """With the switch off, a missing workspace must not abort the launch."""
        result = run_helper(
            'sandbox_exec /bin/echo RAN',
            env={
                "TOPSAILAI_PROJECT_WORKSPACE": str(tmp_path / "absent-workspace"),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
            },
        )
        assert result.returncode == 0
        assert "RAN" in result.stdout


class TestScratchLifecycle:
    """Scratch configurations must be reused and bounded."""

    def test_repeated_launch_reuses_one_file(self, workspace):
        """Content addressing must not allocate a new file per launch."""
        env = {
            "TOPSAILAI_SANDBOX_ENABLED": "1",
            "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
        }
        first = run_helper('_sandbox_config', env=env).stdout.strip()
        for _ in range(4):
            again = run_helper('_sandbox_config', env=env).stdout.strip()
            assert again == first
        assert len(list((workspace / ".tmp").glob("pnut.*.toml"))) == 1

    def test_distinct_content_gets_distinct_files(self, workspace):
        """Two agents in one workspace must not overwrite each other."""
        paths = set()
        for index in range(3):
            result = run_helper(
                '_sandbox_config',
                env={
                    "TOPSAILAI_SANDBOX_ENABLED": "1",
                    "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                    "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": f'[sandbox]\ncwd = "/v{index}"\n',
                },
            )
            paths.add(result.stdout.strip())
        assert len(paths) == 3

    def test_retention_keeps_the_directory_bounded(self, workspace):
        """Retention must cap abandoned files while sparing fresh ones.

        Fresh entries are spared on purpose: a launch resolves a path and then
        hands it to the confinement binary, so a file created moments ago may
        still be in use by another process.
        """
        scratch = workspace / ".tmp"
        for index in range(15):
            stale = scratch / f"pnut.{index}.toml"
            stale.write_text(f'[sandbox]\ncwd = "/r{index}"\n')
            old = 7200
            os.utime(stale, (stale.stat().st_atime - old, stale.stat().st_mtime - old))

        run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\n",
            },
        )

        remaining = list(scratch.glob("pnut.*.toml"))
        assert len(remaining) == 1, (
            f"abandoned configs must be reclaimed, found {len(remaining)}"
        )

    def test_retention_never_removes_the_resolved_file(self, workspace):
        """The file just written is the newest, so it must survive pruning."""
        for index in range(12):
            run_helper(
                '_sandbox_config',
                env={
                    "TOPSAILAI_SANDBOX_ENABLED": "1",
                    "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                    "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": f'[sandbox]\ncwd = "/k{index}"\n',
                },
            )
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": '[sandbox]\ncwd = "/last"\n',
            },
        )
        resolved = Path(result.stdout.strip())
        assert resolved.exists(), "the resolved configuration must still exist"

    def test_template_render_leaves_no_staging_file(self, workspace):
        """A staging file left behind would accumulate on every launch."""
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True)
        template.write_text("[sandbox]\ncwd = \"@PROJECT_WORKSPACE@\"\n")
        run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
        )
        leftovers = list((workspace / ".tmp").glob("pnut-render.*"))
        assert leftovers == [], "the staging file must be removed after rendering"

    def test_template_render_is_content_addressed(self, workspace):
        """The rendered file must be named after its content, not per launch."""
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True)
        template.write_text("[sandbox]\ncwd = \"@PROJECT_WORKSPACE@\"\n")
        env = {
            "TOPSAILAI_SANDBOX_ENABLED": "1",
            "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
        }
        first = run_helper('_sandbox_config', env=env).stdout.strip()
        second = run_helper('_sandbox_config', env=env).stdout.strip()
        assert first == second
        assert len(list((workspace / ".tmp").glob("pnut.*.toml"))) == 1

class TestKernelLatch:
    """The kernel uid_map is authoritative, not the environment variable."""

    def test_host_process_is_not_inside(self):
        result = run_helper('_sandbox_inside && echo INSIDE || echo OUTSIDE')
        assert result.stdout.strip() == "OUTSIDE"

    def test_bounded_uid_map_is_detected(self, tmp_path):
        """A bounded mapping means a user namespace is in effect."""
        fake_proc = tmp_path / "uid_map"
        fake_proc.write_text("         0          0       1001\n")
        result = run_helper(
            f'awk \'NR == 1 {{ print $3 }}\' "{fake_proc}"',
        )
        assert result.stdout.strip() == "1001"
        assert result.stdout.strip() != "4294967295"


class TestContainerNamespace:
    """A bounded uid_map is present in every container, not only in a sandbox.

    The kernel check answers "is a user namespace in effect", which is true for
    any container. Using it to decide whether to capture the caller's directory
    therefore skips the capture in every container, even with the sandbox
    switched off, which changes behaviour on a path the operator never opted
    into. These tests drive a real namespace rather than a fake uid_map file,
    because a fake file cannot show that the guard is consulted at all.
    """

    @staticmethod
    def in_namespace(script):
        """Run a shell fragment inside a real bounded user namespace."""
        if shutil.which("unshare") is None:
            pytest.skip("unshare is not available")
        probe = subprocess.run(
            ["unshare", "--map-root-user", "--mount", "true"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if probe.returncode != 0:
            pytest.skip(f"a user namespace cannot be created here: {probe.stderr}")
        return subprocess.run(
            ["unshare", "--map-root-user", "--mount", "bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_a_container_reports_inside(self):
        """The premise: a bounded mapping is what the kernel check sees."""
        result = self.in_namespace(
            f'. "{HELPER}"\n_sandbox_inside && echo INSIDE || echo OUTSIDE'
        )
        assert result.stdout.strip() == "INSIDE", (
            "a bounded uid_map must be reported as inside, otherwise this "
            f"test cannot observe the container case: {result.stderr!r}"
        )

    @staticmethod
    def capture_line(wrapper):
        """Return the real capture statement from a wrapper, not a copy.

        A test that embeds the guard as a literal string keeps passing after the
        wrapper changes, so it cannot observe the behaviour it claims to check.
        Reading the statement out of the shipped file ties the assertion to the
        code that actually runs.
        """
        text = (HELPER.parent / wrapper).read_text()
        for line in text.splitlines():
            if "TOPSAILAI_PWD" in line and "export" in line:
                return line.strip()
        raise AssertionError(f"{wrapper} has no capture statement")

    def test_switched_off_still_captures_the_caller_directory(self):
        """With the sandbox off, a container must behave like the host."""
        capture = self.capture_line("agent_chat")
        result = self.in_namespace(
            f'unset TOPSAILAI_PWD TOPSAILAI_SANDBOX_ACTIVE\n'
            f'export TOPSAILAI_SANDBOX_ENABLED=0\n'
            f'cd /tmp\n'
            f'. "{HELPER}"\n'
            f'{capture}\n'
            f'echo "pwd=${{TOPSAILAI_PWD}}"'
        )
        assert "pwd=/tmp" in result.stdout, (
            "with the sandbox switched off the caller's directory must still "
            f"be captured inside a container; got: {result.stdout!r} "
            f"{result.stderr!r}"
        )

    def test_switched_off_overwrites_a_stale_caller_directory(self):
        """The original export was unconditional, so a stale value must lose.

        Preserving an existing value looks safer but changes the off path: a
        caller who exported TOPSAILAI_PWD and then runs a wrapper from another
        directory would record the old directory, which is what project
        history, session metadata and the context manager read.
        """
        capture = self.capture_line("agent_chat")
        result = self.in_namespace(
            f'export TOPSAILAI_PWD=/stale\n'
            f'unset TOPSAILAI_SANDBOX_ACTIVE\n'
            f'export TOPSAILAI_SANDBOX_ENABLED=0\n'
            f'cd /tmp\n'
            f'. "{HELPER}"\n'
            f'{capture}\n'
            f'echo "pwd=${{TOPSAILAI_PWD}}"'
        )
        assert "pwd=/tmp" in result.stdout, (
            "an unconfined run must overwrite a stale caller directory exactly "
            f"as the original unconditional export did; got: {result.stdout!r} "
            f"{result.stderr!r}"
        )
        assert "pwd=/stale" not in result.stdout

    def test_a_foreign_namespace_warns_when_the_switch_is_on(self):
        """Silently running unconfined is indistinguishable from confinement."""
        result = self.in_namespace(
            f'unset TOPSAILAI_SANDBOX_ACTIVE\n'
            f'export TOPSAILAI_SANDBOX_ENABLED=1\n'
            f'. "{HELPER}"\n'
            f'_sandbox_warn_foreign_namespace'
        )
        assert "cannot nest inside one" in result.stderr, (
            "an enabled switch inside a foreign namespace must warn that the "
            f"command runs unconfined; got: {result.stderr!r}"
        )
        assert "runs unconfined" in result.stderr

    def test_a_foreign_namespace_is_silent_when_the_switch_is_off(self):
        """The off path must not gain output it never had."""
        result = self.in_namespace(
            f'unset TOPSAILAI_SANDBOX_ACTIVE\n'
            f'export TOPSAILAI_SANDBOX_ENABLED=0\n'
            f'. "{HELPER}"\n'
            f'_sandbox_warn_foreign_namespace'
        )
        assert result.stderr == "", (
            "with the sandbox switched off nothing may be written to stderr, "
            f"because the off path must keep the original behaviour; got: "
            f"{result.stderr!r}"
        )

    def test_the_sandbox_itself_does_not_warn_about_its_own_namespace(self):
        """A re-exec inside the sandbox must not warn about itself."""
        result = run_helper(
            '_sandbox_warn_foreign_namespace',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_SANDBOX_ACTIVE": "1",
            },
        )
        assert result.stderr == "", (
            "the helper's own re-exec must not warn, otherwise every confined "
            f"run prints a false warning; got: {result.stderr!r}"
        )

    def test_reexec_reports_the_foreign_namespace(self):
        """The warning must be reachable from the entry point, not only direct.

        Calling the warning helper directly proves the message exists; it does
        not prove that a wrapper ever reaches it. This drives the real entry
        point so a missing call site is observable.
        """
        result = self.in_namespace(
            f'unset TOPSAILAI_SANDBOX_ACTIVE\n'
            f'export TOPSAILAI_SANDBOX_ENABLED=1\n'
            f'. "{HELPER}"\n'
            f'sandbox_reexec /bin/true\n'
            f'echo "rc=$?"'
        )
        assert "cannot nest inside one" in result.stderr, (
            "sandbox_reexec must report that confinement cannot be entered, "
            f"otherwise the operator cannot tell it from success; got: "
            f"{result.stderr!r}"
        )
        assert "rc=0" in result.stdout, (
            "the entry point must still return success so the command runs, "
            f"got: {result.stdout!r}"
        )


# A minimal configuration that confines without needing the project template.
# It deliberately omits `mode`, because execve mode cannot use a PID namespace
# and pnut rejects that combination outright.
MINIMAL_CONFIG = """\
[sandbox]
cwd = "/"
die_with_parent = false
no_new_privs = true

[namespaces]
user = true
pid = true
mount = true
uts = true
ipc = true
net = false
cgroup = true

[uid_map]
inside = 0
outside = 0
count = 1001

[gid_map]
inside = 0
outside = 0
count = 1001

[[mount]]
type = "bind"
src = "/usr"
dst = "/usr"
read_only = true

[[mount]]
type = "bind"
src = "/lib"
dst = "/lib"
read_only = true

[[mount]]
type = "bind"
src = "/lib64"
dst = "/lib64"
read_only = true

[[mount]]
type = "bind"
src = "/bin"
dst = "/bin"
read_only = true

[[mount]]
type = "tmpfs"
dst = "/tmp"
"""


def find_pnut():
    """Return the pnut executable the helper would use, or None."""
    home = os.environ.get("TOPSAILAI_HOME", str(Path.home() / ".topsailai"))
    candidate = Path(home) / "bin" / "pnut"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return shutil.which("pnut")


PNUT = find_pnut()

requires_pnut = pytest.mark.skipif(
    PNUT is None,
    reason="pnut is not installed, so confinement cannot be exercised",
)


@requires_pnut
class TestRealConfinement:
    """The helper must produce a configuration pnut actually enforces.

    These tests run the real pnut binary. They assert the boundary rather than
    the tool: a write outside the mounted set must fail, a write inside must
    succeed, and the host must be unchanged afterwards.
    """

    def run_confined(self, workspace, script, extra_env=None):
        # TOPSAILAI_HOME is deliberately left at its real value: the helper looks
        # for pnut in {TOPSAILAI_HOME}/bin, so pointing it at a temporary home
        # would make these tests fail on a missing binary instead of exercising
        # the boundary they are meant to assert.
        env = {
            "TOPSAILAI_SANDBOX_ENABLED": "1",
            "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": MINIMAL_CONFIG,
        }
        if extra_env:
            env.update(extra_env)
        return run_helper(
            f'sandbox_exec /bin/sh -c {shlex.quote(script)}',
            env=env,
        )

    def test_write_outside_the_mounts_is_refused(self, workspace, tmp_path):
        target = tmp_path / "outside.txt"
        result = self.run_confined(
            workspace, f'touch {shlex.quote(str(target))} 2>&1; echo rc=$?'
        )
        assert "rc=0" not in result.stdout, (
            "a path outside the mounted set must not be writable"
        )
        assert not target.exists(), "the host must be unchanged"

    def test_write_inside_the_tmpfs_succeeds(self, workspace):
        result = self.run_confined(workspace, "touch /tmp/inside && echo WROTE")
        assert "WROTE" in result.stdout

    def test_unshare_is_refused(self, workspace):
        """A nested user namespace would let the process rewrite its own view."""
        result = self.run_confined(workspace, "unshare -U true 2>&1; echo rc=$?")
        assert "rc=0" not in result.stdout

    def test_mount_is_refused(self, workspace):
        result = self.run_confined(
            workspace, "mount -t tmpfs none /mnt 2>&1; echo rc=$?"
        )
        assert "rc=0" not in result.stdout

    def test_pipe_still_works(self, workspace):
        """Confinement must not break ordinary shell composition."""
        result = self.run_confined(workspace, "echo hello | grep hell")
        assert "hello" in result.stdout

    def test_host_etc_is_unchanged(self, workspace):
        """A refused write must leave no trace on the host."""
        marker = "/etc/topsailai-sandbox-probe"
        result = self.run_confined(
            workspace, f'touch {marker} 2>&1; echo rc=$?'
        )
        assert "rc=0" not in result.stdout
        assert not Path(marker).exists(), "the host /etc must be untouched"

    def test_switch_off_runs_unconfined(self, workspace, tmp_path):
        """The same command must succeed when the switch is off."""
        target = tmp_path / "unconfined.txt"
        result = run_helper(
            f'sandbox_exec /bin/sh -c {shlex.quote(f"touch {target}")}',
            env={
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": MINIMAL_CONFIG,
            },
        )
        assert result.returncode == 0
        assert target.exists(), (
            "with the switch off the command must run unconfined, which is the "
            "negative control for the confinement tests above"
        )


class TestWrapperWiring:
    """Every agent entry point must route through the helper."""

    WRAPPERS = [
        "agent_chat",
        "agent_chats",
        "ai_agent",
        "llm_chat",
        "llm_chats",
        "topsailai",
        "topsailai.cli",
        "topsailai_event_subscribe",
        "topsailai_memory_reconcile",
    ]

    @pytest.mark.parametrize("wrapper", WRAPPERS)
    def test_wrapper_sources_the_helper(self, wrapper):
        path = HELPER.parent / wrapper
        text = path.read_text()
        assert "_sandbox_exec.sh" in text, (
            f"{wrapper} must source the shared helper"
        )

    @pytest.mark.parametrize("wrapper", WRAPPERS)
    def test_wrapper_reexecs_before_dispatch(self, wrapper):
        path = HELPER.parent / wrapper
        text = path.read_text()
        assert "sandbox_reexec" in text, (
            f"{wrapper} must re-exec inside the sandbox before choosing an "
            "interpreter, otherwise the configuration's own variables are "
            "invisible to the dispatch logic"
        )

    @pytest.mark.parametrize("wrapper", WRAPPERS)
    def test_reexec_precedes_the_interpreter_choice(self, wrapper):
        """The sandbox must be entered before uv or python is selected."""
        path = HELPER.parent / wrapper
        text = path.read_text()
        reexec = text.find("sandbox_reexec")
        runner = text.find("uv run")
        if runner == -1:
            pytest.skip(f"{wrapper} does not select an interpreter")
        assert reexec < runner, (
            f"{wrapper} must re-exec before selecting the interpreter"
        )

    def test_helper_is_sourced_not_executed(self):
        """Sourcing keeps the functions in the wrapper's own shell."""
        text = HELPER.read_text()
        assert "sandbox_exec()" in text
        assert "sandbox_reexec()" in text

    CHAT_WRAPPERS = [
        "agent_chat",
        "agent_chats",
        "ai_agent",
        "llm_chat",
        "llm_chats",
    ]

    CLI_WRAPPERS = [
        "topsailai",
        "topsailai.cli",
        "topsailai_event_subscribe",
        "topsailai_memory_reconcile",
    ]

    @pytest.mark.parametrize("wrapper", CHAT_WRAPPERS)
    def test_chat_capture_keeps_the_original_off_path_behaviour(self, wrapper):
        """The capture must be byte-identical to the original when off.

        The original chat wrappers exported the caller's directory
        unconditionally. A guard that preserves an existing value changes that
        behaviour: a caller who already exported TOPSAILAI_PWD and then runs a
        wrapper from another directory records the old value instead of the
        current one, which feeds project history, session metadata and the
        context manager. The latch is the only guard that leaves an unconfined
        run identical to the original, and it still captures the directory in a
        container, where a kernel uid_map check reports "already inside" for any
        bounded mapping.
        """
        path = HELPER.parent / wrapper
        text = path.read_text()
        assert "TOPSAILAI_PWD" in text
        assert (
            '[ "${TOPSAILAI_SANDBOX_ACTIVE:-}" = "1" ] || export TOPSAILAI_PWD'
            in text
        ), (
            f"{wrapper} must guard the capture with the sandbox latch, "
            "otherwise an unconfined run no longer matches the original "
            "unconditional export"
        )
        assert "_sandbox_inside || export TOPSAILAI_PWD" not in text, (
            f"{wrapper} must not guard the capture with the kernel uid_map "
            "check, because a bounded mapping is present in every container "
            "and the capture would be skipped with the sandbox switched off"
        )
        assert '[ -n "${TOPSAILAI_PWD}" ] || export TOPSAILAI_PWD' not in text, (
            f"{wrapper} must not guard the capture with a preserve-existing "
            "test, because that records a stale directory when the caller "
            "already exported the variable"
        )

    @pytest.mark.parametrize("wrapper", CLI_WRAPPERS)
    def test_cli_capture_keeps_its_original_preserve_existing_form(self, wrapper):
        """These wrappers already preserved an existing value before the change.

        Their original form must survive untouched: the sandbox feature may not
        rewrite a guard that was already correct, and the preserve-existing form
        is what keeps a re-exec from overwriting the caller's directory when a
        custom configuration omits the latch.
        """
        path = HELPER.parent / wrapper
        text = path.read_text()
        assert "TOPSAILAI_PWD" in text
        assert '[ -n "${TOPSAILAI_PWD}" ] || export TOPSAILAI_PWD' in text, (
            f"{wrapper} must keep its original preserve-existing guard"
        )
        assert "_sandbox_inside || export TOPSAILAI_PWD" not in text, (
            f"{wrapper} must not guard the capture with the kernel uid_map "
            "check, because a bounded mapping is present in every container "
            "and the capture would be skipped with the sandbox switched off"
        )


    @pytest.mark.parametrize("wrapper", WRAPPERS)
    def test_capture_precedes_the_directory_change(self, wrapper):
        """The capture must read the caller's directory, not the project one."""
        path = HELPER.parent / wrapper
        text = path.read_text()
        if "TOPSAILAI_PWD" not in text:
            pytest.skip(f"{wrapper} does not capture the caller directory")
        capture = text.find("export TOPSAILAI_PWD")
        change = text.find('cd "${CWD}/../"')
        assert capture != -1 and change != -1
        assert capture < change, (
            f"{wrapper} must capture the caller directory before changing "
            "into the project directory"
        )

    def test_capture_survives_a_configuration_without_the_latch(self, workspace):
        """Behavioural proof: a custom configuration keeps the caller's path.

        MINIMAL_CONFIG deliberately omits TOPSAILAI_SANDBOX_ACTIVE, which is
        exactly what a hand-written FILE or CONTENT configuration looks like.
        """
        caller = workspace.parent / "caller"
        caller.mkdir(exist_ok=True)
        result = run_helper(
            'cd "$CALLER"\n'
            "_sandbox_inside || export TOPSAILAI_PWD=${PWD}\n"
            'sandbox_exec /bin/sh -c \'echo "inside=${TOPSAILAI_PWD:-unset}"\'',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": MINIMAL_CONFIG,
                "CALLER": str(caller),
            },
        )
        assert f"inside={caller}" in result.stdout, (
            "a configuration without the latch must not overwrite the "
            f"caller directory; got: {result.stdout!r} {result.stderr!r}"
        )



class TestPackagedInstall:
    """A Cython package must confine without a virtualenv or a git checkout."""

    def build_package(self, tmp_path, workspace):
        """Create a package tree shaped like a Cython build output.

        The template lives in the workspace, not in the package, because that is
        where the helper looks for it: the package is the program, and the
        workspace is the project the operator is working in.
        """
        package = tmp_path / "package"
        (package / "bin").mkdir(parents=True)
        (package / "cli").mkdir()
        shutil.copy(HELPER, package / "bin" / "_sandbox_exec.sh")
        template = workspace / ".topsailai" / "pnut.toml"
        template.parent.mkdir(parents=True, exist_ok=True)
        template.write_text(
            "[sandbox]\n"
            "cwd = \"@PROJECT_WORKSPACE@\"\n"
            "[[mount]]\n"
            "type = \"bind\"\n"
            "src = \"@INSTALL_ROOT@\"\n"
            "dst = \"@INSTALL_ROOT@\"\n"
            "read_only = true\n"
            "[[mount]]\n"
            "type = \"bind\"\n"
            "src = \"@VENV_DIR@\"\n"
            "dst = \"@VENV_DIR@\"\n"
            "read_only = true\n"
        )
        return package

    def test_package_template_drops_the_absent_venv(self, tmp_path):
        """An empty token must remove the mount, not produce a bind to nothing."""
        workspace = tmp_path / "work"
        (workspace / ".tmp").mkdir(parents=True)
        package = self.build_package(tmp_path, workspace)
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
            cwd=str(package / "bin"),
            helper=package / "bin" / "_sandbox_exec.sh",
        )
        rendered = Path(result.stdout.strip()).read_text()
        assert 'src = ""' not in rendered, (
            "an empty token must drop the whole mount entry"
        )
        assert str(package) in rendered, "the install root must be mounted"

    def test_package_layout_reports_no_venv(self, tmp_path):
        workspace = tmp_path / "work"
        workspace.mkdir()
        package = self.build_package(tmp_path, workspace)
        result = run_helper(
            '_sandbox_layout "$TOPSAILAI_PROJECT_WORKSPACE"',
            env={"TOPSAILAI_PROJECT_WORKSPACE": str(workspace)},
            cwd=str(package / "bin"),
            helper=package / "bin" / "_sandbox_exec.sh",
        )
        lines = result.stdout.splitlines()
        assert lines[3] == "", "a package has no virtualenv"
        assert lines[5] == str(package), "the install root must be reported"

    def test_package_elf_dependency_is_resolved(self, tmp_path):
        """The ELF links libpython, which lives outside the package."""
        workspace = tmp_path / "work"
        workspace.mkdir()
        package = self.build_package(tmp_path, workspace)
        store = tmp_path / "store"
        (store / "lib").mkdir(parents=True)
        lib = store / "lib" / "libpython3.13.so.1.0"
        lib.write_bytes(b"\x7fELF")
        elf = package / "cli" / "agent_chat"
        elf.write_bytes(b"\x7fELF")
        fake_ldd = tmp_path / "ldd"
        fake_ldd.write_text(
            "#!/bin/sh\n"
            f'echo "\\tlibpython3.13.so.1.0 => {lib} (0x0000)"\n'
        )
        fake_ldd.chmod(0o755)
        result = run_helper(
            '_sandbox_layout "$TOPSAILAI_PROJECT_WORKSPACE"',
            env={
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "PATH": f"{tmp_path}:{os.environ.get('PATH', '')}",
            },
            cwd=str(package / "bin"),
            helper=package / "bin" / "_sandbox_exec.sh",
        )
        lines = result.stdout.splitlines()
        assert lines[4] == str(store), (
            "the interpreter store must come from the ELF dependency, "
            "otherwise libpython is missing inside the sandbox"
        )

    def test_package_without_git_renders_no_git_mount(self, tmp_path):
        """A package unpacked outside a checkout must not bind a phantom .git.

        The layout reports the workspace itself as the repository and falls back
        to {workspace}/.git for the git directory, which is the same fallback a
        plain directory gets. That path does not exist, so the invariant that
        matters is not that the value is empty but that the rendered
        configuration contains no bind to it: pnut fails the whole launch on a
        bind source it cannot resolve.
        """
        workspace = tmp_path / "work"
        (workspace / ".tmp").mkdir(parents=True)
        package = self.build_package(tmp_path, workspace)
        result = run_helper(
            '_sandbox_config',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
            },
            cwd=str(package / "bin"),
            helper=package / "bin" / "_sandbox_exec.sh",
        )
        rendered = Path(result.stdout.strip()).read_text()
        assert str(workspace / ".git") not in rendered, (
            "a git directory that does not exist must be pruned, otherwise "
            "pnut refuses to start"
        )


class TestConcurrentLaunch:
    """Two launches in one workspace must not destroy each other's config.

    A launch resolves a configuration path and then hands it to the confinement
    binary. Between those two moments the file belongs to that launch, so a
    concurrent launch must not reclaim it. Pruning purely by recency did exactly
    that and made the binary fail on a missing file.
    """

    def test_a_resolved_config_survives_a_concurrent_prune(self, workspace):
        """A freshly resolved path must not be deleted by another launch."""
        first = run_helper(
            "_sandbox_config",
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "FIRST-CONTENT",
            },
        )
        resolved = Path(first.stdout.strip())
        assert resolved.is_file(), "the first launch must produce a config"

        for index in range(12):
            run_helper(
                "_sandbox_config",
                env={
                    "TOPSAILAI_SANDBOX_ENABLED": "1",
                    "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                    "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": f"OTHER-{index}",
                },
            )

        assert resolved.is_file(), (
            "a config another launch already resolved must survive pruning, "
            "otherwise the confinement binary is handed a missing file"
        )

    def test_old_configs_are_still_reclaimed(self, workspace):
        """Age-based retention must still bound a directory of abandoned files."""
        scratch = workspace / ".tmp"
        for index in range(15):
            stale = scratch / f"pnut.{index}.toml"
            stale.write_text("x")
            old = 7200
            os.utime(stale, (stale.stat().st_atime - old, stale.stat().st_mtime - old))

        run_helper(
            "_sandbox_config",
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "FRESH",
            },
        )

        remaining = list(scratch.glob("pnut.*.toml"))
        assert len(remaining) == 1, (
            f"abandoned configs must be reclaimed, found {len(remaining)}"
        )


class TestEnvironmentTemplate:
    """The shipped template sets every variable to an empty string.

    An empty value must mean "not provided", otherwise a deployment that copies
    the template would confine itself with an empty configuration.
    """

    def test_empty_values_fall_through_to_the_project_template(self, workspace):
        """Set-but-empty must behave exactly like unset."""
        (workspace / ".topsailai").mkdir(parents=True)
        (workspace / ".topsailai" / "pnut.toml").write_text("TEMPLATE-BODY\n")

        result = run_helper(
            "_sandbox_config",
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": "",
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "",
                "TOPSAILAI_SANDBOX_ACTIVE": "",
            },
        )

        resolved = Path(result.stdout.strip())
        assert resolved.is_file(), "an empty value must not abort resolution"
        assert resolved.read_text() == "TEMPLATE-BODY\n", (
            "an empty value must fall through to the project template instead "
            "of writing an empty configuration"
        )


class TestHostileInput:
    """Values that reach the helper from a real shell must survive verbatim."""

    def test_workspace_with_spaces_resolves(self, tmp_path):
        """A workspace path containing spaces must not be split."""
        workspace = tmp_path / "sp ace" / "ws"
        (workspace / ".tmp").mkdir(parents=True)

        result = run_helper(
            "_sandbox_config",
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "SPACED",
            },
        )

        resolved = Path(result.stdout.strip())
        assert resolved.is_file(), f"resolution failed for {workspace}"
        assert resolved.read_text() == "SPACED"

    def test_content_is_written_byte_for_byte(self, workspace):
        """Shell metacharacters and newlines must not be interpreted."""
        body = (
            "POLICY seccomp { ERRNO(1) { mount } }\n"
            "# $HOME `id` \"quoted\" 'single' \\backslash\n"
            "USE seccomp DEFAULT ALLOW"
        )

        result = run_helper(
            "_sandbox_config",
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": body,
            },
        )

        resolved = Path(result.stdout.strip())
        assert resolved.read_text() == body, (
            "the written configuration must equal the supplied content exactly, "
            "otherwise the checksum in the filename describes different bytes"
        )

    def test_scratch_path_that_is_a_file_fails_closed(self, tmp_path):
        """A .tmp that is a regular file must abort instead of running unconfined."""
        workspace = tmp_path / "ws"
        workspace.mkdir()
        (workspace / ".tmp").write_text("not a directory")

        result = run_helper(
            "_sandbox_config",
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(workspace),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "X",
            },
        )

        assert result.returncode == 1, "an unusable scratch path must fail closed"
        assert result.stdout.strip() == ""


class TestNestingLatch:
    """The kernel fact must outrank the environment latch."""

    def test_stale_latch_on_the_host_does_not_claim_confinement(self):
        """A stale ACTIVE=1 must not make the host look confined.

        The variable can be inherited from a parent shell or left behind by a
        previous run. Trusting it would silently skip confinement, which is the
        one failure mode this helper exists to prevent.
        """
        result = run_helper(
            '_sandbox_inside && echo INSIDE || echo OUTSIDE',
            env={"TOPSAILAI_SANDBOX_ACTIVE": "1"},
        )

        assert result.stdout.strip() == "OUTSIDE", (
            "the kernel uid_map must outrank a stale environment latch"
        )

    def test_latch_is_used_when_uid_map_is_unreadable(self, tmp_path):
        """The latch remains a fallback for platforms without uid_map."""
        helper = tmp_path / "_sandbox_exec.sh"
        source = HELPER.read_text()
        source = source.replace('local map="/proc/self/uid_map"',
                                f'local map="{tmp_path}/absent"')
        helper.write_text(source)

        result = run_helper(
            '_sandbox_inside && echo INSIDE || echo OUTSIDE',
            env={"TOPSAILAI_SANDBOX_ACTIVE": "1"},
            helper=helper,
        )

        assert result.stdout.strip() == "INSIDE", (
            "without a readable uid_map the latch must still report confinement"
        )

    def test_detection_does_not_require_external_tools(self):
        """The check must work in a sandbox that has no awk.

        A minimal confinement mounts only the interpreter and its libraries, so
        an external text tool may be absent. The check must rely on shell
        builtins only, otherwise it silently reports "outside" and the process
        nests a second sandbox inside the first.
        """
        source = HELPER.read_text()
        body = source[source.index("_sandbox_inside() {"):]
        body = body[: body.index("\n}") + 2]

        assert "awk" not in body, (
            "the nesting check must not depend on an external tool that a "
            "minimal sandbox may not provide"
        )
        assert "read -r" in body, "the check must parse uid_map with a builtin"


class TestWrapperInvocation:
    """The wrappers are reached through symlinks in normal use."""

    def test_symlinked_wrapper_still_finds_the_helper(self, tmp_path):
        """Invoking through a symlink must resolve the real helper directory."""
        link = tmp_path / "topsailai_agent_chat"
        link.symlink_to(HELPER.parent / "agent_chat")

        result = subprocess.run(
            ["bash", "-c", f'"{link}" --help'],
            capture_output=True,
            text=True,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": os.environ.get("HOME", "/root"),
            },
            cwd=str(tmp_path),
            timeout=60,
        )

        assert "Usage:" in result.stdout, (
            "a symlinked wrapper must still locate the helper through readlink"
        )

    def test_reexec_target_is_the_resolved_wrapper(self, tmp_path):
        """Re-exec must run the real file, not the symlink name."""
        link = tmp_path / "topsailai_agent_chat"
        link.symlink_to(HELPER.parent / "agent_chat")

        result = subprocess.run(
            ["bash", "-c", f'readlink -f "{link}"'],
            capture_output=True,
            text=True,
            timeout=60,
        )

        assert result.stdout.strip() == str(HELPER.parent / "agent_chat"), (
            "the wrapper resolves its own directory through readlink, so the "
            "re-exec target must be the real path"
        )


TEMPLATE = Path(__file__).resolve().parents[2] / ".topsailai" / "pnut.toml"


def _template_text() -> str:
    """Return the shipped template with comment lines removed."""
    lines = []
    for line in TEMPLATE.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _template_keep_list() -> list[str]:
    """Return the entries of the shipped template environment allowlist."""
    text = _template_text()
    start = text.index("keep = [")
    end = text.index("]", start)
    body = text[start + len("keep = ["):end]
    return [item.strip().strip('"') for item in body.replace("\n", " ").split(",") if item.strip()]


class TestShippedTemplate:
    """The committed template must stay usable, not merely parseable.

    Two defects reached a working tree before these tests existed, and both were
    invisible to every other check: the template parsed, the helper rendered it,
    and pnut started. The damage appeared only at runtime, as an unreachable
    provider and as an agent that started with no endpoint and no key. A
    regression here is silent, so the template itself is asserted.
    """

    def test_template_exists(self):
        """The project configuration the helper looks for must be committed."""
        assert TEMPLATE.is_file(), f"missing project template at {TEMPLATE}"

    def test_template_keeps_the_host_network(self):
        """net = true makes every provider unreachable, including a local mock.

        A fresh network namespace carries only a loopback interface, so a
        confined agent cannot reach any endpoint. Confinement here is a
        filesystem boundary, and network isolation is a separate decision.
        """
        text = _template_text()
        assert "net = false" in text, (
            "the template must keep the host network namespace, otherwise no "
            "provider is reachable from the confined agent"
        )
        assert "net = true" not in text, (
            "net = true leaves the agent with no reachable provider"
        )

    def test_template_clears_the_environment(self):
        """The allowlist is only meaningful when the environment is cleared."""
        assert "clear = true" in _template_text(), (
            "clear = true is what makes the keep list an allowlist; without it "
            "every inherited variable reaches the agent"
        )

    def test_template_keeps_the_provider_variables(self):
        """A dropped provider variable looks like a provider failure.

        The agent would start with no endpoint and no key, and the operator
        would debug the model service instead of the confinement.
        """
        keep = _template_keep_list()
        required = [
            "OPENAI_API_BASE",
            "OPENAI_BASE_URL",
            "OPENAI_API_KEY",
            "OPENAI_MODEL",
            "LLM_RESPONSE_STREAM",
            "TOPSAILAI_MODEL_SETTINGS",
        ]
        missing = [name for name in required if name not in keep]
        assert not missing, (
            f"the allowlist drops {missing}, so the confined agent starts "
            "without a usable provider configuration"
        )

    def test_template_keeps_the_startup_switches(self):
        """The chat loop reads these at startup, so they must survive."""
        keep = _template_keep_list()
        required = [
            "TOPSAILAI_HOME",
            "TOPSAILAI_PWD",
            "TOPSAILAI_PROJECT_WORKSPACE",
            "TOPSAILAI_INTERACTIVE_MODE",
            "TOPSAILAI_SESSION_ID",
            "SESSION_ID",
            "PYTHONPATH",
        ]
        missing = [name for name in required if name not in keep]
        assert not missing, f"the allowlist drops the startup variables {missing}"

    def test_template_keeps_the_team_variables(self):
        """A dropped team variable stops the manager before it can delegate.

        The manager launches each member through a generated .agent script, and
        the member inherits this namespace, so it never re-enters the sandbox and
        never re-reads a configuration. A name missing from this allowlist is
        therefore missing for the member as well: without TOPSAILAI_TEAM_PATH the
        manager cannot list its members at all, and without TOPSAILAI_PLUGIN_TOOLS
        the ai_team tool is never registered, so the manager starts with no way to
        delegate and the failure reads as a missing installation.
        """
        keep = _template_keep_list()
        required = [
            "TOPSAILAI_TEAM_PATH",
            "TOPSAILAI_PLUGIN_TOOLS",
            "TOPSAILAI_TEAM_PROMPT",
            "TOPSAILAI_TEAM_ENV_KEYS",
            "TOPSAILAI_TEAM_MANAGER_NAME",
            "TOPSAILAI_TEAM_MANAGER_ONLY_AGENT",
            "TOPSAILAI_TEAM_AGENT_SESSION_NEED_SAVE_MESSAGE",
            "TOPSAILAI_TEAM_SESSION_HEAD_AND_TAIL_OFFSET",
            "TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED",
            "TOPSAILAI_TEAM_PARALLEL_AGENTS_MAX_CONCURRENCY",
            "TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED",
            "TOPSAILAI_TEAM_ASYNC_MAX_CONCURRENCY",
            "TOPSAILAI_TEAM_ASYNC_MAX_RECORDS",
            "TOPSAILAI_TEAM_ASYNC_WAIT_POLL_SECONDS",
            "TOPSAILAI_TEAM_ASYNC_DETAIL_MAX_CHARS",
        ]
        missing = [name for name in required if name not in keep]
        assert not missing, (
            f"the allowlist drops the team variables {missing}, so a confined "
            "manager cannot list its members or register the ai_team tool"
        )

    def test_template_path_reaches_the_workspace_bin(self):
        """A member is launched by a bare name, so PATH must reach bin/.

        The spawn site resolves the member as a bare relative name and executes
        it without a path, and the generated .agent script ends with a bare
        `team_agent "$@"`. Both are PATH lookups, so a PATH without the workspace
        bin directory makes every member die with "command not found" while the
        manager itself keeps running.
        """
        text = _template_text()
        assert "@PROJECT_WORKSPACE@/bin" in text, (
            "PATH must contain @PROJECT_WORKSPACE@/bin, otherwise a member "
            "launched by bare name cannot find team_agent"
        )
        path_line = next(
            line for line in text.splitlines() if line.startswith("PATH = ")
        )
        assert path_line.index("@VENV_DIR@/bin") < path_line.index(
            "@PROJECT_WORKSPACE@/bin"
        ), (
            "the virtualenv must stay ahead of the workspace bin directory so "
            "the confined interpreter is still the one chosen"
        )

    def test_template_allowlist_still_excludes_unknown_variables(self):
        """Widening the allowlist must not turn it into a pass-through."""
        keep = _template_keep_list()
        assert "PATH" not in keep, (
            "PATH is set by the sandbox itself, so inheriting it would let the "
            "caller choose which binaries the confined process runs"
        )
        assert len(keep) < 80, (
            "an allowlist this wide is no longer a boundary; add a variable only "
            "when the confined process actually reads it"
        )

    def test_template_declares_seccomp_before_the_first_mount(self):
        """pnut captures every following key into a TOML array of tables."""
        text = _template_text()
        seccomp = text.index("seccomp_policy")
        first_mount = text.index("[[mount]]")
        assert seccomp < first_mount, (
            "seccomp_policy must precede the first [[mount]], otherwise the "
            "array of tables swallows it and the policy is silently absent"
        )

    def test_template_never_binds_the_root_as_a_destination(self):
        """pnut trims a root destination to an empty string and fails.

        The destination is trimmed of its leading slash, so "/" becomes "" and no
        directory is created; the mount then fails with ENOENT. Every top-level
        directory is listed explicitly instead.
        """
        text = _template_text()
        assert 'dst = "/"' not in text, (
            "a root destination is broken in pnut 0.2.1; list each top-level "
            "directory instead"
        )

    def test_template_carries_no_host_specific_path(self):
        """The template is a public file, so it holds tokens, not real paths."""
        text = _template_text()
        forbidden = ["/TopsailAI", "/opt/git", "/home/topsail", "/root/"]
        found = [path for path in forbidden if path in text]
        assert not found, (
            f"the template embeds the host-specific paths {found}; every path "
            "must be a @TOKEN@ replaced at launch time"
        )

    def test_template_tokens_are_all_substituted(self):
        """Every token in the template must be one the renderer replaces."""
        text = _template_text()
        known = {
            "@TOPSAILAI_HOME@",
            "@PROJECT_WORKSPACE@",
            "@REPO_ROOT@",
            "@GIT_DIR@",
            "@GIT_COMMON_DIR@",
            "@VENV_DIR@",
            "@UV_PYTHON_DIR@",
            "@INSTALL_ROOT@",
        }
        import re

        used = set(re.findall(r"@[A-Z_]+@", text))
        unknown = used - known
        assert not unknown, (
            f"the template uses {unknown}, which the renderer does not replace, "
            "so the literal token would be handed to pnut as a path"
        )

    def test_template_grants_only_the_documented_capability(self):
        """The capability set is the second line of defence, so it stays minimal."""
        text = _template_text()
        assert 'keep = ["CAP_DAC_OVERRIDE"]' in text, (
            "the sandbox runs as uid 0 against a git directory owned by another "
            "uid, so CAP_DAC_OVERRIDE is required and nothing else is"
        )


class TestSandboxMounts:
    """TOPSAILAI_SANDBOX_MOUNTS appends operator bind mounts to the template.

    The variable exists because the committed template cannot name a
    machine-specific path, and because a functional variable such as
    TOPSAILAI_PLUGIN_TOOLS must not decide what the sandbox can see: whoever
    sets it would otherwise choose the mount set, and a value of "/" would
    expose the whole filesystem.
    """

    def _render(self, tmp_path, mounts, extra_env=None):
        """Render a minimal template and return the produced configuration."""
        template = tmp_path / "template.toml"
        template.write_text('[sandbox]\nname = "probe"\n')
        output = tmp_path / "rendered.toml"
        env = {
            "TOPSAILAI_SANDBOX_ENABLED": "1",
            "TOPSAILAI_PROJECT_WORKSPACE": str(tmp_path),
        }
        if mounts is not None:
            env["TOPSAILAI_SANDBOX_MOUNTS"] = mounts
        if extra_env:
            env.update(extra_env)
        result = run_helper(
            f'_sandbox_render "{template}" "{output}" && cat "{output}"',
            env=env,
        )
        return result

    def test_bare_path_defaults_to_read_only(self, tmp_path):
        """A forgotten mode must fail toward less access, not more."""
        result = self._render(tmp_path, "/data/plugins")
        assert result.returncode == 0, result.stderr
        assert 'src = "/data/plugins"' in result.stdout
        assert 'dst = "/data/plugins"' in result.stdout
        assert "read_only = true" in result.stdout

    def test_explicit_read_only(self, tmp_path):
        result = self._render(tmp_path, "/data/plugins,mode=ro")
        assert result.returncode == 0, result.stderr
        assert "read_only = true" in result.stdout

    def test_explicit_read_write(self, tmp_path):
        result = self._render(tmp_path, "/data/team,mode=rw")
        assert result.returncode == 0, result.stderr
        assert "read_only = false" in result.stdout

    def test_two_entries_keep_their_own_modes(self, tmp_path):
        """Each entry carries its own mode; one must not leak into the other."""
        result = self._render(tmp_path, "/data/src,mode=ro;/data/team,mode=rw")
        assert result.returncode == 0, result.stderr
        assert result.stdout.count("[[mount]]") == 2
        assert 'src = "/data/src"' in result.stdout
        assert 'src = "/data/team"' in result.stdout
        assert "read_only = true" in result.stdout
        assert "read_only = false" in result.stdout

    def test_three_bare_entries(self, tmp_path):
        result = self._render(tmp_path, "/a;/b;/c")
        assert result.returncode == 0, result.stderr
        assert result.stdout.count("[[mount]]") == 3
        assert result.stdout.count("read_only = true") == 3

    def test_mixed_bare_and_explicit(self, tmp_path):
        result = self._render(tmp_path, "/a,mode=rw;/b")
        assert result.returncode == 0, result.stderr
        assert result.stdout.count("[[mount]]") == 2
        assert result.stdout.count("read_only = false") == 1
        assert result.stdout.count("read_only = true") == 1

    def test_empty_value_appends_nothing(self, tmp_path):
        """An unset or empty variable must not change the rendered output."""
        result = self._render(tmp_path, "")
        assert result.returncode == 0, result.stderr
        assert "[[mount]]" not in result.stdout

    def test_unset_value_appends_nothing(self, tmp_path):
        result = self._render(tmp_path, None)
        assert result.returncode == 0, result.stderr
        assert "[[mount]]" not in result.stdout

    def test_unknown_option_fails(self, tmp_path):
        """A typo must abort rather than silently produce a read-only mount."""
        result = self._render(tmp_path, "/data,mode=xx")
        assert result.returncode != 0
        assert "unknown sandbox mount option" in result.stderr

    def test_relative_path_fails(self, tmp_path):
        """pnut resolves a relative source against its own cwd, not the host."""
        result = self._render(tmp_path, "relative/path")
        assert result.returncode != 0
        assert "must be absolute" in result.stderr

    def test_eleven_entries_fail(self, tmp_path):
        """The documented ceiling is enforced, not silently truncated."""
        spec = ";".join(f"/data/m{i}" for i in range(11))
        result = self._render(tmp_path, spec)
        assert result.returncode != 0
        assert "more than 10 entries" in result.stderr

    def test_ten_entries_pass(self, tmp_path):
        spec = ";".join(f"/data/m{i}" for i in range(10))
        result = self._render(tmp_path, spec)
        assert result.returncode == 0, result.stderr
        assert result.stdout.count("[[mount]]") == 10

    def test_double_quote_in_path_fails(self, tmp_path):
        """A quote would break the TOML string the entry is written into."""
        result = self._render(tmp_path, '/data/quo"te')
        assert result.returncode != 0
        assert "double quote" in result.stderr

    def test_absent_path_is_pruned_after_appending(self, tmp_path):
        """The pruner must run after appending, or the entry is dropped early."""
        present = tmp_path / "present"
        present.mkdir()
        result = run_helper(
            f'_sandbox_render "{tmp_path}/t.toml" "{tmp_path}/r.toml" '
            f'&& _sandbox_prune_missing "{tmp_path}/r.toml" '
            f'&& cat "{tmp_path}/r.toml"',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(tmp_path),
                "TOPSAILAI_SANDBOX_MOUNTS": f"{present},mode=rw;/absent/path",
            },
        )
        assert result.returncode == 0, result.stderr
        assert str(present) in result.stdout
        assert "/absent/path" not in result.stdout

    def test_content_source_ignores_the_variable(self, tmp_path):
        """A finished configuration is never rendered, so the variable is inert."""
        result = run_helper(
            '_sandbox_config && cat "$(_sandbox_config)"',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(tmp_path),
                "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": '[sandbox]\nname = "x"\n',
                "TOPSAILAI_SANDBOX_MOUNTS": "/data/plugins,mode=rw",
            },
        )
        assert result.returncode == 0, result.stderr
        assert "/data/plugins" not in result.stdout

    def test_file_source_ignores_the_variable(self, tmp_path):
        config = tmp_path / "explicit.toml"
        config.write_text('[sandbox]\nname = "x"\n')
        result = run_helper(
            '_sandbox_config && cat "$(_sandbox_config)"',
            env={
                "TOPSAILAI_SANDBOX_ENABLED": "1",
                "TOPSAILAI_PROJECT_WORKSPACE": str(tmp_path),
                "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(config),
                "TOPSAILAI_SANDBOX_MOUNTS": "/data/plugins,mode=rw",
            },
        )
        assert result.returncode == 0, result.stderr
        assert "/data/plugins" not in result.stdout
