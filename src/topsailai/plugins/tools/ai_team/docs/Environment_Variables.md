---
maintainer: AI
author: DawsonLin
workspace: <plugin-workspace>
ProjectFolder: <plugin-workspace>
ProjectCode: TOPSAILAI_TEAM
programming_language: python
---

# Environment Variables

This document lists environment variables read or produced by the `ai-team-4-topsailai` plugin. Variables inherited from TopsailAI core are identified separately.

## Plugin Configuration

| Variable | Default | Valid values | Description |
|---|---:|---|---|
| `TOPSAILAI_TEAM_PATH` | `""` | Existing team directory path | Directory used to resolve member identifiers that are not direct member-file paths. |
| `TOPSAILAI_TEAM_PROMPT_CONTENT` | `""` | String | Prompt content prepended to each member prompt. |
| `TOPSAILAI_TEAM_ENV_KEYS` | `""` | List of environment-variable names in the format accepted by TopsailAI `EnvReader` | Additional environment variables forwarded by `call_chat`. |
| `TOPSAILAI_TEAM_MANAGER_ONLY_AGENT` | disabled | Boolean value accepted by TopsailAI `EnvReader` | Removes `call_chat` from the exported tool registry when enabled; the single or batch agent tool selected by `TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED` remains available. |
| `TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED` | `0` | Boolean value accepted by TopsailAI `EnvReader`; use `0` or `1` | Exposes `call_agents` and removes `call_agent` from `TOOLS` when enabled; when disabled, exposes `call_agent` and omits `call_agents`. |
| `TOPSAILAI_TEAM_PARALLEL_AGENTS_MAX_CONCURRENCY` | `4` | Positive integer | Maximum workers used by `call_agents`; values above the hard limit `16` are capped at `16`, while invalid or non-positive values make the call return `status: invalid_request`. |
| `TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED` | `0` | Boolean value accepted by TopsailAI `EnvReader`; use `0` or `1` | Exposes `operate_task_pool` when enabled and omits it when disabled. When enabled it is the only launch entry point: `call_agent` and `call_agents` are removed from `TOOLS` regardless of `TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED`. |
| `TOPSAILAI_TEAM_ASYNC_MAX_CONCURRENCY` | `4` | Positive integer | Maximum daemon workers that run member tasks concurrently. Invalid or non-positive values fall back to the default. |
| `TOPSAILAI_TEAM_ASYNC_WAIT_POLL_SECONDS` | `0.2` | Positive number of seconds | Interval between inject-file checks while `action=wait` blocks. Invalid or non-positive values fall back to the default. |
| `TOPSAILAI_TEAM_ASYNC_MAX_RECORDS` | `17` | Positive integer | Maximum retained registry records. Eviction removes the oldest terminal record only, so a queued or running task is never discarded and the count may temporarily exceed the cap. |
| `TOPSAILAI_TEAM_ASYNC_DETAIL_MAX_CHARS` | `8000` | Positive integer | Maximum characters returned per field by `action=detail`. Longer text is truncated head and tail with a marker and reported as `truncated: true`. |

## Inherited TopsailAI Configuration

These are core TopsailAI variables that the plugin reads while preparing member calls. Their authoritative definitions and general behavior belong to TopsailAI core documentation.

The launcher supplies `TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST`, a versioned JSON object containing only the names selected from `settings.yaml` `environment`. Before member launch, the plugin removes every listed variable and the manifest itself from the copied manager environment. This lets the fresh member dynamically load same-named values from its own `.env.local` while unrelated inherited values remain available. A missing manifest preserves legacy launch behavior; a present malformed or unsupported manifest refuses member launch so manager-only values cannot leak silently.

| Variable | Default | Valid values | Plugin use |
|---|---:|---|---|
| `TOPSAILAI_ENABLE_SESSION_LOCK` | Core default | Boolean value accepted by TopsailAI `EnvReader` | If the manager already holds a session lock, member-agent session locking is disabled. |
| `TOPSAILAI_ENABLE_SESSION_TEE_OUT` | Core default | Boolean value accepted by TopsailAI `EnvReader` | Used when deriving member-agent tee-output configuration. The current plugin always disables member tee output. |
| `TOPSAILAI_DISABLED_TOOLS` | `""` | TopsailAI tool-name list | Read by the manager only. It is **not** forwarded to member agents: the member process receives exactly `ai_team`, so a delegated member cannot recursively invoke this plugin while the manager's own exclusions stay the manager's. A member's tool set is configured by its own `.env`, which its launcher sources after the plugin builds the child environment. |
| `DISABLED_TOOLS` | `""` | Legacy tool-name list | Read by the manager only, and cleared for member agents for the same reason as `TOPSAILAI_DISABLED_TOOLS`. |
| `SESSION_ID` | `""` | String | Forwarded by `call_chat` so member chat processes can use the current session. |
| `TOPSAILAI_SESSION_ID` | `""` | String | Forwarded by `call_chat` as the TopsailAI-specific session identifier. |

## Runtime Variables Produced for Member Agents

These variables are set by the plugin for each member-agent subprocess and are not operator configuration for this plugin.

| Variable | Value source | Purpose |
|---|---|---|
| `SYSTEM_PROMPT` | Generated temporary prompt file | Supplies the composed manager and member prompt. |
| `TOPSAILAI_SYSTEM_PROMPT` | Generated temporary prompt file | Supplies the same prompt through the TopsailAI-specific name. |
| `TOPSAILAI_AGENT_NAME` | Resolved member name | Identifies the delegated agent. |
| `TOPSAILAI_ENABLED_TOOLS` | Empty | Clears explicitly enabled tools for the delegated process. The member's own `.env` may set it again, because the launcher sources that file after this environment is built. |
| `ENABLED_TOOLS` | Empty | Clears the legacy enabled-tools value. |
| `TOPSAILAI_DISABLED_TOOLS` | Fixed value `ai_team` | Disables only this plugin for the delegated process, so a member cannot recursively delegate. The manager's own denylist is deliberately not carried over. |
| `DISABLED_TOOLS` | Empty | Clears the legacy denylist so an inherited manager value cannot disable a tool the member enables in its own `.env`. |
| `TOPSAILAI_TASK` | Generated temporary task file | Supplies the delegated task. |
| `TOPSAILAI_TASK_ID` | Temporary task filename | Identifies the delegated task. |
| `TOPSAILAI_SAVE_RESULT_TO_FILE` | Generated result-file path | Tells the delegated agent where to write its final result. |
| `TOPSAILAI_TEAM_MEMBER_NAME` | Resolved member name | Identifies the member for `call_chat`. |
| `TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST` | Manager value, `1` when unset | `1` records the member's task message and final answer in the session record; `0` keeps them out. The member still reports its answer through its result file. |

### A member must use the `TOPSAILAI_` name for its own denylist

TopsailAI core resolves the denylist as `TOPSAILAI_DISABLED_TOOLS or DISABLED_TOOLS`
(`topsailai/tools/base/init.py:26-27`), so the legacy name is read only when the
prefixed one is unset or empty. The plugin always sets the prefixed name to `ai_team`,
which means a member that writes only `DISABLED_TOOLS` in its own `.env` is silently
ignored: the inherited `ai_team` value wins and the member's exclusions never apply.

A member that needs its own exclusions must therefore write the prefixed name, for
example `TOPSAILAI_DISABLED_TOOLS="ai_team;ssh_tool"`. Keep `ai_team` in that value,
or the member regains the ability to invoke this plugin recursively.
