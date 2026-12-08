"""Step definitions for agent process confinement behavior.

The scenarios drive the real entry point shell helper and, where a boundary is
asserted, the real confinement binary. They assert the boundary rather than the
tool: a write outside the mounted area must fail, a write inside must succeed,
and the host must be unchanged afterwards.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import textwrap
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, then, when


logger = logging.getLogger("tests.bdd.process_confinement")

WORKSPACE = Path(__file__).resolve().parents[3]
HELPER = WORKSPACE / "bin" / "_sandbox_exec.sh"
ENTRY_POINT = WORKSPACE / "bin" / "agent_chat"

# A configuration that mounts only the workspace. Everything else is absent, so
# a write anywhere else is refused by the kernel rather than by a path check.
#
# The id map must name the caller's own uid and gid. Writing a map whose outside
# id differs from the caller's requires CAP_SETUID, so a hardcoded 0 makes these
# scenarios pass only for a privileged caller and fail for everyone else with
# "pnut: idmap: failed to write /proc/<pid>/uid_map: Operation not permitted".
# Mapping the caller's own id is the unprivileged form and asserts the same
# boundary.
CONFINED_CONFIG = """\
[sandbox]
cwd = "@WORKSPACE@"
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
outside = @OUTSIDE_UID@
count = 1

[gid_map]
inside = 0
outside = @OUTSIDE_GID@
count = 1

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
type = "bind"
src = "/proc"
dst = "/proc"
read_only = true

[[mount]]
type = "bind"
src = "@WORKSPACE@"
dst = "@WORKSPACE@"
read_only = false

[[mount]]
type = "tmpfs"
dst = "/tmp"

[env.set]
TOPSAILAI_SANDBOX_ACTIVE = "1"
"""

# The same boundary without the nesting latch, which is what a hand-written
# configuration looks like when the operator does not copy the shipped template.
# The kernel check still detects re-entry because /proc is mounted, so the
# scenario proves the guard does not depend on this variable.
CONFINED_CONFIG_WITHOUT_LATCH = CONFINED_CONFIG.replace(
    '[env.set]\nTOPSAILAI_SANDBOX_ACTIVE = "1"\n', ""
)


def find_pnut() -> Path | None:
    """Return the confinement binary the helper would use, or None."""
    home = os.environ.get("TOPSAILAI_HOME", str(Path.home() / ".topsailai"))
    candidate = Path(home) / "bin" / "pnut"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    found = shutil.which("pnut")
    return Path(found) if found else None


PNUT = find_pnut()

requires_pnut = pytest.mark.skipif(
    PNUT is None,
    reason="the confinement binary is not installed, so no boundary can be asserted",
)


def run_helper(script: str, env: dict[str, str] | None = None, cwd: Path | None = None):
    """Source the helper and run a shell fragment, returning the result."""
    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/root"),
    }
    if env:
        base_env.update(env)
    command = textwrap.dedent(
        f"""
        set -u
        . "{HELPER}"
        {script}
        """
    )
    return subprocess.run(
        ["bash", "-c", command],
        capture_output=True,
        text=True,
        env=base_env,
        cwd=cwd,
        timeout=120,
    )


@pytest.fixture
def confinement_ctx(bdd_tmp_path: Path) -> dict[str, Any]:
    """Hold scenario-owned paths and clean them after the scenario."""
    workspace = bdd_tmp_path / "project"
    (workspace / ".tmp").mkdir(parents=True)
    outside = bdd_tmp_path / "outside"
    outside.mkdir()
    context: dict[str, Any] = {
        "root": bdd_tmp_path,
        "workspace": workspace,
        "outside": outside,
        "outside_file": outside / "escaped.txt",
        "inside_file": workspace / "inside.txt",
        "config_file": bdd_tmp_path / "confined.toml",
        "result": None,
        "resolved": None,
    }
    yield context


def render_config(template: str, workspace: Path) -> str:
    """Fill every placeholder in a confinement configuration template.

    The id map is rendered from the running process so the same template works
    for a privileged and an unprivileged caller. Leaving a placeholder in place
    would make pnut reject the file, which would look like a confinement defect.
    """
    return (
        template.replace("@WORKSPACE@", str(workspace))
        .replace("@OUTSIDE_UID@", str(os.geteuid()))
        .replace("@OUTSIDE_GID@", str(os.getegid()))
    )


def confined_config(context: dict[str, Any]) -> str:
    """Render the confined configuration for the scenario workspace."""
    return render_config(CONFINED_CONFIG, context["workspace"])


def enabled_env(context: dict[str, Any], **extra: str) -> dict[str, str]:
    """Build the environment that enables confinement for the scenario."""
    env = {
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": str(context["workspace"]),
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": confined_config(context),
    }
    env.update(extra)
    return env


@given("confinement is not enabled")
def confinement_not_enabled(confinement_ctx: dict[str, Any]) -> None:
    """Leave the switch unset, which is the default installation state."""
    confinement_ctx["env"] = {
        "TOPSAILAI_PROJECT_WORKSPACE": str(confinement_ctx["workspace"]),
    }


@given("confinement is enabled with a configuration that mounts only the workspace")
def confinement_enabled(confinement_ctx: dict[str, Any]) -> None:
    """Enable confinement with a configuration that mounts only the workspace."""
    confinement_ctx["env"] = enabled_env(confinement_ctx)


@given("confinement is enabled and the configuration file does not exist")
def confinement_missing_file(confinement_ctx: dict[str, Any]) -> None:
    """Point the file variable at a path that does not exist."""
    confinement_ctx["env"] = {
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": str(confinement_ctx["workspace"]),
        "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(
            confinement_ctx["root"] / "absent.toml"
        ),
    }


@given(
    "confinement is enabled with both a literal configuration and a configuration file"
)
def confinement_both_sources(confinement_ctx: dict[str, Any]) -> None:
    """Provide both sources so precedence can be observed."""
    config_file = confinement_ctx["config_file"]
    config_file.write_text("[sandbox]\ncwd = \"/from-file\"\n")
    confinement_ctx["env"] = {
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": str(confinement_ctx["workspace"]),
        "TOPSAILAI_SANDBOX_PNUT_TOML_FILE": str(config_file),
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": "[sandbox]\ncwd = \"/from-content\"\n",
    }


@given("confinement is enabled and the project provides a configuration file")
def confinement_project_file(confinement_ctx: dict[str, Any]) -> None:
    """Place a configuration file where the helper looks for the project one."""
    project_config = confinement_ctx["workspace"] / ".topsailai" / "pnut.toml"
    project_config.parent.mkdir(parents=True)
    project_config.write_text("[sandbox]\ncwd = \"/from-project\"\n")
    confinement_ctx["env"] = {
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": str(confinement_ctx["workspace"]),
    }


@given("confinement is enabled with a configuration that omits the nesting latch")
def confinement_without_latch(confinement_ctx: dict[str, Any]) -> None:
    """Use a configuration that does not set the nesting latch variable."""
    confinement_ctx["env"] = enabled_env(
        confinement_ctx,
        TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT=render_config(
            CONFINED_CONFIG_WITHOUT_LATCH, confinement_ctx["workspace"]
        ),
    )


@given("confinement is enabled with the project configuration")
def confinement_project_template(confinement_ctx: dict[str, Any]) -> None:
    """Use the configuration shipped with the project."""
    confinement_ctx["env"] = {
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": str(WORKSPACE),
    }


@when("the entry point starts a probe that writes outside the mounted area")
@requires_pnut
def probe_outside(confinement_ctx: dict[str, Any]) -> None:
    """Run a confined probe that attempts a write outside the mounted area."""
    target = confinement_ctx["outside_file"]
    confinement_ctx["result"] = run_helper(
        f"sandbox_exec /bin/sh -c {shlex.quote(f'touch {target} 2>&1; echo rc=$?')}",
        env=confinement_ctx["env"],
    )


@when("the entry point starts a probe that writes inside the mounted area")
@requires_pnut
def probe_inside(confinement_ctx: dict[str, Any]) -> None:
    """Run a confined probe that attempts a write inside the mounted area."""
    target = confinement_ctx["inside_file"]
    confinement_ctx["result"] = run_helper(
        f"sandbox_exec /bin/sh -c {shlex.quote(f'touch {target} 2>&1; echo rc=$?')}",
        env=confinement_ctx["env"],
    )


@when("the entry point resolves its configuration")
def resolve_configuration(confinement_ctx: dict[str, Any]) -> None:
    """Ask the helper which configuration it would use."""
    confinement_ctx["result"] = run_helper(
        "_sandbox_config", env=confinement_ctx["env"]
    )
    confinement_ctx["resolved"] = confinement_ctx["result"].stdout.strip()


@when("the confined probe starts the entry point again")
@requires_pnut
def probe_nested(confinement_ctx: dict[str, Any]) -> None:
    """Start the helper again from inside an existing confinement."""
    # The helper lives outside the mounted area, so it is copied into the
    # workspace first. That is also what a real re-entry looks like: the entry
    # point is reached through a path the confinement can see.
    helper_copy = confinement_ctx["workspace"] / "_sandbox_exec.sh"
    shutil.copy2(HELPER, helper_copy)
    # The inner script runs inside the first confinement and asks for a second
    # one. A nested pnut cannot start, so the marker only appears when the
    # helper recognised the existing confinement and exec'd directly.
    inner = (
        f'. "{helper_copy}"; '
        'echo "inside=$(_sandbox_inside && echo yes || echo no)"; '
        'sandbox_exec /bin/bash -c "echo second=ran"'
    )
    confinement_ctx["result"] = run_helper(
        "sandbox_exec /bin/bash -c " + shlex.quote(inner),
        env=confinement_ctx["env"],
    )

@when("the operator starts the entry point from another directory")
@requires_pnut
def probe_caller_directory(confinement_ctx: dict[str, Any]) -> None:
    """Capture the caller directory, then enter the confinement."""
    caller = confinement_ctx["outside"]
    confinement_ctx["result"] = run_helper(
        'cd "$CALLER"\n'
        "_sandbox_inside || export TOPSAILAI_PWD=${PWD}\n"
        'sandbox_exec /bin/sh -c \'echo "inside=${TOPSAILAI_PWD:-unset}"\'',
        env={**confinement_ctx["env"], "CALLER": str(caller)},
    )


@when("the operator runs a real entry point")
@requires_pnut
def probe_real_entry_point(confinement_ctx: dict[str, Any]) -> None:
    """Run the real entry point inside the confinement."""
    confinement_ctx["result"] = subprocess.run(
        ["bash", str(ENTRY_POINT), "--help"],
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/root"),
            **confinement_ctx["env"],
        },
        cwd=str(confinement_ctx["root"]),
        timeout=120,
    )


@then("the write succeeds")
def write_succeeds(confinement_ctx: dict[str, Any]) -> None:
    """The probe must report success."""
    result = confinement_ctx["result"]
    assert "rc=0" in result.stdout, (
        f"the write should have succeeded; stdout={result.stdout!r} "
        f"stderr={result.stderr!r}"
    )


@then("the write is refused")
def write_refused(confinement_ctx: dict[str, Any]) -> None:
    """The probe must report a refusal rather than a success."""
    result = confinement_ctx["result"]
    assert "rc=0" not in result.stdout, (
        f"the write should have been refused; stdout={result.stdout!r} "
        f"stderr={result.stderr!r}"
    )


@then("the outside file is not created")
def outside_file_absent(confinement_ctx: dict[str, Any]) -> None:
    """The host must be unchanged after the refused write."""
    target = confinement_ctx["outside_file"]
    assert not target.exists(), (
        f"the refused write must not reach the host: {target} exists"
    )


@then("no confinement configuration is written")
def no_configuration_written(confinement_ctx: dict[str, Any]) -> None:
    """An installation that has not opted in must not touch the filesystem."""
    scratch = confinement_ctx["workspace"] / ".tmp"
    written = sorted(path.name for path in scratch.glob("pnut.*.toml"))
    assert written == [], (
        f"confinement is off, so no configuration should be written; found {written}"
    )


@then("startup aborts with a configuration error")
def startup_aborts(confinement_ctx: dict[str, Any]) -> None:
    """A configuration that cannot be enforced must stop startup.

    The exit code alone is not enough: the helper also exits 78 when the
    confinement binary is missing, so a code-only assertion would pass on a host
    where no boundary can exist at all. The message is what distinguishes "the
    configuration could not be read" from "the configuration could not be
    enforced".
    """
    result = confinement_ctx["result"]
    assert result.returncode == 78, (
        "a missing configuration must abort with the configuration exit code; "
        f"got {result.returncode}, stderr={result.stderr!r}"
    )
    assert "TOPSAILAI_SANDBOX_PNUT_TOML_FILE not found" in result.stderr, (
        "startup must abort because the configuration file is missing, not because "
        f"the confinement binary is absent; stderr={result.stderr!r}"
    )


@then("the probe does not run")
def probe_did_not_run(confinement_ctx: dict[str, Any]) -> None:
    """The probe must not have executed, so no file was created."""
    target = confinement_ctx["outside_file"]
    assert not target.exists(), (
        f"startup aborted, so the probe must not run: {target} exists"
    )


@then("the literal configuration is used")
def literal_configuration_used(confinement_ctx: dict[str, Any]) -> None:
    """The literal configuration must win over the file."""
    resolved = confinement_ctx["resolved"]
    assert resolved, "the helper must resolve a configuration"
    body = Path(resolved).read_text()
    assert "/from-content" in body, (
        f"the literal configuration must take precedence; resolved body={body!r}"
    )
    assert "/from-file" not in body, (
        f"the file configuration must not be used; resolved body={body!r}"
    )


@then("the project configuration file is used")
def project_configuration_used(confinement_ctx: dict[str, Any]) -> None:
    """The project configuration must be used when no override is given.

    The project file is a template, so the helper renders it into a scratch
    file inside the workspace before handing it to the confinement binary.
    The assertion therefore checks the rendered body and its location, not the
    template path.
    """
    resolved = confinement_ctx["resolved"]
    assert resolved, "the helper must resolve a configuration"
    scratch = confinement_ctx["workspace"] / ".tmp"
    assert Path(resolved).parent == scratch, (
        f"the rendered configuration must live in the workspace scratch folder; "
        f"got {resolved!r}"
    )
    body = Path(resolved).read_text()
    assert "/from-project" in body, (
        f"the project configuration must be used; resolved body={body!r}"
    )


@then("the second entry point runs without a second confinement")
def no_second_confinement(confinement_ctx: dict[str, Any]) -> None:
    """Re-entry must be detected so the process is not confined twice."""
    result = confinement_ctx["result"]
    assert "inside=yes" in result.stdout, (
        f"the kernel check must report an existing confinement; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "second=ran" in result.stdout, (
        f"a confined process must not start a second confinement; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )


@then("the caller's directory is preserved")
def caller_directory_preserved(confinement_ctx: dict[str, Any]) -> None:
    """The caller directory must survive re-entry without the latch."""
    result = confinement_ctx["result"]
    caller = confinement_ctx["outside"]
    assert f"inside={caller}" in result.stdout, (
        "a configuration without the latch must not overwrite the caller "
        f"directory; stdout={result.stdout!r} stderr={result.stderr!r}"
    )


@then("the entry point prints its usage")
def entry_point_usage(confinement_ctx: dict[str, Any]) -> None:
    """The real entry point must reach its own usage output."""
    result = confinement_ctx["result"]
    assert "Usage:" in result.stdout, (
        "the real entry point must run inside the confinement; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )


@given("confinement is enabled and the host provides no awk")
def confinement_without_awk(confinement_ctx: dict[str, Any]) -> None:
    """Restrict PATH to a directory that deliberately omits awk.

    A minimal confinement mounts only the system directories it needs, and awk
    is reached through an alternatives symlink under /etc. When /etc is not
    mounted, awk disappears even though the host has it. The helper must not
    depend on it, because a missing awk silently yields an empty checksum and
    every configuration then shares one filename.
    """
    minimal = confinement_ctx["root"] / "minbin"
    minimal.mkdir()
    for tool in ("bash", "cksum", "readlink", "dirname", "basename", "mkdir",
                 "mv", "rm", "ls", "cat", "head", "grep", "printf", "sed",
                 "tr", "wc", "date", "find"):
        found = shutil.which(tool)
        if found:
            (minimal / tool).symlink_to(found)
    assert not (minimal / "awk").exists(), "the probe must not expose awk"
    confinement_ctx["minimal_path"] = str(minimal)
    confinement_ctx["env"] = {
        "TOPSAILAI_SANDBOX_ENABLED": "1",
        "TOPSAILAI_PROJECT_WORKSPACE": str(confinement_ctx["workspace"]),
        "PATH": str(minimal),
    }


@when("the entry point resolves two different configurations")
def resolve_two_configurations(confinement_ctx: dict[str, Any]) -> None:
    """Resolve two distinct bodies and record the resulting paths."""
    first = confinement_ctx["env"] | {
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": '[sandbox]\ncwd = "/first"',
    }
    second = confinement_ctx["env"] | {
        "TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT": '[sandbox]\ncwd = "/second"',
    }
    confinement_ctx["resolved"] = [
        run_helper("_sandbox_config", env=first).stdout.strip(),
        run_helper("_sandbox_config", env=second).stdout.strip(),
    ]


@then("each configuration is named by its content")
def configurations_named_by_content(confinement_ctx: dict[str, Any]) -> None:
    """Two different bodies must produce two different, non-empty names."""
    first, second = confinement_ctx["resolved"]
    assert first and second, (
        f"both configurations must resolve to a path; got {first!r} and {second!r}"
    )
    assert "pnut..toml" not in first and "pnut..toml" not in second, (
        "a missing checksum tool must not produce an empty content name; "
        f"got {first!r} and {second!r}"
    )
    assert first != second, (
        "different configurations must not share one filename; "
        f"both resolved to {first!r}"
    )
