"""Idle-wakeup acceptance scenarios for a pending injected message.

Author: DawsonLin
"""

from pytest_bdd import scenarios

from tests.bdd.steps.btw_idle_wakeup_steps import *  # noqa: F403

scenarios("features/btw_idle_wakeup.feature")
