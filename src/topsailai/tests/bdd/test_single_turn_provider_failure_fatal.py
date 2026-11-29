"""Turn-budget fatality acceptance scenarios. Author: DawsonLin."""

from pytest_bdd import scenarios

from tests.bdd.steps.single_turn_provider_failure_fatal_steps import *  # noqa: F403

scenarios("features/single_turn_provider_failure_fatal.feature")
