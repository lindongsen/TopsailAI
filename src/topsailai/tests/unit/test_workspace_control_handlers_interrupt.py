"""
Unit tests for control-channel interrupt handlers.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-08-04
Purpose: Verify hard, soft, and clear interrupt handlers
"""

import json
from datetime import datetime

from topsailai.workspace.control_channel.protocol import ControlContext, ControlRequest
from topsailai.workspace.control_handlers.interrupt import (
    ClearInterruptHandler,
    HardInterruptHandler,
    SoftInterruptHandler,
)


def test_hard_interrupt_writes_flag(tmp_path):
    """Hard interrupt writes the target flag and returns the request id."""
    context = ControlContext(session_id="session", pid=123, task_folder=str(tmp_path))
    response = HardInterruptHandler().handle(
        ControlRequest(request_id="hard-1", action="hard_interrupt"),
        context,
    )

    assert response.status == "ok"
    assert response.request_id == "hard-1"
    assert (tmp_path / "session.123.session.agent2llm_interrupt.flag").read_text() == "1"


def test_soft_interrupt_appends_jsonl_message(tmp_path):
    """Soft interrupt appends a consumable Agent2LLM message."""
    context = ControlContext(session_id="session", pid=123, task_folder=str(tmp_path))
    before = datetime.now().astimezone()
    response = SoftInterruptHandler().handle(
        ControlRequest(
            request_id="soft-1",
            action="soft_interrupt",
            payload={"message": "summarize now"},
        ),
        context,
    )
    after = datetime.now().astimezone()

    assert response.status == "ok"
    records = (tmp_path / "session.123.session.agent2llm_inject_messages.jsonl").read_text().splitlines()
    assert len(records) == 1
    record = json.loads(records[0])
    assert record["content"] == "summarize now"
    timestamp = datetime.fromisoformat(record["ts"])
    assert timestamp.tzinfo is not None
    assert timestamp.utcoffset() is not None
    assert before <= timestamp <= after


def test_clear_interrupt_removes_flag(tmp_path):
    """Clear interrupt removes an existing flag."""
    flag_path = tmp_path / "session.123.session.agent2llm_interrupt.flag"
    flag_path.write_text("1")
    context = ControlContext(session_id="session", pid=123, task_folder=str(tmp_path))

    response = ClearInterruptHandler().handle(
        ControlRequest(request_id="clear-1", action="clear_interrupt"),
        context,
    )

    assert response.status == "ok"
    assert response.result["removed"] is True
    assert not flag_path.exists()


def test_interrupt_handler_preserves_request_id_on_validation_error(tmp_path):
    """Validation failures must remain correlated to the original request."""
    response = HardInterruptHandler().handle(
        ControlRequest(request_id="bad-1", action="hard_interrupt"),
        ControlContext(pid=123, task_folder=str(tmp_path)),
    )

    assert response.status == "ok"
    assert response.request_id == "bad-1"
    assert response.result["session_id"] == "topsailai"


def test_hard_interrupt_logs_the_caller(tmp_path, caplog):
    """A hard interrupt must name the caller so the request is attributable."""
    import logging

    context = ControlContext(
        session_id="session",
        pid=123,
        task_folder=str(tmp_path),
        caller_pid=98765,
        caller_uid=1000,
    )
    with caplog.at_level(logging.WARNING):
        HardInterruptHandler().handle(
            ControlRequest(request_id="hard-caller", action="hard_interrupt"),
            context,
        )

    assert "hard interrupt flag written for session=session pid=123" in caplog.text
    assert "caller=pid=98765 uid=1000" in caplog.text


def test_soft_interrupt_logs_the_caller(tmp_path, caplog):
    """A soft interrupt must name the caller as well."""
    import logging

    context = ControlContext(
        session_id="session",
        pid=123,
        task_folder=str(tmp_path),
        caller_pid=98765,
        caller_uid=1000,
    )
    with caplog.at_level(logging.WARNING):
        SoftInterruptHandler().handle(
            ControlRequest(request_id="soft-caller", action="soft_interrupt"),
            context,
        )

    assert "soft interrupt message appended for session=session pid=123" in caplog.text
    assert "caller=pid=98765 uid=1000" in caplog.text


def test_clear_interrupt_logs_the_caller(tmp_path, caplog):
    """Clearing a hard-interrupt flag must name the caller too."""
    import logging

    context = ControlContext(
        session_id="session",
        pid=123,
        task_folder=str(tmp_path),
        caller_pid=98765,
        caller_uid=1000,
    )
    HardInterruptHandler().handle(
        ControlRequest(request_id="hard-make", action="hard_interrupt"),
        context,
    )
    with caplog.at_level(logging.WARNING):
        ClearInterruptHandler().handle(
            ControlRequest(request_id="clear-caller", action="clear_interrupt"),
            context,
        )

    assert "hard interrupt flag cleared for session=session pid=123" in caplog.text
    assert "caller=pid=98765 uid=1000" in caplog.text


def test_interrupt_without_caller_identity_logs_unknown(tmp_path, caplog):
    """An unattributable interrupt must say unknown instead of omitting the field."""
    import logging

    context = ControlContext(session_id="session", pid=123, task_folder=str(tmp_path))
    with caplog.at_level(logging.WARNING):
        HardInterruptHandler().handle(
            ControlRequest(request_id="hard-unknown", action="hard_interrupt"),
            context,
        )

    assert "caller=unknown" in caplog.text


def test_interrupt_caller_identity_is_not_added_to_the_result_payload(tmp_path):
    """Attribution belongs in the log; the interrupt response contract is unchanged."""
    context = ControlContext(
        session_id="session",
        pid=123,
        task_folder=str(tmp_path),
        caller_pid=98765,
        caller_uid=1000,
    )
    response = HardInterruptHandler().handle(
        ControlRequest(request_id="hard-payload", action="hard_interrupt"),
        context,
    )

    assert "caller_pid" not in response.result
    assert "caller_uid" not in response.result
