"""Gherkin bindings for the last-user-message retention switch."""

from pytest_bdd import scenarios

from tests.bdd.steps.summary_last_user_retention_steps import *  # noqa: F403


scenarios("features/summary_last_user_retention.feature")