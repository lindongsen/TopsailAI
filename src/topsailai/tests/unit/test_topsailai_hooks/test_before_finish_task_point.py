"""Agent-loop turn-completion Hook Point declaration and payload tests.

Author: DawsonLin
"""

import json
from pathlib import Path

import pytest

import topsailai.hooks as hooks
from topsailai.hooks.hook_point_catalog import HookPointCatalog
from topsailai.hooks.points.aibase.before_finish_task import (
    hook__aibase__before__finish_task as finish_hook,
)
from topsailai.hooks.points.aibase.before_finish_task.point import (
    NAME as FINISH_NAME,
    POINT as FINISH_POINT,
)
from topsailai.hooks.points.aibase.before_finish_task.payloads import (
    build_payload as build_finish,
)
from topsailai.tools.collaboration_tool import finish_task_by_loop

POINTS_ROOT = Path(hooks.__file__).parent / "points" / "aibase"


@pytest.fixture(autouse=True)
def isolated_points():
    """Restore the process-wide point snapshot around every test."""
    hooks.initialize_hook_points({})
    yield
    hooks.initialize_hook_points({})


def test_declaration_validates_and_joins_one_catalog():
    """The point satisfies the declaration contract as a before observation."""
    catalog = HookPointCatalog((FINISH_POINT,))
    assert len(catalog.declarations) == 1
    assert FINISH_POINT.phase == "before"
    assert FINISH_POINT.mode == "sync"
    assert FINISH_POINT.owner == "tools.collaboration_tool"
    assert FINISH_POINT.failure_policy == "report"


def test_declared_name_matches_directory_layout():
    """The name segments must resolve to the on-disk point directory."""
    assert FINISH_NAME == "hook__aibase__before__finish_task"
    assert FINISH_POINT.definition.name == FINISH_NAME
    assert (POINTS_ROOT / "before_finish_task").is_dir()


@pytest.mark.parametrize("answer,expected", [
    ("hello world", {"final_answer_present": True, "final_answer_length": 11}),
    ("", {"final_answer_present": False, "final_answer_length": 0}),
    (None, {"final_answer_present": False, "final_answer_length": 0}),
    (12345, {"final_answer_present": False, "final_answer_length": 0}),
])
def test_payload_builder_reports_bounded_metadata(answer, expected):
    """The payload carries shape only, never the answer text."""
    assert build_finish(final_answer=answer) == expected


def test_payload_never_contains_the_answer_text():
    """A secret answer must not leak into the observed payload."""
    secret = "token=super-secret-value"
    payload = build_finish(final_answer=secret)
    assert secret not in json.dumps(payload)
    assert set(payload) == {"final_answer_present", "final_answer_length"}


def test_bundled_invocation_succeeds_without_configured_resources():
    """An empty configuration still yields one successful terminal handler."""
    result = finish_hook(**build_finish(final_answer="abc"))
    assert result.status == "success"
    assert [handler.handler.name for handler in result.handlers] == ["hook_script"]


def test_configured_module_receives_the_detached_payload(tmp_path):
    """A configured Module observes exactly the declared payload keys."""
    module_path = tmp_path / "capture.py"
    seen_path = tmp_path / "seen.txt"
    module_path.write_text(
        "def main(**payload):\n"
        f"    open({str(seen_path)!r}, 'w').write(repr(sorted(payload.items())))\n"
        "    return None\n",
        encoding="utf-8",
    )
    hooks.initialize_hook_points({FINISH_NAME: {"modules": [str(module_path)]}})

    result = finish_hook(**build_finish(final_answer="abcd"))

    assert result.status == "success"
    assert [handler.handler.name for handler in result.handlers] == [
        "capture.py", "hook_script",
    ]
    assert seen_path.read_text(encoding="utf-8") == (
        "[('final_answer_length', 4), ('final_answer_present', True)]"
    )


def test_loop_finish_dispatches_the_hook_and_returns_the_answer(monkeypatch):
    """The business function observes the point and returns the answer as-is."""
    calls = []
    monkeypatch.setattr(
        "topsailai.hooks.points.aibase.before_finish_task.hook__aibase__before__finish_task",
        lambda **payload: calls.append(payload),
    )

    assert finish_task_by_loop("final answer") == "final answer"
    assert calls == [{"final_answer_present": True, "final_answer_length": 12}]


def test_hook_failure_cannot_change_or_block_completion(monkeypatch):
    """A raising Hook is isolated, so the answer and completion stay intact."""
    def explode(**payload):
        raise RuntimeError("hook exploded")

    monkeypatch.setattr(
        "topsailai.hooks.points.aibase.before_finish_task.hook__aibase__before__finish_task",
        explode,
    )

    assert finish_task_by_loop("still returned") == "still returned"


def test_hook_report_is_ignored_even_when_unavailable(monkeypatch):
    """An unavailable report must not be interpreted as a business result."""
    monkeypatch.setattr(
        "topsailai.hooks.points.aibase.before_finish_task.hook__aibase__before__finish_task",
        lambda **payload: None,
    )

    assert finish_task_by_loop("answer") == "answer"
