"""Tool execution success declaration. Author: DawsonLin.

The direct-entry path never calls ``validate_payload``; the payload builder emits
a tuple for ``argument_keys`` and can emit null for ``tool_name`` and
``argument_count``, neither of which the schema subset can express. This
declaration is therefore metadata only: it documents the payload shape and
bounds the branch without claiming the builder output validates against it.
"""

from topsailai.hooks.contracts import EventDefinition
from topsailai.hooks.hook_point_catalog import HookPointDeclaration

NAME = "hook__aibase__after__tool_execute"

PROPERTIES = {
    "tool_name": {"type": "string"},
    "argument_count": {"type": "integer"},
    "argument_keys": {"type": "array", "items": {"type": "string"}},
    "argument_values": {"type": "object"},
    "duration_sec": {"type": "number"},
}

POINT = HookPointDeclaration(
    name=NAME,
    definition=EventDefinition(
        name=NAME, major_version=1,
        payload_schema={
            "type": "object", "properties": PROPERTIES,
            "required": list(PROPERTIES),
        },
        payload_limit_bytes=65_536,
    ),
    phase="success", mode="sync", owner="ai_base.tool_execute",
    failure_policy="report", latency_budget_ms=1_000,
)

__all__ = ["NAME", "POINT"]
