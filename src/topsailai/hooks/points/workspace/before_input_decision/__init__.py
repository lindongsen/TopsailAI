"""Before human-decision prompt declaration.

Author: DawsonLin
"""

from topsailai.hooks.points.workspace.before_input_decision.point import NAME, POINT

__all__ = ["NAME", "POINT"]


def hook__workspace__before__input_decision(**payload):
    """Invoke this public point without a caller-owned executor or observer."""
    from topsailai.hooks import invoke_hook_point

    return invoke_hook_point(NAME, **payload)


__all__.append("hook__workspace__before__input_decision")
