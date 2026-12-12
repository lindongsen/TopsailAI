"""Shared configuration for tool parameter-coercion behavior tests.

This suite is independent from ``cli/tests/bdd``: it calls tool functions in-process
instead of driving the CLI, and it registers its own step modules so that the two
suites never share step definitions.
"""

from pathlib import Path

import pytest

from tests.bdd.temp_storage import BDDTempStorage


def pytest_configure(config):
    """Register markers used by the behavior test suites."""
    config.addinivalue_line("markers", "bdd: Gherkin behavior test")
    config.addinivalue_line(
        "markers",
        "packaged: requires a real compiled package tree produced by the build",
    )
    config.addinivalue_line(
        "markers",
        "wip: scenario pinned to a known source defect, expected to fail",
    )
    config.addinivalue_line(
        "markers",
        "slow: long-running acceptance scenario excluded from the default BDD target",
    )
    config.addinivalue_line(
        "markers",
        "requires_pnut: scenario asserts a kernel boundary, so it needs the confinement binary",
    )


pytest_plugins = [
    "tests.bdd.steps.compiled_module_discovery_steps",
    "tests.bdd.steps.exec_cmd_process_lifecycle_steps",
    "tests.bdd.steps.tool_param_cmd_git_file_steps",
    "tests.bdd.steps.tool_param_remote_steps",
    "tests.bdd.steps.tool_param_human_guard_steps",
    "tests.bdd.steps.user_md_loading_steps",
    "tests.bdd.steps.tool_calls_normalization_steps",
    "tests.bdd.steps.process_confinement_steps",
]


@pytest.fixture
def bdd_temp_storage() -> BDDTempStorage:
    """Provide scenario-owned storage rooted below the workspace ``.tmp`` folder."""
    storage = BDDTempStorage()
    yield storage
    storage.cleanup()


@pytest.fixture
def bdd_tmp_path(bdd_temp_storage: BDDTempStorage) -> Path:
    """Provide one scenario directory for harnesses that need a pathlib path."""
    return bdd_temp_storage.create_directory("scenario-")


def pytest_collection_modifyitems(config, items):
    """Turn the ``wip`` tag into a non-strict xfail so defects stay visible.

    A ``requires_pnut`` scenario asserts a kernel boundary, so it cannot pass
    honestly when the confinement binary is absent: the helper aborts before any
    boundary exists. Skipping with a stated reason keeps the gap visible instead
    of letting the scenario pass on an empty stdout.
    """
    from tests.bdd.steps.process_confinement_steps import find_pnut

    pnut_missing = find_pnut() is None
    for item in items:
        if item.get_closest_marker("wip") is not None:
            item.add_marker(pytest.mark.xfail(reason="known tool parameter defect", strict=False))
        if pnut_missing and item.get_closest_marker("requires_pnut") is not None:
            item.add_marker(
                pytest.mark.skip(
                    reason="the confinement binary is not installed, so no boundary can be asserted",
                )
            )
