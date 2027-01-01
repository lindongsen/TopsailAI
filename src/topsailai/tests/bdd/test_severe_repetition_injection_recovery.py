"""Gherkin bindings for bounded severe-repetition injection recovery.

Author: DawsonLin
"""

from pytest_bdd import scenarios

from tests.bdd.steps.severe_repetition_injection_recovery_steps import *  # noqa: F403

scenarios("features/severe_repetition_injection_recovery.feature")
