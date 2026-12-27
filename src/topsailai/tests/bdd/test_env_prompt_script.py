"""Gherkin bindings for the command-produced environment prompt fragment."""

from pytest_bdd import scenarios

from tests.bdd.steps.env_prompt_script_steps import *  # noqa: F403


scenarios("features/env_prompt_script.feature")
