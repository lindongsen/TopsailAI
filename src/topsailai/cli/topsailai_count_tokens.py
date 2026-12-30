#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Count tokens for text or file content."""

# Self-locating bootstrap: a compiled entry is never given its own directory on
# sys.path, so resolve it here before any sibling import.
import os as _os
import sys as _sys

_module_file = globals().get("__file__", "")
for _candidate in (
    _module_file if _os.path.isabs(_module_file) else "",
    _sys.argv[0] if _sys.argv else "",
    "/proc/self/exe",
):
    if _candidate and _os.path.isfile(_candidate):
        _entry_dir = _os.path.dirname(_os.path.realpath(_candidate))
        for _path in (
            _os.path.dirname(_os.path.dirname(_entry_dir)),
            _entry_dir,
        ):
            if _path not in _sys.path:
                _sys.path.insert(0, _path)
        break

import argparse
import os
import json
import sys

import _import_topsailai

from topsailai.context.token import count_tokens

# change PWD after importing topsailai
PWD = os.getenv("TOPSAILAI_PWD")
if PWD:
    os.chdir(PWD)


def resolve_path(path: str) -> str:
    """Resolve a relative path against the original TOPSAILAI_PWD.

    Importing the parent project's source tree may change the current working
    directory (for example to TOPSAILAI_HOME). To keep file arguments working
    when invoked through the dispatcher script, relative paths are resolved
    against the directory where the user ran the command.
    """
    pwd = os.getenv("TOPSAILAI_PWD")
    if pwd and not os.path.isabs(path):
        return os.path.join(os.path.abspath(pwd), path)
    return path


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="topsailai_count_tokens",
        description="Count tokens for the provided text, file content, or stdin.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--text",
        type=str,
        help="Raw text to count tokens for. Use '-' to read the text from stdin.",
    )
    group.add_argument(
        "--file",
        type=str,
        help="Path to a file whose content will be counted. Use '-' to read from stdin.",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Paths to files whose content will be counted. Use '-' to read from stdin.",
    )
    parser.add_argument(
        "--encoding",
        type=str,
        default="cl100k_base",
        help="Tiktoken encoding name to use (default: cl100k_base).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit one structured JSON result instead of bare numbers",
    )
    return parser.parse_args()


def read_file(path: str) -> str:
    """Read text from a file using UTF-8 encoding."""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def read_input(path: str) -> str:
    """Read text from a file or stdin when path is '-'."""
    if path == "-":
        return sys.stdin.read()
    return read_file(path)


def count_file(path: str, encoding: str) -> int:
    """Read a file and return its token count."""
    text = read_file(path)
    return count_tokens(text, encoding_name=encoding)


def _emit_json(payload: dict) -> None:
    """Print one structured JSON result instead of human-readable numbers."""
    print(json.dumps(payload, ensure_ascii=True))


def main() -> int:
    """Entry point for the token counting CLI."""
    args = parse_args()

    if args.text is not None:
        if args.files:
            print(
                "Error: --text cannot be used with positional file arguments.",
                file=sys.stderr,
            )
            return 2
        text = sys.stdin.read() if args.text == "-" else args.text
        token_count = count_tokens(text, encoding_name=args.encoding)
        if args.json:
            # ``--text -`` reads stdin, so it reports the same source label as
            # ``--file -`` and the implicit stdin fallback.
            source = "stdin" if args.text == "-" else "text"
            _emit_json({"encoding": args.encoding, "source": source,
                        "count": token_count, "results": None})
            return 0
        print(token_count)
        return 0

    if args.file is not None:
        if args.files:
            print(
                "Error: --file cannot be used with positional file arguments.",
                file=sys.stderr,
            )
            return 2
        if args.file == "-":
            token_count = count_tokens(sys.stdin.read(), encoding_name=args.encoding)
            if args.json:
                _emit_json({"encoding": args.encoding, "source": "stdin",
                            "count": token_count, "results": None})
                return 0
            print(token_count)
            return 0
        file_path = resolve_path(args.file)
        if not os.path.isfile(file_path):
            print(f"Error: file not found: {args.file}", file=sys.stderr)
            return 1
        token_count = count_file(file_path, args.encoding)
        if args.json:
            _emit_json({"encoding": args.encoding, "source": "file",
                        "count": token_count, "results": None})
            return 0
        print(token_count)
        return 0

    if not args.files:
        # No input source was given: fall back to stdin so the command can be
        # used in a pipeline. Refuse to block when stdin is an interactive TTY.
        if sys.stdin.isatty():
            print(
                "Error: provide --text, --file, one or more file paths, or pipe text to stdin.",
                file=sys.stderr,
            )
            return 2
        token_count = count_tokens(sys.stdin.read(), encoding_name=args.encoding)
        if args.json:
            _emit_json({"encoding": args.encoding, "source": "stdin",
                        "count": token_count, "results": None})
            return 0
        print(token_count)
        return 0

    exit_code = 0
    results = []
    for path in args.files:
        if path == "-":
            text = sys.stdin.read()
            token_count = count_tokens(text, encoding_name=args.encoding)
            if args.json:
                results.append({"path": "-", "count": token_count, "error": None})
            else:
                print(f"{token_count} -")
            continue
        resolved = resolve_path(path)
        if not os.path.isfile(resolved):
            print(f"Error: file not found: {path}", file=sys.stderr)
            exit_code = 1
            if args.json:
                results.append({"path": path, "count": None, "error": "file_not_found"})
            continue
        token_count = count_file(resolved, args.encoding)
        if args.json:
            results.append({"path": path, "count": token_count, "error": None})
        else:
            print(f"{token_count} {path}")

    if args.json:
        _emit_json({"encoding": args.encoding, "source": "files",
                    "count": None, "results": results})
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
