---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
---

# AI-Added Features

## Process-Global OpenAI SDK Client Pool

OpenAI-compatible `LLMModel` instances now reuse process-global SDK clients by normalized connection identity while lease-based lifecycle handling, transactional replacement, targeted invalidation, and fork isolation prevent one model from closing or corrupting clients still shared by others.

## Memory CLI Workspace Resolution

The delete, evict, reconcile, and top memory CLIs now interpret an explicit `--home` as a TOPSAILAI_HOME and use `{home}/memory`, while preserving paths that already contain a `story/` directory as existing memory roots.

## Memory Reference Citation Tracking

LLM responses now scan assistant steps for unique `@memory[TITLE]` references and record `cite_count` and `last_cited_at` statistics; `TOPSAILAI_MEMORY_REFERENCE_SCAN_ENABLED` controls this behavior and defaults to enabled.

## Memory Create and Update Hooks

Added ordered, fail-open in-process hooks for successful story memory create and update operations, followed by optional external scripts configured through `TOPSAILAI_HOOK_SCRIPTS_MEMORY_WRITE`; hook events expose the operation, canonical memory identity, original title, content, file, workspace, and timestamp without affecting memory statistics or startup loading.

## Append-Only Mem-Graph Memory Sync

Added optional append-only snapshot synchronization of personal memory `create`/`update` events to mem-graph under the test account `EXTERNAL_USER_ID="test"`, using `TOPSAILAI_MEMORY_SYNC_HOOKS`, the external `scripts/mem_graph_sync.py` consumer, and a bounded durable outbox for graceful degradation. Reconcile counts a dispatch only when at least one configured consumer actually exits successfully; missing, invalid, failed-to-start, and non-zero consumers are reported as sync failures.

Memory reconciliation can recover writes that bypass the managed story-memory API. It scans missing or unsynchronized statistics and compares the local event version and content digest with the last successful sync snapshot, then dispatches bounded `create`/`update` events through the standard hooks. The existing global story lock prevents concurrent reconcile runs, and failed deliveries continue to use the durable outbox.

## LRU-Bounded Startup Memory Loading

Added `TOPSAILAI_CONTEXT_MEMORY_LOAD_MAX_TOKENS` to bound startup memory context by loading memory documents most-recently-used first without exceeding the configured token budget; startup loading remains non-counting and does not mutate memory statistics.

## Context User Messages

Added an agent-dimension `context_user_messages` list to `PromptBase` that is seeded from `TOPSAILAI_CONTEXT_USER_MESSAGE` (file path or raw text). When non-empty, the items are combined into a single user message using the `---\n<content>\n---` separator format and injected at the start of each session via `new_session()`. The `_build_context_message()` helper is role-agnostic so future `context_xxx_messages` (e.g. `context_assistant_messages`) can reuse the same formatting logic. `reset_messages()` preserves `context_user_messages` because it is agent-dimension state.

## Duplicate Tool-Call Detection

Implemented infrastructure to detect consecutive duplicate tool calls in the agent ReAct loop. The purpose is to catch accidental or model-induced repeated invocations of the same tool with the same arguments, which can waste tokens, trigger rate limits, or loop forever.

Key logic:
- `ToolStat._normalize()` serializes tool arguments deterministically (sorted dict keys, sorted sets, stable list/tuple handling) so semantically identical calls produce identical signatures.
- `ToolStat.is_last_call_duplicate()` compares the most recent recorded call with the previous one using the normalized signature.
- `get_agent_tool_stat()` retrieves the `ToolStat` instance bound to the current agent via thread-local storage, ensuring per-agent isolation instead of sharing a global counter.
- `record_tool_call()` now routes through the agent-bound `ToolStat` so duplicate detection is scoped to the active agent.
- `detect_duplicate_tool_call()` decorator is defined and ready to wrap `exec_tool_func()` in `ai_base/agent_types/tool.py`, but is intentionally not applied yet pending human approval.

System impact: Existing behavior is unchanged because the decorator is not wired in. Once applied, duplicate calls will be detectable at execution time, enabling future mitigation such as returning a cached result, emitting a warning, or aborting the loop.

## Input History Rotation

Added size-based rotation for the JSONL input history file (`input_history.jsonl`) so it no longer grows without bound.

Key logic:
- Two new environment variables control rotation: `TOPSAILAI_INPUT_HISTORY_MAX_SIZE` (default 1048576 bytes, i.e. 1 MiB) and `TOPSAILAI_INPUT_HISTORY_MAX_BACKUP` (default 1 backup).
- `append_input_history_jsonl()` checks the current history file size before appending. If the size exceeds the configured maximum, it rotates existing backups and renames the current file to the first backup slot.
- Values below 0 for either variable disable rotation or backup retention respectively.
- Rotation is performed before writing the new entry, so the active history file always stays near or below the configured size.

System impact: Prevents long-running sessions from producing an unbounded `input_history.jsonl`. Existing history is preserved as `.1.jsonl` (and higher indexes up to the backup limit) before truncation.

## Project Workspace Lock

Added a startup lock for the project workspace to prevent multiple agent processes from operating on the same project directory concurrently.

Key logic:
- When `TOPSAILAI_PROJECT_WORKSPACE` is set and `TOPSAILAI_PROJECT_WORKSPACE_LOCK_ENABLED=1` (default), `agent_shell.get_agent_chat()` attempts to acquire a lock at `{TOPSAILAI_PROJECT_WORKSPACE}/.topsailai/project_workspace.lock` during startup.
- `ctxm_project_workspace_lock()` in `workspace/lock_tool.py` creates the `.topsailai` directory if needed, acquires an exclusive lock via `lockf`, and releases it on context exit.
- If the lock is already held, the user is prompted via `input_from_pipe_session` with three choices: `exit`, `continue`, or `wait`.
  - `exit`: terminates the process with status code 1.
  - `continue`: proceeds without holding the lock.
  - `wait`: blocks and retries until the lock becomes available.
- If the prompt times out, the default action is `wait`. The timeout is controlled by `TOPSAILAI_PROJECT_WORKSPACE_LOCK_TIMEOUT` (default 300 seconds).

System impact: Two new environment variables are introduced: `TOPSAILAI_PROJECT_WORKSPACE_LOCK_ENABLED` and `TOPSAILAI_PROJECT_WORKSPACE_LOCK_TIMEOUT`. Existing behavior is preserved when the project workspace is unset or locking is disabled. Concurrent agent sessions targeting the same project workspace are now serialized unless the user explicitly chooses to continue without the lock.

## SSH Agent Tool

Added a new agent tool `ssh_tool` for remote command execution and file transfer over SSH.

Key logic:
- Single entry point `operate_ssh(action, host, **kwargs)` uses a factory pattern with `_OPERATORS = {"exec": SSHExecOperator, "scp": SSHScpOperator, "rsync": SSHRsyncOperator}` so new SSH operations can be added without changing the public API.
- `SSHContext` normalizes connection parameters: host, port, username (default `"root"`), private key, SSH options, and timeout.
- Default SSH options are safe for automation: `StrictHostKeyChecking=no`, `UserKnownHostsFile=/dev/null`, `ConnectTimeout=10`, `ConnectionAttempts=3`, `LogLevel=ERROR`.
- `SSHExecOperator` executes commands on remote hosts; localhost is detected and runs the command locally without SSH.
- `SSHScpOperator` and `SSHRsyncOperator` copy files or folders to/from remote hosts and support Dockerfile-style trailing-slash semantics:
  - target ends with `/`: copy the source directory itself into the target directory.
  - target does not end with `/`: copy source contents to the target path, preventing nested same-name folders.
- `rsync` supports an opt-in `delete=True` flag instead of enabling `--delete` by default.
- Remote commands are built as argument lists and passed to `exec_cmd` with `shell=False` to avoid shell injection; remote paths are quoted with `shlex.quote`.
- The tool is auto-registered via module discovery in `tools/base/init.py` as `ssh_tool-operate_ssh`.

System impact: Agents can now run commands and transfer files over SSH using a unified, extensible interface.

## Robust Message Comparison for Summarization

Added semantic message comparison helpers so User2Agent and Agent2LLM summarization can recognize logically identical messages even when they are different object instances or use JSON-string vs dict/list content.

Key logic:
- `_normalize_message_value()` recursively parses JSON strings inside messages, including nested structures, so a JSON-string payload and its parsed equivalent compare equal.
- `_message_equal()` short-circuits on object identity, then tries direct equality, then normalizes both sides and compares again.
- `_message_in_list()` and `_message_index_in_list()` provide membership/index lookups using the semantic equality instead of Python's default `in`/`index()`, which relies on object identity for nested mutable structures.
- `_get_first_and_last_task_messages()` and `_merge_task_messages()` in `workspace/context/base.py` now use semantic comparison to detect duplicate task messages and locate the summary boundary.
- `workspace/context/ctx_runtime.py` and `workspace/context/agent2llm.py` use `_message_in_list()` for tail-offset and last-user-message deduplication, preventing duplicate content from appearing in summarized context.

System impact: Summarized context is now free of duplicate messages caused by object reconstruction or JSON-string content, while preserving the original ordering and head/tail offsets. Unit tests cover string, non-string, list, dict, nested JSON-string, and task-message scenarios.

## Control Channel Server Singleton per Session+PID

Ensured that only one control channel server is started per `(session_id, pid)` combination inside a single process, even when multiple `AgentChat` instances (such as subagents) are created for the same session.

Key logic:
- `workspace/control_channel/server.py` now maintains a process-level registry `_control_servers` mapping `(session_id, pid)` to a shared `ControlServer` entry with reference counting.
- `get_or_start_control_server()` returns an existing live server when one is already registered, and creates a new one otherwise. A `threading.Lock` protects the registry so concurrent callers cannot create duplicate servers.
- `release_control_server()` decrements the reference count and only stops the server when the last holder releases it, preventing the first exiting `AgentChat` from tearing down a server still used by others.
- `workspace/control_channel/transport.py` gained `is_socket_live()` to probe whether a UDS file has an active listener. `create_unix_socket()` now refuses to remove a live socket and only removes stale files, avoiding the race where a second `AgentChat` deletes the first agent's listening socket.
- `workspace/agent/agent_shell_base.py` updated `AgentChat._start_control_server()` to acquire the shared server and `_stop_control_server()` to release its reference.

System impact: Subagent scenarios that create multiple `AgentChat` instances in the same process and session no longer collide on the control socket or start redundant servers. The control channel continues to serve the first registered `AgentChat` for the session; it does not add per-agent routing.

## human_tool-ask_decision

Added a new `human_tool` with an `ask_decision` function that lets the agent pause and obtain a structured human decision when a task becomes blocked (ambiguity, missing authorization, multi-branch choice, risky confirmation). The tool returns a status-bearing dict (`answered|timeout|cancelled|unavailable`) with `answer`, `option_index`, integer-second `elapsed`, and local timezone-naive ISO-8601 `asked_at` fields. When predefined options allow free text, any non-option input is accepted directly as a custom answer with `option_index=-1`, while `/cancel` triggers cancellation; strict option mode accepts only listed choices. The tool reuses existing input infrastructure (thread-local runtime input, workspace input utils, named-pipe transport) and degrades gracefully to `unavailable` in non-interactive or sub-agent contexts.

## Task Frontmatter Executor Field

Added an `executor` field to the task-info YAML frontmatter, recording which agent or team member executed the task.

Key logic:
- `TaskData.__init__` in `workspace/task/task_tool.py` initializes `self.executor = ""`.
- The `manifest` property always emits `executor: {value}`, independent of task status.
- In `workspace/agent/agent_shell_base.py`, as soon as a task is taken over (before the pre-run manifest is generated), the code assigns `task.executor = getattr(self.ai_agent, "agent_name", "") or env_tool.EnvReaderInstance.get("TOPSAILAI_TEAM_MEMBER_NAME") or ""`. This ensures even an `initializing` status frontmatter carries the real executing agent/member name instead of an empty value. The post-run assignment remains for consistency.

System impact: The task frontmatter now always includes an `executor` line, enabling callers and users to identify which agent performed the work.

## Thought/Final-Answer Abnormal Line-Ratio Detection

Added a configurable multi-rule detector for LLM responses finally classified as `thought` or `final_answer`. When more than a configured ratio of non-empty lines contain a specified substring, the response is treated as potentially malformed. For a `thought`, a critical user observation is appended warning the model to stop and re-check its output format. For a `final`/`final_answer`, the step is converted back to a `thought` (the task is NOT terminated) and the same critical observation is injected so the model gets another chance to produce a well-formed next step.

Key logic:
- Two environment variables: `TOPSAILAI_THOUGHT_LINE_PATTERN_ENABLED` (master switch, default off) and `TOPSAILAI_THOUGHT_LINE_PATTERN_RULES` (JSON list of rules).
- Each rule supports `pattern`, `line_ratio` (`0 < value <= 1`), `min_lines` (default 5), `case_sensitive` (default true), `enabled`, `dedup`, `agent_role`, and optional custom `warning` template.
- Text split via `splitlines()`; empty/whitespace-only lines excluded from both numerator and denominator. Fires only when `matched/total STRICTLY > line_ratio` and total meets `min_lines`.
- Multiple rules use OR semantics; all firing rules are merged into one critical observation per response.
- Per-agent dedup state stored on the agent-bound `ToolStat`; sustained over-threshold warns once, then re-arms after falling below threshold.
- Only assistant `thought`/`final` steps are scanned; injected observations are never rescanned, preventing recursion.
- Advisory only: configuration errors or evaluation failures are logged and swallowed, never interrupting agent execution.

## Archive Message Switch

Added `TOPSAILAI_ARCHIVE_MESSAGE_ENABLED` (default `0`) to let operators disable archive/link-message processing independently, while native tool calls continue to force archiving off to preserve tool-call pairing; session message persistence remains unchanged.

## Dynamic Model Context Window Guard

Added a dynamic model context window guard that anticipates request overflow from each model's configured maximum context before ordinary LLM calls: it derives `send_limit` and `summary_safe_limit`, dynamically recalculates model and output-token budgets, and classifies usage in `HARD -> HIGH -> LOW -> NORMAL` order so LOW summarizes normally at the current checkpoint, HIGH forces summarization, and HARD blocks the request with `ContextWindowLimitError` when compression cannot restore safety. The guard is configured through `TOPSAILAI_MODEL_MAX_CONTEXT_*` and `TOPSAILAI_CONTEXT_*` environment variables, while the existing fixed-threshold behavior remains unchanged when no dynamic model limit is configured.

## Manager Agent Role for Interactive Entry Points

The `topsailai_agent_chats` (`cli/agent_chats.py`) and `topsailai_team` (`cli/ai_team.py`) entry points now pass `agent_role=AGENT_ROLE_MANAGER` explicitly to `get_agent_chat`, so the interactive agent and the team manager are recorded as role `manager` in session metadata and receive manager-scoped role-gated context rules instead of depending on `TOPSAILAI_AGENT_ROLE`. Member entry points (`topsailai_team_agent`, `topsailai_team_chat`) keep the previous `worker` default, and both entry points still disable `agent_tool`.

## Control-Channel `stop` Action

Added a `stop` control action that ends the target agent process immediately. The handler accepts only an empty payload and marks its response with an internal `terminate_process` flag; the control server writes the correlated response frame, shuts down the write side, flushes stdout/stderr and logging handlers, and only then calls `os._exit(0)`. The response is delivered first because a caller that never receives it cannot distinguish a successful stop from a transport failure. The flag is deliberately absent from the wire format, so the client contract is unchanged. The exit is forced, so no cleanup runs: session metadata keeps `status: running` with `end_ts: null`, the control socket file is left on disk, and `atexit` handlers do not run. That is deliberate, because an abnormal exit must preserve the on-disk scene instead of rewriting state. The stale socket is harmless: a later server removes an existing endpoint before binding, and the activity probe treats a refused connection as not alive.

## Manager-Only Settings Environment

The launcher now sends managers a versioned, names-only `TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST` for variables selected from `settings.yaml` `environment`. The AI-team plugin removes those manager-owned values and the manifest before member launch, preserving unrelated inherited environment and allowing each fresh member to dynamically load its own same-named `.env.local` value. Invalid manifests fail closed, and no replacement value is hardcoded.
