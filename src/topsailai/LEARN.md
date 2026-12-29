# Learn Of Project

Lessons the agent discovered while implementing, debugging, and testing this project.
Human-required rules and decisions live in [MEMORY.md](./MEMORY.md).

## When user provides negative or corrective feedback, treat it as high-signal design constraints rather than just a code-location fix

In the auto session_name task, the user first rejected placing logic in session_manager/sql.py, then had to explicitly specify get_llm_chat(session_id="", need_stdout=False).

Lessons:
(1) proactively ask where business logic belongs when user rejects a layer;
(2) for LLM side effects that should not pollute session history or stdout, default to session_id="" and need_stdout=False without being told;
(3) negative feedback often reveals unstated architectural rules—extract and confirm them immediately.

## Capture the latency start timestamp before the operation whose overhead must be measured

When measuring first-byte latency for streaming LLM responses, the start timestamp must be captured **before** the request-creation call (`_create_with_first_byte_timeout()`), not after it. Capturing it after the request is created excludes the request-setup overhead and under-reports the true first-byte latency.

Lessons:
(1) define the measurement boundary explicitly: "first byte" should include everything from the caller's decision to start the request up to the first useful response chunk;
(2) place the start timestamp at the earliest point inside that boundary, immediately before any work that contributes to the latency;
(3) when a user reports a metric "looks wrong", verify the placement of the start and end timestamps before questioning the unit conversion or aggregation logic.

## Do not use assert for recoverable control flow that must cross a swallowing exception boundary

When `workspace/agent/agent_chat_base.py::HeavyTaskBase.block_heavy_task()` used `assert` to stop an overloaded task, the resulting `AssertionError` was swallowed by `ai_base/prompt_base.py::call_hooks_pre_chat()`, which catches all exceptions and only logs them. The agent's ReAct loop therefore never terminated, context summarization never ran, and `msg_count` grew without bound.

Lessons:
(1) Use a dedicated exception class (`HeavyTaskError`) for control-flow errors that must propagate through generic catch-all handlers;
(2) Generic hook callers should explicitly re-raise domain-specific exceptions rather than swallowing them;
(3) Any termination signal that crosses a layer boundary must be treated as part of the API contract, not as an internal invariant.

## Each layer's lifecycle must be self-contained: setup and teardown belong to the same layer

Commit `8a853e43b02b930d82746a06062d74d9033f5314` fixed a regression where the Agent2LLM message source was unset after the first turn and never re-established, causing subsequent turns to ignore injected messages. The deeper issue was a lifecycle boundary violation: User2Agent set up a per-conversation resource, but Agent2LLM's per-turn execution tore it down.

Background:
- `AgentChat._run()` in `workspace/agent/agent_shell_base.py` starts the User2Agent conversation loop and calls `self.call_hooks_pre_run()` **once** before the loop.
- That pre-run hook (`workspace/agent/hooks/pre_run_agent2llm_source.py`) registers the Agent2LLM message source via `set_agent2llm_message_source(source)`.
- Each User2Agent turn then calls `ai_agent.run()`, which executes `AgentBase.run()` in `ai_base/agent_base.py`.
- Inside `AgentBase.run()`, `_inject_runtime_messages()` calls `apply_agent2llm_message_source(self)`, which returns early if `get_agent2llm_message_source()` is `None`.

The bug:
- The old `AgentBase.run()` had `unset_agent2llm_message_source()` in its `finally` block.
- `AgentBase.run()` is a **per-turn** function; the message source was set up **once per conversation** by User2Agent.
- After the first turn completed, the per-turn `finally` cleared the per-conversation source.
- Because `call_hooks_pre_run()` is not invoked again for later turns, the source stayed `None`.
- From the second turn onward, any messages written to the Agent2LLM inject file were silently ignored.

The fix:
- Remove the premature `unset_agent2llm_message_source()` from `AgentBase.run()`.
- The source now survives for the entire User2Agent conversation.
- The file source itself clears consumed messages in `consume_messages()`, so there is no duplication or leak.
- The teardown, if needed, belongs in the User2Agent conversation loop's exit path — not inside a per-turn `finally` in Agent2LLM.

Lessons:
1. **A layer's lifecycle must be self-contained: setup and teardown must be paired in the same layer and at the same granularity.** User2Agent created the Agent2LLM message source once per conversation in its pre-run hook, so only User2Agent should destroy it, and only when the conversation ends.
2. **A per-turn function must not teardown a per-conversation resource.** `AgentBase.run()` runs once per User2Agent turn; its `finally` block is the wrong place to clean up state that outlives a single turn.
3. **If teardown is missing in the owning layer, add it there instead of borrowing another layer's cleanup.** The correct place to unset the message source is the User2Agent conversation loop's exit path, not `AgentBase.run()`.
4. **Always verify multi-turn behavior for features that inject or mutate Agent2LLM context,** because single-turn tests will not catch lifecycle mismatches.

## A value containing embedded line breaks is not a scalar for display purposes

When adding pretty-printed rendering for tool-approval arguments, the first implementation
classified only containers (dict/list/tuple/set) as "block" values and inlined everything
else. Multi-line strings therefore still rendered as a single line with literal `\n`
escapes, which was exactly the complaint the change was meant to fix.

Lessons:
(1) "Is this value block-formatted?" must be decided by how it will read on screen, not by
its Python type — a `str` containing `\n` or `\r` must be emitted as an indented block;
(2) introduce one predicate for that decision and use it at every value call site,
otherwise sibling code paths (dict values, list items, top-level keys) disagree;
(3) a rendering feature needs at least one test whose fixture actually contains an
embedded newline, otherwise the tests pass while the reported symptom survives.

## Configuration that originates as JSON may arrive as a mapping, not a dataclass

Approval rules are parsed from JSON, so a renderer that displays "which rule matched"
cannot assume attribute access. Reading `rule.name` alone silently produces empty output
for dict-shaped rules.

Lessons:
(1) when formatting data that crossed a JSON/deserialization boundary, read fields through
a helper that handles both mappings and objects;
(2) add a test that passes a plain dict rule, because that is the real production shape;
(3) prefer returning structured match results (which condition matched, its operator,
expected and actual value) over a bare boolean, so downstream layers can explain the
decision instead of re-deriving it.

## An autouse timeout fixture equal to a test's sleep turns the test into a coin flip

`tests/unit/conftest.py` sets `TOPSAILAI_TOOL_APPROVAL_DEFAULT_TIMEOUT=0.05` for speed,
while the approval integration test sleeps `0.05` before approving. The wait budget and the
approval delay are identical, so the result depends only on thread scheduling.

Lessons:
(1) when a test fails intermittently, compare its own timing constants against global
autouse fixtures before suspecting the new code;
(2) before reporting a failure as a regression, reproduce it at pristine `HEAD` in an
isolated `git worktree` — that converts a suspicion into evidence;
(3) never express a wait budget and the event that must arrive inside it as the same
constant; drive the event with a `threading.Event` instead of a fixed sleep.

Pristine-worktree attribution is mandatory before calling a failure a regression:
run the same failing file with the same flags at the same HEAD in an isolated
worktree, force `PYTHONPATH` to its project and source roots, and print the
imported production module's `__file__` to prove it resolves inside that tree;
an editable installation can otherwise silently import the modified checkout.
Keep evidence under the workspace `.tmp`, record exact failures and per-run
results on both trees, then remove the owned worktree and log its removal.
Identical failures establish a pre-existing baseline; non-reproduction alone
establishes neither causation nor a confirmed root cause.

During native-SSE verification at `6fd1862eb163e1be95e0b4b8bb389efa8f45107d`,
`tests/bdd/test_instruction_message_integrity.py` (10 failures),
`tests/bdd/test_session_meta_name.py` (1 failure), and
`tests/bdd/test_session_name_startup_context.py` (2 failures) reproduced the same
failures at pristine HEAD and were classified PRE-EXISTING.
`test_raising_timeout_uses_injected_exception` passed three reruns on each tree;
the prior failure was classified FLAKY/transient, not established as caused by
SSE. Verified import isolation prevents false baseline comparisons, while
repeated runs prevent one transient result from being labelled a regression.

## Verify feature enablement and reachable execution paths before implementation, testing, or optimization

The native tool-call incident review initially treated tool-shaped messages appearing in a non-native request as evidence that non-native execution could produce them, but source tracing showed that only native mode creates new `tool_calls` and `tool_call_id` values; non-native mode can only replay structures inherited from earlier native history after persistence, restart, or a mode transition. This distinction also exposed that BDD scenarios running with native mode disabled were valid cross-mode compatibility tests but were not faithful reproductions of the original native incident.

Lessons:
1. Before developing a feature, write down its complete enablement predicate: configuration flags, model/provider capabilities, startup-time auto-detection, runtime overrides, and lifecycle transitions.
2. Separate producers from carriers and consumers. A structure observed on a path may have been inherited from an earlier enabled path rather than created under the current configuration.
3. Build a reachability matrix covering enabled, disabled, transition, persisted-history, and restart cases before selecting implementation points or test configurations.
4. Match at least one regression test to the exact production enablement state that caused the incident; label transition and compatibility scenarios separately instead of presenting them as faithful reproductions.
5. Before optimizing disabled-mode work, verify whether the boundary also protects data created while the feature was previously enabled; this prevents a locally reasonable gate from removing the final compatibility safeguard.
6. In this project, `build_parameters_for_chat()` in `ai_base/llm_control/base_class.py` must keep its request-boundary calls to `normalize_message_tool_calls` and `drop_orphaned_tool_messages` mode-independent: the earlier cleanup sites in `workspace/context/agent.py` and `ai_base/llm_hooks/hook_before_chat/tool_call_pairing.py` are already gated by `TOPSAILAI_USE_TOOL_CALLS`, so adding the same gate at the request boundary removes the final safeguard for inherited native history and reopens the provider 400 `No tool call found for function call output with call_id ...`.

## Abandoned User2Agent turns must bypass completion side effects and restore turn accounting

When `LLMBackToChatError` abandons a failed User2Agent turn, reading a replacement message is not sufficient: falling through normal completion handling can run success/final hooks, persist a fake answer, reset session state, or consume the finite-turn budget. Handle Back with explicit local state, invoke the failure hook once, normalize and revalidate fresh input, guard all completion-only effects, and restore `curr_count` before naturally starting the next iteration. This prevents old-message replay, false completion records, and premature finite-run termination without confusing Back with the request-level retry that remains inside `LLMModel.chat()`.

## A broad OpenAPI union does not prove each discriminated variant accepts every union member

The deployed JEV schema described `Question.criteria` as either an object or array for all question types, but live validation required score criteria to be an ordered array of 2–10 string, object, or array levels. The Tool incorrectly reused choice's object criteria rule for score, so locally accepted score requests always failed upstream.

Lessons:
1. When one schema field is shared by discriminated variants, verify each variant's semantic constraints instead of applying the broad union uniformly.
2. For a newly supported remote variant, pair contract inspection with one minimal live boundary probe when the published schema omits runtime validators.
3. Encode the confirmed variant-specific shape in the LLM-facing Tool contract and assert both local rejection boundaries and the exact HTTP wire payload so an apparently schema-valid but unusable request cannot regress.

## Cleanup retries must settle independent resources despite process uncertainty

Trigger: a cleanup-debt retry returned immediately when process inspection or termination failed, leaving owned channels open. Action: while holding the exact cleanup lease, capture the process outcome, always attempt channel closure, retain unresolved process debt, and propagate host interruption only after independent cleanup. This prevents one uncertain cleanup domain from leaking resources owned by another domain without weakening process-signal authorization.

## Exception aggregation must distinguish shared ancestry from cycles

In Hooks cleanup, independently raised failures can share an outer `__context__` or an existing cause descendant. Whole-graph intersection therefore cannot decide whether attaching a diagnostic is safe: preserve shared DAG ancestors, reject only the specific edge whose target can already reach its source, and retain an independent diagnostic through an acyclic aggregate at another attachment point instead of dropping it. Verify retention by exception-object identity plus recursion-stack cycle detection across causes, contexts, and exception-group members. This prevents legitimate cleanup diagnostics from being discarded while retaining the primary host interruption.

## Cleanup ownership must be armed before every fallible handoff and mutation

Trigger: U04 review found that temporary storage created before allocation completion, backend construction, or cleanup could lose its recovery owner, and that one successful debt retry could be mistaken for complete settlement.

Action: arm a stable cleanup debt before deletion, retain storage-only ownership before backend construction, preserve the primary interruption while attaching recovery authority, and report success only after every process, channel, and storage obligation is confirmed settled; treat confirmed path absence as idempotent cleanup and keep best-effort logging outside cleanup state transitions.

Why this prevents recurrence: every failure window retains an exact owner and tests cover partial allocation, handoff interruption, multiple debts, cleanup interruption, missing paths, and logging failure instead of validating only the normal cleanup path.

## Cooperative deadlines and security validation require checks at every authority boundary

Trigger: U07 review found that a late low-level I/O result could permit later non-cleanup I/O, malformed nested policy values could raise before stable error mapping, and interpreter validation did not fully repeat identity, metadata, named-path, and ancestry checks after reading.

Action: place cooperative checkpoints immediately before and after each relevant low-level operation and composite validation call; perform exact resource-free structural validation before locks or filesystem access; and route Python and shebang interpreters through one post-read revalidation path covering complete identity, security metadata, named path, and ancestors.

Why this prevents recurrence: every late result is observed before another non-cleanup side effect starts, malformed public inputs fail with stable tokens and zero I/O, and interpreter authority cannot survive byte, metadata, path, or ancestry replacement races.

## Nonretryable uncertainty must be enforced at every cleanup entry point

The artifact descriptor ledger originally rejected an uncertain close only during bulk cleanup, while direct `close()` and its `close_descriptor()` alias could re-enter first from the public exception handler and retry a historical descriptor integer. When an operation records an ambiguous outcome, every public and internal entry point capable of repeating that operation must reject the uncertain state before authority mutation or I/O; tests must cover each individual alias plus the real composed recovery order with actual identifier reuse, not only the final bulk-cleanup path. This prevents an earlier cleanup stage from bypassing a safeguard implemented only in a later stage.

## A per-file test runner must preserve both import roots, isolate temporary trees, and bound process concurrency

Trigger: the repository-mandated `tests/run_tests.py` passed focused tests but failed 25 files when each file ran from `tests/unit`, privilege-dropping children traversed a shared pytest temporary tree, and ten concurrent process-heavy files exhausted deadline budgets.

Action: construct each child `PYTHONPATH` from both the project root (for `tests.*`) and source root (for `topsailai`), assign each file a task-scoped basetemp below a minimally traversable `0755` root, and use bounded worker concurrency that the deadline-sensitive process tests can sustain.

Why this prevents recurrence: the runner now preserves isolated per-file imports, lets unprivileged children reach only their owned temporary hierarchy without widening source permissions, and avoids turning host contention into false deadline regressions.

## A shared test harness fixture change can break sibling tests that build their own synthetic fixture

When the LLM first-byte exhaustion harness's `expected_body` was corrected to include `parallel_tool_calls` (matching production `build_parameters_for_chat()`), a sibling unit test in `tests/unit/test_topsailai_u5_exhaustion_acceptance.py` that constructs its own synthetic request body and compares it against the same `expected_body` started failing. Per-file verification of the changed harness did not catch it; only the full runner did.

Lessons:
1. When changing a shared test fixture or expected-value constant, grep for every consumer that builds its own copy of that value, not just the harness that owns it.
2. Verify a shared-fixture change with the full suite (or at least every file that imports the fixture), because per-file verification only covers the owning harness.
3. Treat a new failure that appears after a test-infra fix as a coupling signal, not as an unrelated flake.

## A presentation update must be triggered where the value is produced, not only where it is consumed

Trigger: the terminal title kept showing `host:session_id` after the agent auto-generated a session name. Three defects combined: the title was refreshed at session start, before the asynchronous naming thread could produce a name; the end-of-turn refresh sat *after* `if reached_times_limit: break`, so every `times=1` entry never applied the name at all; and `_async_update_session_name()` never notified `terminal_title` when the name was actually stored.

Action: notify the presentation layer from the producer (`_refresh_terminal_title_after_rename()` right after a successful `update_session_name()`), move the consumer-side refresh before the loop-exit check, and add `force` plus `reset_terminal_title_cache()` so a cached title cannot suppress a later write after the terminal overwrote it on its own.

Why this prevents recurrence: a value produced asynchronously has two distinct moments — when it is stored and when it is displayed. Refreshing only at fixed checkpoints silently misses the value whenever the checkpoint precedes production, and a cache keyed on the rendered string then makes the miss permanent. Tests must assert the ordering (refresh happens before the exit check) and the producer-side notification, because a test that only checks "the title module works" passes while the title never updates.

## A prompt that no terminal can display must be echoed at the lowest shared layer

Trigger: with `TOPSAILAI_INPUT_PIPE_ENABLED=1` and stdin not a TTY, `input_from_pipe()` never spawned a terminal helper, so the prompt was never written anywhere. The session turn prompt, the project-workspace lock prompt, and the tool-approval prompt were all silently invisible, and the operator could only see the answer appear out of nowhere in the tee log.

Action: echo the prompt with a plain `print(prompt, flush=True)` in the `elif prompt:` branch of `input_from_pipe()` (after the helper-spawn block), and echo it in the `ask_decision` degradation guards after moving `_build_prompt()` above them. Never use `print_info()` for this: it routes through `print_with_time` and returns early when `env_tool.is_print_enabled()` is false, which is exactly the non-interactive case being fixed.

Why this prevents recurrence: fixing only `workspace/input_tool.py` would have left the lock and approval prompts invisible, because all three callers funnel through `utils/input_tool.input_from_pipe()`. The echo belongs at that shared layer so every caller inherits it, and the `print_info()` gate is the trap that makes an apparently correct fix produce no output at all.

## A control-plane handler must deliver intent, never block on a human answer

Trigger: the pause feature was first considered as a handler that waits for the operator's continue answer. The control transport requires a correlated response frame within a short default budget, the handler runs on the shared control thread, and the protocol has no channel to return a human answer, so a blocking handler would time out the CLI, starve `heartbeat` and `hard_interrupt`, and lose the answer.

Action: split delivery from execution. The handler atomically writes a session-scoped JSON marker and returns `pause_requested`; the agent main thread consumes the marker at a safe point and blocks on the existing runtime input channel. Keep the same contract as `hard_interrupt`: acceptance never means the agent has already reacted.

Why this prevents recurrence: any future control action that needs a human decision must follow the same two-stage shape, and the marker must carry the prompt, wait budget and timeout policy because those values cannot travel back through the response frame.

## A new session-scoped file must be registered in the ownership whitelist

Trigger: the pause marker `{session_id}.{pid}.session.agent2llm_pause.flag` would have been treated as malformed evidence by `context/session_activity.py::_OWNER_SUFFIXES`, making `can_clean()` return UNKNOWN and blocking session cleanup permanently.

Action: register every new `*.session.*` suffix in `_OWNER_SUFFIXES` in the same logical unit that introduces the file, and extend `workspace/agent_shell.py::_cleanup_stale_interrupt_flag` so a restarted process never inherits the leftover state.

Why this prevents recurrence: the whitelist is a regex of known suffixes, so an unregistered file is not merely ignored — it actively prevents cleanup of the whole session. Adding the file and its ownership registration together keeps the two lists from drifting.

## A step list must be normalized at the parse boundary, not skipped at each consumer

Trigger: the LLM answered with a JSON array of bare scalars, `["fix: wait for the channel before the first inventory publish"]`. `format_response_finally()` called `update_response_item(item)` on that `str`, raising `AttributeError: 'str' object has no attribute 'get'` and killing the whole User2Agent turn after the work was already finished.

Action: add `_normalize_response_items()` in `ai_base/llm_control/message.py` and call it at every exit of `format_response()` plus at the top of `format_response_finally()`, converting each non-dict item into `{"step_name": "thought", "raw_text": <text>}`. Keep a defensive `isinstance` guard in `update_response_item()` and in the single-element branch of `fix_llm_mistakes()`.

Why this prevents recurrence: the guard asymmetry was the real defect — the multi-element branch skipped non-dicts while the single-element branch did not, so the same malformed payload crashed or survived depending only on array length. Skipping is also the wrong repair: it moves the crash downstream into `pre_execute()` (`step["step_name"]` raises `TypeError`) and silently discards the model's text. Normalizing once at the parse boundary establishes the invariant "every step is a dict" for all consumers, and the negative control (removing the normalization re-introduces the original `AttributeError`) proves the tests actually guard it.

## A workspace value read at import time must be re-applied, not just assigned

Trigger: the session agent driver never exported the target session's `project_workspace` into its own process, so the analysis agent ran with an empty `TOPSAILAI_PROJECT_WORKSPACE`. Assigning the variable alone was still not enough: `topsailai/tools/skill_tool.py` calls `reload()` at module import time and scans `{TOPSAILAI_PROJECT_WORKSPACE}/.topsailai/skills`, and the driver imports `topsailai.workspace.agent_shell` at module level, which pulls that module in before any assignment can happen. A probe with a unique skill token showed `before set: False / after set no reload: False / after reload: True`.

Action: add `apply_project_workspace()` / `restore_project_workspace()` in `scripts/session_agent_driver/session_agent_driver.py`, resolve the workspace as stored session value -> `TOPSAILAI_PWD` -> `os.getcwd()`, write both `TOPSAILAI_PROJECT_WORKSPACE` and its `TOPSAILAI_PROJECT_FOLDER` alias, and call `topsailai.tools.skill_tool.reload()` only when the value actually changes. Apply it at driver startup and again before each analysis round, restoring the previous values on every exit path.

Why this prevents recurrence: any module that reads an environment variable at import time freezes that value for the process lifetime, so mutating the variable later silently leaves the derived state stale. The fix must pair the assignment with an explicit refresh of the derived state, and the refresh must be conditional so repeated rounds do not rescan the skill folders. A test that only asserts the variable value passes while the agent still sees the old skill prompt, so the test must observe the derived state, not just the variable.

## A default argument that reads the environment freezes the value at import time

Trigger: `tools/cmd_tool.py::exec_cmd` declared `cwd:str=EnvReaderInstance.project_folder`. Python evaluates default arguments once, when the `def` statement executes, so the folder was captured during `import topsailai.tools.cmd_tool` and never refreshed. A probe that set `TOPSAILAI_PROJECT_WORKSPACE=/tmp` after import still ran the command in the import-time folder. The same expression also produced `''` when all three source variables were unset, because `EnvironmentReader.get()` returns the `default` (`None`) only for a missing key while `project_folder` chains three `or` reads that end in `''`; `subprocess.Popen(cwd='')` raises `FileNotFoundError: [Errno 2] No such file or directory: ''`, whereas `cwd=None` legitimately inherits the process working directory.

Action: declare `cwd:str=None` and resolve inside the body with `if not cwd: cwd = EnvReaderInstance.project_folder or None`. The `or None` tail is required because the resolved folder can itself be empty. Cover the signature default, both empty spellings (`None` and `''`), the omitted argument, a post-import folder change, an empty resolved folder, and an explicit value that must win.

Why this prevents recurrence: a default argument is evaluated at definition time, so any environment read placed there silently becomes a process-lifetime constant and no later configuration change can reach it. `if not cwd` alone is also insufficient when the fallback source can return `''`, because the guard re-assigns the same fatal empty string. The negative control matters here: reverting only the signature and the body guard made 4 of the 6 new tests fail, which proves they observe the resolution behavior rather than merely the parameter name.

## A bare `git commit` commits the whole index, so staged foreign work gets swept in

Trigger: `git add <4 own paths>` followed by a bare `git commit -m "..."` produced commit `c8e93276` containing 6 unrelated `topsailai_connector` files that another agent had already staged. The intent was to commit only the 4 file-tool files, and `git add` did limit what was newly staged, but `git commit` without a pathspec commits every entry already in the index.

Action: always commit with an explicit pathspec, `git commit -m "<message>" -- <path1> <path2>`, and note that `-m` must precede `--` because everything after `--` is parsed as a path. Verify immediately with `git show --name-only --format="" HEAD` and assert the file list matches the intended set exactly.

Why this prevents recurrence: in a workspace shared by several agents, the index is shared mutable state that any agent can populate at any time, so "I only added my files" is not evidence that "only my files will be committed". The pathspec form makes the commit's file set explicit and independent of what else happens to be staged. A post-commit `--name-only` check is the only reliable proof, because the commit succeeds silently either way and the contamination is invisible in the message.

## A retry-segment reset must not re-authorize an additive request-wide side effect

Trigger: null-response recovery reset its injection flag when a different retryable error interrupted the null streak, even though the previously injected recovery message remained in the same request list. A later qualifying streak could therefore append another identical message and grow every subsequent retry payload.

Action: separate segment-local state from request-wide state: reset only the consecutive-null counter on an intervening error, keep one request-wide `injected_for_request` guard until request-final cleanup, and verify the real HTTP/SSE request bodies across both continuous and interrupted streaks.

Why this prevents recurrence: retry classification may restart many times inside one bounded request, but an additive side effect that remains live must not be re-authorized until its owner removes it. The request-wide guard makes message growth constant rather than proportional to the number of retry segments.

## An open merge in a shared repository blocks every partial commit

Trigger: `git commit -m "..." -- <5 own paths>` failed with `fatal: cannot do a partial commit during a merge`. Another agent had an open merge in the same repository (`MERGE_HEAD` present, one conflict in a sibling project's `MEMORY.md`). Git refuses a pathspec commit for the whole duration of a merge, no matter how narrow the pathspec is, so the pathspec discipline that normally isolates a commit from foreign staged work is not sufficient on its own.

Action: detect the merge state before committing with `ls .git/MERGE_HEAD` and `git diff --name-only --diff-filter=U`. When a merge is open, do NOT conclude it with `git commit` and do NOT abort it with `git merge --abort`: concluding sweeps in every foreign staged entry, and aborting destroys another agent's in-flight resolution. Poll until the owning agent concludes the merge, then re-verify the index and the own files before committing.

Why this prevents recurrence: the merge is repository-wide state owned by whoever started it, so a commit that looks locally correct is rejected by a condition that has nothing to do with the change. Both obvious workarounds are destructive to another agent's work, and the conflict file here belonged to a sibling project outside this workspace. Polling is the only action that neither corrupts the merge nor abandons the commit. Re-checking the index afterwards matters too: the index changed twice during the wait, and the foreign staged entries disappeared only when the merge commit landed.

## Hook handler assertions must identify the configured resource instead of assuming a fixed position

Trigger: adding a second bundled `error_llm_chat_attempt` module made a discovery test read the first bundled handler instead of its configured `observer.py` plugin, even though dispatch order remained valid.

Action: locate the expected handler by its stable identity before asserting its return value or error, while retaining separate assertions for terminal handler ordering.

Why this prevents recurrence: bundled Hook resources can expand without changing the configured plugin contract, so identity-based assertions verify the intended resource and do not fail merely because another valid handler is inserted earlier.

Recurrence on 2026-11-24: adding the bundled `before_input_message/modules/run_hook_scripts.py` broke 8 pre-existing tests in two files, all of them asserting an exact handler list or unpacking a fixed 3-tuple. The earlier entry was already in this file and did not prevent it, because it described how to write a new assertion rather than what to check before adding a bundled resource.

Action (extended): before adding any file to a point's `modules/` or `scripts/` folder, grep the test tree for exact handler-list assertions and fixed-arity unpacking of `result.handlers`, and convert each one to identity-based selection in the same logical unit. `_discover()` always merges the internal folder with configured selections, so a bundled member is a permanent participant in every invocation of that point, including tests that configure only their own fixtures.

Why the extended step matters: the failure is invisible in the new tests, which pass because they assert about the new resource. Only the pre-existing files that assert about their own fixtures fail, and they fail with a list that is one element longer than expected — a symptom that reads as an executor defect rather than a test-scoping defect. Selecting by identity also keeps the assertion meaningful: it still proves the fixture Modules ran in name order, which a length-only or prefix-only fix would stop proving.

## Hoisting a statement across a conditional boundary is a behaviour change, not a refactor

Trigger: while adding a post-answer persistence guard, `self.last_message = answer` was moved out of an enclosing `if answer:` block so the recovery branch could restore the answer after a failed write. The pre-existing sibling test `test_run_with_agent_end_process_exception` then failed with `'' != {'role': 'assistant', 'content': 'Last message'}`: with an empty answer the unconditional assignment overwrote the message that the `AgentEndProcess` branch had just stored.

Action: treat any edit that changes a statement's enclosing condition as a behaviour change. Re-read the surrounding block before moving a line, keep the original guard when the moved statement must not run on an empty value, and re-run every sibling test file of the enclosing function, not only the new targeted test.

Why this prevents recurrence: the new test could not observe the defect because it always supplied a non-empty answer, so only the pre-existing test that exercised the empty-answer path caught it. A targeted test proves the new branch works; it cannot prove the old branches still work, because it never enters them. Attributing the failure at pristine `HEAD` in an isolated worktree first was what separated a real regression from a stale expectation, and the fix was one restored `if answer:` guard rather than a rewrite.

## A retry loop is only bounded if the function it calls can return

Trigger: the disk-growth issue named two unbounded prompt loops, `ai_base/agent_types/tool.py:346` and `ai_base/llm_base.py:659`. Both were real `while True` structures, yet neither was the spinner that produced 51.75 GB. Both funnel through `workspace/input_tool.py::input_one_line`, which caught every `EOFError` and `continue`d. With stdin at `/dev/null` the read raised `EOFError` immediately and forever, so the prompt re-printed without bound. The retry helper's own bound (`max_invalid_choices=3`, `EOFError` returns `"exit"`) never received a return value at all.

Action: when auditing a loop for boundedness, follow the call chain into the function that supplies the loop's exit condition. A bound expressed in the caller is worthless if the callee converts the terminating signal into a retry. Distinguish the two meanings of the same exception: a pipe EOF marker ends one message and more may arrive, while a closed stdin can never answer. Propagate the condition in the second case and reprompt only in the first.

Why this prevents recurrence: reading the loop body alone shows a `continue` and a bound, which looks safe. The defect lives one frame down, where `except EOFError: continue` silently converts the only terminating signal into another iteration. Fixing the two named sites would have left the producer intact, and the measured evidence proves it: the bounded implementation writes 117 bytes and exits, while a deliberate reproduction of the old behaviour wrote 1,301,180 bytes in five seconds. A negative control that reproduces the old behaviour is what makes the byte measurement meaningful rather than trivially zero.

## A retry bound is only real if the function it calls can return

Trigger: the closed-writer FIFO path was reported as returning an empty string and hot-spinning. Real-FIFO probes showed the opposite: `input_from_pipe` slept `0.01s` per iteration and never returned at all when `timeout=None`, which is the production default. A caller-side `for _ in range(999)` counter could never help, because the callee never returned to be counted.

Action: fix the callee first, then add the caller bound as a second layer. `select()` reports a FIFO readable only after a writer has connected, so a readable descriptor that yields no bytes means the writer opened and closed without sending data. Treat that as a closed channel: raise `EOFError` when the caller asked for it, otherwise return the empty result. Use `EOFError` as the exhaustion signal for every retry bound, because all existing callers already treat it as "the input channel ended"; returning an empty message would only move the retry loop one level up.

Why this prevents recurrence: a bound in the caller looks like a complete fix and passes any test that stubs the callee to return quickly. The defect is that the callee blocks, so the counter is never reached. The negative control is what proves it: the same FIFO test timed out at 60 seconds on pristine `ed8c982f` and passed after the fix, and the pristine sleep-call count was 93 versus 0. A test that only asserts "the caller stops after N attempts" would pass on both trees.


## A path-spelling bug must be tested at the boundary that produces the spelling, not at the comparison helper

Trigger: the reaper refused every session deletion with `unverified recorded home`. The database records `topsailai_home` with the folder-constants value (`os.path.abspath`, symbolic links unresolved), while the reaper child received `Path(home).resolve()`, which follows the symlinked home. The two spellings could never match.

Action: treat the folder constants as the single authority for the home spelling and normalize every comparison site with the same function (`os.path.abspath(os.path.expanduser(...))`), never `Path.resolve()`. Note that `Path.absolute()` is not equivalent either: it keeps `..` segments that `os.path.abspath` collapses.

Why this prevents recurrence: the first regression test I wrote exercised `SessionActivityProbe` directly with a symlinked root and a symlinked recorded home, and it **passed on the pristine tree**. Both sides used `Path.absolute()`, so they agreed with each other and the bug was invisible. The defect lived one layer up, in the reaper that produced the child's `TOPSAILAI_HOME`. Only a test at that boundary — asserting the value passed to `--home`, to the probe root, and to `_configure_child_logging` — failed on pristine and passed after the fix. A comparison helper can be perfectly consistent internally while every caller feeds it two different spellings, so the test must observe the value where it is produced. The negative control is mandatory: run the new test on a pristine worktree and confirm it fails there, otherwise a green suite proves nothing.

## A `BaseException` exit command bypasses the `except Exception` handler that owns the completion write

Trigger: typing `q` to end an interactive session left the session metadata at `status: interrupted` instead of `completed`. `q` is in `DESCRIPTION_EXIT_SET` in `utils/instruction_tool.py`, and that path calls `sys.exit(0)`, which raises `SystemExit`. `AgentChat.run()` in `workspace/agent/agent_shell_base.py` sets `completed = True` only after `self._run(...)` returns, and its handler is `except Exception`, which never sees a `BaseException`. The `finally` block then skips `update_session_meta_status` because `if completed:` is still false, so the metadata keeps `running` and the `atexit` handler `_finalize_on_exit` rewrites it to `interrupted`.

Action: when a completion or finalization write is gated by a flag set on the normal return path, enumerate every way the guarded call can be skipped, including `BaseException` subclasses such as `SystemExit` and `KeyboardInterrupt`. Treat a deliberate exit command as a normal end of the session: set the completion flag and re-raise so the requested exit code still propagates, and keep `error` and `interrupted` reserved for genuine failures.

Why this prevents recurrence: the `atexit` fallback is not the defect, it is the messenger. It cannot distinguish a deliberate exit from a crash because the only signal it receives is "the status is still `running`". Fixing the fallback would corrupt the crash case, so the fix must land where the completion write is skipped. The probes also show why reading the code alone is not enough: `except Exception` looks like it covers the run, and `if completed:` looks like a correct guard, yet the two together silently convert a normal exit into an abnormal one. The negative control matters here too — the same probe without the `SystemExit` leaves `completed`, which proves the exit path is the only difference.

## A pathspec commit takes the working tree, so it silently discards hunk-level staging

Trigger: `agent_shell_base.py` contained my 12-line `SystemExit` branch plus another
agent's uncommitted db-io work in two separate hunks. I staged only my hunk with
`git apply --cached --unidiff-zero`, verified the index held exactly those 12 lines and
that the two foreign hunks were still unstaged, then ran
`git commit -m "..." -- <three paths>`. The commit `b389d3ee` came out as
`335 insertions(+), 4 deletions(-)` and contained all three hunks, including the foreign
db-io code. The working tree was left clean, so the foreign work had been absorbed.

Action: `git commit -- <pathspec>` does not commit the index for those paths; it commits
the working-tree content of those paths, so any hunk-level staging is bypassed. When a
file contains both my change and foreign uncommitted work, a pathspec commit cannot
isolate my hunk. Either commit the index without a pathspec after proving the index holds
only my files, or isolate the change in a separate file or worktree. Verify with
`git show --name-only --format="" HEAD` **and** `git show HEAD -- <file> | grep '^@@'`,
because the file list alone cannot reveal that extra hunks were swept in.

Why this prevents recurrence: the two safeguards I relied on each looked sufficient and
were not. The pathspec form protects against foreign *files* already in the index, and
hunk-level staging protects against foreign *hunks* in the same file, but the pathspec
form re-reads the working tree and therefore cancels the hunk-level staging. The
insertion count was the only visible signal, and it appeared after the commit had already
landed. Checking the hunk list of the committed diff is the only reliable proof, since a
contaminated commit and a clean one both succeed silently with the same message.

## A test-only import path that omits a package the production code imports is a latent failure

Trigger: `make cli-unit-test` reported 9 failures. Five of them were
`ModuleNotFoundError: No module named 'topsailai'` raised inside subprocess-based
tests. `Makefile` set `CLI_PYTHONPATH := $(CLI_ROOT)` only, but
`cli_topsailai/colors.py` imports `topsailai.utils.ansi_color`, and the
`topsailai` package lives at `/TopsailAI/src/topsailai` — one level above
`SRC_ROOT=/TopsailAI/src`. In-process tests never noticed because the editable
install already provided `topsailai`; only tests that spawn a child with an
explicit `PYTHONPATH` inherited the truncated path.

Action: when a test harness sets `PYTHONPATH` explicitly, derive it from the
imports the code under test actually performs, not from the directory layout of
the test tree. Add `$(SRC_ROOT)` and verify no shadowing is introduced: check
that no `$(SRC_ROOT)/tests` and no `$(SRC_ROOT)/cli_topsailai` exist, because
either would silently take precedence over the intended `cli/tests` and
`cli/cli_topsailai`.

Why this prevents recurrence: an editable install masks a truncated
`PYTHONPATH` for every in-process test, so the defect is invisible until a test
spawns a subprocess. The failure then looks like a product bug in an unrelated
area rather than a harness configuration error. The shadowing check is the part
that cannot be skipped: widening a `PYTHONPATH` is only safe after proving the
new entry does not contain a same-named top-level package, and here the comment
that justified the narrow path was itself correct about the project root while
silently omitting the source root.

## A capability probe that depends on the host must be pinned by the test that does not test it

Trigger: `test_r11_agent_launch_background_dispatches_selected_mechanism` failed
with `assert 4 == 0` and stderr `tmux does not support new-session -e`. The test
monkeypatched `submit_terminal` and `_prepare_environment` but not the capability
probe, so `resolve_mechanism()` called the real
`_tmux_supports_environment_option()`, which requires tmux >= 3.2 while this host
runs 3.0a. The test's own docstring says it proves "a background terminal
mechanism reaches the terminal submit path" — dispatch, not version support.

Action: identify every host-dependent probe on the path under test and pin it,
even when the test is not about that probe. Here the probe is imported inside the
function body (`from cli_topsailai.project_scope import
_tmux_supports_environment_option`), so the patch target is the defining module
attribute, not the importing module. Keep a separate test for the probe's own
version parsing so pinning it does not remove coverage.

Why this prevents recurrence: a test that asserts a dispatch outcome while
silently depending on an installed binary version passes on the developer's host
and fails on any host with an older tool, which reads as a product regression
rather than an environment difference. Pinning the probe makes the assertion
match the stated intent, and the negative control is direct: the same test failed
before the patch and passed after it, with the rest of the file unchanged at 159
passed.

## A sort key on a coarse timestamp needs a deterministic tiebreaker

Trigger: `test_workspace_hostname.py::test_temporary_session_and_task` failed
intermittently. `discover_log_files()` sorted only by `x["ctime"]`, and two files
created within the same clock tick shared an identical `ctime`
(`1794675567.345807552` for both), so the final order followed `os.listdir`
order and changed between runs.

Action: when a sort key can collide, add a stable secondary key derived from the
data itself (here the filename) rather than relying on input order. Verify the
collision exists before changing the key, so the fix targets a real tie instead
of a suspected one.

Why this prevents recurrence: filesystem timestamp granularity is coarser than
the operations that create files, so "created at different times" does not imply
"different ctime". A single-key sort looks correct and is correct whenever the
timestamps differ, which is why the failure appears only under fast execution and
reads as flakiness rather than a defect.

## A capability probe that gates a feature needs a working degraded form, not a fallback to another mechanism

Trigger: the CLI rejected tmux older than 3.2 because `new-session -e` does not
exist there, and `_wrap_command_for_agent_mode` silently fell back to dtach/raw.
The host runs tmux 3.0a, so `--agent-mode tmux` could never be used even though
old tmux can forward the environment perfectly well.

Action: branch on the capability probe and keep the same mechanism. Old tmux
still execs the command directly, so the same `KEY=value` pairs are passed as
arguments to `env` instead of through `-e`. A probe that only decides "reject or
downgrade" is a missing implementation, not a compatibility check.

Why this prevents recurrence: the probe was correct and the fallback was
documented, so the code looked deliberate. The defect was that the degraded form
was never implemented, and a silent downgrade hides it: the user asks for tmux
and gets dtach with only a warning. Verify the degraded form on the real old
binary, because the capability probe cannot tell you whether the substitute
works.

## Tmux re-parses its whole command line, so a trailing `;` in any argument breaks the launch

Trigger: forwarding `TOPSAILAI_DISABLED_TOOLS=agent_tool;story_tool;` through
`env` made tmux fail with `unknown command: TOPSAILAI_TEAM_AGENT_SESSION_NEED_SAVE_MESSAGE=`
and the session never started. The same failure occurs on the argv path, so
"one argv element per pair" does not protect the value.

Action: escape only a **terminating** `;` (`pair[:-1] + r"\;")` before handing the
pair to tmux, in both the `-e` and the `env` positions. Do not escape every
semicolon: measured on tmux 3.0a, escaping all of them makes the launch succeed
but corrupts the value to `agent_tool\;story_tool;`, because an interior `;` is
already part of the same token and stays literal.

Why this prevents recurrence: the failure is silent in the worst way — the
session simply never appears, and the error names a different variable than the
one that was malformed. Both plausible fixes look reasonable: escaping nothing
fails loudly, escaping everything fails quietly by corrupting data. Only a
readback of the value the child actually received distinguishes them, so the
test must assert the received value, not the command string.

## A probe harness must reproduce the production invocation shape

Trigger: three successive tmux probes reported "no output" and I nearly
concluded the `env` forwarding was broken. The wrapper emits a command without
`-d`, so it needs a real terminal; my harness ran it under `bash -lc` and got
`open terminal failed: not a terminal`. Later probes put pipes and quotes inside
the inner command, which tmux's own parser split, and one probe passed a key that
`_ENV_KEYS` filters out, so the value observed came from the inherited
environment instead of the forwarded pair.

Action: before trusting a probe result, confirm it matches production on every
axis that matters: the same flags (`-d` when no TTY is available), an inner
command free of characters tmux itself parses (`;`, `|`, quotes), a key that the
production filter actually forwards, and a persistent server so one run's
teardown does not invalidate the next. Read back the value the child received
rather than the command string.

Why this prevents recurrence: a probe that fails for harness reasons is
indistinguishable from a probe that fails for product reasons, and the natural
reaction is to "fix" working code. Three of my four failures were harness
defects. The one real defect (the argv path) was found only after the harness was
corrected, and it would have shipped had I trusted the earlier noise.

## A counting helper that returns 0 on failure makes every threshold comparison silently true

Trigger: session `wa-fc746aa24c8c` stopped summarizing. `count_tokens()` called
`encoding.encode(text)` without `disallowed_special`, so a tool result containing
the literal string `<|endoftext|>` (from a `strings` dump of a Go binary) raised
`ValueError`, and the blanket `except Exception` returned `0`. The caller then
compared `estimated_after_tokens(87914) >= current_tokens(0)`, which is always
true, so summarization was skipped 276 times while the context grew from 22 to
742 messages and 327k tokens.

Action: count literal special-token text as ordinary text with
`encoding.encode(text, disallowed_special=())`, and never let a counting failure
masquerade as a real zero. A helper whose failure value is a valid measurement
cannot be distinguished from a genuine measurement by any caller.

Why this prevents recurrence: `0` is a legal token count, so every downstream
comparison treats the failure as "the context is empty". The same zero also made
`_check_dynamic_summary_feasibility()` compute `safe_input_tokens = 0 * 1.05 = 0`
and pass the model-capacity guard vacuously, disabling the very guard that should
have stopped an oversized request. The failure is silent in the worst way: the
quantity trigger still logs "threshold exceeded", so the session looks like it is
summarizing while it grows without bound. Two further traps made this hard to
attribute: the operator's report pointed at a missing environment variable, and
the earlier runtime override era had already raised the ceiling to `1000000`
(`summary_safe_limit=961808`), yet all 118 skips in that window still reported
`estimated_summary_not_smaller`, which proves no configuration value could fix
it. Verify a suspected configuration cause by checking whether the symptom
survives a period when the configuration was already generous.

A second lesson: fixing the counter does not rescue a session that is already
oversized. With `MODEL_MAX_CONTEXT_DEFAULT=256000`, `MAX_COMPLETION_TOKENS=30000`
and an `8192` margin, `summary_safe_limit=217808`, while the real prompt was
303018 tokens, so the corrected count now blocks with
`summary_input_exceeds_safe_limit` instead of skipping. The fix restores correct
diagnosis and prevents recurrence in new sessions; an already-overflowed session
needs a restart or a genuinely larger model capacity, and that distinction must be
stated rather than presented as a complete repair.

## A failure value that is also a valid measurement needs a fallback, not just a fix

Trigger: after fixing `count_tokens()` to accept literal special tokens, the same
class of defect remained reachable through any other counting failure: an unknown
encoding, an unavailable encoder, or an encoder that returns an empty result. Each
of those still produced `0`, which every caller reads as "the context is empty".

Action: make the contract "non-empty text never reports 0 tokens". When exact
counting fails or yields an empty result for non-empty text, return a rough
length-based estimate and log a warning; keep `0` reserved for genuinely empty
text. Reuse the ratio the project already has (`CHARS_PER_TOKEN = 4.0` in the
streaming progress estimator) instead of introducing a second heuristic.

Why this prevents recurrence: fixing one known trigger only closes that trigger.
The dangerous property is not "tiktoken rejects special tokens", it is "a failure
is encoded as a value that is indistinguishable from a legitimate measurement".
Any future failure path re-opens the same silent skip. A fallback converts an
unknown into a conservative estimate, so thresholds and capacity guards keep
working in the safe direction instead of silently passing. Two details matter:
the fallback must be defined in `context/token.py` rather than imported from
`workspace/print_tool.py`, because that module already imports `token.py` and the
reverse import would be circular; and the two pre-existing tests that asserted
`0` on failure had to be updated, because they encoded the old contract and would
otherwise have blocked the fix.

## A test that pins an identity must set every spelling the resolver reads

Trigger: three BDD scenarios failed only when run inside tmux. The tmux global
environment carried `TOPSAILAI_SESSION_ID=wa-1fb57b5948b4`, and
`utils/env_tool.py::get_session_id()` resolves `TOPSAILAI_SESSION_ID` **before**
`SESSION_ID`. The scenarios set only `SESSION_ID`, so the inherited value won and
production wrote its control markers and session metadata under a different
session than the scenario asserted. The first-byte handler then correctly
reported `not_waiting`, because the marker it was asked to consume had been
written elsewhere.

Action: when a test pins an identity that a resolver reads through several
spellings, set every spelling the resolver consults, not just the one the test
happens to name. `tests/bdd/steps/control_pause_steps.py:163-164` already did
this and is the pattern to copy. Document the baseline requirement in
`tests/bdd.md` so the next operator does not re-diagnose it.

Why this prevents recurrence: the failure is invisible outside tmux, because a
plain shell does not export a session id, so the same test passes locally and
fails in the environment where agents actually run. The symptom also points away
from the cause: `not_waiting` reads as a control-handler defect, and the metadata
assertion reads as a persistence defect, while both are the same identity
mismatch. The decisive evidence is a controlled pair rather than a single green
run — at pristine HEAD the same three scenarios fail with the id exported and all
pass with it unset, and after the fix all pass even with it exported. A test that
only asserts "the scenario passes" cannot distinguish a correct fix from a
scenario that never exercised the leak.

## A persist-before-delete rule must be applied to every branch that owns a session

Trigger: the opening-observation release deleted the observation after a summary
replaced it. The persisted branch was fixed first: the summary write result was
captured and the release was suppressed when the write failed. The no-`session_id`
branch was left untouched, and it carried the same inversion in memory — the
release ran on the local `new_messages` reconstruction **before**
`set_messages(new_messages)` applied the summary to `self.messages`. Without a
session, `self.messages` **is** the session, so the observation was deleted while
the session still held the pre-summary content. The user found it by asking about
the no-session case; the fix was one moved call plus changing the release argument
from `new_messages` to `self.messages`.

Action: when a rule says "replace the content before removing the old content",
enumerate every branch that owns the content and apply the rule to each one. Here
there were three owners: the persisted session (`ctx_manager` rows), the in-memory
session (`self.messages` when no `session_id` exists), and the agent layer
(`ai_agent.messages`). Check each owner's actual ordering rather than assuming a
fix in one branch covers the others, and verify the agent layer separately because
it may already be correct for a different reason — it appends the summary to
`new_messages` and releases that same list before assigning it, so its order was
never broken.

Why this prevents recurrence: the two branches look symmetric in the source, which
is exactly why the second one was missed. The persisted branch has an obvious
durable artifact to check (the database write), so the defect is visible there;
the in-memory branch has no write to inspect, so "the summary is in `new_messages`"
reads as sufficient even though `new_messages` is not yet the session. A test that
only exercises the persisted branch passes while the no-session path silently
loses content, and the no-session path is the harder one to reproduce because it
requires starting an agent without a session id. The negative control is what makes
the guard real: reverting only the moved call makes the ordering assertion fail
with the intended message, which proves the test observes the order rather than
merely the presence of both calls.

## Adding a positional parameter to a function that tests replace with a fixed-arity double breaks every one of them

Trigger: enabling session tee output at the CLI launch boundary was first
implemented by adding `enable_session_tee` as a third positional parameter of
`_prepare_environment`. Eight existing tests replace that function with a
two-argument double (`lambda folder, session_id: ((), {}, {}, {})` or
`def fail_after_mutation(folder, _session_id)`), so they all failed with
`takes 2 positional arguments but 3 were given`. The new test file passed, which
made the change look correct.

Action: when a function is a known patch target, do not change its arity. Keep
the signature byte-identical and put the new behaviour in a separate helper
called right after it. Here the tee export became `_enable_session_tee()`, called
after `_prepare_environment` on both the background and foreground paths, and all
eight tests passed again with no edit to their doubles.

Why this prevents recurrence: a test double encodes the callee's arity, so
widening the signature silently invalidates every double even though the
production call site was updated correctly. The failure surfaces only in the
files that patch the function, which are usually not the files the author is
looking at. Grep for the function name across the test tree before changing its
signature, and prefer a new helper over a new parameter when the function is
already a seam. The negative control matters: the new tests passed both before
and after the fix, so only the pre-existing suite could reveal the regression.

## A pre-existing failure must be attributed with the same environment on both trees

Trigger: the full CLI unit suite reported two failures after the tee change.
Running the same two tests in an isolated pristine worktree with an explicit
`PYTHONPATH` made them pass, which looked like proof that the change was
harmless. But the original failing run had no `PYTHONPATH` set, so the two runs
differed in two variables at once.

Action: reproduce the failure with the *same* environment on both trees before
attributing it. The controlled matrix here was four runs: pristine with explicit
`PYTHONPATH` (2 passed), current with explicit `PYTHONPATH` (2 passed), pristine
without it (2 failed), current without it (2 failed). Only the last pair proves
the failure is pre-existing, because it holds the environment constant and varies
only the tree.

Why this prevents recurrence: a pristine run that passes is not evidence of
anything unless it reproduces the original conditions. Changing the tree and the
environment together produces a result that cannot be attributed to either. The
underlying defect was the truncated-`PYTHONPATH` problem already recorded in this
file: a spawned child cannot import `topsailai`, so it dies before writing its
pidfile. Both failures share that single cause, which is why they appear and
disappear together.

## A terminal helper's encoding must be set by the parent, not inherited from the locale

Trigger: CJK input through `utils/input_tool.py` arrived corrupted even after
the helper's write side was fixed to emit explicit UTF-8 bytes. The helper's
own stdin encoding was still `ascii` under `LC_ALL=C`, so Python decoded every
input byte as a lone surrogate (`'\udce4\udcb8\udcad'`) and the parent received
mojibake that no later fix could repair.

Action: pass an explicit child environment with `PYTHONIOENCODING=utf-8` when
spawning the helper, and verify with a PTY probe that deliberately omits
`PYTHONIOENCODING` from the parent environment. The probe showed `b''` before
and the exact UTF-8 payload after, and the helper's own `sys.stdin.encoding`
changed from `ascii` to `utf-8`.

Why this prevents recurrence: a pipe has two ends and each end has its own
encoding decision. Fixing the writer's encoding does not fix the reader's, and
the reader's default comes from the locale, which the parent cannot see. Any
spawned helper that exchanges text must have its encoding pinned by the parent
in both directions, and the test must remove the variable it is testing rather
than set it, otherwise the test proves only that an explicitly configured
environment works.

## A truncation-tolerant decode belongs on every path that can end mid-character

Trigger: after fixing the terminal-helper path, a real FIFO writer that closed
inside a multi-byte character still raised `UnicodeDecodeError` from
`input_from_pipe`'s pipe-EOF branch. The same class of defect existed on two
independent read paths, and only the one that had been probed was fixed.

Action: apply `errors="replace"` to the pipe-EOF decode as well, and add a test
that writes `"中文".encode("utf-8")[:4]` through a real FIFO. The test failed
with `UnicodeDecodeError` before the change and returns `'中\ufffd'` after.

Why this prevents recurrence: whenever a byte stream can be cut at an arbitrary
boundary, every decode of that stream needs a truncation policy, not just the
path that happened to be under investigation. Enumerate all decode sites of the
same stream in one pass, and prefer a probe that truncates a real multi-byte
character over a mock, because a mock returns whole characters and can never
reproduce the failure.

## A comment that promises retention is not retention, and the owner prefix is not the metadata basename

Trigger: a team member agent exited normally (`status: completed`) but left
`20261119T165005.214401.topsailai.1795078235.630223.task.stdout` in
`{TOPSAILAI_HOME}/workspace/task/`. `workspace/task/task_tool.py::ctxm_process_task()`
never registers task stdout for deletion and justified it with the comment
"Retention is handled by the session meta cleanup instead". That retention was never
implemented: `ARTIFACT_SUFFIXES` only builds `{session_id}.{pid}.session.*` paths and
`context/session_activity.py::_OWNER_PATTERN` requires `.session.` in the name, so a
grep for `task.stdout` across `context/`, `workspace/`, `utils/`, `ai_base/`,
`ai_team/` and `scripts/` returned zero hits. The comment arrived in commit `87791479`,
which only added `stats.jsonl` to `ARTIFACT_SUFFIXES`; task artifacts were never added.

Action: when a comment claims another component owns a lifecycle, verify that the
named component actually matches the artifact's name before trusting it. Then derive
the shared owner prefix from the real filenames rather than from the metadata basename:
metadata is `{session_id}.{pid}.session.meta` while a task artifact is
`{session_id}.{pid}.{task_id}.task`, so the prefix is the basename with **both** the
`.session` segment and the extension stripped. The first implementation used the full
basename and would have matched nothing.

Why this prevents recurrence: the defect is invisible in two independent ways. The
comment reads as a completed design, so a reviewer sees an intentional decision instead
of a missing implementation; and the two filename shapes differ in the middle, so a
prefix copied from the metadata looks correct and silently matches zero files. A
real-filename probe caught the prefix error before any test was written, which is the
only reason it did not ship as a green-but-inert feature. The same reasoning applies to
the exit path: `atexit` is LIFO, so the cleanup registered at module import runs
**after** `_finalize_on_exit` registered at session creation, which is what makes the
final `completed` status readable. Registering the cleanup later would have read
`running` and preserved every artifact forever, and no unit test of the cleanup function
alone could observe that ordering.

## A retention pass must not add startup work when it reclaims nothing

Trigger: the first implementation of task-artifact reclamation called
`os.listdir(FOLDER_WORKSPACE_TASK)` eagerly inside `cleanup_session_meta_files()`. That
broke `test_cleanup_failure_preserves_owned_files[old|count]`, which replaces `meta.os`
with a `SimpleNamespace(path=..., remove=...)` double: the unconditional `listdir`
raised `AttributeError`, `safe_session_meta` swallowed it, and the expected `remove`
never ran. It also added a directory scan to every launch even though the retention pass
usually removes nothing.

Action: make the scan lazy and shared per pass. `_LazyTaskInventory` scans on first use
and caches the listing, uses `getattr(os, "listdir", None)` so a partial `os` double
degrades instead of raising, and is created once in `cleanup_session_meta_files()` and
passed to every `_remove_cleanable_meta()` call site.

Why this prevents recurrence: a startup-path cleanup runs on every launch, so an eager
scan is a permanent cost paid for an event that is rare. The laziness is also what keeps
the function compatible with the existing test doubles, and the probe proves it rather
than assuming it: with nothing to remove, the `os.listdir` call count is 0. A test that
only asserts "artifacts are removed when metadata is old" passes with the eager version
too, so the call-count probe is the only evidence that the cost is actually gone.

## A test that calls a real install function must patch the destination root, and the install function must roll back on validation failure

Trigger: `{TOPSAILAI_HOME}/skill/local/` accumulated empty `tmpXXXXXXXX` folders with
`0700` permission, one per unit-test run. `TestSkillRepoInstallFromLocal` never patched
`skill_repo.FOLDER_SKILL`, so `install_from_local()` resolved its destination against the
real home, and the source folder came from `tempfile.mkdtemp()`. The install path moved
that empty folder into place and only then validated it, raising `ValueError` without
removing the destination. The sibling file `test_topsailai_skill_hub_skill_repo.py`
patched `FOLDER_SKILL` in every case, which is exactly why only one file leaked.

Action: when a test exercises a function that writes into a resolved application folder,
patch that folder constant to a temporary root in `setUp()` and restore it in `tearDown()`,
rather than relying on the function's own defaults. Independently, every install path that
moves content into a final destination before validating it must remove that destination
when validation fails, because the move has already happened by then.

Why this prevents recurrence: the leak is invisible in the test result — the test passes
while it writes into the user's home — so no assertion failure ever points at it. The
fingerprint is what makes it diagnosable: a `tmp` prefix, empty content and `0700`
permission together mean "an empty `mkdtemp` folder was copied and then failed
validation". Measuring per-file deltas of the real folder is the only way to attribute it,
because a whole-suite run shows growth without naming the file. The rollback is a separate
defect with a wider blast radius: it is reachable by any real failed install, not only by
tests, and the same missing branch existed in `install_from_git`, `install_from_zip` and
`install_from_url`. Fixing only the test would have hidden the production defect, and
fixing only the production code would have left the test writing into the real home.

## Partial `__init__.py` coverage is what makes pytest test basenames collide

Trigger: `pytest tests/unit` aborted with `import file mismatch` because three files were
named `test_config.py`. Only `tests/unit/events/` had an `__init__.py`; `tests/unit/workspace/`
and `tests/unit/test_topsailai_tools_jev_tool/` did not. Under pytest's default `prepend`
import mode, the module name is derived by walking up while `__init__.py` exists, so the
covered file became `tests.unit.events.test_config` while the uncovered ones both fell back
to the bare name `test_config` and collided.

Action: make `__init__.py` coverage uniform for every directory that contains test files,
rather than adding it only where a collision happens to surface. The marker file is enough;
its content does not matter, only its presence.

Why this prevents recurrence: the collision is a symptom of inconsistent packaging, not of
duplicate names. Renaming one file fixes today's pair and leaves the next duplicate to
appear wherever coverage is still partial, and the error message points at the two colliding
files rather than at the missing marker that caused it. Uniform coverage also makes the
module identity stable, which matters because some tests already import siblings by full
package path (`from tests.unit.workspace.test_session_stats_service import ...`). Verify the
fix by collection count, not by the absence of the error: collection went from
`14256 collected, 1 error` to `14270 collected`, and the extra tests are the ones that were
previously unreachable behind the aborted collection.

Two traps made this harder to attribute. First, the mandated runner `tests/run_tests.py`
spawns one pytest process per file, so it never reproduces the collision and the suite looks
healthy while direct `pytest tests/unit` cannot run at all. Second, adding `__init__.py`
changes import semantics, so the full suite afterwards showed 276 failures that looked
self-inflicted; comparing failure sets against a pristine worktree proved zero new failures
(276 versus 277, with the pristine tree failing one extra test), and the pristine tree could
not even collect the full suite without excluding the colliding file. Always diff the failure
sets rather than comparing counts alone, because a count that moves in the safe direction can
still hide a swap.

## A test that depends on ambient filesystem mode fails only where the mode differs

Trigger: a direct `pytest tests/unit/test_topsailai_hooks` run reported 255 failures, all
converging on `assert result.accepted and result.lease is not None` with
`errors: ('trust_rejected',)`. The mandatory runner reported 4907 passed on the same tree.
The difference was the basetemp location: the runner creates `.tmp/unit-runner` with mode
`0o755`, while a direct invocation defaults to `/tmp`, whose mode is `0o777`.

Action: when a validation rule rejects a property of the filesystem (mode, ownership,
ancestry), check the ambient location the test actually uses before suspecting the rule or
the code under test. Here `hooks/artifact_validation.py::_validate_directory_status()`
rejects any ancestor with `mode & 0o022`, which is a deliberate defence against another
user replacing the source tree between validation and execution. The rule was correct; the
tests silently depended on where pytest happened to put its temp directory.

Why this prevents recurrence: the failure is invisible in the environment that matters,
because the mandatory runner supplies a safe basetemp and therefore never reproduces it.
A green runner plus a red direct invocation reads as "the runner is special", when in fact
the direct invocation is the one exposing a real dependency. The decisive evidence is a
controlled probe that varies only the base directory: the same fixture returned
`accepted: False` under `/tmp` (`0o777`) and `accepted: True` under `/root` (`0o700`) and
`/TopsailAI` (`0o755`). Two further traps are worth recording. First, the repository
already contained the knowledge — a `trust_eligible_tmp_path` fixture whose docstring
states the `/tmp` basetemp "can never host a trusted source tree" — but it was opt-in and
only 5 of 134 files used it, so knowing about a hazard is not the same as removing it.
Second, a `pytest_configure` hook that redirects the basetemp must use a per-process path
and clean up after itself: pytest deletes a given basetemp before using it, so a fixed path
lets concurrent runs erase each other's trees, and without `pytest_unconfigure` the
directory accumulates on every run.

## A dry run is not side-effect free when a recipe contains `$(MAKE)`

Trigger: `tests/unit/test_bdd_entrypoints.py` failed with
`CalledProcessError: ... returned non-zero exit status 2` on a clean checkout. The helper
ran `make -n test-release` to inspect gate structure. `make -n` skips prerequisites but
still executes recipe lines containing `$(MAKE)`, so the recursive `plugins-unit-test`
recipe really ran and piped into `tee`, which failed because `LOG_DIR` did not exist. The
`test-log-init` prerequisite that normally creates it was skipped by the dry run, and
`pipefail` turned the `tee` failure into exit status 2.

Action: before treating `make -n` as a pure inspection tool, check whether any reachable
recipe contains `$(MAKE)`. If it does, the dry run executes real commands, so any directory
or file those commands write must exist beforehand. Create it in the test helper rather than
relying on a previous real run having left it behind.

Why this prevents recurrence: the failure looks like a Makefile defect and is absent on a
developer machine where `.tmp/test-logs` already exists from earlier runs, so it appears
only on a fresh checkout or after cleanup. The negative control is what makes the diagnosis
solid: with the directory removed the test failed, with the directory created by the helper
it passed, and reverting only the helper reproduced the original two failures. The general
rule is that "dry run" describes what make does with prerequisites, not a guarantee that no
command executes.


## A process-lifetime singleton driven by a unit test needs test-level isolation, not a weaker guard

Trigger: `pytest tests/unit/workspace` failed 18 tests with
`RuntimeError: stats writer already owned by this process`, while every affected
file passed alone. Bisection narrowed it to one test,
`test_hosting.py::test_session_exit_does_not_close_instruction`, which builds a fake
chat object and calls the **real** `AgentChat.run`. That method calls
`process_service(...)` at its start, creating a process-wide `StatsService` stored in
the module globals `_service` / `_owner_ref`. Its `finally` closes only the per-agent
binding, because in production the service is meant to outlive every session. A probe
confirmed both globals still pointed at a live instance after the test, and the next
direct `StatsService()` raised the same error.

Action: add an autouse fixture in `tests/unit/conftest.py` that stops the live service
(best effort), clears `_service` and `_owner_ref`, and rebuilds `_owner_pid`,
`_bootstrap_lock` and `_owner_lock` for the current process after every test. Leave
production code untouched.

Why this prevents recurrence: the guard is correct and must stay strict — it is what
prevents two writers from corrupting the same statistics file. The defect is that a
unit test exercised a process-lifetime resource without restoring it, so the failure
appeared in *later* files and looked like a defect in those files. Two details matter
for the fix: the reset must rebuild the locks as well as the references, because a
lock held by a stopped worker would deadlock the next test; and the reset belongs in
the shared conftest rather than in the polluting test, because the polluter is not the
only future caller of `AgentChat.run`. The bisection order is also the evidence: three
files together passed, the directory failed, one file inside it failed, one test inside
that file failed. Each step halved the search space and none of them required reading
the product code first.

## A counter patched on a shared module measures the whole process, not the caller

Trigger: `test_writer_closed_without_data_does_not_busy_wait` failed only in the full
`tests/unit` run with `closed writer was polled 25 times`, while three isolated runs
and the whole file passed. `grep -n "time\.sleep" utils/input_tool.py` returned
nothing, so the function under test never sleeps at all. The test patched
`input_tool.time.sleep`, and `input_tool.time is time` is `True`, so the patch
intercepted the process-wide `time.sleep`. A probe recorded the calling thread of every
intercepted call: with no background threads `CALLS: []`; with one leaked sleeper
thread `CALL COUNT: 5`, `THREADS: ['leftover-sleeper']`.

Action: filter the counter by `threading.current_thread() is test_thread` and record
why in the docstring, so the filter cannot be removed as noise.

Why this prevents recurrence: the assertion's intent was thread-local ("this loop must
not poll") but its instrument was process-wide, so the result depended on whether an
unrelated background thread happened to sleep during the read. That makes the test a
coin flip whose failure points at correct product code. The general rule is to check
the *reach* of a patch against the *scope* of the claim: patching an attribute of a
shared module reaches every thread, every caller and every later test in the same
process, so any assertion built on it must either narrow the measurement or narrow the
patch. The negative control is what proves the filter works rather than merely
compiling: the same probe that reported 5 foreign calls before the fix reports 0 after
it, with the leaked sleeper still running.

## Adding a Hook payload key breaks every configured Module fixture whose entry has a fixed signature

Trigger: passing `tips` into `hook__workspace__before__input_message` made three
integration tests fail with `TypeError: main() got an unexpected keyword argument
'tips'`. The fixture in `tests/integration/test_input_application_checkpoint.py`
wrote a Module source string `def main():`, which was correct while the point was
called with no payload and became wrong the moment a key was added. The unit tests
for the same point passed, because they patch the public entry with a `Mock` and
never import a real Module.

Action: before adding or renaming a payload key on any Hook Point, grep the test
tree for Module sources that declare a fixed entry signature — `def main():`,
`def main(log, point, fail=False):`, `def main(*, hook_context):` — and widen each
one to `def main(**payload):` or `def main(*args, **kwargs):`. The framework
contract is `entry(**payload)`, so a Module that names its parameters explicitly is
only safe while the payload keys never change.

Why this prevents recurrence: the failure is invisible in the unit layer, because a
`Mock` entry accepts any keyword and the assertion still passes. It appears only
where a real Module file is imported, which is the integration and BDD layer, and
the traceback names the fixture's own `main()` rather than the payload change that
broke it. The two layers disagree by construction, so a green unit run is not
evidence that the payload change is safe. Widening the fixture entry is the correct
repair rather than dropping the payload key, because the key is the feature and the
fixture was relying on an accident of the old contract.

## A print helper that logs at DEBUG does not satisfy "always log"

Trigger: the request was to add an environment variable that suppresses the `Skill loaded:`
message on stdout while keeping the log record. The message was emitted through
`print_tool.print_info`, which is `logger.debug(msg)` plus a stdout print. The default root
log level is `INFO`, so the record was never written to the log file unless `DEBUG=1`.
Gating only the stdout half would have produced a switch that silences the console and
leaves the log file equally empty, which is the opposite of the requirement.

Action: replace the single `print_info` call with an explicit `logger.info(message)` that
runs unconditionally, followed by a `print_with_time` call gated on the new
`TOPSAILAI_SKILL_LOAD_PRINT_ENABLED` switch. Verified end-to-end against the real log file:
with the switch at `0`, stdout showed 0 occurrences while `topsailai.log` grew from 139 to
140 `Skill loaded` lines at `INFO`; with the switch unset, stdout showed 1 occurrence and
the log grew from 140 to 141. Two negative controls (removing the stdout gate, then
removing the log record) each turned exactly the two new tests red.

Why this prevents recurrence: "print to console and log it" is not one operation, and a
helper named `print_*` does not promise a durable record. Before claiming that a log line
exists, check the level the helper logs at against the effective root level: a `DEBUG`
record under an `INFO` root is discarded, so a feature that only gates the print half
silently loses the log half too. Split the two concerns explicitly — an unconditional
`logger.info` for the record and a separately gated print for the console — and prove it by
reading the real log file, not by asserting on a mock.

## A pristine-worktree control run is invalid when pytest starts from the modified tree

Trigger: verifying the new multi-turn bad-request scenarios needed a negative control, so the
pristine worktree was put first on `PYTHONPATH` and pytest was started from the modified project
root. All 7 scenarios passed, which looked like proof that the tests observe nothing. A probe test
printed `PROBE_MODULE: /TopsailAI/src/topsailai/workspace/agent/agent_shell_base.py` and
`PROBE_HAS_TUPLE: True`, proving the modified tree had been imported despite the pristine
`PYTHONPATH`.

Action: run the control from inside the pristine tree, with the test files copied into that tree, so
the working directory and the production code belong to the same checkout. The corrected control
produced 3 failed and 4 passed, which is the evidence that the scenarios actually observe the fix.
Always print the imported module's `__file__` from inside the pytest process before trusting a
control result, because `PYTHONPATH` alone does not decide which tree is imported.

Why this prevents recurrence: pytest inserts the rootdir of the invocation at the front of
`sys.path`, so a `PYTHONPATH` entry pointing at another checkout is silently overridden whenever the
run starts from the tree under test. The failure mode is the worst possible one for a control: the
control passes, so the change looks untested and the natural reaction is to weaken the assertions
until they pass on both trees. The probe is what separates "the test is inert" from "the control was
invalid", and it costs one file. This refines the existing pristine-worktree rule in this file: that
rule requires forcing `PYTHONPATH` and printing the imported module path, and this entry records why
the printed path must be checked from inside the pytest process rather than from a separate `python
-c` invocation, which resolves imports differently.

## A Gherkin step that forwards a raw cell value silently sends the token, not the value

Trigger: the new scenario `overwrite_lines_in_file reports an empty range when every line is deleted`
used `content empty`, but the shared step `call_overwrite_block` passes `content=content` without
`_expand()`. The tool therefore received the literal string `"empty"`, the diff showed `+empty`, and
the assertion `"now empty" in text` failed while every other scenario in the file passed.

Action: when a step forwards a cell value to the tool, route it through `_expand()` (or add a
dedicated step that supplies the intended value) instead of passing the raw text. Here the fix was a
new step `call_overwrite_block_empty` that sends `content=""`, because widening the shared step would
have changed the meaning of existing scenarios that legitimately pass literal content.

Why this prevents recurrence: the token grammar (`empty`, `null`, `int:5`, `<sp>`) lives in
`_expand()`, so a step that skips it accepts the same Gherkin text and produces a different value.
The failure is easy to misread as a product defect because the tool result looks plausible — it
really did write something, just not what the scenario meant. The diff in the failure output is the
decisive evidence: `+empty` proves the argument, not the implementation, was wrong.

## A text-mode read translates line endings, so a test that reads text cannot see whether they were preserved

Trigger: `insert_content_to_file` and `compare_files` both read with the default `newline=None`.
Every CRLF and CR-only ending was translated to LF on read, so inserting one line into
`b'a\r\nb\r\nc\r\n'` rewrote the whole file as `b'a\nb\nNEW\nc\n'`, and comparing
`b'a\r\nb\r\n'` against `b'a\nb\n'` returned an empty diff — the tool told the model
"nothing changed" while every byte differed. The pre-existing test
`test_content_with_carriage_return_newline` passed throughout, because it asserted on
`read_text()`, which performs the same translation and therefore agrees with the bug.

Action: read and write with `newline=''` at every site that must preserve endings, and assert
on raw bytes (`open(path, 'rb').read()`) in the tests. A test harness that reads text hides
exactly the defect it is meant to catch.

Why this prevents recurrence: the defect is invisible from both ends. The product code looks
correct because `open(path, 'r')` is the ordinary spelling, and the test looks correct because
it compares the file to an expected string. Only a byte-level assertion distinguishes
"preserved" from "translated", and only a negative control proves the test can tell them
apart: the new `TestDiffPreservesLineEndingDistinctions` includes a case that reads the same
two files with the default `newline=None` and shows the diff collapsing to empty, so the
assertion is anchored to the mechanism rather than to a coincidence.

## A scenario that passes on the pristine tree is inert, and the input must be changed rather than the assertion

Trigger: two of the new line-ending BDD scenarios passed on the pristine worktree, which meant
they observed nothing. The CJK scenario used `esc:中文\n第二行\n`, and LF is the hardcoded
default the old code already produced, so both trees wrote identical bytes. A second scenario
inserted `B\n` after a line whose own ending had no trailing spaces, so the old
`line[len(line.rstrip()):]` happened to return the right suffix.

Action: run every new scenario against the pristine tree before trusting it, and when one
passes there, change the input so the old and new code must differ — here CRLF instead of LF,
and a line that actually carries trailing spaces. Never weaken the assertion to make the
control pass.

Why this prevents recurrence: an inert scenario is indistinguishable from a correct one in a
green run, so the only signal is the pristine control. The temptation when a control fails is
to relax the expectation, which converts a real gap into a permanent blind spot. Changing the
input keeps the assertion strict and makes the scenario discriminating: after the rewrite the
pristine control reported 7 failures instead of 6, and the extra failure is the CJK scenario
that had been silently passing.

## A guard that changes a turn-ending decision must be verified against the full BDD suite

Trigger: adding `if not _has_remaining_turn_budget(times, curr_count): raise` to the
database I/O branch in `workspace/agent/agent_shell_base.py` broke a pre-existing BDD
scenario, `test_db_io_failure_interactive_survival.py::test_an_interactive_session_keeps_waiting_for_the_next_message`,
with `sqlalchemy.exc.OperationalError: database or disk is full` escaping the run. I had
run four BDD feature files and reported "BDD green"; this file was not among them.

Action: when a change alters which failures end a turn, run the whole BDD suite
(`-m "not slow and not packaged" tests/bdd`) before claiming it is green, and treat any
scenario whose `When` step passes `times=1` while its `Then` steps assert "the session
returns to the input prompt" as encoding the old contract. Here the fixture itself was
wrong: a single-turn run has no next turn, so "keeps waiting" cannot hold. The repair was
`times=0` in the step, not a weaker guard.

Why this prevents recurrence: the guard is correct and the scenario was asserting a
contradiction, so the failure looked like a product regression and the tempting fix was to
soften the guard. Only the scenario's own `times` value revealed that the fixture, not the
product, carried the defect. A subset run cannot prove a suite-wide claim — the same
lesson already recorded for shared fixtures — and the turn-ending decision is exactly the
kind of change whose blast radius spans every scenario that drives `AgentChat._run`.

## A frozen policy built before the loop cannot depend on per-turn state

Trigger: `allow_back_to_chat` was computed as `interactive_enabled and times == 0` at
line 656, before the loop at 705 and before `curr_count = 0` at 685. Because
`LLMRetryInteractionPolicy` is a frozen dataclass constructed once and reused every turn,
a finite run either always offered Back to chat or never did, regardless of how much turn
budget remained. The Human authorized the correct behaviour: in interactive mode, a run
that still has budget may end the turn and return to the conversation.

Action: rebuild the policy inside the loop immediately after `curr_count += 1`, deriving
`allow_back_to_chat` from `_has_remaining_turn_budget(times, curr_count)` — the same
predicate the other four turn-ending sites use. Verify the per-turn inputs are cheap before
moving construction into the loop: `get_agent_runtime_input()` is a thread-local read
(`utils/thread_local_tool.py:236`), so rebuilding adds no meaningful cost.

Why this prevents recurrence: a value that depends on loop state cannot be computed before
the loop, and a frozen object makes that mistake permanent rather than transient — the
first turn's answer is silently applied to every later turn. The defect is invisible in a
single-turn test, because the first turn's answer is the only answer that test can observe.
Two further signals identify this shape before it ships: the construction site sits above
the loop that consumes it, and the expression uses a budget variable (`times == 0`) as a
proxy for a state question ("has budget left"), which is the parameter-abuse pattern the
project already bans. The negative control is what proves the fix: the two new scenarios
failed on pristine `066ae1a0` with `assert False is True` on `allow_back_to_chat` and pass
after the change, while the pre-existing tests that pin `times=1` → no Back and `times=0`
→ Back kept passing throughout, which is why only a budget-varying scenario could expose it.

## A log line that reports an outcome must name the cause, and a guard on the reporting path hides the cases that matter

Trigger: the loop-exit record in `workspace/agent/agent_shell_base.py` was guarded by
`if times == 0` and emitted only `current_count=[N]`. Four completely different endings —
a spent turn budget, a human abort, a terminal failure, and a closed input channel — all
produced the identical line, and every finite-turn run produced no line at all. The guard
was there because the message was originally written to describe unlimited runs, so the
one class of run that most needed a record was the one class that never got one.

Action: record the reason at the exact decision point that breaks the loop, and emit the
record unconditionally. Initialize `exit_reason = ""` before the loop so a break path that
forgets to set it is visible as an empty value rather than silently reported as a normal
exit, then log `reason`, `current_count` and `times` together.

Why this prevents recurrence: a count alone cannot distinguish "finished its work" from
"was killed", so the record answered a question nobody was asking while leaving the real
question unanswerable. The guard made this worse rather than better, because it removed the
record precisely from the runs that end by exhaustion or failure. Two details are worth
keeping. First, the reason must be assigned at the exit site, not derived afterwards from
the final state, because several exits leave the same state — a human abort and a spent
budget both end with a normal-looking `answer`. Second, the pre-loop early return keeps its
own separate message and must not be folded into the new record, because it returns before
the loop starts and a test must pin that it is emitted exactly once rather than duplicated.
The verification that matters is per-path: drive each exit and assert its own reason text,
since a test that only checks "a record was emitted" passes for every path including the
ones that still report the wrong cause.

## A capability note that describes a different host silently removes the strongest option

Trigger: the note `note--topsailai--agent-sandbox-confinement` recorded that the host
was an `ai-dev` container with `pause` as PID 1, no mount or user namespaces, and only
chroot plus uid drop plus rlimits available. Measured on `topsail`, `/proc/1/comm` is
`systemd`, `/.dockerenv` is absent, `systemd-detect-virt` reports `none`, `unshare -m`
and `bwrap` both work, and `CapEff` includes `cap_sys_admin`. The note was therefore
wrong about the host, and its conclusion — that systemd is unusable — was wrong with it.

Action: before trusting a capability note, re-measure the two facts that decide the
whole design: what PID 1 is, and whether the kernel facilities the note calls blocked
are actually blocked. Record the host identity and the kernel version in the note
itself, and re-probe rather than re-read when the host may have changed.

Why this prevents recurrence: a capability matrix is a claim about one machine, but it
reads as a claim about the product. The wrong entry did not look like an error — it
looked like a measured result with evidence attached, so the natural response was to
design around a limitation that did not exist. The cost is not a wrong sentence, it is
a whole backend dropped from consideration: `systemd-run` transient services with
`ProtectSystem=strict`, `ReadWritePaths=`, seccomp, capability bounding and cgroup
limits all work here and were verified, and none of them would have been tried. The
same trap applies to the reverse direction: a note that says a facility works is
equally untrustworthy on a different host, so the probe must be a real attempt rather
than a version check.

## A cleanup wait needs a bound that survives the normal path

Trigger: `utils/cmd_tool.py::exec_cmd` documents an unbounded hang. When a command
spawns a descendant that escapes the process group (`ssh -f`, `setsid`, any
double-forking daemon), `communicate(timeout=...)` raises `TimeoutExpired` as
designed, `_kill_process_tree` kills only the process group so the escapee
survives, and the escapee still holds the stdout/stderr pipe write end. The
cleanup `communicate()` is then called **without** a timeout, so
`selector.select(None)` blocks forever. Production measured 61277 seconds (about
17 hours) of a blocked agent main loop until the escaped `ssh -f` tunnel was
killed by PID from outside.

Action: bound the drain, not just the command. When the direct child exits but a
collected pipe is still open, arm a grace timer and settle on whichever comes
first — pipe close or timer expiry — then force-close the collectors. Keep the
timer armed through normal cleanup rather than clearing it, because its whole job
is to reach survivors after the spawned command has already settled. Bound only
harness-collected pipes; a stream handed to a caller belongs to that caller and
must close with the child.

Why this prevents recurrence: the timeout that fires correctly is not the timeout
that hangs. The command deadline worked exactly as designed, and the defect lived
one step later, in a cleanup call that had no deadline of its own. Reading the
timeout parameter therefore proves nothing about boundedness: the parameter
bounds the command, while the hang happens in the code that runs after the
command is already dead. The general rule is that every wait in a cleanup path
needs its own bound, because cleanup runs precisely in the states where the
normal completion signal is missing. A second detail matters too: the survivor
holding the pipe is not a bug in the kill logic, it is a process the process
group cannot reach, so bounding the wait is the only fix available without an
OS-owned range such as a cgroup.

Reference implementation: `deepseek-harness`
`packages/subprocess/subprocess-local/src/spawn.ts` arms
`setTimeout(() => settle(outcome), spec.graceMs)` when the direct child exits
with a pipe still open, and deliberately does not clear that timer in
`cleanup()`.

## A command-string filter is the wrong layer when the shell itself is implicit

Trigger: the request was to add a new command-line tool that would restrict what
`exec_cmd` may run. The plan was to filter the command text. Reading
`deepseek-harness` showed it does the opposite: a grep for `forbidden`,
`blocked command`, `dangerous command`, and `rm -rf` across its `shell` and
`subprocess` packages returns nothing, while its spawn spec documents `argv` as
"Never shell-interpreted here."

Action: make the shell layer explicit instead of filtering its output. Require an
argv list, or construct `['bash', '-c', command]` visibly at the one call site
that wants shell semantics. Then confinement becomes a separate, fail-closed
capability rather than a keyword list.

Why this prevents recurrence: a blacklist over command text is unbounded work
against an attacker who controls the text, and it is unnecessary once no implicit
shell exists. Our `exec_cmd` sets `shell=isinstance(cmd, str)`, so a string
command silently gains pipes, redirects, command substitution, and `;` chaining —
every one of which a filter would have to enumerate. The argv form removes the
entire class instead of sampling it. The same reasoning explains why the
confinement seam reports `enforcement: full|partial` as a fact rather than
promising isolation: a caller that needs an absolute boundary can then refuse a
partial backend, which no amount of command filtering can offer.

## A process-group kill misses an escapee because the group id changed, not because PID 1 adopted it

Trigger: the 17-hour hang in `utils/cmd_tool.py::exec_cmd` was explained as "the
process was adopted by PID 1, so the process group cannot kill it". Measured on
this host, adoption is not the discriminator: an ordinary background child and a
`setsid` escapee both end up with `ppid=1` after the parent exits.

```
ordinary background child:  PID 1437963  PPID 1  PGID 1437961  SID 1437961
setsid escapee:             PID 1439185  PPID 1  PGID 1439185  SID 1439185
```

Both were adopted. Only the escapee left the group: its `PGID` became its own
pid, while the ordinary child kept the parent's `PGID 1437961`.

Action: attribute a surviving descendant to a changed `PGID`/`SID`, not to
`PPID`. `killpg` reaches only processes whose `PGID` still matches, so the fix
must either re-discover the escapee by another identity or move containment to a
cgroup, which is the only structure a `setsid` child cannot leave.

Why this prevents recurrence: adoption by PID 1 is universal and therefore
carries no information — every orphan gets it, including the ones a process-group
kill handles correctly. Treating adoption as the cause points the fix at
re-parenting, which cannot be prevented and does not need to be. The measurable
difference is the group and session id, and that is also the difference the kill
primitive actually depends on. A second consequence matters for the fix: because
the escapee keeps the inherited stdout/stderr write end, bounding the cleanup
wait is required even when the kill is correct, since the pipe stays open
regardless of who owns the process.

## A capability refusal must be attributed to the layer that refused it, not to the feature

Trigger: I concluded that bwrap cannot run in an unprivileged container, and wrote that
conclusion into a design document. The evidence was one command returning
`Creating new namespace failed: Operation not permitted`. Both bwrap and pnut actually
work in an unprivileged container. Two container runtime options were the whole
difference, and neither grants a capability.

Action: when a sandbox, namespace, mount, or syscall operation is refused, identify which
layer produced the refusal before concluding the feature is unavailable. The layers here
were, in order: the container's seccomp profile, the container's AppArmor profile, the
absence of a user namespace, and finally the kernel. Each has a distinct error and a
distinct fix. Probe them one at a time, changing exactly one variable per run.

Why this prevents recurrence: `Operation not permitted` is emitted by seccomp, AppArmor,
a missing capability, and a kernel without the feature, so the message alone cannot
distinguish "this host cannot do it" from "this host's default policy blocks it". The
cost of the mistake was not a wrong sentence in a document — it was that the strongest
available mechanism was excluded from consideration, and a weaker design was pursued
instead. Two measurements would have prevented it: `clone3` under the default seccomp
profile returned `ENOSYS` while under `seccomp=unconfined` it returned `EINVAL`, which
proves the syscall was reachable and the kernel was rejecting arguments rather than the
feature being absent; and `CapEff`/`CapBnd` were byte-identical in both configurations,
which proves the option is not a privilege. A negative result is evidence about the
configuration that produced it, never about the capability of the platform, until the
refusing layer has been named.

## A defect list must be verified against a correct baseline and against the alternative tool

Trigger: I reported five pnut defects. The user challenged the list: "那这些bug，bwrap就没有吗？我看有的也不是bug啊，只是用法问题而已". Both halves were correct. The `/proc` mount failure is a container limitation that bwrap shares, and `dst = "/"` is the only genuine defect; the other three were a usage constraint, my own invalid TOML section name, and a design difference.

Action: before publishing a defect list for one tool, verify each item twice — once with a configuration known to be correct, and once against the alternative tool in the same environment. A failure produced by a malformed config is not a defect, and a failure produced by the environment is not that tool's defect.

Why this prevents recurrence: a defect list is a claim about the tool, but every item is observed through a configuration and an environment, and both can produce the failure instead. The `die_with_parent` item was a TOML parse error from using `[settings]` instead of `[sandbox]`, which I misread as a runtime error; three runs with the correct section name succeeded. The `/proc` item reproduced identically in bwrap with a different message, which proves the cause is the container rather than either tool. The cost of not checking is asymmetric: a false defect inflates the apparent risk of the newer tool and pushes the decision toward the older one for no reason, while a missed defect ships a broken sandbox. The check is cheap — one correct config, one run of the alternative — and it converts "I saw an error" into "this tool cannot do X here".

## A read-only filesystem view is not a policy boundary if the sandboxed process can create a nested user namespace

Trigger: comparing bwrap 0.4.0 with pnut 0.2.1 for agent confinement, I assumed
both provide the same read-only guarantee because both mount the root read-only.
A probe inside bwrap showed the agent can undo that guarantee itself:

```
bwrap --ro-bind / / --unshare-user --unshare-pid --tmpfs /tmp -- /bin/sh -c '
  mkdir -p /tmp/fakeetc; echo pwned > /tmp/fakeetc/passwd
  unshare -U -r -m sh -c "mount --bind /tmp/fakeetc /etc; head -1 /etc/passwd"'
-> bind_rc=0
-> pwned
```

The nested process reported `CapEff: 000001ffffffffff` — a fresh user namespace
grants the full capability set within itself, so it can bind-mount over any
read-only path. pnut blocks the same attempt with its default seccomp filter
(`unshare -U/-m/-p/-n` all return `rc=1`).

Action: when evaluating a confinement mechanism, probe whether the confined
process can create a *new* namespace of the same kind. A read-only mount is a
statement about the mount table the process inherited, not about the mount table
it can build. Verify by attempting `unshare -U -r -m` followed by a bind mount
over a protected path, and check the resulting `CapEff` inside the nested
namespace.

Why this prevents recurrence: the escape is invisible in every ordinary test.
Writing to `/etc` directly is refused, `setsid` is refused, `python3 -c open()`
is refused — the sandbox looks complete. Only a nested namespace reveals that
the read-only view is advisory. The blast radius is not the host filesystem
(verified: `/proc/1/root/etc/pwn` returned `Permission denied` and the host file
does not exist) but the agent's own trust anchors: it can fabricate
`/etc/passwd`, `/etc/hosts`, `/etc/resolv.conf`, and
`/etc/ssl/certs/ca-certificates.crt`, which for a prompt-injectable agent is a
real capability rather than a cosmetic one. Two further traps matter. First, the
gap closed by accident in the container (`unshare: cannot open
/proc/self/uid_map: Read-only file system`) because the container run binds the
host `/proc` read-only, so a container-only test would have reported the sandbox
as sound. Second, the gap is closable in bwrap by supplying a seccomp BPF
program that rejects `unshare` (verified: 32-byte program, `unshare -U` then
returns `Operation not permitted`), which means the correct comparison is not
"bwrap cannot" but "bwrap requires the operator to write and maintain that
program".

## An insertion must never be expressed as a range replacement

Trigger: adding a guard to `bin/_sandbox_exec.sh` and then adding a libpython
resolution block, I called `overwrite_lines_in_file` with `start_num=1` and
`end_num=-1` intending to insert. `-1` means "through the end of the file", so
the first call truncated a 399-line file to 17 lines and the second truncated the
restored 435-line file to 38 lines. Both times the tool reported success and
printed a diff whose header named a backup path under `/tmp`; that backup was
already gone when I looked for it.

Action: use `insert_content_to_file` for insertion and `overwrite_lines_in_file`
only for a range whose exact current content has just been read. Never pass
`end_num=-1` unless the intent really is "replace everything from `start_num` to
the end". After any range edit, re-read the file and check its line count against
the expected delta before running anything else.

Why this prevents recurrence: the tool's own docstring warns that `end_num`
differs between read and write, and the project already records
`line-range-overwrite-drops-unlisted-lines`, yet I repeated the mistake twice in
one session because the call "looked like" an insertion and the success message
was indistinguishable from a correct edit. The only reliable signal is the line
count, and the only safe habit is to choose the insertion tool by intent rather
than by convenience. Recovery was possible only because the full original content
happened to be visible in the diff output; a larger file would have been lost.

## A configuration template that parses and renders can still be unusable

Trigger: the shipped pnut template was committed, rendered, and started a confined
agent successfully, yet two of its values made the confinement unusable in
production. `net = true` created a fresh network namespace whose only interface is
a down loopback, so every provider was unreachable, including a mock on
`127.0.0.1`. The `[env] keep` allowlist contained no `OPENAI_*` entry, so
`clear = true` dropped the endpoint, the key and the model, and the agent started
with no provider configuration at all. Both defects survived a full unit suite, a
BDD suite, and several manual probes, because every one of those checks asserted
that the sandbox *started*, not that the agent inside it could *work*.

Action: when a configuration file is the product of a feature, assert the values
that make it usable, not only that it loads. For a confinement template that means
asserting the network mode keeps a reachable provider, that the environment
allowlist still carries every variable the confined program reads at startup, and
that the allowlist has not silently become a pass-through. Drive at least one real
end-to-end run through the real entry point before declaring the template done.

Why this prevents recurrence: a template defect is invisible from the inside. The
file parses, the renderer substitutes every token, pnut accepts the result, and the
process starts — so every layer reports success while the assembled program cannot
reach its model. The failure then surfaces as a provider error, which points the
investigation at the model service instead of at the confinement. The two defects
here were found only by running a real agent against a mock provider and reading
the provider's request counter, which is the one check that observes the whole
path. A test that asserts "the sandbox started" passes for both the broken and the
fixed template, so it cannot guard this class at all.

## A Gherkin step name that does not exist fails at run time, and a substring step is not an equality step

Trigger: the three new `insert_content_to_file` BDD scenarios all failed on the first run,
for two unrelated reasons that both looked like product defects. First, I wrote
`with raw content esc:\n` for the active fixture, but only the *numbered* fixture has a
`raw content` step; the active-file step is `with content {content}`, so pytest-bdd raised
`StepDefinitionNotFoundError`. Second, I asserted `the test file still contains LINE01`,
but that step compares the whole file with `==`, so it failed with the entire 20-line
content on the right-hand side.

Action: before writing a scenario, list the actual step texts with
`grep -n "^@given\|^@when\|^@then"` and copy the wording verbatim, including which fixture
the step names. Read each `Then` step's body before relying on its name: `still contains`
here means byte equality, not substring containment, and the substring step is
`the tool output contains`. When a fixture must be byte-exact, use the `raw content` given
step plus the `raw content is` assertion, because `read_text` translates line endings.

Why this prevents recurrence: both failures arrive as assertion errors inside the step
body, so they read as "the tool did the wrong thing" rather than "the scenario asked the
wrong question". The first one is at least explicit (`StepDefinitionNotFoundError` names
the missing step), but the second is silent in the worst way: the assertion message shows
a file that looks correct and a comparison that looks wrong, and the natural reaction is
to investigate the tool. The decisive evidence was a direct probe of the tool, which
returned `invalid_request` and left the file byte-identical — proving the product was
right and the scenario was wrong. Two further details matter: the negative control still
worked as designed (3 failed on pristine), so a green control does not prove the
scenarios are well written, only that they observe something; and the newline scenario
passed on both trees, which is correct for an over-rejection guard but must be labelled
as such rather than counted as coverage of the fix.

## A BDD layer that cannot run is an environment gap, not a reason to skip verification

Trigger: `pytest tests/bdd/...` failed with `ImportError: No module named 'pytest_bdd'`.
The package is absent from `/TopsailAI/.venv`, absent from the system interpreter, and not
declared in `pyproject.toml`, so the whole BDD layer is unrunnable as shipped even though
`Makefile` defines `core-bdd-test` and `test-bdd` targets that invoke it.

Action: install the missing plugin into the workspace temporary folder
(`pip install --target .tmp/bdd_deps pytest-bdd`) and inject it with `PYTHONPATH` instead
of mutating the shared virtualenv, then remove it after the run. Record the gap in the
plan ledger so the next operator does not re-diagnose it.

Why this prevents recurrence: the shared venv is used by other agents and by the
mandated runner, so installing into it changes an environment this task does not own and
can silently alter another agent's results. The `--target` form keeps the change inside
`.tmp`, which is already ignored, and `PYTHONPATH` makes the injection explicit and
per-run. The trap is that the failure looks like a broken test file rather than a missing
dependency, because the traceback points at a `conftest` plugin import; checking
`pip list` and `pyproject.toml` before touching any test code is what separates the two.

## A hint written for the model must be verified after the framework stringifies it

Trigger: the empty-content rejection told the model `pass '\n' to insert a blank line`.
The source literal held `'\\n'`, so `result["reason"]` carried one backslash, but
`ai_base/agent_types/tool.py:136` does `result_str = str(result)`, and `str(dict)`
re-escapes the backslash. Measured on the real return value:
`reason.count("\\") == 1` while `str(result).count("\\") == 2`, so the model read
`pass '\\n'` — a literal backslash-n, not a newline. A probe proved the two are not
interchangeable: a real newline inserts a blank line (`'L1\n\nL2\n'`), while the
two-character `"\\n"` inserts the text `\n` (`'L1\\n\nL2\n'`).

Action: phrase a model-facing hint without a backslash when the meaning is "a newline"
(`pass a newline to insert a blank line`), because that wording is correct regardless of
how the framework renders the value. When a backslash is unavoidable, assert on
`str(result)` rather than on `result["reason"]`, since only the stringified form is what
the model receives.

Why this prevents recurrence: the assertion `assert "\\n" in result["reason"]` passed for
both the correct and the doubled form, so the test could not distinguish them and the
defect shipped green. The raw dict value and the rendered text are two different
artifacts, and a tool result crosses a stringification boundary before the model sees it.
Any test that pins user-visible or model-visible text must assert at the boundary where
that text is produced, and the negative control is what proves it: restoring the old hint
made exactly one test fail with the doubled-backslash string, while the previous
assertion had passed on both versions.

## An exact event-type list is a stale assertion the moment a new event joins the same branch

Trigger: `tests/unit/test_topsailai_event_source_wiring.py::test_denied_decision_still_records_before_raising`
failed with `['tool_approval.request', 'tool_approval.decision', 'tool_call.denied'] !=
['tool_approval.request', 'tool_approval.decision']`. Commit `182854ed` ("record refused tool call
arguments on denial") added `_record_denied_call()` to both denial branches of
`ai_base/tool_approval/decorator.py`, and that commit updated the dedicated
`tests/unit/test_topsailai_ai_base_tool_approval_denied_record.py`, the BDD feature, and
`events/README.md` — but not this file, which pinned the whole list with `==`.

Action: when a code path gains an event, grep the test tree for `==` comparisons against the
event-type list of that path, not only for the event name. Here the stale assertion was invisible
to a grep for `tool_call.denied`, because the failing test never mentions the new event at all.
Repair the assertion by extending the expected list and adding the correlation assertion the new
event exists for (`instance_id` joining `tool_call.denied` to `tool_approval.request`), rather than
loosening it to a subset check.

Why this prevents recurrence: a subset or membership assertion would have passed both before and
after the change, so it cannot distinguish "the denial still records its approval pair" from "the
denial also records the refused arguments". Keeping the exact list preserves the ordering and
cardinality guarantee, and the added join assertion is what makes the extra element meaningful
instead of merely tolerated. The general shape is the same one already recorded for Hook handler
lists: a test that asserts an exhaustive collection of one branch fails as soon as a legitimate
member is added, and the failure names the collection rather than the change that grew it.

## A per-connection fact must not be stored on a process-lifetime shared object

Trigger: adding caller identity to the control channel, the obvious implementation was to
write `caller_pid` onto `ControlContext`. That object is built once at startup
(`agent_shell_base.py:717`) and passed to every dispatch (`server.py:262`), so a peer written
into it would be read by every later connection. The result would look correct in a
single-connection test and report the wrong process in production, which is worse than
reporting nothing because it sends an investigation after an innocent process.

Action: read the peer once per connection and attach it to a per-connection copy
(`dataclasses.replace(self.context, caller_pid=..., caller_uid=...)`). This keeps the shared
object unmutated, keeps every handler signature unchanged, and needs no new parameter on
`ControlHandler.handle`. Verify with a test that opens two sequential connections and asserts
`server.context.caller_pid is None` afterwards, plus a test that the two handler contexts are
distinct objects.

Why this prevents recurrence: the shared object is the convenient place to put the value, and
nothing in the type system or the call graph objects to it. The defect is invisible in the
happy path because the first connection's identity is correct; only a second connection, or a
later request on the same server, exposes that the value was overwritten. The negative control
is what proves the guard: mutating the shared context instead of copying made exactly the two
intended tests fail, while the caller-pid test still passed — which is precisely the
misleading green result that would have shipped.

## An attribution value must come from the kernel, and an absent one must be visible

Trigger: the `stop` handler logged only the victim (`session=... pid=...`), so the 2026-12-07
mis-kill could only be attributed by digging through the caller's own event log. The tempting
fix is to have the client send its session id or pid in the request payload, which is
worthless: a caller that can send a stop can also send any identity it likes.

Action: read the peer from the kernel with `SO_PEERCRED` (`getsockopt(SOL_SOCKET,
SO_PEERCRED, struct.calcsize("3i"))` → `(pid, uid, gid)`), and render a missing identity as an
explicit `unknown` marker rather than omitting the field. Guard the read with
`hasattr(socket, "SO_PEERCRED")` and catch `OSError`/`struct.error`, because the option is
Linux-only and the project requires a working degraded form on other platforms.

Why this prevents recurrence: a client-supplied identity makes the log line look complete while
being forgeable, so the audit trail silently loses its only value. Omitting the field when the
platform cannot report it is the second half of the same mistake: a reader cannot distinguish
"no caller recorded" from "caller was unknown", and the log line looks normal in both cases.
The explicit marker keeps the gap visible, and the fallback keeps the feature from crashing on
a platform that lacks the option. Verified end-to-end with two real processes: victim pid
48801 logged `caller=pid=48835 uid=0`, a genuinely different process.

## A compiled entry's `__file__` is relative, so anchoring on it makes package roots depend on the working directory

Trigger: the packaged `session_agent_driver` entry died with
`ModuleNotFoundError: No module named 'topsailai.context'` on every installed node,
while the same source entry worked. Cython embeds a **relative** filename
(`strings <entry>` shows `topsailai/scripts/session_agent_driver/session_agent_driver.py`),
so `Path(__file__).resolve()` resolves against the **current working directory**. The
launcher starts the driver with `cwd={TOPSAILAI_HOME}`, so the `../..` chain that
derives `SRC_DIR`/`PROJECT_DIR`/`CLI_DIR` always pointed outside the package tree.
Measured on one binary with only `cwd` varied: driver directory `EXIT=0`,
`/TopsailAI/src` `TypeError` at `module_tool.py:132`, `/tmp/zz` and
`/root/.topsailai` `ModuleNotFoundError`.

Action: anchor on `sys.argv[0]` (the absolute path the launcher execs, verified in
`execve`) and fall back to `/proc/self/exe`, never on `__file__` alone. Apply the same
anchor to every module that derives paths from its own location — here both
`session_agent_driver.py` and `driver_reaper.py:107,366`. A compiled runtime also has
no interpreter and no standalone reaper file, so the reaper child must re-enter the
same binary with a `--reaper` flag that the entry dispatches before `argparse`; passing
a script path makes argparse reject the child with `EXIT=2`.

Why this prevents recurrence: the defect is invisible in a source checkout, because
`__file__` is absolute there and the anchor is correct by accident. It also cannot be
found by reading the code, because `Path(__file__).resolve()` is the ordinary spelling
and the path arithmetic it feeds is itself correct — the deb installs to
`./TopsailAI/src/`, so the installed absolute path computes exactly the right roots.
Only the anchor is wrong, and only a run from a foreign `cwd` exposes it. Two further
traps matter. First, the precedence must be `__file__` when absolute and `argv[0]` only
when relative: preferring `argv[0]` unconditionally makes every imported module resolve
to its host program, so under pytest the driver believes it lives in the venv — the
negative control showed exactly `PosixPath('/usr/local/bin/pytest')`. Second, the
`PYTHONPATH` variant of this failure (`TypeError` inside `list_sub_mods_name()`) is the
same root cause, not an independent defect: adding the driver directory to `PYTHONPATH`
makes the same binary exit 0, because `_configure_plugin_tools()` appends
`plugins.tools`, which lives in the driver directory.

## Moving a test file one directory deeper silently breaks every `__file__`-derived path and every hardcoded test path

Trigger: `plugins/tests/*` was reorganized into per-category folders (`plugins/tests/tools/`). The move itself was a pure `git mv`, yet 9 tests failed with `ModuleNotFoundError: No module named 'topsailai'`. `plugin_harness.py` derived the package root as `Path(__file__).resolve().parents[2]`, which pointed at `plugins/` before the move and at `plugins/` still — but the correct root had moved one level up, so the child process it spawns got a `PYTHONPATH` that could not import the package. `plugins/Makefile` also hardcoded `tests/test_agent_plugin_bdd.py` twice, and `test_workspace_has_no_package_initializers` used `parents[1]`, which became `plugins/tests/` and made the assertion pass while checking the wrong directory.

Action: after moving any test file, treat every `Path(__file__).resolve().parents[N]` in it and in its shared helpers as a required edit, and re-derive `N` from the new depth rather than adjusting it by guesswork. Grep the build and test entry points for the old literal paths in the same pass. Prefer folder-based discovery over hardcoded file lists so the next category folder needs no entry-point edit.

Why this prevents recurrence: a pure move produces a diff that contains no logic change, so review sees nothing to question, and the failure surfaces only in the tests that spawn a child process or assert about a directory. The two failure shapes are opposite and both silent: a wrong `parents[N]` in a helper breaks loudly in a subprocess, while a wrong `parents[N]` in an assertion passes quietly and removes coverage. The negative control is what distinguishes them — creating `plugins/tools/__init__.py` made the initializer test fail, which proves the corrected index now observes the real workspace instead of an empty sibling directory. Verify a suspected path breakage at pristine `HEAD` with the same environment before calling it a regression: the same 3 collection errors reproduced there, which classified them as pre-existing `PYTHONPATH` requirements rather than damage from the move.

Recurrence on 2026-12-10: `plugins/` was reorganized again, this time into
`plugins/<category>/<workspace>/{plugin_<name>/,tests/}`. The same class of defect
returned in a new shape, and one instance was silent rather than loud.
`plugins/Makefile` still pointed at `plugins/tests`, so `make test` failed with
`file or directory not found` and ran zero tests. `plugin_harness.py` needed
`parents[4]` instead of `parents[3]`, and its `TOPSAILAI_PLUGIN_TOOLS` value had to
name the new `plugin_internal` package folder. The silent instance was that last
one: pointing the loader at the old `plugins/tools` folder registers **nothing**
and raises no error, because the loader scans direct child modules and the folder
now contains only a subdirectory. Measured: the new path registers
`agent_tool-*` and `bigfile_tool-read_file`, the old path registers `[]`.

Action (extended): when a plugin package moves deeper, the configured plugin path
must be re-derived to name the package folder itself, and the move must be
verified by asserting that the registry is non-empty rather than by asserting that
no error occurred. Derive the package folder from the workspace
(`sorted(workspace.glob("plugin_*"))`) instead of hardcoding its name, so a rename
cannot silently point a probe at a folder that no longer exists. Prefer a
per-workspace Makefile that derives its own paths, with the root Makefile only
discovering and delegating, so one workspace's depth change cannot break another.

Why the extension matters: the previous entry said to re-derive `parents[N]` and
grep for old literal paths, and both were done — yet the plugin path was still
wrong, because it is not a `parents[N]` expression and it is not a test path. It
is a configuration value whose wrong form fails open: an empty registry looks
exactly like a correctly configured run with the plugin disabled, so every
assertion about "the plugin is not loaded" still passes. Only a positive assertion
that the expected tools are present distinguishes the two.

## A copied `__pycache__` embeds the source path, so deleting the original breaks the moved tree

Trigger: after moving the `ai_team` plugin workspace into
`plugins/tools/ai_team` and deleting the original `/work/topsailai-plugins/ai_team`,
the plugin BDD suite failed during collection with `FileNotFoundError` naming a
feature file under the **deleted** path. The feature files themselves were present
and correct. The cause was the copied `__pycache__` directories: a `.pyc` records
the absolute `co_filename` of the source it was compiled from, and pytest-bdd
resolves a feature file relative to the step module's `__file__` as recorded in
that cache, so the interpreter read the old location out of the bytecode.

Action: delete every `__pycache__` directory as part of any tree move, before
running the suite, and re-run the suite **after** the original tree is gone rather
than only before. A move that is verified while both trees still exist cannot
expose this, because the stale path still resolves.

Why this prevents recurrence: the failure appears only in the window between
"original deleted" and "cache regenerated", and it points at a missing feature file
rather than at a stale cache, so the natural reaction is to look for a lost file or
a wrong path constant. Both trees existing during verification is exactly the state
that hides it, which is why the deletion must be part of the verification sequence
instead of a cleanup step afterwards. The same trap applies to any tool that
derives a path from `__file__` inside cached bytecode, not only to pytest-bdd.

## A diagnostic must be added around an existing seam, never by replacing it

Trigger: `utils/module_tool.py::get_function_map` iterated `list_sub_mods_name(path)`
directly, and that function returns `None` when the package cannot be imported, so a
wrong `TOPSAILAI_PLUGIN_TOOLS` path killed every agent startup with
`TypeError: 'NoneType' object is not iterable` raised from inside the scanner. The
first implementation replaced the `list_sub_mods_name(path)` call with a private
`_resolve_package` + `_iter_sub_mods` pair so the reason was available without a
second import. That broke
`plugins/tools/internal/tests/test_agent_plugin.py::test_registration_source_prompt_observation_reload`
with `ModuleDiscoveryError: cannot import package [example.tools]`, because that test
monkeypatches `list_sub_mods_name` as its seam and the private helper bypassed it.

Action: keep the public call in place and add the diagnostic around it. Here
`get_function_map` still calls `list_sub_mods_name(path)`, and only on the fatal
`None` path does it re-resolve the package to build the exception text. When a
function is a known patch target, treat its call site as a contract: a helper that
reimplements it silently removes the test's ability to substitute behaviour.

Why this prevents recurrence: the seam is invisible in the product code — nothing
marks `list_sub_mods_name` as a substitution point — so replacing it looks like a
clean refactor and the new tests pass because they exercise the real import path.
The failure appears only in a different workspace's test file, which reads as an
unrelated regression. Two further details matter. First, the reason must be logged
where it is known: `list_sub_mods_name` logs it and still returns `None`, because
its documented contract and an existing test pin that return value, so the fix
belongs at the consumer that must not iterate `None`. Second, a test that pins a
resolved spelling is environment-dependent: asserting
`resolved package [no_such_plugin_dir]` failed whenever `tmp_path` sat under a
`sys.path` entry and the resolved name became dotted, so assert the marker plus the
basename instead of one exact form.

## A plausible mechanism is not a measured one, and a wrong mechanism points at a fix that cannot work

Trigger: 368 Hook unit-test failures all reported `trust_rejected`. I explained them
as "the trust guard rejects the `777`-mode ancestry of a symlink", wrote that into an
issue file, and proposed `chmod` as part of the repair. Instrumenting
`_validate_directory_status` printed the real raise site and reason:
`deployment_script_authorization.py:125 _read_source` <- `artifact_validation.py:625
_open_absolute_file` <- `artifact_validation.py:657 _validated_ancestry`, with
`directory owned by uid 1000, expected root or 0`. The failing test path contained
**zero** symlink components; the cause was the owner check on two shared parent
directories, both `uid=1000 mode=0755` while the process ran as root.

Action: when a guard rejects with an opaque token, instrument the raise site and print
the deepest frames plus the concrete values before proposing any fix. Do not reason
from the token name, from a nearby rule that looks related, or from a previous
investigation's summary. Then verify the proposed fix can actually work: `chmod` on a
symlink is a no-op and a symlink's mode is fixed at `0777`, so the fix I proposed was
impossible on its own terms.

Why this prevents recurrence: the wrong mechanism was self-consistent — the host does
have symlinked ancestry, symlinks do report `0777`, and the guard does reject — so
reading the code confirmed the story instead of refuting it. The cost was not a wrong
sentence: it was a repair plan that could never work, and an issue file that would
have sent the next reader down the same path. Two measurements separated the two
causes, and both were needed because they are both real: the symlinked path fails with
`errno=20 (ENOTDIR)` at component 0, while the resolved path opens all 9 components
and is rejected by the uid rule at components 2 and 3. The failing tests used the
resolved path, which is why the symlink was never involved. A second detail matters
for the fix: the exemption must be threaded through admission **and** revalidation,
because a rewalk that applies a stricter owner policy than admission reports
`artifact_source_changed` for a source that never changed.

## A basetemp under `/root` breaks every privilege-dropping test, and the failure looks like a product defect

Trigger: the Hook suite reported 3 failures in `test_hook_artifact_cleanup_retry.py` (2)
and `test_hook_temporary_isolation.py` (1), all `PermissionError: [Errno 13]
Permission denied: '/root/<basetemp>'`. I classified them as pre-existing product
failures and wrote that into an issue file. They were caused by my own probe: those
tests re-execute themselves through `setpriv --reuid=65534`, and `/root` is mode
`0700`, so the unprivileged child could not traverse the basetemp and died inside
`os.makedirs` before reaching any product code. With a root-owned `0755` basetemp the
whole directory reports **4962 passed, 0 failed**.

Action: when choosing a probe basetemp, satisfy both properties the tests need — owned
by the invoking uid, and traversable by an unprivileged child. A root-owned `0755`
directory outside `/root` satisfies both; `/root` satisfies only the first, and `/tmp`
satisfies only the second. Before classifying any failure as pre-existing, check
whether the failure message names the basetemp path, because that means the child died
in setup rather than in the code under test.

Why this prevents recurrence: the failure is indistinguishable from a product defect
in the summary line — it is a `PermissionError` inside a test that is genuinely about
permissions, so the message reads as the feature working as designed. It also survives
a pristine-tree comparison, because the pristine run uses the same bad basetemp and
fails identically, which is exactly the evidence that normally proves "pre-existing".
The pristine control is only valid when the environment is valid; a shared environment
defect makes both trees fail for the same wrong reason and manufactures false
confidence. Two further details matter: the mandated runner already avoids this by
creating its basetemp under a minimally traversable `0755` root, so a green runner plus
a red manual invocation means the manual invocation is the one with the bad
environment; and this is the second time in this task that a basetemp property decided
the result, the first being the foreign-owned ancestry, so the basetemp is a variable
to state explicitly in every recorded result rather than an incidental detail.

## A build must never modify a tracked file to select its own behaviour

The first attempt at selecting a version scheme rewrote `build/build.yaml` for the
packager run and restored it from a trap on `EXIT`, `INT`, and `TERM`. It was rejected
outright, and the rejection is the lesson: a build that edits a tracked file to choose
its own behaviour is wrong even when the restore is correct, because the file is
momentarily wrong for every concurrent reader, the correctness of the build now depends
on a signal handler, and the next person to read the Makefile has to reason about file
mutation to understand what a build does. A trap makes the corruption unlikely, not
impossible, and "unlikely" is the wrong standard for a file that decides what version an
artifact claims.

The correct response to a tool that cannot express a required input is to change the
tool, not to work around it. That is what happened: the packager gained
`-s/--version_scheme`, whose value takes precedence over `build.yaml`, and the `deb`
recipe now passes `-s $(VERSION_SCHEME)` on one line. The workaround was deleted rather
than kept as a fallback, so there is exactly one way a build selects its scheme.

Two details remain true and worth keeping. The scheme must reach the image sub-make as
well as the deb sub-make, because `image` depends on `deb` and would otherwise rebuild
the package with the default scheme, overwriting the release deb and tagging the image
from the wrong string. And the version guard must compare the produced artifact against
the derived value, because the packager is a shared tool from another repository and an
older copy that ignores `-s` silently falls back to its legacy bare-timestamp scheme
while still exiting 0.
## A namespace-local PID resolved in the host namespace names an unrelated process, and a portable existence check makes it worse

Trigger: a sandboxed agent (`pnut` with `[namespaces] pid = true`) reported `unknown`
through the cluster while demonstrably alive. The agent writes `os.getpid()` into its own
metadata and stdout filename, which is namespace-local (`NSpid: 3522043 11`), and the
consumer resolved that number in the host namespace, where `/proc/11` is `rcu_tasks_trace`,
a kernel thread that never exits.

The proposed repair was to drop the `/proc` descriptor check and use a portable "does this
PID exist" probe instead. Measured, that is strictly worse: `pid_state(11)` returns `alive`
and `os.kill(11, 0)` succeeds, so the honest `unknown` becomes a false `alive` that can
never expire, because the kernel thread sharing the number never dies. The check was never
"does this PID exist"; it was "does this exact process hold this exact file", which is the
ownership proof behind `process_generation`.

Action: keep the ownership check and add a namespace-agnostic authority beside it. The
session control socket is addressed by filename and only the owning process answers it, so
`socket_heartbeat_alive()` already answered `True` for the broken session before any change.
Resolve the host PID by scanning `NSpid` chains, but accept a candidate only when it both
holds the row's evidence file and the heartbeat succeeds; without a session identity, refuse.

Why this prevents recurrence: a bare `NSpid` match is ambiguous by construction — measured,
inner value 11 matched both the kernel thread and the real agent — so any resolver that
trusts the match alone can mint a generation for the wrong process. The disambiguation must
come from a channel that does not depend on the PID meaning the same thing on both sides.
Two traps made this hard to see: the failure reads as a liveness defect rather than an
identity defect, and the portable probe that "fixes" it returns a confident wrong answer
instead of an error, so no test that only asserts "the session is reported alive" can
distinguish the two.

## A compiled `.so` shadows its `.py`, and importing the package injects the env template

Editing a `.py` under `src/topsailai` does not change runtime behaviour: a sibling
`.so` with the same stem wins the import, so the old compiled code keeps running.
Measured 2026-12-30 while flipping `TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST`:
the edited `env_tool.py` was ignored until `dev-tools python-compile pyver=3.13 <file>`
rebuilt `env_tool.so`. A second trap hid the first: importing `topsailai` loads
`/root/.topsailai/.env` (a symlink to `src/topsailai/env_template`), so a probe that
reads `os.getenv` after the import sees the template value, not the caller's
environment — the "unset" case was never unset.

Action: after editing any module that has a sibling `.so`, rebuild it with
`CYTHON_OPTS="--directive annotation_typing=False" dev-tools python-compile pyver=3.13 <file>`
and confirm the `.so` is newer than the `.py`. When probing an env switch, pop the
variable after the import or run with `env -u`.

Why this prevents recurrence: both traps produce a confident wrong answer — the
stale `.so` makes a correct edit look broken, and the template injection makes an
unset variable look set — so no test that only asserts the final boolean can tell
which layer answered.
