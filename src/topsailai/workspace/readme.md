# Unified Worker Entry

This workspace package is the unified entry point for agent workers.

- `agent_shell.py` : Factory for creating `AgentChat` instances
- `llm_shell.py`   : Direct LLM chat interface (bypasses agent framework)

## Agent-WorkSpace & Agent-WorkFolder

1. `TOPSAILAI_HOME` — The Agent workspace. See `folder_constants.py`. Contains `log`, `lock`, `task`, `story_memory`, etc.
2. `TOPSAILAI_WORK_FOLDER` — The working directory of the Agent process. Contains `.env`, `db`, etc.

---

## Two-Layer Session Model

The system separates conversation into two distinct layers:

| Layer | Direction | Saved | Description |
|-------|-----------|-------|-------------|
| **User2Agent** | User → AI Agent | ✅ Yes | User-facing conversation with the abstract AI agent. Messages persist in session storage via `ctx_manager`. |
| **Agent2LLM** | Agent → LLM | ❌ No | Internal task execution between agent and LLM. Ephemeral — not persisted. Used for ReAct reasoning, tool calls, and single-turn processing. |

### Message Flow

```
User Input
    ↓
[input_tool] ──→ [hook_instruction] intercepts `/` commands
    ↓
[AgentChat.run] ──→ User2Agent: ctx_runtime_data.messages (persisted)
    ↓
[hook_after_init_prompt] loads session messages → ai_agent.messages
    ↓
[ai_agent.run] ──→ Agent2LLM: ai_agent.messages (ephemeral, ReAct loop)
    ↓
[hook_after_new_session] saves final answer → User2Agent session
    ↓
[hook_summarize_messages] compresses context when threshold exceeded
```

---

## Core Modules

### Input & Hook System

#### `input_tool.py`
Interactive input utilities with hook integration.

- **Input Modes**: `input_one_line()`, `input_multi_line()` — single/multi-line user input
- **Hook Interception**: `hook_message()` routes `/` commands through `HookInstruction`; handles `exit`/`quit`
- **Message Source**: `get_message()` reads from CLI args, stdin, files, or interactive prompt
- **History**: readline history persisted to `TOPSAILAI_HOME/.input_history`
- **Hook checkpoint**: `input_message()` calls `hook__workspace__before__input_message()` directly after selecting input mode and before input acquisition, without an application binding or Hook Executor; input retries do not redispatch the checkpoint.
- **Prompt echo**: when pipe input is enabled but stdin is not a TTY, no terminal helper is spawned, so `input_from_pipe()` echoes the prompt with a plain `print()`; the same echo covers `ask_decision` degradation paths. `print_info()` cannot be used because it is gated by `is_print_enabled()`, which is false in exactly this non-interactive case.

#### `hook_instruction.py`
`/` command hook registry and execution.

- **Trigger**: Messages starting with `/` are intercepted as hook commands
- **Hook Management**: `HookInstruction` — register (`add_hook`), delete (`del_hook`), check (`exist_hook`), execute (`call_hook`)
- **Plugin Integration**: Auto-loads hooks from `INSTRUCTIONS` registry on initialization
- **Help System**: Built-in `/help` lists all registered commands

### Agent Shell & Chat Loop

#### `agent_shell.py`
Factory for creating fully configured `AgentChat` instances.

- `get_ai_agent()` — creates `AgentRun` (ReAct agent) with tools, prompts, and configuration
  - Tool-module `PROMPT` content is included in the system prompt. Shared startup context such as Skill and Memory catalogs belongs there so a Manager and the Subagent it starts do not propagate duplicate copies through User2Agent messages.
  - Tool-module `OBSERVATION` remains available for one-time or runtime context that intentionally belongs in a user-role message.
  - Startup user observation combines `TOPSAILAI_CONTEXT_USER_MESSAGE` with non-empty `{TOPSAILAI_HOME}/USER.md` content. PromptBase automatically loads USER.md at most once per process, then sets `TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED=0`; explicit context remains per-instance.
  - Automatic USER.md loading is enabled by default; false, empty, or invalid values disable it, and the process-wide latch does not affect `TOPSAILAI_CONTEXT_USER_MESSAGE`.
- `get_agent_chat()` — assembles complete chat session; new sessions default to category `agent` when `TOPSAILAI_SESSION_CATEGORY` is unset or empty.
  - Initializes `ContextRuntimeData`, `ContextRuntimeAIAgent`, `ContextRuntimeInstructions`
  - Creates `HookInstruction` and loads plugin instructions
  - Sets up session, reads initial message, creates `AgentChat`

#### `agent/agent_shell_base.py`
`AgentChat.run()` — the main conversation loop.

- Receives user input (via `input_tool`)
- Calls `ai_agent.run()` for task execution
- Saves assistant responses to **User2Agent** session
- Handles task mode (`task_tool`), session locking (`lock_tool`), tee output
- Supports `only_save_final` mode (saves only final answer, not intermediate steps)

#### `agent/agent_chat_base.py`
`AgentChatBase` — agent controller with hook system.

- **Hooks**:
  - `hooks_pre_run` — executed before each run
  - `hooks_for_final_answer` — executed after final answer (e.g., save summary to session)
  - `hook_after_init_prompt` — loads **User2Agent** session messages into **Agent2LLM**
  - `hook_after_new_session` — saves agent's last message to **User2Agent** session
  - `hook_summarize_messages` — compresses **Agent2LLM** messages when threshold exceeded; detects heavy tasks
- **Heavy Task Detection**: Triggers alert when continuous summarization exceeds threshold

### Context Runtime (Two-Layer Message Management)

#### `context/ctx_runtime.py` — `ContextRuntimeData`
Manages **User2Agent** layer messages.

- `add_session_message(role, message)` — adds message to session + persists via `ctx_manager`
- `del_session_messages(indexes)` — deletes messages by index
- `summarize_messages_for_processed()` — summarizes User2Agent history into `head_portion + [summary_answer] + [last_user_message]`; persists summary
- `is_need_summarize_for_processed()` — checks if message count exceeds threshold

#### `context/agent2llm.py` — `ContextRuntimeAgent2LLM`
Manages **Agent2LLM** layer messages.

- `del_agent_messages(indexes)` — deletes agent messages by index
- `summarize_messages_for_processing()` — summarizes Agent2LLM context into `head_portion + [summary_answer] + [last_user_message]`; keeps head offset/session messages/last user message as configured
- `is_need_summarize_for_processing()` — checks if agent messages exceed threshold

#### `context/agent.py` — `ContextRuntimeAIAgent`
Bridge between the two layers.

- `add_session_message()` — saves agent's latest message to **User2Agent** session
- `add_runtime_messages()` — copies **User2Agent** session messages into **Agent2LLM**

#### `context/base.py` — `ContextRuntimeBase`
Base class with shared summarization infrastructure.

- `_summarize_messages()` — uses `llm_shell.get_llm_chat()` to generate summaries
- `_get_quantity_threshold()` — randomizes threshold to avoid synchronized summarization
- `_get_summary_prompt()` — loads summary prompts (task vs memory mode)

#### `context/instruction.py` — `ContextRuntimeInstructions`
Human-facing `/ctx.*` and `/session.*` commands.

- `/ctx.clear` — clear session messages
- `/ctx.history` — display message history
- `/ctx.del_msg` — delete message by index
- `/ctx.summarize` — trigger summarization
- `/ctx.story` — save history as story memory
- `/session.rename <session_name>` — rename the current session and refresh its `update_time`; the name is the positional arguments joined with spaces, so multi-word names need no quoting

#### `context/agent_tool.py` — `ContextRuntimeAgentTools`
Agent-callable tools for pruning messages in both layers.

- `tool_delete_messages_for_processed()` — prune **User2Agent** messages
- `tool_delete_messages_for_processing()` — prune **Agent2LLM** messages

### LLM Shell

#### `llm_shell.py`
Direct LLM chat interface, bypassing the agent framework.

- `LLMChat` — manages `PromptBase` + `LLMModel` conversation
- `get_llm_chat()` — factory with session support, reads messages from `ctx_manager`; new sessions default to category `chat` when `TOPSAILAI_SESSION_CATEGORY` is unset or empty.
- Used internally by `_summarize_messages()` for context compression

### Plugin Instructions

#### `plugin_instruction/`
Modular `/` commands registered via `INSTRUCTIONS` dict.

| Module | Commands | Purpose |
|--------|----------|---------|
| `env.py` | `/set`, `/get`, `/print_step_mode` | Environment variable management; `/print_step_mode` lists supported step modes with `*` marking the current one and selects by index or name |
| `agent.py` | `/system_prompt`, `/tool_prompt`, `/tools`, `/set_llm`, `/llm`, `/agent.models [json=1]`, `/agent.tokens [json=1]` | Agent introspection and LLM switching; `/agent.models` lists the model registry or selects one by name or index, and `/agent.tokens` reports real-time message counts and estimated tokens for Agent2LLM and User2Agent plus available model-context capacity; for both, `json=1` returns a stable JSON document instead of text |
| `skill.py` | `/show`, `/load`, `/unload`, `/hooks` | Skill hub management |
| `skill_repo.py` | `/list`, `/install`, `/uninstall` | Skill repository operations |
| `stat.py` | `/tool_call`, `/tool_call_errors`, `/tool_call_reset`, `/tool_call_log` | Tool call statistics |
| `runtime.py` | `/runtime [json=1]`, `/runtime.get <key> [json=1]`, `/runtime.history [key] [json=1]` | Read-only active and bounded settled public Runtime Data for the current Agent; `json=1` returns a stable JSON document instead of text |

Loaded by `plugin_instruction/base/init.py` via `get_function_map()`; supports external plugins via `TOPSAILAI_PLUGIN_INSTRUCTIONS`.

### Supporting Utilities

| Module | Purpose |
|--------|---------|
| `folder_constants.py` | Centralized path constants (`TOPSAILAI_HOME`, workspace, memory, lock, log) |
| `lock_tool.py` | Session file locking (`ctxm_try_session_lock`) and general file locks |
| `print_tool.py` | `TeeOutput` (screen + file), `ContentDots` (stream indicator), message formatting |
| `task/task_tool.py` | Task lifecycle management for one-shot executions |
| `agent/hooks/` | Pre-run and post-final-answer hook discovery and execution |
| `session_stats_service.py`, `session_stats_writer.py`, `session_stats_projection.py` | Process-owned serialized statistics worker, per-session JSONL storage, and detached snapshot projection |
| `model_stats_writer.py` | Per-model cumulative statistics document (`{TOPSAILAI_HOME}/workspace/stats/*.model.stats.json`); field reference in [docs/Model_Stats_Document.md](../docs/Model_Stats_Document.md) |
| `terminal_title.py` | Terminal window title (`OSC 0` on POSIX, `SetConsoleTitleW` on Windows). `refresh_terminal_title(force=True)` rewrites a title that equals the cached one, and `reset_terminal_title_cache()` clears that cache; skip reasons are logged once per process at `info` so a missed update stays diagnosable |

### Thread-Local Agent Object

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

This mechanism is used internally during the **Agent2LLM** execution phase, where the agent framework sets the active agent object before invoking tools.

---

## Module Call Graph

```
agent_shell.get_agent_chat()
    ├── ContextRuntimeData ──→ ctx_manager (session persistence)
    ├── ContextRuntimeAIAgent
    ├── ContextRuntimeInstructions ──→ /ctx.* commands
    ├── HookInstruction ──→ plugin_instruction.INSTRUCTIONS
    ├── get_ai_agent() ──→ AgentRun (ReAct)
    └── AgentChat
            └── .run()
                    ├── input_tool.get_message() ──→ User2Agent input
                    ├── ai_agent.run() ──→ Agent2LLM execution
                    ├── ctx_runtime_data.add_session_message() ──→ persist to User2Agent
                    └── hook_for_final_answer()
```


### Startup Context and Session Naming

The main Agent publishes a per-Agent startup-completion state after its first `new_session()` succeeds. Background session-name generation waits on that state and explicitly disables startup-context loading, so it cannot consume `USER.md` or the process-wide startup-context latch before the real Agent.


### Session Metadata Names

Session metadata lives at `{TOPSAILAI_HOME}/workspace/task/{session_id}.{pid}.session.meta`; the default `TOPSAILAI_HOME` already includes `.topsailai`. New records contain `session_name`, using the stored session name at startup or `""` when unavailable, and `hostname`, captured once from `socket.gethostname()` when the record is created. A hostname resolution failure or empty result stores `""` without blocking metadata creation. Legacy records may omit `hostname` and remain valid; updates do not backfill or re-resolve it.

Database and current-PID metadata name saves are independent best-effort operations. After the database call returns, `context.ctx_manager.update_session_name()` attempts to save the name to the matching current-PID metadata file regardless of whether the database result is `True`, `False`, or `None`. The method preserves the database return value, and asynchronous success/failure logging continues to reflect that result. Metadata write failures are logged without interrupting the Agent flow. Existing input validation and propagation of directly raised database exceptions are unchanged. Missing files are not created by rename; legacy records without the field remain valid and gain it on update. No historical migration or cross-process rename broadcast is performed.

A shared process-local lock serializes complete metadata transactions so late naming retains completion status and `end_ts`, and completion retains the name. Atomic replacement prevents partial JSON publication; it does not provide cross-process cleanup coordination. Background naming remains asynchronous and is not guaranteed to finish before process exit. No new configuration is required.

Terminal session summaries append to `{TOPSAILAI_HOME}/workspace/stats/sessions.stats.jsonl`. Each line is one terminal record containing session identity, sanitized endpoint, project workspace, model, timing fields, settled turns, LLM requests, and total prompt-plus-completion tokens. Existing lines are never rewritten. The live `runtime.static-data` control-channel payload exposes `session.runtime.started_at`, `active_seconds`, `waiting_seconds`, `state`, `turn_count`, `turn_started_at`, and `current_turn_seconds` directly from the process-owned tracker; the last two describe the turn in progress and are `null` / `0.0` while no turn is active.

### Session Metadata Feature Flags

`feature_flags` is a snapshot taken when the record is created, so a later configuration change does not rewrite an existing file and no backfill is performed. It mixes two value kinds, and a reader must not assume every entry is a boolean:

- Boolean switches: `TOPSAILAI_ENABLE_SESSION_TEE_OUT`, `TOPSAILAI_INPUT_PIPE_ENABLED`, `TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS`, `TOPSAILAI_ENABLE_SESSION_LOCK`.
- Raw configured strings: `TOPSAILAI_ENABLED_TOOLS`, `TOPSAILAI_DISABLED_TOOLS`, `TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS`, `TOPSAILAI_PLUGIN_TOOLS`, `TOPSAILAI_PLUGIN_SKILLS`, `TOPSAILAI_PLUGIN_INSTRUCTIONS`.

A selection entry is stored exactly as configured, so an unset variable is recorded as `""` rather than an inferred default; the tool loader owns those defaults and duplicating them here would let the two drift. `TOPSAILAI_CLI_AGENT_CHAT_DISABLED_TOOLS` is recorded because it narrows one agent instance rather than the process-wide registry, so a session whose tools were narrowed would otherwise look identical to one that was never narrowed.

## Direct Summary Hook Points

Summary generation/application in `context/base.py`, `context/ctx_runtime.py` and `context/agent2llm.py` uses the eight named phase-one entries through `hooks.invoke_hook_point()`. Package initialization caches `TOPSAILAI_HOOK_POINTS`; `{}` still discovers bundled observers. Two after-generation candidates remain inactive. A scoped Summary operation validates detached metadata and consumes each checkpoint at most once without adding Hook parameters to business factories.

`HooksApplication` and `SummaryHooksOwner` have been removed. No CLI/session owns a replacement Hook wrapper. Scripts execute directly without Summary payload (empty stdin); Modules receive validated metadata. The shared prepared/trust and application-access libraries remain available for explicit legacy composition, not automatic AgentChat activation. See [Hooks API](../docs/Hooks_API.md#current-direct-entry-architecture) for result, cleanup and platform limitations.
