"""Unit checks for namespace-local PID resolution and its send-path fallback.

Author: DawsonLin
"""

import os
from types import SimpleNamespace
import tempfile

import pytest

from cli_topsailai import pid_namespace, runtime_operations as ro


def target(pid=11, session_id="wa-2f64c1e87c61"):
    """Build a target whose recorded PID is namespace-local."""
    return SimpleNamespace(pid=pid, session_id=session_id,
                           task_dir=tempfile.gettempdir(), is_task=False)


def test_resolver_rejects_missing_session_identity():
    """A bare NSpid match is ambiguous, so no identity means no answer."""
    assert pid_namespace.resolve_namespace_host_pid(11, "", "/tmp/x") is None
    assert pid_namespace.resolve_namespace_host_pid(11, None, "/tmp/x") is None
    assert pid_namespace.resolve_namespace_host_pid(11, 5, "/tmp/x") is None


def test_resolver_rejects_invalid_pid():
    """A non-positive or non-integer PID cannot name a process."""
    assert pid_namespace.resolve_namespace_host_pid(0, "s", "/tmp/x") is None
    assert pid_namespace.resolve_namespace_host_pid(-1, "s", "/tmp/x") is None
    assert pid_namespace.resolve_namespace_host_pid(True, "s", "/tmp/x") is None
    assert pid_namespace.resolve_namespace_host_pid("11", "s", "/tmp/x") is None


def test_resolver_requires_successful_heartbeat(monkeypatch):
    """A cross-namespace candidate needs a successful session heartbeat."""
    monkeypatch.setattr(pid_namespace, "namespace_pid_candidates", lambda pid: [777])
    monkeypatch.setattr("cli_topsailai.log_files.is_process_holding_file",
                        lambda pid, path: pid == 777)
    monkeypatch.setattr("cli_topsailai.process_liveness.observe_socket_heartbeat",
                        lambda sid, pid: SimpleNamespace(alive=None, peer_pid=None))
    assert pid_namespace.resolve_namespace_host_pid(11, "s", "/tmp/x") is None


def test_resolver_prefers_kernel_peer_without_scanning(monkeypatch):
    """The kernel peer PID is the direct caller-visible owner identity."""
    monkeypatch.setattr(pid_namespace, "namespace_pid_candidates",
                        lambda pid: pytest.fail("process table scanned"))
    monkeypatch.setattr("cli_topsailai.log_files.is_process_holding_file",
                        lambda pid, path: pid == 777)
    monkeypatch.setattr("cli_topsailai.process_liveness.observe_socket_heartbeat",
                        lambda sid, pid: SimpleNamespace(alive=True, peer_pid=777))
    assert pid_namespace.resolve_namespace_host_pid(11, "s", "/tmp/x") == 777


def test_resolver_rejects_peer_that_does_not_hold_evidence(monkeypatch):
    """A kernel peer mismatch fails closed instead of scanning for a guess."""
    monkeypatch.setattr(pid_namespace, "namespace_pid_candidates",
                        lambda pid: pytest.fail("process table scanned"))
    monkeypatch.setattr("cli_topsailai.log_files.is_process_holding_file",
                        lambda pid, path: False)
    monkeypatch.setattr("cli_topsailai.process_liveness.observe_socket_heartbeat",
                        lambda sid, pid: SimpleNamespace(alive=True, peer_pid=777))
    assert pid_namespace.resolve_namespace_host_pid(11, "s", "/tmp/x") is None


def test_resolver_falls_back_when_peer_credentials_are_unavailable(monkeypatch):
    """A successful heartbeat permits the portable NSpid fallback."""
    monkeypatch.setattr(pid_namespace, "namespace_pid_candidates", lambda pid: [11, 777])
    monkeypatch.setattr("cli_topsailai.log_files.is_process_holding_file",
                        lambda pid, path: pid == 777)
    monkeypatch.setattr("cli_topsailai.process_liveness.observe_socket_heartbeat",
                        lambda sid, pid: SimpleNamespace(alive=True, peer_pid=None))
    assert pid_namespace.resolve_namespace_host_pid(11, "s", "/tmp/x") == 777


def test_resolver_keeps_pid_when_caller_shares_the_namespace(monkeypatch):
    """Inside the same container, recorded ownership needs no fallback probe."""
    monkeypatch.setattr(pid_namespace, "namespace_pid_candidates",
                        lambda pid: pytest.fail("process table scanned"))
    monkeypatch.setattr("cli_topsailai.log_files.is_process_holding_file",
                        lambda pid, path: pid == 11)
    monkeypatch.setattr("cli_topsailai.process_liveness.observe_socket_heartbeat",
                        lambda *args: pytest.fail("heartbeat sent"))
    assert pid_namespace.resolve_namespace_host_pid(11, "s", "/tmp/x") == 11


def test_candidates_include_only_matching_nspid_tail(monkeypatch):
    """Only processes whose innermost NSpid equals the recorded value match."""
    table = {"100": "NSpid:\t100\n", "200": "NSpid:\t3522043\t11\n",
             "300": "NSpid:\t300\t99\n"}

    def fake_listdir(path):
        """Provide a fixed process table."""
        return list(table)


    def fake_open(path, *args, **kwargs):
        """Serve the fixed process table."""
        pid = os.path.basename(os.path.dirname(path))
        if pid in table:
            from io import StringIO
            return StringIO(table[pid])
        raise OSError("missing")

    monkeypatch.setattr(pid_namespace.os, "listdir", fake_listdir)
    monkeypatch.setattr("builtins.open", fake_open)
    assert pid_namespace.namespace_pid_candidates(11) == [200]
    assert pid_namespace.namespace_pid_candidates(100) == [100]


def test_request_resolver_reproves_identity_and_keeps_latest():
    """Initial selection and revalidation are independent PID observations."""
    answers = iter([3522043, 3522044])
    calls = []

    def resolver(pid, session_id, path):
        """Return a new identity for the second observation."""
        calls.append((pid, session_id, path))
        return next(answers)

    resolve = ro._request_pid_resolver(resolver)
    args = (11, "wa-2f64c1e87c61", "/tmp/session.stdout")
    assert resolve(*args) == 3522043
    assert resolve(*args) == 3522044
    assert resolve.latest["pid"] == 3522044
    assert calls == [args, args]


def test_request_resolver_preserves_unresolved_and_failures():
    """The resolver never converts uncertainty into recorded-PID authority."""
    unresolved = ro._request_pid_resolver(lambda *args: None)
    assert unresolved(11, "s", "/tmp/evidence") is None
    assert unresolved.latest["pid"] is None

    def boom(*args):
        """Simulate a failed process-identity observation."""
        raise OSError("no proc")

    failed = ro._request_pid_resolver(boom)
    with pytest.raises(OSError, match="no proc"):
        failed(11, "s", "/tmp/evidence")


def test_send_path_probes_resolved_pid(tmp_path, monkeypatch):
    """Target liveness and channel ownership inspect the caller-visible PID."""
    from cli_topsailai import runtime_target

    session_id, recorded = "wa-2f64c1e87c61", 11
    stdout = tmp_path / f"{session_id}.{recorded}.session.stdout"
    stdout.write_text("")
    seen = {"liveness": [], "pipe": []}

    def resolve_target(*args, **kwargs):
        """Exercise the same resolver the real target selection receives."""
        resolver = kwargs["pid_resolver"]
        seen["liveness"].append(
            resolver(recorded, session_id, str(stdout)))
        return runtime_target.RuntimeTarget(session_id, recorded, stdout, tmp_path)

    def revalidate_target(target, **kwargs):
        """Exercise the independent revalidation observation."""
        resolver = kwargs["pid_resolver"]
        seen["liveness"].append(
            resolver(recorded, session_id, str(stdout)))

    def pipe_probe(pid, path):
        """Record which PID the channel decision probed."""
        seen["pipe"].append((pid, path))
        return True

    monkeypatch.setattr(runtime_target, "resolve_runtime_target", resolve_target)
    monkeypatch.setattr(runtime_target, "revalidate_runtime_target", revalidate_target)
    monkeypatch.setattr(ro, "_endpoint", lambda *a, **k: tmp_path / "pipe")
    monkeypatch.setattr(ro, "_pipe_path",
                        lambda t: str(tmp_path / f"{session_id}.{recorded}.session.pipe"))

    request = ro.RuntimeRequest(action="send", message="hello", timeout=1.0)
    result = ro.execute_runtime_request(
        request, tmp_path, session_id=session_id, pid=recorded,
        pipe_probe=pipe_probe, lock_query=lambda *args, **kwargs: "idle",
        namespace_resolver=lambda pid, sid, path: 3522043,
        pipe_sender=lambda endpoint, message, timeout: SimpleNamespace(bytes_written=5),
    )
    assert result.ok is True
    assert seen["liveness"] == [3522043, 3522043]
    assert seen["pipe"][0][0] == 3522043
    assert seen["pipe"][0][1].endswith(
        f"{session_id}.{recorded}.session.pipe")