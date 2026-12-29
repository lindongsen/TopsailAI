# MEMO: Agent Core

This document collects design notes, conventions, and known pitfalls for the **Agent Core** layer:

- `prompt_hub/` — Prompt Management & External
- `skill_hub/` — Skill Management & External
- `tools/` — Agent Tools
- `context/` — Context Messages Management
- `ai_base/` — LLM / Agent Engineering Framework

## System Prompt Composition

TopsailAI Core maintains three top-level system-prompt categories in `PromptBase.messages`: the main/default prompt, the environment prompt, and the tool prompt. `PromptBase.reset_messages()` places them in that order as system-role messages; the tool message is omitted when empty. Immediately before an LLM request, the default `TOPSAILAI_HOOK_BEFORE_LLM_CHAT` handler merges all system-role messages into one leading system message, preserving their order and joining their content with two newlines. The merged message reaches the provider through `build_parameters_for_chat()`.

| Category | Main sources | Contents and controls |
|---|---|---|
| Main/default | `prompt_hub/prompt_tool.py`, `ai_base/agent_types/*.py`, `workspace/agent_shell.py`, `ai_base/prompt_base.py` | Combines the selected work mode with common security, context, search, task, and output-format instructions. `PURE_SYSTEM_PROMPT=1` removes the common and task fragments; `SYSTEM_PROMPT_EXTRA_FILES` adds files; `SYSTEM_PROMPT` or the caller's `system_prompt` adds a worker-specific fragment. `TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT` runs once during `PromptBase` construction and appends non-empty stdout after a `---` separator. |
| Environment | `context/prompt_env.py` | `generate_prompt_for_env()` emits the current date, cached operating-system information, `TOPSAILAI_PROJECT_WORKSPACE`, `TOPSAILAI_PWD`, and optional `ENV_PROMPT` file or literal content. The environment message is regenerated at the established refresh points, including Agent iterations and direct LLM chat when requested. An `ENV_PROMPT` file is re-read on every regeneration with no cache, so a frequently changing document reaches the model at the next refresh point without any additional mechanism; a path-like value that is not a readable regular file contributes no content and logs a warning. `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` names a command whose stdout is appended after the `ENV_PROMPT` content with a `---` separator; it runs on every regeneration, and a failure, an empty result, or a timeout is logged and keeps the content the same command last produced successfully rather than aborting the iteration, so a transient failure or an empty result leaves the environment prompt unchanged; the retained content lives for the process lifetime only and is dropped when the variable is cleared. `CurrentEvents` remains available for explicit composition but is intentionally excluded. |
| Tool | `ai_base/agent_tool.py`, `prompt_hub/prompt_tool.py`, `tools/base/common.py` | Combines textual tool declarations, per-tool module prompts, prompt-hub tool documents, and `TOPSAILAI_PROMPT_EXTRA_TOOLS` (with legacy `EXTRA_TOOLS`). With native tool calls enabled by `TOPSAILAI_USE_TOOL_CALLS`, ordinary textual tool declarations are omitted and tool schemas travel through the request's `tools` parameter. `TOPSAILAI_OBTAIN_TOOL_PROMPT_SCRIPT` runs once during `PromptBase` construction and appends non-empty stdout after a `---` separator. |

The command-backed prompt providers extend the existing main, tool, and environment categories; they do not create a fourth system-message category. Likewise, startup context assembled from `TOPSAILAI_CONTEXT_USER_MESSAGE`, `USER.md`, or launcher `settings.yaml` context sources is a user-role message rather than a system prompt.

Environment prompt generation currently uses the `_Base` class with `CurrentDate`, `CurrentSystem`, `CurrentProject`, and `CurrentEvents` subclasses, followed by a hardcoded list in `generate_prompt_for_env()`; it has no prompt-generator registry dictionary. The unified Hook framework has an `after_prompt_base_init` point and summary/input points, but no Hook Point that dynamically contributes environment-prompt content. Adding such behavior would require a new declared prompt Hook Point. A command whose output must refresh at turn boundaries is folded into `generate_prompt_for_env()` (`TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`) and reuses the existing environment-message refresh path, so no timer and no cache exist. A frequently changing local document needs no Hook Point and no cache: `ENV_PROMPT=<file>` is re-read on every regeneration, and the environment message is regenerated at each Agent iteration and each turn boundary, so the newest content reaches the model at the next request. A Hook Point would only be needed for remote content, TTL-bounded caching, or content contributed by plugins; periodic refresh would then require an explicit bounded cache/timer policy because no periodic prompt refresher currently exists.

## Unified Hook Point architecture

Current input and eight phase-one Summary checkpoints use named point functions → `hooks.invoke_hook_point`, initialized in `hooks/__init__.py`. Empty configuration discovers internal resources and merges external selections; Modules precede directly executed Scripts (no Summary payload). Workspace owners and business Hook keywords are removed. Shared prepared/trust and `application_access.py` remain legacy libraries, not automatic business wiring. See the [current migration contract](docs/Hooks_API.md#current-direct-entry-architecture). The following paragraph records the retained prepared framework, not the current direct-entry engine.

The [authoritative Hook design](features/feature-unified-hooks-design.md) requires one plan per Hook Point: 0..N Modules exposing `main(*args, **kwargs)`, ordered by final registered name, followed by exactly one framework-owned default terminal `hook_script` whose internal Scripts are ordered by final registered name. Both orders are case-sensitive Unicode ascending; duplicate keys within each kind reject. Script names have no format restrictions. Failed updates retain the last known good plan with desired/active mismatch diagnostics; first-time failure is unavailable. Only sync wait and async await are in target scope, not fire-and-observe. Arbitrary Module returns are wrapped in a framework-owned result envelope without a JSON-only business restriction. Script lists/folders and startup/lazy/decorator/function wrappers must not create peer Script plans. U06A–U06D implement unified synchronous execution: the configured adapter (`17d9e9ac`) routes through `execute_hook_point`, and ordinary `register_hook_point`/`dispatch_hook_point` (`14d61522`) retain scope-local source descriptors and capture/publish an exact plan under a deadline established before preparation. Generic Binding `register/dispatch` remains legacy. [Hooks API](docs/Hooks_API.md) documents results and execution-local custody. U07 desired/active LKG diagnostics, U08 awaited cancellation custody, U09 Catalog-authorized blocking and U10 breaking nonwaiting removal are committed. U11A–E add real-process business/exit evidence (latest selected affected run: 480 passed). The facade retains DispatchReport with unified_result. [Remaining acceptance](issues/issue-hook-point-default-script-handler-architecture.md) is U11H final regression and the Human decision on accepted provenance REDs; this is not unrestricted ALL GREEN. Core rollout remains deferred.

## Core Modules

### Memory Lifecycle Sync Dispatch

References:
- `tools/story_memory_tool.py`
- `tools/memory_tool_utils/memory_hooks.py`
- `tools/memory_tool_utils/memory_stat.py`
- `scripts/mem_graph_sync.py`
- `scripts/mem_graph_sync_outbox.py`

Successful personal memory `create` and `update` operations broadcast a versioned lifecycle event after the local write succeeds. `TOPSAILAI_MEMORY_SYNC_HOOKS` optionally maps either event to external script bindings (`script`, `timeout`, `enabled`, and `env_keys`); the dispatcher sends the complete v1 event as JSON on stdin, ignores unknown events such as `delete`, fails open, and coexists with the legacy `TOPSAILAI_HOOK_SCRIPTS_MEMORY_WRITE` scripts.

The core dispatcher is transport-neutral and contains no mem-graph API logic. The external `scripts/mem_graph_sync.py` consumer owns readiness checks, retries, stat updates, and the bounded durable outbox; it creates a new personal-scope node for every event under the account-level test identity `EXTERNAL_USER_ID="test"`. This is append-only snapshot synchronization: existing nodes are never queried, updated, or deleted, and local memory remains authoritative when the remote service is unavailable.

### Thread-Local Agent Object

References:
- ai_base/agent_base.py
- ai_base/llm_base.py
- ai_base/prompt_base.py
- context/token.py
- utils/thread_local_tool.py

During agent execution, the current `agent_object` (an `AgentBase` instance) is stored in thread-local storage. This allows any code running within the same thread — particularly tools — to access the active agent's state without explicit parameter passing.

The thread-local utilities are provided by `utils/thread_local_tool.py`:

- `ctxm_set_agent(agent_obj)` — Context manager that sets the agent object in thread-local storage for the duration of the context. It also tracks recursion depth via `KEY_AGENT_DEEP` and enforces a maximum depth of `MAX_AGENT_DEEP` (default 3).
- `get_agent_object()` — Retrieves the current agent object from thread-local storage, or `None` if not set.

**Typical use case in tools:**

When a tool needs to inspect or use the current agent's messages, it can retrieve the agent object from thread-local storage:

```python
from topsailai.utils.thread_local_tool import get_agent_object

def my_tool():
    agent = get_agent_object()
    if agent:
        messages = agent.messages
        # Use messages for context-aware processing
```

**Accessing related runtime objects:**

From the agent instance, access shared runtime objects through the typed runtime facade:

```python
from topsailai.utils.thread_local_tool import get_agent_object

def my_tool():
    agent = get_agent_object()
    if agent:
        llm_model = agent.runtime.llm_model
        token_stat = agent.runtime.token_stat
```

`AgentBase` and `LLMModel` internals may continue to access the objects they own directly; callers outside those ownership boundaries should use `agent.runtime`.


## MEMO: Lazy Import Allowance for `openai`

**Date:** 2026-07-07
**Files:**
- `/TopsailAI/src/topsailai/ai_base/llm_base.py`
- `/TopsailAI/src/topsailai/ai_base/llm_control/`
- Any other modules that import `openai` or closely related packages

### Conclusion
The `openai` module has a long import time. To reduce startup overhead, **lazy import is allowed** for any import that involves the `openai` module or modules closely related to it.

### What this means
- Code that does not immediately need `openai` functionality should defer the import until the first use.
- This applies both to direct `import openai` statements and to imports of project modules whose only purpose is to wrap or extend `openai` behavior.
- Prefer local imports inside functions or methods over module-level imports when the dependency is only needed at runtime.

### Example
```python
def create_client():
    import openai
    return openai.OpenAI(api_key=api_key, base_url=base_url)
```

### Note for maintainers
- Do not eagerly move `openai` imports back to module level for stylistic reasons alone.
- When reviewing changes, verify that lazy imports still keep exception handling and type hints correct.
- If a module is imported purely as a thin wrapper around `openai`, consider lazy importing that wrapper as well.


## MEMO: Auto Session-Name Thread Must Not Consume Startup Context

**Date:** 2026-07-06
**Files:**
- `/TopsailAI/src/topsailai/context/agent_startup.py`
- `/TopsailAI/src/topsailai/context/ctx_manager.py`
- `/TopsailAI/src/topsailai/workspace/agent_shell.py`
- `/TopsailAI/src/topsailai/workspace/llm_shell.py`
- `/TopsailAI/src/topsailai/ai_base/agent_base.py`
- `/TopsailAI/src/topsailai/ai_base/prompt_base.py`
- `/TopsailAI/src/topsailai/utils/env_tool.py`

### Conclusion
The main agent owns startup-context loading, including the gated `{TOPSAILAI_HOME}/USER.md` content and `TOPSAILAI_CONTEXT_USER_MESSAGE`. The process-wide consumption latch remains owned by `utils/env_tool.py`: `context_user_message_content` reads startup context, while `clean_context_x_message()` consumes it and prevents later automatic USER.md loading.

When automatic session naming is enabled, the naming worker must not compete with the main agent for startup context. Its internal `get_llm_chat(..., load_startup_context=False)` call constructs a prompt that does not read explicit startup context or USER.md and does not invoke startup-context cleanup.

### Startup ordering
Each agent has an independent `context.agent_startup.AgentStartupState`. The state starts as pending, and `ai_base/agent_base.py` publishes `started` only after the agent's first `new_session()` succeeds. The session-name worker waits on this state through `context/ctx_manager.py`; it proceeds after startup completion, or stops on cancellation or a bounded wait timeout. The state is not an environment variable or a thread-local fallback, and later turns do not reset it.

This establishes the required ordering: the main agent processes and consumes startup context first, publishes startup completion, and only then allows the naming worker to continue. The naming worker still has no authority to consume startup context even if startup ordering changes.

### Maintenance guidance
Any new auxiliary LLM path created during agent startup must explicitly decide whether it is allowed to load startup context. Internal naming and other ephemeral prompts should opt out rather than mutating shared environment variables. When changing `AgentStartupState`, startup publication, or `load_startup_context`, update this entry and preserve the separation between `utils/env_tool.py`'s consumption control and AgentCore's startup coordination.


## Tool Execution Entry Point

**Date:** 2026-06-27
**File:** `/TopsailAI/src/topsailai/ai_base/agent_types/tool.py`

### Conclusion
The immediate entry point for executing a single tool call is the standalone function `exec_tool_func(tool_func, args, tool_name)` in `/TopsailAI/src/topsailai/ai_base/agent_types/tool.py`.

### What it does
- Calls `tool_func(**args)`.
- Catches exceptions (except `AgentToolCallException`, which is re-raised).
- Records the call via `tool_stat.record_tool_call(...)`.
- Truncates the stringified result if it exceeds `TOPSAILAI_TOOL_CALL_MAXIMUM_RETURN`.
- Returns the raw result, a truncated string, or an error string.

### Caller context
`exec_tool_func` is invoked by `StepCallTool.execute_step_action()` in the same file, which is part of the ReAct step loop. `execute_step_action()` is responsible for:
- Parsing the tool-call step.
- Resolving the tool name via `get_tool_func(tools, tool)`.
- Calling `exec_tool_func`.
- Handling `AgentFinalAnswer` to complete the task.

### Note for maintainers
When tracing how an agent invokes a tool, start at `StepCallTool.execute_step_action()` for the step-loop perspective, and at `exec_tool_func()` for the actual tool-function invocation, exception handling, and result truncation.
- **Human decision tool:** see `src/topsailai/tools/human_tool.py` (`human_tool-ask_decision`) for asking users decisions when tasks are blocked.

### Context Archiving via `link_message`

References:
- ai_base/prompt_base.py
- context/chat_history_manager/__base.py
- context/ctx_manager.py

The agent keeps a running message history in `agent.messages` (managed by `PromptBase`). As the conversation grows, the context can exceed token or length thresholds. To keep the active context slim without losing information, the system archives oversized message fragments into persistent storage and replaces them with lightweight references.

This archiving logic is triggered automatically inside `PromptBase.append_message()` via `PromptBase.call_hooks_ctx_history()`:

1. **Session recording** — If a session ID exists, the last appended message is persisted via `hook.add_session_message()` (unless it is a system message).
2. **Threshold check** — `ThresholdContextHistory.is_exceeded()` evaluates whether the context needs slimming. It checks:
   - Message count against `CONTEXT_MESSAGES_SLIM_THRESHOLD_LENGTH` (default 43, minimum 27).
   - Token usage ratio against `CONTEXT_MESSAGES_SLIM_THRESHOLD_TOKENS` (default 128000) multiplied by `token_ratio` (0.8).
   - Prefers `agent.runtime.token_stat.uncached_tokens` when available; falls back to `count_tokens(str(messages))`.
3. **Archive pass** — When exceeded, each configured context-history manager (`ChatHistoryBase`) runs `link_messages(messages)`.

The actual archive transformation is implemented in `context/chat_history_manager/__base.py` by `ContextManager.link_messages()`:

- **Scan range** — Processes messages from `NON_SYSTEM_PROMPT_MESSAGE_INDEX` (default 3) up to `index_end=-11`, i.e. it skips the system prompts at the head and the most recent messages at the tail.
- **Eligible roles** — Ignores `system` and plain `user` messages, except user messages that carry a `tool_call_id` (tool observations).
- **Eligible content** — Only `action` and `observation` step names are considered for archiving.
- **Size gate** — A content fragment is archived only when `len(str(content_dict)) > max_size` (default 1024 bytes).
- **Storage** — `ContextManager._link_msg_id()` stores the original content in `chat_history_messages` keyed by an MD5 `msg_id`, creates a session mapping, and replaces the in-place content with:

```json
{"step_name": "archive", "raw_text": "retrieve_msg by msg_id=<msg_id>"}
```

- **Cleanup** — After archiving, `tool_calls` are removed from the message (but `tool_call_id` is intentionally preserved to avoid `bad_request_error`).

Archived messages can later be retrieved by `msg_id` using `ContextManager.retrieve_message(msg_id)` or loaded for an entire session via `retrieve_messages(session_id)`.

**Key design considerations:**

- Archiving is transparent to the LLM: the active context still contains a placeholder, while the heavy payload lives in persistent storage.
- Only `action`/`observation` payloads are archived because they tend to be the largest and are less critical for immediate reasoning than recent user/assistant turns.
- The tail window (`index_end=-11`) is preserved so the most recent context remains fully materialized for the next LLM call.
- Errors during hook execution are caught and logged; a failure in one manager does not block the others.

### new_session and context_message persistence

In `PromptBase.new_session()`, `context_message` and `user_message` are appended as two separate user messages. Although `append_message()` calls `call_hooks_ctx_history()` to persist the latest message immediately, this only happens when the thread-local `KEY_SESSION_ID` is set.

1. `thread_local KEY_SESSION_ID` is intentionally used as a switch to control whether new messages are persisted to the session.
2. `llm_shell` sets `KEY_SESSION_ID`, but `agent_shell` does NOT set `KEY_SESSION_ID`. `agent_shell` intentionally does **not** set `thread_local KEY_SESSION_ID`, so `PromptBase.new_session()` → `append_message()` → `call_hooks_ctx_history()` is a no-op for persistence in the agent path.
3. `PromptBase.new_session()` is only for initializing in-memory `messages`; it is unrelated to persistent session storage. There is no "Session-ID timing gap". Persistent storage is handled later by workspace-layer hooks that already have `session_id`.

## MEMO: Database-Management Purity Rule

**Date:** 2026-07-05
**Files:**
- `/TopsailAI/src/topsailai/context/chat_history_manager/sql.py`
- `/TopsailAI/src/topsailai/context/session_manager/sql.py`

### Conclusion
Methods tightly related to database management must remain pure management layers and must not contain business logic.

### What this means
- `context/chat_history_manager/sql.py` and `context/session_manager/sql.py` are responsible only for storing, retrieving, and deleting records.
- They should not make agent-level decisions, interpret message semantics, trigger side effects such as LLM calls, or encode workflow rules.
- Business logic — including summarization, context pruning, task interpretation, and agent orchestration — belongs in higher layers such as `workspace/context/`, `ai_base/`, or dedicated manager wrappers.

### Examples of concerns to keep out
- Deciding whether a message should be archived or summarized.
- Interpreting `step_name` values to drive behavior.
- Calling hooks, tools, or LLMs.
- Enforcing application-level invariants that are not required for data integrity.

### Note for maintainers
- When adding a new method to `ChatHistorySQLAlchemy` or `SessionSQLAlchemy`, ask whether it is purely about data management. If it requires domain knowledge beyond the schema, move it to a higher-level module.
- Keep SQL managers thin: create, read, update, delete, list, and simple cleanup are acceptable; everything else should be layered above.


### Coding Conventions for Context Runtime

The context runtime classes (`ContextRuntimeData`, `ContextRuntimeAgent2LLM`, and their base `ContextRuntimeBase`) manage two message stores:

- `self.messages` — messages in the **User2Agent** layer (persisted session messages).
- `self.ai_agent.messages` — messages in the **Agent2LLM** layer (ephemeral ReAct context).

To keep persistence, summarization, and token accounting consistent, all mutations to these lists must go through the provided accessor/mutator methods.

#### Rule

> `TopsailAI/src/topsailai/workspace/context/ctx_runtime.py` 对 `self.messages` 的变更必须使用 `self.set_messages`、`self.append_message`、`self.reset_messages` 等方法，不可以直接操作 `self.messages = xxx`。

The same discipline applies to `self.ai_agent.messages` in `workspace/context/agent2llm.py`: prefer `self.ai_agent.messages += [...]` or slice-based reassignment only when the logic explicitly intends to replace the list, and always keep summarization/token hooks in mind.

#### Approved methods for `self.messages`

| Method | Purpose | Defined in |
|--------|---------|------------|
| `self.append_message(message)` | Append a single message dict. | `workspace/context/base.py` |
| `self.set_messages(value)` | Replace the entire list with a new list (clears and extends in-place). | `workspace/context/base.py` |
| `self.reset_messages()` | Reload messages from session storage via `ctx_manager`. | `workspace/context/base.py` |

#### Why this matters

1. **Single source of truth**: `set_messages()` clears the existing list and extends it in place, avoiding accidental aliasing of the internal list with an external object.
2. **Persistence parity**: `append_message()` and `reset_messages()` are used by `ContextRuntimeData.add_session_message()` and `summarize_messages_for_processed()` to keep the in-memory `self.messages` synchronized with the persisted session store.
3. **Token accounting**: After summarization, `ContextRuntimeAgent2LLM.summarize_messages_for_processing()` calls `self.ai_agent.runtime.token_stat.add_msgs(...)`; direct assignment can bypass this bookkeeping.
4. **Task-message preservation**: Summarization logic splits and re-merges task messages; using the controlled mutators ensures the preserved messages end up in the right order.

#### Practical examples

```python
# GOOD: append a message
self.append_message({"role": "user", "content": "hello"})

# GOOD: replace the whole list safely
self.set_messages(new_messages)

# GOOD: reload from session storage
self.reset_messages()

# BAD: direct assignment bypasses the controlled mutator
self.messages = new_messages
```

#### Agent2LLM layer notes

In `workspace/context/agent2llm.py`, `del_agent_messages()` and `summarize_messages_for_processing()` mutate `self.ai_agent.messages` directly because they operate on the ephemeral ReAct context and must preserve the work-memory prefix (`self.ai_agent.messages[:index]`). When modifying that layer, always preserve the prefix returned by `self.ai_agent.get_work_memory_first_position()` and update `self.ai_agent.runtime.token_stat` afterward when tokens change materially.

---

## Summarize Trigger Logic

Both the **User2Agent** and **Agent2LLM** layers use a two-threshold strategy to decide when to summarize context. The entry points are `is_need_summarize_for_processed()` (User2Agent, in `workspace/context/ctx_runtime.py`) and `is_need_summarize_for_processing()` (Agent2LLM, in `workspace/context/agent2llm.py`).

### Summarization Implementation Location

| Layer | Trigger / Decision | Actual Summarization Logic |
|-------|-------------------|---------------------------|
| **User2Agent** | `is_need_summarize_for_processed()` in `workspace/context/ctx_runtime.py` | `summarize_messages_for_processed()` in `workspace/context/ctx_runtime.py` |
| **Agent2LLM** | `is_need_summarize_for_processing()` in `workspace/context/agent2llm.py` | `summarize_messages_for_processing()` in `workspace/context/agent2llm.py` |

Both implementations share the same final message structure:

```
new_messages = head_portion + [summary_answer] + [last_user_message]
```

- `head_portion` — messages from the start of the list up to and including the first `role=user, step_name=task` message.
- `summary_answer` — a single assistant message produced by `_summarize_messages()` (defined in `workspace/context/base.py`), which receives the current runtime messages as input.
- `last_user_message` — the final user message in the original list, preserved unchanged so the next turn still has a user prompt to respond to.

### Runtime Message Variables

The messages that are evaluated and summarized are the **runtime** message lists held by each context-runtime class:

| Layer | Class | Runtime Message Variable | Defined in |
|-------|-------|--------------------------|------------|
| **User2Agent** | `ContextRuntimeData` | `self.messages` | `workspace/context/ctx_runtime.py` |
| **Agent2LLM** | `ContextRuntimeAgent2LLM` | `self.ai_agent.messages` | `workspace/context/agent2llm.py` |

These variables contain the current in-memory conversation context. The summarization methods read from them, produce the `summary_answer`, and then rebuild the list as `head_portion + [summary_answer] + [last_user_message]`.

### Common Threshold Mechanism

Both methods first call `_get_quantity_threshold(env_key)` (defined in `workspace/context/base.py`) to obtain a randomized message-count threshold. Each layer uses its own environment variable, falling back to the legacy shared variable only when the layer-specific one is not configured:

1. Read the layer-specific quantity threshold (`TOPSAILAI_USER2AGENT_MESSAGES_QUANTITY_THRESHOLD` for User2Agent, `TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD` for Agent2LLM) as an integer.
2. If the layer-specific value is unset, empty, `0`, or negative, fall back to `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD`.
3. If the fallback value is also `0`, negative, or unset, quantity-based summarization is disabled.
4. Otherwise, combine the configured value with a small random prime (`13, 17, 19, 23`) and return the larger one.

This randomization avoids synchronized summarization spikes across multiple agents.

### User2Agent — `is_need_summarize_for_processed()`

- **Quantity check**: compares `len(self.messages)` (the persisted User2Agent session messages) against the randomized quantity threshold.
- **Token check**: reads `TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD` (default `0`, i.e. disabled). If set to a positive value, compares `self.ai_agent.runtime.token_stat.current_tokens` against it.
- **Trigger**: returns `True` if either the quantity threshold or the token threshold is exceeded.

### Agent2LLM — `is_need_summarize_for_processing()`

- **Quantity check**: builds an extended candidate list from fixed primes `[23, 27, 29, 31, 37, 41, 43, 47]`, appends the configured quantity threshold, and optionally appends `quantity_threshold * 2`. It then picks a random value from this list and ensures it is at least the configured threshold. Finally it compares `len(self.ai_agent.messages)` against this value.
- **Token check**: reads `TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD` (default `128000`). If positive, compares `self.ai_agent.runtime.token_stat.current_tokens` against it.
- **Trigger**: returns `True` if either the quantity threshold or the token threshold is exceeded.

### Key Differences

| Aspect | User2Agent (`is_need_summarize_for_processed`) | Agent2LLM (`is_need_summarize_for_processing`) |
|--------|-----------------------------------------------|-----------------------------------------------|
| Source messages | `self.messages` (persisted session) | `self.ai_agent.messages` (ephemeral ReAct context) |
| Quantity env var | `TOPSAILAI_USER2AGENT_MESSAGES_QUANTITY_THRESHOLD` (falls back to `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD`) | `TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD` (falls back to `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD`) |
| Token env var | `TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD` (default `0`, disabled) | `TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD` (default `128000`) |
| Randomization | Random prime vs configured value | Extended prime list, may include `2x` configured value |
| Summary persistence | Saves summary into session/memory and deletes old raw messages | Replaces agent messages with summary while preserving head offset, session messages, and last user message |

### Environment Variables

See `docs/Environment_Variables.md` and `env_template` for full details. The relevant variables are:

- `TOPSAILAI_USER2AGENT_MESSAGES_QUANTITY_THRESHOLD` — message-count threshold for User2Agent summarization. Falls back to `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD` when unset/empty/0/negative.
- `TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD` — message-count threshold for Agent2LLM summarization. Falls back to `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD` when unset/empty/0/negative.
- `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD` — legacy shared message-count threshold used as a fallback by both layers.
- `TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD` — token threshold for Agent2LLM summarization.
- `TOPSAILAI_USER2AGENT_TOKEN_SUMMARIZE_THRESHOLD` — token threshold for User2Agent summarization (disabled by default).
- `TOPSAILAI_CONTEXT_MESSAGES_HEAD_OFFSET_TO_KEEP` — number of head messages to retain after summarization.
- `TOPSAILAI_CTX_SUMMARY_KEEP_SESSION_MESSAGES` — whether Agent2LLM summary should keep User2Agent session messages.

Note: the context-history "slimming" thresholds (`CONTEXT_MESSAGES_SLIM_THRESHOLD_*`) are a separate mechanism handled by `PromptBase.call_hooks_ctx_history()` and archive oversized `action`/`observation` payloads without producing a summary.

### Why Agent2LLM Uses a Larger Quantity-Threshold Pool

The two conversation layers have very different message rates, so their quantity-threshold randomization is tuned separately:

- **User2Agent** is the human↔agent layer. It receives messages only when the human sends input, so the message count grows slowly.
- **Agent2LLM** is the agent↔LLM layer while the agent is actively working. A single human task can trigger many ReAct turns, tool calls, and observations, so the message count grows much faster.

Because one user2agent message can spawn many agent2llm messages, Agent2LLM uses a larger candidate pool (`[23, 27, 29, 31, 37, 41, 43, 47]` plus optional `quantity_threshold * 2`) and enforces `max(random_choice, quantity_threshold)`. This raises the effective ceiling for the busier layer and avoids summarizing the agent's working context too aggressively in the middle of task execution, while still guaranteeing the threshold never drops below the configured value.

## Adding Messages to a Session

There are two primary ways to add a message to a session.

### 1. CLI Script

**File:** `/TopsailAI/cli/topsailai_session_add_message.py`

A thin wrapper around `workspace.llm_shell.get_llm_chat()`.

| Item | Detail |
|------|--------|
| **Purpose** | Prepare an `LLMChat` instance for a given session with an initial user message. |
| **Entry point** | `python /TopsailAI/cli/topsailai_session_add_message.py -s <session_id> -m <message>` |
| **Key parameters** | `-s/--session_id` (required), `-m/--message` (required); `session_id` falls back to `env_tool.get_session_id()` if omitted. |
| **Side effects** | Loads existing session messages via `ctx_manager.get_messages_by_session()`; creates the session via `ctx_manager.create_session(session_id, task=message)` if it does not exist; appends the new message to the in-memory `PromptBase`. It does **not** call `LLMChat.chat()`, so no LLM request is made and no assistant reply is produced. Persistence of the new message depends on the configured chat-history managers and any hooks triggered later. |

### 2. Direct API

**File:** `/TopsailAI/src/topsailai/context/ctx_manager.py`

**Function:** `add_session_message(session_id: str, message: dict) -> bool`

| Item | Detail |
|------|--------|
| **Purpose** | Persist a raw message dictionary directly to all configured chat-history managers. |
| **Entry point** | `from topsailai.context import ctx_manager; ctx_manager.add_session_message(session_id, message)` |
| **Key parameters** | `session_id` — target session; `message` — message dict (e.g., `{"role": "user", "content": "..."}`). |
| **Side effects** | Reads `CONTEXT_HISTORY_MANAGERS` to obtain manager instances; calls `mgr.add_session_message(message, session_id=session_id)` for each. Returns `True` only if at least one manager is configured and the message is handed to it. Does **not** create the session, acquire locks, or trigger summarization hooks. |

### When to Use Which

- Use the **CLI script** when you want to bootstrap an `LLMChat` session with a user message without running a full agent loop.
- Use **`ctx_manager.add_session_message()`** when you need to append a pre-built message dict to session storage directly from code.

## Constants and Message Definitions

References:
- `ai_base/constants.py`

The `ai_base/constants.py` file centralizes common constants used across the agent framework, including message roles, `step_name` values, and message content dictionary keys.

### Message Roles

| Constant | Value | Description |
|----------|-------|-------------|
| `ROLE_USER` | `"user"` | Messages from the human user. |
| `ROLE_ASSISTANT` | `"assistant"` | Messages generated by the AI assistant. |
| `ROLE_SYSTEM` | `"system"` | System-level messages and prompts. |
| `ROLE_TOOL` | `"tool"` | Messages containing tool execution results. |

### Step Names

`step_name` values identify the type or purpose of a message content block in the agent's internal message flow.

| Constant | Value | Description |
|----------|-------|-------------|
| `STEP_NAME_TASK` | `"task"` | Represents a task or user request. |
| `STEP_NAME_ACTION` | `"action"` | Represents a tool/action invocation. |
| `STEP_NAME_THOUGHT` | `"thought"` | Represents the agent's reasoning or thought. |
| `STEP_NAME_INQUIRY` | `"inquiry"` | Represents an inquiry or question. |
| `STEP_NAME_FINAL` | `"final"` | Represents the final answer. |
| `STEP_NAME_OBSERVATION` | `"observation"` | Represents the result/observation from a tool or environment. |

### Message Content Keys

Message content is commonly represented as a dictionary using the following keys.

| Constant | Value | Description |
|----------|-------|-------------|
| `MSG_KEY_STEP_NAME` | `"step_name"` | Key for the step name field. |
| `MSG_KEY_RAW_TEXT` | `"raw_text"` | Key for the raw text payload. |
| `MSG_KEY_TOOL_CALL` | `"tool_call"` | Key for the tool call identifier/name. |
| `MSG_KEY_TOOL_ARGS` | `"tool_args"` | Key for the tool call arguments. |

### Other Constants

| Constant | Value | Description |
|----------|-------|-------------|
| `LLM_KEYWORD_MISTAKE` | `"LLM Mistake"` | Keyword prefix used in logs for LLM mistake events. |
| `LLM_KEYWORD_SERVICE` | `"LLM Service"` | Keyword prefix used in logs for LLM service events. |
| `DEFAULT_LLM_SLOW_CHAT_THRESHOLD` | `60` | Default threshold in seconds for detecting slow LLM chats. |
| `NON_SYSTEM_PROMPT_MESSAGE_INDEX` | `3` | Starting index for non-system messages when processing context history. |


## Known Pitfall: `_get_token_calculation_messages` Override in `ContextRuntimeData`

**File:** `workspace/context/ctx_runtime.py`
**Related:** `workspace/context/base.py` (`_summarize_runtime_messages`, `_get_current_tokens`)

### Problem

`ContextRuntimeData` previously overrode `_get_token_calculation_messages()` with:

```python
def _get_token_calculation_messages(self):
    return self.messages
```

This override unconditionally returned the **User2Agent** session messages (`self.messages`), bypassing the base-class logic that returns `self.ai_agent.messages` when an agent is present.

### Impact

When `_summarize_runtime_messages()` in `workspace/context/base.py` called `self._get_token_calculation_messages()` during **Agent2LLM** summarization, it received the wrong message source. The summarizer could end up consuming User2Agent session messages instead of the ephemeral Agent2LLM messages it was supposed to summarize.

### Fix

The override was removed from `ContextRuntimeData`. The base implementation now handles both layers correctly:

```python
def _get_token_calculation_messages(self):
    if self.ai_agent:
        return self.ai_agent.messages[:]
    return self.messages[:]
```

### Lesson

Do **not** override layer-aware accessors in subclasses unless the layer semantics genuinely change. `ContextRuntimeData` is the concrete runtime class used for both User2Agent and Agent2LLM operations; overriding a shared accessor here silently broke Agent2LLM token calculation and summarization.


## Context Runtime Design Convention

**Applies to:** `workspace/context/base.py`, `workspace/context/agent2llm.py`, `workspace/context/ctx_runtime.py`

### Class Hierarchy

```
ContextRuntimeBase
  └── ContextRuntimeAgent2LLM
        └── ContextRuntimeData
```

- `ContextRuntimeBase` defines the shared runtime state (`session_id`, `messages`, `ai_agent`) and common helpers.
- `ContextRuntimeAgent2LLM` adds behavior for the **Agent2LLM** layer (agent → LLM ReAct context).
- `ContextRuntimeData` extends the same instance to add **User2Agent** layer behavior (user → agent session messages).

Because `ContextRuntimeAgent2LLM` is the parent of `ContextRuntimeData`, both layers operate on the **same `ContextRuntime` instance**. `self.messages` (User2Agent session) and `self.ai_agent.messages` (Agent2LLM context) coexist on one object.

### Design Rule

1. **Common/shared methods must live in `ContextRuntimeBase`.**
   Examples: `append_message`, `set_messages`, `reset_messages`, `_summarize_messages`, `_get_quantity_threshold`, `_get_head_offset_to_keep_in_summary`.

2. **Layer-specific methods must use distinct names rather than overriding a base method with different semantics.**
   - Agent2LLM layer uses the `*_for_processing` suffix:
     - `summarize_messages_for_processing`
     - `is_need_summarize_for_processing`
     - `del_agent_messages`
   - User2Agent layer uses the `*_for_processed` suffix or session-oriented names:
     - `summarize_messages_for_processed`
     - `is_need_summarize_for_processed`
     - `del_session_messages`
     - `add_session_message`

3. **Do not override layer-aware accessors in subclasses.**
   A subclass such as `ContextRuntimeData` must not override a base method like `_get_token_calculation_messages()` to return a different message layer. Because the instance is shared, such an override silently changes behavior for both layers. If a layer genuinely needs a different accessor, introduce a new method with a layer-specific name instead.

### Why This Matters

Overriding a shared accessor in a subclass breaks polymorphic expectations: callers in the base class (e.g. `_summarize_runtime_messages` or `_get_current_tokens`) invoke the method expecting the layer-appropriate message source, but the override forces every caller to receive the same layer. Since `ContextRuntimeData` is the concrete runtime used by the agent shell, the override affected both User2Agent and Agent2LLM code paths.

### Practical Checklist

- Before adding a method to `ContextRuntimeAgent2LLM` or `ContextRuntimeData`, ask whether it is truly layer-specific.
- If it is layer-specific, give it a name that clearly identifies the layer (`*_for_processing` / `*_for_processed`).
- If it is shared, move it to `ContextRuntimeBase`.
- Avoid overriding methods defined in `ContextRuntimeBase`; prefer adding new, explicitly named methods.

## MEMO: `last_user_message` intentionally scans the User2Agent layer

**Date:** 2026-06-26
**File:** `/TopsailAI/src/topsailai/workspace/context/base.py` (`last_user_message` property)
**Discussion:** Review of context-runtime override/mutator pitfalls

### Conclusion
The `last_user_message` property intentionally scans `self.messages` (the **User2Agent** persisted session layer), even when it is used from the **Agent2LLM** summarization path.

### Rationale
- `self.messages` holds the real human-to-agent conversation.
- `self.ai_agent.messages` holds the ephemeral agent-to-LLM ReAct context, which contains internal `user` role messages such as tool observations and task injections.
- When summarizing the Agent2LLM context, the "last user message" that must be preserved is the most recent **real human input**, not an internal ReAct/tool message.
- Therefore, scanning `self.messages` is the correct design choice.

### Note for maintainers
Do not change `last_user_message` to scan `self.ai_agent.messages`. If a future use case genuinely needs the last user-like message inside the Agent2LLM layer, add a new layer-specific helper instead of modifying this property.

## MEMO: `_get_token_calculation_messages` returns `self.ai_agent.messages` by design

**Date:** 2026-06-26
**File:** `/TopsailAI/src/topsailai/workspace/context/base.py` (`_get_token_calculation_messages`)
**Discussion:** Review challenge from Human.Topsail

### Conclusion
`_get_token_calculation_messages()` intentionally returns `self.ai_agent.messages` whenever an agent is present, even when called from the User2Agent summarization path.

### Rationale
- `self.messages` (User2Agent persisted session) is loaded as the starting prefix of `self.ai_agent.messages` via `ContextRuntimeAIAgent.add_runtime_messages()`.
- Therefore `self.ai_agent.messages` already contains `self.messages`.
- `self.ai_agent.messages` represents the complete runtime context that the LLM actually sees, including both the human↔agent conversation and the agent's internal ReAct messages.
- Using `self.ai_agent.messages` for token calculation and runtime-mode summarization gives a consistent, complete view of the active context for both User2Agent and Agent2LLM layers.

### Note for maintainers
Do not change `_get_token_calculation_messages()` to return `self.messages` for User2Agent calls. If a future use case genuinely needs to count only the User2Agent session messages, add a new layer-specific helper instead of modifying this shared accessor.

## MEMO: Context Summarization Message Ordering Convention

**Date:** 2026-07-02
**Files:**
- `/TopsailAI/src/topsailai/workspace/context/base.py`
- `/TopsailAI/src/topsailai/workspace/context/ctx_runtime.py`
- `/TopsailAI/src/topsailai/workspace/context/agent2llm.py`

### Convention
After context summarization, the rebuilt message list must follow this order:

```
head_portion + head_offset + tail_offset + [summary_answer] + [last_user_message]
```

In plain terms: **preserve the original head and tail messages first, then add the summary answer, then the last user message**. Duplicates must be skipped.

### Terminology
- `head_portion` — messages from the beginning up to and including the first `role=user, step_name=task` message.
- `head_offset` — the first `head_offset_to_keep` messages kept verbatim (read from `TOPSAILAI_CONTEXT_MESSAGES_HEAD_OFFSET_TO_KEEP`).
- `tail_offset` — the last `tail_offset_to_keep` messages kept verbatim (read from `TOPSAILAI_CONTEXT_MESSAGES_TAIL_OFFSET_TO_KEEP`).
- `summary_answer` — exactly one assistant message produced by the LLM summarizer.
- `last_user_message` — exactly one final user message kept at the tail.

> **Note:** `head_portion` and `head_offset` are often spoken of together as "head"; the same applies to `tail_portion` and `tail_offset` as "tail". The principle is simply `[head + tail] + [summary] + [last_user_message]`.

### No Duplicates
When merging preserved head/tail messages with the summary and last user message, always check `if msg not in new_messages` before appending. This prevents the same message from appearing twice when, for example, the last user message is also part of the head portion or tail offset.

### Applies To
Both summarization paths must follow this convention:
- **User2Agent** — `ContextRuntimeData.summarize_messages_for_processed()` in `workspace/context/ctx_runtime.py`.
- **Agent2LLM** — `ContextRuntimeAgent2LLM.summarize_messages_for_processing()` in `workspace/context/agent2llm.py`.

### Note for maintainers
When modifying summarization logic, keep this ordering invariant intact. If a future use case needs a different ordering, add a new method or configuration path rather than silently changing the shared convention.

## MEMO: Tool-Call Pairing and Representation Invariants

**Date:** 2026-08-28
**Files:**
- `utils/message_tool.py`
- `ai_base/llm_control/base_class.py`
- `ai_base/llm_hooks/hook_before_chat/tool_call_pairing.py`
- `ai_base/llm_hooks/executor.py`
- `context/chat_history_manager/__base.py`
- `context/ctx_manager.py`
- `workspace/context/agent2llm.py`
- `workspace/context/ctx_runtime.py`

### Invariants

Every `role="tool"` message must have a preceding assistant message whose `tool_calls` declares its `tool_call_id`. A violation makes the provider reject the whole request with `400 No tool call found for function call output with call_id ...`, and because the offending message stays in the context, the failure repeats on every retry and every later turn.

Structured message fields such as `tool_calls` must be persisted as plain JSON-compatible dict/list values. They must not rely on a generic `default=str` fallback, because SDK object representations are not a reversible storage protocol.

### Enforcement

- **Request boundary (last resort):** `build_parameters_for_chat()` normalizes `tool_calls` both before and after configurable formatting hooks, then drops orphaned tool messages. This guard cannot be disabled by replacing `TOPSAILAI_HOOK_BEFORE_LLM_CHAT`.
- **Session persistence:** `ContextManager.add_session_message()` uses the shared tool-call normalizer before generic JSON serialization. SDK/Pydantic objects become plain mappings; malformed representations are stripped with a bounded warning instead of being stringified.
- **Producers must not create pairing violations:** summarization and session-tail truncation windows are expanded to be tool-call-pair atomic (`expand_tail_start_for_tool_pairing`), and index-based Agent2LLM pruning expands each selected index to the whole call group (`expand_indexes_for_tool_pairing`).
- **Deterministic 400 classification:** built-in non-retryable rules require known orphan-tool phrases or contextual field-and-qualifier combinations. Generic `function_call_output` or `tool_call_id` mentions remain retryable; `TOPSAILAI_LLM_NON_RETRYABLE_BAD_REQUEST_MARKERS` can add provider-specific substring rules but cannot disable built-ins.

### Rule for new code

Any new code that persists structured message fields must normalize them explicitly before generic JSON serialization. Any code that removes, reorders, or slices context messages must reuse the shared helpers in `utils/message_tool.py` instead of writing its own normalization or pairing logic. Pairing must be resolved against the same message slice the mutation operates on.

### Note for maintainers

Historical SDK repr values are intentionally not reconstructed with regex, `eval`, or `ast.literal_eval`; malformed values are safely stripped at the request boundary. Database backfill and pair-aware User2Agent deletion remain deferred. Fresh structured in-memory messages can support pair-aware deletion later without requiring a database backfill.
## MEMO: Agent2LLM Message Persistence Across Turns

**Date:** 2026-07-16
**Files:**
- `/TopsailAI/src/topsailai/ai_base/prompt_base.py`
- `/TopsailAI/src/topsailai/workspace/context/agent.py`

### Conclusion
The environment variable `TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS` adds an optional persistence mode for the Agent2LLM message context. When enabled, Agent2LLM messages are preserved across User2Agent turns instead of being reset each turn.

### Behavior

- **Default (`0`)**: `PromptBase.init_prompt()` resets `ai_agent.messages` to the system prompts at the start of each turn. The `hook_after_init_prompt` then reloads the User2Agent session and `ContextRuntimeAIAgent.add_runtime_messages()` appends the full session to `ai_agent.messages`.
- **Persistence mode (`1`)**: `PromptBase.init_prompt()` skips `reset_messages()` when `ai_agent.messages` already exist, so the existing message list including its Environment message is preserved and no refresh happens at turn start. `ContextRuntimeAIAgent.add_runtime_messages()` then appends only the User2Agent session messages that are not already present in `ai_agent.messages`, using `ContextRuntimeBase._message_in_list()` for semantic deduplication.

### Why this matters

- Preserving Agent2LLM context allows the agent to retain previous ReAct reasoning, tool calls, and observations across human turns.
- Deduplication is required because the User2Agent session contains all historical turns, most of which are already present in `ai_agent.messages` from previous appends.
- The env message is NOT refreshed each turn in persistence mode: it is refreshed only at session start and once after an applied summary rebuilds the context (`ContextRuntimeBase._record_summary_applied()` → `update_message_for_env()`). Ordinary iterations and turn starts keep the existing Environment message so the prompt prefix stays stable.

### Note for maintainers

- When persistence mode is enabled, `ai_agent.messages` grows faster. Users may need to lower `TOPSAILAI_AGENT2LLM_MESSAGES_QUANTITY_THRESHOLD` or `TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD` to avoid context overflow.
- Do not bypass `add_runtime_messages()` or remove the deduplication check in persistence mode; doing so would duplicate the entire User2Agent session on every turn.
- If the deduplication semantics need to change (e.g., identity-only vs semantic), modify `_message_in_list()` or add a layer-specific helper rather than inlining the comparison.


## MEMO: Agent2LLM Runtime Message Injection

**Date:** 2026-07-03
**Files:**
- `/TopsailAI/src/topsailai/ai_base/agent2llm_message_source.py`
- `/TopsailAI/src/topsailai/ai_base/agent_base.py`
- `/TopsailAI/src/topsailai/workspace/agent/runtime_message_sources/file.py`
- `/TopsailAI/src/topsailai/workspace/agent/hooks/pre_run_agent2llm_source.py`

### Conclusion
The agent can inject runtime messages into the Agent2LLM context before each LLM call. The mechanism uses an abstract `Agent2LLMMessageSource` registered in thread-local storage by a pre-run hook and consumed by `AgentRun._run()`.

### Components

1. **Abstract interface** — `ai_base/agent2llm_message_source.py` defines `Agent2LLMMessageSource` with `consume_messages()`. It also provides thread-local helpers and `apply_agent2llm_message_source(agent)`, which appends consumed messages at the tail of `agent.messages` as `user` role `observation` content dicts.
2. **Source implementations** — `workspace/agent/runtime_message_sources/` contains concrete sources. The `file` source reads JSONL from a configured file, parses valid lines, clears the file only after successful parsing, and skips invalid lines with warnings.
3. **Pre-run hook** — `workspace/agent/hooks/pre_run_agent2llm_source.py` creates the configured source and registers it in thread-local storage during `AgentChat.run()`.
4. **Trigger point** — `AgentRun._run()` calls `self._inject_runtime_messages()` at the top of each ReAct loop iteration, immediately before `self.llm_model.chat(...)`.

### Environment Variables

- `TOPSAILAI_AGENT2LLM_INJECT_MESSAGE_ENABLED` — master switch (`0`/`1`). **Default is `1` (enabled).**
- `TOPSAILAI_AGENT2LLM_INJECT_MESSAGE_SOURCE` — source type (`file` by default).
- `TOPSAILAI_AGENT2LLM_INJECT_MESSAGE_FILE` — JSONL file path for the `file` source. When empty, defaults to `{FOLDER_WORKSPACE_TASK}/{session_id}.{pid}.session.agent2llm_inject_messages.jsonl`, where `session_id` falls back to `env_tool.get_session_id()` or `"topsailai"`.

### JSONL Message Format

The `file` source reads one message per line. Each line must be a JSON object with at least a `role` and a `content` field. Two content forms are supported:

1. **Simple format** — plain text content:
   ```json
   {"role": "user", "content": "plain text"}
   ```
   This is wrapped internally as a structured `observation` message before injection.

2. **Structured format** — already formatted as an internal content dict:
   ```json
   {"role": "user", "content": {"step_name": "observation", "raw_text": "..."}}
   ```
   Lines that already contain `step_name` and `raw_text` are passed through unchanged.

3. **Optional `ts` field** — creation timestamp for representation/logging:
   ```json
   {"role": "user", "content": "...", "ts": "2026-07-04T12:34:56.789012+00:00"}
   ```
   The `ts` field is produced automatically when messages are written via `write_message()` / `produce_message()`. It is **stripped before injection** into the Agent2LLM context and never reaches `agent.add_user_message`.

### Key Design Points

- `ai_base` does not import any `workspace/` modules; it only reads the source from thread-local storage.
- The default file path follows the session-scoped pipe/stdout filename convention: `{session_id}.{pid}.session.agent2llm_inject_messages.jsonl` under `FOLDER_WORKSPACE_TASK`, so concurrent processes do not collide.
- The `ts` field is representation-only and is removed by `apply_agent2llm_message_source()` before the message is processed.
- The file source registers an `atexit` handler that deletes the inject file when the process exits, preventing stale JSONL files from accumulating.
### Note for maintainers

When adding a new source type, implement `Agent2LLMMessageSource`, register it in `workspace/agent/runtime_message_sources/__init__.py`, and update `pre_run_agent2llm_source.py` if the source requires additional configuration. Do not change `ai_base/agent_base.py` unless the trigger semantics change.

## MEMO: Strict Prompt Construction Order Requirement

**Date:** 2026-06-27
**Files Changed:**
- `src/topsailai/prompt_hub/prompt_tool.py`
- `src/topsailai/tools/base/common.py`
- `src/topsailai/tools/story_memory_tool.py`

### Conclusion
Prompt construction has a strict ordering requirement: tool names, module names, prompt keys, and memory titles must be sorted into a deterministic, lexicographical order before the final prompt is assembled. The change enforces this by replacing set/dict iteration with `sorted()` and by using `OrderedDict` for tool documentation.

### What Changed

1. **`prompt_hub/prompt_tool.py`**
   - `get_prompt_by_tools()` now sorts `modules` and `prompt_keys` before iterating.
   - `generate_prompt_by_tools()` now sorts `tools_name` before generating the tool prompt.

2. **`tools/base/common.py`**
   - `tools_doc` is now an `OrderedDict` instead of a plain `dict`.
   - Tool names from both `tools_name` and `tools_map` are sorted before being added to `tools_doc`.

3. **`tools/story_memory_tool.py`**
   - Memories are now read in sorted title order and rendered as Markdown sections.

### Why It Matters

- **Determinism:** Without explicit sorting, set/dict iteration order can vary across Python processes or versions. The same tool set could produce prompts in different orders, leading to inconsistent LLM behavior and cache misses.
- **Reproducibility:** A fixed order makes unit tests, prompt snapshots, and debugging predictable.
- **Stability:** `OrderedDict` guarantees that once tool docs are inserted in sorted order, downstream consumers iterate over them in that exact order.
- **Clarity:** Sorting gives the LLM a consistent visual structure (module prompts first, then individual tool prompts), which helps the model reliably locate tool documentation.

### Note for maintainers

When adding new prompt-assembly logic or modifying tool-prompt generation, always ensure iteration over tools, modules, prompt keys, or memory titles is deterministic. Prefer `sorted()` for collections and `OrderedDict` when order must be preserved through multiple processing stages. Do not rely on the implicit ordering of plain `dict` or `set` objects for prompt construction.

## MEMO: Context Environment Information in System Prompt

**Date:** 2026-06-27
**File:** `/TopsailAI/src/topsailai/context/prompt_env.py`

### Conclusion
Context environment information can be added to the system prompt through `/TopsailAI/src/topsailai/context/prompt_env.py`.

### What it does
- `generate_prompt_for_env()` builds an `# Environment` block that includes:
  - `CurrentDate` — current date in ISO 8601 format.
  - `CurrentSystem` — OS information (`uname`, `/etc/issue`).
  - `CurrentProject` — `TOPSAILAI_PROJECT_WORKSPACE` and `TOPSAILAI_PWD`.
  - Optional custom content from `ENV_PROMPT` (file path or raw text).

Session file locations are intentionally **not** part of this block. `self_tool-get_self_info` reads the session metadata file at runtime and reports the absolute path of every related session file, so the prompt cannot go stale when a session name or the file set changes.

### Relevant environment variables
See `docs/Environment_Variables.md` for full details:
- `ENV_PROMPT` — custom environment prompt (file path or raw text).
- `TOPSAILAI_PROJECT_WORKSPACE` / `TOPSAILAI_PROJECT_FOLDER` — project folder injected into the prompt.
- `TOPSAILAI_PWD` — working directory at process startup injected into the prompt.
- `SYSTEM_PROMPT` / `SYSTEM_PROMPT_EXTRA_FILES` — general system-prompt extension mechanisms that may consume or coexist with the environment block.

### Note for maintainers
When modifying how environment context is injected into the system prompt, keep `prompt_env.py` in sync with the variables documented in `docs/Environment_Variables.md`. Any new environment fields added here should also be documented there.

## MEMO: `/ctx.btw` Instruction

**Date:** 2026-07-04
**File:** `/TopsailAI/src/topsailai/workspace/context/instruction.py`

### Conclusion
`/ctx.btw` injects a "by the way" message into the Agent2LLM ephemeral context at runtime.

### Usage
```
/ctx.btw <word> [<word> ...]
```
- Positional arguments are joined with a single space to form the message content.
- The role is always `user`; no `role` argument is accepted.

### Implementation
- Method: `ctx_btw(self, *args)`.
- Appended message format:
  ```python
  {"role": "user", "content": '{"step_name": "observation", "raw_text": "<assembled_content>"}'}
  ```
  The `content` field is a JSON string produced by `json.dumps(observation_content)`, where `observation_content` contains `step_name` and `raw_text` keys. This keeps the injected observation consistent with other serialized message payloads.
- Uses constants `STEP_NAME_OBSERVATION`, `MSG_KEY_STEP_NAME`, `MSG_KEY_RAW_TEXT` from `ai_base/constants.py`.
- Appended via `self.ai_agent.messages += [...]`; direct assignment is avoided.

### Note for maintainers
When adding similar runtime-injection instructions, keep message construction as a plain dict, serialize the content to a JSON string, and append through the context-runtime mutator convention.

## MEMO: SKILL.md Configuration Items

**Date:** 2026-07-03
**File:** `/TopsailAI/src/topsailai/skill_hub/skill_tool.py`

`SKILL.md` uses YAML frontmatter between `---` delimiters. The following fields are recognized by the skill hub:

### Core Fields

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | Skill identifier used in the skill registry prompt. |
| `description` | string | Short summary shown in the skill registry prompt. |

### Special Configuration Items

| Field | Type | Description |
|-------|------|-------------|
| `preload_docs` | list[string] | Documents or directories to load automatically when `overview_skill` is called. Each entry is a relative path inside the skill folder. If it points to a directory, all `.md` files are collected recursively and sorted. |
| `flag_overview` | int/bool | When set to a non-empty truthy value, the skill registry prompt includes the full overview content for this skill (instead of only the description). Also respects `TOPSAILAI_LOAD_OVERVIEW_INTO_PROMPT_SKILLS`. |

### Example

```yaml
---
name: my-skill
description: Demonstrates skill configuration items.
preload_docs:
  - references/
  - docs/guide.md
flag_overview: 1
---
```

### Notes

- `preload_docs` is processed by `_expand_preload_doc_entry()` and loaded in `overview_skill_native()`; overlapping entries are deduplicated by normalized absolute path while preserving first-occurrence order.
- Overview output omits the primary `SKILL.md` YAML frontmatter because its metadata is already represented in the registry, and each Markdown document is enclosed by `<file path="relative/path.md">` and `</file>` using a path relative to the skill folder.
- `flag_overview` is parsed in `parse_skill_folder()` and checked in `SkillInfo.markdown`.
- Any additional frontmatter fields are stored in `skill_info.all` but are not interpreted by the built-in skill hub unless custom code reads them.


## MEMO: Skill Hub Environment Variables

**Date:** 2026-07-03
**Files:** `/TopsailAI/src/topsailai/skill_hub/skill_tool.py`, `/TopsailAI/src/topsailai/skill_hub/skill_repo.py`, `/TopsailAI/src/topsailai/skill_hub/skill_hook.py`

The skill hub is controlled by several environment variables. They are documented in `docs/Environment_Variables.md` and used in the skill hub implementation:

| Variable | Default | Description |
|----------|---------|-------------|
| `TOPSAILAI_PLUGIN_SKILLS` | `""` | Plugin skill directories separated by `;`. Supports searching folders up to `TOPSAILAI_SEARCH_SKILLS_MAX_DEPTH`. |
| `TOPSAILAI_SEARCH_SKILLS_MAX_DEPTH` | `5` | Maximum recursion depth when searching for plugin skills. Also used by `skill_repo.list_skills()` when scanning `FOLDER_SKILL`. |
| `TOPSAILAI_DISABLED_SKILLS` | `""` | Skills to disable. |
| `TOPSAILAI_LOAD_OVERVIEW_INTO_PROMPT_SKILLS` | `""` | Skills whose overview should be loaded into the prompt. Can be a `;`-separated list of skill names or `*` for all. |
| `TOPSAILAI_SKILL_LOAD_PRINT_ENABLED` | `1` | Whether the `Skill loaded:` message is printed to stdout when a skill is parsed. Truthy values print it; `0` suppresses stdout only, while the `INFO` log record is always written. |
| `TOPSAILAI_SESSION_LOCK_ON_SKILLS` | `""` | Lock session before calling these skills. |
| `TOPSAILAI_SESSION_REFRESH_ON_SKILLS` | `""` | Refresh session after calling these skills. |
| `TOPSAILAI_CALL_SKILL_TIMEOUT_MAP` | `"ai-community=86400"` | Skill call timeout map. Format: `skill_folder=timeout` separated by `;`. |
| `TOPSAILAI_HOOK_MODULE_SKILLS` | `""` | Skill hook module directory paths separated by `;`. |

### Notes

- `TOPSAILAI_PLUGIN_SKILLS` is read by `skill_tool.load_skills()` to discover additional skill folders outside the two default home roots `FOLDER_SKILL` (`{TOPSAILAI_HOME}/skill`) and `FOLDER_SKILLS` (`{TOPSAILAI_HOME}/skills`).
- `TOPSAILAI_SEARCH_SKILLS_MAX_DEPTH` controls how many directory levels are scanned when looking for `SKILL.md` / `skill.md` files.
- `TOPSAILAI_LOAD_OVERVIEW_INTO_PROMPT_SKILLS` interacts with the per-skill `flag_overview` frontmatter field: a skill is loaded into the prompt if either its own `flag_overview` is truthy or its name matches this environment variable.
- `TOPSAILAI_CALL_SKILL_TIMEOUT_MAP` lets callers override the default timeout for individual skills when invoking them through `skill_tool.call_skill()`.
- `TOPSAILAI_SESSION_LOCK_ON_SKILLS` and `TOPSAILAI_SESSION_REFRESH_ON_SKILLS` are used by `skill_hook.py` to coordinate session state around skill calls.
- `TOPSAILAI_HOOK_MODULE_SKILLS` registers external hook modules that can intercept skill lifecycle events.

## MEMO: LLM-Related Logging

**Date:** 2026-07-04
**File:** `/TopsailAI/src/topsailai/ai_base/constants.py`

### Conclusion
Logs emitted by LLM-related functionality should be prefixed with the keywords defined in `ai_base/constants.py` so that LLM mistakes and service issues can be quickly identified and filtered. Prefer the `print_*` helpers in `utils/print_tool.py` for these logs because they write to both the project logger and the console consistently.

### Defined Keywords

```python
# LLM mistake keyword
LLM_KEYWORD_MISTAKE = "LLM Mistake"
# LLM service keyword
LLM_KEYWORD_SERVICE = "LLM Service"
```

| Constant | Value | Usage |
|----------|-------|-------|
| `LLM_KEYWORD_MISTAKE` | `"LLM Mistake"` | Prefix logs that record incorrect, malformed, or otherwise problematic LLM outputs (e.g., bad tool-call formats, missing arguments, unexpected final answers). |
| `LLM_KEYWORD_SERVICE` | `"LLM Service"` | Prefix logs that record LLM service-level events (e.g., API errors, retries, timeouts, first-byte latency warnings). |

### Preferred Print Helpers

Use the helpers in `utils/print_tool.py` for LLM-related diagnostics:

| Helper | Level | Behavior |
|--------|-------|----------|
| `print_info(msg)` | info | Logs and prints an info message. |
| `print_warning(msg)` | warning | Logs and prints a warning message. |
| `print_error(msg, exception=False)` | error | Logs and prints an error message; pass `exception=True` to include the current exception traceback. |
| `print_critical(msg)` | critical | Logs and prints a critical message. |

### Example

```python
from topsailai.ai_base.constants import LLM_KEYWORD_MISTAKE, LLM_KEYWORD_SERVICE
from topsailai.utils.print_tool import print_warning, print_error

print_warning(f"{LLM_KEYWORD_SERVICE}: first byte timeout after {timeout}s")
print_error(f"{LLM_KEYWORD_MISTAKE}: tool call missing required arguments")
```

### Note for maintainers
When adding new logging around LLM behavior, prefer these constants over ad-hoc strings and use `utils/print_tool.print_*` over raw `logger.*` calls. Keeping the keyword set small and the output path consistent makes log aggregation, alerting, and interactive debugging easier.

## MEMO: SQL Manager Methods Must Stay Pure

Human requires: “sql的相关逻辑必须保持纯净，只有sql的逻辑”. SQL manager methods must contain only database-related logic: queries, relation lookups, and mutations such as DELETE. Database schema introspection and queries that retrieve stored fields are legitimate SQL-manager logic; interpreting those fields for runtime authority or cleanup policy belongs to the management layer. Running-state detection, task-file/PID probing, cleanup policy, and cleanup orchestration belong to the context/session management layer, not SQL managers. CLIs consume that management layer and must not duplicate its decision rules. Ordinary `del_messages()` retains its original behavior so active-session summarization remains possible. Review storage diffs for this dependency boundary before accepting cleanup changes.

## MEMO: Retention-Excluded Session Categories

**Date:** 2026-11-09
**Files:**
- `/TopsailAI/src/topsailai/context/session_cleanup.py`
- `/TopsailAI/src/topsailai/context/session_manager/__base.py`

Human requires: sessions whose `session_category` is `agent_driver` must not be counted by the automatic session-retention threshold. With 120 stored sessions of which 50 are `agent_driver`, only the remaining 70 count, so nothing is evicted.

`SessionCleanupManager.evict_sessions()` filters excluded categories **before** both the gate computation and the candidate selection, and then applies the age rule:

```python
counted = [row for row in sessions if not _is_retention_excluded(row)]
if len(counted) <= SESSION_RETENTION_LIMIT:
    return
cutoff = datetime.now() - timedelta(days=days)
candidates = [row for row in counted
              if row.session_id != new_id and row.create_time < cutoff]
```

The count gate is not an eviction target. `SESSION_RETENTION_LIMIT` is now a gate at `10000`: a counted population at or below it is never deleted, and crossing it deletes only sessions older than the configured age instead of trimming the population down to `10000`. The age is read from `TOPSAILAI_SESSION_RETENTION_DAYS` (default `367`, see `docs/Environment_Variables.md` and `env_template`); `0` or a negative value disables age-based automatic retention before any listing. The two thresholds are independent inputs: the gate decides *whether* retention runs, the age decides *which* rows qualify.

Filtering only the count would be wrong: excluded rows would stay eligible as eviction victims, while the gate would be consumed by a driver backlog — the opposite of the requirement. The negative control proves this: with the filter disabled, the same 50-driver/70-counted input evicts 20 `agent_driver` sessions.

Scope is this automatic retention only. The age-based `clean_sessions(before_seconds)` path and the `ai_clean_sessions` CLI are explicit operator actions with an explicit time argument and are intentionally unchanged.

All existing protections are preserved unchanged: RUNNING/UNKNOWN owners remain protected, the just-created session is excluded from candidates, candidates are screened in batches grouped by recorded home, and each deletion is freshly revalidated through `delete_session` → `_can_clean`. Sessions already deleted by any past run are physically removed and cannot be restored by raising the defaults.

## MEMO: Session Category Constants

**Date:** 2026-11-09
**Files:**
- `/TopsailAI/src/topsailai/ai_base/constants.py`

The common session categories are defined once in `ai_base/constants.py` and referenced everywhere instead of repeating string literals:

| Constant | Value | Producer |
|---|---|---|
| `SESSION_CATEGORY_AGENT` | `agent` | `workspace/agent_shell.py::get_agent_chat()` default |
| `SESSION_CATEGORY_CHAT` | `chat` | `workspace/llm_shell.py::get_llm_chat()` default |
| `SESSION_CATEGORY_AGENT_DRIVER` | `agent_driver` | `scripts/session_agent_driver/session_agent_driver.py` |

`SESSION_CATEGORY_VALUES` lists all three. `context/session_cleanup.py::RETENTION_EXCLUDED_CATEGORIES` is built from `SESSION_CATEGORY_AGENT_DRIVER`, so the retention exclusion cannot drift from the constant.

`ai_base/constants.py` has no imports, and `context/` already imports it elsewhere, so the dependency direction stays `context`/`workspace` → `ai_base` with no cycle. Categories are free-form validated values (`[a-z0-9_]+`), not an enum: `SESSION_CATEGORY_VALUES` documents the common ones and must not be used to reject other valid categories.


## MEMO: Agent Runtime Data

**Date:** 2026-11-12

`AgentRuntime` owns one process-local `RuntimeDataStore` for extensible operational state. This data is Agent-scoped and separate from `ContextRuntimeData`: it never enters User2Agent or Agent2LLM messages, session persistence, or context summarization.

Runtime state uses lowercase namespaced keys, detached JSON-compatible values, immutable snapshots, and generation leases. A lease ensures that an old operation cannot update or settle a newer owner of the same key. Active entries and settled history are both bounded; history evicts the oldest retained record and never grows without limit. Public visibility is explicit, and human-facing Instructions can read only public detached snapshots.

The first producer is `llm.request.retrying`. One complete LLM request resolves its threshold once, activates when its failed-attempt count reaches the threshold, updates the same state through later failures, and removes the active state on every request exit. Only requests that activated the state produce a bounded settled record. Runtime Data publication is observability-only: missing Agent context or publication failure must not replace the LLM result or exception.

The read-only commands are `/runtime`, `/runtime.get <key>`, and `/runtime.history [key]`. They resolve the current Instruction Agent, never mutate the Store, hide private state as missing, and render only approved bounded diagnostic fields. Direct LLM chat without an Agent runtime does not create a process-global fallback.
