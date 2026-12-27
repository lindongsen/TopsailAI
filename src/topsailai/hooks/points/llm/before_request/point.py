"""Final provider-request before declaration. Author: DawsonLin."""

from topsailai.hooks.contracts import EventDefinition
from topsailai.hooks.hook_point_catalog import HookPointDeclaration

NAME = "hook__llm__before__request"

POINT = HookPointDeclaration(
    name=NAME,
    definition=EventDefinition(
        name=NAME,
        major_version=1,
        payload_schema={"type": "object", "properties": {}, "required": []},
        payload_limit_bytes=8192,
    ),
    phase="before",
    mode="sync",
    owner="ai_base.llm_request",
    failure_policy="report",
    latency_budget_ms=1_000,
)

__all__ = ["NAME", "POINT"]
