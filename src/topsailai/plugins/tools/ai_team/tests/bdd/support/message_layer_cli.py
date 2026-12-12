"""Drive the ai-team CLI against a loopback mock LLM for message-layer BDD.

The message-layer scenarios need a real CLI process, a real member launcher, and
a real persisted history, but they must not depend on a live provider. This
module owns the three pieces together: a scripted OpenAI-compatible server, the
tmux session running the CLI, and the shutdown order that releases both.

The scripted server answers by inspecting each request, so one script serves a
direct turn, a delegation turn, and a repeated delegation turn without the test
having to predict the exact request count in advance.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Any

from tests.bdd.support.mock_llm_server import (
    MockLLMServer,
    MockResponse,
    MockScript,
    tool_call,
)
from tests.bdd.support.real_cli import ROOT, RealTeamCLI


START_SCRIPT = ROOT / "tests/bdd/support/start_message_layer_cli.sh"

MANAGER_MODEL = "bdd-manager"
MEMBER_MODEL = "bdd-member"
MEMBER_ID = "ds-dev"

_MARKER = re.compile(r"TEST-OK: test\d+")


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    """Return the newest user message content, or an empty string."""
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content", "")
            return content if isinstance(content, str) else str(content)
    return ""


def _marker(text: str) -> str:
    """Return the TEST-OK marker the scenario asked for."""
    found = _MARKER.search(text)
    if not found:
        raise AssertionError(f"scenario text carries no TEST-OK marker: {text!r}")
    return found.group(0)


def _observation_text(content: Any) -> str:
    """Return the readable text of a tool observation payload.

    The framework wraps a tool result as ``{"raw_text": ..., "step_name": ...}``
    or as a list of such steps. Return the joined ``raw_text`` values so the
    manager's final answer carries the member's reply rather than raw JSON.
    """
    text = content if isinstance(content, str) else json.dumps(content)
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return text
    steps = payload if isinstance(payload, list) else [payload]
    parts = [
        str(step.get("raw_text", ""))
        for step in steps
        if isinstance(step, dict) and step.get("raw_text")
    ]
    return "\n".join(parts) if parts else text


class MessageLayerScript(MockScript):
    """Answer manager and member requests deterministically.

    A member request answers with the TEST-OK marker taken from its task, so the
    member reply is exactly what the scenario asked for and never echoes the
    task envelope back. A manager request returns a delegation tool call when the
    turn asks for one, the member result when the newest message is that result,
    and a direct answer otherwise.
    """

    def next(self, request: dict[str, Any]) -> MockResponse:
        """Validate the request bound, record it, and return its response."""
        with self._lock:
            if len(self.requests) >= self.max_requests:
                violation = "mock request limit exceeded"
                self.violations.append(violation)
                raise AssertionError(violation)
            response = self._respond(request)
            self.requests.append(request)
            return response

    def _respond(self, request: dict[str, Any]) -> MockResponse:
        """Choose the response that matches this request's role and turn."""
        messages = request.get("messages", [])
        if request.get("model") == MEMBER_MODEL:
            marker = _marker(_last_user_text(messages))
            return MockResponse(
                content=marker,
                wire_content=f"topsailai.final_answer\n{marker}",
            )
        newest = messages[-1] if messages else {}
        if newest.get("role") == "tool":
            result = _observation_text(newest.get("content", ""))
            return MockResponse(
                content=result,
                wire_content=f"topsailai.final_answer\n{result}",
            )
        text = _last_user_text(messages)
        marker = _marker(text)
        if "call subagent" in text:
            return MockResponse(
                tool_calls=(tool_call(MEMBER_ID, marker),),
                finish_reason="tool_calls",
            )
        return MockResponse(
            content=marker,
            wire_content=f"topsailai.final_answer\n{marker}",
        )


class JoinedCaptureTeamCLI(RealTeamCLI):
    """Run the message-layer startup script and join wrapped pane lines."""

    def start(self) -> None:
        """Start the message-layer startup script in this session's tmux."""
        subprocess.run(
            ["tmux", "new-session", "-d", "-s", self.session,
             str(START_SCRIPT), self.endpoint, str(self.run_dir)],
            check=True,
        )
        self.wait_for("Your Turn", timeout=60)

    def capture(self) -> str:
        """Join wrapped pane lines before returning the terminal text."""
        result = subprocess.run(
            ["tmux", "capture-pane", "-J", "-p", "-t", self.session, "-S", "-10000"],
            check=True, capture_output=True, text=True,
        )
        return result.stdout


class MessageLayerSession:
    """Own one mock server and one CLI session, and release both in order."""

    def __init__(self, run_dir: Path) -> None:
        """Create the scripted server and the CLI descriptor without starting."""
        self.run_dir = run_dir
        self.script = MessageLayerScript([])
        self.server = MockLLMServer(self.script)
        self.thread = threading.Thread(
            target=self.server.serve_forever, name="bdd-message-layer-llm", daemon=True
        )
        self.cli = JoinedCaptureTeamCLI(self.server.base_url, run_dir / "cli")

    def start(self) -> None:
        """Start the server first, then the CLI that depends on its URL."""
        self.thread.start()
        self.cli.start()

    def stop(self) -> None:
        """Stop the CLI, then the server, then verify no integrity violation."""
        try:
            self.cli.stop()
        finally:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)
            self.script.assert_valid()
