"""Report total token usage grouped by LLM model, with an optional start time.

Author: DawsonLin

Two on-disk stores answer this question, and they answer different questions:

* The per-model cumulative documents under ``{TOPSAILAI_HOME}/workspace/stats``
  (``*.model.stats.json``) hold monotonic all-time totals per model. They are
  the authoritative source for "how much has this model consumed in total".
* The per-attempt records under ``{TOPSAILAI_HOME}/workspace/task``
  (``*.session.stats.jsonl``) are cumulative snapshots per
  ``(pid, model_instance_id)`` chain. They are the only source that carries a
  timestamp, so they are the only source that can answer "how much was consumed
  since a start time".

Windowed attribution therefore reads the per-attempt store and converts each
chain's cumulative ``total_*`` counters into per-attempt deltas. The
``current_*`` counters are deliberately not used: they reset when the context
is compacted, so they are not monotonic and would produce negative deltas.

A chain whose first retained record is not ``attempt_seq == 1`` has an unknown
baseline (its earlier records were rotated away), so its first retained delta is
reported as ``partial`` instead of being silently treated as a full baseline.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from cli_topsailai.colors import Colors
from cli_topsailai.paths import get_topsailai_home

# The per-model cumulative documents and the per-attempt records live under
# these two workspace subfolders. The constants are re-derived here instead of
# imported from the core package so the CLI keeps working when the core package
# is not importable (a compiled entry only guarantees the CLI package).
_STATS_SUBDIR = os.path.join("workspace", "stats")
_TASK_SUBDIR = os.path.join("workspace", "task")
_MODEL_DOC_SUFFIX = ".model.stats.json"
_ATTEMPT_SUFFIX = ".session.stats.jsonl"

# The cumulative token counters per attempt record. They are monotonic within
# one ``(pid, model_instance_id)`` chain, which is what makes delta attribution
# possible. ``cached`` may be absent (unknown cache state) and then counts zero.
_TOKEN_FIELDS = (
    ("prompt", "total_prompt_tokens"),
    ("completion", "total_completion_tokens"),
    ("cached", "total_cached_tokens"),
)

# Exit statuses, kept distinct so a caller can tell the failure classes apart.
_EXIT_OK = 0
_EXIT_USAGE = 2
_EXIT_IO = 4


class TokenUsageError(ValueError):
    """Reject syntax without exposing submitted values in diagnostics."""


def _now() -> datetime:
    """Return the host-local timezone-aware current time."""
    return datetime.now().astimezone()


def _parse_time(value: str) -> datetime:
    """Parse a start/end time into a timezone-aware local datetime.

    Accepts an ISO-8601 timestamp (``2026-12-30T00:00:00`` or with an offset)
    and a bare calendar date (``2026-12-30``). A naive timestamp is read as
    host-local time, matching the timestamps the writers emit.
    """
    text = (value or "").strip()
    if not text:
        raise TokenUsageError("empty time value")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        # A bare date is a valid start-time request; read it as local midnight.
        try:
            parsed = datetime.fromisoformat(f"{text}T00:00:00")
        except ValueError:
            raise TokenUsageError("invalid time value") from None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _integer(value: Any) -> int:
    """Return a non-negative integer total, treating anything else as zero."""
    if type(value) is not int or value < 0:
        return 0
    return value


def _record_time(record: Dict[str, Any]) -> Optional[datetime]:
    """Return the record timestamp, or ``None`` when it cannot be parsed."""
    stamp = record.get("current_time")
    if type(stamp) is not str:
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _chain_key(record: Dict[str, Any]) -> Tuple[Any, Any, Any]:
    """Return the identity of one model-instance chain inside one file."""
    sources = record.get("sources")
    model_id = sources.get("model_instance_id") if type(sources) is dict else None
    return (record.get("pid"), model_id, record.get("model_name"))


def _model_display_name(record: Dict[str, Any]) -> str:
    """Return the model name to attribute a chain's deltas to."""
    name = record.get("model_name")
    if type(name) is str and name.strip():
        return name.strip()
    return "unknown"


def _iter_attempt_files(task_dir: Path) -> Iterator[Path]:
    """Yield every per-attempt statistics file, newest first by name."""
    try:
        entries = list(task_dir.iterdir())
    except OSError:
        return
    for path in entries:
        if not path.name.endswith(_ATTEMPT_SUFFIX):
            continue
        try:
            if path.is_file():
                yield path
        except OSError:
            continue


def _read_jsonl(path: Path) -> Iterator[Dict[str, Any]]:
    """Yield the decodable JSON objects of one file, skipping damaged lines.

    A reader never owns the writer, so a line that is not a complete JSON
    object is skipped rather than aborting the whole report. The file is read
    line by line so a large file does not have to fit in memory at once.
    """
    try:
        with path.open("rb") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line.decode("utf-8"))
                except (UnicodeError, ValueError):
                    continue
                if type(value) is dict:
                    yield value
    except OSError:
        return


def _collect_chains(task_dir: Path) -> Dict[Tuple[str, Any, Any, Any], Dict[str, Any]]:
    """Group every retained record by its chain and keep the ordered records.

    The key carries the file name so two files that reuse a pid cannot merge
    into one chain. Each value holds the records sorted by ``attempt_seq`` and
    the model display name of the chain.
    """
    chains: Dict[Tuple[str, Any, Any, Any], Dict[str, Any]] = {}
    for path in _iter_attempt_files(task_dir):
        file_name = path.name
        for record in _read_jsonl(path):
            key = (file_name,) + _chain_key(record)
            chain = chains.get(key)
            if chain is None:
                chain = {"records": [], "model": _model_display_name(record)}
                chains[key] = chain
            chain["records"].append(record)
            # A later record may carry the display name when an earlier one did
            # not; keep the first usable name.
            if chain["model"] == "unknown":
                chain["model"] = _model_display_name(record)
    for chain in chains.values():
        chain["records"].sort(key=lambda item: _integer(item.get("attempt_seq")))
    return chains

def aggregate_window(
    task_dir: Path,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Aggregate per-model token deltas whose records fall inside the window.

    A record contributes when its timestamp is at or after ``since`` and at or
    before ``until``. Records outside the window are skipped, but a chain's
    baseline is still taken from its earliest retained record so the first
    in-window delta is measured against the work that preceded it.
    """
    chains = _collect_chains(task_dir)
    models: Dict[str, Dict[str, int]] = {}
    partial_models = set()
    record_count = 0
    for chain in chains.values():
        records = chain["records"]
        if not records:
            continue
        # The baseline is the cumulative value before the first in-window
        # record, so a chain that started before the window still reports only
        # the work done inside it.
        baseline = {name: 0 for name, _ in _TOKEN_FIELDS}
        first_seq = _integer(records[0].get("attempt_seq"))
        partial = first_seq != 1
        in_window = False
        for record in records:
            stamp = _record_time(record)
            if stamp is None:
                continue
            token_stat = record.get("token_stat")
            if type(token_stat) is not dict:
                continue
            if since is not None and stamp < since:
                # A record before the window still advances the baseline, so
                # the first in-window delta measures only the work done inside.
                for name, field in _TOKEN_FIELDS:
                    current = _integer(token_stat.get(field))
                    if current > baseline[name]:
                        baseline[name] = current
                continue
            if until is not None and stamp > until:
                continue
            record_count += 1
            in_window = True
            for name, field in _TOKEN_FIELDS:
                current = _integer(token_stat.get(field))
                delta = current - baseline[name]
                if delta > 0:
                    bucket = models.setdefault(chain["model"], {n: 0 for n, _ in _TOKEN_FIELDS})
                    bucket[name] += delta
                if current > baseline[name]:
                    baseline[name] = current
        if in_window and partial:
            partial_models.add(chain["model"])
    return {
        "models": models,
        "partial_models": sorted(partial_models),
        "record_count": record_count,
        "chain_count": len(chains),
    }


def _read_model_documents(stats_dir: Path) -> List[Dict[str, Any]]:
    """Read every cumulative per-model document into one row per model."""
    rows: List[Dict[str, Any]] = []
    try:
        entries = list(stats_dir.iterdir())
    except OSError:
        return rows
    for path in entries:
        if not path.name.endswith(_MODEL_DOC_SUFFIX):
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            continue
        if type(value) is not dict:
            continue
        model = value.get("model_name")
        if type(model) is not str or not model.strip():
            continue
        rows.append({
            "model": model.strip(),
            "prompt_tokens": _integer(value.get("prompt_tokens")),
            "completion_tokens": _integer(value.get("completion_tokens")),
            "cached_tokens": _integer(value.get("cached_tokens")),
            "first_seen": value.get("first_seen"),
            "last_updated": value.get("last_updated"),
        })
    rows.sort(key=lambda row: row["prompt_tokens"] + row["completion_tokens"], reverse=True)
    return rows


def _total_tokens(row: Dict[str, Any]) -> int:
    """Return the prompt plus completion total of one model row."""
    return row["prompt_tokens"] + row["completion_tokens"]


def _format_int(value: int) -> str:
    """Format an integer total with thousands separators."""
    return f"{value:,}"


def _print_cumulative_table(rows: List[Dict[str, Any]], home: str) -> None:
    """Print the cumulative per-model totals as a human-readable table."""
    print(f"Token usage by model (cumulative, {home})")
    print()
    if not rows:
        print("  No per-model statistics documents found.")
        return
    header = f"  {'MODEL':<32} {'PROMPT':>16} {'COMPLETION':>14} {'CACHED':>16} {'TOTAL':>16}"
    print(Colors.CYAN + header + Colors.RESET)
    print("  " + "-" * (len(header) - 2))
    for row in rows:
        total = _total_tokens(row)
        print(
            f"  {row['model']:<32} {_format_int(row['prompt_tokens']):>16} "
            f"{_format_int(row['completion_tokens']):>14} "
            f"{_format_int(row['cached_tokens']):>16} {_format_int(total):>16}"
        )
    print()
    print(f"  {len(rows)} model(s). Totals are cumulative across all sessions.")


def _print_window_table(result: Dict[str, Any], home: str, since: Optional[datetime],
                       until: Optional[datetime]) -> None:
    """Print the windowed per-model totals as a human-readable table."""
    scope = "all retained records"
    if since is not None or until is not None:
        scope = f"window {since.isoformat() if since else '-'} .. {until.isoformat() if until else '-'}"
    # A window that starts before the oldest retained record cannot be exact:
    # the chain baseline is taken from that record, so the work before it is
    # missing. Say so instead of presenting the number as a complete total.
    approximate = " (approximate: earlier records were rotated away)" if result["partial_models"] else ""
    print(f"Token usage by model ({scope}{approximate}, {home})")
    print()
    models = result["models"]
    if not models:
        print("  No token usage found in the selected window.")
        return
    header = f"  {'MODEL':<32} {'PROMPT':>16} {'COMPLETION':>14} {'CACHED':>16} {'TOTAL':>16}"
    print(Colors.CYAN + header + Colors.RESET)
    print("  " + "-" * (len(header) - 2))
    ordered = sorted(models.items(), key=lambda item: item[1]["prompt"] + item[1]["completion"],
                     reverse=True)
    for model, totals in ordered:
        total = totals["prompt"] + totals["completion"]
        marker = " *" if model in result["partial_models"] else ""
        print(
            f"  {model + marker:<32} {_format_int(totals['prompt']):>16} "
            f"{_format_int(totals['completion']):>14} {_format_int(totals['cached']):>16} "
            f"{_format_int(total):>16}"
        )
    print()
    if result["partial_models"]:
        print("  * partial: the chain's earlier records were rotated away, so its")
        print("    first in-window delta covers an unknown amount of earlier work.")
    print(f"  {len(models)} model(s), {result['record_count']} record(s) in window.")


def _emit_json(payload: Dict[str, Any]) -> None:
    """Print one structured JSON document."""
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str))


def build_parser() -> argparse.ArgumentParser:
    """Build the ``token-usage`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="topsailai token-usage",
        description=(
            "Report total token usage grouped by LLM model. Without --since the "
            "cumulative per-model documents are reported; with --since the "
            "per-attempt records are aggregated over the selected window."
        ),
    )
    parser.add_argument(
        "--since",
        dest="since",
        metavar="TIME",
        default=None,
        help=(
            "start time (ISO-8601 timestamp or YYYY-MM-DD); switches the report "
            "to the per-attempt windowed aggregation"
        ),
    )
    parser.add_argument(
        "--until",
        dest="until",
        metavar="TIME",
        default=None,
        help="end time (ISO-8601 timestamp or YYYY-MM-DD); defaults to now",
    )
    parser.add_argument(
        "--home",
        dest="home",
        metavar="PATH",
        default=None,
        help="TopsailAI home directory (default: TOPSAILAI_HOME or ~/.topsailai)",
    )
    parser.add_argument(
        "--json",
        dest="json",
        action="store_true",
        help="emit one structured JSON document instead of a table",
    )
    return parser


def run_token_usage_cli(argv: Optional[List[str]] = None) -> int:
    """Dispatch one token-usage report and return its exit status."""
    arguments = list(argv or [])
    parser = build_parser()
    if not arguments or arguments[0] in ("-h", "--help"):
        parser.print_help()
        return _EXIT_OK
    try:
        args = parser.parse_args(arguments)
    except SystemExit:
        # argparse already printed the usage error; map its status onto ours.
        return _EXIT_USAGE

    home = args.home or get_topsailai_home()
    stats_dir = Path(home) / _STATS_SUBDIR
    task_dir = Path(home) / _TASK_SUBDIR

    try:
        since = _parse_time(args.since) if args.since else None
        until = _parse_time(args.until) if args.until else None
    except TokenUsageError as error:
        print(f"Token usage failed: usage_error (exit 2): {error}", file=sys.stderr)
        return _EXIT_USAGE
    if since is not None and until is not None and since > until:
        print("Token usage failed: usage_error (exit 2): --since is after --until",
              file=sys.stderr)
        return _EXIT_USAGE

    try:
        if since is None and until is None:
            rows = _read_model_documents(stats_dir)
            if args.json:
                _emit_json({
                    "mode": "cumulative",
                    "home": home,
                    "models": rows,
                    "total": len(rows),
                })
            else:
                _print_cumulative_table(rows, home)
            return _EXIT_OK
        result = aggregate_window(task_dir, since=since, until=until)
        if args.json:
            _emit_json({
                "mode": "window",
                "home": home,
                "since": since.isoformat() if since else None,
                "until": until.isoformat() if until else None,
                "models": result["models"],
                "partial_models": result["partial_models"],
                "record_count": result["record_count"],
                "chain_count": result["chain_count"],
            })
        else:
            _print_window_table(result, home, since, until)
        return _EXIT_OK
    except (OSError, ValueError) as error:
        print(f"Token usage failed: operation_failed (exit 4): {error}", file=sys.stderr)
        return _EXIT_IO
