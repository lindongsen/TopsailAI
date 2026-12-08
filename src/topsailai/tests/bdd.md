---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
---
# BDD Tests

Behavior-driven tests for user-visible capabilities. This document holds the
project conventions for writing and extending BDD scenarios; `MEMO.md` only
references it.

## BDD Tests for LLM-Related Capabilities Must Drive `llm_mock_server`

**Date:** 2026-08-27

### Rule

Any BDD scenario that exercises a capability involving an actual LLM interaction must drive it through `tests/mock/llm_mock_server.py` over the real HTTP/SSE protocol (an OpenAI-compatible endpoint pointed at the in-test server via `OPENAI_API_BASE` / `OPENAI_BASE_URL`), instead of stubbing internal functions such as `LLMModel.chat()` or `_summarize_messages()`. This covers native `tool_calls`, context summarization, streaming responses, retry / first-byte-timeout handling, and LLM-generated session names.

### Why

Function-level stubs bypass the OpenAI client's response parsing, SSE chunk assembly, connection lifecycle, and request counting, so a scenario can stay green while the real wire-protocol path is broken. Driving the mock server keeps the client, transport, and parsing layers inside the assertion boundary.

### Scope / Applies to

- Native `tool_calls` request/response handling and the resulting tool-execution loop.
- Context summarization for both layers: User2Agent (`workspace/context/ctx_runtime.py`) and Agent2LLM (`workspace/context/agent2llm.py`).
- Streaming behavior, including chunk assembly, first-byte timeout, and hard-interrupt during a stream.
- Retry paths triggered by transient provider errors, and any other capability that issues a chat-completion request.
- Out of scope: pure local logic (threshold and watermark arithmetic, formatting, path resolution, parsing of already-obtained strings). Fast in-process tests for those remain the right choice and must not be converted into HTTP tests.

### Required for a new BDD scenario

- Reuse or extend an existing harness pattern: `cli/tests/bdd/hard_interrupt_mock_server_harness.py`, `cli/tests/bdd/streaming_mock_server_harness.py`; start the server with `create_server(MockServerConfig(port=0, ...))` on a daemon thread so ports never collide.
- Assert on the server side, not only on the returned object: request count and retained request records via `GET /debug/state` (or an HTTP-layer counting handler subclass, because requests rejected with `400` never reach prompt-cache accounting), and assert on the request body the client actually sent.
- Never contact a real external LLM endpoint; the only configured base URL is the loopback mock server.
- Close the exact server and thread owned by the scenario in teardown (`shutdown()`, `server_close()`, `join(timeout=...)`) so no child process or socket leaks; write any temporary artifact under `.tmp`.
- When the canned capability is insufficient for the scenario (for example a response carrying native `tool_calls` message fields, which the current `reply`/`stream_chunks` configuration does not emit), extend `tests/mock/llm_mock_server.py` rather than falling back to an internal stub.

### Note for maintainers

The summarize BDD suite (`cli/tests/bdd/features/summarize_feasibility.feature`, `summarize_head_retention.feature`, `summarize_session_retention.feature`, `summarize_thresholds.feature`, `summarize_watermark.feature`) is still in-process: its harnesses monkeypatch `_summarize_messages` and `count_tokens`, so no summarize scenario currently crosses the HTTP boundary. Treat it as a pending migration item — whenever summarize behavior is added or changed, the new/changed coverage must land on the mock-server path instead of extending the in-process stubs.
## Tool Calls Normalization Suite

Run the real-HTTP regression scenarios with `python -m pytest tests/bdd/test_tool_calls_normalization.py -q --color=no`. The suite uses a private mock server and temporary SQLite database per scenario.

## Slow Acceptance Scenarios Are Excluded From the Default BDD Target

**Date:** 2026-10-17

### Rule

A BDD scenario whose acceptance evidence requires a long wall-clock observation
window MUST be marked with `pytest.mark.slow` and MUST NOT run in the default
`make core-bdd-test` target. Run it explicitly with `make core-bdd-slow` (or
`make test-bdd-slow`).

### Why

The U5 first-byte retry-exhaustion acceptance originally proved the production
retry backoff by measuring real wall-clock gaps between attempts. The requested
backoff sequence `[5, 10, ..., 85]` sums to `765s` per example, so the two-example
scenario took about 26 minutes and dominated the whole BDD suite.

### How the evidence is preserved

- The production retry sleep is replaced through `ScenarioResources.patch()` with
  a recording no-op seam (`ScenarioResources.install_backoff_seam()`), so the
  journal/restore semantics of every other patch remain unchanged.
- The scenario now asserts the **exact requested backoff sequence**
  (`EXPECTED_BACKOFF`), which is stronger than the previous wall-clock lower
  bound: a shortened, reordered, or missing delay is rejected.
- The `backoff_gaps` result key is retained so the composed unit acceptance
  (`tests/unit/test_topsailai_u5_exhaustion_acceptance.py`) keeps its positive and
  negative matrices.

### Required for a new slow scenario

- Register the marker in `tests/bdd/conftest.py` (already done for `slow`).
- Add `pytestmark = pytest.mark.slow` to the scenario entry module.
- Keep the default target green: `make core-bdd-test` must not collect it.
- Document the explicit command in the scenario module docstring or here.


## Unit Runner Scope and BDD Collection Boundaries

`tests/run_tests.py` discovers only `tests/unit`: `TEST_DIR` selects that directory
(line 19), and `get_test_files()` recursively selects `*.py` files whose names
begin with `test_` beneath it (lines 87–105); it never searches `tests/bdd`.
A GREEN unit-runner result therefore does not prove BDD acceptance.
Run `make core-bdd-test` for non-slow core BDD scenarios and `make cli-bdd-test`
for CLI BDD scenarios, or run the relevant BDD modules in separate pytest
processes; disclose any unexecuted scope and run slow acceptance separately with
`make core-bdd-slow` when required.

Default pytest BDD collection is all-or-nothing: one unimportable test module
can abort collection with exit 2 before any scenario executes. During SSE
verification, `tests/bdd/test_heartbeat_control.py:5` imported
`tests/bdd/steps/heartbeat_control_steps.py:13`, whose
`from cli_topsailai.runtime_control import send_control_request` raised
`ModuleNotFoundError: No module named 'cli_topsailai'`, aborting the non-slow
core BDD invocation. This is historical failure evidence, not a claim that the
current heartbeat module remains broken.

Untracked WIP modules in a shared workspace can therefore block unrelated
verification. Exclude only the unrelated paths with non-mutating
`--ignore=<path>` flags; never delete or modify another agent's files.
Report the ordinary workspace result separately from the scoped result and
name every exclusion; a scoped GREEN is not workspace-wide GREEN. If a
monolithic run is too slow or contaminated by shared process state, use one
pytest process per BDD module and retain each exit code, scenario counts,
failure text and elapsed time. Attribute suspected regressions using the
[pristine-worktree procedure](../LEARN.md#an-autouse-timeout-fixture-equal-to-a-tests-sleep-turns-the-test-into-a-coin-flip).

## Test Execution Requires `bin/` and `/usr/sbin` on `PATH`

### Rule

Every test invocation, whether through `make` or a direct `pytest` call, MUST run
with a `PATH` that contains the project `bin/` directory and `/usr/sbin`. A
sanitized shell such as `env -i` does not provide either one, so state them
explicitly instead of assuming the operator's shell already has them.

### Why

Two independent sweep failures were caused only by a truncated `PATH`, and both
looked like product defects until the environment was corrected.

- Without `bin/` on `PATH`, the resume scenarios report `assert 5 == 4`. Exit
  code 5 is the "driver executable not found" branch, which resolves the driver
  through `shutil.which`; the driver executables live in `bin/`, so the branch
  fires even though the code is correct. Restoring `bin/` made 66 of 66
  scenarios pass.
- Without `/usr/sbin` on `PATH`, the hook capability scenario fails with
  `setcap is not None`. `setcap` is installed in `/usr/sbin`, so the capability
  probe reports the tool as missing and the scenario asserts on a capability the
  host actually has.

### Scope / Applies to

Any run that executes the resume scenarios or the hook capability scenarios, and
any run started from a sanitized environment. A normal interactive shell usually
already satisfies both requirements, which is why the defect only appears in
sanitized or containerized runs.

### How to verify

Print the resolved tool before trusting a failure:

- `command -v topsailai_agent_plan_tasks` must resolve inside the project `bin/`.
- `command -v setcap` must resolve to `/usr/sbin/setcap`.

If either command is not found, fix `PATH` and rerun before attributing the
failure to the code.

## Session Identity Must Be Unset or Consistent Before Running BDD

### Rule

Before running BDD, `TOPSAILAI_SESSION_ID` and `SESSION_ID` MUST either both be
unset or both name the same session. A scenario that needs a specific session
must set both spellings, never only `SESSION_ID`.

### Why

`get_session_id()` resolves `TOPSAILAI_SESSION_ID` before `SESSION_ID`. A test
that sets only `SESSION_ID` therefore loses to any inherited
`TOPSAILAI_SESSION_ID`, and the production code then operates on a different
session than the scenario asserts on.

Three BDD failures in the full sweep were caused only by this leak. The tmux
global environment carried a real session id, so every run started inside tmux
inherited it:

- Two first-byte control scenarios reported
  `{'error': 'not_waiting', 'status': 'error'}`. The control marker was written
  under the inherited session while the scenario staged its retry under `wire`,
  so the handler correctly found nothing to consume.
- One session-metadata scenario failed because the model name was written to the
  inherited session's metadata file instead of the scenario's own file.

The causal proof is a controlled pair: at pristine `cc33f901` the same three
scenarios fail when the id is exported and all five pass when it is unset. After
setting both spellings in the scenarios, all five pass even with the id
exported.

### Scope / Applies to

Any BDD run started from tmux, from a shell that previously launched an agent, or
from any environment that exports a session id. Scenarios that create their own
session and then assert on session-scoped files or control markers are the ones
that break.

### How to verify

Print the effective identity before trusting a failure:

- `env | grep -E '^(TOPSAILAI_SESSION_ID|SESSION_ID)='` must show either nothing
  or two identical values.
- A scenario that pins a session must set both `TOPSAILAI_SESSION_ID` and
  `SESSION_ID`; `tests/bdd/steps/control_pause_steps.py` already does this and is
  the pattern to copy.

If the two spellings disagree, unset them or make them agree and rerun before
attributing the failure to the code.

## Live Interactive Behavior Belongs in a tmux Run, Not in a BDD Scenario

A behavior that only exists in a running interactive process — an approval prompt
a human must answer, a `sys.stdin.isatty()` branch, or evidence that is a file
written by a process which must start, run, and exit normally — cannot be proven
by a BDD scenario that drives functions in-process. Prove it by launching the real
agent inside tmux against the loopback mock server and asserting on the on-disk
artifacts.

The method, harness structure, scenario matrix, and pitfalls are documented in
[live_agent_tmux.md](./live_agent_tmux.md). Read it before writing such a test;
do not improvise a launcher, and never launch an interactive process directly
from a tool call or a plain background shell.

A live run supplements the other layers rather than replacing them. When it
confirms repeatable behavior that can be automated in-process, convert that
behavior into a BDD scenario and keep the live run only for the part that
genuinely needs a terminal.

## The Run Identity and Its Umask Decide Hook Trust, Not the Code

### Rule

Run the core BDD suite as the account that owns the source tree, with a umask
that yields `0755` directories. `make core-bdd-test` now pins `umask 0022` and
passes `--confcutdir` plus an explicit `--basetemp` under `.tmp`, so the target
itself is reproducible. A direct `pytest` call MUST supply the same three
settings, because the defaults depend on the caller.

### Why

`hooks/artifact_validation.py::_validate_directory_status()` rejects any
source-ancestry directory that is not owned by root or the effective uid, or
whose mode has a group- or other-write bit (`mode & 0o022`). Two independent
consequences follow, and both look like product defects.

- **The umask decides the mode.** `mkdir` derives a directory's mode from the
  umask. A shared account commonly logs in with `0002`, which yields `0775`, so
  every scenario directory is rejected with `trust_rejected` and the Hook ledger
  stays empty. The same code passes under `0022`. Measured on this host:
  `test_configured_hook_readiness.py` reported 14 failed with umask `0002` and
  14 passed with `0022`, with no product change.
- **The interpreter must be owned by the effective uid.** The trust policy
  allows only `Path(sys.executable).resolve()`, and the guard then requires that
  interpreter's ancestry to satisfy the same ownership and mode rule. As root,
  `expected_uid` is 0 while the uv interpreter is uid 1000, so root can never
  pass. As the tree owner, the stock uv interpreter is `0775` and is rejected
  too; a `0755` interpreter is required.

The confinement scenarios had the same shape of defect, and it was in the test
fixture rather than in the sandbox. The template hardcoded `uid_map outside = 0`
with `count = 1001`. Writing a map whose outside id differs from the caller's
requires `CAP_SETUID`, so those scenarios passed for a privileged caller and
failed for everyone else with `pnut: idmap: failed to write
/proc/<pid>/uid_map: Operation not permitted`. The template now renders
`outside` from `os.geteuid()` and `os.getegid()` with `count = 1`, which is the
unprivileged form and asserts the same boundary. Measured after the change:
`test_process_confinement.py` reports 10 passed as root and 10 passed as an
unprivileged account.

### Scope / Applies to

Every core BDD run, and especially any run started from a login shell, a
container, or a CI job whose umask differs from the developer's. The Hook
readiness, simplified-configuration, summarize, and unified-hook-point suites
are the ones that fail on a trust rejection.

### How to verify

Print the two facts before attributing a failure to the code:

- `umask` must be `0022`, and `stat -c '%a %U' <scenario-dir>` must show `755`
  owned by the run identity.
- `stat -c '%a %U' "$(uv run python -c 'import sys; print(sys.executable)')"`
  must show a mode without group or other write, owned by the run identity.

If either check fails, correct the environment and rerun. Do not relax
`_validate_directory_status`; it is the guard that prevents another user from
replacing a Hook script between validation and execution.

### The confinement binary lives in `TOPSAILAI_HOME`

`find_pnut()` resolves `{TOPSAILAI_HOME}/bin/pnut` first and falls back to
`PATH`. `TOPSAILAI_HOME` is configuration, not a fixed path, so a test identity
whose home differs from the operator's needs its own copy at
`{TOPSAILAI_HOME}/bin/pnut`. When the binary is absent the five
`@requires_pnut` scenarios skip with a stated reason instead of passing
vacuously, which is the intended behavior: a confinement scenario that runs
without a confinement binary proves nothing.
