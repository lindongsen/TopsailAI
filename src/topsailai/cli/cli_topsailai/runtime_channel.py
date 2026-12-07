"""Decide which transport a runtime message delivery should use.

Author: DawsonLin

A runtime message has two transports and they are not interchangeable:

* the session FIFO (``{session}.{pid}.session.pipe``) is a live input channel.
  It is created lazily by the agent's input reader and is held open only while
  that reader waits, so a line written to it is consumed by an agent that is
  waiting for input.
* the agent2llm injection file
  (``{session}.{pid}.session.agent2llm_inject_messages.jsonl``) is a durable
  queue. Appending to it succeeds whether or not anyone is reading, and the
  agent picks the message up on its next turn.

``runtime send`` used to always choose the FIFO. That is correct for an agent
that is waiting and wrong for one that is working: a busy agent holds no
descriptor on its own pipe, so the write either blocks until the transport
budget expires or lands in a pipe nobody reads yet. The message the caller
meant to leave is then lost to a transport with no reader.

This module owns that decision so the executor stays readable and the rule can
be tested on its own. It observes two independent facts and treats either one
as "busy":

* the agent is alive but does not hold its own input pipe, and
* the session lock reports ``processing``.

The first fact is the one that tracks "working" on every host. The second is
owned by the existing ``topsailai_session_status`` command and is only
meaningful when ``TOPSAILAI_ENABLE_SESSION_LOCK=1``, which defaults to ``0``;
it is consulted as a second opinion, never as the sole rule.

Neither fact is re-derived here. The pipe probe is the existing
:func:`cli_topsailai.log_files.is_process_holding_file`, and the lock state is
the existing :func:`cli_topsailai.workspace_session_status.query_session_status`
command, because a second implementation of either would be a second source of
truth that can disagree with the one the rest of the project reports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

#: Deliver through the session FIFO. This is the transport a waiting agent
#: consumes, and it is what every caller that does not want a decision gets.
CHANNEL_PIPE = "pipe"

#: Deliver through the agent2llm injection file. This is the transport a busy
#: agent still reads, on its next turn.
CHANNEL_INJECTION = "injection"

#: Ask the observed state which transport fits. This is the default policy.
CHANNEL_AUTO = "auto"

#: Every accepted policy value, declared once so the request validator and this
#: module cannot drift apart.
CHANNEL_POLICIES = (CHANNEL_AUTO, CHANNEL_PIPE)

#: The lock state that means a task currently holds the session.
STATUS_PROCESSING = "processing"

#: The lock state that means the session is free.
STATUS_IDLE = "idle"

#: Reason codes published with the decision. They are stable vocabulary, not
#: prose, so a caller can branch on them.
REASON_FORCED_PIPE = "forced_pipe"
REASON_FORCED_BTW = "forced_btw"
REASON_PIPE_WAITING = "pipe_waiting"
REASON_PIPE_BUSY = "pipe_not_held"
REASON_LOCK_PROCESSING = "lock_processing"
REASON_LOCK_UNAVAILABLE = "lock_unavailable"
REASON_PIPE_UNOBSERVABLE = "pipe_unobservable"


@dataclass(frozen=True)
class ChannelDecision:
    """Record the chosen transport and the observed facts behind it.

    The decision is published rather than implied, so a caller can tell which
    transport ran and why without guessing from the delivery state alone.
    """

    channel: str
    reason: str
    #: The lock state observed for this session, or ``None`` when it was not
    #: observed. ``None`` is not the same as ``idle``.
    session_status: Optional[str] = None


def _pipe_held(pipe_probe: Callable[[int, str], bool], pid: int,
               pipe_path: str) -> Optional[bool]:
    """Ask the existing probe whether *pid* holds *pipe_path* open.

    Returns ``None`` when the probe cannot answer, which is deliberately not
    ``False``: an unobservable descriptor is not evidence that the agent is
    working, and treating it as one would reroute a message to a durable file
    on a guess. The caller falls back to the lock state instead, so a probe
    failure degrades to the second opinion rather than choosing a transport.
    """
    try:
        return bool(pipe_probe(pid, pipe_path))
    except Exception:
        return None


def _lock_status(lock_query: Callable[[str], Dict[str, Any]],
                 session_id: str) -> Optional[str]:
    """Read the lock state through the existing command, never re-deriving it.

    Returns ``None`` when the state is unknown. Unknown is deliberately not
    ``idle``: the caller treats it as "no second opinion available" and keeps
    the transport the pipe probe already proved usable.
    """
    try:
        record = lock_query(session_id)
    except Exception:
        # One unusable answer must not abort a delivery that would otherwise
        # work, so the failure is reported as an absent observation.
        return None
    if not isinstance(record, dict):
        return None
    status = record.get("status")
    return status if status in (STATUS_PROCESSING, STATUS_IDLE) else None


def select_channel(
    *,
    pid: int,
    pipe_path: str,
    session_id: str,
    pipe_probe: Callable[[int, str], bool],
    lock_query: Optional[Callable[[str], Dict[str, Any]]] = None,
) -> ChannelDecision:
    """Choose the transport for one verified target.

    Observation order is chosen to bound cost. The pipe probe is a ``/proc``
    scan and answers "not held" immediately when the pipe file does not exist,
    so it runs first. When it reports the agent is not holding the pipe, the
    agent is busy and no child process is needed at all. The lock command is
    consulted only when the pipe is held, which is the idle case, so the extra
    subprocess is paid exactly once per idle delivery and never per busy one.

    Args:
        pid: The verified process ID of the target.
        pipe_path: The absolute path of that process's session pipe.
        session_id: The on-disk session identity the lock command resolves.
        pipe_probe: Seam replacing the descriptor probe.
        lock_query: Seam replacing the lock-state command.

    Returns:
        The chosen channel with the reason and the observed lock state.
    """
    if lock_query is None:
        from cli_topsailai.workspace_session_status import query_session_status

        lock_query = query_session_status

    held = _pipe_held(pipe_probe, pid, pipe_path)
    if held is False:
        # The agent is alive (the target was revalidated moments ago) but holds
        # no descriptor on its own input pipe, so it is working rather than
        # waiting. The injection file is the transport it will actually read.
        return ChannelDecision(CHANNEL_INJECTION, REASON_PIPE_BUSY)

    status = _lock_status(lock_query, session_id)
    if status == STATUS_PROCESSING:
        # The pipe is held, so the FIFO is usable, but a task currently holds
        # the session. Leaving the message in the durable queue keeps it for
        # the turn that owns the session instead of interleaving it into a
        # running task's input.
        return ChannelDecision(CHANNEL_INJECTION, REASON_LOCK_PROCESSING, status)
    if held is None:
        # The probe could not answer and the lock gave no second opinion. An
        # unobservable descriptor is not evidence of a working agent, so the
        # transport that was always used is kept and the reason says why.
        return ChannelDecision(CHANNEL_PIPE, REASON_PIPE_UNOBSERVABLE, status)
    if status is None:
        # The lock state is unknown and the pipe is held. The pipe already
        # proved this transport is consumable, so an unobservable second
        # opinion must not block a delivery that would otherwise work.
        return ChannelDecision(CHANNEL_PIPE, REASON_LOCK_UNAVAILABLE)
    return ChannelDecision(CHANNEL_PIPE, REASON_PIPE_WAITING, status)