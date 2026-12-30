"""
Context runtime agent to LLM conversion module.

This module provides functionality for converting agent messages to LLM format
and managing message summarization for processing.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-03-23
Purpose: Handle agent-to-LLM message conversion and context summarization.
"""

import math
import random

from topsailai.logger import logger
from topsailai.hooks.points.context.summary_adapter import (
    SUMMARY_CONTROL_EXCEPTIONS as HOOK__SUMMARY_CONTROL_EXCEPTIONS,
    emit_summary_checkpoint as hook__emit_summary_checkpoint,
    summary_operation as hook__summary_operation,
)
from topsailai.ai_base.constants import (
    ROLE_SYSTEM,
    ROLE_TOOL,
)
from topsailai.utils.print_tool import (
    print_info,
    print_error,
    print_critical,
    print_warning,
)
from topsailai.utils import (
    json_tool,
    env_tool,
    message_tool,
)
from topsailai.workspace.context.base import (
    ContextRuntimeBase,
)


class ContextRuntimeAgent2LLM(ContextRuntimeBase):
    """
    Agent chats to LLM.

    This class provides functionality for managing agent conversations with LLM,
    including message deletion, summarization, and processing threshold detection.
    """

    def del_agent_messages(self, indexes: list[int], to_del_last=False) -> list[int]:
        """
        Delete specific messages from the agent's message list.

        Requested indexes are expanded to complete tool-call groups first, so
        pruning can never leave an orphaned tool observation or a dangling
        ``tool_calls`` message behind.

        Args:
            indexes (list[int]): Sequence numbers of messages to delete, starting from 0.

        Returns:
            list[int]: List of successfully deleted message indexes.
        """
        if not indexes:
            return []

        first_position = self.ai_agent.get_work_memory_first_position()
        if first_position is None:
            return []

        # Indexes are relative to the non-system region, so pairing must be
        # resolved against the same slice the loop below iterates over.
        work_messages = self.ai_agent.messages[first_position:]
        delete_indexes = set(message_tool.expand_indexes_for_tool_pairing(
            work_messages, indexes, logger,
        ))

        new_messages = []
        deleted_list = []
        last_index = None
        for i, msg in enumerate(work_messages):
            last_index = i
            new_messages.append(msg)
            msg_dict = json_tool.json_load(msg)
            if msg_dict["role"] == ROLE_SYSTEM:
                continue
            if i not in delete_indexes:
                continue
            deleted_list.append(i)
            new_messages.pop()

        if to_del_last:
            if last_index is not None and last_index not in delete_indexes:
                new_messages.pop()

        if not deleted_list:
            return []
        self.ai_agent.messages = self.ai_agent.messages[:first_position] + new_messages
        return deleted_list

    def _get_summary_recovery_drop_pairs(self) -> int:
        """Return how many largest tool-result pairs to drop before a summary.

        This is the Fix 4 recovery knob: when the context is still above the
        model send limit after a forced summary, the largest tool-result
        pairs are dropped so the next summary can run. The count defaults to
        one pair and is bounded by ``TOPSAILAI_CONTEXT_SUMMARY_RECOVERY_MAX_PAIRS``
        (default 10); a configured value above the bound is clamped to it and
        an invalid value falls back to the default.
        """
        default_pairs = 1
        max_pairs = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_SUMMARY_RECOVERY_MAX_PAIRS",
            default=10,
            formatter=int,
        )
        if not isinstance(max_pairs, int) or max_pairs < 1:
            max_pairs = 10
        pairs = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_SUMMARY_RECOVERY_DROP_PAIRS",
            default=default_pairs,
            formatter=int,
        )
        if not isinstance(pairs, int) or pairs < 1:
            pairs = default_pairs
        return min(pairs, max_pairs)

    def _recover_by_dropping_largest_tool_results(self) -> list[int]:
        """Drop the largest tool-result pairs to unblock a stuck summary.

        When the Agent2LLM context is still above the model send limit after a
        forced summary, the summary LLM itself can no longer be invoked
        (``summary_input_exceeds_safe_limit``), so the session would otherwise
        terminate. This is the recovery path: it removes the largest
        ``role="tool"`` result pairs from the work messages so the next summary
        has room to run. Tool results are process data rather than user
        conversation, so dropping the largest ones preserves the session's
        main thread while reclaiming the most tokens.

        Each dropped tool message is expanded to its complete tool-call group
        (owning assistant message plus all sibling replies) via
        ``message_tool.expand_indexes_for_tool_pairing``, so pruning never
        leaves an orphaned tool observation or a dangling ``tool_calls``.

        Returns:
            list[int]: Indexes (relative to the work-message region) that were
            deleted, or an empty list when nothing could be dropped.
        """
        if not self.ai_agent:
            return []
        first_position = self.ai_agent.get_work_memory_first_position()
        if first_position is None:
            return []
        work_messages = self.ai_agent.messages[first_position:]
        if not work_messages:
            return []

        # Measure each tool message by character length (a cheap, monotonic
        # proxy for token size) and process the largest first.
        tool_sizes = []
        for index, msg in enumerate(work_messages):
            view = message_tool._message_view(msg)
            if not view or view.get("role") != ROLE_TOOL:
                continue
            tool_sizes.append((len(str(msg)), index))
        if not tool_sizes:
            return []
        tool_sizes.sort(key=lambda item: item[0], reverse=True)

        drop_pairs = self._get_summary_recovery_drop_pairs()
        selected_indexes = set()
        dropped_pairs = 0
        for _size, index in tool_sizes:
            if dropped_pairs >= drop_pairs:
                break
            group = message_tool.expand_indexes_for_tool_pairing(
                work_messages, [index], logger,
            )
            # A group already covered by a previous selection is not a new pair.
            if group and not (set(group) & selected_indexes):
                selected_indexes.update(group)
                dropped_pairs += 1

        if not selected_indexes:
            return []

        deleted = self.del_agent_messages(sorted(selected_indexes))
        logger.warning(
            "[Fix4] dropped %s largest tool-result pair(s) to unblock summary: "
            "deleted_indexes=%s, session_id=%s",
            dropped_pairs, deleted, self.session_id or "",
        )
        try:
            from topsailai.events import record_event

            record_event(
                "context.summary.recovery_dropped_tool_results",
                {
                    "dropped_pairs": dropped_pairs,
                    "deleted_indexes": deleted,
                    "session_id": self.session_id or "",
                },
                session_id=self.session_id or None,
            )
        except Exception:
            logger.exception(
                "failed to record context.summary.recovery_dropped_tool_results event"
            )
        return deleted


    @staticmethod
    def _get_agent2llm_summary_token_reserve() -> int:
        """Return the token budget reserved for a future Agent2LLM summary."""
        default_reserve = 4096
        reserve = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_AGENT2LLM_SUMMARY_TOKEN_RESERVE",
            default=default_reserve,
            formatter=int,
        )
        if not isinstance(reserve, int) or reserve < 0:
            return default_reserve
        return reserve

    def _build_agent2llm_summary_partitions(
            self,
            messages: list,
            head_offset_to_keep: int,
            tail_offset_to_keep: int,
            need_session_messages: bool,
        ) -> tuple[list, list]:
        """Build deduplicated preserved and compressible Agent2LLM messages.

        The intrinsic head is resolved by the same helper used during final
        reconstruction. This keeps the feasibility estimate aligned with the
        messages that will actually survive summarization.
        """
        preserved_messages = []
        head_portion = self._get_summary_head_messages(messages)
        message_groups = [
            head_portion,
            messages[:head_offset_to_keep],
        ]
        if need_session_messages:
            # Session retention is independent of intrinsic task retention, so
            # it may intentionally preserve a task even when the switch is off.
            message_groups.append(self.messages)
        if tail_offset_to_keep > 0:
            # The tail window is selected by message count, so it can start on
            # a tool observation whose owning assistant message falls into the
            # summarized middle. Providers reject such an orphan, so expand the
            # window backwards to the owner, bounded by the head region.
            tail_floor = max(len(head_portion), head_offset_to_keep)
            tail_start = message_tool.expand_tail_start_for_tool_pairing(
                messages,
                len(messages) - tail_offset_to_keep,
                min_start=tail_floor,
            )
            message_groups.append(messages[tail_start:])

        if self._get_keep_last_user_message_in_summary():
            last_user_msg = self.last_user_message
            if last_user_msg:
                message_groups.append([last_user_msg])

        for message_group in message_groups:
            for message in message_group:
                if not self._message_in_list(message, preserved_messages):
                    preserved_messages.append(message)

        compressible_messages = [
            message for message in messages
            if not self._message_in_list(message, preserved_messages)
        ]
        return preserved_messages, compressible_messages

    def _build_agent2llm_preserved_messages(
            self,
            messages: list,
            head_offset_to_keep: int,
            tail_offset_to_keep: int,
            need_session_messages: bool,
        ) -> list:
        """Build the deduplicated messages that survive Agent2LLM summarization."""
        preserved_messages, _ = self._build_agent2llm_summary_partitions(
            messages,
            head_offset_to_keep,
            tail_offset_to_keep,
            need_session_messages,
        )
        return preserved_messages

    def _can_summarize_agent2llm_messages(
            self,
            messages: list,
            head_offset_to_keep: int,
            tail_offset_to_keep: int,
            need_session_messages: bool,
            force: bool = False,
        ) -> tuple[bool, int | None]:
        """Check hard feasibility and, unless forced, ordinary summary value."""
        current_tokens = self._get_current_tokens(self.ai_agent.messages)
        preserved_messages, compressible_messages = (
            self._build_agent2llm_summary_partitions(
                messages,
                head_offset_to_keep,
                tail_offset_to_keep,
                need_session_messages,
            )
        )
        preserved_tokens = self._get_current_tokens(preserved_messages) or 0
        summary_token_reserve = self._get_agent2llm_summary_token_reserve()
        estimated_after_tokens = preserved_tokens + summary_token_reserve
        token_threshold = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD",
            default=128000,
            formatter=int,
        )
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
        elif not force and isinstance(token_threshold, int) and token_threshold > 0:
            if estimated_after_tokens > token_threshold:
                reason = "preserved_budget_exceeds_threshold"
            elif current_tokens is not None and estimated_after_tokens >= current_tokens:
                reason = "estimated_summary_not_smaller"

        if not reason:
            return True, current_tokens

        print_warning(
            "[summarize_messages_for_processing] skip Agent2LLM summarization: "
            f"reason={reason}, force={force}, current_tokens={current_tokens}, "
            f"preserved_tokens={preserved_tokens}, "
            f"summary_token_reserve={summary_token_reserve}, "
            f"estimated_after_tokens={estimated_after_tokens}, "
            f"summary_input_tokens={summary_input_tokens}, "
            f"summary_safe_limit={summary_safe_limit}, "
            f"token_threshold={token_threshold}, session_id={self.session_id or ''}"
        )
        return False, current_tokens


    @hook__summary_operation("agent2llm")
    def summarize_messages_for_processing(
            self,
            messages: list | str = None,
            head_offset_to_keep: int = None,
            force: bool = False,
        ) -> str | None:
        """
        Summarize messages into a single text for processing.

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

        The summarizer receives the current runtime messages. In the default
        "runtime" summary mode the LLM is fed from self.ai_agent.messages, so
        the wrapper argument is the runtime messages while the actual summary
        context is the full Agent2LLM history.

        Args:
            messages (list | str, optional): Messages to summarize. Defaults to None.
            head_offset_to_keep (int, optional): Number of recent messages to keep. Defaults to None.

        Returns:
            str | None: The summarized text, or None if summarization fails.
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
        index = self.ai_agent.get_work_memory_first_position()
        if index is None:
            return None

        if not messages:
            messages = self.ai_agent.messages[index:]

        if not messages:
            return None

        msg_len = len(messages)

        # if need keep session messages, user2agent session
        need_session_messages = env_tool.EnvReaderInstance.check_bool(
            "TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES", True)
        session_msg_len = len(self.messages)

        if need_session_messages and session_msg_len > 0:
            # Prefer the Agent2LLM-specific threshold, fall back to the legacy shared threshold.
            ctx_quantity_threshold = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD", formatter=int)
            if not ctx_quantity_threshold or ctx_quantity_threshold <= 0:
                ctx_quantity_threshold = env_tool.EnvReaderInstance.get(
                    "TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD", default=100, formatter=int) or 100

            session_max_ratio = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO",
                default=0.5,
                formatter=float,
            )
            if session_max_ratio is None or not math.isfinite(session_max_ratio) or session_max_ratio <= 0 or session_max_ratio > 1:
                logger.warning("invalid TOPSAILAI_AGENT2LLM_SUMMARY_SESSION_MAX_RATIO [%s], using default 0.5", session_max_ratio)
                session_max_ratio = 0.5

            if session_msg_len >= int(ctx_quantity_threshold * session_max_ratio):
                need_session_messages = False
                logger.warning("summary step cannot keep session messages due to it is too long: [%s]", session_msg_len)

        # When session messages are kept, count them toward the "too short" guard
        # so that the MIN_EXTRA_MESSAGES check can decide whether summarizing is worthwhile.
        total_len = msg_len
        if need_session_messages:
            total_len += session_msg_len

        if total_len <= 2 and not force:
            print_error(f"!!! [Agent2LLM] [Summarization] no need summarize due to messages too short: [{total_len}]")
            return None

        if need_session_messages:
            # the messages too short
            min_extra_messages = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES",
                default=17,
                formatter=int,
            )
            if min_extra_messages is None or min_extra_messages < 0:
                logger.warning("invalid TOPSAILAI_AGENT2LLM_SUMMARY_MIN_EXTRA_MESSAGES [%s], using default 17", min_extra_messages)
                min_extra_messages = 17
            if msg_len < (session_msg_len + min_extra_messages) and not force:
                print_info(f"!!! [Agent2LLM] [Summarization] no need summarize due to messages too short: [{msg_len}]")
                return None

        # Resolve the intrinsic head with the shared policy before invoking the
        # summary LLM. Reconstruction repeats the same call so token feasibility
        # and the final preserved set cannot disagree about task retention.
        original_messages = list(messages)
        keeping_messages = self._get_summary_head_messages(messages)
        print_info(f"!!! [Agent2LLM] [Summarization] intrinsic_head_messages_to_keep(session_messages)={len(keeping_messages)}")

        head_offset_to_keep = self._get_head_offset_to_keep_in_summary(head_offset_to_keep)
        tail_offset_to_keep = self._get_tail_offset_to_keep_in_summary()
        can_summarize, _token_count_before = self._can_summarize_agent2llm_messages(
            messages,
            head_offset_to_keep,
            tail_offset_to_keep,
            need_session_messages,
            force=force,
        )
        if not can_summarize:
            return None

        print_info(f"!!! [Agent2LLM] [Summarization] Summarizing context messages for processing: msg_len=[{len(messages)}]")
        logger.info(
            "[summarize_messages_for_processing] summary input context: "
            "agent2llm_message_count=%s, working_memory_message_count=%s, "
            "working_memory_start_position=%s, summary_mode=%s, session_id=%s",
            len(self.ai_agent.messages),
            len(messages),
            index,
            env_tool.EnvReaderInstance.get("TOPSAILAI_CONTEXT_SUMMARY_MODE") or "message",
            self.session_id or "",
        )
        logger.info("[summarize_processing] before: messages=%s, tokens=%s", len(messages), _token_count_before)

        llm_chat, answer = self._summarize_messages(messages)
        if not answer:
            print_critical("!!! [Agent2LLM] [Summarization] NO ANSWER")
            return None

        failed_stage = "runtime_rebuild"
        error_category = "state_update"
        partial_apply_possible = False
        try:
            # keep last user message
            # IMPORTANT DESIGN NOTE:
            # ``self.last_user_message`` intentionally reads from ``self.messages``
            # (the User2Agent persisted session layer), NOT from
            # ``self.ai_agent.messages`` (the Agent2LLM ephemeral ReAct context).
            # The message to preserve here is the most recent real human input to
            # the agent, not an internal tool observation or ReAct turn. This
            # ensures the summarized Agent2LLM context still ends with a clear
            # user prompt for the next LLM call. The switch
            # ``TOPSAILAI_CTX_SUMMARY_KEEP_LAST_USER_MESSAGE`` disables the rule.
            keep_last_user_message = self._get_keep_last_user_message_in_summary()
            last_user_msg = self.last_user_message if keep_last_user_message else None

            print_info(f"!!! [Agent2LLM] [Summarization] head_offset_to_keep={head_offset_to_keep}, tail_offset_to_keep={tail_offset_to_keep}, last_user_message_to_keep={int(keep_last_user_message)}")

            # new messages: start with head_offset, then add session messages
            # if configured, then add tail_offset, then add summary answer, then
            # append last_user_message. The final structure is completed by merging
            # keeping_messages (head_portion) back in below.
            new_messages = messages[:head_offset_to_keep]

            # add session messages
            if need_session_messages:
                if not new_messages:
                    # Note that they are different objects, so use '+=', DONOT use '='
                    new_messages += self.messages
                else:
                    _len = len(new_messages)
                    for msg in self.messages:
                        if self._message_in_list(msg, new_messages[:_len]):
                            continue
                        new_messages.append(msg)

            # add tail_offset messages
            # The tail window is selected by message count, so it can start on a
            # tool observation whose owning assistant message is summarized away.
            # Expand the window backwards to that owner so the preserved tail stays
            # pair-atomic; the head region bounds the expansion.
            tail_messages = []
            if tail_offset_to_keep > 0:
                tail_floor = max(len(keeping_messages), head_offset_to_keep)
                failed_stage = "tool_pairing"
                tail_start = message_tool.expand_tail_start_for_tool_pairing(
                    messages,
                    len(messages) - tail_offset_to_keep,
                    min_start=tail_floor,
                )
                tail_messages = messages[tail_start:]
                failed_stage = "runtime_rebuild"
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
                "summarize_messages_for_processing",
                original_messages + self.messages,
                new_messages,
                summary_answer,
            )
            # Post-step: the summary already consumed the opening observation, so
            # removing it now cannot lose content. A skipped summarization never
            # reaches this point, which is intentional because there is no
            # summary to compensate for the removed content.
            #
            # The agent-layer summary is ephemeral and is never persisted, so this
            # call must not delete the persisted rows: doing so would remove the
            # observation from storage with no durable replacement, and the next
            # reload would resurrect it anyway. Persisted deletion belongs to the
            # User2Agent layer, which writes its summary to the session first.
            self.release_opening_observation_after_summary(
                new_messages,
                token_threshold=env_tool.EnvReaderInstance.get(
                    "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD",
                    default=128000,
                    formatter=int,
                ) or 0,
                session_id="",
            )
            partial_apply_possible = True
            self.ai_agent.messages = self.ai_agent.messages[:index] + new_messages

            failed_stage = "token_stat_update"
            self.ai_agent.runtime.token_stat.add_msgs(
                self.ai_agent.messages,
                reset_cached_tokens=False,
            )
            # Log message count and token usage after summarization
            _token_count_after = self._get_current_tokens(realtime=True)
            logger.info("[summarize_processing] after: layer=Agent2LLM, messages=%s, tokens=%s, session_id=%.128s", len(self.ai_agent.messages), _token_count_after, self.session_id or "")
            self._check_summarize_token_reduction(
                "summarize_messages_for_processing",
                _token_count_before,
                _token_count_after,
            )

            print_info(f"!!! [Agent2LLM] [Summarization] New context messages for processing: msg_len=[{len(self.ai_agent.messages)}], tokens=[{_token_count_after}]")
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

    def is_need_summarize_for_processing(self) -> bool:
        """
        Check if messages need to be summarized based on quantity, token, or
        consecutive duplicate tool call threshold.

        Determines whether the current message count exceeds the configured quantity
        threshold, whether the current Agent2LLM token usage exceeds the configured
        token threshold, or whether the agent's consecutive duplicate tool call count
        exceeds the configured duplicate threshold, and requires summarization for
        efficient processing.

        Returns:
            bool: True if summarization is needed, False otherwise.
        """
        quantity_threshold = self._get_quantity_threshold(
            "TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD"
        )
        if quantity_threshold:
            # Agent2LLM uses a larger candidate pool than User2Agent because
            # this layer represents the agent actively working: a single human
            # task can trigger many agent-to-LLM turns. A higher/different
            # distribution avoids summarizing too aggressively in the middle of
            # active task execution, while still respecting the configured floor.
            number_list = [23, 27, 29, 31, 37, 41, 43, 47]  # min -> max
            if quantity_threshold >= number_list[0]:
                number_list.append(quantity_threshold)
            if quantity_threshold * 2 <= number_list[-1]:
                number_list.append(quantity_threshold * 2)

            quantity_threshold = max(random.choice(number_list), quantity_threshold)
            if len(self.ai_agent.messages) >= quantity_threshold:
                print_info(
                    f"!!! [Agent2LLM] [Summarization] quantity_threshold exceeded: "
                    f"threshold=[{quantity_threshold}], current_messages=[{len(self.ai_agent.messages)}]"
                )
                return True

        token_threshold = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD",
            default=128000,
            formatter=int,
        ) or 0

        if token_threshold > 0:
            current_tokens = self._get_current_tokens(self.ai_agent.messages) or 0

            if current_tokens > token_threshold:
                print_info(
                    f"!!! [Agent2LLM] [Summarization] token usage exceeded threshold: current_tokens=[{current_tokens}], threshold=[{token_threshold}]"
                )
                return True

        dup_threshold = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_AGENT2LLM_DUP_TOOL_CALL_SUMMARIZE_THRESHOLD",
            default=3,
            formatter=int,
        ) or 0

        if dup_threshold > 0:
            consecutive_count = self._get_consecutive_duplicate_count()
            if consecutive_count > dup_threshold:
                print_info(
                    f"!!! [Agent2LLM] [Summarization] consecutive duplicate tool calls exceeded: "
                    f"threshold=[{dup_threshold}], current_count=[{consecutive_count}]"
                )
                return True

        return False

    def _get_consecutive_duplicate_count(self) -> int:
        """
        Get the current consecutive duplicate tool call count from the agent.

        ToolStat resolution is runtime-first: ``agent.runtime.tool_stat``, then
        ``agent.llm_model.tool_stat``, ``agent._tool_stat``, and the module default.
        This explicit Agent path uses ``agent.runtime.tool_stat`` directly. If no
        agent or ToolStat is available, returns ``0``.

        Returns:
            int: The current consecutive duplicate count, or ``0`` if unavailable.
        """
        if not self.ai_agent:
            return 0

        tool_stat = self.ai_agent.runtime.tool_stat
        if tool_stat is None:
            return 0

        try:
            return int(tool_stat.get_consecutive_duplicate_count())
        except Exception:
            return 0
