# Memory Of Project

Rules, constraints, and decisions the human explicitly required or approved.
Agent-discovered technical lessons live in [LEARN.md](./LEARN.md).

## Respect existing control flow and obtain explicit approval before behavioral changes

When implementing a display-only feature (cache hit rate), a previous change moved the summary block outside the `while` loop and deleted `self.last_message = answer`, altering behavior beyond the user's request and was committed without explicit approval. The user rejected it with "改动太多了".

Lessons:
1. A "small display change" must not silently restructure control flow or remove state mutations.
2. Before committing any change that affects when/how output is produced or mutates object state, obtain the user's explicit approval.
3. When the user says a change is too large, stop and revert to the minimal version rather than iterating on top of the rejected approach.

## A human-facing "explain the decision" block should start minimal, not grow

The approval-prompt focus block was implemented with a heading plus a per-condition
breakdown, then had to be simplified twice on user feedback: first the labels, then the
heading and the whole condition list were removed, leaving only `Rule:` and `Pattern:`.
The verbose version was rejected as noise because the full arguments are already shown
right below it.

Lessons:
(1) for a prompt a human reads under time pressure, default to the minimum that answers
"why am I being asked this?" and let the existing detail sections carry the rest; do not
restate data the reader can already see;
(2) when a rendering layer is simplified, delete the now-unreachable helpers and branches
instead of leaving dead code, but keep the underlying data pipeline (structured match
results) so other consumers such as CLI tooling and audit logs can still use it;
(3) encode rejected verbosity as negative assertions (`"Trigger" not in text`) so a future
"improvement" cannot silently reintroduce it.

## Features tightly coupled to the LLM must be covered by BDD tests

Any capability whose behavior depends closely on the LLM (prompt construction, message injection, tool-call/ReAct loop, streaming, approval decisions driven by model output, session/context handling) MUST have BDD (Gherkin) tests under `tests/bdd/` that express the user-visible behavior, in addition to unit tests.

## Keep utility-layer classes free of business-layer dependencies

When the LLM request-statistics feature caused `utils.StateVisualizer` to import, instantiate, and invoke `context.LLMRequestStat`, the trigger was a review request to keep utility methods generic. The correction moved statistics coordination into `context.LLMStateVisualizer`, a subclass of the generic utility visualizer, and moved the LLM model-specific decorator into the context layer. This prevents recurrence by requiring dependency direction to remain business/context to utility and by keeping both runtime dependencies and examples in utility modules free of domain-specific concepts.

## Retry policy implementations must use the approved explicit status allowlist

During JEV client review, treating every HTTP 5xx response as retryable conflicted with the approved policy that permits retries only for transport failures and HTTP 408, 429, 502, 503, and 504. Implement retryability from one explicit allowlist shared by response mapping and tests, and add a negative regression for an unlisted status such as HTTP 500; this prevents broad status families from silently consuming extra requests and service capacity.

## Hook configuration convenience must preserve the Human-approved execution architecture

Trigger: the request to simplify Hook-name plus scripts/folder configuration was misinterpreted as permission to introduce a standalone scripts-only registration path, and compliance was assessed against documents rewritten to match that path. Action: restore the Human's per-Hook-Point Module/default-terminal-Hook model, `main(*args, **kwargs)` entry and both name-order contracts in the design/API, and track the actual Runtime divergence separately. U06A–U06D subsequently connected unified synchronous execution, the configured adapter (`17d9e9ac`) and ordinary registration/dispatch (`14d61522`); lifecycle and migration acceptance remains in U07–U11. Prevention: compare convenience-layer proposals and runtime call graphs against the original architectural invariants and decision history before updating documents or claiming compliance; tests of isolated planners and separate Script APIs cannot prove one unified end-to-end plan.

## Hook Point wrappers require explicit Human approval before implementation

Trigger: an implementer added an `observe_*` wrapper (`observe_tool_execute`) around Hook Points without Human approval, despite the earlier rejection of `observe_before_input` and the documented direct-call architecture; the Human explicitly expressed dissatisfaction.

Action: call the named Hook Point function directly, keep payload builders data-only and never dispatch Hooks from them, and obtain explicit Human approval before adding any wrapper, adapter, or indirection. Do not reinterpret implementation convenience as authorization.

Why this prevents recurrence: the mandatory rule and Human decision provenance are now explicit in `features/feature-unified-hooks-design.md` and `docs/Hooks_API.md`, so future implementers cannot claim the constraint was undocumented or infer permission from historical adapter descriptions.

## Minor behavior additions belong only in source code and unit tests

Trigger: after implementing the Agent2LLM injection log, an "Injection Log" section was added to `MEMO.AgentCore.md` and a behavior bullet was added to `docs/Environment_Variables.md`. The Human rejected both: "这种功能就不用记到 MEMO 里面了" and "docs/Environment_Variables.md 这里也不需要，环境变量只需要关注自身的功能、运行机制就可以了".

Action: keep a small behavior addition in the source code and its unit tests only. Do not add a new section to `MEMO.md` / `MEMO.*.md` for a minor feature, log format, or display tweak, and do not add feature-behavior notes to `docs/Environment_Variables.md` — that document describes only each variable's own purpose, default, valid values, and runtime mechanism.

Additional constraint stated by the Human on 2026-11-10: "不要有代码，也不要阐述太多实现细节和设计细节". `docs/Environment_Variables.md` MUST NOT contain code blocks, shell examples, source file paths, function or class names, internal error codes, or implementation narratives. Describe only what the variable does, its default, its valid values, and the observable behavior it controls.

Why this prevents recurrence: MEMO documents are injected into the agent context and are meant for architecture-level conclusions and pitfalls, so recording every small feature there dilutes the signal and costs tokens on every turn. The environment-variable reference is a configuration contract, not a changelog, so feature behavior written there goes stale and misleads readers looking for how a variable works. Implementation detail in that document also rots fastest, because internal names change while the variable contract does not. Reserve MEMO entries for structural decisions, cross-module contracts, and non-obvious traps.


## Runtime Data must remain Agent-scoped, extensible, bounded, and separate from conversation context

Trigger: the Human approved a general Runtime Data mechanism while requesting an LLM fault-retry marker, a threshold that activates when failed attempts reach 3, removal when that request ends, bounded history, read-only Instruction exposure, and documentation in MEMO and project memory.

Action: keep one lease-protected Runtime Data Store under each `AgentRuntime`; producers publish namespaced operational states, active state is settled on operation exit, and retained history has a fixed maximum count. Runtime Data must not enter `ContextRuntimeData`, User2Agent or Agent2LLM messages, session persistence, or summaries. `/runtime`, `/runtime.get`, and `/runtime.history` are inspection-only and expose public bounded fields rather than raw payloads or ownership data.

Why this prevents recurrence: Agent isolation and generation leases stop one request from overwriting or clearing another, bounded retention prevents memory growth, and separating operational state from conversation data prevents observability metadata from changing prompts, persisted sessions, or summarization behavior.

## Interactive-mode tests must run inside tmux

Trigger: the Human stated on 2026-11-14 that any test involving interactive mode must be started through tmux and then driven through tmux.

Action: never launch an interactive process directly from a tool call or a plain background shell. Create a tmux session, start the process inside it, send keys and read the pane output through tmux, and stop the exact tmux session and its process afterwards.

Why this prevents recurrence: an interactive process reads from a terminal that a plain subprocess does not provide, so direct launches hang, lose prompts, or exit on EOF and produce evidence that does not reflect real interactive behavior. tmux supplies a real pseudo-terminal and a stable, inspectable pane, so the test exercises the same path a human uses and the captured output is trustworthy evidence.

## The `topsailai` CLI must never query the database directly

Trigger: the Human required that the `topsailai` command (`topsailai_cli.py`) never queries the database on its own initiative, and that every piece of information it needs is obtained by invoking a command line.

Action: `topsailai_cli.py` and the `cli_topsailai/` package it dispatches into MUST NOT import or call `SessionSQLAlchemy`, `ctx_manager.get_session_manager`, or any other storage client, and MUST NOT open `memory.db` or any other database file. Session, task, model and history information is obtained by running the dedicated query command and parsing its `--json` output, for example `topsailai_session_info --json <session_id>` or `topsailai_sessions_info --json <id>...`. The query commands themselves (`topsailai_session_info.py`, `topsailai_sessions_info.py`, `ai_list_sessions.py`, `ai_retrieve_messages.py`, `ai_clean_sessions.py`, `ai_stream_sessions.py`) remain the only components that read storage, because reading storage is their entire purpose.

Why this prevents recurrence: the interactive CLI is a navigation and control surface, not a data-access layer. Letting it open the database directly duplicates the storage schema in a second place, makes the CLI depend on a connection string that resolves against the process working directory, and lets a display path silently create an empty database. Routing every read through the query command keeps one storage contract, keeps the CLI free of schema knowledge, and makes the JSON output the single machine-readable interface.

## Out-of-scope commits are recorded, not reverted, when the code itself is correct

Trigger: session `wa-bbe51ff8246b` declared `/TopsailAI/src/topsailai/cli` as its workspace, but four of its commits (`dd399ebc`, `b0f69781`, `feedbbca`, `8088a60c`) also changed agent-core files under `workspace/` and `tests/unit/`. The Human reviewed the situation and decided: keep the current state, do not revert.

Action: when a commit exceeds its declared workspace but the resulting code is verified correct, record the scope violation and leave history untouched. Do not rewrite history, do not revert, and do not treat the violation as authorization to keep crossing the boundary in future work. `git reset` remains prohibited.

Why this prevents recurrence: the boundary violation and the code correctness are separate findings. Reverting correct code to punish a process mistake destroys working behavior, while silently ignoring the violation teaches that the boundary is optional. Recording it keeps both facts visible: the code stays, and the next session is expected to stay inside its own workspace.

## Abnormal exits must preserve the on-disk scene instead of rewriting state

Trigger: the non-interactive database I/O fallback called `update_session_meta_status("error", session_id)` before `os._exit(1)`. The Human rejected it: "兜底逻辑为什么还要去设置meta里面的状态？" and required that an abnormal exit preserve the scene, keep the meta file, and keep the stdout file, without deliberately modifying files.

Action: a last-resort abnormal exit MUST NOT write, rewrite, or delete any state file. `os._exit` is an abnormal termination, so the recorded state is the evidence: `status: running` with `end_ts: null` proves the process died without finalizing, and rewriting it to `error` fabricates a finalized record and erases that proof. Flushing `sys.stdout` / `sys.stderr` before exiting is allowed and required, because flushing only delivers bytes already produced and never invents state. Remove the session identity from the fallback signature so the contract is structural rather than a convention, and assert `update_session_meta_status` is never called in both unit and BDD tests.

Why this prevents recurrence: an abnormal exit is a fault, and a fault must leave its own trace. Writing a tidy `error` status makes a crash indistinguishable from a handled failure, destroys the only signal that the process skipped its finalization path, and hides the same defect class that produced the stale `running` sessions. Flushing keeps the stdout artifact truthful up to the exit instant, while rewriting metadata turns the record into a claim about what the program intended rather than a record of what happened.

## Every `make` test run must tee its output to a timestamped log and print the log path

Trigger: the Human required that running `make` for tests must redirect output to a temporary file for traceability, and added that the command must print the log path so the operator knows where the log is.

Action: every test target in `Makefile` tees its output to `{PROJECT_ROOT}/.tmp/test-logs/<target>_<YYYYMMDDTHHMMSS>.log`, prints `==> Log: <path>` before the run and `==> Log saved: <path>` after it, and keeps the pipeline exit status via `SHELL := /bin/bash` plus `set -o pipefail`. Logs are pruned to the newest `LOG_KEEP_COUNT` (default 50) by the `test-log-init` prerequisite. `.tmp/` is already git-ignored, so logs never enter the repository.

Why this prevents recurrence: `make test` fans out into several recursive pytest and sub-`make` invocations, so a single terminal session cannot retain the whole run and a failure scrolls away before it can be read. A plain `| tee` would also swallow the failure status, because the pipeline reports `tee`'s exit code, so a fully failing suite would still exit 0 and let a downstream `make test && deploy` proceed. `pipefail` plus an explicit `exit $status` keeps the failure observable, and the printed path is what makes the log actually findable instead of merely existing.

## Never reuse an existing parameter or field as a marker for a different concept

Trigger: the summary-window guard identified summary requests by testing `return_mode == "raw"`. The Human rejected it: "你不能把这个mode参数当作是summary标记啊！你要么在类里面设置标记，要么在其它地方设置标记 去表达是summary的请求。" and then required that this class of mistake never recur: "这种滥用参数，滥用标记的事情不要再出现了".

Action: when a component must know *why* something happened, add an explicit purpose marker and set it at the one place that owns that purpose. Never infer intent from a value that already means something else. `return_mode` describes the shape of a return value; `for_raw=True` is shared by context summarization, multimodal recognition and automatic session naming, so the same value cannot distinguish them. The fix was an explicit `is_summary_request` flag set once in the single summary funnel and threaded down to the consumer, with the guard counting only that flag.

Why this prevents recurrence: a reused value is a coincidence, not a contract. It works for the caller that happens to match and silently misclassifies every other caller that shares the value, so the defect is invisible in the happy path and appears as a false positive in an unrelated feature. The check is mechanical: before reading a field to decide behaviour, ask whether that field's own definition answers the question being asked. If it does not, add a marker instead of widening the field's meaning. A marker also makes the intent testable, because a test can set it directly and a negative control can flip it, which a coincidental value match cannot offer.

## Message-changing behavior must print, log, and record an event

Trigger: the Human required on 2026-11-16 that any behavior which changes the message list must emit a console print, a log record, and an event record, and asked for the rule to be written into project memory. The Human then refined the print channel: "我改主意了，这个是极少触发的，可以用print_warning才对".

Action: every code path that adds, removes, replaces, or reorders conversation messages MUST be observable on three channels at once:
1. **Console print.** Use `print_step()` for ordinary per-step message interaction, and `print_warning()` for a rare or consequential change such as dropping messages, because `print_step()` is gated by `DEBUG` and `g_flag_print_step` and would stay invisible in a normal run. Never use `print_info()` for a message-changing event: it is a `debug`-level log plus a plain print, so it neither warns nor survives a `WARNING` log filter.
2. **Log record.** The same facts must reach the logger with the identifiers needed to diagnose the change without re-running it: what changed, how many messages, the measured size, the decision inputs, and the session identity.
3. **Event record.** Call `topsailai.events.record_event()` with a stable dotted event type and a bounded payload. Event recording is best-effort: wrap it in `try/except`, log the failure, and never let observability interrupt the business path.

Why this prevents recurrence: a message-list mutation is the hardest class of change to reconstruct after the fact, because the removed content is gone and the surviving list looks normal. Without a print the operator sees the conversation silently shrink; without a log there is no record of the decision inputs; without an event there is no machine-readable audit trail across sessions. The channel choice matters as much as the presence of output: `print_step()` is disabled in ordinary runs and `print_info()` is filtered at `WARNING`, so a rare destructive change reported through either one is effectively silent. Use `print_warning()` for the rare case so the removal is visible by default, and keep the event type stable so downstream consumers can count occurrences over time.

## Session cleanup authorization is fail-closed by design and must not be loosened

Trigger: the reaper reported `reaped=0 of 51` while 39 metadata files were past the
7-day retention, and an issue was filed describing four "blockers": exact hostname
match, per-`session_id` aggregation, `len(metadata) != 1`, and falsy `session_id`
exclusion. The Human reviewed it and decided on 2026-11-17: "这个issue不解决，逻辑都是对的".

Action: treat all four gates as intended safety behavior, not defects. Do not add
`running` to `_CLEANABLE_OWNER_STATUSES`, do not relax the hostname comparison, do
not switch authorization from per-`session_id` to per-PID, and do not make
unparsable records reclaimable, unless the Human explicitly authorizes a specific
change. Every deletion path already funnels through `can_clean` with no bypass:
`_remove_cleanable_meta` and `_remove_orphan_records` both check
`decisions.get(session_id)` plus a re-captured file identity, and
`driver_reaper._delete_owner_records` re-runs `can_clean` per file. 44 unit tests in
`tests/unit/test_topsailai_context_session_activity.py` pin this behavior.

Why this prevents recurrence: the gates exist because a wrong deletion destroys a
live session's evidence, which is unrecoverable, while a skipped deletion only
wastes disk. The asymmetry is deliberate, so "cleanup reclaims nothing" is a
capacity symptom to be solved by retention policy, cross-host ownership, or manual
operator action — never by weakening the authorization predicate. Recording the
decision stops a future agent from reading the same measurements as a bug report
and "fixing" a correct guard into a data-loss path.

## Every TopsailAI-owned environment variable must be documented in both required places

Trigger: `TOPSAILAI_SKILL_LOAD_PRINT_ENABLED` was added to `docs/Environment_Variables.md`
but not to `env_template`, and the Human found the gap by reading `env_template` itself:
"我是发现 env_template 没有才提出来的，环境变量必配的位置有两个：docs/Environment_Variables.md 和 env_template".

Action: when adding, renaming, or changing the semantics of a TopsailAI-owned environment
variable, update BOTH `docs/Environment_Variables.md` and `env_template` in the same logical
unit. Neither one alone satisfies the requirement. `env_template` carries the variable with a
short comment and its default assignment; `docs/Environment_Variables.md` carries the
reference row. A variable read only by a standalone script or its helper modules is
script-owned and stays out of both, per `scripts/README.md`.

Why this prevents recurrence: `env_template` is the tracked template that a deployed
`{TOPSAILAI_HOME}/.env` symlinks to, so it is the file a human actually reads and edits when
configuring a node. A variable documented only in the reference table is invisible at the
place configuration happens, and the omission is silent — the code works because the default
is compiled in, so no test fails and nothing looks wrong. Requiring both locations makes the
configuration surface and the reference agree, and makes the gap detectable by reading either
file.

## A real-scenario test means a mock LLM server plus a tmux-driven agent

Trigger: the Human required on 2026-12-06 that a real-scenario test be run by
starting a mock LLM server, launching the agent inside tmux, and sending messages
through tmux, and required this method be recorded in project memory:
"启动一个mock llm server，再用tmux去启动agent，使用这个mock llm server，通过tmux给这个agent发消息去模拟真实场景。这个可以说是真实场景测试了，毕竟只是大模型服务mock而已，而且这种测试方式很灵活，可靠，这个测试方式要记到项目记忆里".

Action: when a capability needs end-to-end evidence, drive the real entry point
inside tmux against `tests/mock/llm_mock_server.py` over the real HTTP protocol,
and type the input with `tmux send-keys`. Only the model service is mocked; the
wrapper, the launcher, the chat loop, the session store, the tool registry and the
terminal all stay inside the assertion boundary. Read readiness by polling the
pane log for the prompt, never by sleeping, and assert on the provider's
`/debug/state` request count and captured bodies rather than on the pane text
alone. Put the session name and the session id under a per-process suffix so two
runs cannot collide, and stop the exact tmux session and the exact mock server in
`finally`.

Why this prevents recurrence: a unit test proves a function, and a BDD scenario
proves a decision, but neither proves that the assembled program works. The
failures that matter most in this project — an unreachable provider, a dropped
credential, a confinement that silently does not apply — appear only when the real
process runs against a real transport. Mocking the model service is what makes
that affordable and deterministic, because the reply, the cache behaviour and the
timing are all under the test's control, while everything the test is actually
about remains real. The tmux requirement is not cosmetic: an interactive agent
reads from a terminal, so a plain subprocess hangs, loses prompts, or exits on
EOF, and the resulting evidence would not describe the path a human uses.

## The per-agent tool exclusion variable intentionally outranks the function parameter

Trigger: `TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS` overrides the `disabled_tools` parameter of `get_ai_agent()`, including when it is set to an empty string, which contradicts the general project rule that a parameter takes precedence over an environment variable. The Human reviewed this and decided on 2026-12-09: "环境变量压过参数"是有意为之，更新文档.

Action: treat the precedence as intended behaviour and document it; do not "fix" it into parameter-first. The variable expresses a deployment-level decision about what an agent may do, so an operator must be able to narrow an agent without editing the code that creates it, and must be able to clear a code-level exclusion without changing that code either. Record the three states explicitly, because the empty state is not the same as the unset state: unset uses the caller-supplied list, an empty string excludes nothing and discards the caller list, and a non-empty value excludes the configured names and discards the caller list.

Why this prevents recurrence: the general rule is correct for ordinary configuration, so a future reader who finds this exception will read it as a defect and "repair" it, silently removing the operator's ability to override a code-level exclusion. Writing the exception down with its reason keeps the general rule intact while making the deliberate deviation visible. The empty-string state is the part most likely to be misread, because a guard written as `if env_value:` collapses it into the unset case and changes behaviour without any visible error.

## A compiled install must be supported; never fall back to shipping the source entry

Trigger: the packaged `session_agent_driver` entry failed on every installed node with
`ModuleNotFoundError`, and the first recommendation was to ship the `.py` entry alongside
the compiled one. The Human rejected that direction on 2026-12-09 by asking
"session_agent_driver.py 不能编译吗？一定要源码吗", which established that a compiled
installation is the supported form and that the defect must be fixed inside it.

Action: treat "the compiled entry cannot work" as a defect to repair, not as a reason to
distribute source. Anchor self-location on `sys.argv[0]` (falling back to
`/proc/self/exe`), never on `__file__` alone, because a compiled entry embeds a *relative*
`__file__` that resolves against the working directory. When a compiled runtime has no
interpreter and no standalone module file, re-enter the same binary with an explicit flag
(`--reaper`) and dispatch it before argument parsing, instead of handing a script path to
`sys.executable`. Shipping the `.py` entry stays available only as an emergency rollback,
and it additionally requires `TOPSAILAI_CLI_SESSION_DRIVER_PYTHON`, because the launcher
refuses a compiled runtime with no interpreter.

Why this prevents recurrence: the source entry works, so "ship the source" looks like the
cheap fix and passes every local test, while it silently converts every node from a
compiled install back to a source install and defeats the packaging pipeline. The
compiled form is also the only form that proves the packaging works, so a fallback to
source hides packaging defects permanently. Recording the decision keeps a future reader
from re-proposing the same rollback as a fix, and the anchor rule is what makes the
compiled form actually correct rather than merely present.
