"""Behavior tests for the control-channel stop action. Author: DawsonLin."""

from pytest_bdd import scenarios

from tests.bdd.steps.control_stop_steps import *  # noqa: F403

scenarios("features/control_stop.feature")
