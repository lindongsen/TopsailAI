"""Declaration for the Agent-loop turn-completion Hook Point. Author: DawsonLin."""

from topsailai.hooks.contracts import EventDefinition
from topsailai.hooks.hook_point_catalog import HookPointDeclaration

NAME = "hook__aibase__before__finish_task"
POINT = HookPointDeclaration(
    name=NAME,
    definition=EventDefinition(
        name=NAME, major_version=1,
        payload_schema={
            "type": "object",
            "properties": {
                "final_answer_present": {"type": "boolean"},
                "final_answer_length": {"type": "integer"},
            },
            "required": ["final_answer_present", "final_answer_length"],
        },
        payload_limit_bytes=128,
    ),
    phase="before", mode="sync", owner="tools.collaboration_tool",
    failure_policy="report", latency_budget_ms=1_000,
)

__all__ = ["NAME", "POINT"]
