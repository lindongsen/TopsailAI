import json
import logging
from abc import ABC, abstractmethod
from typing import Iterable

from topsailai.ai_base.constants import (
    ROLE_USER,
    STEP_NAME_OBSERVATION,
    MSG_KEY_STEP_NAME,
    MSG_KEY_RAW_TEXT,
)
from topsailai.utils import thread_local_tool
from topsailai.utils.print_tool import print_step

logger = logging.getLogger(__name__)


class Agent2LLMMessageSource(ABC):
    """Abstract source of runtime messages to inject into the Agent2LLM context."""

    @abstractmethod
    def consume_messages(self) -> Iterable[dict]:
        """Return messages to inject into the Agent2LLM context.

        Each yielded message must be a dict with at least a ``content`` key and
        optionally a ``role`` key. The caller is responsible for converting the
        payload into the project's content-dict format.

        The source must consume/remove the underlying payload so that the same
        message is not returned twice.

        Note:
            Currently only ``role="user"`` is fully supported. Other roles
            (``assistant``, ``tool``) are accepted but will be coerced to
            ``user`` with a warning. This keeps the injected messages in a
            valid position within the Agent2LLM context.

        Yields:
            dict: ``{"role": "user"|"assistant"|"tool", "content": str|dict}``
        """
        raise NotImplementedError

    def has_pending_messages(self) -> bool:
        """Return whether a payload is waiting, without consuming it.

        ``consume_messages()`` reads and clears the underlying payload, so it
        cannot be used to ask "is there anything to inject?". A caller that only
        needs to decide whether to start another turn must use this method
        instead, because consuming here would remove the payload before the
        agent layer could inject and log it.

        The default implementation reports nothing pending, so a source that
        cannot answer the question keeps its previous behaviour.

        Returns:
            bool: ``True`` when at least one injectable message is waiting.
        """
        return False

    def pending_digest(self) -> str | None:
        """Return a stable identity for the waiting payload, or ``None``.

        A caller that wakes an idle wait on a pending payload must not wake
        again for the same payload. Without an identity, a gate that refuses the
        wakeup spins: wake, return to the boundary, fail the gate, block, wake
        again. The digest gives that caller something to compare against, so one
        payload produces at most one wakeup.

        This is deliberately separate from :meth:`has_pending_messages` rather
        than a replacement for it. A source that can only answer "is something
        waiting?" keeps working unchanged, and its callers simply never wake,
        which is the safe default: the session waits for a human exactly as it
        did before the wakeup feature existed.

        Returns:
            str | None: An identity that changes when the payload changes, or
            ``None`` when nothing injectable is waiting or the source cannot
            provide one.
        """
        return None

    @abstractmethod
    def produce_message(
        self,
        content: str | dict,
        role: str = ROLE_USER,
        step_name: str = STEP_NAME_OBSERVATION,
    ) -> bool:
        """Produce/write a runtime message to this source.

        The source is responsible for persisting the message so that a later
        call to ``consume_messages()`` can retrieve it. The exact storage
        mechanism is implementation-specific.

        Args:
            content: The message payload. Strings are wrapped into the project's
                structured content format; dicts are passed through as-is.
            role: Message role. Defaults to ``ROLE_USER``.
            step_name: Value for the ``step_name`` key when wrapping string
                content. Defaults to ``STEP_NAME_OBSERVATION``.

        Returns:
            bool: ``True`` if the message was produced successfully.
        """
        raise NotImplementedError

    @staticmethod
    def build_message(
        content: str | dict,
        role: str = ROLE_USER,
        step_name: str = STEP_NAME_OBSERVATION,
    ) -> dict:
        """Build a standard runtime message dict.

        The returned dict uses the project's content-dict format with
        ``step_name`` and ``raw_text`` keys. Callers that need a simpler
        ``{"role": ..., "content": ...}`` payload (for example when writing to
        the file source) can use ``build_simple_message`` instead.

        Args:
            content: The message payload. Strings are wrapped in the content
                dict; dicts are used as-is.
            role: Message role. Defaults to ``ROLE_USER``.
            step_name: Value for the ``step_name`` key. Defaults to
                ``STEP_NAME_OBSERVATION``.

        Returns:
            dict: ``{"role": role, "content": {"step_name": ..., "raw_text": ...}}``
        """
        if isinstance(content, dict):
            content_dict = content
        else:
            content_dict = {
                MSG_KEY_STEP_NAME: step_name,
                MSG_KEY_RAW_TEXT: str(content),
            }
        return {"role": role, "content": content_dict}

    @staticmethod
    def build_simple_message(
        content: str | dict,
        role: str = ROLE_USER,
    ) -> dict:
        """Build a simple ``{"role": ..., "content": ...}`` message dict.

        This format is convenient for external writers such as the file-based
        source, where the consumer later converts the payload into the project's
        content-dict format.

        Args:
            content: The message payload.
            role: Message role. Defaults to ``ROLE_USER``.

        Returns:
            dict: ``{"role": role, "content": content}``
        """
        return {"role": role, "content": content}


def set_agent2llm_message_source(source):
    """Register (or clear) the runtime message source in thread-local storage.

    Args:
        source: An ``Agent2LLMMessageSource`` instance, or ``None`` to clear.
    """
    logger.info("set Agent2LLM message source: %s", source)
    thread_local_tool.set_thread_var(
        thread_local_tool.KEY_AGENT2LLM_MESSAGE_SOURCE, source
    )


def get_agent2llm_message_source():
    """Return the registered runtime message source, or ``None``."""
    return thread_local_tool.get_thread_var(
        thread_local_tool.KEY_AGENT2LLM_MESSAGE_SOURCE
    )


def unset_agent2llm_message_source():
    """Remove the runtime message source from thread-local storage."""
    logger.info("unset Agent2LLM message source: %s", thread_local_tool.KEY_AGENT2LLM_MESSAGE_SOURCE)
    thread_local_tool.unset_thread_var(
        thread_local_tool.KEY_AGENT2LLM_MESSAGE_SOURCE
    )


def _indent_block(text, prefix: str = "    ") -> str:
    """Indent every line of ``text`` so a multi-line value stays readable.

    Args:
        text: Value to render. It is converted with ``str()``.
        prefix: String prepended to each output line.

    Returns:
        str: The value with every line prefixed.
    """
    lines = str(text).splitlines() or [""]
    return "\n".join(f"{prefix}{line}" for line in lines)


def _to_jsonl_line(msg: dict) -> str:
    """Serialize one runtime message back to its single-line JSONL form.

    Args:
        msg: Runtime message dict as consumed from the source.

    Returns:
        str: One JSON object on a single line, or a plain ``str()`` fallback
        when the payload is not JSON serializable.
    """
    try:
        return json.dumps(msg, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(msg)


def _format_runtime_message_for_log(index: int, total: int, msg: dict) -> str:
    """Render one consumed runtime message as a human-readable log block.

    The block shows the message position, its routing fields, the readable
    text body, and the original single-line JSONL payload so a reader can see
    both what the agent received and what the source actually contained.

    Args:
        index: 1-based position of the message in this injection batch.
        total: Total number of messages in this injection batch.
        msg: Runtime message dict as consumed from the source.

    Returns:
        str: Multi-line, human-readable representation of the message.
    """
    role = msg.get("role", ROLE_USER)
    ts = msg.get("ts")
    content = msg.get("content")

    lines = [f"--- runtime message {index}/{total} ---", f"role: {role}"]
    if ts:
        lines.append(f"ts: {ts}")

    if isinstance(content, dict):
        lines.append(f"step_name: {content.get(MSG_KEY_STEP_NAME, '')}")
        raw_text = content.get(MSG_KEY_RAW_TEXT, "")
        lines.append("raw_text:")
        lines.append(_indent_block(raw_text) if str(raw_text).strip() else "    (empty)")
    else:
        lines.append("content:")
        lines.append(_indent_block(content) if str(content).strip() else "    (empty)")

    lines.append("jsonl:")
    lines.append(_indent_block(_to_jsonl_line(msg)))
    return "\n".join(lines)


def _format_injected_messages_for_log(messages: list[dict]) -> str:
    """Build the full log text for one injection batch.

    Args:
        messages: Runtime messages that were actually injected, in order.

    Returns:
        str: A count header followed by one readable block per message.
    """
    header = (
        f"injected {len(messages)} runtime message(s) into Agent2LLM context"
    )
    blocks = [
        _format_runtime_message_for_log(index, len(messages), msg)
        for index, msg in enumerate(messages, start=1)
    ]
    return "\n".join([header, *blocks])


def apply_agent2llm_message_source(agent) -> int:
    """Inject runtime messages from the registered source into ``agent.messages``.

    This is called from ``ai_base`` before each LLM chat call. Messages are
    appended at the tail of ``agent.messages`` as user-role observation content
    dicts.

    The source may yield messages in two formats:

    * Simple format: ``{"role": "user", "content": "plain text"}``
    * Structured format: ``{"role": "user", "content": {"step_name": "observation", "raw_text": "..."}}``

    Simple-format content is wrapped into the structured format using
    ``Agent2LLMMessageSource.build_message``. Structured content is used as-is
    when it contains the expected keys; otherwise it is coerced safely and a
    warning is logged.

    Every injected batch is reported through ``print_step`` with
    ``need_format=False`` and ``need_log=True``, so the log always records the
    injected count plus the readable body and original JSONL payload of each
    message, independent of the console step-print switches.

    Args:
        agent: The current ``AgentBase`` instance.

    Returns:
        int: Number of messages injected.
    """
    source = get_agent2llm_message_source()
    if source is None:
        return 0

    count = 0
    injected_messages = []
    for msg in source.consume_messages():
        if not isinstance(msg, dict):
            logger.warning("skip non-dict runtime message from source: %s", type(msg))
            continue

        # Keep the untouched payload for the injection log. The ``ts`` field is
        # stripped only from the copy that is injected into the context.
        original_msg = msg

        # The ``ts`` field is a representation-only creation timestamp produced
        # by the message source. It must never be injected into the Agent2LLM
        # context, so strip it before processing the message.
        msg = msg.copy()
        msg.pop("ts", None)

        role = msg.get("role", ROLE_USER)
        content = msg.get("content", "")

        if content is None:
            logger.warning("skip runtime message with None content from source")
            continue

        if isinstance(content, dict):
            if not content:
                logger.warning("skip empty runtime message from source")
                continue
            if MSG_KEY_STEP_NAME not in content or MSG_KEY_RAW_TEXT not in content:
                logger.warning(
                    "structured content missing required keys %s/%s, coercing",
                    MSG_KEY_STEP_NAME,
                    MSG_KEY_RAW_TEXT,
                )
                content_dict = Agent2LLMMessageSource.build_message(
                    str(content), role=role, step_name=STEP_NAME_OBSERVATION
                )["content"]
            elif not content[MSG_KEY_RAW_TEXT]:
                logger.warning("skip runtime message with empty raw_text from source")
                continue
            else:
                content_dict = content
        elif isinstance(content, str):
            if not content:
                logger.warning("skip empty runtime message from source")
                continue
            content_dict = Agent2LLMMessageSource.build_message(
                content, role=role, step_name=STEP_NAME_OBSERVATION
            )["content"]
        else:
            text = str(content)
            if not text:
                logger.warning("skip empty runtime message from source")
                continue
            content_dict = Agent2LLMMessageSource.build_message(
                text, role=role, step_name=STEP_NAME_OBSERVATION
            )["content"]

        if role == ROLE_USER:
            agent.add_user_message(content_dict, need_print=False)
        else:
            # Default to user role for unknown roles to keep the context valid.
            logger.warning("unsupported runtime message role '%s', defaulting to user", role)
            agent.add_user_message(content_dict, need_print=False)

        injected_messages.append(original_msg)
        count += 1

    if count:
        print_step(
            _format_injected_messages_for_log(injected_messages),
            need_format=False,
            need_log=True,
        )
    return count
