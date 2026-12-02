---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
status: wontfix  # Human decision: not to be fixed; investigation findings retained below
---

# Issue: `exec_cmd` Background Children Escape and Are Never Reaped

## Symptom

A long-running service that hosts an agent accumulated 17 orphan processes over
four days. Every one of them had `PPID=1`, and every one was a child of a command
the agent had run through the `exec_cmd` tool:

```text
PID      PPID  STARTED     COMMAND
1409071  1     Nov 28      python3 mock_renderer.py 18080
1115858  1     Dec 01      /usr/bin/google-chrome --headless=new ...
...      (11 chrome processes plus 2 cat pipe children)
...      1     Dec 02      inotifywait -m ... netlog-observer/.tmp/inotify-probe
```

The processes survived at least four restarts of the hosting service. Nothing
ever removed them, and the count only grew. Two of them still held listening
ports (`18080`, `9222`) and one family held substantial memory.

The orphans were discovered only because the hosting unit uses
`KillMode=process`, which leaves the whole cgroup alive across a restart. A unit
using the default `KillMode=control-group` would have hidden the defect by
killing the orphans on every restart, while still leaking them for as long as the
service ran uninterrupted.

## Reproduction

Run a background command whose output is redirected, so the child does not
inherit the stdout pipe:

```python
from topsailai.utils.cmd_tool import exec_cmd

ret = exec_cmd("sleep 240 > /dev/null 2>&1 & echo started", timeout=10)
print(ret)          # (0, 'started\n', '')  -- returns normally, no error
```

Immediately afterwards the child is alive, reparented to init, and owns its own
session:

```text
$ ps -eo pid,ppid,pgid,sid,args | grep 'sleep 240' | grep -v grep
417728       1  417727  417727 sleep 240
```

Measured on the current `staging` tree. The child's `pgid` and `sid` are both
`417727`, which is the session `exec_cmd` created for the shell. The shell itself
is already gone, but the process group still exists because this child is a
member of it, so `os.killpg(417727, ...)` remains addressable and does remove the
child. What is missing is not reachability but ownership: `exec_cmd` has already
returned success and holds no record that would make it look.

A second, opposite failure appears when the output is **not** redirected:

```python
exec_cmd("sleep 240 & echo started", timeout=10)
# subprocess.TimeoutExpired: Command ... timed out after 10 seconds
```

Here the background child inherits the stdout pipe write end, the pipe never
reaches EOF, and `communicate(timeout=...)` blocks until the timeout fires. The
timeout path does clean up correctly (`killpg` removed the child, verified), so
this variant leaks nothing but converts a fast command into a full-timeout hang.

## Root Cause

Three properties combine; each is individually reasonable.

1. **`exec_cmd` deliberately detaches the command into a new session.**
   `_set_process_group_options` (`utils/cmd_tool.py:64-71`) sets
   `start_new_session=True` on POSIX so that a timeout can signal the whole
   process group.

2. **Cleanup runs only on the timeout path.** In `exec_cmd`
   (`utils/cmd_tool.py:321-335`) `_kill_process_tree` is called exclusively from
   the `except subprocess.TimeoutExpired` branch. The normal return path builds
   the result tuple and returns without inspecting or reaping anything:

   ```python
   try:
       stdout, stderr = process.communicate(input=subprocess_input, timeout=timeout)
   except subprocess.TimeoutExpired:
       _kill_process_tree(process)
       process.communicate()
       raise
   ret = (process.returncode, safe_decode(stdout), ...)
   return ret
   ```

   A command that backgrounds a child and exits successfully therefore never
   reaches any cleanup code.

3. **Two different survivor classes are involved, and only one is truly
   unreachable.** The reproduction above uses an ordinary `&` child, which stays
   inside the process group created by `_set_process_group_options`; that group
   remains addressable through `killpg` while any member is alive, even after the
   group leader exits. A child that calls `setsid()` (or double-forks) is a
   different case: it becomes its own session and process-group leader, is
   reparented to `PPID=1`, and is genuinely unreachable through the original
   PGID. `_kill_process_tree`'s docstring (`utils/cmd_tool.py:77-99`) documents
   only the `setsid` case, so applying it to the ordinary `&` reproduction
   overstates the difficulty. The docstring also names the only reliable
   identification for the `setsid` case (scanning `/proc/<pid>/fd` for holders of
   the pipe write end) and rejects it as Linux-only and O(processes x fds).

4. **The existing reaper cannot see these processes, and registering the direct
   `Popen` does not fix it.** `cli_topsailai/process.py` provides
   `cleanup_children()`, which terminates everything in
   `cli_state._child_processes`. That set is populated only by
   `register_process()`, and `utils/cmd_tool.py` never calls it:

   ```text
   $ grep -n 'register_process\|_child_processes' utils/cmd_tool.py
   (no output)
   ```

   Registering the direct `Popen` would still not help. Once the shell exits,
   `process.poll()` is no longer `None`, so `cleanup_children()` never calls
   `terminate()` or `kill()` on it, and the surviving background child is not in
   the registry at all. This was measured, not inferred; see Investigation
   Findings. The agent worker also never imports `cli_topsailai`, so the
   `atexit` registration in that package is not even loaded in the process that
   runs the Tool.

The defect is therefore not "a missing kill call". It is that `exec_cmd` returns
success while a member of the process group it created is still running, and it
holds no durable record that would let any later cleanup find a true escapee.

## Impact

- **Unbounded process, memory, port, and file-descriptor growth** in any
  long-lived host process that exposes `exec_cmd`. Growth is proportional to the
  number of backgrounding commands the agent runs, and nothing bounds it.
- **Port and resource contention.** The observed orphans held `18080` and `9222`.
  A later legitimate bind on the same port fails, and the failure is attributed
  to the new code rather than to the stale process.
- **Misleading evidence during incident response.** Because the orphans carry
  `PPID=1` and predate the current service start, they look like unrelated
  system processes. Diagnosing them required per-process `cwd`, `/proc/<pid>/fd`,
  and socket inspection.
- **Cleanup is dangerous rather than merely absent.** The orphans share a cgroup
  with unrelated infrastructure. In the observed case a host VPN process
  (`peervpn`, holding a live tap interface and an active route) lived in the same
  cgroup as the orphans, so a cgroup-wide kill would have taken down host
  networking. Any fix must identify orphans precisely, not sweep the cgroup.
- **The hang variant wastes a full timeout.** A command that should return in
  milliseconds occupies the tool for the entire timeout budget, and the agent
  cannot distinguish "slow command" from "backgrounded child holding the pipe".

## Fix

Proposed, not implemented. The two defects are independent and must be fixed as
separate logical units.

1. **Make `exec_cmd` own the process group it creates.** On normal direct-child
   completion, check whether the exact process group created by
   `_set_process_group_options` still has members. If it does, terminate that
   group, reap the direct child, and return a defined failure instead of silent
   success. The check must act while the group identity is still under custody;
   signalling a stored historical PGID later is not authorized, because a
   released PGID can be reused by an unrelated process.

2. **Decide the background-child contract explicitly.** Either
   - treat a surviving group member as a command failure and kill the group
     before returning, or
   - declare backgrounding unsupported and document it, so callers stop relying
     on it.

   Silently returning success while a detached process keeps running is the
   behaviour that must not remain. Intended long-running work already has
   `exec_cmd_in_new_process` and the tmux workflow.

3. **Bound the timeout cleanup.** The second `process.communicate()` after
   `_kill_process_tree` has no timeout and can block forever when an escapee
   holds the pipe. This overlaps the candidate fixes A-D that the Human already
   rejected in `utils/cmd_tool.py`, so it requires explicit Human approval before
   implementation. Any accepted design must retain the original
   `TimeoutExpired`, preserve partial output, reap the direct child, close owned
   pipe descriptors, and must not claim to have killed an escaped daemon.

Do not implement the fix by scanning the cgroup or by name matching. Both would
reach the co-located infrastructure process described under Impact.

Do not implement the fix by registering the direct `Popen` with
`cli_topsailai.process.register_process`. That approach was tested and disproven;
see Investigation Findings.

## Verification

Required evidence for any fix. Every check must use an exact PID or PGID recorded
by the experiment itself; process-name matching and cgroup-wide cleanup are
forbidden.

```text
# 1. an ordinary background child is rejected and reaped
#    the child records its own pid and pgid into owned files
exec_cmd("sh -c 'echo $$ > /tmp/owned.pgid; sleep 240 >/dev/null 2>&1 & echo $! > /tmp/owned.pid; echo started'", timeout=10)
#    assert the recorded pid is gone and the call did not report success

# 2. a nohup background child is treated the same way
#    nohup does not create a new session, so it must not be reported as escaped

# 3. a setsid escapee is not silently reported as success
#    the child records pid/pgid/sid; assert the result is a failure and that
#    no claim of having killed the escapee is made

# 4. timeout cleanup returns within a bounded time
#    a setsid child inheriting stdout must not block the second communicate()

# 5. co-located unrelated processes survive cleanup
#    a process in the same cgroup but not created by exec_cmd must still be alive
```

The original checks 3 and 4 (the registry holds the process, and
`cleanup_children()` removes an `exec_cmd` child) are removed: that approach was
disproven by experiment, see Investigation Findings.

## Regression Scope

- `utils/cmd_tool.py`: `exec_cmd`, `_kill_process_tree`,
  `_set_process_group_options`, `exec_cmd_in_remote`.
- `tools/cmd_tool.py`: the tool wrapper, which forwards `timeout` and `cwd` and
  must keep its current return contract `(code, stdout, stderr)`.
- Any caller that relies on backgrounding a command and returning immediately.
  These callers must be found before the contract changes, because a fix that
  kills the group will break them. No tracked production source hardcodes shell
  background syntax in an `exec_cmd(...)` call, but the Tool, Hook, sandbox and
  SSH entry points accept runtime strings, so static search cannot prove the
  behaviour unused.
- Timeout behaviour must not regress: the existing `TimeoutExpired` path already
  kills the process group correctly and must keep doing so.
- `cli/cli_topsailai/process.py` is NOT part of the fix. It is listed here only
  because the rejected proposal referenced it.

## Notes

- The defect was found while investigating a downstream service that hosts an
  agent. The service itself is not at fault; it merely made the leak visible by
  keeping its cgroup alive across restarts.
- The `_kill_process_tree` docstring already documents the escape mechanism in
  detail, including measured timings. The gap is not knowledge of the mechanism
  but the absence of any owner for the processes that escape it.
- The 17 observed orphans were terminated individually by exact PID. No
  cgroup-wide or name-based kill was used, because a host VPN process shared the
  cgroup.
- Related existing issues: `issues/done/issue-orphaned-terminal-input-helper-high-cpu.md`
  (a different orphan source, already fixed) and
  `issues/undo/issue-reaper-cleanup-deadlock.md` (session cleanup, `wontfix`).
  Neither covers `exec_cmd` background children.

## Investigation Findings

Measured on this POSIX host with exact PID/PGID identity recorded by each
experiment. No process-name matching or cgroup-wide cleanup was used, and every
experiment cleaned its own recorded processes.

| Case | Observed result | Conclusion |
|---|---|---|
| Ordinary `&`, output redirected | Returned in about 0.002s; child had `PPID=1` but kept the original PGID/SID; immediate `killpg` on that PGID removed it | The original group stays addressable while a member is alive |
| `nohup ... &`, output redirected | Returned in about 0.002s; child stayed in the original PGID; immediate `killpg` removed it | `nohup` alone does not create a new session |
| Ordinary `&`, output inherited | Direct shell exited with code 0 in about 54 microseconds; child stayed alive; pipe EOF arrived only after the group was killed | Direct-process completion and stream completion are different states |
| `setsid ... &`, output redirected | Child PID=PGID=SID; the original PGID no longer existed; the child survived original-group cleanup | This class is genuinely unreachable through the original PGID |
| Double fork, output redirected | Returned code 0 in about 0.021s; grandchild had `PPID=1` and a new PGID/SID; the original PGID no longer existed | No durable owner remains for this class |
| Direct `Popen` registered with `cli_topsailai.process` | `cleanup_children()` ran, printed success, and emptied the registry; the recorded background PID stayed alive | Registering the direct `Popen` cannot clean a surviving background child |
| Same registry at interpreter exit | The `atexit` hook printed success; the recorded background PID stayed alive | The registry is ineffective at exit as well |
| Timeout with a `setsid` child holding the pipe | `timeout=0.3` had already fired, yet the call was still blocked at 1s; killing the exact escapee released it and the original `TimeoutExpired` was then raised | The second unbounded `communicate()` is a separate defect |

Additional constraints established by the investigation:

- A stored historical PGID must not be signalled later. A released PGID can be
  reused by an unrelated process, so cleanup must act while the group identity is
  still under custody, or provide an equivalent anti-reuse proof.
- The agent worker never imports `cli_topsailai`, so that package's `atexit`
  cleanup is not loaded in the process that runs the Tool. Importing it from
  `utils` would also invert the layer dependency.
- Windows behaviour was not validated on this host. No cross-platform ownership
  guarantee may be claimed from these results.
- The existing focused unit file `tests/unit/test_topsailai_utils_cmd_tool.py`
  passes (`28 passed`) but covers only foreground execution and timeout cleanup
  inside the original process group.

## Status

Open, not fixed. The two defects are confirmed, the proposed direct-`Popen`
registry fix is disproven, and the timeout-cleanup change is blocked on an
explicit Human decision because it overlaps the candidate fixes already rejected
in `utils/cmd_tool.py`.
