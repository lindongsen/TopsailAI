"""Deterministic OpenAI-compatible HTTP fixture for BDD tests."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


@dataclass(frozen=True)
class MockResponse:
    """One response returned for a matching completion request."""

    content: str = ""
    tool_calls: tuple[dict[str, Any], ...] = ()
    finish_reason: str = "stop"
    wire_content: str | None = None


@dataclass(frozen=True)
class MessageExpectation:
    """A deterministic expectation for one message in a request."""

    role: str
    content: str | None = None
    name: str | None = None

    def matches(self, message: dict[str, Any]) -> bool:
        """Return whether the message has the expected stable fields."""
        if message.get("role") != self.role:
            return False
        if self.content is not None and message.get("content") != self.content:
            return False
        if self.name is not None and message.get("name") != self.name:
            return False
        return True

    def describe(self) -> dict[str, Any]:
        """Return a JSON-safe diagnostic representation."""
        result: dict[str, Any] = {"role": self.role}
        if self.content is not None:
            result["content"] = self.content
        if self.name is not None:
            result["name"] = self.name
        return result


@dataclass(frozen=True)
class RequestExpectation:
    """Expected message sequence for one completion request."""

    messages: tuple[MessageExpectation, ...]
    label: str = "request"

    def validate(self, actual: list[dict[str, Any]]) -> None:
        """Reject missing, duplicated, or reordered messages with evidence."""
        expected = [item.describe() for item in self.messages]
        stable_actual = [
            {key: value for key, value in item.items() if key in {"role", "content", "name"}}
            for item in actual
        ]
        if len(actual) != len(self.messages):
            raise AssertionError(
                f"message integrity violation ({self.label}): expected sequence {expected!r}; "
                f"actual sequence {stable_actual!r}; expected {len(expected)} messages, "
                f"received {len(stable_actual)} (duplication or data loss)"
            )
        for index, (wanted, received) in enumerate(zip(self.messages, actual)):
            if not wanted.matches(received):
                raise AssertionError(
                    f"message integrity violation ({self.label}) at index {index}: "
                    f"expected sequence {expected!r}; actual sequence {stable_actual!r} "
                    f"(ordering or content mismatch)"
                )


@dataclass
class MockScript:
    """Thread-safe ordered response script and bounded request capture."""

    responses: list[MockResponse]
    expectations: list[RequestExpectation] = field(default_factory=list)
    max_requests: int = 16
    requests: list[dict[str, Any]] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def next(self, request: dict[str, Any]) -> MockResponse:
        """Validate, capture, and return the next scripted response."""
        with self._lock:
            if len(self.requests) >= self.max_requests:
                violation = "mock request limit exceeded"
                self.violations.append(violation)
                raise AssertionError(violation)
            index = len(self.requests)
            try:
                if index < len(self.expectations):
                    self.expectations[index].validate(request.get("messages", []))
                elif self.expectations:
                    raise AssertionError(
                        f"message integrity violation: unexpected request {index + 1}; "
                        f"expected exactly {len(self.expectations)} request sequences"
                    )
                if index >= len(self.responses):
                    raise AssertionError(f"unexpected mock request {index + 1}")
            except AssertionError as error:
                self.violations.append(str(error))
                raise
            self.requests.append(request)
            return self.responses[index]

    def snapshot(self) -> list[dict[str, Any]]:
        """Return a detached request snapshot."""
        with self._lock:
            return json.loads(json.dumps(self.requests))

    def assert_valid(self) -> None:
        """Fail the owning test if the server recorded an integrity violation."""
        with self._lock:
            if self.violations:
                raise AssertionError("; ".join(self.violations))


class _Handler(BaseHTTPRequestHandler):
    """Serve health checks and OpenAI chat completions."""

    server: "MockLLMServer"

    def log_message(self, _format: str, *_args: Any) -> None:
        """Keep test output controlled by pytest."""

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        """Write a JSON response."""
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        """Respond to the fixture health endpoint."""
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        """Return the next deterministic non-streaming completion."""
        if self.path != "/v1/chat/completions":
            self._json(404, {"error": {"message": "not found"}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length))
            response = self.server.script.next(request)
        except (ValueError, json.JSONDecodeError, AssertionError) as error:
            self._json(400, {"error": {"message": str(error)}})
            return
        message: dict[str, Any] = {
            "role": "assistant",
            "content": response.wire_content if response.wire_content is not None else response.content,
        }
        if response.tool_calls:
            message["tool_calls"] = list(response.tool_calls)
        self._json(200, {
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "model": request.get("model", "bdd-manager"),
            "choices": [{"index": 0, "message": message, "finish_reason": response.finish_reason}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })


class MockLLMServer(ThreadingHTTPServer):
    """Bound loopback server carrying a deterministic response script."""

    daemon_threads = True

    def __init__(self, script: MockScript) -> None:
        """Bind an ephemeral loopback port."""
        super().__init__(("127.0.0.1", 0), _Handler)
        self.script = script

    @property
    def base_url(self) -> str:
        """Return the OpenAI-compatible base URL."""
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


def start_mock_server(script: MockScript) -> tuple[MockLLMServer, threading.Thread]:
    """Start a fixture server and return its owned thread."""
    server = MockLLMServer(script)
    thread = threading.Thread(target=server.serve_forever, name="bdd-mock-llm", daemon=True)
    thread.start()
    return server, thread


def tool_call(member_id: str, task: str, call_id: str = "call-bdd-1") -> dict[str, Any]:
    """Build the native ai_team delegation tool call."""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": "ai_team_tool-call_agent", "arguments": json.dumps({"member_id": member_id, "task": task})},
    }
