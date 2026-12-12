"""Read the build identity from the packaging-generated ``version`` file.

Author: DawsonLin

The packaging tool writes a small JSON record beside this package at build time,
so an installed CLI can report the exact build it belongs to. The record is the
single source of truth: nothing in this module hardcodes a version, because a
second copy of that fact is what this module exists to remove.

The file is a build artifact and is absent in a source checkout. A missing file
is therefore normal, not an error, and the reader falls back to
:data:`UNKNOWN_VERSION`.

A version request must never fail. Every failure mode -- absent file, unreadable
file, oversized file, invalid JSON, wrong field type -- logs one warning to
stderr and falls back to the documented placeholder. The warning goes to stderr
so stdout stays a single parseable document.

The record carries the *base* product version ``0.x.y``, never the packaging
revision. A development package is versioned
``0.x.y-0.dev<timestamp>.<short-commit>`` while the binary inside it reports
``0.1.0``; the ``-0.dev...`` segment is Debian revision metadata, so injecting
it here would make the binary claim a version the product does not have.
"""

from __future__ import annotations

import json
import os
import platform
import sys
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: Name of the generated record, relative to the package root.
VERSION_FILE_NAME = "version"

#: Fallback reported when no usable record exists. It is not a plausible
#: release number, so a source checkout cannot be mistaken for a shipped build.
UNKNOWN_VERSION = "0.0.0-unpackaged"

#: Fallback for a field the build could not determine. It is distinct from a
#: real value and from an empty string, so a consumer can tell "not injected"
#: from "injected but blank".
UNKNOWN_FIELD = "unknown"

#: Upper bound on the record size. The real record is a few hundred bytes, so a
#: larger file is not a record and must not be parsed into memory.
MAX_VERSION_FILE_BYTES = 4096

#: Schema version this reader understands.
SUPPORTED_SCHEMA_VERSION = 2

#: The nine keys every version document carries, in their fixed order. The
#: order is declared here rather than derived from a dict so the JSON output is
#: stable and a script can rely on it.
VERSION_FIELDS = (
    "component",
    "version",
    "commit",
    "treeState",
    "buildDate",
    "toolchain",
    "compiler",
    "os",
    "arch",
)

#: Width of the label column in the human-readable layout. The longest label
#: fixes the column, so adding a longer label later requires re-padding every
#: line rather than only the new one.
_LABEL_WIDTH = len("treeState:")


def get_version_file_path() -> str:
    """Return the absolute path of the generated ``version`` record.

    This module lives at ``<package-root>/cli_topsailai/version.py``, so the
    package root is three levels up. The packager maps the source package
    directory onto the same installed path, so one walk resolves both layouts.
    """
    package_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(package_root, VERSION_FILE_NAME)


def _warn(message: str) -> None:
    """Report a non-fatal version-record problem on stderr."""
    print(f"[WARN] {message}", file=sys.stderr)


def read_version_info(path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return the parsed version record, or ``None`` when it is unusable.

    ``None`` means "no usable record", which the caller renders as
    :data:`UNKNOWN_VERSION`. A record whose ``version`` field is not a non-empty
    string is treated as unusable, because a record that cannot name a build is
    not a version.
    """
    record_path = path or get_version_file_path()

    try:
        size = os.path.getsize(record_path)
    except OSError:
        # Absent file is the normal source-checkout case; stay silent.
        return None

    if size > MAX_VERSION_FILE_BYTES:
        _warn(
            f"version record {record_path} is {size} bytes, above the "
            f"{MAX_VERSION_FILE_BYTES}-byte limit; reporting {UNKNOWN_VERSION}"
        )
        return None

    try:
        with open(record_path, "r", encoding="utf-8") as handle:
            content = handle.read(MAX_VERSION_FILE_BYTES + 1)
    except OSError as error:
        _warn(f"cannot read version record {record_path}: {error}; reporting {UNKNOWN_VERSION}")
        return None

    try:
        record = json.loads(content)
    except (ValueError, UnicodeDecodeError) as error:
        _warn(f"version record {record_path} is not valid JSON: {error}; reporting {UNKNOWN_VERSION}")
        return None

    if not isinstance(record, dict):
        _warn(f"version record {record_path} is not a JSON object; reporting {UNKNOWN_VERSION}")
        return None

    version = record.get("version")
    if not isinstance(version, str) or not version.strip():
        _warn(
            f"version record {record_path} has no usable 'version' string; "
            f"reporting {UNKNOWN_VERSION}"
        )
        return None

    schema_version = record.get("schema_version")
    if schema_version is not None and schema_version != SUPPORTED_SCHEMA_VERSION:
        _warn(
            f"version record {record_path} declares schema_version "
            f"{schema_version!r}, expected {SUPPORTED_SCHEMA_VERSION}; "
            "reading the known fields anyway"
        )

    return record


def get_version_string(path: Optional[str] = None) -> str:
    """Return the build version, or :data:`UNKNOWN_VERSION` when unavailable."""
    record = read_version_info(path)
    if record is None:
        return UNKNOWN_VERSION
    return record["version"].strip()


def _runtime_toolchain() -> str:
    """Return the interpreter version string, with no platform.

    The platform belongs in the separate ``os`` and ``arch`` keys, so repeating
    it here would give one fact two homes.
    """
    return platform.python_version()


def _runtime_compiler() -> str:
    """Return the compiler that produced the running code.

    A compiled build reports the Cython/C compiler pair; an interpreted run
    reports the interpreter implementation. The value is always knowable, so it
    never falls back to :data:`UNKNOWN_FIELD`.
    """
    implementation = platform.python_implementation()
    if implementation == "CPython":
        return "cpython"
    return implementation.lower()


def _runtime_os() -> str:
    """Return the target operating system name."""
    return sys.platform if sys.platform else UNKNOWN_FIELD


def _runtime_arch() -> str:
    """Return the target architecture name."""
    machine = platform.machine()
    return machine if machine else UNKNOWN_FIELD


def normalize_component(component: str) -> str:
    """Return the binary name with no directory and no extension.

    The rule requires the bare name, because an operator who receives a pasted
    block must be able to tell which program answered, and ``topsailai.py``
    names a file rather than the program. A caller may pass either form.
    """
    name = os.path.basename(component.strip())
    stem, _extension = os.path.splitext(name)
    return stem or name


def build_version_document(
    component: str, path: Optional[str] = None
) -> Dict[str, str]:
    """Return the nine-field version document for *component*.

    Every key is always present. A field the build record does not carry falls
    back to :data:`UNKNOWN_FIELD`, and a missing record falls back to
    :data:`UNKNOWN_VERSION` for the version and :data:`UNKNOWN_FIELD` for the
    rest, so a consumer never has to test for a missing key.

    ``os``, ``arch``, ``toolchain`` and ``compiler`` describe the process that
    is answering, so they are read from the runtime when the record does not
    carry them. That keeps a source checkout informative instead of blank.
    """
    record = read_version_info(path) or {}

    def _field(key: str, fallback: str) -> str:
        """Return a non-empty string field, or *fallback*."""
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        return fallback

    return {
        "component": normalize_component(component),
        "version": _field("version", UNKNOWN_VERSION),
        "commit": _field("commit", UNKNOWN_FIELD),
        "treeState": _field("treeState", UNKNOWN_FIELD),
        "buildDate": _field("buildDate", UNKNOWN_FIELD),
        "toolchain": _field("toolchain", _runtime_toolchain()),
        "compiler": _field("compiler", _runtime_compiler()),
        "os": _field("os", _runtime_os()),
        "arch": _field("arch", _runtime_arch()),
    }


def format_version_human(document: Dict[str, str]) -> str:
    """Render *document* in the human-readable layout.

    The first line carries the component name and the version, because the two
    most common machine uses are ``head -1`` and ``awk 'NR==1{print $2}'``. A
    layout that puts the version last forces every caller into ``tail -1`` or a
    ``grep``, which breaks when the detail lines change.

    Labels are padded so every value starts in the same column. ``toolchain``
    repeats the platform here, because this layout has no separate keys for it.
    """
    lines = [f"{document['component']} {document['version']}"]
    for key in VERSION_FIELDS[2:]:
        value = document[key]
        if key == "toolchain":
            value = f"{value} {document['os']}/{document['arch']}"
        label = f"{key}:".ljust(_LABEL_WIDTH)
        lines.append(f"  {label} {value}")
    return "\n".join(lines)


def format_version_json(document: Dict[str, str]) -> str:
    """Render *document* as one JSON object on one line.

    JSON is the stable contract for scripts, so it is a single line that
    ``grep``, ``cut`` and ``jq -r`` all read, and the field order is fixed by
    :data:`VERSION_FIELDS` rather than by a dict's insertion order.
    """
    ordered = {key: document[key] for key in VERSION_FIELDS}
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


def render_version(component: str, as_json: bool = False, path: Optional[str] = None) -> str:
    """Return the version output for *component* in the requested layout."""
    document = build_version_document(component, path)
    if as_json:
        return format_version_json(document)
    return format_version_human(document)


def parse_version_request(
    argv: List[str], value_options: Iterable[str] = ()
) -> Tuple[bool, bool]:
    """Return ``(is_version_request, wants_json)`` for the raw arguments.

    The scan reads the raw arguments instead of the parsed namespace, because
    ``argparse`` stops at the first positional argument: ``list -v`` never
    reaches the top-level flag set, so a parsed-only check silently runs the
    subcommand instead of answering the version request.

    ``value_options`` names every option that consumes the following argument.
    A ``-v`` in that position is another option's value, not a version request,
    so ``--tls-certificate-file -v`` names a file. The caller derives that set
    from the same declaration the parser uses, so a new option is covered
    without a second list to maintain.

    ``--json`` is parsed here for the same positional reason. It honours the
    ``--`` terminator, which ends option parsing, and an explicit
    ``--json=false``, which is a request for the human-readable layout.
    """
    value_option_set = set(value_options)
    is_version = False
    wants_json = False
    skip_next = False
    options_ended = False

    for argument in argv:
        if skip_next:
            skip_next = False
            continue
        if options_ended:
            continue
        if argument == "--":
            options_ended = True
            continue
        if argument in value_option_set:
            skip_next = True
            continue
        if argument in ("-v", "--version"):
            is_version = True
            continue
        if argument == "--json":
            wants_json = True
            continue
        if argument.startswith("--json="):
            wants_json = argument.split("=", 1)[1].strip().lower() not in (
                "false", "0", "no", "off",
            )

    return is_version, wants_json


def emit_version(component: str, as_json: bool = False) -> None:
    """Print the version document and exit successfully.

    The answer goes to stdout only, with one trailing newline and no colour, so
    a redirect produces a clean document and ``$(cmd --version)`` receives it.
    Nothing is written to stderr, because a version query that reports a
    failure contradicts the answer it just printed.
    """
    print(render_version(component, as_json=as_json))
    sys.exit(0)


def handle_version_request(
    component: str, argv: List[str], value_options: Iterable[str] = ()
) -> None:
    """Answer a version request in *argv* and exit, or return silently.

    Every entry point calls this before it validates configuration or parses
    its own arguments, so a binary with no configuration still reports its
    version and a version request never becomes a configuration error.
    """
    is_version, wants_json = parse_version_request(argv, value_options)
    if is_version:
        emit_version(component, as_json=wants_json)
