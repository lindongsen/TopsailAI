"""Real HTTP/SSE harness for the last-user-message retention BDD.

``TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE`` decides whether the most
recent human message survives a context summary. The rule is read in four
places that must agree: the User2Agent partition builder, the User2Agent
reconstruction (both the persisted and the in-memory branch), the Agent2LLM
partition builder, and the Agent2LLM reconstruction. A scenario that only
drives one of them cannot prove the switch is wired everywhere.

These scenarios drive the production summarization path over a real loopback
provider and a real SQLite database, so the client, transport, summary
reconstruction, in-memory rebuild and persisted deletion all stay inside the
assertion boundary. The provider-side request count proves the summary really
ran, and the persisted rows prove the decision survives a reload.

Author: DawsonLin
"""

from __future__ import annotations

import json
import threading
import urllib.request
from typing import Any

from topsailai.ai_base.agent_base import AgentRun
from topsailai.ai_base.llm_pool.openai_client_pool import default_openai_client_pool
from topsailai.context import ctx_manager
from topsailai.context.session_manager.__base import SessionData
from topsailai.context.session_manager.sql import SessionSQLAlchemy
from topsailai.tests.mock.llm_mock_server import MockServerConfig, create_server
from topsailai.workspace.context.agent2llm import ContextRuntimeAgent2LLM
from topsailai.workspace.context.ctx_runtime import ContextRuntimeData

SESSION_ID = "summary-last-user-retention"

# The switch under test, named once so a scenario can leave it unset to
# exercise the built-in default instead of an explicit value.
KEEP_LAST_USER_ENV = "TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE"

# The marker the mock provider returns, so a scenario can tell whether the
# summary is already present in a list or in storage at a given moment.
SUMMARY_MARKER = "SUMMARY TEXT"

SUMMARY_REPLY = json.dumps(
    [{"step_name": "final_answer", "raw_text": SUMMARY_MARKER}]
)

# The startup observation that forms the intrinsic summary head. It is small so
# the opening-observation release never fires and cannot interfere with the
# retention assertions.
OBSERVATION_TEXT = "startup context"

# The assistant turn between the head and the last user message. It is the only
# message that is compressible in every scenario.
ASSISTANT_TEXT = "work details"

# The most recent human input. This is the message the switch decides about.
LAST_USER_TEXT = "the real human task"


class SummaryLastUserRetentionScenario:
    """Own one real-HTTP retention scenario and all of its evidence."""

    def __init__(self, monkeypatch: Any, tmp_path: Any):
        """Initialize isolated configuration for one scenario."""
        self.monkeypatch = monkeypatch
        self.tmp_path = tmp_path
        self.server = None
        self.thread: threading.Thread | None = None
        self.agent: AgentRun | None = None
        self.owner: ContextRuntimeData | None = None
        self.storage: SessionSQLAlchemy | None = None
        self.agent_runtime: ContextRuntimeAgent2LLM | None = None
        self.summary_result: Any = None
        self._configure_environment()

    def _configure_environment(self) -> None:
        """Configure only the loopback provider and deterministic runtime flags."""
        values = {
            "OPENAI_API_KEY": "bdd-test-key",
            "OPENAI_MODEL": "summary-last-user-mock",
            "LLM_RESPONSE_STREAM": "0",
            "TOPSAILAI_CONTEXT_SUMMARY_MODE": "runtime",
            "TOPSAILAI_CONTEXT_SUMMARY_PROCESSOR": "agent_llm_model",
            "TOPSAILAI_INTERACTIVE_MODE": "0",
            "TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT": "0",
            "TOPSAILAI_LLM_RESPONSE_EVENTS_ENABLED": "0",
            "TOPSAILAI_MODEL_SETTINGS": "",
            "TOPSAILAI_USE_TOOL_CALLS": "0",
            "TOPSAILAI_USE_TOOL_CALLS_MODEL_PREFIXES": "",
            "TOPSAILAI_CONTEXT_MESSAGES_HEAD_OFFSET_TO_KEEP": "0",
            "TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP": "0",
            "TOPSAILAI_MODEL_MAX_CONTEXT_DEFAULT": "256000",
            "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED": "0",
            # Session retention would re-inject the whole session and make the
            # compressible set empty, which would skip the summary entirely.
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES": "0",
            # Task retention is disabled so the intrinsic head holds only the
            # opening observation. The last user message is then preserved only
            # by the switch under test, which is what makes the assertion
            # attributable to that switch and not to task retention.
            "TOPSAILAI_CTX_SUMMARY_KEEP_FIRST_TASK_MESSAGE": "0",
            # The opening-observation release deletes persisted rows on its own
            # schedule. Disabling it keeps every persisted-row assertion about
            # the retention switch alone.
            "TOPSAILAI_CONTEXT_SUMMARY_OBSERVATION_RELEASE_RATIO": "0",
            "TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD": "1000",
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD": "1000",
            "TOPSAILAI_PRINT_TOOL_STAT": "0",
            "DEBUG": "0",
        }
        for key, value in values.items():
            self.monkeypatch.setenv(key, value)
        self.monkeypatch.setattr(
            "topsailai.workspace.llm_shell.record_project_history",
            lambda _sid: None,
        )

    def start(self, keep_last_user: str | None = "1") -> None:
        """Start the provider, the database and the production runtime.

        ``keep_last_user=None`` leaves the switch variable unset, which is the
        only way to exercise the built-in default instead of an explicit value.
        """
        if keep_last_user is None:
            self.monkeypatch.delenv(KEEP_LAST_USER_ENV, raising=False)
        else:
            self.monkeypatch.setenv(KEEP_LAST_USER_ENV, keep_last_user)
        self._start_server()
        self._start_storage()
        self._start_runtime()
        self._seed()

    def _start_server(self) -> None:
        """Start one loopback provider that answers the summary request."""
        config = MockServerConfig(
            port=0,
            request_body_capacity=16,
            reply=SUMMARY_REPLY,
            stream_chunks=(SUMMARY_REPLY,),
        )
        self.server = create_server(config)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        base_url = f"http://{host}:{port}/v1"
        self.monkeypatch.setenv("OPENAI_API_BASE", base_url)
        self.monkeypatch.setenv("OPENAI_BASE_URL", base_url)

    def _start_storage(self) -> None:
        """Bind both persistence boundaries to one scenario-owned database."""
        self.storage = SessionSQLAlchemy(f"sqlite:///{self.tmp_path / 'retention.db'}")
        assert self.storage.create_session(SessionData(SESSION_ID))
        self.monkeypatch.setattr(
            ctx_manager, "get_session_manager", lambda: self.storage
        )
        self.monkeypatch.setattr(
            ctx_manager, "get_managers_by_env", lambda: [self.storage.chat_history]
        )

    def _start_runtime(self) -> None:
        """Build the production agent and the user-facing runtime."""
        self.agent = AgentRun(
            system_prompt="Keep the user task and safety constraints.",
            tools={},
            agent_name="SummaryLastUserBDD",
        )
        self.owner = ContextRuntimeData()
        self.owner.ai_agent = self.agent
        self.owner.session_id = SESSION_ID

    def _seed(self) -> None:
        """Seed the persisted conversation the summary will consume.

        The shape is the one the human reported: an opening observation, the
        assistant work it produced, and the most recent human task. With task
        retention off the intrinsic head is only the observation, so the last
        user message is preserved solely by the switch under test.
        """
        assert self.storage is not None
        messages = [
            {
                "role": "user",
                "content": {
                    "step_name": "observation",
                    "raw_text": OBSERVATION_TEXT,
                },
            },
            {"role": "assistant", "content": ASSISTANT_TEXT},
            {
                "role": "user",
                "content": {"step_name": "task", "raw_text": LAST_USER_TEXT},
            },
        ]
        for message in messages:
            self.storage.chat_history.add_session_message(
                message, session_id=SESSION_ID
            )

    def _load(self) -> list:
        """Return the persisted conversation in runtime shape."""
        assert self.storage is not None
        return list(self.storage.retrieve_messages(SESSION_ID))

    def run_summary(self, force: bool = True) -> None:
        """Run the production user-facing summarization path with a session.

        This is the persisted branch: the summary is written, the superseded
        rows are deleted, and the session is reloaded from storage. It is the
        only branch that can prove the persisted last-user row is removed.
        """
        assert self.owner is not None
        loaded = self._load()
        self.owner.messages = list(loaded)
        self.owner.ai_agent.messages = list(loaded)
        self.summary_result = self.owner.summarize_messages_for_processed(
            messages=list(loaded), force=force
        )

    def run_in_memory_summary(self, force: bool = True) -> None:
        """Run the user-facing path without a session, which is the memory branch.

        With no ``session_id`` the reconstruction takes the ``else`` branch of
        ``summarize_messages_for_processed`` and applies the result to
        ``self.messages`` directly. That is the second User2Agent call site and
        it must not touch storage.
        """
        assert self.owner is not None
        loaded = self._load()
        self.owner.messages = list(loaded)
        self.owner.ai_agent.messages = list(loaded)
        self.owner.session_id = ""
        self.summary_result = self.owner.summarize_messages_for_processed(
            messages=list(loaded), force=force
        )

    def run_agent_summary(self, force: bool = True) -> None:
        """Run the production agent-layer summarization path.

        This exercises the ``agent2llm.py`` call site, which is a different
        reconstruction than the user-facing one: it rebuilds
        ``ai_agent.messages`` from the work-memory position instead of
        ``self.messages``, and it reads its own token threshold. A scenario that
        only drives the user-facing path cannot prove this call site runs.
        """
        assert self.owner is not None
        loaded = self._load()
        self.owner.messages = list(loaded)
        self.owner.ai_agent.messages = list(loaded)
        self.agent_runtime = ContextRuntimeAgent2LLM()
        self.agent_runtime.ai_agent = self.owner.ai_agent
        self.agent_runtime.messages = list(loaded)
        self.agent_runtime.session_id = SESSION_ID
        self.summary_result = self.agent_runtime.summarize_messages_for_processing(
            force=force
        )

    # ------------------------------------------------------------------
    # Observations
    # ------------------------------------------------------------------

    def memory_texts(self) -> list[str]:
        """Return the raw text of every in-memory session message."""
        assert self.owner is not None
        return [self._text(message) for message in self.owner.messages]

    def agent_memory_texts(self) -> list[str]:
        """Return the raw text of every in-memory agent-layer message."""
        assert self.owner is not None
        return [self._text(message) for message in self.owner.ai_agent.messages]

    def persisted_texts(self) -> list[str]:
        """Return the raw persisted message text of every stored row."""
        assert self.storage is not None
        return [row.message for row in self.storage.get_messages_by_session(SESSION_ID)]

    def last_user_survives_in_memory(self) -> bool:
        """Return whether the in-memory session still carries the last user message."""
        return any(LAST_USER_TEXT in text for text in self.memory_texts())

    def last_user_survives_in_agent_memory(self) -> bool:
        """Return whether the agent layer still carries the last user message."""
        return any(LAST_USER_TEXT in text for text in self.agent_memory_texts())

    def last_user_survives_in_storage(self) -> bool:
        """Return whether a persisted row still carries the last user message."""
        return any(LAST_USER_TEXT in text for text in self.persisted_texts())

    def summary_survives_in_memory(self) -> bool:
        """Return whether the summary is present in the in-memory session."""
        return any(SUMMARY_MARKER in text for text in self.memory_texts())

    def summary_survives_in_storage(self) -> bool:
        """Return whether the summary is present in the persisted session."""
        return any(SUMMARY_MARKER in text for text in self.persisted_texts())

    def user2agent_partitions(self) -> tuple[list[str], list[str]]:
        """Return the User2Agent preserved and compressible message texts.

        The partition builder is the feasibility half of the switch: it decides
        which messages the summary is allowed to consume. If it and the
        reconstruction disagree, the summary would be told to compress a message
        that is then kept, or vice versa.
        """
        assert self.owner is not None
        loaded = self._load()
        preserved, compressible = self.owner._build_user2agent_summary_partitions(
            loaded, 0, 0
        )
        return (
            [self._text(message) for message in preserved],
            [self._text(message) for message in compressible],
        )

    def agent2llm_partitions(self) -> tuple[list[str], list[str]]:
        """Return the Agent2LLM preserved and compressible message texts."""
        assert self.owner is not None
        loaded = self._load()
        runtime = ContextRuntimeAgent2LLM()
        runtime.ai_agent = self.owner.ai_agent
        runtime.messages = list(loaded)
        runtime.session_id = SESSION_ID
        preserved, compressible = runtime._build_agent2llm_summary_partitions(
            loaded, 0, 0, False
        )
        return (
            [self._text(message) for message in preserved],
            [self._text(message) for message in compressible],
        )

    def provider_request_count(self) -> int:
        """Return how many requests actually reached the provider."""
        assert self.server is not None
        host, port = self.server.server_address
        with urllib.request.urlopen(
            f"http://{host}:{port}/debug/state", timeout=5
        ) as response:
            state = json.load(response)
        return len(state["request_bodies"])

    @staticmethod
    def _text(message: Any) -> str:
        """Return a comparable text projection of one message."""
        if isinstance(message, str):
            return message
        return json.dumps(message, sort_keys=True)

    def close(self) -> None:
        """Close the agent, the database, the exact server and its thread."""
        if self.agent is not None:
            self.agent.close()
        if self.storage is not None:
            self.storage.chat_history.engine.dispose()
            self.storage.engine.dispose()
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                raise AssertionError(
                    "summary-last-user BDD server thread did not stop"
                )
        default_openai_client_pool.close_all()