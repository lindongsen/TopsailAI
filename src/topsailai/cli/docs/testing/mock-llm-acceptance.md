---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
---

# Mock LLM Acceptance Testing for Agent Stop

## Purpose

Verify that a running agent can actually be stopped, using a loopback mock LLM
server instead of a real model. A real model makes the test slow, flaky, and
unable to hold a response long enough to observe a live process.

## Why a mock server is required

A stop test must observe the agent while it is working. A real model answers in
seconds, so the process may finish before the stop arrives and the test passes
without exercising anything. The mock holds every response, so the agent stays
alive for the whole observation window.

## Test files

| File | Covers |
|---|---|
| `tests/test_ai_team_cancel_acceptance.py` | task-pool `cancel` on a real member process tree |
| `tests/test_subagent_stop_acceptance.py` | CLI `runtime stop` on a real subagent process |

Both live in the `ai_team` repository. They are recorded here because the stop
commands they exercise are implemented in this workspace.

## Core technique

### Hold every response

`HoldingScript(MockScript)` records the request, then sleeps 120 seconds before
answering. The agent is therefore genuinely blocked in an LLM call when the stop
arrives, which is the only state in which a stop can be observed.

```python
class HoldingScript(MockScript):
    """Hold every response so the member stays alive while it is observed."""

    def next(self, request: dict) -> MockResponse:
        """Capture the request, then block so the member keeps working."""
        with self._lock:
            self.requests.append(request)
        time.sleep(self.delay_seconds)
        return MockResponse(
            content="held reply",
            wire_content="topsailai.final_answer\nheld reply",
        )
```

### Prove the agent reached the model

`_wait_for_model_request()` polls until the mock has answered at least one
request. Without it, a stop that kills a process which never started would pass
for the wrong reason.

### Run the agent as its own process

The subagent test returns a `python -c` program from `_runner_source()` that
imports `tools.subagent_tool.call_assistant` and calls it. The parent starts it
with `subprocess.Popen(..., start_new_session=True)` so the agent leads its own
process group, which is the unit the stop must reach.

The ai_team test launches the real member entry `team_test/ds-dev.agent`, whose
tree is `bash -> uv run -> python`. That shape is exactly what makes a pid-only
signal insufficient.

### Isolate the environment

The child environment sets `TOPSAILAI_ENABLE_SESSION_TEE_OUT=0` and
`TOPSAILAI_INPUT_PIPE_ENABLED=0` so the agent writes exactly one stdout kind and
does not wait for terminal input. The model is configured through
`OPENAI_API_BASE` and `OPENAI_MODEL`, which is the pair the agent actually reads.

### Assert the process table, not the receipt

A receipt describes the signal that was sent. The tests therefore read the live
process group with `ps -eo pid,ppid,pgid,cmd`, filter by `pgid`, and exclude
`<defunct>` entries before asserting that no member survives.

## Negative controls

A passing test proves nothing unless it fails against the defect. Each control
was applied, observed red, then reverted.

| Control | Change | Observed failure |
|---|---|---|
| pid-only signal | signal `process.pid` instead of the group | `cancel left live processes behind` with the agent process still running |
| single stdout kind | accept only `.session.stdout` in `_row_owns_filename` | `test_runtime_stop_ends_the_running_subagent` and `test_runtime_stop_all_ends_the_running_subagent` fail |
| remove the tee guard | drop `not isinstance(sys.stdout, TeeOutput)` from `agent_shell` | two open stdout descriptors appear for one process |

The pid-only control is itself a test, `test_pid_only_signal_leaves_the_real_work_alive`,
so the proof that the group path is necessary stays in the suite instead of
living in a commit message.

## Pitfalls encountered

- **Two registry instances.** A fixture that loads a private copy of the module
  leaves `ai_team_tool._cancel_requested` reading the real module, so the cancel
  flag is invisible to the launch path. Use the real module and reset it with
  `registry_mod.reset_registry()`.
- **`tests.bdd.support` is not importable.** `tests/` has no `__init__.py`, so
  load the mock server with `importlib.util` and register it in `sys.modules`
  before `exec_module`, otherwise a dataclass raises `NoneType.__dict__`.
- **Inherited tee setting.** A parent shell with
  `TOPSAILAI_ENABLE_SESSION_TEE_OUT=1` makes the agent write two stdout kinds and
  the assertions fail. Set both tee and input-pipe variables explicitly.
- **The pool cleans up after itself.** `_execute_agent` calls `_stop_process` in
  its `finally` block, so a negative control routed through the pool shows zero
  survivors even when the signal logic is wrong. Bypass the pool with a direct
  `Popen` to isolate signal semantics.
- **A fast mock hides a descriptor defect.** A mock that answers immediately lets
  the startup tee close before the observation point, so a probe reports one
  descriptor even when the guard is removed. Hold the response, or the probe
  measures a state that no longer exists.

## Verification commands

```bash
cd /work/topsailai-plugins/ai_team
/TopsailAI/.venv/bin/python -m pytest \
  tests/test_ai_team_cancel_acceptance.py \
  tests/test_subagent_stop_acceptance.py \
  -q --color=no
```

Expected: `7 passed`.
