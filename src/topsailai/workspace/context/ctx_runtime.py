"""
Context Runtime Module.

This module provides runtime context management for user sessions and AI agent interactions.
It handles message storage, retrieval, deletion, and summarization for conversation contexts.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-03-21

Purpose:
    UserSession -> ctx_runtime_data.messages -> user chats to agent
    AgentSession -> ctx_runtime_aiagent.messages -> agent chats to LLM
"""

from topsailai.logger import logger
from topsailai.hooks.points.context.summary_adapter import (
    SUMMARY_CONTROL_EXCEPTIONS as HOOK__SUMMARY_CONTROL_EXCEPTIONS,
    emit_summary_checkpoint as hook__emit_summary_checkpoint,
    summary_operation as hook__summary_operation,
)
from topsailai.ai_base.constants import (
    ROLE_USER,
    ROLE_ASSISTANT,
    ROLE_SYSTEM,
)

from topsailai.context import ctx_manager
from topsailai.utils import (
    json_tool,
    env_tool,
    message_tool,
)
from topsailai.utils.print_tool import (
    print_info,
    print_critical,
    print_warning,
)
from topsailai.tools import (
    story_tool,
    story_memory_tool,
)
from topsailai.workspace.input_tool import (
    SPLIT_LINE,
    input_one_line,
    input_yes,
)
from topsailai.workspace.context.agent2llm import (
    ContextRuntimeAgent2LLM,
)


class ContextRuntimeData(ContextRuntimeAgent2LLM):
    """
    Context manager for runtime data storage and manipulation.

    This class manages conversation messages between users and agents,
    providing methods to add, delete, and summarize messages. It maintains
    two message stores:
        - self.messages: messages from user chats to agent
        - self.ai_agent.messages: messages from agent chats to LLM

    Attributes:
        session_id: The current session identifier
        messages: List of message dictionaries with 'role' and 'content' keys
    """

    @property
    def session_data(self):
        """
        Get the session record for the current session_id.

        Returns:
            SessionData | None: The session data object returned by the session
            manager, or None if no session_id is set or the session is not found.
        """
        if not self.session_id:
            return None
        try:
            return ctx_manager.get_session_manager().get_session(self.session_id)
        except Exception as e:
            logger.debug(f"session_data: failed to read session data: {e}")
            return None

    ###############################################################
    # User chats to Agent
    ###############################################################

    def add_session_message(self, role: str, message: str):
        """
        Add a message to the current session.

        Appends a new message to the session's message list and persists
        it to the context manager if a session_id is available.

        Args:
            role (str): The role of the message sender (e.g., 'user', 'assistant', 'system')
            message (str): The content of the message

        Returns:
            None

        Example:
            >>> runtime.add_session_message("user", "Hello, how are you?")
        """
        msg_dict = {"role": role or ROLE_ASSISTANT, "content": message}

        self.add_session_message_dict(msg_dict)

        return

    def add_session_message_dict(self, message:dict):
        assert isinstance(message, dict)
        self.append_message(message)
        if self.session_id:
            ctx_manager.add_session_message(
                self.session_id, message
            )
        return

    def del_session_message_by_ids(self, *msg_ids: list[str]):
        """
        Delete a single message from the session by message ID.

        Args:
            msg_ids (list_str)
        """
        session_id = self.session_id
        if session_id:
            ctx_manager.del_session_messages(session_id, msg_ids)
        return

    def del_session_message(self, index: int):
        """
        Delete a single message from the session by index.

        Removes a message at the specified index from both the local
        message list and the context manager (if session_id exists).

        Args:
            index (int): Sequence number of the message to delete, starting from 0

        Raises:
            AssertionError: If index is out of valid range

        Returns:
            None
        """
        session_id = self.session_id

        index = int(index)
        assert index >= 0 and index < len(self.messages), "nothing can be deleted"

        if session_id:
            raw_msgs = ctx_manager.get_messages_by_session(session_id, for_raw=True)
            index_msg = raw_msgs[index]
            index_msg_id = index_msg.msg_id
            ctx_manager.del_session_messages(session_id, [index_msg_id])

        self.delete_message(index)

        return

    # user chats to agent
    def del_session_messages(self, indexes: list[int]) -> list[int]:
        """
        Delete multiple messages from the session by their indexes.

        Removes messages at the specified indexes from the session,
        filtering out system messages. Only deletes non-system messages
        that are in the provided indexes list.

        Args:
            indexes (list[int]): List of sequence numbers of messages to delete,
                                starting from 0

        Returns:
            list[int]: List of indexes that were successfully deleted

        Example:
            >>> deleted = runtime.del_session_messages([0, 2, 5])
            >>> print(deleted)  # [0, 2, 5]
        """
        if not indexes:
            return []

        deleted_list = []

        new_messages = []
        for i, msg in enumerate(self.messages):
            new_messages.append(msg)
            msg_dict = json_tool.json_load(msg)
            if msg_dict["role"] == ROLE_SYSTEM:
                continue
            if i not in indexes:
                continue
            deleted_list.append(i)
            new_messages.pop()

        if not deleted_list:
            return []

        self.set_messages(new_messages)

        if self.session_id:
            raw_msgs = ctx_manager.get_messages_by_session(self.session_id, for_raw=True)
            msg_ids = []
            raw_msgs_len = len(raw_msgs)
            for i in deleted_list:
                if i >= raw_msgs_len:
                    continue
                msg_ids.append(raw_msgs[i].msg_id)
            if msg_ids:
                ctx_manager.del_session_messages(self.session_id, msg_ids)

        return deleted_list

    def _build_user2agent_summary_partitions(
            self,
            messages: list,
            head_offset_to_keep: int,
            tail_offset_to_keep: int,
        ) -> tuple[list, list]:
        """Build deduplicated preserved and compressible User2Agent messages.

        The shared intrinsic-head policy is used here and during reconstruction
        so feasibility checks budget exactly the messages that will survive.
        Indexes are retained because this layer later maps the same prefix back
        to persistent raw-message identifiers.
        """
        preserved_messages = []
        preserved_indexes = set()

        head_portion = self._get_summary_head_messages(messages)
        preserved_indexes.update(range(min(len(head_portion), len(messages))))
        preserved_indexes.update(range(min(head_offset_to_keep, len(messages))))
        if tail_offset_to_keep > 0:
            # Expand the count-based tail window backwards so it never starts
            # on a tool observation whose owning assistant message would be
            # summarized away. Bounded by the head region.
            tail_floor = max(len(head_portion), head_offset_to_keep)
            tail_start = message_tool.expand_tail_start_for_tool_pairing(
                messages,
                len(messages) - tail_offset_to_keep,
                min_start=tail_floor,
            )
            preserved_indexes.update(range(max(tail_start, 0), len(messages)))

        if self._get_keep_last_user_message_in_summary():
            for index in range(len(messages) - 1, -1, -1):
                msg_dict = json_tool.json_load(messages[index])
                if msg_dict["role"] == ROLE_USER:
                    preserved_indexes.add(index)
                    break

        for index, message in enumerate(messages):
            if index not in preserved_indexes:
                continue
            if not self._message_in_list(message, preserved_messages):
                preserved_messages.append(message)

        compressible_messages = [
            message for message in messages
            if not self._message_in_list(message, preserved_messages)
        ]
        return preserved_messages, compressible_messages

    @staticmethod
    def _get_user2agent_summary_token_reserve() -> int:
        """Return the configured token budget reserved for a future summary."""
        default_reserve = 4096
        reserve = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_USER2AGENT_SUMMARY_TOKEN_RESERVE",
            default=default_reserve,
            formatter=int,
        )
        if reserve is None or reserve < 0:
            return default_reserve
        return reserve

    def _can_summarize_user2agent_messages(
            self,
            messages: list,
            head_offset_to_keep: int,
            tail_offset_to_keep: int,
            force: bool = False,
        ) -> tuple[bool, int | None]:
        """Check hard feasibility and, unless forced, ordinary summary value."""
        current_tokens = self._get_current_tokens(messages)
        token_threshold = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD",
            default=0,
            formatter=int,
        ) or 0
        preserved_messages, compressible_messages = (
            self._build_user2agent_summary_partitions(
                messages,
                head_offset_to_keep,
                tail_offset_to_keep,
            )
        )
        preserved_tokens = self._get_current_tokens(preserved_messages) or 0
        summary_token_reserve = self._get_user2agent_summary_token_reserve()
        estimated_after_tokens = preserved_tokens + summary_token_reserve
        summary_messages = self._resolve_summary_input_messages(messages)
        dynamic_allowed, dynamic_reason, summary_input_tokens, summary_safe_limit = (
            self._check_dynamic_summary_feasibility(
                summary_messages,
                preserved_tokens,
                summary_token_reserve,
            )
        )

        reason = ""
        if not compressible_messages:
            reason = "no_compressible_messages"
        elif not dynamic_allowed:
            reason = dynamic_reason
        elif not force:
            if token_threshold > 0 and estimated_after_tokens > token_threshold:
                reason = "preserved_budget_exceeds_threshold"
            elif current_tokens is not None and estimated_after_tokens >= current_tokens:
                reason = "estimated_summary_not_smaller"

        if not reason:
            return True, current_tokens

        print_warning(
            "[summarize_messages_for_processed] skip User2Agent summarization: "
            f"reason={reason}, force={force}, current_tokens={current_tokens}, "
            f"preserved_tokens={preserved_tokens}, "
            f"summary_token_reserve={summary_token_reserve}, "
            f"estimated_after_tokens={estimated_after_tokens}, "
            f"summary_input_tokens={summary_input_tokens}, "
            f"summary_safe_limit={summary_safe_limit}, "
            f"token_threshold={token_threshold}, session_id={self.session_id or ''}"
        )
        return False, current_tokens


    @hook__summary_operation("user2agent")
    def summarize_messages_for_processed(
            self,
            messages: list = None,
            head_offset_to_keep: int = None,
            need_interactive: bool = False,
            force: bool = False,
        ) -> str | None:
        """
        Summarize the processed conversation messages into a single text.

        Final message structure after summarization (no duplicates):
            head_portion + head_offset + tail_offset + [summary_answer] + [last_user_message]

        In plain terms: preserve the original head and tail messages first,
        then add the summary answer, then the last user message. Duplicates
        are skipped. ``head_portion`` and ``head_offset`` are often spoken of
        together as "head"; the same applies to ``tail_portion`` and
        ``tail_offset`` as "tail".

        - head_portion: the intrinsic prefix selected by the shared summary-head
          policy. It includes the first task in compatibility mode; when task
          retention is disabled, it includes only an optional system prefix and
          the contiguous opening user-observation block. It is held in the
          local variable `keeping_messages` (formerly `task_messages`).
        - head_offset: the first `head_offset_to_keep` messages kept verbatim.
        - tail_offset: the last `tail_offset_to_keep` messages kept verbatim.
        - summary_answer: exactly one assistant message produced by the LLM.
        - last_user_message: exactly one final user message kept at the tail
          when ``TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE`` is enabled
          (default); disabled drops it.

        Args:
            messages (list, optional): List of messages to summarize.
                                      Defaults to self.messages if None.
            head_offset_to_keep (int, optional): Number of recent messages
                                                 to keep unsummarized.
                                                 If None, uses default threshold.
            need_interactive (bool): If True, prompts user to confirm
                                     the summarized answer. Defaults to False.
            force (bool): Bypass ordinary profitability checks while retaining
                          hard summarization constraints. Defaults to False.

        Returns:
            str | None: The summarized text if successful, None otherwise.
                        Returns None if there are no messages to summarize
                        or if summarization fails.

        Example:
            >>> summary = runtime.summarize_messages_for_processed(
            ...     head_offset_to_keep=5,
            ...     need_interactive=True
            ... )
        """
        # ======================================================================
        # WARNING: MESSAGE COMPARISON IS A TRAP. READ BEFORE COMPARING ANYTHING.
        # ======================================================================
        # The messages handled here come from two different shapes and they are
        # NOT equal even when they describe the same logical message:
        #
        #   persisted shape (from the database)
        #       {"role": ..., "content": ..., "create_time": "2026-11-16 15:35:01.123"}
        #   runtime shape (self.messages / ai_agent.messages)
        #       {"role": ..., "content": ...}
        #
        # The persistence layer injects "create_time" into every non-system
        # message before writing it (context/chat_history_manager/__base.py,
        # add_session_message). The runtime never creates that key. So a message
        # loaded from storage at turn start carries it, while a message created
        # during the current turn does not.
        #
        # Consequence: raw equality (==, or a key built from the whole dict)
        # fails for exactly the newest message. That is the message a summarizer
        # most needs to identify, so the failure looks like "the persisted
        # context changed" rather than "the shapes differ".
        #
        # This is not hypothetical. The removed summary-recovery mechanism
        # compared raw dicts here, always mismatched on the newest message, and
        # raised "Summary recovery persisted context changed; originals
        # retained" on every turn. It never once succeeded in production while
        # its unit tests passed, because those tests built the persisted shape
        # from the in-memory dict and therefore modelled both sides as equal.
        #
        # REQUIRED: compare semantic projections, never raw dicts. Use
        # utils.history_replay_message.history_replay_semantic_projection on
        # both sides. See utils/message_shape.py for the full shape reference.
        # ======================================================================
        raw_messages_from_session = []

        if not messages:
            # check again
            if self.session_id:
                self.reset_messages()
                if not force and not self.is_need_summarize_for_processed():
                    print_info(f"!!! [User2Agent] [Summarization] No need summarize, current msg_len=[{len(self.messages)}]")
                    return None

            # just the processed Q&A messages for current runtime
            messages = self.messages

        if not messages:
            return None

        # Resolve the intrinsic head through the shared policy before invoking
        # the LLM. Using the same policy for feasibility, in-memory rebuilding,
        # and persistent deletion prevents one path from retaining messages that
        # another path counted as compressible.
        original_messages = list(messages)
        keeping_messages = self._get_summary_head_messages(messages)
        print_info(f"!!! [User2Agent] [Summarization] intrinsic_head_messages_to_keep(session_messages)={len(keeping_messages)}")

        head_offset_to_keep = self._get_head_offset_to_keep_in_summary(head_offset_to_keep)
        if head_offset_to_keep and len(messages) <= head_offset_to_keep:
            head_offset_to_keep = 1
        tail_offset_to_keep = self._get_tail_offset_to_keep_in_summary()
        can_summarize, _token_count_before = self._can_summarize_user2agent_messages(
            messages,
            head_offset_to_keep,
            tail_offset_to_keep,
            force=force,
        )
        if not can_summarize:
            return None

        print_info(f"!!! [User2Agent] [Summarization] Summarizing context messages for processed: msg_len=[{len(messages)}]")
        logger.info("[summarize_processed] before: messages=%s, tokens=%s", len(messages), _token_count_before)

        # The summarizer is called with the current runtime messages. In
        # runtime mode the LLM actually consumes self.messages, but the
        # wrapper-level contract is to pass the runtime messages.
        llm_chat, answer = self._summarize_messages(messages, extra_prompt=story_tool.PROMPT_SUMMARY_MEMORY)
        if not answer:
            print_critical("!!! [User2Agent] [Summarization] NO ANSWER")
            return None

        if need_interactive:
            try:
                print(SPLIT_LINE)
                if not input_yes(">>> Is this answer acceptable? [yes/no] "):
                    return answer
            except HOOK__SUMMARY_CONTROL_EXCEPTIONS:
                raise
            except Exception:
                return answer

        # persistent memory with story
        # if story_memory_tool.WORKSPACE:
        #     story_file = story_memory_tool.write_memory(
        #         title=answer.split('\n', 1)[0],
        #         content=answer,
        #     )
        #     logger.info("new memory with story: [%s]", story_file)

        keep_last_user_message = self._get_keep_last_user_message_in_summary()
        print_info(f"!!! [User2Agent] [Summarization] head_offset_to_keep={head_offset_to_keep}, tail_offset_to_keep={tail_offset_to_keep}, last_user_message_to_keep={int(keep_last_user_message)}")

        failed_stage = "memory_update"
        error_category = "state_update"
        partial_apply_possible = False
        try:
            if self.session_id:
                failed_stage = "session_write"
                error_category = "persistence"
                raw_messages_from_session = ctx_manager.get_messages_by_session(self.session_id, for_raw=True)

                # add answer to session
                summary_answer = llm_chat.prompt_ctl.messages[-1]
                partial_apply_possible = True
                # The observation release below deletes persisted rows, so the
                # replacement summary must be durable first. A failed write is
                # therefore recorded and used to suppress that deletion instead
                # of being ignored, otherwise the observation would be removed
                # with nothing persisted to stand in for it.
                summary_persisted = ctx_manager.add_session_message(
                    self.session_id, summary_answer,
                )
                if not summary_persisted:
                    logger.warning(
                        "summary not persisted, opening observation release suppressed: session_id=%s",
                        self.session_id,
                    )

                failed_stage = "history_delete"
                # Reuse the in-memory intrinsic-head policy instead of duplicating
                # task/observation rules in the persistence branch. The helper
                # always returns a prefix, so its length maps directly to the same
                # ordered raw records and preserves their storage identifiers.
                raw_message_values = [raw_msg.message for raw_msg in raw_messages_from_session]
                raw_head_messages = self._get_summary_head_messages(raw_message_values)
                raw_msg_ids_to_keep = [
                    raw_msg.msg_id
                    for raw_msg in raw_messages_from_session[:len(raw_head_messages)]
                ]
                print_info(f"!!! [User2Agent] [Summarization] intrinsic_head_messages_to_keep(session_raw_messages)={len(raw_msg_ids_to_keep)}")

                # keep last user message
                last_user_raw_msg = None
                if keep_last_user_message:
                    for raw_msg in reversed(raw_messages_from_session):
                        msg_dict = json_tool.json_load(raw_msg.message)
                        if msg_dict["role"] == ROLE_USER:
                            last_user_raw_msg = raw_msg
                            break

                # delete history messages. The preserved tail window is expanded
                # backwards so a tool observation is never deleted together with
                # nothing else while its owning assistant message survives (and the
                # other way round), which would produce an orphan tool message.
                raw_tail_start = len(raw_messages_from_session)
                if tail_offset_to_keep > 0:
                    raw_tail_floor = max(len(raw_head_messages), head_offset_to_keep)
                    raw_tail_start = message_tool.expand_tail_start_for_tool_pairing(
                        raw_message_values,
                        len(raw_messages_from_session) - tail_offset_to_keep,
                        min_start=raw_tail_floor,
                    )
                if raw_messages_from_session:
                    for raw_msg in raw_messages_from_session[head_offset_to_keep:max(raw_tail_start, head_offset_to_keep)]:
                        if last_user_raw_msg and raw_msg.msg_id == last_user_raw_msg.msg_id:
                            continue
                        if raw_msg_ids_to_keep and raw_msg.msg_id in raw_msg_ids_to_keep:
                            continue
                        ctx_manager.del_session_messages(self.session_id, [raw_msg.msg_id])
                else:
                    logger.critical("BUG: how did it happend? null of messages from session: [%s]", self.session_id)
                # Post-step: the summary already consumed the opening observation.
                # The persisted rows must be removed before the reload below,
                # otherwise the reload resurrects the observation and the release
                # silently has no effect in production. The release is skipped
                # entirely when the summary write failed, because removing the
                # observation without a durable replacement would lose content.
                if summary_persisted:
                    self.release_opening_observation_after_summary(
                        raw_message_values,
                        token_threshold=env_tool.EnvReaderInstance.get(
                            "TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD",
                            default=0,
                            formatter=int,
                        ) or 0,
                        session_id=self.session_id,
                    )

                # reset messages
                failed_stage = "session_reload"
                error_category = "state_update"
                self.reset_messages()
            else:
                failed_stage = "memory_update"
                # keep last user message
                last_user_msg = (
                    self.last_user_message if keep_last_user_message else None
                )
                # new messages: start with head_offset, then add tail_offset,
                # then add summary answer. The final structure is completed by
                # merging keeping_messages (head_portion) back in below and then
                # appending last_user_message.
                new_messages = messages[:head_offset_to_keep]
                # add tail_offset messages. The window is expanded backwards so it
                # never starts on a tool observation whose owning assistant message
                # would be summarized away. Bounded by the head region.
                tail_messages = []
                if tail_offset_to_keep > 0:
                    tail_floor = max(len(keeping_messages), head_offset_to_keep)
                    tail_start = message_tool.expand_tail_start_for_tool_pairing(
                        messages,
                        len(messages) - tail_offset_to_keep,
                        min_start=tail_floor,
                    )
                    tail_messages = messages[tail_start:]
                for msg in tail_messages:
                    if not self._message_in_list(msg, new_messages):
                        new_messages.append(msg)

                # add answer(summary) to messages
                summary_answer = llm_chat.prompt_ctl.messages[-1]
                new_messages.append(summary_answer)

                # Re-insert the head_portion in chronological order so the final
                # list follows head_portion + tail_portion + [summary_answer] + [last_user_message].
                if keeping_messages:
                    new_messages = self._merge_task_messages(original_messages, new_messages, keeping_messages)

                if last_user_msg:
                    if not self._message_in_list(last_user_msg, new_messages):
                        new_messages.append(last_user_msg)

                self._log_summarize_message_identity_changes(
                    "summarize_messages_for_processed",
                    original_messages,
                    new_messages,
                    summary_answer,
                )
                partial_apply_possible = True
                # The in-memory session is self.messages, so the summary must be
                # applied to it before the observation is removed. Releasing the
                # local list first would delete the observation while the session
                # still held the pre-summary content, which is the same
                # delete-before-replace inversion the persisted branch forbids.
                self.set_messages(new_messages)
                # Post-step: the summary already consumed the opening observation,
                # so removing it now cannot lose content. A skipped summarization
                # never reaches this point, which is intentional because there is
                # no summary to compensate for the removed content.
                self.release_opening_observation_after_summary(
                    self.messages,
                    token_threshold=env_tool.EnvReaderInstance.get(
                        "TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD",
                        default=0,
                        formatter=int,
                    ) or 0,
                )

            # Log message count and token usage after summarization
            _token_count_after = self._get_current_tokens(self.messages)
            logger.info("[summarize_processed] after: messages=%s, tokens=%s", len(self.messages), _token_count_after)
            self._check_summarize_token_reduction(
                "summarize_messages_for_processed",
                _token_count_before,
                _token_count_after,
            )
        except HOOK__SUMMARY_CONTROL_EXCEPTIONS:
            raise
        except Exception:
            hook__emit_summary_checkpoint(
                "error_summary_apply",
                error_category=error_category, failed_stage=failed_stage,
                partial_apply_possible=partial_apply_possible,
            )
            raise
        self._record_summary_applied()
        hook__emit_summary_checkpoint("after_summary_apply")
        return answer


    def is_need_summarize_for_processed(self) -> bool:
        """
        Check if the processed messages need to be summarized.

        Determines whether the current message quantity has exceeded
        the threshold that triggers message summarization, or whether
        the current User2Agent token usage exceeds the configured token
        threshold. This helps manage memory and context window limitations.

        Returns:
            bool: True if summarization is needed based on quantity or token
                  threshold, False otherwise.

        Example:
            >>> if runtime.is_need_summarize_for_processed():
            ...     runtime.summarize_messages_for_processed()
        """
        quantity_threshold = self._get_quantity_threshold(
            "TOPSAILAI_USER2AGENT_MESSAGES_QUANTITY_THRESHOLD"
        )
        if quantity_threshold:
            if len(self.messages) >= quantity_threshold:
                print_info(
                    f"!!! [User2Agent] [Summarization] quantity_threshold exceeded: "
                    f"threshold=[{quantity_threshold}], current_messages=[{len(self.messages)}]"
                )
                return True

        token_threshold = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD",
            default=0,
            formatter=int,
        ) or 0

        if token_threshold > 0:
            current_tokens = self._get_current_tokens(self.messages) or 0
            if current_tokens > token_threshold:
                print_info(f"!!! [User2Agent] [Summarization] token usage exceeded threshold: current_tokens=[{current_tokens}], threshold=[{token_threshold}]")
                return True

        return False
