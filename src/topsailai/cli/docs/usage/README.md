---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
---

# TopsailAI CLI Usage Documentation

This directory contains per-script usage documentation for every CLI entry point whose name starts with `topsailai` in the current workspace (`/TopsailAI/src/topsailai/cli/`).

## How commands are dispatched

Most CLI scripts are invoked through the dispatcher at `../bin/topsailai.cli`. The dispatcher resolves the script name from `basename "$0"` and runs `cli/<name>.py` inside this workspace. Therefore each script has a matching symlink in `../bin/`:

```bash
ls -l ../bin/topsailai*
```

You can run a script either directly from this directory or by its command name (if `../bin/` is on your `PATH`):

```bash
./topsailai.py --help
topsailai --help
```

## Documented scripts

| Script | Purpose |
|--------|---------|
| [topsailai](topsailai.md) | Main interactive CLI: watch sessions, send messages, manage workspace task list. |
| [topsailai_agent_call_instruction](topsailai_agent_call_instruction.md) | Send a one-off instruction to an agent session. |
| [topsailai_agent_chats](topsailai_agent_chats.md) | Multi-turn interactive chat with a single AI agent (preserves Agent2LLM history across turns). |
| [topsailai_agent_info](topsailai_agent_info.md) | Build the agent without a session and print its model, prompt sizes, tools and skills for troubleshooting. |
| [topsailai_agent_plan_task](topsailai_agent_plan_task.md) | Create a single plan/task for an agent session. |
| [topsailai_agent_plan_tasks](topsailai_agent_plan_tasks.md) | Batch-create plans/tasks from a file or command-line list. |
| [topsailai_agent_story](topsailai_agent_story.md) | Manage story memory for an agent session. |
| [topsailai_count_tokens](topsailai_count_tokens.md) | Count tokens in text or files. |
| [topsailai_launch_agent](topsailai_launch_agent.md) | Launch an AI agent driver from `.topsailai/settings.yaml`. |
| [llm_chat](llm_chat.md) | Single-turn chat directly with a language model. |
| [llm_chats](llm_chats.md) | Multi-turn chat directly with a language model. |
| [topsailai_logf](topsailai_logf.md) | Tail/follow session or task log files. |
| [topsailai_project_history](topsailai_project_history.md) | Display recent project/workspace navigation history. |
| [topsailai_session_add_agent2llm_message](topsailai_session_add_agent2llm_message.md) | Inject a by-the-way message into a running agent's LLM context. |
| [topsailai_session_add_message](topsailai_session_add_message.md) | Append a persistent user-to-agent message for the next agent run. |
| [topsailai_session_info](topsailai_session_info.md) | Show detailed information about a session. |
| [topsailai_sessions_info](topsailai_sessions_info.md) | Show detailed information about multiple sessions in one invocation. |
| [topsailai_session_status](topsailai_session_status.md) | Check whether a session is running and report basic status. |
| [topsailai_session](topsailai_session.md) | Non-interactive `topsailai session` subcommand: info, list, status, history, search, input-history, add-msg, clear-opening-context, delete. |
| [topsailai_stream_sessions](topsailai_stream_sessions.md) | Stream session output to stdout or another consumer. |
| [topsailai_simulate_agent_execute](topsailai_simulate_agent_execute.md) | Simulate the agent execution phase for an LLM response without a live LLM. |
| [topsailai_team](topsailai_team.md) | Launch or manage a multi-agent team workflow. |
| [topsailai_test_tool_approval_rules](topsailai_test_tool_approval_rules.md) | Validate `tool_approval.json` rules. |
| [topsailai_token_usage](topsailai_token_usage.md) | Report total token usage grouped by LLM model, with an optional start time. |

## Shared mechanisms

These documents describe a mechanism shared by several scripts rather than a
single entry point.

| Document | Purpose |
|--------|---------|
| [sandbox](sandbox.md) | Local process confinement (pnut): resolution order, template tokens, per-language adaptation, verification, container limitation. |

## Common options

Many scripts share the following options:

| Option | Description |
|--------|-------------|
| `--home <path>` | Override the `TOPSAILAI_HOME` directory. |
| `--session-id <id>` | Target a specific agent/session ID. |
| `--db-conn <string>` | Provide a database connection string. |
| `--json` | Output structured JSON instead of human-readable text. |

## TOPSAILAI_HOME Workspace

The CLI and agent processes share a single workspace root referred to as `TOPSAILAI_HOME`. It is resolved by `cli_topsailai/paths.py` (and mirrored in `../../workspace/folder_constants.py`) with the following priority:

1. `TOPSAILAI_HOME` environment variable (supports `~` expansion and absolute paths).
2. Default: `~/.topsailai`
3. Fallback: `/topsailai`

`TOPSAILAI_HOME` is the working space for agent processes. Data generated by the agent (logs, locks, tasks, memory, skills, history, etc.) is stored under this directory.

### Directory Layout

```text
{TOPSAILAI_HOME}/
├── log/                   # Log files (e.g., chat.log, topsailai.log)
├── lock/                  # File locks and synchronization markers
├── memory/                # Persistent memory / story data
│   └── story/             # Story-specific memory files
├── skill/                 # Skill storage (local skill cache)
├── workspace/
│   └── task/              # Session/task stdout, stderr, pipe, and inject files
├── .topsailai_cli.history.jsonl # CLI command history (from topsailai_cli.py)
├── .input_history.jsonl   # Agent process input history
├── .input_completions.json # TAB completion definitions for interactive input
├── .project_history.jsonl # Project/workspace navigation history
├── .models.jsonl          # User-maintained model configuration registry
├── .model_selection.json  # Workspace and project model selections
├── memory.db              # SQLite memory database
├── topsailai_agent_daemon.db # Agent daemon SQLite database
└── tool_approval.json     # Tool approval rules
```

### Key Files

| File | Purpose | Produced By |
|------|---------|-------------|
| `.topsailai_cli.history.jsonl` | CLI command history (scope, session_id, timestamp, text) | `topsailai_cli.py` |
| `.input_history.jsonl` | Agent input history in JSONL format (`{"ts", "session_id", "text"}`) | Agent processes (e.g., `topsailai_agent_chats`, `topsailai_llm_chats`) |
| `.input_completions.json` | TAB completion items for interactive input | Agent processes |
| `.project_history.jsonl` | Project/workspace navigation history (`{"ts", "session_id", "project_workspace", "pwd"}`) | Agent processes |
| `.models.jsonl` | Model registry with one non-secret configuration object per line | User |
| `.model_selection.json` | Persistent workspace default and project-specific model selections | `topsailai_cli.py` |
| `memory.db` | SQLite memory database | Agent processes |
| `topsailai_agent_daemon.db` | Agent daemon SQLite database | Agent daemon |
| `tool_approval.json` | Tool approval rule set | User / external configuration |

### History Rotation

JSONL history files (`.topsailai_cli.history.jsonl`, `.input_history.jsonl`, `.project_history.jsonl`) are size-bounded and rotated automatically:

- `TOPSAILAI_CLI_HISTORY_MAX_SIZE_MB` / `TOPSAILAI_CLI_HISTORY_MAX_ENTRIES` / `TOPSAILAI_CLI_HISTORY_MAX_BACKUPS` control `.topsailai_cli.history.jsonl` rotation in `topsailai_cli.py`.
- `TOPSAILAI_INPUT_HISTORY_MAX_SIZE` controls `.input_history.jsonl` rotation.
- `TOPSAILAI_PROJECT_HISTORY_MAX_SIZE` controls `.project_history.jsonl` rotation.
- `TOPSAILAI_HISTORY_LOAD_MAX_ENTRIES` limits how many recent records are loaded into memory from `.input_history.jsonl` and `.project_history.jsonl`.

The three `TOPSAILAI_CLI_HISTORY_*` variables above still accept their previous unprefixed names
(`TOPSAILAI_HISTORY_MAX_SIZE_MB`, `TOPSAILAI_HISTORY_MAX_ENTRIES`, `TOPSAILAI_HISTORY_MAX_BACKUPS`) as deprecated
fallbacks. The prefixed name wins when both are set, an empty value counts as configured, and the first use of an old name
prints one `[WARN]` deprecation notice. `TOPSAILAI_INPUT_HISTORY_MAX_SIZE`, `TOPSAILAI_PROJECT_HISTORY_MAX_SIZE`, and
`TOPSAILAI_HISTORY_LOAD_MAX_ENTRIES` keep their unprefixed names because the core code also reads them.

See `../../../docs/Environment_Variables.md` for the full list of environment variables.

## Workspace conventions

- All scripts are implemented as Python files in `/TopsailAI/src/topsailai/cli/`.
- Shared helpers live in the `cli_topsailai/` package.
- Unit tests are organized under `tests/unit/<cli-name>/`.
- Environment variables and configuration details consumed by only one script are documented in that script's usage document (see its "Environment Variables" section), not in `Environment_Variables.md`.
- For the full workspace guide, see `../README.md` in this directory.

## Historical documents

Some scripts had pre-existing design notes in the workspace root. Those files are preserved in place and their content has been merged into the usage docs above:

- `../../topsailai.md` — design notes, rules, caveats and index for the main `topsailai` CLI. It records no usage; `topsailai.md` in this directory is the usage contract.
- `../../topsailai_session_add_agent2llm_message.md` — original design document for Agent2LLM runtime message injection.

The merged usage documents reference these originals where relevant.
