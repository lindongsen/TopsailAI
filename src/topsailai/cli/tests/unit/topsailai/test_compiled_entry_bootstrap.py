"""Regression guard for the compiled CLI entry bootstrap.

A compiled entry is an ELF binary with an embedded interpreter. The interpreter
never puts the entry's own directory on ``sys.path``, so every ``cli/*.py``
entry must resolve it itself before importing a sibling module. This test
compiles a representative entry and runs it from a foreign working directory
with no ``PYTHONPATH``, which is the condition the deb install creates.

Author: DawsonLin
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile


CLI_ROOT = Path(__file__).resolve().parents[3]
SOURCE_ROOT = CLI_ROOT.parent.parent

BOOTSTRAP_MARKER = "# Self-locating bootstrap: a compiled entry is never given"

# An entry that imports ``cli_topsailai`` through ``_import_topsailai``, so the
# bootstrap alone must supply both the entry directory and the source root.
STANDALONE_ENTRY = "topsailai_agent_info.py"


def _compiled_entries() -> list[Path]:
    """Return the shebang-bearing entries the packager turns into binaries."""
    entries = []
    for path in sorted(CLI_ROOT.glob("*.py")):
        if path.is_symlink() or path.name == "_import_topsailai.py":
            continue
        with path.open("r", encoding="utf-8") as stream:
            if stream.readline().startswith("#!"):
                entries.append(path)
    return entries


def test_every_compiled_entry_carries_the_bootstrap() -> None:
    """Every compiled entry must resolve its own directory before importing."""
    missing = [
        path.name
        for path in _compiled_entries()
        if BOOTSTRAP_MARKER not in path.read_text(encoding="utf-8")
    ]
    assert not missing, f"compiled entries without the bootstrap: {missing}"


def test_bootstrap_precedes_the_first_sibling_import() -> None:
    """The bootstrap must run before any import that needs it on the path."""
    for path in _compiled_entries():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bootstrap_line = None
        first_sibling_line = None
        for node in tree.body:
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] in {"_import_topsailai", "cli_topsailai", "topsailai"}
                   for name in names):
                first_sibling_line = node.lineno
                break
        for lineno, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.startswith(BOOTSTRAP_MARKER):
                bootstrap_line = lineno
                break
        assert bootstrap_line is not None, path.name
        if first_sibling_line is not None:
            assert bootstrap_line < first_sibling_line, (
                f"{path.name}: bootstrap at {bootstrap_line} runs after the "
                f"sibling import at {first_sibling_line}"
            )


def _find_cython() -> str | None:
    """Return a Cython compiler command, or None when unavailable.

    The repo's test interpreter may not have Cython importable, but the system
    may still have a ``cython`` binary. Prefer the importable module, then fall
    back to the binary.
    """
    result = subprocess.run(
        [sys.executable, "-c", "import Cython"],
        capture_output=True,
    )
    if result.returncode == 0:
        return f"{sys.executable} -m cython"
    cython = shutil.which("cython")
    if cython is not None:
        return cython
    return None


def _find_system_python() -> str | None:
    """Return a Python interpreter that can link against libpython.

    The repo's test interpreter (uv-managed) may not ship libpython, but the
    system Python usually does. The compiled entry needs libpython to link.
    """
    for candidate in ("/usr/local/bin/python3.13", "/usr/bin/python3.13",
                      "/usr/bin/python3"):
        if Path(candidate).is_file():
            result = subprocess.run(
                [candidate, "-c",
                 "import sysconfig; import os; "
                 "libdir = sysconfig.get_config_var('LIBDIR'); "
                 "print('ok' if libdir and os.path.exists(libdir) else 'no')"],
                capture_output=True, text=True,
            )
            if result.returncode == 0 and result.stdout.strip() == "ok":
                return candidate
    return None


def _strip_bootstrap(source: str) -> str:
    """Return the source with the entire bootstrap block removed.

    The block starts at the marker line and ends at the ``break`` line that
    closes the candidate loop. Removing only the marker line would leave the
    bootstrap logic in place, so the negative control would still pass.
    """
    lines = source.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith(BOOTSTRAP_MARKER):
            start = index
            break
    if start is None:
        raise AssertionError("bootstrap marker not found")
    end = None
    for index in range(start, len(lines)):
        if lines[index].strip() == "break":
            end = index
            break
    if end is None:
        raise AssertionError("bootstrap block end not found")
    return "\n".join(lines[:start] + lines[end + 1:]) + "\n"


def test_compiled_entry_runs_without_pythonpath() -> None:
    """A compiled entry must run from a foreign cwd with no PYTHONPATH.

    This is the exact condition the deb install creates. The negative control
    compiles the same entry with the bootstrap removed and asserts that it
    fails, so the test cannot pass by accident.
    """
    cython_cmd = _find_cython()
    system_python = _find_system_python()
    if cython_cmd is None or system_python is None or shutil.which("gcc") is None:
        import pytest

        pytest.skip("Cython, system Python with libpython, or gcc unavailable")

    entry = CLI_ROOT / STANDALONE_ENTRY
    source = entry.read_text(encoding="utf-8")
    assert BOOTSTRAP_MARKER in source

    # Get the include directory from the system Python, not the test interpreter.
    include_result = subprocess.run(
        [system_python, "-c",
         "import sysconfig; print(sysconfig.get_paths()['include'])"],
        capture_output=True, text=True, check=True,
    )
    include_dir = include_result.stdout.strip()

    with tempfile.TemporaryDirectory() as tmpdir:
        build = Path(tmpdir) / "build"
        build.mkdir()

        # Copy the entry and its dependencies into the build directory.
        shutil.copy(entry, build / entry.name)
        shutil.copy(CLI_ROOT / "_import_topsailai.py", build / "_import_topsailai.py")
        shutil.copytree(CLI_ROOT / "cli_topsailai", build / "cli_topsailai")

        def compile_entry(name: str, text: str) -> Path:
            target = build / name
            target.write_text(text, encoding="utf-8")
            subprocess.run(
                [*cython_cmd.split(), "--embed", name],
                cwd=build, check=True, capture_output=True,
            )
            # Cython generates <name>.c, not <name>.py.c
            c_file = build / (name.removesuffix(".py") + ".c")
            binary = build / name.removesuffix(".py")
            subprocess.run(
                ["gcc", "-fPIC", f"-I{include_dir}",
                 c_file.name, "-o", binary.name, "-lpython3.13"],
                cwd=build, check=True, capture_output=True,
            )
            return binary
        with_bootstrap = compile_entry(entry.name, source)
        without_bootstrap = compile_entry(
            "no_bootstrap.py",
            _strip_bootstrap(source),
        )

        env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}

        fixed = subprocess.run(
            [str(with_bootstrap), "--help"],
            cwd="/", env=env, capture_output=True, text=True,
        )
        assert fixed.returncode == 0, fixed.stderr

        broken = subprocess.run(
            [str(without_bootstrap), "--help"],
            cwd="/", env=env, capture_output=True, text=True,
        )
        assert broken.returncode != 0, (
            "the negative control ran without the bootstrap; the test proves "
            "nothing"
        )
