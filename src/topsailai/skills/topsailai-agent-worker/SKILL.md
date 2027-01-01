---
name: topsailai-agent-worker
author: DawsonLin
description: |
  Skill for operating the TopsailAI agent worker: how to launch, drive, monitor,
  and control an AI agent process on this node.

  Trigger this skill whenever the user wants to start or use a TopsailAI agent
  worker, configure a project launch, select an agent mode, manage sessions,
  send control instructions to a running agent, or inspect agent runtime state.

  Typical intents that should route here:
  - "launch an agent in this project" / "start the agent worker"
  - "configure .topsailai/settings.yaml context for a project"
  - "which agent mode should I use" (chats vs plan_tasks vs team)
  - "resume / watch / send a message to a running session"
  - "interrupt or control a running agent"
  - "inspect logs, sessions, or runtime state under ~/.topsailai"
  - "how is this session doing" / "show this session's runtime" (`session info --include-runtime`)
  - "what is this one agent doing" / "query a specific agent by PID" (`runtime info`)
  - "one session runs several agents, how do I tell them apart"
  - "where is the usage data broken down by model" / "per-model token totals"
  - "add, update, or remove a model in the model registry" (`topsailai models`)
  - "is this session still alive" / "is that agent still running" (control-channel probe)
---

# TopsailAI Agent Worker

## What is the agent worker

The TopsailAI agent worker is the process that runs an AI agent. It is launched
from a project directory through `topsailai_launch_agent`, which reads a local
`.topsailai/settings.yaml`, assembles the first-turn context, and starts the
configured agent driver (for example `topsailai_agent_chats` or
`topsailai_agent_plan_tasks`).

The agent runtime stores its generated data under `TOPSAILAI_HOME` (default
`~/.topsailai`): logs under `log/`, sessions and tasks under `workspace/task/`,
per-model usage statistics under `workspace/stats/`, memory under `memory/`,
skills under `skill/`, and global configuration in `settings.yaml` plus
`.env.local` / `.env`. The session database is `memory.db` in that same home
directory.

## Human factual context (`USER.md`)

`{TOPSAILAI_HOME}/USER.md` (default `~/.topsailai/USER.md`) is the
**human-owned factual context file**. It records durable facts, identities,
preferences, and authorizations that the human wants every agent to know, so it
is managed as human factual information rather than as agent-generated state.

- **Human-owned, read-only for the agent.** The human authors and edits this
  file; the agent must not create, rewrite, or delete it. Treat it as a fact
  file, like other `maintainer: human` documents.
- **Injected at startup.** Its non-empty content is appended to the startup
  user observation, combined with `TOPSAILAI_CONTEXT_USER_MESSAGE`. When both
  are present they are joined with a `\n---\n` separator; when only one is
  present that one is used.
- **Automatic USER.md loading is latched once per process.** Automatic USER.md
  loading is latched off after the first completed startup-context processing
  attempt. Startup context remains processed once per PromptBase instance;
  refreshed explicit context and tool OBSERVATION remain available to new
  instances.
- **Blank content is ignored.** The file is read as UTF-8 and stripped; a
  missing file or whitespace-only content contributes nothing. Read failures
  are logged as a warning without leaking the file body.
- **Optional loading.** Automatic loading is enabled by default. Set `TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED` to `0`, `false`, `no`, `off`, or `disabled` to skip USER.md; truthy values (`1`, `true`, `yes`, `on`, `enabled`) enable the first attempt. Empty or invalid values disable only USER.md loading and do not affect `TOPSAILAI_CONTEXT_USER_MESSAGE`.

Because it is automatically loaded at most once per process, keep it concise and
free of secrets; store credentials and other sensitive values in
`topsailai-data` notes instead.

## The `topsailai` CLI is the unified entry point

The `topsailai` CLI is the **unified entry point** for the whole TopsailAI
project. It hosts all the usage documentation and detailed capability
introductions through its `doc` scope and the `topsailai docs list|read`
subcommands. Use it to discover, manage, and monitor agent tasks.

This skill is only a **supplementary explanation**. It does not try to
duplicate or become the authoritative source for detailed capability docs —
those live in the CLI's usage docs. For detailed capability documentation,
refer to the CLI usage docs (`topsailai docs list` / `topsailai docs read`).
## When to use

Use this skill when the user wants to:

- Launch an agent worker in a workspace + context project manner.
- Configure or inspect a project-level `.topsailai/settings.yaml`.
- Choose the right agent mode for a task.
- Watch, resume, message, or control a running session.
- Inspect agent runtime logs, sessions, or state.
- Read one session's runtime record, or one specific agent's record by PID when a
  session runs several agents concurrently.
- Find usage statistics broken down by model.
- Check whether a session is still alive, or prove it can still do work.
- Inspect what an agent would see without opening a session, or compare a
  misbehaving agent against a freshly built one (`topsailai_agent_info`).
- Override or select the agent driver for one launch (`--driver`).

## Launch workflow

1. Confirm the working directory is the project/workspace root that contains
   (or should contain) `.topsailai/settings.yaml`.
2. Optionally preview the resolved launch without executing:

   ```bash
   topsailai_launch_agent --dry-run
   ```

3. Launch the agent:

   ```bash
   topsailai_launch_agent
   # or select a specific context item
   topsailai_launch_agent --item memo
   ```

4. Observe startup (for example in a tmux session) and confirm the agent is
   running before interacting.

### Driver resolution priority

The driver is the program that launches the agent process (for example
`topsailai_agent_chats`). The highest-priority source present wins:

1. A driver chosen in the interactive menu (`--select-driver`, `selection.driver_override`).
2. `--driver` CLI argument.
3. `TOPSAILAI_AGENT_DRIVER` from the selected item or `_` environment section.
4. `ai_agent_driver` field in `settings.yaml`.
5. `TOPSAILAI_AGENT_DRIVER` from the OS environment.

The resolved driver is an arbitrary command string: it is split with
`shlex.split` into executable plus arguments, and only the leading token is
checked with `shutil.which`. When it cannot be resolved the launcher warns and
falls back to `topsailai_agent_chats`, so a launch can proceed while running a
different driver than requested. Read the `Command:` line printed at launch to
confirm which program actually starts.

This is the *agent* driver and is not the session agent driver. The session
agent driver (`scripts/session_agent_driver`, the `sad-...` sessions) is a
separate polling process that drives a target session; see its own document.

## Inspecting agent configuration without a session (`topsailai_agent_info`)

`topsailai_agent_info` builds the agent exactly as a real run does and reports
what it sees. It opens no session: no session record, metadata file or session
stdout is written, no project workspace lock is taken, and it never waits for
input, so it is safe to run repeatedly while troubleshooting a live agent.

| Option | Description |
|---|---|
| `--json` | Print one JSON document instead of text. |
| `--section <name>` | Report only one section: `agent`, `model`, `prompt`, `tools`, `skills`, `hooks`, or `all` (default). |
| `--prompt` | Include the full text of every prompt message. Large. |
| `--verbose` | Also print the output captured while the agent was built. |
| `--agent-type` / `--agent-role` / `--agent-name` | Explicit identity; each defaults to the matching `TOPSAILAI_*` environment variable. |

Sections:

- `agent` — name, type, role, and context thresholds (`token_max`, `token_ratio`, `slim_len`, `uncached_token_max`).
- `model` — model name, provider, API base, whether an API key is configured, failover route count (routes redacted), `max_tokens`, `temperature`, `top_p`, `frequency_penalty`.
- `prompt` — every assembled message with role, character count and token count, plus the system/tool prompt sizes and whether the skill registry sits inside the tool prompt.
- `tools` — resolved tool count and every tool name.
- `skills` — loaded skill count, and each skill's name, folder and description length.
- `hooks` — attached context-history managers and the after-init/pre-chat hook counts.

The header also reports `TOPSAILAI_HOME`, the project workspace, the invocation
directory and the framework work folder.

**It reports the caller's environment.** The project workspace comes from
`TOPSAILAI_PROJECT_WORKSPACE` and is empty when that variable is unset;
`invocation_pwd` is captured before the import, and importing `topsailai`
changes the working directory to `TOPSAILAI_HOME`, so `work_folder` is the
framework directory rather than where the command was run. Set the variables a
real launch would set when the report must match a workspace-bound agent.

```bash
topsailai_agent_info --json
topsailai_agent_info --section prompt
```

## Agent mode selection

| Mode | Use for |
|------|---------|
| `topsailai_agent_chats` | Simple tasks with frequent human-agent interaction; single-agent multi-turn chat. |
| `topsailai_agent_plan_tasks` | Complex tasks where the AI auto-schedules multiple members (subagents) to cooperate. |
| `topsailai_agent_chat` | Single-turn chat (times=1). |
| `topsailai_agent_plan_task` | Single-task planner (times=1). |

When the mode is unclear, let the user choose; do not default to a complex
mode. If a chat-mode task becomes complex, suggest switching modes but note
that the switch itself is not automatically performed.

## Project configuration (`.topsailai/settings.yaml`)

The settings file lives in the current working directory. Example:

```yaml
ai_agent_driver: "topsailai_agent_plan_tasks"
workspace: "."
context:
  _: []
  default: []
  memo: []
environment:
  _:
    TOPSAILAI_INTERACTIVE_MODE: "1"
  default: {}
  memo:
    TOPSAILAI_AGENT_DRIVER: "topsailai_agent_chats"
```

- `_` is the base configuration shared by all items (`_default` is kept for
  backward compatibility).
- Context sources are file paths (strings), `skill://` sources (strings or
  dicts), or command sources (dicts).
- File paths are relative to `workspace` unless they start with `/`.
- `skill://<skill-name>/<relative-path>` loads a document from a skill folder;
  an unknown skill, a missing document, or a `..` path raises an error.

### Skill context sources

A `skill://` source loads a document from a skill folder instead of the
workspace:

```yaml
context:
  _:
    - "skill://topsailai-agent-worker/references/model-usage-statistics.md"
    - type: skill
      path: "topsailai-agent-worker/references/runtime-emergency-env-override.md"
      label: "runtime-override"
```

The skill name is the skill folder basename or the `name` in the skill's
`SKILL.md` front-matter. Supported fields: `type` (must be `skill`), `path`
(with or without the `skill://` prefix), `label`.

### Command context sources

A command source runs a shell command and captures its stdout as context:

```yaml
context:
  _:
    - "README.md"
    - type: command
      command: "git log --oneline -10"
      timeout: 5
      label: "recent-commits"
```

Supported fields: `type` (must be `command`), `command`, `shell` (default
`true`), `timeout` (default `30`), `label`, `on_error` (`include`/`skip`/
`abort`, default `abort`), `cwd` (default `workspace`), `environ`.

### Self environs

The optional top-level `self_environs` section seeds the launcher's own
process environment (for example `TOPSAILAI_HOME`, proxy settings, or
`PYTHONPATH`). These are NOT merged into the launched driver's environment.

```yaml
self_environs:
  TOPSAILAI_HOME: "/custom/home"
  HTTPS_PROXY: "http://proxy.example:3128"
```

## Session management

- List historical sessions with `topsailai_list_sessions`.
- View session details with `topsailai_session_info {session_id}`, or with the
  non-interactive `topsailai session info {session_id}` subcommand.
- Add `--include-runtime` to either form to attach a `runtime` object collected
  from the running session process. It selects JSON output by itself, because
  runtime data has no card representation. This queries the **session** process,
  so its `runtime` never carries a worker's data; to read one agent in a
  multi-agent session use `topsailai runtime info -s SESSION -p PID` instead.
- Read session content with `topsailai_retrieve_messages {session_id}`.
- Resume a session and continue chatting:

  ```bash
  TOPSAILAI_SESSION_ID={session_id} topsailai_agent_chats
  ```

- The interactive watcher `topsailai` scans `{TOPSAILAI_HOME}/workspace/task/`
  for session/task stdout files and lets you watch logs, send messages, launch
  agents, and switch scopes (workspace / runtime / project / session / doc).

## Managing agent tasks with the `topsailai` CLI

`topsailai` is the interactive task watcher and session manager. It scans
`{TOPSAILAI_HOME}/workspace/task/` for session/task stdout files and shows them
as a numbered list, so you can see at a glance which agents are working and
what each session is doing.

```bash
topsailai            # start the interactive watcher
topsailai --tui      # use the two-pane curses UI when watching a log
topsailai --tail-lines 200
```

### Workspace task list (default scope)

On startup the CLI prints the workspace task list. Each row is one discovered
log file and shows `No`, `Session` (or `(temp)` for temporary sessions), `PID`,
`Modified`, and `Created`. From this list you can:

- Type a number and press `Enter` to watch that session's live log (runtime scope).
- `/session <number>` — retrieve the full session context.
- `/send <number> [message]` — send a message to a running session.
- `/resume <number>` — resume an idle session in its project workspace.
- `/agent [<number|folder>]` — launch an agent (no argument runs the YAML-configured command).
- `/refresh` — re-scan the task directory and refresh the list.
- `/clean` — remove expired files from the task directory.
- `cd doc` — enter doc scope to browse usage documentation.
- `scopes` — show introductions and available actions for each scope.
- `q` — quit.

### Scopes

The CLI has five scopes: `[workspace]` (default task list), `[runtime:<id>]`
(live log streaming after selecting a log), `[project]` (recent sessions with
recorded project workspaces and running status), `[session:<id>]` (focused view
of one session), and `[doc]` (Markdown documentation browser).

### Runtime scope (watching a working agent)

While watching a session's live log you can interact with the running agent:

- `/send [message]` — send a message to the running session through its named pipe.
- `/ctx.btw [message]` — inject a by-the-way message into the `agent2llm` context.
- `/meta` — print the session metadata file path.
- `q` or `quit` — leave runtime scope and return to the file list.

### Non-interactive subcommands

```bash
topsailai workspace                    # show the human-readable task list and exit
topsailai workspace --format json       # output task details as JSON
topsailai workspace list --json         # same JSON document via the list subcommand
topsailai workspace list --json --include-runtime  # add each row's runtime record
topsailai docs list                     # list usage docs
topsailai docs read topsailai.md        # read a usage doc
topsailai project list                  # list managed projects
topsailai project add <path>            # add a project
topsailai models list                   # list model registry entries
```

`topsailai workspace --format json` is recommended for scripts and operational
queries. The output includes task/session details such as `session_name`,
`session_id`, `pid`, `status`, `filename`, `created_at`, `project_workspace`,
`is_task`, and `total`.

`--include-runtime` adds a `runtime` object to every row and selects JSON output
by itself. Each row's `runtime` is `{"state", "error_code", "pid", "is_task",
"data"}`, collected from that row's own control channel. Because every agent
process starts its own control server keyed by its own PID, a session running
several agents reports a different `pid`, `is_task` and payload per row. This is
the cheapest way to see which PIDs belong to one session before querying a
single agent with `runtime info`.

## Controlling and observing a running agent

The non-interactive `topsailai runtime` command controls or queries one
specific session without entering the interactive runtime watcher. Use the
`session_id` and `pid` reported by `topsailai workspace --format json` when
available:

```bash
# Send input to a running session
topsailai runtime send -s SESSION_ID -p PID -m 'message'

# Inject a by-the-way message into the agent2llm context
topsailai runtime btw -s SESSION_ID -m 'message'

# Query persisted user2agent session messages
topsailai runtime control get_session_messages \
  -s SESSION_ID -p PID -a '{}' --json

# Invoke an instruction in the running session
topsailai runtime control call_instruction \
  -s SESSION_ID -p PID -a '{"instruction": "agent.models"}' --json
```

The `-i` form accepts the same interactive runtime instructions directly:

```bash
topsailai runtime -s SESSION_ID -p PID -i '/send hello'
topsailai runtime -s SESSION_ID -p PID -i '/ctx.btw remember this'
topsailai runtime -s SESSION_ID -p PID -i '/control get_session_messages {}'
```

Delivery success means that the operation was sent or queued; it does not
necessarily mean that the running agent has already consumed it. Use `--json`
for machine-readable results and `--stdin` for bounded non-interactive input.

### Reading the live agent2llm context

Two different message lists exist, and picking the wrong one answers the wrong
question:

| List | What it holds | Command |
|---|---|---|
| agent2llm | the messages actually sent to the LLM — the live context | `call_instruction` with `agent.messages`, or `get_runtime_messages` |
| user2agent | the persisted conversation history for a session | `get_session_messages`, or the `ctx.history` instruction |

`get_session_messages` and `ctx.history` return the persisted user2agent
history, not the live context. To read what the LLM is currently being sent:

```bash
topsailai runtime -s SESSION_ID -p PID control call_instruction \
  -a '{"instruction":"/agent.messages"}' --json
```

`-s` is the session id and `-p` the PID of the exact agent process to read, so
a session running several agents answers for the one PID named. The leading `/`
is optional (`agent.messages` is the same instruction). The `-i` form accepts
only `/send`, `/ctx.btw`, `/control` and `/control.<action>`, so a bare
`-i '/agent.messages'` is rejected with `usage_error`; reach the instruction
through `control call_instruction` instead.

`response.result` is a **string**: a JSON array of message objects followed by
a `\n\n---\n\nTotalCount: N` trailer. Each message carries `role` (`system`,
`user`, `assistant`, `tool`) and `content`, plus `tool_calls`, `tool_call_id`
or `create_time` where applicable. Message content can itself contain the text
`TotalCount:`, so split on the **last** `\n\n---\n\nTotalCount:` occurrence and
parse the array before it; the trailer count is the authoritative message count.

The sibling control action returns the same list already parsed:

```bash
topsailai runtime control get_runtime_messages -s SESSION_ID -p PID -a '{}' --json
```

Its `response.result` is an object with `count` and `messages`. Both read the
answering process's own `agent.messages`, so both describe the agent2llm
context of that exact PID.

The control transport caps one response at 1 MiB. A large context therefore
fails with `error_code: invalid_response` (exit `6`) even though the agent
answered `status: ok`; the list is not truncated, the frame is refused. Use
`agent.tokens` for the counts (`Agent2LLM: Messages: N`) when the context is
large, or query a smaller session.

Query recent session stdout without entering the watcher or contacting the
agent:

```bash
# Query the latest 20 lines (default)
topsailai runtime logs -s SESSION_ID -p PID

# Query the latest 100 lines
topsailai runtime logs -s SESSION_ID -p PID -n 100

# Return machine-readable results
topsailai runtime logs -s SESSION_ID -p PID -n 100 --json
```

The `logs` action supports running, idle, and exited sessions. Session ID and
PID must both match when supplied together; ambiguous history requires an
explicit PID. It reads only session stdout under
`{TOPSAILAI_HOME}/workspace/task/`, with no fallback to task stdout.

The default is 20 lines, with a maximum of 10,000. Reverse chunked reading has
an 8 MiB scan budget; exceeding it marks the result as partial. JSON results
use status `log_read` and put log data in `response`; `total_lines` is accurate
only when reading reaches the beginning of the file, otherwise it is `null`.
Plain output contains only log content, with partial-result warnings on stderr.
Exit codes are `2` for invalid arguments, `3` for target errors, `4` for
permission or endpoint errors, and `5` for read failures or detected file
changes.

The lower-level `topsailai_send_control` command remains available for
compatibility, but `topsailai runtime control` is the preferred interface:

```bash
topsailai_send_control --session_id my-session --command call_instruction \
  --args '{"instruction":"ctx.history","args":[],"kwargs":{}}'
```

Supported runtime actions include `send`, `btw`, `control`, `logs`, and `info`;
control operations include `call_instruction`, `hard_interrupt`, `soft_interrupt`,
`clear_interrupt`, and runtime message queries.

### Reading one agent's runtime record

`runtime info` publishes the runtime record of one exact process. Both selectors
are mandatory:

```bash
topsailai runtime info -s SESSION_ID -p PID
```

The document is always JSON, so `--json` is accepted and changes nothing. It is
the `workspace list --json --include-runtime` item for that one process, minus
the keys that exist only to render a listing (`no`, `filename`, `hostname`,
`created_at`, `completed`, `driver`, `process_generation`). The item is built by
the list's own builder, so the two commands cannot drift in fields, values,
states or error codes.

Why both selectors are required: one session may run several agents at the same
time, so a session identity alone does not name the process whose runtime should
be reported, and a PID alone does not prove which session the caller meant.
Omitting either one is `usage_error` with exit `2`.

The row is selected by the PID recorded in its filename, not by the session
identity. A session process writes `{session}.{pid}.session.stdout`; a task agent
runs with session tee disabled and writes
`{session}.{pid}[.{task_id}].task.stdout` instead. Both kinds are accepted as
ownership evidence, which is what makes a worker PID reachable. A PID with no
process log is `target_not_found`, and a PID recorded for another session is
`target_mismatch`; both exit `3`. Reporting another session's runtime data would
be worse than failing.

The document carries the session record (`session_id`, `session_name`,
`project_workspace`, `is_task`, `session_qualifier`, `pid`, `status`,
`status_raw`, `category`, `create_time`, `is_running`, `model_name`, `pwd`,
`task`, `topsailai_home`, the token, turn, request, tool, first-byte and
heavy-task counters, `summary_count`), plus `runtime`, `metafile` and
`last_stats`. A task row receives only the session-scoped subset of the lookup
record, because the lookup describes the session rather than the individual
agent; its per-agent counters arrive through `last_stats` instead.

`runtime` is `{"state", "error_code", "pid", "is_task", "data"}`. `state` is `ok`
when usable data is present, and otherwise one of `rejected` (the answering
process does not know the `runtime.static-data` instruction, which in practice
means it started before that instruction existed), `timeout`, `unavailable`, or
`invalid_payload`. `error_code` carries the finer cause, for example
`control_rejected`, `endpoint_missing`, `unsupported_row` or `internal_error`.
`pid` is the PID that was actually probed. `is_task` describes the answering
process, not the row kind.

`last_stats` is the last complete record of the row's own
`{session_id}.{pid}.session.stats.jsonl`. That file is an append-only log of
cumulative snapshots, so only its last complete line describes the current state
and earlier lines are history, not increments. Because the file is per-PID, it is
the one source that describes this exact agent rather than the session it belongs
to. It is `null` when the file is absent, holds no complete record, or its newest
record names another process.

`metafile` is the static `{session_id}.{pid}.session.meta` registration written
at startup, so it is `null` only when no record exists. `last_stats` and
`metafile` are evidence only and grant no signal authority.

Every failure prints one JSON object with `session_id`, `error_code` and
`message`, never a text line, so a machine consumer always receives a parseable
document. Exit `0` is success, `1` is `session_not_found` or `lookup_failed`, `2`
is `usage_error`, and `3` is `target_not_found` or `target_mismatch`.

### One session, several agents

A session may run a manager plus one or more workers. Each agent process starts
its own control server keyed by its own PID, so each row is answered by its own
process and reports its own `pid`, `is_task` and payload. A task row falls back
to its parent session PID only when its own channel is absent, which is why an
exited worker reports the parent's `pid` with `is_task: false`.

Use the right command for the question:

| Question | Command |
|---|---|
| What is this session doing overall? | `topsailai session info SESSION_ID --include-runtime` |
| What is this one agent doing? | `topsailai runtime info -s SESSION_ID -p PID` |
| Which PIDs belong to this session? | `topsailai workspace list --json` |
| What did this agent print? | `topsailai runtime logs -s SESSION_ID -p PID` |
| Is this session alive? | `topsailai runtime control call_instruction -s SESSION_ID -p PID -a '{"instruction":"agent.models"}' --json` — see "Answering \"is this session alive?\"" |
| What is the live context sent to the LLM? | `topsailai runtime -s SESSION_ID -p PID control call_instruction -a '{"instruction":"/agent.messages"}' --json` — see "Reading the live agent2llm context" |
| What is the persisted conversation history? | `topsailai runtime control get_session_messages -s SESSION_ID -p PID -a '{}' --json` |

`session info --include-runtime` always queries the session process, so its own
`runtime` never carries a worker's data. Reaching a worker's runtime requires
`runtime info -s SESSION_ID -p <worker-pid>`. Do not read the per-model or
per-agent counters out of `session info`: it reports conversation totals only.

## Answering "is this session alive?"

Answer this question with one control-channel round trip, before any process,
namespace, container, or log inspection. The control channel is answered by the
agent process itself, so a successful reply proves the agent is running and
serving; nothing else you can read proves that.

```bash
topsailai runtime control call_instruction -s SESSION_ID -p PID \
  -a '{"instruction":"agent.models"}' --json
```

Read `delivery_state` and `response.status`:

- `control_acknowledged` with `response.status: ok` — alive. Report it and stop.
- `timeout`, `unavailable`, `endpoint_missing`, or `control_rejected` — the
  process is gone or predates the instruction. Only now investigate why.

`agent.models` is the cheapest instruction that returns real content, so a
reply also proves the agent can still execute work rather than merely hold a
socket open. `ctx.history` and `get_session_messages` work too but return much
more data.

### What is not liveness evidence

- `status: running` / `is_running: true` in `topsailai workspace list --json`
  and `topsailai session info` come from stored metadata. A session that
  finished its turn and is waiting for input keeps reporting `running`
  indefinitely, so this field cannot distinguish "working" from "idle" from
  "died without cleanup".
- A stale `stdout` or `events` mtime means only that nothing was written. An
  agent waiting at `>>> Your Turn` writes nothing for days and is perfectly
  healthy.
- A live PID proves a process exists, not that it is the agent, not that it
  serves, and not that it can do work.

### When the PID is a sandbox PID

The `pid` in the session record is the PID **inside the agent's own PID
namespace**, which is what the control channel is keyed by. On the host that
number belongs to an unrelated kernel thread, so `ps -p PID` and `/proc/PID`
describe the wrong process and appear to prove the session is dead. Never
conclude anything from a host lookup of a sandbox PID.

If you genuinely need the host process, map it instead of guessing:

```bash
grep '^NSpid' /proc/<host-pid>/status   # NSpid: <host-pid> <sandbox-pid>
```

Find the host PID by matching the session id in the process command line, then
confirm the second `NSpid` value equals the reported `pid`. Do this only when
the question is about host resources; it is never needed to answer liveness.

### Escalation order

Cheapest and most decisive first, and stop as soon as the question is answered:

1. Control-channel round trip (above).
2. `topsailai runtime info -s SESSION_ID -p PID` for the runtime record.
3. `topsailai runtime logs -s SESSION_ID -p PID -n 50` for recent output.
4. Process, namespace, container, or cgroup inspection — only when the first
   three are unavailable, or when the question has become "which host process
   is this and what does it own".

A liveness question answered by step 1 must not reach step 4. Reaching step 4
first is the failure this section exists to prevent: it costs many tool calls,
produces evidence that contradicts the truth, and ends at the same answer step 1
gives in one call.

### Proving it can still do work

Liveness and capability are separate claims. If the user needs proof the agent
can still act, not merely answer, send one probe and confirm a new turn ran:

```bash
topsailai runtime send -s SESSION_ID -p PID -m 'probe'
```

Then confirm the turn actually happened: `turn_total_count` and
`llm_request_count` increase, and `stdout` gains a new `>>> Your Turn` block.
`delivery_state: injection_queued` alone means the message was accepted, not
that the agent consumed it.

A `channel_reason: pipe_not_held` result means the session FIFO is missing or
was replaced, so delivery fell back to the injection file. The agent recreates
its FIFO on the next turn; this is not a fault, but it explains a `send` that
appears to do nothing.

## Environment variables

- Agent environment variables are stored in `TOPSAILAI_HOME/.env.local` and
  `TOPSAILAI_HOME/.env` (default `TOPSAILAI_HOME` is `~/.topsailai`). `.env.local`
  is loaded first and takes precedence. These are also called the topsailai
  agent's global default environment variables.
- `.env` is the reference list of every supported variable and its default
  value. Treat it as read-only documentation.
- `.env.local` holds user-specific overrides and secrets.
- To change agent behavior: find the variable in `.env`, add the override to
  `.env.local`, then restart the agent.
- A restart applies the file only to processes started afterwards. A service that
  adopts an already-running agent instead of starting a new one never passes the
  new environment to it, so the symptom can continue after a clean restart.
- A variable is read by the process that runs the reading code, which may be the
  agent rather than the service that owns the configuration. Confirm the reader
  before choosing the target.
- To change a **running** agent without restarting it, see
  `references/runtime-emergency-env-override.md`. That path is an emergency
  mitigation only; it is not persisted and does not replace a real fix.

## Skill overview preloading (`flag_overview`)

A skill's `SKILL.md` frontmatter can declare a `flag_overview` marker to
preload its full overview content into the skill registry prompt, with the
same effect as the `TOPSAILAI_LOAD_OVERVIEW_INTO_PROMPT_SKILLS` environment
variable. Either mechanism alone is enough to trigger preloading.

```yaml
---
name: my-skill
description: Demonstrates skill configuration items.
preload_docs:
  - references/
  - references/guide.md
flag_overview: 1
---
```

- `flag_overview: 1` / `flag_overview: true` — the skill's full overview
  (SKILL.md body, `preload_docs` documents, and folder listing) is injected
  into the skill registry instead of only the description.
- `flag_overview: 0` / `flag_overview: false` — preloading is disabled; an
  explicit frontmatter value takes precedence over the environment variable.
- When `flag_overview` is absent from the frontmatter, the runtime falls back
  to `TOPSAILAI_LOAD_OVERVIEW_INTO_PROMPT_SKILLS` (a `;`-separated list of
  skill names, or `*` for all skills).

## Model registry

- The model registry is `{TOPSAILAI_HOME}/.models.jsonl` (default
  `~/.topsailai/.models.jsonl`).
- Use the `topsailai models` command to manage it instead of editing the file
  by hand.

## Per-model usage statistics

Usage data broken down by model lives in two stores. Read
`references/model-usage-statistics.md` in this skill for the complete field
reference, naming rules, derived-value formulas and reading caveats.

- **Per-model cumulative totals** — `{TOPSAILAI_HOME}/workspace/stats/`
  (default `~/.topsailai/workspace/stats/`), one document per model named
  `{slug}.{digest}.model.stats.json`. Totals are cumulative across sessions,
  processes and restarts, and the sibling `.lock` file is not a document.
- **Per-attempt records** — `{TOPSAILAI_HOME}/workspace/task/`, one JSON Lines
  file per process named `{session_id}.{pid}.session.stats.jsonl`. Every record
  carries `model_name`, so this store answers "which model did this attempt use"
  and provides bounded recent history. The newest complete record of one process
  is published as `last_stats` by `topsailai runtime info -s SESSION_ID -p PID`
  and by `topsailai workspace list --json --include-runtime`, so a per-agent
  query does not need to parse the file by hand.

The session database `{TOPSAILAI_HOME}/memory.db` (table `session`) has **no
`model_name` column**, so `topsailai_list_sessions` and
`topsailai_session_info` report conversation totals only and cannot answer a
per-model question.

No CLI reader exists for the per-model cumulative documents: no `topsailai`
subcommand lists or aggregates them, and `topsailai models` manages only the
model registry. Read those documents directly and aggregate them yourself.

## Log files

Runtime logs live under `{TOPSAILAI_HOME}/log/` (default
`~/.topsailai/log/`):

- `topsailai.log` — main runtime log.
- `chat.log` — chat interaction log.
- `topsailai.log.{session_id}` / `topsailai.log.{session_id}.simple` —
  per-session logs.
- `*.session.events` — session event logs.
- `topsailai.log.ec` — error/critical-only log for troubleshooting.

## File structure

- **SKILL.md**: this document.
- **scripts/**: none.
- **references/**: `model-usage-statistics.md` — per-model usage statistics
  reference: the two storage locations, file naming rules, every field, derived
  value formulas, retention and reading caveats.
  `runtime-emergency-env-override.md` — operator procedure for changing one
  running process's environment through the control channel: how to decide
  whether to use it, the three pre-flight checks, how to verify inside the
  process, which variables are hot-changeable, the masking and snapshot traps,
  derived-limit chains, rollback, and the handover report.
- **assets/**: none.
