'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-04-02
  Purpose:
'''

import math
import os

from topsailai.logger import logger
from topsailai.utils import (
    env_tool,
    print_tool,
)
from topsailai.ai_base.constants import (
    ROLE_ASSISTANT,
    ROLE_SYSTEM,
)
from topsailai.ai_base.exception import (
    ContextWindowLimitError,
    HeavyTaskError,
)
from topsailai.ai_base.prompt_base import (
    MessageData,
)
from topsailai.context import ctx_manager
from topsailai.workspace.context.ctx_runtime import (
    ContextRuntimeData,
)
from topsailai.workspace.context.base import (
    CONTEXT_WATERMARK_HARD,
    CONTEXT_WATERMARK_HIGH,
    CONTEXT_WATERMARK_LOW,
    ContextRuntimeBase,
)
from topsailai.workspace.context.agent import (
    ContextRuntimeAIAgent,
)
from topsailai.workspace.context.instruction import (
    ContextRuntimeInstructions,
)
from topsailai.workspace.hook_instruction import HookInstruction
from topsailai.workspace.plugin_instruction.base.cache import set_ai_agent
from topsailai.workspace.agent.agent_constants import (
    DEFAULT_HEAD_TAIL_OFFSET,
)
from topsailai.hooks.points.workspace.after_heavy_task_warning import (
    hook__workspace__after__heavy_task_warning,
)
from topsailai.hooks.points.workspace.error_heavy_task_terminated import (
    hook__workspace__error__heavy_task_terminated,
)

# Fatal offset added to the soft threshold before the hard stage terminates the
# turn. Single source of truth for both the comparison and the observed payload.
HEAVY_TASK_FATAL_OFFSET = 7


class HeavyTaskBase(object):
    """Two-stage heavy-task guard driven by consecutive summaries in ONE turn.

    THIS DESIGN IS INTENTIONAL AND MUST NOT BE CHANGED.

    The counter measures how heavy a single User2Agent turn is, not how heavy
    the whole session is. `reset_count()` is therefore called at the start of
    every turn (see `hook_after_init_prompt`). That per-turn reset is a
    deliberate part of the design, not a defect.

    Stage 1 - soft (advisory):
        When `continuous_summary_times > threshold_continuous_summary_times`
        (default: more than 5, i.e. the 6th summary), `is_heavy_task()` returns
        True and `hook_summarize_messages` appends a user-role message asking
        the agent to analyse and split the task and to save each subtask's
        results to files. The agent may ignore it.

    Stage 2 - hard (terminating):
        When `continuous_summary_times >= threshold_continuous_summary_times + 7`
        (default: 12), `block_heavy_task()` raises `HeavyTaskError`. That error
        is re-raised by `call_hooks_pre_chat` (never swallowed), caught in
        `AgentBase.run`, and ends the run in `AgentChat.run` with
        "Task terminated: ...".

    Known limitations, recorded so they are not mistaken for defects:

    1. A task that is heavy only because it spans many turns stays below both
       thresholds, because the counter never accumulates across turns. Measured
       example: 35 summaries over 9 turns, about 3.9 per turn, which never
       reached the soft threshold of 5.
    2. A skipped summary resets the counter to zero even when the context is
       still full, because `dynamic_summary` being True means the watermark is
       already at LOW or above. See the counter-update block in
       `hook_summarize_messages`.
    3. Only a successful summary increments the counter; skipped and
       feasibility-rejected attempts are not counted.
    4. The `+7` fatal offset is hardcoded, and the base threshold is read once
       in `__init__`, so neither is runtime-tunable.
    """

    def __init__(self):
        self.continuous_summary_times = 0

        # threshold
        self.threshold_continuous_summary_times = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_HEAVY_TASK_THRESHOLD_CONTINUOUS_SUMMARY_TIMES",
            default=5,
            formatter=int,
        )

        # prompt
        self.prompt = """CRITICAL SYSTEM ALERT: Heavy Task, Current task execution time is too long. Please consider analyzing and splitting the task. You should save the analysis results of each subtask to files for traceability."""
        env_prompt = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_HEAVY_TASK_PROMPT",
        )
        if env_prompt:
            self.prompt += env_prompt

    def is_heavy_task(self) -> bool:
        """Stage 1 (soft): True once the per-turn summary count exceeds the threshold."""
        if self.continuous_summary_times > self.threshold_continuous_summary_times:
            return True

        return False

    def block_heavy_task(self):
        """Stage 2 (hard): raise HeavyTaskError once the fatal offset is reached."""
        if self.continuous_summary_times >= (self.threshold_continuous_summary_times + HEAVY_TASK_FATAL_OFFSET):
            # Observe the termination before the business error is raised, so an
            # observer can never replace or suppress HeavyTaskError.
            hook__workspace__error__heavy_task_terminated(
                schema_version=1,
                continuous_summary_times=self.continuous_summary_times,
                threshold=self.threshold_continuous_summary_times,
                fatal_offset=HEAVY_TASK_FATAL_OFFSET,
            )
            raise HeavyTaskError(self.prompt)
        return

    def reset_count(self):
        """Reset the per-turn counter. Called at the start of every turn by design."""
        self.continuous_summary_times = 0

        return


class AgentChatBase(object):
    """AI Agent controller for managing human-agent and agent-LLM conversations.

    This class coordinates the interaction between a human user and an AI agent,
    handling message routing, context management, and session lifecycle.
    """

    def __str__(self) -> str:
        parts = {
            # basic info
            "session_id": self.ctx_runtime_data.session_id,

            # advance options
            "session_head_tail_offset": self.session_head_tail_offset,
            "summary:head_offset_to_keep": self.ctx_runtime_data._get_head_offset_to_keep_in_summary(),
            "summary:tail_offset_to_keep": self.ctx_runtime_data._get_tail_offset_to_keep_in_summary(),
            "summary:quantity_threshold_agent2llm": os.getenv("TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD"),
            "summary:quantity_threshold_user2agent": os.getenv("TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD"),
        }
        result = "\n"
        for k, v in parts.items():
            result += f"  {k}={v}\n"
        return result

    def __init__(
            self,
            hook_instruction:HookInstruction,
            ctx_rt_aiagent:ContextRuntimeAIAgent,
            ctx_rt_instruction:ContextRuntimeInstructions,

            session_head_tail_offset:int|None=None, # cut messages
        ):
        """Initialize the AgentChat controller.

        Args:
            hook_instruction: Hook instruction instance for input handling.
            ctx_rt_aiagent: Context runtime AI agent instance.
            ctx_rt_instruction: Context runtime instructions instance.
            session_head_tail_offset: Number of messages to keep from head and tail
                                      when truncating conversation history. Can be set via
                                      TOPSAILAI_SESSION_HEAD_TAIL_OFFSET env var. Defaults to 7.
        """
        self.hook_instruction = hook_instruction
        self.ctx_rt_aiagent = ctx_rt_aiagent
        self.ctx_rt_instruction = ctx_rt_instruction
        ctx_runtime_data = ctx_rt_aiagent.ctx_runtime_data
        self.ai_agent = ctx_rt_aiagent.ai_agent

        self.first_message = None
        self.last_message = None

        if session_head_tail_offset is None:
            env_offset = env_tool.EnvReaderInstance.get(
                "TOPSAILAI_SESSION_HEAD_TAIL_OFFSET",
                default=None,
                formatter=int,
            )
            if env_offset is not None:
                session_head_tail_offset = env_offset
            else:
                session_head_tail_offset = DEFAULT_HEAD_TAIL_OFFSET
        self.session_head_tail_offset = session_head_tail_offset

        set_ai_agent(self.ai_agent)

        self.heavy_task = HeavyTaskBase()
        # Token reduction ratio of the most recent completed summary. ``None``
        # means no summary has completed yet in this turn.
        self._last_summary_reduction_ratio = None

        ##########################################################################################
        # Agent HOOKS
        ##########################################################################################
        from topsailai.workspace.agent.hooks.base.init import get_hooks

        # hook(self)
        self.hooks_pre_run = get_hooks("pre_run")
        self.hooks_for_final_answer = get_hooks("post_final_answer")
        self.hooks_post_succ_run = get_hooks("post_succ_run")
        self.hooks_post_fail_run = get_hooks("post_fail_run")

        # Control channel interrupt state. When True, the session has been
        # hard-interrupted and will not run the agent again until the user
        # provides a new message.
        self.interrupted = False

        # Per-process control channel server. Started lazily on first run and
        # stopped when the agent chat session ends.
        self.control_server = None

        if env_tool.EnvReaderInstance.check_bool("TOPSAILAI_HOOK_FINAL_SUMMARIZE_INTO_SESSION", False):
            def hook_final_summarize_into_session(_) -> None:
                """ summarize messages of agent2llm, save summary content to session of user2agent """
                print_tool.print_info("!!! [Agent2LLM] [Summarization] TOPSAILAI_HOOK_FINAL_SUMMARIZE_INTO_SESSION is enabled")
                summary_content = ctx_runtime_data.summarize_messages_for_processing()
                if summary_content:
                    ctx_runtime_data.add_session_message(ROLE_ASSISTANT, summary_content)
                return
            self.hooks_for_final_answer.append(hook_final_summarize_into_session)

        ##########################################################################################
        # Hook Agent
        ##########################################################################################

        def hook_after_init_prompt(_ai_agent):
            """Hook function called after agent prompt initialization.

            Adds existing session messages to the agent's message history.
            Truncates messages if session_head_tail_offset is configured.

            Args:
                _ai_agent: The agent instance to operate on.
            """
            self.heavy_task.reset_count()
            self._reset_summary_effectiveness()
            ctx_runtime_data.reset_messages()

            # cut messages
            if session_head_tail_offset and ctx_runtime_data.messages:
                new_messages = ctx_manager.cut_messages(
                    ctx_runtime_data.messages,
                    session_head_tail_offset,
                )
                if new_messages is not ctx_runtime_data.messages or \
                    len(new_messages) != len(ctx_runtime_data.messages) or \
                    new_messages[-1] != ctx_runtime_data.messages[-1] or \
                        new_messages[0] != ctx_runtime_data.messages[0]:
                    ctx_runtime_data.set_messages(new_messages)

            # add messages to agent
            ctx_rt_aiagent.add_runtime_messages()

            return

        def hook_after_new_session(_ai_agent):
            """Hook function called after a new session is created.

            Adds the initial session message to the context for tracking.

            Args:
                _ai_agent: The agent instance to operate on.
            """
            # ctx_runtime_data is user2agent, persistent storage
            # self.messages is agent2llm, in-memory storage
            suppress_task_message = not (
                env_tool.is_team_task_pool_session_message_persist_enabled()
            )

            def _is_task_message(msg) -> bool:
                """Return whether one message is a user task message."""
                if msg is None:
                    return False
                return ContextRuntimeBase._is_task_message(msg)

            if not ctx_runtime_data.messages:
                # this is a new session
                for _msg in self.ai_agent.messages[:]:
                    if _msg["role"] == ROLE_SYSTEM:
                        continue
                    if suppress_task_message and _is_task_message(_msg):
                        # Task-pool mode keeps the member's task message out of
                        # the session record.
                        continue
                    ctx_rt_aiagent.add_session_message(_msg)
                return
            if suppress_task_message and _is_task_message(
                self.ai_agent.messages[-1] if self.ai_agent.messages else None
            ):
                return
            ctx_rt_aiagent.add_session_message()
            return

        def hook_summarize_messages(_ai_agent):
            """Summarize context messages and enforce the model send limit."""
            _answer = None

            self.heavy_task.block_heavy_task()

            watermark = ctx_runtime_data._classify_context_watermark()
            dynamic_level = watermark.level if watermark else None
            dynamic_summary = dynamic_level in (
                CONTEXT_WATERMARK_LOW,
                CONTEXT_WATERMARK_HIGH,
                CONTEXT_WATERMARK_HARD,
            )
            force_summary = dynamic_level in (
                CONTEXT_WATERMARK_HIGH,
                CONTEXT_WATERMARK_HARD,
            )

            if dynamic_summary:
                need_processed_summary = ctx_runtime_data.is_need_summarize_for_processed()
                need_processing_summary = ctx_runtime_data.is_need_summarize_for_processing()
                # LOW is entered by the safety coefficient rather than by the
                # configured thresholds, so it re-enters on every iteration and
                # would summarize again even when the previous summary barely
                # reduced the context. Skip that repeat only at LOW: HIGH and
                # HARD stay forced, so a context that keeps growing is still
                # compressed before it can exceed the send limit.
                skip_ineffective_low = (
                    dynamic_level == CONTEXT_WATERMARK_LOW
                    and self._is_summary_ineffective()
                )
                if skip_ineffective_low:
                    print_tool.print_warning(
                        "[hook_summarize_messages] skip LOW summarization: the previous "
                        f"summary reduced tokens by {self._last_summary_reduction_ratio:.4f}, "
                        f"below the required {self._get_summary_min_reduction_ratio()}, "
                        f"current_tokens={watermark.current_tokens if watermark else None}, "
                        f"session_id={ctx_runtime_data.session_id or ''}"
                    )
                    logger.warning(
                        "[hook_summarize_messages] skip LOW summarization: "
                        "previous_reduction_ratio=%s, required_ratio=%s, "
                        "current_tokens=%s, session_id=%s",
                        self._last_summary_reduction_ratio,
                        self._get_summary_min_reduction_ratio(),
                        watermark.current_tokens if watermark else None,
                        ctx_runtime_data.session_id or "",
                    )
                    try:
                        from topsailai.events import record_event

                        record_event(
                            "context.summary.skipped_ineffective_low",
                            {
                                "previous_reduction_ratio": self._last_summary_reduction_ratio,
                                "required_ratio": self._get_summary_min_reduction_ratio(),
                                "current_tokens": (
                                    watermark.current_tokens if watermark else None
                                ),
                                "session_id": ctx_runtime_data.session_id or "",
                            },
                            session_id=ctx_runtime_data.session_id or None,
                        )
                    except Exception:
                        logger.exception("failed to record ineffective LOW summary skip event")
                    processed_answer = None
                    summary_completed = False
                else:
                    processed_answer = ctx_runtime_data.summarize_messages_for_processed(
                        force=force_summary
                    )
                    _answer = ctx_runtime_data.summarize_messages_for_processing(
                        force=force_summary
                    )
                    summary_completed = bool(processed_answer or _answer)
            else:
                need_processing_summary = False
                if ctx_runtime_data.is_need_summarize_for_processed():
                    ctx_runtime_data.summarize_messages_for_processed()
                need_processing_summary = ctx_runtime_data.is_need_summarize_for_processing()
                if need_processing_summary:
                    _answer = ctx_runtime_data.summarize_messages_for_processing()

            if dynamic_summary:
                updated_watermark = ctx_runtime_data._classify_context_watermark()
                # Remember how much this summary actually reduced, so the next
                # LOW checkpoint can skip a summarization that already proved
                # ineffective. A skipped checkpoint leaves the marker untouched,
                # which keeps LOW skipping until a HIGH or HARD forced summary
                # produces a real reduction.
                if summary_completed and watermark and updated_watermark:
                    self._record_summary_reduction(
                        watermark.current_tokens,
                        updated_watermark.current_tokens,
                    )
                if (
                        summary_completed
                        and watermark
                        and updated_watermark
                        and updated_watermark.current_tokens >= watermark.current_tokens
                    ):
                    logger.error(
                        "Context summarization did not reduce tokens: before=%s after=%s level=%s",
                        watermark.current_tokens,
                        updated_watermark.current_tokens,
                        dynamic_level,
                    )
                if (
                        dynamic_level == CONTEXT_WATERMARK_HARD
                        and (
                            updated_watermark is None
                            or updated_watermark.level == CONTEXT_WATERMARK_HARD
                        )
                    ):
                    # Fix 4 recovery: the context is still above the send
                    # limit after a forced summary, so the summary LLM itself
                    # can no longer be invoked. Before terminating, drop the
                    # largest tool-result pair(s) to reclaim tokens and retry
                    # the summary once. Only raise when recovery fails to
                    # bring the context back under the limit.
                    recovered = ctx_runtime_data._recover_by_dropping_largest_tool_results()
                    if recovered:
                        updated_watermark = ctx_runtime_data._classify_context_watermark()
                        if (
                                updated_watermark is not None
                                and updated_watermark.level != CONTEXT_WATERMARK_HARD
                        ):
                            _answer = ctx_runtime_data.summarize_messages_for_processing(
                                force=True
                            )
                            summary_completed = bool(summary_completed or _answer)
                            updated_watermark = ctx_runtime_data._classify_context_watermark()
                    if (
                            updated_watermark is None
                            or updated_watermark.level == CONTEXT_WATERMARK_HARD
                    ):
                        current_tokens = (
                            updated_watermark.current_tokens
                            if updated_watermark else watermark.current_tokens
                        )
                        raise ContextWindowLimitError(
                            "Context remains above the model send limit after forced summarization: "
                            f"current_tokens={current_tokens}, "
                            f"safe_tokens={updated_watermark.safe_tokens if updated_watermark else watermark.safe_tokens}, "
                            f"send_limit={watermark.send_limit}"
                        )

            # Heavy-task accounting for THIS turn only.
            # A successful summary increments the per-turn counter.
            # A skipped summary (or a dynamic watermark with no summary applied)
            # resets it to zero: this is deliberate, because the counter measures
            # consecutive summaries inside one turn. Note the side effect: when
            # `dynamic_summary` is True the context is still full, so resetting
            # here also erases a valid heavy-task signal.
            if _answer:
                self.heavy_task.continuous_summary_times += 1
            elif dynamic_summary or need_processing_summary:
                self.heavy_task.continuous_summary_times = 0

            # heavy task
            # Stage 1 (soft): persist the summary, then append an advisory
            # user-role message asking the agent to split the task.
            # Stage 2 (hard): `block_heavy_task()` raises HeavyTaskError, which
            # terminates the run. The summary is persisted first so the work is
            # not lost when the hard stage fires.
            # Both stages are intentional and must not be changed.
            if _answer and self.heavy_task.is_heavy_task():
                # Persist the Agent2LLM summary to the User2Agent session
                # before the fatal HeavyTaskError can terminate the run.
                ctx_runtime_data.add_session_message(ROLE_ASSISTANT, _answer)

                self.heavy_task.block_heavy_task()
                _msg = MessageData(
                    MessageData.ROLE_USER,
                    self.heavy_task.prompt,
                )
                logger.warning("Heavy Task Trigger")
                self.ai_agent.append_message(_msg.to_dict())
                # Observe the advisory only after it was actually appended, so
                # the event means "the agent received the warning".
                hook__workspace__after__heavy_task_warning(
                    schema_version=1,
                    continuous_summary_times=self.heavy_task.continuous_summary_times,
                    threshold=self.heavy_task.threshold_continuous_summary_times,
                )

        # add hooks
        self.ai_agent.hooks_after_init_prompt.append(hook_after_init_prompt)
        self.ai_agent.hooks_after_new_session.append(hook_after_new_session)
        self.ai_agent.hooks_pre_chat.append(hook_summarize_messages)

        return

    @property
    def agent_name(self) -> str:
        """Get the name of the AI agent.

        Returns:
            str: The agent's name string.
        """
        return self.ai_agent.agent_name

    @property
    def messages(self) -> list:
        """Get the current conversation messages.

        Returns:
            list: List of message dictionaries in the conversation.
        """
        return self.ai_agent.messages

    @property
    def ctx_runtime_data(self) -> ContextRuntimeData:
        """Get the context runtime data instance.

        Returns:
            ContextRuntimeData: The runtime data object containing session context.
        """
        return self.ctx_rt_aiagent.ctx_runtime_data

    def call_hooks_pre_run(self):
        """Execute all pre-run hooks registered in the hooks_pre_run list.

        Iterates through each registered hook function and executes it with
        the current AgentChat instance as the argument. Any exceptions raised
        by hooks are logged but do not stop execution of remaining hooks.
        """
        for hook in self.hooks_pre_run:
            try:
                hook(self)
            except Exception as e:
                logger.exception("call hook_pre_run failed [%s]: %s", hook, e)
                # continue
        return

    def call_hook_for_final_answer(self):
        """
        Iterates through each registered hook function and executes it with
        the current AgentChat instance as the argument. Any exceptions raised
        by hooks are logged but do not stop execution of remaining hooks.
        """
        for hook in self.hooks_for_final_answer:
            try:
                hook(self)
            except Exception as e:
                logger.exception("call hook_for_final_answer failed [%s]: %s", hook, e)
                # continue
        return

    def call_hooks_post_succ_run(self):
        """Execute all post-success-run hooks registered in the hooks_post_succ_run list.

        Iterates through each registered hook function and executes it with
        the current AgentChat instance as the argument. Any exceptions raised
        by hooks are logged but do not stop execution of remaining hooks.
        """
        for hook in self.hooks_post_succ_run:
            try:
                hook(self)
            except Exception as e:
                logger.exception("call hook_post_succ_run failed [%s]: %s", hook, e)
                # continue
        return

    def call_hooks_post_fail_run(self, exception: Exception):
        """Execute all post-failure-run hooks registered in the hooks_post_fail_run list.

        Iterates through each registered hook function and executes it with
        the current AgentChat instance and the exception as arguments. Any
        exceptions raised by hooks are logged but do not stop execution of
        remaining hooks.

        Args:
            exception: The exception that caused the run to fail.
        """
        for hook in self.hooks_post_fail_run:
            try:
                hook(self, exception)
            except Exception as e:
                logger.exception("call hook_post_fail_run failed [%s]: %s", hook, e)
                # continue
        return

    def hook_build_answer(self, answer:str, need_symbol:bool=False) -> str:
        """Build and format the final answer string.

        Optionally prepends a symbol to the answer based on configuration.
        The symbol is determined by environment variable TOPSAILAI_SYMBOL_STARTSWITH_ANSWER
        or defaults to "From '{agent_name}':\n".

        Args:
            answer: The raw answer string from the agent.
            need_symbol: Whether to prepend a symbol. Defaults to False.

        Returns:
            str: The formatted answer string.
        """
        if not answer:
            return answer

        if need_symbol:
            # symbol
            symbol_start = os.getenv("TOPSAILAI_SYMBOL_STARTSWITH_ANSWER")
            if not symbol_start and self.agent_name:
                symbol_start = f"From '{self.agent_name}':\n"
            if symbol_start and symbol_start not in answer[:len(symbol_start)+17]:
                answer = symbol_start + answer

        return answer

    def hook_for_answer(self, answer:str):
        """Perform post-processing actions on the answer.

        Currently handles saving the answer to a file if the environment variable
        TOPSAILAI_SAVE_RESULT_TO_FILE is set.

        Args:
            answer: The answer string to process.
        """
        # NOTE: it may be temp file, not task file, file_name may be not task_id.
        file_path_result = os.getenv("TOPSAILAI_SAVE_RESULT_TO_FILE")

        if not answer:
            logger.warning("[hook_for_answer] empty answer, skip saving result file: [%s]", file_path_result)
            return

        # save answer to file
        if file_path_result:
            logger.info("[hook_for_answer] saving answer to result file: %s (len=%d)", file_path_result, len(answer))
            try:
                with open(file_path_result, encoding='utf-8', mode='w') as fd:
                    fd.write(answer)
                logger.info("[hook_for_answer] result file written ok: %s", file_path_result)
            except Exception as e:
                # Log the failure, then re-raise to preserve the original behavior.
                logger.error("[hook_for_answer] failed to write result file %s: %s", file_path_result, e)
                raise
        else:
            logger.debug("[hook_for_answer] TOPSAILAI_SAVE_RESULT_TO_FILE not set, skip")

        return

    def format_message(self, message:str) -> str:
        """
        Format/Build new message

        Args:
            message (str): The message content

        Returns:
            str: new message
        """
        if not message:
            return message
        if message in [
            "continue",
            "/noop",
            "/continue",
        ]:
            return ""
        return message

    def _get_summary_min_reduction_ratio(self) -> float:
        """Return the minimum token reduction that makes a summary worthwhile.

        A value of ``0`` or below disables the effectiveness guard, so LOW
        summarization keeps its original unconditional behaviour.
        """
        ratio = env_tool.EnvReaderInstance.get(
            "TOPSAILAI_CONTEXT_SUMMARY_MIN_REDUCTION_RATIO",
            default=0.10,
            formatter=float,
        )
        try:
            ratio = float(ratio)
        except (TypeError, ValueError):
            ratio = None
        if ratio is None or not math.isfinite(ratio) or ratio < 0 or ratio > 1:
            logger.warning(
                "invalid TOPSAILAI_CONTEXT_SUMMARY_MIN_REDUCTION_RATIO=%s; using 0.10",
                ratio,
            )
            return 0.10
        return ratio

    def _record_summary_reduction(self, before_tokens, after_tokens) -> None:
        """Remember how much the summary that just completed actually reduced."""
        try:
            before_tokens = int(before_tokens)
            after_tokens = int(after_tokens)
        except (TypeError, ValueError):
            return
        if before_tokens <= 0:
            return
        self._last_summary_reduction_ratio = (
            before_tokens - after_tokens
        ) / before_tokens
        return

    def _is_summary_ineffective(self) -> bool:
        """True when the previous summary reduced the context too little to retry."""
        threshold = self._get_summary_min_reduction_ratio()
        if threshold <= 0:
            return False
        ratio = self._last_summary_reduction_ratio
        if ratio is None:
            return False
        return ratio < threshold

    def _reset_summary_effectiveness(self) -> None:
        """Clear the effectiveness marker at the start of a turn."""
        self._last_summary_reduction_ratio = None
        return

    def reset(self, first_message:str, model_name:str):
        """ Reset options """
        if first_message:
            self.first_message = first_message

        self.heavy_task.reset_count()
        self._reset_summary_effectiveness()

        if model_name:
            self.ai_agent.runtime.llm_model.model_name = model_name

        return
