"""Run the real ai-team CLI through an owned tmux session."""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from pathlib import Path


# Resolve the plugin root from this file's own location so the fixture carries no
# machine-specific absolute path.
ROOT = Path(__file__).resolve().parents[3]
START_SCRIPT = ROOT / "tests/bdd/support/start_team_cli.sh"
INTERACT_SCRIPT = ROOT / "tests/bdd/support/interact_team_cli.sh"


class RealTeamCLI:
    """Own one isolated tmux session and its captured terminal output."""

    def __init__(self, endpoint: str, run_dir: Path) -> None:
        """Create a uniquely named session descriptor."""
        self.session = f"bdd-cli-{uuid.uuid4().hex[:10]}"
        self.endpoint = endpoint
        self.run_dir = run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)

    def start(self) -> None:
        """Start the separate CLI startup script in tmux."""
        subprocess.run(
            ["tmux", "new-session", "-d", "-s", self.session,
             str(START_SCRIPT), self.endpoint, str(self.run_dir)],
            check=True,
        )
        self.wait_for("Your Turn", timeout=20)

    def send(self, command: str, multiline: bool = False, expected: str | None = None) -> str:
        """Send one business or slash command through the interaction script."""
        mode = "multiline" if multiline else "single"
        baseline = self.capture()
        subprocess.run(
            [str(INTERACT_SCRIPT), str(self.run_dir), mode, command],
            check=True,
        )
        if expected is not None:
            self.wait_for_new(expected, baseline.count(expected), timeout=30)
        output = self.wait_for_new("Your Turn", baseline.count("Your Turn"), timeout=30)
        return output

    def capture(self) -> str:
        """Capture the owned pane output."""
        result = subprocess.run(
            ["tmux", "capture-pane", "-p", "-t", self.session, "-S", "-2000"],
            check=True, capture_output=True, text=True,
        )
        return result.stdout

    def wait_for_new(self, text: str, previous_count: int, timeout: float) -> str:
        """Wait until a newly produced occurrence appears in the owned pane."""
        deadline = time.monotonic() + timeout
        latest = ""
        while time.monotonic() < deadline:
            latest = self.capture()
            if latest.count(text) > previous_count:
                return latest
            time.sleep(0.1)
        raise AssertionError(f"timed out waiting for new {text!r}; pane was:\n{latest}")

    def wait_for(self, text: str, timeout: float) -> str:
        """Poll the owned pane until text appears or fail with its output."""
        deadline = time.monotonic() + timeout
        latest = ""
        while time.monotonic() < deadline:
            latest = self.capture()
            if text in latest:
                return latest
            time.sleep(0.1)
        raise AssertionError(f"timed out waiting for {text!r}; pane was:\n{latest}")

    def stop(self) -> None:
        """Stop only this test's tmux session and persist its final pane."""
        try:
            result = subprocess.run(
                ["tmux", "capture-pane", "-p", "-t", self.session, "-S", "-2000"],
                capture_output=True, text=True, check=False,
            )
            (self.run_dir / "terminal.log").write_text(result.stdout, encoding="utf-8")
        finally:
            subprocess.run(["tmux", "kill-session", "-t", self.session], check=False)


def parse_requests(path: Path) -> list[dict]:
    """Load the mock request evidence written by the conversation fixture."""
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))
