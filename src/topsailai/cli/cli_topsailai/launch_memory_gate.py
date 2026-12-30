"""Refuse an agent launch when available memory is below the configured floor.

Author: DawsonLin

Launching an agent on a machine that is already out of memory produces an
out-of-memory kill instead of a working agent, so the launcher measures the
memory the kernel reports as available for new work and refuses to start when
that value is below a floor. The floor defaults to 300 MiB and is configurable
through ``TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB``.

The measurement is the kernel's own estimate, not a free-page count: on Linux
``/proc/meminfo`` reports ``MemAvailable``, which already accounts for
reclaimable page cache. ``psutil`` supplies the same value on platforms without
``/proc/meminfo``. When neither source answers, the gate warns and lets the
launch proceed, because an unmeasurable platform must not be blocked from
starting an agent at all.

Only the launch path consults this module. Context-only output and the dry-run
preview return before the gate, so inspecting what would be launched is never
refused.
"""

from __future__ import annotations

import os
import sys
from typing import Optional, Tuple

from cli_topsailai.env_compat import get_env

#: Environment variable that sets the minimum available memory, in MiB.
MIN_AVAILABLE_MEMORY_ENV = "TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB"

#: Default floor: 300 MiB of memory available for new work.
DEFAULT_MIN_AVAILABLE_MEMORY_MB = 300

#: Linux exposes the kernel's own estimate of memory available for new work.
MEMINFO_PATH = "/proc/meminfo"

_BYTES_PER_MIB = 1024 * 1024
_BYTES_PER_KIB = 1024


def resolve_min_available_memory_bytes() -> int:
    """Return the launch floor in bytes, or ``0`` when the gate is disabled.

    Reads ``TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB`` at call time so a
    value supplied at runtime takes effect. An unset or empty value uses the
    default of 300 MiB. A non-numeric or negative value warns and falls back to
    the default; ``0`` disables the gate.
    """
    raw = get_env(MIN_AVAILABLE_MEMORY_ENV) or ""
    if not raw:
        return DEFAULT_MIN_AVAILABLE_MEMORY_MB * _BYTES_PER_MIB
    try:
        value = int(raw)
    except (TypeError, ValueError):
        print(
            f"[TopsailAI-Launcher] Warning: Invalid {MIN_AVAILABLE_MEMORY_ENV} "
            f"({raw!r}); using default {DEFAULT_MIN_AVAILABLE_MEMORY_MB}.",
            file=sys.stderr,
        )
        return DEFAULT_MIN_AVAILABLE_MEMORY_MB * _BYTES_PER_MIB
    if value < 0:
        print(
            f"[TopsailAI-Launcher] Warning: {MIN_AVAILABLE_MEMORY_ENV} ({value}) "
            f"must not be negative; using default "
            f"{DEFAULT_MIN_AVAILABLE_MEMORY_MB}.",
            file=sys.stderr,
        )
        return DEFAULT_MIN_AVAILABLE_MEMORY_MB * _BYTES_PER_MIB
    return value * _BYTES_PER_MIB


def _read_meminfo_available(path: str) -> Optional[int]:
    """Return ``MemAvailable`` from a meminfo file in bytes, or ``None``."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                if not line.startswith("MemAvailable:"):
                    continue
                parts = line.split()
                if len(parts) < 2:
                    return None
                return int(parts[1]) * _BYTES_PER_KIB
    except (OSError, ValueError):
        return None
    return None


def _read_psutil_available() -> Optional[int]:
    """Return the platform's available memory in bytes through ``psutil``."""
    try:
        import psutil
    except ImportError:
        return None
    try:
        return int(psutil.virtual_memory().available)
    except (OSError, ValueError, psutil.Error):
        return None


def read_available_memory_bytes(
    meminfo_path: str = MEMINFO_PATH,
) -> Tuple[Optional[int], Optional[str]]:
    """Return available memory in bytes and the source that reported it.

    ``/proc/meminfo`` is read first because it is the kernel's own estimate and
    needs no import. ``psutil`` is the fallback for platforms without it. Both
    values are ``None`` when no source can answer.
    """
    available = _read_meminfo_available(meminfo_path)
    if available is not None:
        return available, meminfo_path
    available = _read_psutil_available()
    if available is not None:
        return available, "psutil"
    return None, None


def _format_mib(size_bytes: int) -> str:
    """Format a byte count as a MiB value with one decimal place."""
    return f"{size_bytes / _BYTES_PER_MIB:.1f}M"


def _format_refusal(
    available_bytes: int, required_bytes: int, source: str
) -> str:
    """Build the stderr text that explains why the launch was refused."""
    return (
        "[TopsailAI-Launcher] Error: refusing to launch: available memory "
        f"{_format_mib(available_bytes)} is below the required minimum "
        f"{_format_mib(required_bytes)}.\n"
        "[TopsailAI-Launcher] Measured available memory: "
        f"{available_bytes // _BYTES_PER_KIB} kB from {source}.\n"
        "[TopsailAI-Launcher] Free memory (stop idle agents or containers) or "
        f"lower {MIN_AVAILABLE_MEMORY_ENV} (currently "
        f"{required_bytes // _BYTES_PER_MIB}; 0 disables the gate), then "
        "launch again."
    )


def check_launch_memory(
    meminfo_path: str = MEMINFO_PATH,
) -> Optional[str]:
    """Return a refusal message when available memory is below the floor.

    Returns ``None`` when the launch may proceed, which includes the disabled
    gate and a platform where memory cannot be measured. The unmeasurable case
    prints a warning so the skipped check stays visible.
    """
    required = resolve_min_available_memory_bytes()
    if required <= 0:
        return None
    available, source = read_available_memory_bytes(meminfo_path)
    if available is None:
        print(
            "[TopsailAI-Launcher] Warning: could not measure available memory; "
            "skipping the launch memory gate.",
            file=sys.stderr,
        )
        return None
    if available >= required:
        return None
    return _format_refusal(available, required, source or "unknown source")
