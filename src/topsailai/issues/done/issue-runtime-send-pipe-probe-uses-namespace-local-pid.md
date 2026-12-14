---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
status: done
---

# Issue: `runtime send` probes the namespace-local PID, so a sandboxed session always degrades to btw

## Symptom

For session `wa-2f64c1e87c61`, which runs inside a `pnut` PID-namespace sandbox, a
message submitted through the agent cluster always arrives as a btw (injection /
留言) message, never through the input pipe, even while the agent is waiting for
input — the state where the pipe is the correct transport.

The interactive REPL `/send` is unaffected: it writes to the FIFO and blocks until
the waiting agent reads it.

## Root cause

The agent is PID **11** inside its sandbox and PID **3522043** on the host:

```text
/proc/3522043/status -> NSpid: 3522043  11
/proc/11/comm        -> rcu_tasks_trace
/proc/11/status      -> NSpid: 11
```

The agent records its own namespace-local PID in its metadata and in its stdout
filename, so `runtime_target._session_record()` parses `11` out of
`wa-2f64c1e87c61.11.session.stdout` and that number becomes `target.pid`.

The `send` branch of `cli/cli_topsailai/runtime_operations.py:314` then hands that
number to the channel decision:

```python
runtime_channel.select_channel(
    pid=target.pid, pipe_path=_pipe_path(target),
    session_id=target.session_id,
    pipe_probe=pipe_probe or log_files.is_process_holding_file,
    lock_query=lock_query)
```

`select_channel()` calls `_pipe_held()` at `runtime_channel.py:161`, which runs
`is_process_holding_file(11, pipe)` — a `/proc/11/fd` scan. In the host namespace
`/proc/11` is the unrelated kernel thread `rcu_tasks_trace`, which holds no
descriptor on the pipe, so the probe answers "not held" and the decision is
`CHANNEL_INJECTION` with `REASON_PIPE_BUSY` (`pipe_not_held`).

The pipe path itself is correct and is not the defect: `_pipe_path()` keys the
filename on the recorded PID, and the filename is the ownership evidence.

## Measured evidence

Same pipe path, same session, same lock state; only the PID handed to the probe
differs:

```text
pipe: /root/.topsailai/workspace/task/wa-2f64c1e87c61.11.session.pipe
probe holds pipe: 11       False
  pid 11:       channel=injection reason=pipe_not_held status=None
probe holds pipe: 3522043  True
  pid 3522043:  channel=pipe      reason=pipe_waiting  status=idle
```

The first line is the production decision for this session; the second is the same
decision with the host PID, which is what the agent actually is.

## Second defect in the same path: the liveness guard certifies a kernel thread

`runtime_target.probe_process()` uses `os.kill(pid, 0)`, and
`revalidate_runtime_target()` rechecks `target.pid` at `runtime_target.py:233`.
For PID 11 that returns `ALIVE`, because `/proc/11` exists as a kernel thread:

```text
probe_process 11       -> ProcessState.ALIVE
probe_process 3522043  -> ProcessState.ALIVE
os.kill(11, 0)         -> no exception (ALIVE)
resolve_runtime_target(session_id='wa-2f64c1e87c61') -> pid 11
revalidate_runtime_target(target) -> PASSED (no exception)
```

`resolve_runtime_target()` has the same shape at `runtime_target.py:210-211`, where
it filters candidates by `_observe(record.pid, process_probe)`.

So the target-identity guard passes while verifying a process that is not the
agent. It does not block the delivery, because the pipe path comes from the
filename, but it means the guard is not doing the job it exists for. A fix must
resolve the host PID here too, or the guard keeps certifying a kernel thread.

## Impact

- A waiting sandboxed agent never receives input through the pipe. Every message
  is queued as a btw injection, which is a different transport with different
  semantics: the agent reads it as side-context, not as a direct turn input.
- The downgrade is silent in the human-readable output. `runtime_cli.py:528`
  prints only `Runtime send: injection_queued`, and the channel decision lives in
  `result.response` (`channel`, `channel_reason`, `session_status`), which is
  rendered only in `--json` mode. An operator therefore sees a successful send
  and cannot tell the transport was downgraded.
- The liveness guard reports a live target for a process that is not the agent,
  so any future check built on it inherits the same false positive.

## The deeper defect: `runtime_target` is a second, competing liveness authority

The namespace problem is only one symptom. The reason it survives at all is that
`runtime_target.probe_process()` is a **second** implementation of "does this
process exist", and it is the weaker one.

`cli/cli_topsailai/process_liveness.py` already declares itself the single
authority for this question, and its module docstring names the exact probes it
was created to replace:

```text
The CLI previously carried several independent probes: ``os.kill(pid, 0)``,
``/proc/<pid>`` existence, and a newest-file-only scan. They disagreed on
zombies, on reused PIDs and on non-positive PIDs, so the same session could be
reported as running by one command and idle by another.
```

`runtime_target.probe_process()` is precisely the `os.kill(pid, 0)` probe that
module was written to retire. It never imports `process_liveness`, and the two
coexist. Measured disagreement on the same PID:

```text
CASE 1  zombie child (exited, unreaped), /proc/<pid>/stat state = Z
  os.kill(pid, 0)              -> ALIVE
  runtime_target.probe_process -> ProcessState.ALIVE      <-- wrong
  process_liveness.pid_state   -> ProcessState.DEAD       <-- correct

CASE 2  namespace-local pid 11 (kernel thread on the host)
  os.kill(11, 0)               -> ALIVE
  runtime_target.probe_process -> ProcessState.ALIVE      <-- wrong process
  process_liveness.pid_state   -> ProcessState.ALIVE      <-- same wrong answer

CASE 3  non-positive PID
  os.kill(0, 0)                -> ALIVE   (addresses the caller's process group)
  os.kill(-1, 0)               -> ALIVE   (addresses every signalable process)
  runtime_target.probe_process(0)  -> ProcessState.ALIVE
  runtime_target.probe_process(-1) -> ProcessState.ALIVE
```

Three distinct ways the kill probe is wrong, only one of which is the namespace:

1. **Zombie.** An exited, unreaped process still answers `os.kill(pid, 0)`, so a
   dead agent keeps its session looking alive. `process_liveness.pid_state()`
   classifies state `Z` as `DEAD` for exactly this reason.
2. **Namespace.** A recorded namespace-local PID resolves to an unrelated host
   process. This is the reported symptom.
3. **Non-positive PID.** `os.kill(0, 0)` and `os.kill(-1, 0)` are not probes of one
   process at all; they address a process group and every signalable process.
   `process_liveness._valid_pid()` rejects `0`, negatives and `bool` for this
   reason. `runtime_target` guards `pid <= 0` in its own callers, so this is
   currently unreachable through the CLI, but the probe itself is unsafe and any
   new caller inherits the hazard.

The project already owns the correct identity primitive, built for exactly this
problem: `_process_identity(pid)` returns the immutable `(pid, start_token)` pair
from `/proc/<pid>/stat`, and `_identity_matches()` compares it to detect PID
reuse. Measured:

```text
recorded identity while alive: (2590998, 820359050)
after reap, _process_identity: None
_identity_matches(pid, before): False
```

`runtime_stop.py` and `workspace_kill_cli.py` already use that pattern: an
identity probe plus a pidfd-bound signal sender. `runtime_target` uses neither.

## Blast radius of the weaker probe

`runtime_target.probe_process` is the default `process_probe` for the whole
runtime path, not just `send`:

- `runtime_operations.execute_runtime_request()` (`runtime_operations.py:270`) —
  every runtime action, including `send`, `control`, `logs` and `stop`.
- `runtime_broadcast.py:165` — the broadcast path, which is the path that caused
  the earlier destructive-broadcast incident.
- `retrieve.py:248-251` — `probe_process(pid) is ProcessState.ALIVE`.

So a zombie agent is reported as a live target to every one of these, and the
namespace case is reported as a live target to the send path.

## Suggested fix direction

The fix has two layers, and the first one is the one that removes the whole class
of defect rather than one instance of it.

### Layer one: retire the competing probe

`runtime_target.probe_process()` should stop being a second implementation of
"does this process exist". `process_liveness.pid_state()` is already the declared
authority and already answers all three cases correctly: zombie, absence, and
unverifiable. Reusing it removes the zombie and non-positive-PID defects for every
caller at once, and it keeps the three-state contract so a caller can still fail
closed instead of reading an unanswerable question as absence.

Concretely, `probe_process()` becomes a thin adapter over `pid_state()` rather than
its own `os.kill` call, keeping its existing `ProcessState` return type so the
`process_probe` seam and every injected double stay valid. The `PermissionError`
translation must be preserved, because `_observe()` depends on it to raise
`permission_denied` instead of degrading to `UNKNOWN`.

This is the same shape the project already uses elsewhere: `process_liveness` is
the authority, and a module that needs the answer asks it instead of re-deriving
it. `runtime_stop.py` and `workspace_kill_cli.py` are the reference for the
stronger identity pattern: an immutable `(pid, start_token)` identity probe plus a
pidfd-bound signal sender.

### Layer two: resolve the namespace-local PID before probing

Liveness alone cannot fix the reported symptom, because the recorded PID names the
wrong process on the host. The provider already has the resolution helper from the
earlier generation fix: `_resolve_namespace_host_pid(namespace_pid, session_id,
evidence_path)` in `cli/cli_topsailai/core.py:1525`. It scans `/proc/*/status` for
a process whose `NSpid` chain ends at the recorded PID and accepts a candidate only
when it both holds the row's evidence file and answers the session control-socket
heartbeat, so an unrelated process that merely shares the recorded number cannot be
selected.

1. In the `send` branch of `runtime_operations.py`, resolve `target.pid` to a host
   PID before calling `select_channel`, and pass the host PID to the pipe probe.
   Keep the pipe path keyed on the recorded (namespace-local) PID, because the
   filename is the ownership evidence.
2. In `runtime_target.revalidate_runtime_target()`, verify the resolved host PID so
   the liveness guard checks the real agent rather than whatever process happens to
   own the recorded number on the host.
3. Keep the AUTO channel policy otherwise unchanged. A genuinely busy agent (the
   real process holds no pipe descriptor) must still fall back to injection. The
   fix corrects the probe, not the policy.

Ordering matters: layer one must land first, because a namespace-resolved PID that
is still probed by the kill probe keeps the zombie defect, and a kill probe that is
still correct in principle keeps hiding the namespace defect behind a plausible
`ALIVE`.

### Import note

`core.py` does not import `runtime_operations`, `runtime_target` or
`runtime_channel`, and `runtime_target.py` imports only `log_files`, so reusing the
helper from the runtime path does not create a cycle today. Verified by importing
`runtime_operations` first and then reading `core._resolve_namespace_host_pid`.
If that ever changes, move the helper to a shared module (for example
`log_files.py` or a small `pid_namespace.py`) and have both `core.py` and the
runtime path import it, so there is one resolution rule rather than two.

## Verification the fix must pass

- For this sandboxed session in the waiting-input state, `runtime send` (AUTO)
  must choose `pipe`, not `injection`.
- For a non-sandboxed waiting session, behaviour is unchanged (`pipe`).
- For a genuinely busy session (the real process holds no pipe descriptor),
  behaviour is unchanged (`injection`).
- Negative control: a host process that merely shares the recorded PID number but
  does not hold the evidence file and does not answer the heartbeat must not be
  selected as the host PID.
- Zombie: an exited, unreaped agent must be reported `DEAD`, not `ALIVE`. This is
  the case the current kill probe gets wrong and `pid_state()` gets right, so the
  test must fail on the current code and pass after layer one.
- PID reuse: a recorded identity whose start token no longer matches must not be
  accepted as the same process.
- Every existing `process_probe` double must keep passing, because the seam and its
  arity are part of the contract. Widening `probe_process`'s signature would break
  the injected doubles in `runtime_operations`, `runtime_broadcast` and `retrieve`.

## Not covered here

Forcing the pipe with `--pipe` is not a fix. Forcing it for a busy agent blocks
with no reader, and the AUTO policy is correct; only the probe is wrong.

Whether the human-readable `send` output should name the chosen transport is a
separate, smaller question about operator visibility. It is recorded above as an
impact, not as part of this defect.

## Provenance

Reported by the agent cluster as a cross-project staging file
(`project.TopsailAI.sandboxed-send-always-btw-pipe-probe-namespace-local.md`) and
accepted here after verifying every claim against this project's code and a live
reproduction of both decisions. The earlier `unknown`-status half of the same root
cause is already fixed by `_resolve_namespace_host_pid`; this issue is the
remaining send-path half.
## Implementation record

Both layers are implemented. No production behaviour was changed beyond the two
defects described above.

### Layer one — retire the competing liveness probe

`cli/cli_topsailai/runtime_target.py::probe_process()` now delegates to
`cli_topsailai/process_liveness.py::pid_state()`, the module that declares itself
the single authority for "does this process exist". `os.kill(pid, 0)` is retained
only inside the `UNKNOWN` branch, to classify a result that is already unknown as
a permission denial rather than a silent unknown; it never decides aliveness.

This removes three defects at once, all measured:

| Case | `os.kill` (old) | `probe_process` (new) |
|---|---|---|
| Zombie (state `Z`) | ALIVE | DEAD |
| `pid 0` | ALIVE (own process group) | UNKNOWN |
| `pid -1` | ALIVE (all signalable processes) | UNKNOWN |
| `pid 999999` | DEAD | DEAD |

Preserved: the `ProcessState` return type, the `PermissionError` →
`permission_denied` translation that `_observe()` depends on, the non-POSIX
fail-closed branch, and the single-argument arity that the injected test doubles
in `runtime_operations`, `runtime_broadcast` and `retrieve` encode.

### Layer two — resolve the namespace-local PID before probing

New module `cli/cli_topsailai/pid_namespace.py` owns the shared resolution rule.
When the recorded PID holds the evidence file in the caller's namespace, it is
accepted directly; this covers ordinary host processes and a CLI running beside
the agent in the same container. Otherwise a successful control heartbeat
provides the server PID through Linux `SO_PEERCRED`, already mapped into the
caller's PID namespace. Verified `NSpid` scanning remains only as a compatibility
fallback when peer credentials are unavailable. A kernel peer that does not hold
the evidence fails closed and is never replaced by a scanned guess.

`core.py::_resolve_namespace_host_pid` is a thin delegate to this module, so the
workspace listing and runtime operations share one implementation. The former
private candidate-scanning alias was removed.

`runtime_target.resolve_runtime_target()` and `revalidate_runtime_target()` keep
the established single-argument `process_probe(pid)` seam, but may resolve the
recorded PID before invoking it. Runtime operations enable that resolver for the
real probe, repeat the identity proof during revalidation to catch PID reuse, and
pass the revalidated caller-visible PID into the AUTO pipe-ownership decision.
The stdout and pipe filenames remain keyed on the recorded namespace PID. If the
identity cannot be proved, target validation returns `stale_target`; it never
certifies a colliding host process.

### Verification

```text
LAYER ONE
  zombie Z:      os.kill -> ALIVE | probe_process -> DEAD | pid_state -> DEAD
  negative ctrl: zombie test FAILS on HEAD (ALIVE is not DEAD), passes after
LAYER TWO
  real Unix socket: SO_PEERCRED peer_pid equals the server process PID
  host caller: peer PID is used for selection, revalidation and pipe ownership
  same container: recorded PID holding evidence is accepted without heartbeat/scan
  peer/evidence mismatch: fails closed without NSpid fallback
  no peer credentials: successful heartbeat permits verified NSpid fallback
  unresolved identity: stale_target before any liveness probe
FOCUSED SUITE
  274 passed, 0 failed
FULL CLI UNIT SUITE WITH SHORT BASETEMP
  4195 passed, 1 failed
  the sole sandbox install-mount assertion reproduced unchanged at detached
  pristine HEAD d8ca6d4c with the same Python, PYTHONPATH and short basetemp;
  it is pre-existing and outside this PID-identity change
```

### One regression found and fixed during implementation

Extracting the resolver into `pid_namespace` broke
`test_workspace_meta_fallback.py::test_namespace_local_pid_resolves_through_control_socket`
with `assert None == 559242`. The cause was a patch-target mismatch, not a logic
error: the test patched `core._namespace_pid_candidates`, but the implementation
now lives in `pid_namespace`, so the patch was bypassed and the real `/proc` scan
ran. The three patch targets were repointed at the defining module and the dead
alias was removed. This is the same trap recorded in `LEARN.md`: the patch target
must be the defining module attribute, not the importing module.

## Resolution

Fixed in commit `e0e57dbc` (`fix: resolve runtime targets across pid namespaces`),
pushed to `origin/staging`. Twelve files: the new `pid_namespace` module, five
production modules, five test files and this issue.

The two layers landed together because layer one alone cannot fix the reported
symptom: a resolved host PID would still have been judged by the retired probe,
and a probe that is merely "usually right" keeps hiding the namespace defect
behind a plausible `ALIVE`.

### The pre-existing failure named above is now fixed too

The `test_sandbox_install_venv.py::test_install_mounts_are_dropped_when_the_workspace_provides_them`
failure recorded in the verification block was investigated after this issue was
closed and turned out to be a fixture defect, not a product defect. The fixture
created an **empty** `.git` directory, and git does not treat an empty directory
as a repository boundary, so `git rev-parse --show-toplevel` walked up and
reported the checkout containing the temporary tree. The workspace therefore
resolved to the outer repository and the assertion counted a path the fixture
never created.

Measured, same test and same code, only the basetemp location varied:

```text
basetemp outside the repository (/tmp)  -> 1 passed
basetemp inside the repository (.tmp)   -> 1 failed, sources.count(repo) == 0
```

The fix replaces the empty directory with `git init -q`, which is what the same
file already does at two other call sites. Negative control: stashing only that
file makes the test fail again, restoring it makes it pass.

Full CLI unit suite with a short basetemp after both changes:

```text
5348 passed, 0 failed
```

A basetemp under the repository root is itself unsafe for this suite: it makes
`test_workspace_reclaim.py::test_socket_endpoint_is_not_reported_as_a_record`
fail with `OSError: AF_UNIX path too long`, because the socket path inherits the
deep temporary prefix. That is a harness constraint, not a product defect, and it
is why the recorded suite result names the basetemp explicitly.
