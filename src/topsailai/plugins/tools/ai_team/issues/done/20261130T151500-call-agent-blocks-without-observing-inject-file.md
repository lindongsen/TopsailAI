---
maintainer: AI
author: DawsonLin
workspace: <plugin-workspace>
ProjectFolder: <plugin-workspace>
ProjectRootFolder: <plugin-workspace>
ProjectCode: ai-team
programming_language: python
---

# call_agent blocks without observing the Agent2LLM inject file

## Reported symptom

The manager agent does not break out of a wait when an operator injects a
`btw` message. The expectation is that a message in the inject file releases
the wait immediately.

## Root cause

Two different blocking paths exist, and only one of them observes the inject
file.

| Path | Blocking primitive | Observes inject file |
|---|---|---|
| `operate_task_pool(action="wait")` | `time.sleep(slice)` loop | yes, `_inject_file_has_content()` |
| `call_agent` / `call_agents` | `process.wait()` | no |

`_execute_agent()` in `src/ai_team_tool.py` blocks in
`process.wait(timeout=...)` until the member process exits. It never reads the
inject file, so an operator message cannot interrupt it. The message is only
consumed after the tool returns and the loop reaches its next iteration.

## Evidence

### The pool wait already complies

Every real `wait` call in the recorded sessions woke on a message:

```text
<session-id>.<pid>   reason=message   11.2 s
<session-id>.<pid>   reason=message  186.4 s
<session-id>.<pid>   reason=message 1016.4 s
<session-id>.<pid>   reason=message  216.4 s
<session-id>.<pid>  reason=message   10.4 s / 56.3 s / 56.7 s / 6.8 s / 132.6 s
```

Nine waits, nine `reason=message` wakes, zero `reason=deadline` wakes. The
`deadline` strings found earlier were embedded source text inside tool-call
arguments, not real results.

### The synchronous path does not comply

`<session-id>.<pid>`:

```text
14:50:58 [ToolStat] tool=ai_team_tool-call_agent count=1 sum_sec=1629.977
14:50:58 injected 3 runtime message(s) into Agent2LLM context
```

`call_agent` blocked for 1629.977 s (27 minutes). Three runtime messages were
injected at the exact second the tool returned. No injection happened during
the block, because the loop could not reach its injection step.

`<session-id>.<pid>`:

```text
14:26:59 [ToolStat] tool=ai_team_tool-call_agent count=1 sum_sec=4904.82
```

A single `call_agent` blocked for 4904.82 s (82 minutes).

### Path resolution is not the cause

- `_resolve_inject_path()` and the loop's source hook both call
  `get_default_inject_message_file_path()`, so reader and consumer agree.
- `topsailai_session_add_agent2llm_message` writes to every matching pid, so a
  session-scoped injection reaches the manager.
- `/ctx.btw` in runtime scope targets the watched pid, which is the manager's
  own pid when the manager is watched.
- No `TOPSAILAI_AGENT2LLM_INJECT_MESSAGE_FILE` override exists in the core
  project, so there is no configuration that could split the two paths.
- The deployed copy and the repository copy shared one inode,
  so there is no stale deployed copy.

## Impact

A manager that uses `call_agent` instead of the async pool is deaf to operator
messages for the whole duration of the member run. Observed durations reach 82
minutes, so an operator instruction can be delayed by more than an hour.

## Open design question

Making `call_agent` return early is not a local change: the member process is
still running and its result file does not exist yet. Returning early must
decide what happens to that process:

- keep it running and hand it to the async registry, so the result arrives as a
  later injected message;
- stop it, discarding the work;
- refuse to return early and instead document that `call_agent` is not
  interruptible, directing callers to the async pool.

The first option preserves the work and matches the pool's delivery model, but
it changes `call_agent` from a synchronous call into a hybrid. This decision
needs a human choice before implementation.

## Constraints for the fix

- Do not modify unrelated dirty files owned by other agents.
- No `git reset`, `git checkout`, `git add -f`, `git push -f`.
- Temporary files and test artifacts go under `ai_team/.tmp`.
- No `killall` / `pkill -f`; address processes by exact PID.

## Resolution

The human decided the entry point must be unique: when the task pool is
enabled, the synchronous launch tools are removed rather than offered beside
it.

Change in `src/ai_team_tool.py`:

```python
if env_tool.EnvReaderInstance.check_bool(ASYNC_ENABLED_ENV):
    TOOLS.pop("call_agent", None)
    TOOLS.pop("call_agents", None)
    TOOLS["operate_task_pool"] = operate_task_pool
```

Verified registration matrix, one launch entry point in every combination:

```text
ASYNC=0 PARALLEL=0 -> ['call_agent']
ASYNC=0 PARALLEL=1 -> ['call_agents']
ASYNC=1 PARALLEL=0 -> ['operate_task_pool']
ASYNC=1 PARALLEL=1 -> ['operate_task_pool']
```

Regression test: `test_pool_is_the_only_launch_entry_point_when_enabled` in
`tests/test_ai_team_task_pool.py`.

Documentation updated: `readme.md` (Async Task Pool section) and
`docs/Environment_Variables.md` (the `TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED` row),
both of which previously promised the pool was independent of the parallel
switch.

Test evidence: `python -m pytest tests/ -q --color=no` -> 178 passed, 3 skipped.
The 3 skips are live-LLM BDD scenarios whose endpoint `<provider-base-url>`
is unreachable, unrelated to this change.

The `call_agent` / `call_agents` functions remain importable for internal
compatibility; only the LLM-facing registry changes.
