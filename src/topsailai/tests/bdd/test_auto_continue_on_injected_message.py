"""Auto-continue on a pending injected message acceptance scenarios.

Author: DawsonLin
"""

from pytest_bdd import scenarios

from tests.bdd.steps.auto_continue_on_injected_message_steps import *  # noqa: F403

scenarios("features/auto_continue_on_injected_message.feature")
