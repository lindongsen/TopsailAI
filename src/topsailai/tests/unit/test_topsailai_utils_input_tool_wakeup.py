"""Tests for the idle wakeup and typing-status channel in ``input_tool``.

Author: DawsonLin

Two invocation shapes matter and both are reproduced here:

* ``_drain_status`` is called on a **non-blocking** descriptor, because
  ``input_from_pipe`` sets that mode before the loop starts. Calling it on a
  blocking descriptor hangs, so the tests configure the mode exactly as
  production does instead of relying on the default.
* The status pipe is created inside ``input_from_pipe``, so these tests patch
  ``os.pipe`` to hand the descriptor pair to the test. That keeps the production
  call shape unchanged while letting a test act as the terminal helper and
  report a typing state at an exact moment.

Every wait test drives a real FIFO, because the wakeup decision depends on
``select()`` reporting which descriptors are ready. A mock of ``select`` would
assert the code's own arithmetic instead of the behaviour that matters.

The propagation tests drive the real ``workspace.input_tool`` helpers, which
read the pipe path and the timeout from ``env_tool`` rather than from a
parameter. Only those two lookups are replaced, so the forwarding under test
runs unchanged.
"""

from __future__ import annotations
import os
import threading
import time
from contextlib import suppress
from unittest.mock import patch

import pytest

from topsailai.utils import input_tool
from topsailai.workspace import input_tool as workspace_input_tool


def _write_after_delay(pipe_path: str, content: bytes, delay: float = 0.05):
    """Open the FIFO after a short delay and write ``content``."""

    def writer():
        time.sleep(delay)
        with open(pipe_path, "wb") as fifo:
            fifo.write(content)

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    return thread


def _status_pair() -> tuple[int, int]:
    """Create a status descriptor pair in the mode production uses."""
    read_fd, write_fd = os.pipe()
    input_tool._set_nonblocking(read_fd)
    return read_fd, write_fd


def _call_bounded(func, limit: float = 3.0):
    """Run ``func`` in a worker thread and fail instead of hanging.

    Every wait test passes ``timeout=None``, which is the production default.
    Without a bound, a missing guard makes the suite hang rather than fail, and
    a hanging control proves nothing: it never reports which behaviour broke.
    The exception is re-raised in the caller's thread so ``pytest.raises`` still
    observes it.
    """
    outcome = {}

    def runner():
        try:
            outcome["value"] = func()
        except BaseException as exc:  # re-raised below, in the test thread
            outcome["error"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join(timeout=limit)
    if thread.is_alive():
        raise AssertionError(
            f"the call did not return within {limit}s; a guard that should "
            "have handed control back is missing"
        )
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


class TestDrainStatus:
    """The status drain must report the newest byte and the EOF condition."""

    def test_returns_newest_byte_of_a_backlog(self):
        """A late poll finds several reports queued; only the last is current.

        Keeping an older byte would leave the typing state one or more ticks
        behind, which is exactly the staleness the per-tick report exists to
        avoid.
        """
        read_fd, write_fd = _status_pair()
        try:
            os.write(write_fd, b"101")
            newest, eof = input_tool._drain_status(read_fd)
            assert newest == b"1", f"expected the newest byte, got {newest!r}"
            assert eof is False
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_drains_every_pending_byte(self):
        """One drain must empty the pipe, not consume a single byte.

        Reading one byte per poll leaves a backlog that grows with every tick
        while the observed state stays stale.
        """
        read_fd, write_fd = _status_pair()
        try:
            os.write(write_fd, b"0" * 500)
            os.write(write_fd, b"1")
            newest, eof = input_tool._drain_status(read_fd)
            assert newest == b"1"
            assert eof is False
            # A second drain must find nothing, which proves the first emptied
            # the pipe rather than leaving a remainder behind.
            again, eof_again = input_tool._drain_status(read_fd)
            assert again is None, f"drain left {again!r} behind"
            assert eof_again is False
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_reports_nothing_when_no_byte_is_pending(self):
        """An empty pipe must not be mistaken for a state report."""
        read_fd, write_fd = _status_pair()
        try:
            newest, eof = input_tool._drain_status(read_fd)
            assert newest is None
            assert eof is False
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_reports_eof_when_the_writer_closed(self):
        """A closed writer means the helper exited and must be reported."""
        read_fd, write_fd = _status_pair()
        try:
            os.write(write_fd, b"1")
            os.close(write_fd)
            newest, eof = input_tool._drain_status(read_fd)
            assert newest == b"1", "the final report must still be delivered"
            assert eof is True, "a closed writer must be reported as EOF"
        finally:
            os.close(read_fd)

    def test_reports_eof_after_a_final_report(self):
        """A drain can read a last report and hit EOF in the same call.

        Both facts must reach the caller: the byte updates the state and the EOF
        tells the caller to stop watching the descriptor.
        """
        read_fd, write_fd = _status_pair()
        try:
            os.write(write_fd, b"0")
            os.close(write_fd)
            newest, eof = input_tool._drain_status(read_fd)
            assert newest == b"0"
            assert eof is True
        finally:
            os.close(read_fd)


class TestIdleWakeup:
    """The wakeup must fire only when no input arrived and nobody is typing."""

    def test_wakeup_raises_when_the_callback_reports_work(self, tmp_path):
        """A callback that reports waiting work hands control back."""
        pipe_path = str(tmp_path / "wakeup.pipe")
        calls = []

        def on_idle():
            calls.append(time.monotonic())
            return True

        start = time.monotonic()
        with pytest.raises(input_tool.InputWakeup):
            _call_bounded(
                lambda: input_tool.input_from_pipe(
                    pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
                )
            )
        elapsed = time.monotonic() - start
        assert len(calls) == 1, f"callback ran {len(calls)} times"
        assert elapsed < 1.0, f"wakeup was not prompt ({elapsed:.3f}s)"

    def test_wakeup_is_not_an_eof_error(self):
        """The exception must not be caught by a caller that ends the session.

        Every caller treats ``EOFError`` as "the input channel closed", so a
        wakeup that inherited from it would terminate the session instead of
        continuing it.
        """
        assert not issubclass(input_tool.InputWakeup, EOFError)

    def test_callback_returning_false_keeps_waiting(self, tmp_path):
        """A callback with nothing to report must not interrupt the wait."""
        pipe_path = str(tmp_path / "keep_waiting.pipe")
        calls = []

        def on_idle():
            calls.append(1)
            return False

        writer = _write_after_delay(pipe_path, b"HELLO\n", delay=0.3)
        try:
            result = input_tool.input_from_pipe(
                pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
            )
            assert result == "HELLO"
            assert len(calls) > 1, (
                "the callback must be consulted repeatedly while the wait "
                f"continues, but it ran {len(calls)} time(s)"
            )
        finally:
            writer.join(timeout=2.0)

    def test_message_after_a_wakeup_is_still_delivered(self, tmp_path):
        """A wakeup must not consume or close the input channel.

        The caller may decide not to act on the wakeup and wait again, so the
        FIFO must remain usable afterwards.
        """
        pipe_path = str(tmp_path / "after_wakeup.pipe")
        decisions = [True, False]

        def on_idle():
            return decisions.pop(0) if decisions else False

        writer = _write_after_delay(pipe_path, b"AFTER\n", delay=0.3)
        try:
            with pytest.raises(input_tool.InputWakeup):
                _call_bounded(
                    lambda: input_tool.input_from_pipe(
                        pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
                    )
                )
            result = input_tool.input_from_pipe(
                pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
            )
            assert result == "AFTER"
        finally:
            writer.join(timeout=2.0)

    def test_per_tick_status_reports_do_not_suppress_the_wakeup(self, tmp_path):
        """A helper reporting every tick must not disable the wakeup.

        This is the production shape: the helper's watchdog writes one status
        byte on every tick, so the status descriptor is ready almost always.
        A wakeup decision written as "nothing was ready" therefore never fires,
        and the feature is silently dead while every other test still passes.
        The decision must be "no *input* descriptor was ready".
        """
        pipe_path = str(tmp_path / "per_tick.pipe")
        status_read, status_write = _status_pair()
        calls = []
        stop = threading.Event()

        def on_idle():
            calls.append(1)
            return True

        def helper():
            # Report "idle" on every tick, exactly as the real helper does.
            while not stop.is_set():
                try:
                    os.write(status_write, b"0")
                except OSError:
                    return
                time.sleep(0.02)

        thread = threading.Thread(target=helper, daemon=True)
        thread.start()
        try:
            with patch.object(
                input_tool.os, "pipe", return_value=(status_read, status_write)
            ):
                with pytest.raises(input_tool.InputWakeup):
                    _call_bounded(
                        lambda: input_tool.input_from_pipe(
                            pipe_path,
                            timeout=None,
                            on_idle=on_idle,
                            idle_interval=0.05,
                        )
                    )
            assert len(calls) == 1, f"callback ran {len(calls)} time(s)"
        finally:
            stop.set()
            thread.join(timeout=2.0)
            with suppress(OSError):
                os.close(status_read)
            with suppress(OSError):
                os.close(status_write)

    def test_configured_timeout_wins_over_the_wakeup(self, tmp_path):
        """A caller that asked for one bounded wait must receive TimeoutError.

        Handing control back with a different exception would change that
        caller's contract, so the wakeup decision is disabled whenever a
        deadline exists.
        """
        pipe_path = str(tmp_path / "timeout_wins.pipe")
        calls = []

        def on_idle():
            calls.append(1)
            return True

        start = time.monotonic()
        with pytest.raises(TimeoutError):
            input_tool.input_from_pipe(
                pipe_path, timeout=0.3, on_idle=on_idle, idle_interval=0.05
            )
        elapsed = time.monotonic() - start
        assert calls == [], f"the callback must not run, but it ran {len(calls)} time(s)"
        assert elapsed >= 0.2, f"returned before the timeout ({elapsed:.3f}s)"

    def test_no_callback_keeps_the_original_behaviour(self, tmp_path):
        """Without a callback the wait is unchanged and never raises a wakeup."""
        pipe_path = str(tmp_path / "no_callback.pipe")
        writer = _write_after_delay(pipe_path, b"PLAIN\n")
        try:
            result = input_tool.input_from_pipe(pipe_path, timeout=None)
            assert result == "PLAIN"
        finally:
            writer.join(timeout=2.0)

    def test_half_received_message_disables_the_wakeup(self, tmp_path):
        """A writer mid-message must not be abandoned by a wakeup.

        The pipe branch returns as soon as a complete message is ready, so
        reaching the wakeup decision with accumulated chunks means the payload
        is still arriving. Waking there would start a turn while the rest of the
        message is in flight.
        """
        pipe_path = str(tmp_path / "half_message.pipe")
        calls = []

        def on_idle():
            calls.append(1)
            return True

        def writer():
            time.sleep(0.05)
            fd = os.open(pipe_path, os.O_WRONLY)
            try:
                os.write(fd, b"PARTIAL")
                time.sleep(0.4)
                os.write(fd, b"-REST\n")
            finally:
                os.close(fd)

        thread = threading.Thread(target=writer, daemon=True)
        thread.start()
        try:
            result = input_tool.input_from_pipe(
                pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
            )
            assert result == "PARTIAL-REST", (
                f"the whole message must be delivered, got {result!r}"
            )
            assert calls == [], (
                "a half-received message must disable the wakeup, but the "
                f"callback ran {len(calls)} time(s)"
            )
        finally:
            thread.join(timeout=3.0)


class TestTypingSuppression:
    """The typing state reported by the helper must suppress the wakeup."""

    def test_typing_suppresses_the_wakeup(self, tmp_path):
        """A human mid-line must not be interrupted by a wakeup.

        The helper owns the terminal and the typed text is only delivered on
        Enter, so a wakeup during typing would start a turn while the human is
        still composing a message.
        """
        pipe_path = str(tmp_path / "typing.pipe")
        status_read, status_write = _status_pair()
        calls = []

        def on_idle():
            calls.append(1)
            return True

        # Report "typing" before the wait starts, so the first poll observes it.
        os.write(status_write, b"1")
        writer = _write_after_delay(pipe_path, b"TYPED-LINE\n", delay=0.4)
        try:
            with patch.object(
                input_tool.os, "pipe", return_value=(status_read, status_write)
            ):
                result = input_tool.input_from_pipe(
                    pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
                )
            assert result == "TYPED-LINE"
            assert calls == [], (
                "typing must suppress the wakeup, but the callback ran "
                f"{len(calls)} time(s)"
            )
        finally:
            writer.join(timeout=2.0)
            with suppress(OSError):
                os.close(status_read)
            with suppress(OSError):
                os.close(status_write)

    def test_idle_report_allows_the_wakeup(self, tmp_path):
        """An explicit idle report must let the wakeup run."""
        pipe_path = str(tmp_path / "idle.pipe")
        status_read, status_write = _status_pair()
        calls = []

        def on_idle():
            calls.append(1)
            return True

        os.write(status_write, b"0")
        try:
            with patch.object(
                input_tool.os, "pipe", return_value=(status_read, status_write)
            ):
                with pytest.raises(input_tool.InputWakeup):
                    _call_bounded(
                        lambda: input_tool.input_from_pipe(
                            pipe_path,
                            timeout=None,
                            on_idle=on_idle,
                            idle_interval=0.05,
                        )
                    )
            assert len(calls) == 1, f"callback ran {len(calls)} time(s)"
        finally:
            with suppress(OSError):
                os.close(status_read)
            with suppress(OSError):
                os.close(status_write)

    def test_helper_exit_resets_a_stuck_typing_state(self, tmp_path):
        """A helper that reported typing and then exited must not block forever.

        The helper's last report is no longer evidence once the helper is gone.
        Without the reset the state stays "typing" for the rest of the session
        and the feature is silently disabled.
        """
        pipe_path = str(tmp_path / "helper_exit.pipe")
        status_read, status_write = _status_pair()
        calls = []

        def on_idle():
            calls.append(1)
            return True

        # Report typing, then exit: the parent must observe EOF and recover.
        os.write(status_write, b"1")
        os.close(status_write)
        try:
            with patch.object(
                input_tool.os, "pipe", return_value=(status_read, status_write)
            ):
                with pytest.raises(input_tool.InputWakeup):
                    _call_bounded(
                        lambda: input_tool.input_from_pipe(
                            pipe_path,
                            timeout=None,
                            on_idle=on_idle,
                            idle_interval=0.05,
                        )
                    )
            assert len(calls) == 1, (
                "a helper exit must reset the typing state so the wakeup "
                f"resumes, but the callback ran {len(calls)} time(s)"
            )
        finally:
            with suppress(OSError):
                os.close(status_read)

    def test_closed_status_descriptor_does_not_spin(self, tmp_path):
        """A readable EOF descriptor must be dropped, not polled forever.

        Leaving it in the select set makes ``select()`` return immediately on
        every iteration, which turns the wait into a busy loop.
        """
        pipe_path = str(tmp_path / "no_spin.pipe")
        status_read, status_write = _status_pair()
        os.close(status_write)
        iterations = []

        def on_idle():
            iterations.append(1)
            return False

        writer = _write_after_delay(pipe_path, b"LATE\n", delay=0.3)
        try:
            with patch.object(
                input_tool.os, "pipe", return_value=(status_read, status_write)
            ):
                result = input_tool.input_from_pipe(
                    pipe_path, timeout=None, on_idle=on_idle, idle_interval=0.05
                )
            assert result == "LATE"
            # 0.3s at a 0.05s slice is about 6 polls. A spinning loop would
            # produce thousands, so a generous bound still separates the two.
            assert len(iterations) < 50, (
                "a closed status descriptor must be dropped from the select "
                f"set, but the callback ran {len(iterations)} times"
            )
        finally:
            writer.join(timeout=2.0)
            with suppress(OSError):
                os.close(status_read)


class TestWakeupPropagation:
    """The wakeup must reach the caller through every public input helper."""

    def _patch_pipe_seams(self, pipe_path):
        """Replace only the two lookups the helpers read from ``env_tool``.

        ``input_one_line`` and ``input_multi_line`` take no pipe path and no
        timeout parameter: they read both from ``env_tool``. Replacing those two
        lookups keeps the forwarding under test unchanged, so the assertion
        observes the real call chain rather than a stubbed one.
        """
        return (
            patch.object(
                workspace_input_tool.env_tool,
                "is_input_pipe_enabled",
                return_value=True,
            ),
            patch.object(
                workspace_input_tool.env_tool,
                "get_input_pipe_timeout",
                return_value=None,
            ),
            patch.object(
                workspace_input_tool.env_tool,
                "is_chat_multi_line",
                return_value=False,
            ),
            patch.object(
                workspace_input_tool,
                "_build_pipe_path",
                return_value=pipe_path,
            ),
            patch.object(
                workspace_input_tool,
                "register_cleanup_file",
            ),
            patch.object(
                workspace_input_tool,
                "unregister_cleanup_file",
            ),
        )

    def test_input_one_line_propagates_the_wakeup(self, tmp_path):
        """``input_one_line`` must not swallow the wakeup.

        It catches ``EOFError`` to end the session, so a wakeup that reached
        that handler would be indistinguishable from a closed channel.
        """
        pipe_path = str(tmp_path / "one_line.pipe")

        def on_idle():
            return True

        patches = self._patch_pipe_seams(pipe_path)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            with pytest.raises(input_tool.InputWakeup):
                _call_bounded(
                    lambda: workspace_input_tool.input_one_line(
                        on_idle=on_idle, idle_interval=0.05
                    )
                )

    def test_input_multi_line_propagates_the_wakeup(self, tmp_path):
        """``input_multi_line`` must not swallow the wakeup either."""
        pipe_path = str(tmp_path / "multi_line.pipe")

        def on_idle():
            return True

        patches = self._patch_pipe_seams(pipe_path)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            with pytest.raises(input_tool.InputWakeup):
                _call_bounded(
                    lambda: workspace_input_tool.input_multi_line(
                        on_idle=on_idle, idle_interval=0.05
                    )
                )


class TestConstants:
    """The two module constants encode decisions that must not drift."""

    def test_poll_interval_matches_the_helper_tick(self):
        """The parent must poll at the helper's reporting cadence.

        A shorter slice adds wakeups without new information, and a longer one
        makes the parent observe a change more than one tick late.
        """
        assert input_tool.AUTO_CONTINUE_POLL_INTERVAL_SECONDS == 0.2

    def test_drain_limit_covers_a_full_pipe(self):
        """One drain must be able to empty a full kernel pipe."""
        assert input_tool.STATUS_DRAIN_LIMIT >= 65536


class TestStdoutTerminalWarning:
    """A non-terminal stdout silently disables typing detection, so warn.

    Readline only enters its editing mode when stdout is a terminal, so
    ``readline.get_line_buffer()`` stays empty when stdout is redirected. The
    helper then reports idle on every tick and the wakeup fires while the human
    is typing. Nothing else reports that condition, which is why the spawn path
    warns instead of letting the suppression fail silently.

    The predicate is pinned rather than the real ``sys.stdout``, because
    replacing ``sys.stdout`` would also change where pytest writes and would
    make the assertion depend on the test runner's own redirection.
    """

    def _spawn(self, status_write_fd):
        """Spawn with ``Popen`` replaced, so no real helper process starts.

        The warning is emitted before the helper source is built, so a mocked
        ``Popen`` still exercises the branch under test. The returned read end
        is closed here because the caller owns it.
        """
        with patch.object(input_tool.subprocess, "Popen") as popen:
            proc, read_fd = input_tool._spawn_terminal_input_subprocess(
                "prompt> ", status_write_fd=status_write_fd
            )
        if read_fd is not None:
            os.close(read_fd)
        return proc, popen

    def test_predicate_reports_a_terminal(self):
        """A terminal stdout must be reported as usable."""
        with patch.object(input_tool.sys, "stdout") as stdout:
            stdout.isatty.return_value = True
            assert input_tool._is_stdout_terminal() is True

    def test_predicate_reports_a_redirected_stdout(self):
        """A redirected stdout must be reported as unusable."""
        with patch.object(input_tool.sys, "stdout") as stdout:
            stdout.isatty.return_value = False
            assert input_tool._is_stdout_terminal() is False

    @pytest.mark.parametrize(
        "error",
        [AttributeError("no isatty"), ValueError("closed file"), OSError(9, "bad fd")],
        ids=["no-isatty", "closed-file", "bad-fd"],
    )
    def test_predicate_treats_an_inspection_failure_as_not_a_terminal(self, error):
        """Any failure to inspect stdout must answer "not a terminal".

        The safe answer is the one that warns. Claiming a capability that may
        not exist would restore exactly the silent degradation this guard
        exists to expose.
        """
        with patch.object(input_tool.sys, "stdout") as stdout:
            stdout.isatty.side_effect = error
            assert input_tool._is_stdout_terminal() is False

    def test_warning_is_emitted_when_stdout_is_not_a_terminal(self):
        """The spawn path must warn once when suppression cannot work."""
        status_read_fd, status_write_fd = os.pipe()
        try:
            with patch.object(input_tool, "_is_stdout_terminal", return_value=False):
                with patch.object(input_tool, "print_warning") as warning:
                    self._spawn(status_write_fd)
            warning.assert_called_once()
            message = warning.call_args[0][0]
            assert "stdout is not a terminal" in message
            assert "typing" in message.lower()
        finally:
            os.close(status_read_fd)

    def test_no_warning_when_stdout_is_a_terminal(self):
        """A usable terminal must not produce the warning."""
        status_read_fd, status_write_fd = os.pipe()
        try:
            with patch.object(input_tool, "_is_stdout_terminal", return_value=True):
                with patch.object(input_tool, "print_warning") as warning:
                    self._spawn(status_write_fd)
            warning.assert_not_called()
        finally:
            os.close(status_read_fd)

    def test_no_warning_when_the_status_channel_is_absent(self):
        """Without a status channel there is no typing detection to warn about.

        The warning belongs to the wakeup feature, so a caller that never asks
        for a status report must not see it. Otherwise every ordinary
        ``input_from_pipe`` call with a redirected stdout would warn about a
        capability it never requested.
        """
        with patch.object(input_tool, "_is_stdout_terminal", return_value=False):
            with patch.object(input_tool, "print_warning") as warning:
                self._spawn(None)
        warning.assert_not_called()
