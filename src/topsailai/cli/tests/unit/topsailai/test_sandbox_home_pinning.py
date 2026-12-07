"""Contract tests for pinning the shared agent home before confinement.

The pnut configuration rewrites HOME to a private scratch directory so git reads
a temporary safe.directory override. A home resolved from HOME after that rewrite
names a directory no other process can see, so every session file lands in a
tmpfs and the host CLI cannot list the session.

These tests pin the rule that both confinement entry points export the shared
home before exec'ing pnut, and that the value they export is the one the renderer
already used.

Author: DawsonLin
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest


CLI_ROOT = Path(__file__).resolve().parents[3]
SANDBOX_HELPER = CLI_ROOT.parent / "bin" / "_sandbox_exec.sh"

# The probe stands in for pnut: it records the environment the confined command
# would receive, so the assertion is about the real exported value rather than
# about the text of the script.
PROBE = """#!/usr/bin/env bash
printf 'TOPSAILAI_HOME=%s\\n' "${TOPSAILAI_HOME-<unset>}"
printf 'HOME=%s\\n' "${HOME-<unset>}"
"""


def _run_entry_point(
    entry_point: str,
    *,
    topsailai_home: str | None,
    home: str,
    tmp_path: Path,
) -> dict[str, str]:
    """Invoke a confinement entry point and return the probe's environment.

    ``_sandbox_config`` and ``_sandbox_pnut`` are replaced so the function
    reaches its export and exec without needing a real pnut install, while the
    export statement itself stays the shipped one.
    """
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    probe = tmp_path / "pnut-probe"
    probe.write_text(PROBE)
    probe.chmod(0o755)
    config = tmp_path / "pnut.toml"
    config.write_text("")

    script = f'source "{SANDBOX_HELPER}"\n'
    script += "_sandbox_inside() { return 1; }\n"
    script += f'_sandbox_config() {{ printf "%s" "{config}"; }}\n'
    script += f'_sandbox_pnut() {{ printf "%s" "{probe}"; }}\n'
    script += f"{entry_point} true\n"

    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home}
    if topsailai_home is not None:
        env["TOPSAILAI_HOME"] = topsailai_home

    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr

    values: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values


@pytest.mark.parametrize("entry_point", ["sandbox_exec", "sandbox_reexec"])
@pytest.mark.parametrize("topsailai_home", [None, ""])
def test_entry_point_exports_the_shared_home(
    entry_point: str, topsailai_home: str | None, tmp_path: Path
) -> None:
    """An unset or empty home must still reach the confined command as a real path.

    Both spellings mean "use the default", and the default is the operator's own
    home. Without the export the confined command would inherit the empty value
    and resolve its own home from the rewritten HOME instead.
    """
    home = tmp_path / "operator-home"
    values = _run_entry_point(
        entry_point,
        topsailai_home=topsailai_home,
        home=str(home),
        tmp_path=tmp_path,
    )

    assert values["TOPSAILAI_HOME"] == str(home / ".topsailai")
    # HOME is deliberately left as the caller set it: the rewrite belongs to the
    # configuration, and overriding it here would break the git override.
    assert values["HOME"] == str(home)


@pytest.mark.parametrize("entry_point", ["sandbox_exec", "sandbox_reexec"])
def test_entry_point_preserves_a_configured_home(
    entry_point: str, tmp_path: Path
) -> None:
    """A configured home must be forwarded unchanged, not replaced by the default."""
    values = _run_entry_point(
        entry_point,
        topsailai_home="/srv/agent-home",
        home=str(tmp_path / "operator-home"),
        tmp_path=tmp_path,
    )

    assert values["TOPSAILAI_HOME"] == "/srv/agent-home"


def test_home_helper_matches_the_renderer_default(tmp_path: Path) -> None:
    """The helper and the renderer must agree, because the template is rendered
    with one value and the confined process is told another if they diverge."""
    if not SANDBOX_HELPER.is_file():
        pytest.skip(f"sandbox helper not present: {SANDBOX_HELPER}")

    # A synthetic home keeps the assertion independent of the machine running the
    # test, and proves the helper derives the default rather than reading a value
    # that happens to be correct on one host.
    home = tmp_path / "operator-home"

    script = f'source "{SANDBOX_HELPER}"\n'
    script += 'printf "helper=%s\\n" "$(_sandbox_home)"\n'
    script += 'printf "renderer=%s\\n" "${TOPSAILAI_HOME:-${HOME}/.topsailai}"\n'

    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home)},
    )
    assert result.returncode == 0, result.stderr

    values = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )
    expected = str(home / ".topsailai")
    assert values["helper"] == values["renderer"] == expected
