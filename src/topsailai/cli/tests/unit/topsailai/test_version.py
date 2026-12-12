#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the version contract.

The contract has four parts, and each one breaks in its own way when it lies:
the record the packager writes, the nine-field document the CLI renders, the
raw-argument scan that answers a version request after a positional argument,
and the single source of truth that keeps ``VERSION`` and ``pyproject.toml``
from drifting apart.

Author: DawsonLin
"""

import json
import os
import sys
import tempfile
import unittest
from io import StringIO
from unittest.mock import patch

# Ensure the CLI source is importable.
CLI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, CLI_DIR)

from cli_topsailai import core
from cli_topsailai import version as version_module

def _find_project_root():
    """Return the repository root by walking up to the directory holding pyproject.toml.

    Counting ``..`` segments breaks the moment this file moves, and the drift
    guard below is worthless if it silently reads the wrong tree. Anchoring on a
    file that only exists at the root keeps the lookup correct by construction.
    """
    current = os.path.dirname(os.path.abspath(__file__))
    while True:
        if os.path.isfile(os.path.join(current, "pyproject.toml")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            raise RuntimeError("pyproject.toml not found above " + __file__)
        current = parent


PROJECT_ROOT = _find_project_root()


def _read_project_file(name):
    """Return the stripped content of a project-root file."""
    with open(os.path.join(PROJECT_ROOT, name), "r", encoding="utf-8") as handle:
        return handle.read().strip()


class VersionFilePathTest(unittest.TestCase):
    """Pin where the reader looks for the generated record."""

    def test_path_is_beside_the_package_root(self):
        """The record sits beside the package root, three levels above this file."""
        expected = os.path.join(
            os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(version_module.__file__)))
            ),
            version_module.VERSION_FILE_NAME,
        )
        self.assertEqual(version_module.get_version_file_path(), expected)

    def test_path_matches_the_packaged_layout(self):
        """The resolved path is the one the packager writes into the package."""
        self.assertTrue(
            version_module.get_version_file_path().endswith(
                os.path.join("topsailai", version_module.VERSION_FILE_NAME)
            )
        )

    def test_path_agrees_with_the_packaged_project_base(self):
        """The record sits inside the tree the packager maps onto the install path.

        ``_import_topsailai.PROJECT_FOLDER_BASE`` is the repository root the
        packager maps to ``lib_home``, so deriving the record from it and from
        this module must name the same file. A disagreement would mean the CLI
        reads a path the packager never writes.
        """
        import _import_topsailai

        expected = os.path.join(
            _import_topsailai.PROJECT_FOLDER_BASE,
            "topsailai",
            version_module.VERSION_FILE_NAME,
        )
        self.assertEqual(version_module.get_version_file_path(), expected)


class SingleSourceOfTruthTest(unittest.TestCase):
    """Pin ``VERSION`` as the one place the product version is written.

    ``pyproject.toml`` keeps its own copy because the Python packaging toolchain
    reads that field directly. A copy is only safe while it cannot drift, so the
    equality is asserted here rather than trusted.
    """

    def test_version_file_exists_and_is_a_product_version(self):
        """``VERSION`` holds ``0.x.y`` and nothing else."""
        content = _read_project_file("VERSION")
        parts = content.split(".")
        self.assertEqual(len(parts), 3, f"VERSION is not 0.x.y: {content!r}")
        self.assertTrue(all(part.isdigit() for part in parts), content)

    def test_pyproject_declares_a_dynamic_version(self):
        """The packaging metadata must not carry a second copy of the version.

        A literal ``version`` in ``pyproject.toml`` is a second answer to the
        same question, and the two answers drift the moment one is edited. The
        declaration is asserted instead of a value, so the guard fails if a
        literal is ever reintroduced.
        """
        import tomllib

        with open(os.path.join(PROJECT_ROOT, "pyproject.toml"), "rb") as handle:
            document = tomllib.load(handle)
        project = document["project"]
        self.assertNotIn(
            "version",
            project,
            "pyproject.toml carries a literal version; declare it dynamic instead",
        )
        self.assertIn(
            "version",
            project.get("dynamic", []),
            "pyproject.toml must declare 'version' in its dynamic list",
        )
        # A dynamic declaration without a source is worse than a literal: the
        # build still succeeds and silently stamps 0.0.0, so the artifact lies
        # about its version while every exit code reports success.
        source = document.get("tool", {}).get("setuptools", {}).get("dynamic", {})
        self.assertEqual(
            source.get("version"),
            {"file": "VERSION"},
            "pyproject.toml must read the dynamic version from the VERSION file",
        )

    def test_build_yaml_carries_no_version_number(self):
        """A version in the build configuration is a second answer to one question."""
        content = _read_project_file(os.path.join("build", "build.yaml"))
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            self.assertFalse(
                stripped.startswith("version:"),
                f"build.yaml still carries a version number: {stripped}",
            )


class ReadVersionInfoTest(unittest.TestCase):
    """Pin the record schema and every fallback path."""

    def setUp(self):
        """Create an isolated directory for record fixtures."""
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)

    def _write(self, content):
        """Write ``content`` to a record file and return its path."""
        path = os.path.join(self._temp_dir.name, "version")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def test_reads_a_complete_record(self):
        """A well-formed record is returned with every field intact."""
        record = {
            "schema_version": 2,
            "component": "topsailai",
            "version": "0.1.0",
            "commit": "c8d14e294fc6ebf640338dfc42798c3956fb031b",
            "treeState": "clean",
            "buildDate": "2026-12-11T04:46:00Z",
            "toolchain": "3.13.7",
            "compiler": "cpython",
            "os": "linux",
            "arch": "x86_64",
        }
        path = self._write(json.dumps(record))

        self.assertEqual(version_module.read_version_info(path), record)
        self.assertEqual(version_module.get_version_string(path), "0.1.0")

    def test_absent_record_falls_back_silently(self):
        """A source checkout has no record, and that is not an error."""
        path = os.path.join(self._temp_dir.name, "absent")
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            self.assertIsNone(version_module.read_version_info(path))
            self.assertEqual(
                version_module.get_version_string(path),
                version_module.UNKNOWN_VERSION,
            )

        self.assertEqual(stderr.getvalue(), "")

    def test_invalid_json_falls_back_with_a_warning(self):
        """A corrupt record reports the fallback and explains itself on stderr."""
        path = self._write("not json")
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            self.assertEqual(
                version_module.get_version_string(path),
                version_module.UNKNOWN_VERSION,
            )

        self.assertIn("[WARN]", stderr.getvalue())
        self.assertIn("not valid JSON", stderr.getvalue())

    def test_non_string_version_falls_back(self):
        """A record that cannot name a build is not a version."""
        path = self._write(json.dumps({"schema_version": 2, "version": 123}))
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            self.assertEqual(
                version_module.get_version_string(path),
                version_module.UNKNOWN_VERSION,
            )

        self.assertIn("no usable 'version' string", stderr.getvalue())

    def test_blank_version_falls_back(self):
        """Whitespace is not a version either."""
        path = self._write(json.dumps({"version": "   "}))

        with patch("sys.stderr", StringIO()):
            self.assertEqual(
                version_module.get_version_string(path),
                version_module.UNKNOWN_VERSION,
            )

    def test_non_object_json_falls_back(self):
        """A JSON array is not a record."""
        path = self._write(json.dumps(["0.1.0"]))
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            self.assertEqual(
                version_module.get_version_string(path),
                version_module.UNKNOWN_VERSION,
            )

        self.assertIn("not a JSON object", stderr.getvalue())

    def test_oversized_record_is_rejected_without_parsing(self):
        """A file above the size bound is not read into memory."""
        path = self._write(
            json.dumps({"version": "x" * (version_module.MAX_VERSION_FILE_BYTES + 1)})
        )
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            self.assertEqual(
                version_module.get_version_string(path),
                version_module.UNKNOWN_VERSION,
            )

        self.assertIn("above the", stderr.getvalue())

    def test_unknown_keys_are_tolerated(self):
        """A newer packager may add fields without breaking an older reader."""
        path = self._write(json.dumps({"version": "0.1.0", "future_field": True}))

        self.assertEqual(version_module.get_version_string(path), "0.1.0")

    def test_unknown_schema_version_still_reads_known_fields(self):
        """A schema bump warns but does not discard a readable version."""
        path = self._write(json.dumps({"schema_version": 99, "version": "1.2.3"}))
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            self.assertEqual(version_module.get_version_string(path), "1.2.3")

        self.assertIn("schema_version", stderr.getvalue())

    def test_missing_commit_key_is_not_an_error(self):
        """A build without git records no commit, and that is valid."""
        path = self._write(json.dumps({"schema_version": 2, "version": "1.2.3"}))
        stderr = StringIO()

        with patch("sys.stderr", stderr):
            record = version_module.read_version_info(path)

        self.assertEqual(record["version"], "1.2.3")
        self.assertNotIn("commit", record)
        self.assertEqual(stderr.getvalue(), "")


class VersionDocumentTest(unittest.TestCase):
    """Pin the nine-field document and both renderings."""

    def setUp(self):
        """Create an isolated directory for record fixtures."""
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)

    def _document(self, record=None):
        """Return a document built from ``record``, or from no record."""
        if record is None:
            path = os.path.join(self._temp_dir.name, "absent")
        else:
            path = os.path.join(self._temp_dir.name, "version")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(record))
        return version_module.build_version_document("topsailai", path)

    def test_every_field_is_present_without_a_record(self):
        """A consumer never has to test for a missing key."""
        document = self._document()
        self.assertEqual(tuple(document), version_module.VERSION_FIELDS)
        self.assertEqual(len(document), 9)
        self.assertEqual(document["version"], "0.0.0-unpackaged")
        self.assertEqual(document["commit"], "unknown")
        self.assertEqual(document["treeState"], "unknown")
        self.assertEqual(document["buildDate"], "unknown")

    def test_runtime_fields_are_filled_from_the_process(self):
        """A source checkout stays informative instead of blank."""
        document = self._document()
        self.assertNotEqual(document["toolchain"], "unknown")
        self.assertNotEqual(document["compiler"], "unknown")
        self.assertNotEqual(document["os"], "unknown")
        self.assertNotEqual(document["arch"], "unknown")

    def test_component_is_the_bare_binary_name(self):
        """A pasted block must name the program, not a file."""
        self.assertEqual(
            version_module.build_version_document("topsailai.py")["component"],
            "topsailai",
        )
        self.assertEqual(
            version_module.build_version_document("/usr/bin/topsailai")["component"],
            "topsailai",
        )

    def test_human_layout_puts_the_version_on_the_first_line(self):
        """``head -1`` and ``awk 'NR==1{print $2}'`` are the common machine uses."""
        document = self._document({"version": "0.1.0"})
        lines = version_module.format_version_human(document).splitlines()
        self.assertEqual(lines[0], "topsailai 0.1.0")
        self.assertEqual(lines[0].split()[1], "0.1.0")

    def test_human_layout_aligns_every_value_in_one_column(self):
        """Labels are padded so the values start in the same column."""
        document = self._document({"version": "0.1.0"})
        lines = version_module.format_version_human(document).splitlines()[1:]
        columns = {line.index(line.split()[1]) for line in lines}
        self.assertEqual(len(columns), 1, f"values start at {sorted(columns)}")

    def test_human_layout_repeats_the_platform_only_for_toolchain(self):
        """``os`` and ``arch`` are separate keys, so only this line repeats them."""
        document = self._document({"version": "0.1.0"})
        text = version_module.format_version_human(document)
        toolchain_line = [line for line in text.splitlines() if "toolchain:" in line][0]
        self.assertIn(f"{document['os']}/{document['arch']}", toolchain_line)

    def test_json_layout_is_one_line_with_a_fixed_field_order(self):
        """JSON is the stable contract for scripts."""
        document = self._document({"version": "0.1.0"})
        rendered = version_module.format_version_json(document)
        self.assertNotIn("\n", rendered)
        self.assertEqual(tuple(json.loads(rendered)), version_module.VERSION_FIELDS)

    def test_json_layout_keeps_the_full_commit(self):
        """``commit`` is a pure 40-character hash that ``git cat-file -t`` accepts."""
        full = "c8d14e294fc6ebf640338dfc42798c3956fb031b"
        document = self._document({"version": "0.1.0", "commit": full})
        self.assertEqual(json.loads(version_module.format_version_json(document))["commit"], full)

    def test_dirty_tree_is_a_separate_field_not_a_suffix(self):
        """A ``-dirty`` suffix would make ``commit`` unparseable."""
        full = "c8d14e294fc6ebf640338dfc42798c3956fb031b"
        document = self._document({"version": "0.1.0", "commit": full, "treeState": "dirty"})
        parsed = json.loads(version_module.format_version_json(document))
        self.assertEqual(parsed["treeState"], "dirty")
        self.assertEqual(parsed["commit"], full)
        self.assertNotIn("dirty", parsed["commit"])


class VersionRequestScanTest(unittest.TestCase):
    """Pin the raw-argument scan that recognises a version request."""

    def test_plain_spellings_are_requests(self):
        """Both GNU spellings answer."""
        for argv in (["-v"], ["--version"]):
            self.assertEqual(version_module.parse_version_request(argv), (True, False))

    def test_request_survives_a_positional_argument(self):
        """argparse stops at the first positional, so the scan must not."""
        for argv in (["workspace", "-v"], ["list", "-v"], ["workspace", "list", "--version"]):
            self.assertEqual(version_module.parse_version_request(argv), (True, False))

    def test_option_value_is_not_a_request(self):
        """``--read-doc -v`` names a file, not a version request."""
        self.assertEqual(
            version_module.parse_version_request(
                ["--read-doc", "-v"], core.value_consuming_options()
            ),
            (False, False),
        )

    def test_optional_value_option_does_not_swallow_the_request(self):
        """``-m`` declares ``nargs="?"``, so ``-m -v`` is still a request."""
        self.assertEqual(
            version_module.parse_version_request(["-m", "-v"], core.value_consuming_options()),
            (True, False),
        )

    def test_format_option_is_derived_from_the_parser(self):
        """``-f/--format`` consumes a value, so ``-f -v`` is not a request.

        The set is derived from the parser rather than restated in a second
        list, so a newly declared value-consuming option is covered without a
        second edit. ``-f`` was missing from the hand-maintained list.
        """
        consuming = core.value_consuming_options()
        self.assertIn("-f", consuming)
        self.assertIn("--format", consuming)
        self.assertEqual(
            version_module.parse_version_request(["-f", "-v"], consuming),
            (False, False),
        )

    def test_json_is_parsed_from_the_raw_arguments(self):
        """``--json`` has the same positional problem as the version flag."""
        self.assertEqual(
            version_module.parse_version_request(["workspace", "--version", "--json"]),
            (True, True),
        )

    def test_explicit_json_false_asks_for_the_human_layout(self):
        """``--json=false`` is a request for the readable form."""
        self.assertEqual(
            version_module.parse_version_request(["--version", "--json=false"]),
            (True, False),
        )

    def test_terminator_ends_option_parsing(self):
        """Everything after ``--`` is a positional argument."""
        self.assertEqual(
            version_module.parse_version_request(["--", "-v"]), (False, False)
        )


class VersionOptionTest(unittest.TestCase):
    """Pin the CLI surface that reports the build identity."""

    def _run(self, argv):
        """Run ``core.main`` and return its stdout and exit code."""
        stdout = StringIO()
        with patch("sys.stdout", stdout):
            with self.assertRaises(SystemExit) as result:
                core.main(argv)
        return stdout.getvalue(), result.exception.code

    def test_long_and_short_option_print_the_same_document(self):
        """``-v`` is an alias, not a second output format."""
        short_output, short_code = self._run(["-v"])
        long_output, long_code = self._run(["--version"])
        self.assertEqual(short_output, long_output)
        self.assertEqual(short_code, 0)
        self.assertEqual(long_code, 0)

    def test_output_starts_with_the_component_and_the_version(self):
        """The first line is the machine-readable one."""
        output, _code = self._run(["--version"])
        first_line = output.splitlines()[0]
        self.assertEqual(first_line.split()[0], "topsailai")
        self.assertEqual(first_line.split()[1], version_module.UNKNOWN_VERSION)

    def test_json_option_prints_one_parsable_object(self):
        """``--json`` replaces the readable layout rather than appending to it."""
        output, code = self._run(["--version", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(output.splitlines()), 1)
        parsed = json.loads(output)
        self.assertEqual(tuple(parsed), version_module.VERSION_FIELDS)

    def test_subcommand_version_request_does_not_run_the_subcommand(self):
        """``workspace -v`` answers the version request instead of listing tasks."""
        output, code = self._run(["workspace", "-v"])
        self.assertEqual(code, 0)
        self.assertEqual(output.splitlines()[0].split()[0], "topsailai")

    def test_help_lists_the_short_option(self):
        """The alias is discoverable in help output."""
        stdout = StringIO()
        with patch("sys.stdout", stdout):
            with self.assertRaises(SystemExit) as result:
                core.main(["--help"])

        self.assertEqual(result.exception.code, 0)
        self.assertIn("-v, --version", stdout.getvalue())

    def test_module_has_no_hardcoded_version_constant(self):
        """A second copy of the version is exactly what this change removed."""
        self.assertFalse(hasattr(core, "__version__"))


if __name__ == "__main__":
    unittest.main()
