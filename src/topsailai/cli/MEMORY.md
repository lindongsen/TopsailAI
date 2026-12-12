# Memory

Facts and decisions the human directed to be recorded for this project. AI self-learned lessons
belong in `LEARN.md`, not here.

## Compiled builds turn top-level CLI scripts into executables, never modules

Directed by the human on 2026-11-23: compiled-build behavior must be recorded in project memory,
because it changes what the shipped artifact can do and it has already caused a production crash.

The mechanism is recorded once in `LEARN.md` under "A top-level CLI script is an executable in a
compiled build, never a module": the packager decides the artifact kind from the first line of each
file, so a shebang-bearing script becomes a standalone executable and a file without it becomes an
importable `.so`. That entry is the single source of truth for how the artifact kind is decided; do
not restate the mechanism here.

What this project must therefore preserve:

1. Production code MUST NOT import a top-level CLI script, even when the import works from the source
   tree. Shared logic belongs in a `cli_topsailai` module; one script invokes another through its
   installed command or an explicit process boundary.
2. A source-tree import test proves nothing about the artifact. `tests/unit/topsailai/test_compiled_layout_import_guard.py`
   holds the guard: it rejects static imports of shebang-bearing scripts and imports every package
   module in a child process where those script names are blocked.

## The compiled package also compiles the session agent driver

`build/build.yaml` sets `include: topsailai/` with `lib_home: /TopsailAI/src`, which covers
`topsailai/scripts/` as well. Because `scripts/session_agent_driver/session_agent_driver.py` carries a
shebang, a compiled install ships `session_agent_driver` without the `.py` suffix and never ships the
source file.

Consequences that must be preserved:

1. Driver resolution prefers the compiled sibling entry and runs it directly with no Python
   interpreter, so a compiled install needs no interpreter at all.
2. Error guidance must name the installation kind it actually observed. A compiled install must never
   be told to install `session_agent_driver.py`, because that path does not exist in the package; it
   must be told to reinstall the package instead.
3. `sys.executable` names the compiled CLI binary rather than an interpreter, so it is not a usable
   interpreter candidate in a compiled install. An absent runtime candidate is not evidence of a
   compiled install and keeps the generic interpreter guidance.

## Reuse existing commands and their data instead of reimplementing detection

Directed by the human on 2026-11-24 while adding `--include-session-status` to `workspace list`.

1. **Reuse the existing implementation.** When a capability already exists, call it. Do not write a
   second implementation of the same detection logic. For the session lock state the existing
   implementation is the `topsailai_session_status` command, which wraps
   `topsailai.workspace.lock_tool.ctxm_try_session_lock`; a new caller must go through that command
   rather than opening lock files itself.
2. **Call the command, do not study the mechanism.** The human's instruction is to invoke the
   existing command line and treat its output as the contract. Re-deriving how the lock is probed is
   out of scope for a caller and creates a second source of truth that will drift.
3. **Reuse data already fetched.** One invocation must query a given session at most once. Cache the
   result per session identity for the lifetime of the command and reuse it for every row that
   belongs to that session, because several rows of one session share one lock and repeated calls
   are pure waste.

## Two shapes of task: separate processes and same-process threads

Directed by the human on 2026-11-30 while evaluating whether `workspace kill` should select by PID
instead of by process generation.

A session can produce tasks in two structurally different ways, and the difference decides what a
stop command can address:

1. **ai_team** starts each member as its own process with `start_new_session=True`. One session
   therefore owns N processes, each writing its own `{session}.{pid}[.{task_id}].task.stdout`, and
   every PID is distinct.
2. **plan_tasks / subagent_tool** runs each sub-agent as a thread inside the manager process.
   `tools/subagent_tool.py` reaches `get_agent_chat(...)` and calls `task_agent._run(...)` in the
   same interpreter, with no `Popen`, `fork` or `multiprocessing`, so one session owns exactly one
   process while several tasks run concurrently.

The second shape still writes only one `.task.stdout` per process, because
`tools/subagent_tool.py:gen_task_id` stores the generated id in the
`TOPSAILAI_TASK_ID` environment variable and never clears it, so every later
`get_task_id()` call in that process returns the same id. Measured: three
consecutive `get_task_id()` calls in one process returned one identical value,
and the live task directory held 153 discovered rows with zero groups sharing a
`(session_id, pid)` pair. Candidate collection therefore sees one row per
process, and a stop selector does not need per-PID de-duplication.

What this project must therefore preserve:

1. A task id is process-scoped, not call-scoped. Reusing `TOPSAILAI_TASK_ID`
   across calls is what keeps one process to one `.task.stdout`; clearing it
   between sub-agent calls would create several files for one PID and would
   make both `workspace kill -g` and `runtime stop -p` refuse the set as
   `multiple_live_instances`.
2. A generation is the process start time in clock ticks, so processes started
   in the same tick share it. A PID names exactly one process and remains the
   only selector that distinguishes siblings in that case.

## Mock LLM acceptance tests are how a stop is proven

Directed by the human on 2026-11-30: the method and process used to verify agent
stopping must be recorded, with the detail in its own document and only an index
here.

The full method lives in `docs/testing/mock-llm-acceptance.md`: it explains why a
loopback mock LLM server is required, how `HoldingScript` keeps the agent blocked
in a model call, how the tests prove the agent reached the model before stopping
it, how the child environment is isolated, and which negative controls prove each
assertion is sensitive.

What this project must therefore preserve:

1. A stop is proven against a live process table, never against a receipt. A
   receipt describes the signal that was sent, so a correct receipt and a
   surviving grandchild are both consistent with a green suite.
2. The agent must be observed while it is working. Hold every mock response, and
   wait for the mock to receive a request before stopping, or the test passes by
   killing a process that never started.
3. Every acceptance assertion needs a negative control that was observed failing.
   A control that stays green against the defect proves nothing.

## Test against a mock LLM server, never a real one without permission

Directed by the human on 2026-12-11: a mock LLM server is the default and
preferred way to test any agent behavior. Using a real LLM server for testing
requires the human's explicit permission, and without that permission it is
forbidden.

What this project must therefore preserve:

1. **Default to the mock.** Any test, acceptance check, or manual verification
   that exercises an agent must point the model at a loopback mock server. The
   fixture is `plugins/tools/ai_team/tests/bdd/support/mock_llm_server.py`
   (`MockLLMServer`, `MockScript`, `MockResponse`), and the method is
   `docs/testing/mock-llm-acceptance.md`.
2. **Ask before using a real model.** A real endpoint costs money, is slow and
   flaky, and cannot hold a response long enough to observe a live process. Do
   not reach for it because the mock is inconvenient; ask the human first.
3. **A startup check is not a test.** `--help`, a dry run, or a successful
   import proves the process starts, not that the agent runs. Verify through the
   mock with the agent actually reaching the model, and wait for the mock to
   receive a request before asserting anything.
4. **Hold the response.** A mock that answers immediately lets the agent finish
   before the observation point, so the check measures a state that no longer
   exists. Hold every response while the behavior under test is observed.

## Record a fact at the narrowest scope that owns it

Directed by the human on 2026-12-10: project memory holds only important,
cross-cutting matters. A detail that belongs to one module or component goes into
that module's own document (its `README.md` or design document); a detail that
belongs to one function or one command goes into a code comment. Never let
`MEMORY.md` accumulate trivia.

Placement rule, applied before writing anything:

1. **One function or one command** -> a code comment at the site that would be
   changed. This is the only place a reader of that code is guaranteed to look.
2. **One module or component** -> that module's `README.md` or design document,
   and for a CLI also its `docs/usage/{cli}.md` contract.
3. **Cross-cutting, or a decision that would otherwise be re-litigated** ->
   `MEMORY.md`, kept short.

Keep `MEMORY.md` navigable by indexing rather than restating: state the rule and
point at the document that holds the detail, as the mock-LLM acceptance entry does
with `docs/testing/mock-llm-acceptance.md`. A rule that needs more than a few
lines of justification is a signal that the detail belongs in a document and only
the pointer belongs here.

Test before adding an entry: if the fact would only ever matter to someone editing
one file, it is not project memory.
