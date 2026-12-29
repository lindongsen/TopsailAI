"""Output formatting helpers for the TopsailAI CLI."""

import io
import math
import re
import sys
import unicodedata
from contextlib import redirect_stdout as contextlib_redirect_stdout
from datetime import datetime
from typing import List

from cli_topsailai.colors import Colors
from cli_topsailai.log_files import _display_session_id, is_session_pipe_open
from cli_topsailai.pid_namespace import resolve_namespace_host_pid
from cli_topsailai.process_liveness import ProcessState, pid_state
from cli_topsailai.workspace_hostname import _row_owns_filename

# Match CSI/OSC escape sequences so remote text cannot recolor or clear the
# terminal, and match control characters other than newline and tab.
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def sanitize_terminal_text(text: str) -> str:
    """Strip ANSI escapes and control characters except newline and tab.

    Text returned by a remote process may carry terminal escape sequences, so
    it is sanitized before being printed into the local terminal. Real
    newlines, tabs and indentation are preserved.
    """
    if not isinstance(text, str):
        text = str(text)
    return _CONTROL_CHAR_RE.sub("", _ANSI_ESCAPE_RE.sub("", text))


_DRIVER_MARKER = "[drive] "


def _session_name_display(file_info: dict) -> str:
    """Prefix the session name while that session's driver is running.

    A verified running driver is the session-level ``ON`` observation, so the
    marker is gated on the driver state and never on the session status: a
    session waiting for input whose driver is running still shows the marker.
    Other driver states, and the driver PID, stay available through
    ``/driver status``, ``/driver meta`` and the JSON ``driver`` field.
    """
    name = file_info.get("session_name") or "-"
    observation = file_info.get("driver_display_observation")
    if observation is not None and observation.state == "ON":
        return _DRIVER_MARKER + name
    return name


def format_size(size_bytes: int) -> str:
    """Format a byte count as a human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes}B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}K"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f}M"
    return f"{size_bytes / (1024 * 1024 * 1024):.1f}G"


def format_timestamp(ts: float) -> str:
    """Format a Unix timestamp to a short month-day hour:minute string."""
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%m-%d %H:%M")


def format_timestamp_full(ts: float) -> str:
    """Format a Unix timestamp to a full date-time string."""
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _character_display_width(character: str) -> int:
    """Return the terminal display width of one character."""
    if unicodedata.combining(character):
        return 0
    return 2 if unicodedata.east_asian_width(character) in ("F", "W") else 1


def _fit_table_cell(
    value: object,
    width: int,
    alignment: str = "left",
    truncate_from: str = "tail",
) -> str:
    """Truncate and pad a table cell to an exact terminal display width."""
    text = str(value)
    display_width = sum(_character_display_width(character) for character in text)
    if display_width > width:
        ellipsis = "..." if width >= 3 else "." * width
        available_width = width - len(ellipsis)
        characters = []
        used_width = 0
        source = reversed(text) if truncate_from == "head" else text
        for character in source:
            character_width = _character_display_width(character)
            if used_width + character_width > available_width:
                break
            characters.append(character)
            used_width += character_width
        if truncate_from == "head":
            characters.reverse()
            text = ellipsis + "".join(characters)
        else:
            text = "".join(characters) + ellipsis
        display_width = used_width + len(ellipsis)

    padding = width - display_width
    if alignment == "center":
        left_padding = padding // 2
        return " " * left_padding + text + " " * (padding - left_padding)
    return text + " " * padding


def print_header(title: str) -> None:
    """Print a bold cyan header with the given title."""
    width = 80
    print(f"\n{Colors.BOLD}{Colors.CYAN}{'=' * width}{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}  {title}{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.CYAN}{'=' * width}{Colors.RESET}")


def _hostname_display(value: object) -> str:
    """Remove terminal controls and delimiters and bound hostname cell width."""
    if not isinstance(value, str):
        return ""
    text = "".join(character for character in value
                   if not unicodedata.category(character).startswith("C")
                   and character not in "|\u2028\u2029")
    return _fit_table_cell(text.strip(), 32).rstrip()


def _model_display(file_info: dict, runtime_record: object) -> str:
    """Return the model name shown in the Model column, or ``-``.

    The live process is the authority: when its runtime record resolved to
    ``ok`` and reports a real model name, that value wins. The literal
    ``unavailable`` is the runtime payload's own placeholder for a missing or
    null ``llm_model.model_name``, so it is treated as "no value" and falls
    through to the row's exact session metadata record. Only when neither
    source yields a non-empty string does the cell render ``-``.
    """
    if isinstance(runtime_record, dict) and runtime_record.get("state") == "ok":
        data = runtime_record.get("data")
        if isinstance(data, dict):
            model = data.get("model")
            if isinstance(model, dict):
                name = model.get("name")
                if isinstance(name, str) and name.strip() and name != "unavailable":
                    return _hostname_display(name)
    meta = file_info.get("_workspace_session_meta_data")
    if isinstance(meta, dict):
        name = meta.get("model_name")
        if isinstance(name, str) and name.strip():
            return _hostname_display(name)
    return "-"


def _turn_seconds_display(runtime_record: object) -> str:
    """Return the current turn runtime shown in the CTS column, or ``-``.

    The live process is the only source: the turn runtime describes the turn
    in progress, so no metadata fallback exists. ``turn_started_at`` is null
    while no turn is active, and ``current_turn_seconds`` is then ``0.0``, so
    the null marker decides "no active turn" instead of the zero value. A
    missing, non-``ok``, or malformed record renders ``-`` and never fails the
    table.
    """
    if not isinstance(runtime_record, dict) or runtime_record.get("state") != "ok":
        return "-"
    data = runtime_record.get("data")
    if not isinstance(data, dict):
        return "-"
    session = data.get("session")
    if not isinstance(session, dict):
        return "-"
    runtime = session.get("runtime")
    if not isinstance(runtime, dict) or runtime.get("turn_started_at") is None:
        return "-"
    seconds = runtime.get("current_turn_seconds")
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds) or seconds < 0):
        return "-"
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    remainder = int(seconds % 60)
    return f"{minutes}m{remainder:02d}s"


def _meta_display_pid(file_info: dict) -> int | None:
    """Return the PID recorded in the row's exact metadata record, if any.

    This value is display evidence only. It never grants signal authority, so
    ``workspace_pid`` and ``process_generation`` keep their liveness-gated
    meaning and a reused PID can never be signalled through this fallback.

    The record must describe the row's own process, so the snapshot PID is
    compared against the row's filename PID for both row kinds. A task row's
    ``session_pid`` names its parent, which is a different process, so using it
    here would publish the parent's PID on a worker row.
    """
    snapshot = file_info.get("_workspace_meta_snapshot")
    if not isinstance(snapshot, tuple) or len(snapshot) != 4:
        return None
    _home, session_id, pid, data = snapshot
    if not isinstance(data, dict) or type(pid) is not int or pid <= 0:
        return None
    if not isinstance(session_id, str) or session_id != file_info.get("session_id"):
        return None
    if pid != file_info.get("pid") or data.get("pid") != pid:
        return None
    return pid


def enrich_workspace_rows(files: List[dict], topsailai_home: str, *, driver_entry=None) -> None:
    """Refresh session state and attach session-level driver snapshots."""
    from cli_topsailai.session_driver import metadata_path, observe_driver

    from cli_topsailai.workspace_hostname import enrich_workspace_hostnames

    enrich_workspace_hostnames(files, topsailai_home)
    eligible = []
    display_session_ids = set()
    live_pids = {}
    for file_info in files:
        pid = file_info.get("pid")
        source_pid = file_info.get("session_pid", pid)
        valid_pid = type(pid) is int and pid > 0
        host_pid = None
        if not valid_pid:
            pid = None
        elif pid_state(pid) is not ProcessState.ALIVE:
            # A zombie has already terminated, and an unverifiable PID must not
            # be presented as running: this value also gates ``/kill``.
            pid = None
        elif isinstance(file_info.get("path"), str) and file_info["path"]:
            # A sandboxed agent records the PID of its own namespace, which on
            # this host can name an unrelated process. The evidence file and the
            # session control socket prove the caller-visible owner, so the pipe
            # probe and the kill authority use that proven PID while the
            # filename keeps the recorded one.
            host_pid = resolve_namespace_host_pid(
                pid, file_info.get("session_id"), file_info["path"])
        file_info["workspace_pid"] = host_pid if host_pid is not None else pid
        # Display-only fallback: an exited session keeps the PID recorded in its
        # exact metadata record, while ``workspace_pid`` stays liveness-gated so
        # no signal authority is ever derived from metadata.
        file_info["workspace_display_pid"] = (
            pid if pid is not None else _meta_display_pid(file_info)
        )
        # The row's own process is the only authority for its own state. A
        # session pipe is created lazily by the input reader, so its absence
        # means the process has not reached its input wait yet, not that the
        # process owns no pipe. A task row's ``session_pid`` is its parent
        # manager, so probing that field would report a working member as
        # waiting whenever its manager waits. The probe row therefore states
        # the row's own PID as its session PID, exactly as the kill path does.
        file_info["workspace_status"] = (
            "input" if pid and is_session_pipe_open(
                dict(file_info, session_pid=file_info.get("pid")))
            else "running" if pid else "idle"
        )
        file_info["driver_observation"] = None
        file_info["driver_display_observation"] = None
        session_id = file_info.get("session_id")
        try:
            metadata_path(topsailai_home, session_id)
        except (ValueError, TypeError):
            continue
        # One completion evidence flag drives both the status downgrade and the
        # visible DONE marker, so an unfiltered "r all" list stays readable.
        # Identity uses the raw filename PID, not the liveness-probed one: the
        # discovery filter drops rows by metadata status regardless of liveness,
        # so a completed row whose process already exited must still be marked.
        # A task row is marked from its own record, because a finished worker is
        # a finished process even while the session it belongs to keeps running.
        if file_info.get("is_task"):
            completed = (
                _row_owns_filename(file_info)
                and (file_info.get("_workspace_session_meta_data") or {}).get("status")
                == "completed"
            )
        else:
            completed = (
                source_pid == file_info.get("pid")
                and file_info.get("filename") in (
                    f"{session_id}.{source_pid}.session.stdout",
                    f"{session_id}.{source_pid}.session.stderr",
                )
                and (file_info.get("_workspace_session_meta_data") or {}).get("status")
                == "completed"
            )
        file_info["workspace_completed"] = completed
        if completed and file_info["workspace_status"] == "running":
            file_info["workspace_status"] = "idle"
        display_session_ids.add(session_id)
        if not valid_pid:
            continue
        filename = file_info.get("filename", "")
        if file_info.get("is_task") or type(source_pid) is not int or source_pid <= 0:
            continue
        if pid:
            live_pids.setdefault(session_id, set()).add(pid)
        if filename != f"{session_id}.{source_pid}.session.stdout":
            continue
        if pid is not None and pid != source_pid:
            continue
        eligible.append(file_info)

    observations = {}
    for session_id in display_session_ids:
        if driver_entry is None:
            observations[session_id] = observe_driver(topsailai_home, session_id)
        else:
            from functools import partial
            from cli_topsailai.session_driver import probe_driver_process

            observations[session_id] = observe_driver(
                topsailai_home, session_id,
                process_probe=partial(probe_driver_process, driver_entry=driver_entry))

    for file_info in files:
        session_id = file_info.get("session_id")
        if isinstance(session_id, str) and session_id in observations:
            file_info["driver_display_observation"] = observations[session_id]

    for file_info in eligible:
        session_id = file_info["session_id"]
        if len(live_pids.get(session_id, ())) > 1:
            continue
        file_info["driver_observation"] = observations[session_id]


def _failure_metric(value: object) -> int:
    """Return a safe non-negative failure count for workspace display."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _llm_stat_metrics(agent_stats: object) -> tuple:
    """Return the validated (rpm, p95_seconds) pair of one live-stat bundle.

    A component the provider did not measure is None, so a caller can omit it
    instead of printing a zero nobody measured.
    """
    if not isinstance(agent_stats, dict):
        return (None, None)
    snapshot = agent_stats.get("llm_request_stat")
    if not isinstance(snapshot, dict) or snapshot.get("state") != "available":
        return (None, None)
    rpm = snapshot.get("requests_per_minute")
    if (isinstance(rpm, bool) or not isinstance(rpm, (int, float))
            or not math.isfinite(rpm) or rpm < 0):
        return (None, None)
    p95 = snapshot.get("request_duration_p95_sec")
    if p95 is not None and (isinstance(p95, bool)
                            or not isinstance(p95, (int, float))
                            or not math.isfinite(p95) or p95 < 0):
        return (None, None)
    return (rpm, p95)


def _llm_stat_display(agent_stats: object) -> str:
    """Format one ANSI-free LLM cell from a complete live-stat bundle."""
    rpm, p95 = _llm_stat_metrics(agent_stats)
    if rpm is None:
        return "-"
    snapshot = agent_stats.get("llm_request_stat")
    tool_snapshot = agent_stats.get("tool_stat")
    rpm_text = f"{rpm:g}/m"
    base = f"{rpm_text} -" if p95 is None else f"{rpm_text} {p95:.0f}s"

    request_failures = _failure_metric(snapshot.get("request_failures_5m"))
    content_mistakes = _failure_metric(snapshot.get("content_mistakes_5m"))
    tool_failures = 0
    if isinstance(tool_snapshot, dict) and tool_snapshot.get("state") == "available":
        tool_failures = _failure_metric(tool_snapshot.get("tool_call_failures_5m"))
    if not any((request_failures, tool_failures, content_mistakes)):
        return base
    return (
        f"{base} ERR/5m:{request_failures},{tool_failures},{content_mistakes}"
    )


def _llm_summary_line(rows: List[dict]) -> str:
    """Aggregate the LLM column into one summary line below the table.

    Only running rows contribute: a row that is not running is not issuing
    model requests, so its last measured value would describe a process that is
    no longer live. The request rate is summed because rates are additive. The
    p95 values feed an arithmetic mean, with the maximum and minimum reported
    beside it so the spread of the individual rows stays visible. A p95 is a
    per-process quantile, so this mean is not a quantile of the merged samples;
    the avg label keeps that reading honest. A component no running row measured
    is omitted instead of being reported as zero.

    Durations are printed as whole seconds: only the display rounds, so a
    measured value keeps its precision in the data.
    """
    rate_total = 0
    rate_measured = False
    p95_sum = 0.0
    p95_count = 0
    p95_max = None
    p95_min = None
    for row in rows:
        if not row.get("llm_running"):
            continue
        rpm, p95 = row.get("llm_metrics") or (None, None)
        if rpm is not None:
            rate_total += rpm
            rate_measured = True
        if p95 is not None:
            p95_sum += p95
            p95_count += 1
            if p95_max is None or p95 > p95_max:
                p95_max = p95
            if p95_min is None or p95 < p95_min:
                p95_min = p95
    parts = []
    if rate_measured:
        parts.append(f"rpm={rate_total:g}")
    if p95_count:
        parts.append(f"p95avg={p95_sum / p95_count:.0f}s")
        parts.append(f"p95max={p95_max:.0f}s")
        parts.append(f"p95min={p95_min:.0f}s")
    if not parts:
        return ""
    return f"LLM({','.join(parts)})"


def _render_llm_cell(value: str, width: int, row_color: str) -> str:
    """Fit plain text first, then color only its complete failure segment."""
    fitted = _fit_table_cell(value, width, "center")
    marker = "ERR/5m:"
    marker_index = fitted.find(marker)
    if marker_index < 0:
        return fitted
    content_end = len(fitted.rstrip(" "))
    return (
        fitted[:marker_index]
        + Colors.RED
        + fitted[marker_index:content_end]
        + row_color
        + fitted[content_end:]
    )


def print_table(files: List[dict], *, agent_stats_by_filename=None,
                runtime_by_filename=None) -> None:
    """Print discovered logs with one optional live-stat bundle per row."""
    if not files:
        print(f"{Colors.YELLOW}[WARN] No log files found.{Colors.RESET}")
        return

    w_session = 18
    w_created = 13
    w_project = 24
    # The driver marker is part of the Session Name cell, so the cell keeps the
    # name's original width plus the marker instead of truncating the name.
    w_name = 23 + len(_DRIVER_MARKER)
    rows = []
    agent_stats_by_filename = agent_stats_by_filename or {}
    runtime_by_filename = runtime_by_filename or {}

    for idx, file_info in enumerate(files, start=1):
        pid = file_info.get("workspace_display_pid", file_info.get("workspace_pid"))
        session = _display_session_id(
            file_info["session_id"], file_info.get("is_task", False)
        )
        pid_str = str(pid) if pid else "-"
        status_str = {"input": "INPUT", "running": "RUN"}.get(
            file_info.get("workspace_status"), "-"
        )
        # A completed row is only marked when it would otherwise render as idle,
        # so INPUT/RUN precedence and their colors stay unchanged.
        if status_str == "-" and file_info.get("workspace_completed"):
            status_str = "DONE"
        rows.append(
            {
                "no": str(idx),
                "session_name": _session_name_display(file_info),
                "session": session,
                "pid": pid_str,
                "hostname": _hostname_display(file_info.get("hostname")),
                "status": status_str,
                "llm": _llm_stat_display(
                    agent_stats_by_filename.get(file_info.get("filename"))
                ),
                "llm_metrics": _llm_stat_metrics(
                    agent_stats_by_filename.get(file_info.get("filename"))
                ),
                # Only a running row contributes to the LLM summary: a stopped or
                # input-waiting row is not issuing model requests, so its last
                # measured value would describe a process no longer live.
                "llm_running": file_info.get("workspace_status") == "running",
                "model": _model_display(
                    file_info, runtime_by_filename.get(file_info.get("filename"))
                ),
                "cts": _turn_seconds_display(
                    runtime_by_filename.get(file_info.get("filename"))
                ),
                "created": format_timestamp(file_info["ctime"]),
                "project_workspace": file_info.get("project_workspace") or "-",
                "color": Colors.YELLOW
                if status_str == "INPUT"
                else (Colors.GREEN if status_str == "RUN" else Colors.GRAY),
            }
        )

    def dynamic_width(header: str, key: str) -> int:
        """Return the widest terminal display width for a rendered column."""
        values = [header, *(str(row[key]) for row in rows)]
        return max(
            sum(_character_display_width(character) for character in value)
            for value in values
        )

    w_no = dynamic_width("No", "no")
    w_pid = dynamic_width("PID", "pid")
    w_hostname = dynamic_width("Hostname", "hostname")
    w_status = dynamic_width("Status", "status")
    w_llm = dynamic_width("LLM", "llm")
    w_model = dynamic_width("Model", "model")
    w_cts = dynamic_width("CTS", "cts")

    header = (
        f"{Colors.BOLD}{Colors.BG_BLUE}{Colors.WHITE}"
        f" {_fit_table_cell('No', w_no, 'center')} |"
        f" {_fit_table_cell('Session Name', w_name, 'center')} |"
        f" {_fit_table_cell('Session ID', w_session, 'center')} |"
        f" {_fit_table_cell('PID', w_pid, 'center')} |"
        f" {_fit_table_cell('Hostname', w_hostname, 'center')} |"
        f" {_fit_table_cell('Status', w_status, 'center')} |"
        f" {_fit_table_cell('LLM', w_llm, 'center')} |"
        f" {_fit_table_cell('Model', w_model, 'center')} |"
        f" {_fit_table_cell('CTS', w_cts, 'center')} |"
        f" {_fit_table_cell('Created', w_created, 'center')} |"
        f" {_fit_table_cell('Project Workspace', w_project, 'center')} "
        f"{Colors.RESET}"
    )
    sep = (
        f"{Colors.CYAN}"
        f"{'-' * (w_no + 1)}+"
        f"{'-' * (w_name + 2)}+"
        f"{'-' * (w_session + 2)}+"
        f"{'-' * (w_pid + 2)}+"
        f"{'-' * (w_hostname + 2)}+"
        f"{'-' * (w_status + 2)}+"
        f"{'-' * (w_llm + 2)}+"
        f"{'-' * (w_model + 2)}+"
        f"{'-' * (w_cts + 2)}+"
        f"{'-' * (w_created + 2)}+"
        f"{'-' * (w_project + 1)}"
        f"{Colors.RESET}"
    )

    print(header)
    print(sep)
    for row_info in rows:
        llm_cell = _render_llm_cell(
            row_info["llm"], w_llm, row_info["color"]
        )
        row = (
            f"{row_info['color']}"
            f" {_fit_table_cell(row_info['no'], w_no, 'center')} |"
            f" {_fit_table_cell(row_info['session_name'], w_name)} |"
            f" {_fit_table_cell(row_info['session'], w_session)} |"
            f" {_fit_table_cell(row_info['pid'], w_pid, 'center')} |"
            f" {_fit_table_cell(row_info['hostname'], w_hostname)} |"
            f" {_fit_table_cell(row_info['status'], w_status, 'center')} |"
            f" {llm_cell} |"
            f" {_fit_table_cell(row_info['model'], w_model)} |"
            f" {_fit_table_cell(row_info['cts'], w_cts, 'center')} |"
            f" {_fit_table_cell(row_info['created'], w_created, 'center')} |"
            f" {_fit_table_cell(row_info['project_workspace'], w_project, truncate_from='head')} "
            f"{Colors.RESET}"
        )
        print(row)

    print(sep)
    print(
        f"{Colors.GREEN}● Running{Colors.RESET}  "
        f"{Colors.GRAY}○ Idle{Colors.RESET}  "
        f"{Colors.YELLOW}● Inputting{Colors.RESET}  "
        f"{Colors.DIM}(Total: {len(files)}){Colors.RESET}"
    )
    summary = _llm_summary_line(rows)
    if summary:
        print(f"{Colors.DIM}{summary}{Colors.RESET}")


def format_file_table(files: List[dict], *, runtime_by_filename=None) -> str:
    """Return a formatted table of log files as a string.

    This is a string-returning variant of :func:`print_table` for callers
    that need the rendered output rather than direct printing.
    """
    captured = io.StringIO()
    with contextlib_redirect_stdout(captured):
        print_table(files, runtime_by_filename=runtime_by_filename)
    return captured.getvalue()


def print_simple_table(headers: List[str], rows: List[List[str]]) -> None:
    """Print a generic table with the given headers and rows.

    Column widths are calculated from the headers and row data. Each row must
    contain the same number of cells as ``headers``.
    """
    if not rows:
        print(f"{Colors.YELLOW}[WARN] No data to display.{Colors.RESET}")
        return

    widths = [len(str(h)) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            if idx >= len(widths):
                widths.append(0)
            widths[idx] = max(widths[idx], len(str(cell)))

    sep_parts = ["-" * (w + 2) for w in widths]
    sep = f"{Colors.CYAN}+".join(sep_parts) + Colors.RESET

    header_cells = [
        f"{Colors.BOLD}{Colors.BG_BLUE}{Colors.WHITE} {str(headers[i]):^{widths[i]}} "
        for i in range(len(headers))
    ]
    header = f"{Colors.BOLD}{Colors.BG_BLUE}{Colors.WHITE}|".join(header_cells) + Colors.RESET

    print(f"+{sep}+")
    print(f"|{header}|")
    print(f"+{sep}+")
    for row in rows:
        row_cells = []
        for idx, width in enumerate(widths):
            cell = str(row[idx]) if idx < len(row) else ""
            row_cells.append(f" {cell:<{width}} ")
        print(f"|{'|'.join(row_cells)}|")
    print(f"+{sep}+")


def format_command_table(commands: List[dict]) -> str:
    """Return a formatted table of YAML commands as a string."""
    lines = []
    if not commands:
        lines.append("No commands available.")
        return "\n".join(lines)

    max_cmd = max(len(str(cmd.get("cmd", ""))) for cmd in commands)
    max_desc = max(len(str(cmd.get("desc", ""))) for cmd in commands)
    width = max(max_cmd + max_desc + 4, 40)

    lines.append("-" * width)
    lines.append(f"{'Command':<{max_cmd}}  {'Description':<{max_desc}}")
    lines.append("-" * width)
    for cmd in commands:
        command = str(cmd.get("cmd", ""))
        desc = str(cmd.get("desc", ""))
        lines.append(f"{command:<{max_cmd}}  {desc:<{max_desc}}")
    lines.append("-" * width)
    return "\n".join(lines)


class _RedirectStdout:
    """Minimal context manager to redirect sys.stdout."""

    def __init__(self, new_target):
        self._new_target = new_target
        self._old_target = None

    def __enter__(self):
        self._old_target = sys.stdout
        sys.stdout = self._new_target
        return self._new_target

    def __exit__(self, exc_type, exc_val, exc_tb):
        sys.stdout = self._old_target
        return False


def contextlib_redirect_stdout(new_target):
    """Backport of contextlib.redirect_stdout for direct use."""
    return _RedirectStdout(new_target)
