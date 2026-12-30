"""
Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-03-23
Purpose: Context runtime base module for managing chat sessions and message handling.
"""

import math
import copy
import random
from dataclasses import replace as _replace_dataclass

from topsailai.logger import logger
from topsailai.ai_base.constants import (
    ROLE_SYSTEM,
    ROLE_USER,
    STEP_NAME_OBSERVATION,
    STEP_NAME_TASK,
    ENV_REFRESH_TRIGGER_SUMMARY_APPLIED,
)
from topsailai.ai_base.agent_base import (
    AgentBase,
)
from topsailai.tools.base.common import get_tools_for_chat
from topsailai.context import ctx_manager
from topsailai.context.token import count_tokens
from topsailai.tools import (
    story_tool,
)
from topsailai.utils import (
    json_tool,
    env_tool,
    file_tool,
    print_tool,
    message_tool,
)
from topsailai.utils.history_replay_message import history_replay_semantic_projection
from topsailai.ai_base.prompt_base import PromptBase
from topsailai.ai_base.llm_control.llm_retry import LLMRetryInteractionPolicy
from topsailai.workspace.llm_shell import LLMChat, get_llm_chat
from topsailai.hooks.points.context.summary_adapter import (
    SUMMARY_CONTROL_EXCEPTIONS as HOOK__SUMMARY_CONTROL_EXCEPTIONS,
    emit_summary_checkpoint as hook__emit_summary_checkpoint,
    classify_summary_generation_error as hook__classify_summary_generation_error,
)
from topsailai.workspace.context import summary_tool


CONTEXT_WATERMARK_NORMAL = "NORMAL"
CONTEXT_WATERMARK_LOW = "LOW"
CONTEXT_WATERMARK_HIGH = "HIGH"
CONTEXT_WATERMARK_HARD = "HARD"


class ContextWatermarkResult(object):
    """Immutable-style result of one dynamic context-watermark evaluation."""

    def __init__(
            self,
            level: str,
            current_tokens: int,
            safe_tokens: int,
            model_max_context: int,
            max_tokens: int,
            summary_safe_limit: int,
            send_limit: int,
            low_limit: float,
            high_limit: float,
        ):
        """Store the computed values so callers do not recalculate boundaries."""
        self.level = level
        self.current_tokens = current_tokens
        self.safe_tokens = safe_tokens
        self.model_max_context = model_max_context
        self.max_tokens = max_tokens
        self.summary_safe_limit = summary_safe_limit
        self.send_limit = send_limit
        self.low_limit = low_limit
        self.high_limit = high_limit


class ContextRuntimeBase(object):
    """
    Context manager for runtime (session).

    Manages user chat sessions and maintains message history between users and agents.

    Variables:
        self.messages: User chats to agent in the current session.
        self.ai_agent.messages: Agent chats to LLM.
    """

    def __init__(self):
        """
        Initialize the ContextRuntimeBase instance.

        Sets up default values for session ID, messages list, and AI agent reference.
        """
        from topsailai.workspace.session_runtime import SessionRuntimeTracker

        self.summary_count = 0
        self.session_id = ""
        self.messages = []
        self.ai_agent: AgentBase = None
        self.session_runtime = SessionRuntimeTracker()

    def _record_summary_applied(self):
        """Refresh rebuilt context, count its summary, and persist the delta."""
        update_environment = getattr(self.ai_agent, "update_message_for_env", None)
        if callable(update_environment):
            update_environment(trigger=ENV_REFRESH_TRIGGER_SUMMARY_APPLIED)
        self.summary_count += 1
        if not self.session_id:
            return
        try:
            from topsailai.context import ctx_manager

            manager = ctx_manager.get_session_manager()
            if manager is None or not manager.accumulate_session_metrics(
                    self.session_id, summary_count=1):
                logger.warning("Summary count persistence failed: session_id=%s", self.session_id)
        except Exception:
            logger.warning("Summary count persistence failed: session_id=%s", self.session_id,
                           exc_info=True)

    @property
    def last_user_message(self):
        """
        Get the last user message from self.messages of current session.

        IMPORTANT DESIGN NOTE:
        This property intentionally scans self.messages (the User2Agent persisted
        session layer), NOT self.ai_agent.messages (the Agent2LLM ephemeral ReAct
        context). The "last user message" is defined as the most recent real human
        input to the agent. The Agent2LLM layer contains internal user-role messages
        such as tool observations and task injections, which must NOT be treated as
        the last user message. When Agent2LLM summarization needs to preserve the
        last user message, it relies on this property to obtain the correct human
        message from the User2Agent session.

        Returns:
            dict or None: The last message from ROLE_USER, or None if not found.
        """
        last_user_msg = None
        for msg in reversed(self.messages):
            msg_dict = json_tool.json_load(msg)
            if msg_dict["role"] == ROLE_USER:
                last_user_msg = msg
                break
        return last_user_msg

    def init(self, session_id: str, ai_agent: AgentBase):
        """
        Initialize the context runtime with session ID and AI agent.

        Args:
            session_id (str): Unique identifier for the session.
            ai_agent (AgentBase): The AI agent instance to use for processing.

        Returns:
            None
        """
        self.session_id = session_id
        self.ai_agent = ai_agent
        self.session_runtime.bind(session_id)
        self.reset_messages()
        return

    def append_message(self, message: dict):
        """
        Append a message to the in-memory messages list.

        The generic name is intentional: this method operates on the in-memory
        ``self.messages`` list, not on persistent session storage. Names like
        ``append_session_message`` would incorrectly imply a storage operation.

        Args:
            message (dict): The message dictionary to append.

        Returns:
            None
        """
        if not message:
            return

        self.messages.append(message)

    def set_messages(self, value: list):
        """
        Set a new value for the in-memory messages list.

        Replaces all existing messages with the provided list. The replacement
        is performed in-place (clear + extend) so that the ``self.messages``
        object reference is preserved and any external references to the same
        list remain valid.

        The generic name is intentional: this method operates on the in-memory
        ``self.messages`` list, not on persistent session storage. Names like
        ``set_session_messages`` would incorrectly imply a storage operation.

        Args:
            value (list): New list of messages to set.

        Returns:
            None
        """
        if not value:
            value = []
        if value is self.messages:
            return
        self.messages.clear()
        self.messages += value
        return

    def reset_messages(self):
        """
        Reset the in-memory messages list from session storage.

        Retrieves messages from the session storage and updates the in-memory
        ``self.messages`` list via ``set_messages``.

        The generic name is intentional: this method operates on the in-memory
        ``self.messages`` list, not on persistent session storage. Names like
        ``reset_session_messages`` would incorrectly imply a storage operation.

        Returns:
            None
        """
        if self.session_id:
            messages_from_session = ctx_manager.get_messages_by_session(self.session_id) or []
            self.set_messages(messages_from_session)
        return

    def delete_message(self, index: int):
        """
        Delete a single message from the in-memory messages list by index.

        This mutates the list in-place, which is safe because it does not
        replace the ``self.messages`` reference. The method is kept as a
        controlled mutator entry point so that all deletions go through the
        same API.

        Args:
            index (int): Zero-based index of the message to remove.

        Raises:
            AssertionError: If index is out of the valid range.

        Returns:
            None
        """
        assert 0 <= index < len(self.messages), "index out of range"

        del self.messages[index]
        return

    def clear_messages(self):
        """
        Clear all messages from the in-memory messages list.

        This mutates the list in-place, which is safe because it does not
        replace the ``self.messages`` reference. The method is kept as a
        controlled mutator entry point so that all clear operations go through
        the same API.

        Returns:
            None
        """
        self.messages.clear()
        return

    ###############################################################
    # Summarization message-structure helpers
    ###############################################################
    #
    # Clarified design for context summarization (both User2Agent and Agent2LLM):
    #
    #   final new_messages = head_portion + [summary_answer] + [last_user_message]
    #
    # - head_portion: the intrinsic prefix selected by the shared summary-head
    #   policy. By default it ends at the first user task; when task retention
    #   is disabled it contains only any leading system messages and the
    #   contiguous opening user-observation block. The variable
    #   `keeping_messages` (formerly `task_messages`) represents this prefix,
    #   NOT the set of all task messages.
    # - summary_answer: exactly one assistant message produced by _summarize_messages.
    # - last_user_message: exactly one final user message kept at the tail.
    #
    # The summarizer still receives the current runtime messages. In the default
    # "runtime" summary mode the LLM is fed from the layer's full runtime message
    # store (self.messages for User2Agent, self.ai_agent.messages for Agent2LLM),
    # so the wrapper argument is the runtime messages while the actual summary
    # context is the full runtime history.
    ###############################################################

    @staticmethod
    def _is_task_message(msg) -> bool:
        """
        Check whether a message is a user task message that must be preserved.

        A task message is identified by:
        - role == "user"
        - content is a dict (or JSON object) with step_name == "task"

        Args:
            msg: A message dict or JSON-serialized message string.

        Returns:
            bool: True if the message is a task message, False otherwise.
        """
        msg_dict = json_tool.safe_json_load(msg)
        if not isinstance(msg_dict, dict):
            return False
        if msg_dict.get("role") != ROLE_USER:
            return False
        content = msg_dict.get("content")
        if isinstance(content, dict):
            return content.get("step_name") == STEP_NAME_TASK
        if isinstance(content, str):
            try:
                parsed = json_tool.json_load(content)
                if isinstance(parsed, dict):
                    return parsed.get("step_name") == STEP_NAME_TASK
            except Exception:
                pass
        return False

    @staticmethod
    def _normalize_message_value(value):
        """
        Recursively normalize a message value so JSON-string payloads are parsed
        before comparison.

        Delegates to :mod:`topsailai.utils.message_tool` so the same logic can
        be reused by other layers (e.g. ``ai_base``) without creating a circular
        dependency.
        """
        return message_tool._normalize_message_value(value)
    @staticmethod
    def _message_equal(a, b) -> bool:
        """
        Compare two messages for semantic equality.

        Delegates to :mod:`topsailai.utils.message_tool` so the same logic can
        be reused by other layers (e.g. ``ai_base``) without creating a circular
        dependency.
        """
        return message_tool.message_equal(a, b)

    @staticmethod
    def _message_in_list(msg, msg_list: list) -> bool:
        """
        Check whether a semantically equal message already exists in a list.

        Delegates to :mod:`topsailai.utils.message_tool` so the same logic can
        be reused by other layers (e.g. ``ai_base``) without creating a circular
        dependency.
        """
        return message_tool.message_in_list(msg, msg_list)

    @staticmethod
    def _message_index_in_list(msg, msg_list: list) -> int:
        """
        Find the index of the first message in ``msg_list`` that is semantically
        equal to ``msg``.

        Delegates to :mod:`topsailai.utils.message_tool` so the same logic can
        be reused by other layers (e.g. ``ai_base``) without creating a circular
        dependency.
        """
        return message_tool.message_index_in_list(msg, msg_list)

    def _log_summarize_message_identity_changes(
            self,
            method_name: str,
            original_messages: list,
            new_messages: list,
            summary_message,
        ) -> None:
        """
        Log messages in ``new_messages`` that are not identical (by ``is``) to any
        message in ``original_messages``.

        This helps observe whether summarization unexpectedly replaces or inserts
        messages. The summary message itself is excluded because it is always
        newly generated by the LLM and therefore never identical to an original
        message.

        This check is controlled by the ``TOPSAILAI_LOG_SUMMARIZE_MESSAGE_IDENTITY_CHANGES``
        environment variable and defaults to enabled.

        Args:
            method_name (str): Name of the summarization method for the log prefix.
            original_messages (list): Messages before summarization.
            new_messages (list): Messages after summarization.
            summary_message: The LLM-generated summary message to exclude.
        """
        if not env_tool.EnvReaderInstance.check_bool(
            "TOPSAILAI_LOG_SUMMARIZE_MESSAGE_IDENTITY_CHANGES", default=True
        ):
            return

        if not original_messages or not new_messages:
            return

        original_ids = {id(msg) for msg in original_messages}
        for i, msg in enumerate(new_messages):
            if msg is summary_message:
                continue
            if id(msg) not in original_ids:
                logger.warning(
                    "[%s] new_messages[%s] is not identical to any original message; "
                    "it may have been inserted or replaced during summarization",
                    method_name, i,
                )

    def _split_task_messages(self, messages: list) -> tuple[list, list]:
        """
        Split messages into task messages and non-task messages.

        Args:
            messages (list): The original message list.

        Returns:
            tuple[list, list]: (task_messages, non_task_messages) in original order.
        """
        task_messages = []
        non_task_messages = []
        for msg in messages:
            if self._is_task_message(msg):
                task_messages.append(msg)
            else:
                non_task_messages.append(msg)
        return task_messages, non_task_messages

    @staticmethod
    def _is_observation_message(message) -> bool:
        """Return whether a message belongs to the opening user-observation block.

        Both task inputs and contextual observations use the user role, so the
        role alone cannot distinguish them. Requiring ``step_name=observation``
        prevents ordinary user messages and tasks from becoming stable summary
        anchors.
        """
        message_dict = json_tool.safe_json_load(message)
        if not isinstance(message_dict, dict) or message_dict.get("role") != ROLE_USER:
            return False
        content = json_tool.safe_json_load(message_dict.get("content"))
        return (
            isinstance(content, dict)
            and content.get("step_name") == STEP_NAME_OBSERVATION
        )

    def _get_observation_release_ratio(self) -> float:
        """Return the configured opening-observation release ratio.

        A value of ``0`` or below disables the release, which preserves the
        historical behavior of pinning the opening observation indefinitely.
        """
        default_ratio = 0.8
        ratio = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_SUMMARY_OBSERVATION_RELEASE_RATIO",
            default=default_ratio,
            formatter=float,
        )
        # A mocked or malformed reader may return a non-numeric object, so the
        # type is checked before any comparison instead of trusting the reader.
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
            logger.warning(
                "invalid TOPSAILAI_CONTEXT_SUMMARY_OBSERVATION_RELEASE_RATIO [%s], using default %s",
                ratio,
                default_ratio,
            )
            return default_ratio
        ratio = float(ratio)
        if not math.isfinite(ratio) or ratio > 1:
            logger.warning(
                "invalid TOPSAILAI_CONTEXT_SUMMARY_OBSERVATION_RELEASE_RATIO [%s], using default %s",
                ratio,
                default_ratio,
            )
            return default_ratio
        if ratio <= 0:
            return 0.0
        return ratio

    # ------------------------------------------------------------------
    # PITFALLS: only the LEADING CONTIGUOUS user-role observation block may
    # be released, and in practice that block holds exactly ONE message.
    #
    # 1. Only user-role observation messages are eligible. Eligibility is
    #    decided by _is_observation_message(), which requires BOTH
    #    role == ROLE_USER and content.step_name == STEP_NAME_OBSERVATION.
    #    The role check is not redundant: task inputs also use the user
    #    role, so step_name alone would treat a task as an observation.
    #
    # 2. The startup observation is injected once, at session start, so a
    #    normal session has a single observation at the head. A block of
    #    several messages appears only when more than one startup
    #    observation was injected back to back. Never assume "all
    #    observations" and never assume "exactly one": scan the contiguous
    #    run and stop at the first message that is not an observation.
    #
    # 3. Contiguity is the ONLY separator, because a tool result can also be
    #    a user-role observation message. add_tool_message() appends
    #    role=ROLE_TOOL only when a tool_call_id is available; without one it
    #    falls back to role=ROLE_USER while keeping
    #    step_name=STEP_NAME_OBSERVATION. Such a message is therefore
    #    indistinguishable from startup context by shape alone, and it sits
    #    after the assistant/tool exchange rather than at the head. Removing
    #    it would strip a tool result out of the conversation, so the scan
    #    MUST stop at the first non-observation message instead of collecting
    #    every observation in the list.
    #
    # 4. Do not locate the block by content. A later message may
    #    legitimately repeat the startup text (a user quoting it, a
    #    summary echoing it), and content matching would delete that one
    #    instead. Return an index span and delete exactly those positions.
    #
    # 5. Leading system messages are skipped first. The system prompt sits
    #    at the head, so the observation block starts after it; scanning
    #    from index 0 without skipping system messages would find nothing.
    #
    # 6. A released observation can come back through another path. When
    #    the observation is the only user message, last_user_message
    #    returns the observation itself, so a "keep the last user message"
    #    rule resurrects it. The persisted rows must likewise be deleted
    #    before the session reload, otherwise the reload restores them and
    #    the release silently has no effect in production while every
    #    in-memory assertion still passes.
    # ------------------------------------------------------------------
    def _opening_observation_span(self, messages: list) -> tuple[int, int]:
        """Return the ``[start, end)`` span of the opening observation block.

        Only the leading contiguous run of user-role observation messages
        qualifies, and in practice that run holds exactly one message. A tool
        result can also be a user-role observation message, because
        ``add_tool_message()`` falls back to the user role when no
        ``tool_call_id`` is available, so a later observation is not startup
        context and must not be released. Scanning therefore stops at the first
        non-observation message. An index span is returned instead of the
        messages themselves so callers can drop exactly those positions without
        relying on content equality, which would also match a later message that
        legitimately repeats the startup text.
        """
        index = 0
        # Skip the leading system prompt so the scan starts at the first
        # non-system message, which is where the observation block begins.
        while index < len(messages):
            message_dict = json_tool.safe_json_load(messages[index])
            if not isinstance(message_dict, dict) or message_dict.get("role") != ROLE_SYSTEM:
                break
            index += 1
        start = index
        # Consume the contiguous user-role observation run only. In a normal
        # session this loop advances exactly once, because the startup
        # observation is injected a single time; it advances more only when
        # several startup observations were injected back to back. Stopping at
        # the first non-observation message is what keeps a later user-role
        # observation, such as a tool result without a tool_call_id, out of the
        # released span.
        while index < len(messages) and self._is_observation_message(messages[index]):
            index += 1
        return start, index

    def _get_observation_release_budget(self, token_threshold: int) -> int:
        """Return the usable input token budget for the release decision.

        The raw context window is not an input budget, so the budget is the
        smaller of this layer's token summarize threshold and the model
        summary-safe input limit. When neither is available the release stays
        disabled rather than guessing a denominator.
        """
        candidates = []
        if isinstance(token_threshold, int) and token_threshold > 0:
            candidates.append(token_threshold)

        llm_model = getattr(self.ai_agent, "llm_model", None) if getattr(self, "ai_agent", None) else None
        limits = self._compute_context_limits(
            getattr(llm_model, "model_name", ""),
            getattr(llm_model, "max_tokens", 0),
        )
        if limits is not None:
            candidates.append(limits[1])

        if not candidates:
            return 0
        return min(candidates)

    def _delete_persisted_opening_observation(
            self,
            session_id: str,
            removed_messages: list = None,
    ) -> int:
        """Delete the persisted rows of the messages released in memory.

        The span is recomputed on the raw records instead of being mapped from
        the in-memory list, because span detection is shape-independent and a
        length-based slice would delete the wrong rows once the in-memory list no
        longer starts with the observation.

        Recomputing the span alone is NOT sufficient. This method runs after the
        normal summary path has already deleted rows, so two observations that
        were separated by a task and an assistant message can become contiguous.
        The recomputed span then covers a later user-role observation that the
        in-memory decision never selected, and deleting it would remove a tool
        result from the conversation. The deletion is therefore bounded by
        ``removed_messages``: each released message is matched to the first
        unselected row inside the span by semantic projection, and only matched
        rows are deleted. When no row matches, nothing is deleted, which is the
        correct outcome because the normal path already removed that row.

        Args:
            session_id (str): Session whose persisted rows must be removed.
            removed_messages (list, optional): Messages the in-memory release
                actually removed. ``None`` falls back to the whole leading span,
                which is only safe when no other deletion ran in between.

        Returns:
            int: Number of persisted rows removed.
        """
        raw_messages = ctx_manager.get_messages_by_session(session_id, for_raw=True) or []
        if not raw_messages:
            return 0
        raw_values = [raw_msg.message for raw_msg in raw_messages]
        start, end = self._opening_observation_span(raw_values)
        if start >= end:
            return 0

        candidates = raw_messages[start:end]
        if removed_messages is not None:
            candidates = self._match_persisted_rows(candidates, removed_messages)
        msg_ids = [raw_msg.msg_id for raw_msg in candidates]
        if not msg_ids:
            return 0
        ctx_manager.del_session_messages(session_id, msg_ids)
        # Persisted removal is the half that survives a restart, so it is
        # reported separately from the in-memory removal.
        print_tool.print_warning(
            f"[Summarization] released opening observation from session: "
            f"session_id={session_id}, removed_rows={len(msg_ids)}"
        )
        self._record_observation_release_event(
            removed=len(msg_ids),
            block_tokens=0,
            budget=0,
            ratio=0.0,
            session_id=session_id,
            persisted=True,
        )
        return len(msg_ids)

    @staticmethod
    def _trim_opening_span_at_tool_result(messages: list, start: int, end: int) -> int:
        """Return the span end before the first tool-result row inside the span.

        A summary can delete the rows between the opening observation and a
        later user-role tool observation, which makes the later one contiguous
        with the opening block. Such a row carries a ``tool_call_id`` key
        (``None`` when no tool call id was available), while the startup
        context observation never does, so the key is the marker that keeps a
        tool result out of the cleared span.

        Args:
            messages (list): Raw persisted message values in chronological order.
            start (int): Span start index.
            end (int): Span end index (exclusive).

        Returns:
            int: The trimmed end index.
        """
        for index in range(start, end):
            message_dict = json_tool.safe_json_load(messages[index])
            if isinstance(message_dict, dict) and "tool_call_id" in message_dict:
                return index
        return end

    def clear_opening_observation(self, session_id: str) -> int:
        """Delete the persisted leading contiguous startup-observation span.

        Unlike ``_delete_persisted_opening_observation`` this is not bounded by
        a prior in-memory removal: the whole leading span is the target. The
        span is recomputed on the raw rows so it is shape-independent, and it
        is trimmed at the first tool-result row so a later user-role tool
        observation that became contiguous after a summary is never removed.

        Args:
            session_id (str): Session whose opening observation rows are removed.

        Returns:
            int: Number of persisted rows removed.
        """
        raw_messages = ctx_manager.get_messages_by_session(session_id, for_raw=True) or []
        if not raw_messages:
            return 0
        raw_values = [raw_msg.message for raw_msg in raw_messages]
        start, end = self._opening_observation_span(raw_values)
        end = self._trim_opening_span_at_tool_result(raw_values, start, end)
        if start >= end:
            return 0
        msg_ids = [raw_msg.msg_id for raw_msg in raw_messages[start:end]]
        ctx_manager.del_session_messages(session_id, msg_ids)
        print_tool.print_warning(
            f"[Resume] cleared opening observation: session_id={session_id}, "
            f"removed_rows={len(msg_ids)}"
        )
        return len(msg_ids)

    def _match_persisted_rows(self, candidates: list, removed_messages: list) -> list:
        """Return the persisted rows that correspond to the released messages.

        Matching is by semantic projection, so the storage-only ``create_time``
        field cannot prevent a match, and each row is selected at most once so a
        repeated message cannot cause a double deletion.

        Args:
            candidates (list): Persisted records inside the recomputed span.
            removed_messages (list): Messages the in-memory release removed.

        Returns:
            list: The matched persisted records, in the order of the released
                messages.
        """
        matched = []
        selected_ids = set()
        for removed in removed_messages:
            removed_dict = json_tool.safe_json_load(removed)
            if not isinstance(removed_dict, dict):
                continue
            removed_projection = history_replay_semantic_projection(removed_dict)
            for raw_msg in candidates:
                if raw_msg.msg_id in selected_ids:
                    continue
                raw_dict = json_tool.safe_json_load(raw_msg.message)
                if not isinstance(raw_dict, dict):
                    continue
                if history_replay_semantic_projection(raw_dict) == removed_projection:
                    matched.append(raw_msg)
                    selected_ids.add(raw_msg.msg_id)
                    break
        return matched

    def release_opening_observation_after_summary(
            self,
            messages: list,
            token_threshold: int = 0,
            session_id: str = "",
    ) -> int:
        """Remove the opening observation from a finished summary result.

        This is a post-step: it runs only after summarization has completed and
        the result has already been constructed, so the summary LLM still
        received the observation and its content survives inside the summary. A
        skipped summarization never reaches this method, which is intentional
        because without a summary there is nothing to compensate for the removed
        content.

        The observation is released only when it occupies more than the
        configured ratio of the usable input budget. Below that ratio it stays
        pinned, because keeping it avoids an unnecessary summary request.

        Args:
            messages (list): The finished message list, mutated in place.
            token_threshold (int): This layer's token summarize threshold, or 0.
            session_id (str): Session whose persisted rows must be removed too.

        Returns:
            int: Number of in-memory messages removed.
        """
        ratio = self._get_observation_release_ratio()
        if ratio <= 0:
            return 0

        start, end = self._opening_observation_span(messages)
        if start >= end:
            return 0

        budget = self._get_observation_release_budget(token_threshold)
        if budget <= 0:
            return 0

        # Normalize both shapes so the in-memory dict path and the persisted
        # JSON-string path measure the same text and cannot disagree about
        # whether the release fired.
        normalized = [json_tool.safe_json_load(msg) for msg in messages[start:end]]
        block_tokens = self._get_current_tokens(normalized) or 0
        if block_tokens <= budget * ratio:
            return 0

        released_messages = messages[start:end]
        del messages[start:end]
        removed = end - start
        # This release is rare, so it is reported as a warning instead of a
        # per-step print: the operator must be able to see that conversation
        # messages were removed without enabling step printing.
        print_tool.print_warning(
            f"[Summarization] released opening observation: removed={removed}, "
            f"block_tokens={block_tokens}, budget={budget}, ratio={ratio}, "
            f"session_id={session_id or ''}"
        )
        self._record_observation_release_event(
            removed=removed,
            block_tokens=block_tokens,
            budget=budget,
            ratio=ratio,
            session_id=session_id,
        )
        if session_id:
            # Pass the exact messages removed in memory so the persisted
            # deletion cannot widen to a later observation that became
            # contiguous after the normal summary path deleted the rows between.
            self._delete_persisted_opening_observation(
                session_id,
                removed_messages=released_messages,
            )
        return removed

    def _record_observation_release_event(
            self,
            removed: int,
            block_tokens: int,
            budget: int,
            ratio: float,
            session_id: str,
            persisted: bool = False,
    ) -> None:
        """Record the opening-observation release as an event.

        Every behavior that changes the message list must leave an event record
        so the removal can be audited after the fact. Event recording is
        best-effort: a failure is logged and never interrupts summarization.

        Args:
            removed (int): Number of messages or rows removed.
            block_tokens (int): Measured tokens of the released block, or 0 when
                the caller only reports a persisted removal.
            budget (int): Budget used for the decision, or 0 for a persisted
                removal that carries no decision data.
            ratio (float): Configured ratio, or 0.0 for a persisted removal.
            session_id (str): Session whose rows were removed, or "".
            persisted (bool): Whether this event reports the persisted removal
                rather than the in-memory removal.
        """
        try:
            from topsailai.events import record_event

            record_event(
                "context.summary.opening_observation_released",
                {
                    "removed_messages": removed,
                    "block_tokens": block_tokens,
                    "budget_tokens": budget,
                    "ratio": ratio,
                    "session_id": session_id or "",
                    "persisted": persisted,
                },
                session_id=session_id or None,
            )
        except Exception:
            logger.exception("failed to record opening observation release event")

    def _get_summary_head_messages(
        self,
        messages: list,
        max_count: int = 7,
        keep_first_task: bool | None = None,
    ) -> list:
        """Build the intrinsic head retained during context summarization.

        With task retention enabled, this preserves the legacy task-inclusive
        prefix and its bounded fallback. With retention disabled, it preserves
        only leading system messages followed by the contiguous opening
        user-observation block. Contiguity is essential: observations appearing
        later may be tool results or runtime events rather than startup context.

        Args:
            messages (list): Messages in chronological order.
            max_count (int): Legacy fallback bound used only when task retention
                is enabled and no task has been encountered.
            keep_first_task (bool | None): Explicit behavior override. ``None``
                reads ``TOPSAILAI_CTX_SUMMARY_KEEP_FIRST_TASK_MESSAGE`` so a
                caller-provided value always takes precedence over process
                configuration.

        Returns:
            list: The intrinsic, chronological summary-head prefix.
        """
        if keep_first_task is None:
            # Centralize environment resolution here so feasibility checks,
            # in-memory reconstruction, and persistent deletion cannot drift.
            keep_first_task = env_tool.EnvReaderInstance.check_bool(
                "TOPSAILAI_CTX_SUMMARY_KEEP_FIRST_TASK_MESSAGE", True
            )

        if keep_first_task:
            # Preserve the historical contract, including its bounded no-task
            # fallback, when the new switch is unset or explicitly enabled.
            head_messages = []
            for i, msg in enumerate(messages):
                head_messages.append(msg)
                if self._is_task_message(msg):
                    break
                if i > max_count:
                    break
            return head_messages

        head_messages = []
        index = 0
        # A caller may pass the full list instead of the work-memory slice, so
        # retain any system prefix before locating the opening context block.
        while index < len(messages):
            message_dict = json_tool.safe_json_load(messages[index])
            if not isinstance(message_dict, dict) or message_dict.get("role") != ROLE_SYSTEM:
                break
            head_messages.append(messages[index])
            index += 1

        # Stop at the first non-observation. Scanning farther would incorrectly
        # promote later runtime observations into a cross-summary stable head.
        while index < len(messages) and self._is_observation_message(messages[index]):
            head_messages.append(messages[index])
            index += 1

        # Deliberately do not apply max_count here. After the first summary the
        # task may be absent, and a positional fallback would absorb the prior
        # summary and make the retained head drift on every subsequent round.
        return head_messages

    def _get_messages_before_first_user_task_message(
        self,
        messages: list,
        max_count: int = 7,
    ) -> list:
        """Return the legacy task-inclusive summary head.

        This compatibility wrapper pins ``keep_first_task`` to ``True`` so old
        callers retain their historical behavior regardless of the new switch.
        """
        return self._get_summary_head_messages(
            messages,
            max_count=max_count,
            keep_first_task=True,
        )

    def _get_first_and_last_task_messages(self, messages: list) -> list:
        task_messages, _ = self._split_task_messages(messages)
        if not task_messages:
            return []
        first_and_last_task_messages = []
        if task_messages:
            first_and_last_task_messages = [
                task_messages[0],
                task_messages[-1],
            ]
            if self._message_equal(task_messages[0], task_messages[-1]):
                first_and_last_task_messages = [task_messages[0]]
        return first_and_last_task_messages

    def _merge_task_messages(
            self,
            original_messages: list,
            new_messages: list,
            task_messages: list,
        ) -> list:
        """
        Merge the head_portion back into the summarized message list.

        `task_messages` here is actually the head_portion: messages from the
        beginning of the original list up to and including the first user task
        message. They are re-inserted into new_messages so the final structure
        remains:

            head_portion + [summary_answer] + [last_user_message]

        Each head_portion message is placed immediately after its original
        predecessor if that predecessor survived summarization. If the
        predecessor was summarized away, the message is inserted right before
        the summary message, keeping chronological order relative to the
        summary and any surviving tail messages.

        Args:
            original_messages (list): The full original message list, including
                the head_portion messages that were split out.
            new_messages (list): The post-summary message list without the
                head_portion (typically head_offset + session + summary +
                last user message).
            task_messages (list): The head_portion messages to preserve.

        Returns:
            list: The merged message list with the head_portion in place.
        """
        if not task_messages:
            return new_messages

        # Locate the summary message: the first message in new_messages that did
        # not exist in original_messages (e.g. the LLM-generated summary).
        summary_index = None
        for i, msg in enumerate(new_messages):
            if not self._message_in_list(msg, original_messages):
                summary_index = i
                break

        result_messages = list(new_messages)

        for task_msg in task_messages:
            if self._message_in_list(task_msg, result_messages):
                continue
            predecessor = None
            for orig_idx, msg in enumerate(original_messages):
                if self._message_equal(msg, task_msg):
                    predecessor = original_messages[orig_idx - 1] if orig_idx > 0 else None
                    break

            if predecessor is None:
                insert_pos = 0
            else:
                pred_idx = self._message_index_in_list(predecessor, result_messages)
                if pred_idx >= 0:
                    insert_pos = pred_idx + 1
                else:
                    # Predecessor was summarized; place task before the summary.
                    insert_pos = summary_index if summary_index is not None else len(result_messages)

            result_messages.insert(insert_pos, task_msg)

            # Summary index shifts if we inserted before it.
            if summary_index is not None and insert_pos <= summary_index:
                summary_index += 1

        return result_messages

    ###############################################################
    # Env
    ###############################################################

    def _resolve_model_max_context(self, model_name: str) -> int | None:
        """Resolve the active model's maximum context window from environment."""
        raw_map = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_MODEL_MAX_CONTEXT_MAP", default=""
        )
        context_map = {}
        if raw_map and str(raw_map).strip():
            context_map = json_tool.safe_json_load(str(raw_map).strip())
            if not isinstance(context_map, dict):
                logger.warning(
                    "TOPSAILAI_MODEL_MAX_CONTEXT_MAP must be a valid JSON object"
                )
                return None

        mapped_value = context_map.get(model_name) if model_name else None
        if mapped_value is not None:
            try:
                mapped_value = int(mapped_value)
            except (TypeError, ValueError):
                logger.warning(
                    "TOPSAILAI_MODEL_MAX_CONTEXT_MAP value for model %s must be a positive integer",
                    model_name,
                )
                return None
            if mapped_value > 0:
                return mapped_value
            logger.warning(
                "TOPSAILAI_MODEL_MAX_CONTEXT_MAP value for model %s must be positive",
                model_name,
            )
            return None

        default_value = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_MODEL_MAX_CONTEXT_DEFAULT",
            default=0,
            formatter=int,
        ) or 0
        return default_value if default_value > 0 else None

    def _get_watermark_ratios(self) -> tuple[float, float]:
        """Read valid low/high ratios or return the documented paired defaults."""
        low_ratio = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_LOW_WATERMARK_RATIO",
            formatter=float,
        )
        high_ratio = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_HIGH_WATERMARK_RATIO",
            formatter=float,
        )
        if (
                low_ratio is None
                or high_ratio is None
                or not 0 < low_ratio < high_ratio < 1
            ):
            logger.warning(
                "invalid context watermark ratios low=%s high=%s; using defaults 0.73 and 0.93",
                low_ratio,
                high_ratio,
            )
            return 0.73, 0.93
        return low_ratio, high_ratio

    def _estimate_safe_tokens(self, raw_tokens: int) -> int:
        """Apply the configured conservative coefficient to a token estimate."""
        coefficient = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_TOKEN_SAFETY_COEF",
            default=1.05,
            formatter=float,
        )
        try:
            coefficient = float(coefficient)
        except (TypeError, ValueError):
            coefficient = None
        if coefficient is None or not math.isfinite(coefficient) or coefficient < 1.0:
            logger.warning(
                "invalid TOPSAILAI_CONTEXT_TOKEN_SAFETY_COEF=%s; using 1.05",
                coefficient,
            )
            coefficient = 1.05
        return int((max(0, raw_tokens) * coefficient) + 0.999999999)

    def _compute_context_limits(
            self,
            model_name: str,
            max_tokens: int,
        ) -> tuple[int, int, int] | None:
        """Compute model maximum, summary-safe limit, and absolute send limit."""
        model_max_context = self._resolve_model_max_context(model_name)
        if model_max_context is None:
            return None

        try:
            max_tokens = int(max_tokens)
        except (TypeError, ValueError):
            max_tokens = 0
        margin = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_SUMMARY_OP_MARGIN",
            default=8192,
            formatter=int,
        )
        if margin is None or margin < 0:
            logger.warning(
                "invalid TOPSAILAI_CONTEXT_SUMMARY_OP_MARGIN=%s; using 8192",
                margin,
            )
            margin = 8192

        send_limit = model_max_context - max(0, max_tokens)
        summary_safe_limit = send_limit - margin
        return model_max_context, summary_safe_limit, send_limit

    def _resolve_summary_input_messages(self, messages):
        """Resolve the exact message list that the summary LLM will receive."""
        if env_tool.EnvReaderInstance.get(
                "TOPSAILAI_CONTEXT_SUMMARY_MODE"
            ) != "runtime":
            return messages

        all_messages = self._get_token_calculation_messages()
        if not all_messages:
            all_messages = messages
        if all_messages and messages and len(all_messages) < len(messages):
            all_messages = messages
        return all_messages

    def _check_dynamic_summary_feasibility(
            self,
            summary_messages,
            preserved_tokens: int,
            summary_token_reserve: int,
        ) -> tuple[bool, str, int | None, int | None]:
        """Check hard model-capacity limits before invoking the summary LLM."""
        llm_model = getattr(self.ai_agent, "llm_model", None) if self.ai_agent else None
        model_name = getattr(llm_model, "model_name", "")
        max_tokens = getattr(llm_model, "max_tokens", 0)
        limits = self._compute_context_limits(model_name, max_tokens)
        if limits is None:
            return True, "", None, None

        model_max_context, summary_safe_limit, _send_limit = limits
        input_tokens = self._get_current_tokens(summary_messages)
        if input_tokens is None:
            return False, "summary_input_tokens_unavailable", None, summary_safe_limit

        safe_input_tokens = self._estimate_safe_tokens(input_tokens)
        safe_preserved_tokens = self._estimate_safe_tokens(preserved_tokens)
        if safe_input_tokens > model_max_context:
            return False, "summary_input_exceeds_model_context", input_tokens, summary_safe_limit
        if safe_input_tokens > summary_safe_limit:
            logger.warning(
                "Summary input exceeds safe limit: summary_input_tokens=%s, "
                "safe_input_tokens=%s, summary_safe_limit=%s, session_id=%s",
                input_tokens, safe_input_tokens, summary_safe_limit, self.session_id or "",
            )
            return False, "summary_input_exceeds_safe_limit", input_tokens, summary_safe_limit
        if safe_preserved_tokens + summary_token_reserve > summary_safe_limit:
            return False, "preserved_budget_exceeds_safe_limit", input_tokens, summary_safe_limit
        return True, "", input_tokens, summary_safe_limit

    def _classify_context_watermark(
            self,
            current_tokens: int | None = None,
            model_name: str | None = None,
            max_tokens: int | None = None,
        ) -> ContextWatermarkResult | None:
        """Classify one token snapshot in HARD, HIGH, LOW, NORMAL priority."""
        llm_model = getattr(self.ai_agent, "llm_model", None) if self.ai_agent else None
        if model_name is None:
            model_name = getattr(llm_model, "model_name", "")
        if max_tokens is None:
            max_tokens = getattr(llm_model, "max_tokens", 0)
        if current_tokens is None:
            current_tokens = self._get_current_tokens(realtime=True)
        if current_tokens is None:
            return None

        limits = self._compute_context_limits(model_name, max_tokens)
        if limits is None:
            return None
        model_max_context, summary_safe_limit, send_limit = limits
        safe_tokens = self._estimate_safe_tokens(int(current_tokens))
        low_ratio, high_ratio = self._get_watermark_ratios()
        low_limit = low_ratio * summary_safe_limit
        high_limit = high_ratio * summary_safe_limit

        if send_limit <= 0 or summary_safe_limit <= 0 or safe_tokens >= send_limit:
            level = CONTEXT_WATERMARK_HARD
        elif safe_tokens >= high_limit:
            level = CONTEXT_WATERMARK_HIGH
        elif safe_tokens >= low_limit:
            level = CONTEXT_WATERMARK_LOW
        else:
            level = CONTEXT_WATERMARK_NORMAL

        return ContextWatermarkResult(
            level=level,
            current_tokens=int(current_tokens),
            safe_tokens=safe_tokens,
            model_max_context=model_max_context,
            max_tokens=max(0, int(max_tokens or 0)),
            summary_safe_limit=summary_safe_limit,
            send_limit=send_limit,
            low_limit=low_limit,
            high_limit=high_limit,
        )

    def _get_head_offset_to_keep_in_summary(
            self,
            head_offset_to_keep: int = None,
        ) -> int:
        """
        Get the head offset to keep in summary.

        Args:
            head_offset_to_keep (int, optional): If provided, use this value directly.
                If None, retrieve from environment variable.

        Returns:
            int: The head offset value to keep in summary. Always returns non-negative value.
        """
        if head_offset_to_keep is None:
            head_offset_to_keep = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_CONTEXT_MESSAGES_HEAD_OFFSET_TO_KEEP",
                default=0,
                formatter=int,
            ) or 0

        if head_offset_to_keep < 0:
            head_offset_to_keep = 0

        return head_offset_to_keep

    def _get_tail_offset_to_keep_in_summary(
            self,
            tail_offset_to_keep: int = None,
        ) -> int:
        """
        Get the tail offset to keep in summary.

        Args:
            tail_offset_to_keep (int, optional): If provided, use this value directly.
                If None, retrieve from environment variable.

        Returns:
            int: The tail offset value to keep in summary. Always returns non-negative value.
        """
        if tail_offset_to_keep is None:
            tail_offset_to_keep = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP",
                default=0,
                formatter=int,
            ) or 0

        if tail_offset_to_keep < 0:
            tail_offset_to_keep = 0

        return tail_offset_to_keep

    def _get_keep_last_user_message_in_summary(self) -> bool:
        """Return whether the last user message survives summarization.

        Reads ``TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE`` so feasibility
        checks, in-memory reconstruction, and persistent deletion cannot
        disagree about the rule. Defaults to enabled to preserve the historical
        behavior of always keeping the last user message.
        """
        return env_tool.EnvReaderInstance.check_bool(
            "TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE", True
        )

    def _get_quantity_threshold(
            self,
            env_key: str = "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD",
        ) -> int:
        """
        Get the quantity threshold for message summarization.

        The layer-specific env variable (env_key) takes precedence.
        If it is unset or empty, fall back to the legacy shared variable
        TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD for backward compatibility.
        If the final value is 0, null, or negative, summarization is disabled.

        Args:
            env_key (str): Primary environment variable name to read.
                Defaults to TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD.

        Returns:
            int: The quantity threshold value. Returns 0 if disabled.
        """
        # Read the layer-specific threshold first.
        env_quantity_threshold = env_tool.EnvReaderInstance.get(
            env_key,
            formatter=int,
        )

        # Fall back to the legacy shared threshold for backward compatibility.
        if not env_quantity_threshold or env_quantity_threshold < 0:
            env_quantity_threshold = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD",
                formatter=int,
            )

        # disabled
        if not env_quantity_threshold or env_quantity_threshold < 0:
            return 0

        number_list = [13, 17, 19, 23]
        quantity_threshold = max(random.choice(number_list), env_quantity_threshold)
        return quantity_threshold

    def _get_token_calculation_messages(self):
        """
        Get the messages used for real-time token calculation.

        IMPORTANT DESIGN NOTE:
        This method intentionally returns self.ai_agent.messages when an agent is
        present, even for User2Agent-layer callers. self.messages (User2Agent session)
        is loaded as the starting prefix of self.ai_agent.messages via
        ContextRuntimeAIAgent.add_runtime_messages(), so self.ai_agent.messages
        already contains self.messages and represents the complete runtime context
        seen by the LLM. Both User2Agent and Agent2LLM summarization/token checks
        therefore use the same full context source.

        Subclasses should NOT override this method to return a different layer
        unless the layer semantics genuinely change. If a layer needs a different
        message source, add a new layer-specific helper instead.

        Returns:
            list | None: The messages to count, or None if not available.
        """
        if self.ai_agent:
            if self.ai_agent.messages is None:
                return None
            return self.ai_agent.messages[:]
        if self.messages is None:
            return None
        return self.messages[:]

    def _get_current_tokens(self, messages=None, realtime=False) -> int | None:
        """
        Get the current token count.

        Explicitly provided messages are always counted so safety checks use
        the pending message set. Without explicit messages,
        TOPSAILAI_REALTIME_TOKEN_CALCULATION selects between the current
        layer message source and the cached TokenStat.current_tokens value.

        Args:
            messages (list | str, optional): Messages to count. If None, the
                layer-appropriate message source is used.

        Returns:
            int | None: The current token count, or None if not available.
        """
        if messages is not None:
            realtime = True
        if not realtime:
            realtime = env_tool.EnvReaderInstance.check_bool(
                "TOPSAILAI_REALTIME_TOKEN_CALCULATION", False
            )
        if realtime:
            if messages is None:
                messages = self._get_token_calculation_messages()
            if messages is None:
                return None
            try:
                return int(count_tokens(str(messages)))
            except Exception:
                return None

        try:
            if self.ai_agent and self.ai_agent.runtime.token_stat:
                return int(self.ai_agent.runtime.token_stat.current_tokens)
        except Exception:
            pass
        return None

    def _check_summarize_token_reduction(
            self,
            method_name: str,
            before_tokens: int | None,
            after_tokens: int | None,
        ) -> None:
        """
        Emit a critical log if summarization did not reduce token count.

        This helper is called immediately after a summarization method rebuilds
        the runtime message list. If the post-summarization token count is not
        strictly lower than the pre-summarization count, something went wrong
        (e.g. the summary was longer than the original context or token
        accounting is inconsistent) and operators should be alerted.

        Args:
            method_name (str): Name of the summarization method being checked.
            before_tokens (int | None): Token count before summarization.
            after_tokens (int | None): Token count after summarization.

        Returns:
            None
        """
        if before_tokens is None or after_tokens is None:
            return
        if after_tokens >= before_tokens:
            logger.critical(
                f"[{method_name}] token count did not decrease after summarization: "
                f"before_tokens={before_tokens}, after_tokens={after_tokens}, "
                f"session_id={self.session_id or ''}"
            )
        return

    ###############################################################
    # Summary
    ###############################################################

    def _get_summary_prompt(
            self,
            prompt: str = None,
            extra_prompt: str=None,
        ) -> str:
        # prompt
        prompt_content = ""
        if prompt is None:
            prompt = env_tool.EnvReaderInstance.get("TOPSAILAI_SUMMARY_PROMPT")
        _, prompt_content = file_tool.get_file_content_fuzzy(prompt)
        if not prompt_content:
            prompt_content = ""

        # extra prompt
        extra_prompt_content = ""
        if extra_prompt is None:
            extra_prompt = summary_tool.get_summary_prompt(self.ai_agent.agent_type)
            if not extra_prompt:
                if self.ai_agent.agent_type.lower().endswith("community"):
                    extra_prompt = story_tool.PROMPT_SUMMARY_MEMORY
                else:
                    extra_prompt = story_tool.PROMPT_SUMMARY_TASK
            extra_prompt_content = extra_prompt
        else:
            _, extra_prompt_content = file_tool.get_file_content_fuzzy(extra_prompt)
            if not extra_prompt_content:
                extra_prompt_content = ""

        return extra_prompt_content + prompt_content

    def _get_summary_processor(self) -> str:
        """Return the configured summary processor with a safe default."""
        processor = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_SUMMARY_PROCESSOR",
            default="llm_chat",
        )
        processor = str(processor or "llm_chat").strip().lower()
        if processor in ("llm_chat", "agent_llm_model"):
            return processor

        logger.warning(
            "invalid TOPSAILAI_CONTEXT_SUMMARY_PROCESSOR=%s; using llm_chat",
            processor,
        )
        return "llm_chat"

    def _build_summary_chat(
            self,
            message: str,
            system_prompt: str,
        ) -> LLMChat:
        """Build an isolated summary chat using the configured model processor."""
        if self._get_summary_processor() != "agent_llm_model":
            return self._build_independent_summary_chat(message, system_prompt)

        llm_model = getattr(self.ai_agent, "llm_model", None) if self.ai_agent else None
        if llm_model is None or not callable(getattr(llm_model, "chat", None)):
            logger.warning(
                "agent_llm_model summary processor unavailable; using llm_chat"
            )
            return self._build_independent_summary_chat(message, system_prompt)

        pending_responses = getattr(
            llm_model,
            "_pending_native_tool_call_responses",
            None,
        )
        if pending_responses:
            logger.warning(
                "agent_llm_model has pending native tool-call responses; using llm_chat"
            )
            return self._build_independent_summary_chat(message, system_prompt)

        prompt_ctl = PromptBase(system_prompt or "You are a helpful assistant.")
        prompt_ctl.new_session(message, need_print_message=False)
        return LLMChat(
            prompt_ctl,
            llm_model,
            owns_llm_model=False,
        )

    @staticmethod
    def _build_independent_summary_chat(
            message: str,
            system_prompt: str,
        ) -> LLMChat:
        """Build the existing independently owned summary chat."""
        return get_llm_chat(
            message=message,
            session_id="",
            system_prompt=system_prompt,
            need_stdout=env_tool.is_interactive_mode(),
            need_input_message=False,
            need_print_session=False,
            need_print_message=False,
        )

    def _chat_for_summary(self, llm_chat: LLMChat, *args, **kwargs):
        """Run one summary request and warn if its cached-token count decreases."""
        token_stat = getattr(llm_chat.llm_model, "tokenStat", None)
        cached_tokens_before = getattr(token_stat, "current_cached_tokens", None)
        # Mark the request explicitly. Every context-summary request funnels
        # through this method, so this is the one place that can state the
        # request's purpose. The summary-window guard counts only this marker;
        # it must never infer a summary from the request's return shape, which
        # unrelated callers such as multimodal recognition also use.
        kwargs["is_summary_request"] = True
        # A summary request offers the same retry choice as a mainline request
        # when the turn is interactive. Back to chat is forced off because the
        # pre-chat hook boundary swallows non-control exceptions, so a
        # back-to-chat answer would be lost instead of returning to the chat.
        turn_policy = getattr(self.ai_agent, "_llm_retry_policy", None)
        if (
                isinstance(turn_policy, LLMRetryInteractionPolicy)
                and "retry_interaction_policy" not in kwargs
            ):
            kwargs["retry_interaction_policy"] = _replace_dataclass(
                turn_policy, allow_back_to_chat=False,
            )
        answer = llm_chat.chat(*args, **kwargs)
        cached_tokens_after = getattr(token_stat, "current_cached_tokens", None)
        if (
                type(cached_tokens_before) is int
                and type(cached_tokens_after) is int
                and cached_tokens_before > cached_tokens_after
            ):
            print_tool.print_warning(
                "[summarize] cached tokens decreased after summarization: "
                f"cached_tokens_before={cached_tokens_before}, "
                f"cached_tokens_after={cached_tokens_after}"
            )
        return answer

    def _generate_summary_with_hooks(self, llm_chat, *args, **kwargs):
        """Bracket only the concrete generation request with caller-owned checkpoints."""
        hook__emit_summary_checkpoint("before_summary_generate")
        try:
            return self._chat_for_summary(llm_chat, *args, **kwargs)
        except HOOK__SUMMARY_CONTROL_EXCEPTIONS:
            raise
        except Exception as error:
            category = hook__classify_summary_generation_error(error)
            hook__emit_summary_checkpoint(
                "error_summary_generate",
                error_category=category, failed_stage="generation_request",
            )
            raise

    def _summarize_messages(
            self,
            messages,
            prompt: str = None,
            extra_prompt: str=None,
        ):
        """
        Summarize messages into a single text using LLM.

        The caller passes the current runtime messages, which is the expected
        input. In the default "runtime" summary mode the actual messages fed
        to the LLM are taken from the layer's full runtime message store
        (self.messages for User2Agent, self.ai_agent.messages for Agent2LLM),
        so the wrapper receives runtime messages while the summary itself is
        built from the full runtime context.

        Args:
            messages: The runtime messages passed by the caller. Can be a
                string or list/dict.
            prompt (str, optional): Custom prompt for summarization. If None, uses
                default from environment variable.

        Returns:
            tuple: A tuple containing (llm_chat, answer) where:
                - llm_chat: The LLM chat instance used for summarization
                - answer (str): The summarized text response from LLM

        Raises:
            AssertionError: If messages is null/empty.
        """
        # switch to summary-runtime mode
        if env_tool.EnvReaderInstance.get("TOPSAILAI_CONTEXT_SUMMARY_MODE") == "runtime":
            return self._summarize_runtime_messages(
                messages, prompt=prompt, extra_prompt=extra_prompt,
            )

        # message
        assert messages, "null of messages"
        message_title = """
---
Summarize Messages
---
"""
        one_msg = messages if isinstance(messages, str) else json_tool.json_dump(messages)

        llm_chat = self._build_summary_chat(
            message=message_title + one_msg,
            system_prompt=self._get_summary_prompt(prompt=prompt, extra_prompt=extra_prompt),
        )
        answer = self._generate_summary_with_hooks(llm_chat,
            need_print=env_tool.is_interactive_mode(),
            need_env_message=False,
        )

        return (llm_chat, answer)

    def _summarize_runtime_messages(
            self,
            messages,
            prompt: str = None,
            extra_prompt: str=None,
        ):
        """
        Runtime-mode summarization.

        The LLM summary is built from the layer's full runtime message store
        (self.messages for User2Agent, self.ai_agent.messages for Agent2LLM).
        The `messages` argument is retained for API compatibility and is used
        only as a fallback when the layer-specific runtime store is unavailable.

        Args:
            messages: Fallback messages passed by the caller.
            prompt (str, optional): Custom prompt for summarization.
            extra_prompt (str, optional): Extra prompt appended to the summary
                instructions.

        Returns:
            tuple: (llm_chat, answer) from the summarization chat.
        """
        runtime_messages = self._get_token_calculation_messages()
        runtime_message_count = len(runtime_messages) if runtime_messages else 0
        caller_message_count = len(messages) if messages else 0
        all_messages = runtime_messages
        if not all_messages:
            print_tool.print_error("[summarize_runtime_messages] no found runtime-messages, fallback to passed-messages")
            logger.warning(
                "[_summarize_runtime_messages] runtime messages not used: "
                "fallback_reason=runtime_messages_unavailable, "
                "selected_source=caller_messages, runtime_message_count=%s, "
                "caller_message_count=%s, session_id=%s, runtime_class=%s, "
                "runtime_method=_summarize_runtime_messages",
                runtime_message_count,
                caller_message_count,
                self.session_id or "",
                type(self).__name__,
            )
            all_messages = messages
        # Defensive fallback: if the runtime-derived message list is unexpectedly
        # shorter than the caller-supplied messages, prefer the passed-in messages.
        # This protects against cases where the runtime store has been partially
        # pruned or desynchronized, ensuring we do not summarize an incomplete or
        # stale context. The passed-in messages are the authoritative view from
        # the layer that triggered summarization.
        if all_messages and messages and len(all_messages) < len(messages):
            print_tool.print_info("[summarize_runtime_messages] use passed-messages due to larger length")
            logger.warning(
                "[_summarize_runtime_messages] runtime messages not used: "
                "fallback_reason=runtime_messages_shorter_than_caller, "
                "selected_source=caller_messages, runtime_message_count=%s, "
                "caller_message_count=%s, session_id=%s, runtime_class=%s, "
                "runtime_method=_summarize_runtime_messages",
                runtime_message_count,
                caller_message_count,
                self.session_id or "",
                type(self).__name__,
            )
            all_messages = messages
        assert all_messages, "null of messages"

        # Deep Copy for Safe
        all_messages = copy.deepcopy(all_messages)
        print_tool.print_info(f"[summarize_runtime_messages] All of messages: length=[{len(all_messages)}]")

        llm_chat = self._build_summary_chat(
            message="> SUMMARIZE MESSAGES",
            system_prompt="",
        )
        llm_chat.prompt_ctl.messages = all_messages[:]

        # The tool schema and tool_choice="auto" are deliberately kept identical to a
        # normal agent request so the request prefix stays the same and the provider's
        # prompt cache can be reused. Dropping them would change the prefix and lose
        # that cache reuse, so they must not be removed even though a summary request
        # never needs tools.
        # The TIPS prompt below is the actual behavioral constraint: it forbids tool
        # invocation, so the model must not call any of the offered tools.
        tools = None
        if self.ai_agent and env_tool.is_use_tool_calls():
            tools_for_chat = get_tools_for_chat(self.ai_agent.available_tools)
            tools = list(tools_for_chat.values()) or None

        TIPS = "\n> DONOT INVOKE ANY TOOLS, DIRECTLY OUTPUT FINAL_ANSWER!"
        answer = self._generate_summary_with_hooks(llm_chat,
            self._get_summary_prompt(prompt=prompt, extra_prompt=extra_prompt) + TIPS,
            need_print=env_tool.is_interactive_mode(),
            need_env_message=False,
            tools=tools,
            tool_choice="auto",
        )

        return (llm_chat, answer)
