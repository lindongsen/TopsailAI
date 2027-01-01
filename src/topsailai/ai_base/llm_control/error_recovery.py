"""Request-local recovery state for LLM errors that can retry after injection.

Some LLM failures are content verdicts rather than transport faults: the
provider answered, but the answer is unusable. Retrying the identical request
reproduces the same verdict, so the request must first be nudged with one
additional message. This module owns that state for exactly one ``chat()``
request.

The mechanism is keyed by error category, not by one exception class, so a new
failure scenario is a table entry in
``configuration.LLM_ERROR_RECOVERY_CATEGORIES`` rather than a new code path.
"""

from __future__ import annotations

import contextvars
import functools
from dataclasses import dataclass, field
from typing import Optional

from topsailai.ai_base.constants import ROLE_USER
from topsailai.ai_base.llm_control.configuration import (
    LLM_ERROR_RECOVERY_DEFAULT_MESSAGE,
    get_llm_error_recovery_config,
)
from topsailai.utils.print_tool import print_warning


@dataclass
class ErrorRecoveryBudget:
    """Injection budget of one error category inside one request."""

    enabled: bool = False
    message: str = LLM_ERROR_RECOVERY_DEFAULT_MESSAGE
    max_times: int = 1
    used: int = 0


@dataclass
class LLMErrorRecoveryState:
    """Track one request's live messages and per-category injection budgets."""

    messages: list
    operation_id: str = ""
    budgets: dict = field(default_factory=dict)
    injected_messages: list | None = None

    def __post_init__(self) -> None:
        """Create an owned list of messages that must be removed at request exit."""
        if self.injected_messages is None:
            self.injected_messages = []


_active_llm_error_recovery = contextvars.ContextVar(
    "topsailai_llm_error_recovery", default=None
)


def current_llm_error_recovery() -> Optional[LLMErrorRecoveryState]:
    """Return the recovery state active in this execution context."""
    return _active_llm_error_recovery.get()


def bind_llm_error_operation(operation_id: str) -> None:
    """Bind the active recovery state to one LLM request operation."""
    state = current_llm_error_recovery()
    if state is not None:
        state.operation_id = operation_id or ""


def budget_for(category: str) -> Optional[ErrorRecoveryBudget]:
    """Return the configured budget of one category, or ``None`` when disabled.

    ``None`` means the category cannot recover: it is unregistered, the switch
    is off, or the request is not bound to a recovery state.
    """
    state = current_llm_error_recovery()
    if state is None:
        return None
    budget = state.budgets.get(category)
    if budget is None:
        enabled, message, max_times = get_llm_error_recovery_config(category)
        budget = ErrorRecoveryBudget(
            enabled=enabled, message=message, max_times=max_times
        )
        state.budgets[category] = budget
    if not budget.enabled:
        return None
    return budget


def observe_error(operation_id: str, error_category: str) -> bool:
    """Inject one recovery message when this category still has budget.

    Returns ``True`` when a message was appended, meaning the caller may ask
    for one more attempt. Returns ``False`` when the category is disabled, the
    operation does not match, or the budget is already spent, so a repeated
    failure never injects again and the loop cannot spin.
    """
    state = current_llm_error_recovery()
    if state is None or state.operation_id != operation_id:
        return False
    budget = budget_for(error_category)
    if budget is None or budget.used >= budget.max_times:
        return False
    message = {"role": ROLE_USER, "content": budget.message}
    state.messages.append(message)
    state.injected_messages.append(message)
    budget.used += 1
    print_warning(
        "Injected a temporary LLM recovery message after "
        f"{error_category} (injection {budget.used} of {budget.max_times})."
    )
    return True


def remove_injected_messages() -> None:
    """Remove only messages owned by this recovery context, by identity."""
    state = current_llm_error_recovery()
    if state is None:
        return
    owned_ids = {id(message) for message in state.injected_messages}
    state.messages[:] = [
        message for message in state.messages if id(message) not in owned_ids
    ]


def track_llm_error_recovery(method):
    """Keep recovery state for exactly one complete ``chat()`` request."""

    @functools.wraps(method)
    def wrapper(self, messages, *args, **kwargs):
        state = LLMErrorRecoveryState(messages=messages)
        token = _active_llm_error_recovery.set(state)
        try:
            return method(self, messages, *args, **kwargs)
        finally:
            remove_injected_messages()
            _active_llm_error_recovery.reset(token)

    return wrapper


__all__ = [
    "ErrorRecoveryBudget",
    "LLMErrorRecoveryState",
    "bind_llm_error_operation",
    "budget_for",
    "current_llm_error_recovery",
    "observe_error",
    "remove_injected_messages",
    "track_llm_error_recovery",
]