"""
LLM Shell Module.

This module provides functionality for interacting with Large Language Models (LLM).
It includes the LLMChat class for managing chat sessions and a factory function
for creating chat instances with various configuration options.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-03-22
Purpose: Provides LLM chat interface for the TopsailAI framework.
"""

import os

from topsailai.ai_base.llm_base import LLMModel
from topsailai.ai_base.llm_control.content_endpoint import ContentStdout
from topsailai.ai_base.prompt_base import PromptBase
from topsailai.workspace.project_history import record_project_history
from topsailai.ai_base.llm_control.base_class import LLMModelBase
from topsailai.utils.thread_local_tool import (
    set_thread_var,
    KEY_SESSION_ID,
    set_thread_name,
)
from topsailai.utils import (
    file_tool,
    env_tool,
)
from topsailai.workspace.input_tool import get_message
from topsailai.context import ctx_manager
from topsailai.context.session_category import load_session_category
from topsailai.ai_base.constants import (
    SESSION_CATEGORY_CHAT,
    ENV_REFRESH_TRIGGER_DIRECT_CHAT,
)


class LLMChat(object):
    """
    A class for managing chat interactions with a Large Language Model (LLM).

    This class handles the conversation flow between the user and the LLM,
    including message management, prompt control, and response handling.

    Attributes:
        prompt_ctl (PromptBase): The prompt controller managing conversation messages.
        llm_model (LLMModelBase): The LLM model instance for generating responses.
        owns_llm_model (bool): Whether this chat closes the model it uses.
        first_message (str): The first message in the conversation.
        last_message (str): The last response received from the LLM.
    """

    def __init__(
            self,
            prompt_ctl: PromptBase,
            llm_model: LLMModelBase,
            owns_llm_model: bool = True,
        ):
        """
        Initialize the LLMChat instance.

        Args:
            prompt_ctl (PromptBase): The prompt controller for managing messages.
            llm_model (LLMModelBase): The LLM model instance for generating responses.
            owns_llm_model (bool): Whether this chat owns and closes the model.
        """
        self.prompt_ctl: PromptBase = prompt_ctl
        self.llm_model: LLMModelBase = llm_model
        self.owns_llm_model = owns_llm_model

        self.first_message = ""
        self.last_message = ""
        return

    def close(self) -> None:
        """Close the model only when this chat owns its lifecycle."""
        if self.owns_llm_model:
            self.llm_model.close()

    def __enter__(self):
        """Return this chat for context-managed direct LLM usage."""
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        """Close the model when leaving a direct LLM chat context."""
        self.close()

    def chat(
            self,
            message: str = "",
            need_print: bool = True,
            need_env_message: bool = True,
            tools: list = None,
            tool_choice: str = "auto",
            is_summary_request: bool = False,
            retry_interaction_policy=None,
        ) -> str:
        """Send a message to the LLM and receive a response.

        Args:
            message: The user's message to send to the LLM.
            need_print: Whether to print the message before sending.
            need_env_message: Whether to refresh the environment message.
            tools: Ordered provider tool schemas to include in the request.
            tool_choice: Provider tool-selection mode.
            is_summary_request: Explicit marker set by the context-summary
                caller. It is forwarded unchanged so the summary-window guard
                counts only requests that really are summaries.
            retry_interaction_policy: Per-run LLM retry interaction policy,
                forwarded unchanged so a summary request offers the same
                retry choice as a mainline request.

        Returns:
            The LLM response message, or an empty value if no response.
        """
        if message:
            self.prompt_ctl.add_user_message(message, need_print=need_print)

        if need_env_message:
            self.prompt_ctl.refresh_message_for_env_on_ordinary_context(
                trigger=ENV_REFRESH_TRIGGER_DIRECT_CHAT)

        answer = self.llm_model.chat(
            self.prompt_ctl.messages,
            for_raw=True,
            for_stream=True,
            tools=tools,
            tool_choice=tool_choice,
            is_summary_request=is_summary_request,
            retry_interaction_policy=retry_interaction_policy,
        )
        if answer:
            answer = str(answer).strip()
        self.prompt_ctl.add_assistant_message(answer)
        self.last_message = answer
        return answer


def get_llm_chat(
        message: str = None,
        session_id: str = None,
        system_prompt: str = "",
        more_prompt: str = "",
        max_tokens: int = 3000,
        temperature: float = None,
        need_stdout: bool = True,
        need_input_message: bool = True,
        need_print_session: bool = True,
        need_print_message: bool = True,
        func_formatter_messages=None,
        load_startup_context: bool = True,
        session_category: str | None = None,
    ) -> LLMChat:
    """
    Create and return an LLMChat instance for interacting with a Large Language Model.

    This factory function initializes an LLM chat session with the specified parameters.
    It handles session management, prompt configuration, and model initialization.
    If no session_id is provided, it will attempt to retrieve it from environment variables.
    If no message is provided, it will prompt the user for input.

    Args:
        message (str, optional): The initial message to send to the LLM.
            If None and need_input_message is True, will prompt for user input.
        session_id (str, optional): The session identifier for maintaining conversation
            history. If None, will attempt to get from SESSION_ID environment variable.
            If empty string, session management is disabled.
        system_prompt (str, optional): The system prompt to use for the LLM.
            If empty, will attempt to get from SYSTEM_PROMPT environment variable.
        more_prompt (str, optional): Additional prompt content to append to the system prompt.
        max_tokens (int, optional): Maximum number of tokens in the LLM response.
            Defaults to 3000.
        temperature (float, optional): The temperature parameter for LLM generation.
            When None (default), the value from the TOPSAILAI_TEMPERATURE environment
            variable (or the LLMModel default 0.3) is preserved. Pass an explicit value
            to override it.
        need_stdout (bool, optional): Whether to enable stdout content sending.
            Defaults to True.
        need_input_message (bool, optional): Whether to prompt for user input if
            message is not provided. Defaults to True.
        need_print_session (bool, optional): Whether to print the session_id when
            using session management. Defaults to True.
        need_print_message (bool, optional): Whether to print messages before
            sending to LLM. Defaults to True.
        func_formatter_messages (callable, optional): A function to format messages
            from session history. Defaults to None.
        load_startup_context (bool, optional): Whether to load environment startup context.
            Defaults to True.

    Returns:
        LLMChat: An initialized LLMChat instance ready for conversation.

    Raises:
        AssertionError: If message is required but not provided.

    Example:
        >>> chat = get_llm_chat(message="Hello, how are you?")
        >>> response = chat.chat()
        >>> print(response)
    """
    resolved_session_category = (
        load_session_category(os.environ, default=SESSION_CATEGORY_CHAT)
        if session_category is None
        else session_category
    )

    if not message:
        message = get_message(need_input=need_input_message)

    if not message:
        message = env_tool.EnvReaderInstance.read_file_or_content("TOPSAILAI_USER_MESSAGE")
        # only once
        os.environ["TOPSAILAI_USER_MESSAGE"] = ""

    # session
    if session_id is None:
        session_id = env_tool.get_session_id()

    messages_from_session = None
    if session_id:
        if need_print_session:
            print(f"session_id: {session_id}")

        set_thread_var(KEY_SESSION_ID, session_id)
        set_thread_name(session_id)

        messages_from_session = ctx_manager.get_messages_by_session(session_id)
        if not messages_from_session:
            assert message, "message is null"
            ctx_manager.create_session(
                session_id,
                task=message,
                category=resolved_session_category,
            )
    else:
        assert message, "message is null"

    # system prompt
    if not system_prompt:
        system_prompt = os.getenv("SYSTEM_PROMPT")
    _, sys_prompt_content = file_tool.get_file_content_fuzzy(system_prompt)
    _, more_prompt_content = file_tool.get_file_content_fuzzy(more_prompt)
    if more_prompt_content:
        sys_prompt_content += more_prompt_content

    llm_model = LLMModel()
    if need_stdout:
        llm_model.content_senders.append(ContentStdout())
    llm_model.max_tokens = max(3000, max_tokens, llm_model.max_tokens)
    if temperature is not None:
        llm_model.temperature = temperature

    prompt_args = (sys_prompt_content or "You are a helpful assistant.",)
    prompt_kwargs = {} if load_startup_context else {"load_startup_context": False}
    prompt_ctl = PromptBase(*prompt_args, **prompt_kwargs)
    if messages_from_session:
        prompt_ctl.messages = func_formatter_messages(messages_from_session) if func_formatter_messages else messages_from_session
        if message:
            prompt_ctl.add_user_message(message, need_print=need_print_message)
    else:
        prompt_ctl.new_session(message, need_print_message=need_print_message)

    llm_chat = LLMChat(
        prompt_ctl,
        llm_model,
    )
    if message:
        llm_chat.first_message = message

    # record project workspace used for this startup
    record_project_history(session_id)

    return llm_chat
