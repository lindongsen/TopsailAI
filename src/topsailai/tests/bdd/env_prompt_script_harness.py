"""Real-HTTP harness for the command-produced environment prompt fragment."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

from tests.mock.llm_mock_server import MockServerConfig, create_server
from topsailai.workspace.llm_shell import get_llm_chat


class EnvPromptScriptScenario:
    """Own one direct-chat client, its script source, and a mock provider."""

    def __init__(self, monkeypatch: Any, tmp_path: Path):
        """Start the provider and configure a command-backed env fragment."""
        self.source = tmp_path / "env_fragment.txt"
        self.source.write_text("SCRIPT-FRAGMENT-ONE", encoding="utf-8")
        response = json.dumps([{"step_name": "final_answer", "raw_text": "BDD response"}])
        self.server = create_server(
            MockServerConfig(port=0, reply=response, stream_chunks=(response,))
        )
        self.server_thread = threading.Thread(
            target=self.server.serve_forever,
            name="bdd-env-prompt-script-server",
            daemon=True,
        )
        self.server_thread.start()
        base_url = f"http://127.0.0.1:{self.server.server_port}/v1"
        values = {
            "OPENAI_API_BASE": base_url,
            "OPENAI_BASE_URL": base_url,
            "OPENAI_API_KEY": "mock-env-script",
            "OPENAI_MODEL": "topsailai-env-script",
            "LLM_RESPONSE_STREAM": "0",
            "TOPSAILAI_USE_TOOL_CALLS": "0",
            "TOPSAILAI_USE_TOOL_CALLS_MODEL_PREFIXES": "",
            "TOPSAILAI_LLM_RESPONSE_EVENTS_ENABLED": "0",
            "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT": "0",
            "TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS": "0",
            "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT": f"cat {self.source}",
        }
        for key, value in values.items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv("ENV_PROMPT", raising=False)
        self.client = None

    def send(self) -> None:
        """Send one production direct-chat request over loopback HTTP."""
        self.client = get_llm_chat(
            message="BDD env prompt script task",
            session_id="",
            need_stdout=False,
            need_input_message=False,
            need_print_session=False,
            need_print_message=False,
        )
        self.client.chat(need_print=False, need_env_message=True)

    def send_again(self) -> None:
        """Send a second request on the same chat, refreshing the env message."""
        self.client.chat(
            message="BDD env prompt script second task",
            need_print=False,
            need_env_message=True,
        )

    def rewrite_source(self, text: str) -> None:
        """Change the command's output for the next regeneration."""
        self.source.write_text(text, encoding="utf-8")

    def state(self) -> dict[str, Any]:
        """Read bounded request capture from the mock server."""
        url = f"http://127.0.0.1:{self.server.server_port}/debug/state"
        with urllib.request.urlopen(url, timeout=3) as response:
            return json.load(response)

    def request_text(self, index: int) -> str:
        """Return the serialized body of one captured provider request."""
        return str(self.state()["request_bodies"][index]["body"])

    def close(self) -> None:
        """Stop this scenario's exact server thread and release its socket."""
        if self.client is not None:
            self.client.close()
            self.client = None
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=5)
        if self.server_thread.is_alive():
            raise AssertionError("env prompt script mock-server thread did not stop")
