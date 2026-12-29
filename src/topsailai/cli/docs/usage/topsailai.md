---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
references:
  - topsailai_cli.py
  - cli_topsailai/
  - topsailai.yaml
---

# topsailai

Interactive task watcher and session manager for TopsailAI.

## Purpose

`topsailai_cli.py` is the main interactive CLI. It scans `{TOPSAILAI_HOME}/workspace/task/` for session and task stdout/stderr files, displays them as a numbered list, and lets you watch logs, send messages to running sessions, retrieve session context, launch agents, and switch between workspace, project, and session scopes.

## Invocation

```bash
./topsailai_cli.py
./topsailai_cli.py -t
./topsailai_cli.py --tui
./topsailai_cli.py -n 200
./topsailai_cli.py --tail-lines 200
./topsailai_cli.py -m raw
./topsailai_cli.py --agent-mode raw
```

Because the script is registered in `../bin/` as `topsailai`, you can also run it from anywhere in the project as:

```bash
topsailai
```

## Environment File

At startup, `topsailai_cli.py` loads CLI-specific environment variables from `.topsailai_cli.env`. It checks the process startup directory first and then `{TOPSAILAI_HOME}/.topsailai_cli.env`; when `TOPSAILAI_HOME` is unset, the standard `~/.topsailai` default (or `/topsailai` without `HOME`) is used. Existing process environment variables have highest priority, and values loaded from the startup directory take priority over values in the TopsailAI home file. Missing files are ignored.

## CLI Environment Variables

Variables owned by this CLI use the `TOPSAILAI_CLI_` prefix. A variable that the
core code defines keeps its unprefixed name, because the CLI only consumes it.
Renamed variables still accept their previous unprefixed name as a deprecated
fallback: the prefixed name wins when both are set, an empty value counts as
configured and does not fall back, and the first use of an old name prints one
`[WARN] <old> is deprecated; use <new> instead.` notice on stderr.

| Variable | Meaning |
|---|---|
| `TOPSAILAI_CLI_DEBUG_INPUT` | When non-empty, append input-read diagnostics to `{TOPSAILAI_HOME}/.tmp/read_input_debug.log`. Unset or empty disables the log. Accepts the legacy name `TOPSAILAI_DEBUG_INPUT`. |
| `TOPSAILAI_CLI_ENTRY` | Overrides the deployed CLI entry point used by the detached supervisor of a background (`-b`) `workspace agent` or `workspace resume` launch. Set it when the entry point cannot be derived from `argv[0]`, for example when the CLI is started through a wrapper. Unset means the resolved `argv[0]` is used. A foreground launch does not use it. |
| `TOPSAILAI_CLI_NEED_TIPS` | Boolean controlling the startup tips printed by `llm_chat` and `llm_chats`; defaults to enabled and is forced off in debug mode. |

## Global Non-Interactive Mode

`--json` is a global flag. It is accepted before the subcommand, as in
`topsailai --json workspace list`, and it selects non-interactive mode: every
command writes a machine-parseable JSON document on stdout and nothing else. No
table, no prompt, no progress decoration.

The flag is read before the command is dispatched, so it also reaches the
subcommands that are routed before argument parsing (`runtime`, `session`, and
the `workspace` subcommands that forward their arguments). A command that
already declares its own `--json` option keeps working unchanged; the global
flag simply sets the same switch.

A command that has no structured form refuses the request instead of printing a
human-readable table. It writes one JSON failure document and exits with status
`2`:

```json
{
  "ok": false,
  "exit_code": 2,
  "error_code": "json_output_unsupported",
  "message": "topsailai project add does not support --json; declare a --json option"
}
```

The refusal is terminal: the command does not run, and no human-readable line
follows the receipt.

## Options

These options apply only to the default interactive mode (no subcommand). They control the runtime/watch behavior when you start the CLI interactively.

| Option | Description |
|--------|-------------|
| `-h`, `--help` | Show help message and exit. |
| `-v`, `--version` | Show the build version and exit. The value comes from the packaging-generated `version` record beside the package root, so it names the exact build the CLI belongs to. A source checkout has no record and reports `dev`. |
| `-t`, `--tui`, `--runtime-tui` | Use the two-pane curses UI when watching a log. |
| `-n N`, `--tail-lines N` | Number of recent log lines to echo on startup in runtime mode (default: 300). |
| `-m [MODE]`, `--agent-mode [MODE]` | raw \| dtach \| tmux. When omitted, auto-detect: tmux if available, else dtach if available, else raw. |
| `--json` | Global non-interactive mode. Accepted before the subcommand, as in `topsailai --json workspace list`. Every command writes a machine-parseable JSON document on stdout and nothing else. A command with no structured form refuses the request with a JSON failure document and exit status `2`. See [Global Non-Interactive Mode](#global-non-interactive-mode). |

## Build Version

`-v` / `--version` prints one line, `topsailai.py <version>`, and exits `0`. The value is read from a `version` record that the packaging tool generates beside the package root, so the CLI reports the exact build it was shipped in rather than a hand-maintained constant.

The record is a JSON object:

```json
{
  "schema_version": 1,
  "package": "topsailai",
  "version": "20261122085959+c3fbc696",
  "commit": "c3fbc696"
}
```

| Field | Meaning |
|-------|---------|
| `schema_version` | Record format version. An unknown value warns on stderr but the known fields are still read. |
| `package` | Package the record describes, so one format serves several packages. |
| `version` | The build identity, and the same string the deb package declares as its `Version`. It is the build timestamp with the commit appended after `+`, so `dpkg -l` shows both. |
| `commit` | The git commit the build came from. Omitted when the build had no git metadata; a missing key is not an error. |

The record is a build artifact and is absent in a source checkout, where the CLI reports `dev`. A version request never fails: an absent, unreadable, oversized, or malformed record logs one `[WARN]` line on stderr and falls back to `dev`, so stdout stays a single parseable line. The record is read only when `-v` / `--version` is requested, so interactive startup pays nothing.

## Scopes

The CLI has five scopes, derived from the original design notes in `../../topsailai.md`. Run `scopes` from workspace scope to display these introductions and each scope's available actions:

- **`[workspace]`** — the default task-watcher scope. It lists discovered session and task logs and provides actions to watch logs, retrieve context, clean or refresh files, launch agents, and enter other scopes.
- **`[runtime:<id>]`** — the live log-streaming scope entered after selecting a workspace log. It provides `/send`, `/ctx.btw` (alias `/btw`) for the watched PID, `/ctx.btw-all` for all discoverable live PIDs in a named session, `/control`, `/agent.<instruction>` (alias `/model` for `/agent.models`), `/meta`, `/messages` for the watched session's history, help, and commands for leaving the stream. The leading `/` is optional here as well, so `send hello` and `/send hello` are the same command.
- **`[project]`** — a navigation scope listing recent sessions with recorded project workspaces and running status. It provides session selection, context retrieval, refresh, agent launch and resume actions, and return to workspace scope.
- **`[session:<id>]`** — a focused scope for one session. It provides context retrieval and streaming, runtime messaging, agent2llm and persistent context injection, configured session commands, and return to workspace scope.
- **`[doc]`** — a browser for Markdown documentation grouped under `docs/`. It provides numbered document reading, list refresh, help, and return to workspace scope.

### Optional leading slash

In `workspace`, `session`, `project` and `runtime` scope, the leading `/` of a command is optional: `meta 1` and `/meta 1` are the same command, and the same holds for every other command in those scopes, including `r`/`recent`, `p`/`projects`, `models`, `scopes`, `clean`, `help`, `session`, `agent`, `resume`, `retrieve`, `stream`, `send` and the YAML-configured commands. Only the first token is normalized, so the rest of the line — a message body, a JSON payload or a path — is passed through unchanged. The `!<command>` shell escape is never normalized. In `workspace`, `session` and `project` scope `q`/`quit`/`exit` are also accepted with the leading `/`; in `runtime` scope they are accepted only in their bare form, exactly as before.

In `runtime` scope the recognition is a match against the runtime command set, not a blind normalization. Input whose first token names a runtime command (`send`, `ctx.btw`, `ctx.btw-all`, `meta`, `messages`, `help`, `control`, `control.<subcommand>`, `agent.<instruction>`, or a YAML command available in runtime scope such as `git`, `git.status`, `git.diff`) is treated as that command, so `send hello` and `/send hello` are the same command. Two runtime aliases are also recognized: `btw` expands to `ctx.btw` and `model` expands to `agent.models`, each accepted with and without the leading `/`, so `btw hello`, `/btw hello`, `model` and `/model 1` are the same commands as their canonical spellings. An alias is expanded to its canonical command before any handler runs, and only the first token is replaced, so the remainder of the line is passed through unchanged. Input that matches no command, such as `hello world`, keeps the existing behavior and prompts `Send as message? [y/N]`. Input that already starts with `/` is never reinterpreted, so an unknown slash command such as `/unknown` is still reported as an unknown command instead of being silently sent as a message. `q`, `quit`, `exit`, `cd` and `!<command>` keep their existing precedence.

Command aliases follow the same rule, so each alias is accepted with and without the leading `/`:

| Command | Aliases | Scope |
|---|---|---|
| `/session <number\|session_id>` | `messages`, `/messages` | `workspace`, `project` |
| `/refresh` | `list`, `/list`, `l`, `/l` | `workspace`, `project`, `doc` |
| `/refresh all` | `list all`, `/list all`, `l all`, `/l all` | `workspace` |
| `/ctx.btw [message]` | `btw`, `/btw` | `runtime` |
| `/agent.models [args...] [json=1]` | `model`, `/model` | `runtime` |
| `q` / `quit` | `exit`, `/exit` | all scopes |
| `p` | `projects`, `/projects` | `workspace`, `project` |
| `r` (project scope) | `recent`, `/recent` | `project`, workspace managed-project view |

`r` and `/r` remain the pre-existing short form of `/refresh`. The aliases are additional spellings of the same command, not separate commands: they share the same behavior, arguments and errors. In project scope `r [limit]` and `recent [limit]` keep their limit argument, while `list` and `l` accept no limit, exactly like `/refresh`. The restricted managed-project view accepts `r`/`recent`, `p`/`projects`, `q`/`quit`/`exit`, `cd` and `p agent <number>`; the `/session` and `/refresh` aliases (`messages`, `list`, `l`) are rejected there.

`runtime` scope has its own command set, so the `/session` and `/refresh` aliases above do not apply there; its own aliases are `btw` for `/ctx.btw` and `model` for `/agent.models`, and its commands are still accepted with or without the leading `/`, as described above. `messages` is a runtime command in its own right: it prints the watched session's history through the same retrieval path the workspace-scope `messages` alias uses, and it takes no argument because runtime scope already targets a session. `doc` scope shares the same prompt loop as `workspace` and `project` scope, so an alias binds wherever its base command already binds: `list` and `l` refresh the doc list, and `messages` reaches the same binding `/session` already has there, even though `/session` is not part of the documented doc-scope command set.

### TAB completion

TAB completes both spellings of every command, so an alias is reachable without typing it in full. The advertised inventory holds one canonical `/`-prefixed spelling per command; a prefix that does not start with `/` also matches the bare form, so `list` completes to `list` while `/list` completes to `/list`. Candidates never repeat, so repeated TAB presses cycle through each spelling once.

The same candidate set is used by all three input surfaces — the readline prompt, the raw TTY editor and the curses dual-pane UI — so a spelling cannot complete on one surface and fail on another.

Completion is scope-aware and never offers a spelling the parser rejects: `projects` completes in `workspace` and `project` scope, `recent` completes in `project` scope and in the workspace managed-project view, `exit` completes wherever `q`/`quit` are accepted, and the runtime aliases `btw` and `model` complete only in `runtime` scope. `/messages` completes in `runtime` scope as well as in the scopes that accept the `/session` alias, because runtime scope accepts it as a command of its own.

## Session Output Files

The stream watcher discovers session and task stdout/stderr files in the task directory (`{TOPSAILAI_HOME}/workspace/task/`).

- **Session stdout** is produced by a session's main process.
  - Filename format: `{session_id}.{pid}.session.stdout`
  - `{pid}` is the session (parent) process PID.
  - Example: `my-session.1234.session.stdout`

- **Task stdout** is produced by task processes or threads launched by the session.
  - Filename format: `{session_id}.{pid}.{extra}.task.stdout`
  - `{pid}` is the task (child) process PID.
  - `{extra}` is an optional extra identifier (task name, timestamp, etc.) and may itself contain dots, e.g., `abc.123`.
  - Example: `my-session.1235.step-1.task.stdout`

- **Temporary sessions**: when `{session_id}` is `topsailai`, the session id is undefined and is displayed as `(temp)` in the UI.
  - Example: `topsailai.1234.session.stdout` → displayed as `(temp)`.

- **Agent2LLM inject messages**: runtime messages consumed by a running agent before its next LLM call.
  - Filename format: `{session_id}.{pid}.session.agent2llm_inject_messages.jsonl`
  - Written by `topsailai_session_add_agent2llm_message.py` and the `/ctx.btw` command.
- **Named pipes**: used for process-level messaging (`/send`).
  - Filename format: `{session_id}.{pid}.session.pipe`

Legacy filename formats are still accepted for backward compatibility:

- Generic `{name}.{pid}.stdout` / `{name}.{pid}.stderr`

### Sending messages to a running session

When you use `/send` in the stream watcher, the target session PID is resolved in this order:

1. **Task-list PID** — if the selected entry in the discovered file list already records a session PID, use it directly.
2. **Filename PID** — parse the PID from the stdout filename (works for `session.stdout`; for `task.stdout` the filename PID is the task child PID, so it is only used when it already points to a valid session pipe).
3. **`lsof` / `fuser` fallback** — scan the filesystem to find the process currently holding the stdout file and derive the session PID from there.

This prioritizes the authoritative PID recorded by the watcher and only falls back to heuristic methods when necessary.

## Commands Available in All Scopes

| Command | Description |
|---------|-------------|
| `!<command>` | Execute an arbitrary command line and remain in the current scope. Example: `!git status`. |

The command uses the same parsing and execution mechanism as `/git`: `shlex.split`, the shared `run_external_command` helper, and `os.system`. Their working-directory behavior differs: `/git` resolves the active session's project workspace and runs `git -C <project_workspace> ...`, while `!` runs in the CLI process's current working directory and inherits its environment. The command writes its standard output and standard error directly to the terminal. In the curses runtime UI, child-process output is not captured into the output pane; only the helper's `Executing ...` and `Execution completed.` messages are captured there. A non-zero shell status is reported as `Command exited with code N.`; parsing or execution-boundary failures are also reported. Entering `!` without a command prints `Usage: !<command>` and does not execute a command.

## Workspace / Project Commands

Workspace discovery reads exact session metadata for each parent session row and hides every row whose metadata status is `completed` by default, regardless of whether it has a session name. Run `r all` or `/refresh all` in ordinary workspace scope to include those rows; the mode persists across later refreshes until a plain `r` or `/refresh` restores the default. Included completed rows keep their derived process status but render `DONE` in the status cell, and the non-interactive `workspace -a/--all` flag and the `completed` JSON field expose the same evidence. Task rows are never marked `DONE` because completion evidence requires the row PID to equal the session PID. Session-info display caching must not bypass this completion check, so cached names and project workspaces do not cause completed sessions to reappear after refresh. Missing, invalid, mismatched, or non-completed metadata follows the existing fallback behavior. Metadata admission remains absent-only, while successful session-info queries retain their existing updates. Explicit `/meta` and `/driver meta` (or its bare `/driver` form) commands continue to read their own metadata.

| Command | Description |
|---------|-------------|
| `<number>` | Watch the selected log file (workspace) or enter the selected session (project). |
| `/driver <number>` | Read the driver metadata snapshot for the selected session (ordinary workspace only); the same command as `/driver meta <number>` and distinct from `/meta`. |
| `/meta <number>` | Read exact session metadata in the ordinary workspace task list. |
| `/driver start <number>` | Start a driver for an eligible RUN/INPUT session (ordinary workspace only). |
| `/driver status <number>` | Read current driver evidence (ordinary workspace only). |
| `/driver stop <number>` | Gracefully stop one verified driver, not its session (ordinary workspace only). |
| `/driver log <number>` | Read the bounded driver log snapshot. |
| `/driver meta <number>` | Read the driver metadata snapshot; distinct from `/meta`. |
| `/kill <number>` | Send SIGTERM to the row's live session PID after y/N confirmation (ordinary workspace only). A row whose process is no longer alive has no signalable PID, even when its metadata PID is displayed. |
| `/refresh` (alias `/list`, `/l`) | Re-scan the task directory and refresh the list. `r all`, `/refresh all`, `list all` or `l all` also includes rows whose metadata status is `completed`; a plain `r`, `/refresh`, `list` or `l` restores the default hidden view. |
| `/watch` | Refresh the workspace task list every 5 seconds until any input arrives. Each cycle prints one `[WATCH]` hint line stating that the list is being watched. Ordinary workspace task list only; project, session, doc, runtime and managed-project views reject it. |
| `/session <number\|session_id>` (alias `/messages`) | Retrieve full context messages for a session. A row without a session id (a temporary session displayed as `(temp)`) is served through its control channel when one exists; see [Workspace session history](#workspace-session-history). |
| `/agent [<number\|folder>]` | Launch an agent. With no argument, run the YAML-configured agent command. With an argument, change to the selected folder and run `topsailai_launch_agent`. The effective model selection is applied to the child process. |
| `start [-f <folder>]` | Launch an agent in a project folder. Without `-f`, display the managed project list and launch in the row number you enter. With `-f`, launch in that folder directly and skip the list and the prompt. Workspace scope only. |
| `/resume <number>` | Resume the selected running session with the effective model selection. |
| `/models` | List registry entries and select the workspace default or active-project override. |
| `/models current` | Show the effective model and whether it comes from project or workspace selection. |
| `/models clear` | Clear the model selection for the current workspace or project scope. |
| `/env.search <term> [term...]` | Fuzzy-search configurable environment variables case-insensitively. Multiple terms use OR semantics. The command checks `{TOPSAILAI_HOME}/.env.local`, then `{TOPSAILAI_HOME}/.env`, then the TopsailAI project `env_template`. It displays matching `NAME=VALUE` assignments from every source while suppressing names already found in a higher-priority source. Within one source, an uncommented assignment takes precedence over a commented assignment of the same name regardless of line order; equal-status duplicates retain the first assignment. Each group starts with `> Source: PATH`, and groups are separated by a blank line. Displayed names become TAB-completion candidates for subsequent `/env.get`, `/env.set`, and `/env.search` input in the current CLI process. Values can contain secrets and are intentionally shown by this command. |
| `/send <number> [message]` | Project scope only: send a message to the running session associated with the selected entry. Not available in workspace scope. |
| `/clean` | Remove expired files from the task directory. Files whose owning session is alive or unverifiable are skipped; see [Clean safety rules](#clean-safety-rules). |
| `cd doc` | Enter doc scope and list usage documentation files under `docs/usage/`. |
| `scopes` | Display detailed introductions and available actions for each scope. |
| `/help` | Show available commands. |
| `q` | Quit the CLI. |

Workspace scope rejects `/send` and its `send` alias. Select a numbered log to enter runtime scope, then use `/send [message]` for the watched session. Session-scope messaging remains available.

### Watching the task list

`/watch` (or `watch`) refreshes the ordinary workspace task list every 5 seconds
until any input arrives. The interval is a fixed constant, not an option.

Every cycle prints one hint line before the refreshed table:

```text
[WATCH] Watching the workspace task list; refreshing every 5s. Press Enter or type a command to stop.
```

The hint is printed on each cycle rather than once at the start, so a screen that
has stopped changing is distinguishable from a watch that is still running.

The watch loop refreshes quietly: it does not print the `Refreshing list...`
banner or the per-file `Found ...` progress lines, because one progress line per
file every 5 seconds would bury the table it is meant to refresh. The table
content, sorting and columns are identical to a plain `/refresh`.

Any typed input stops the loop and returns to the prompt, which then reads that
input as the next command. Enter alone stops watching without running anything.
The loop also stops when stdin cannot be polled, so an unattended run cannot spin
forever. Ctrl+C keeps its existing meaning and exits the CLI.

`/watch` is a list-level command like `/meta` and `/kill`, so it is accepted only
in the ordinary workspace task list. Project, session, doc, runtime and
managed-project views reject it with an error naming the ordinary workspace task
list. The `all` mode set by `r all` persists across watch cycles, so watching
after `r all` keeps completed rows visible until a plain `r` restores the default.

### Clean safety rules

`/clean` and `/clean <number> [number...]` delete session files, so every
deletion is gated on the owning session being provably gone. The guard answers
"is the owning session alive" before it answers "is this file held open",
because a session running in a sibling container is invisible to the local
process table while its control channel still answers.

The owner is resolved from the `{session_id}.{pid}` prefix of every
session-related suffix, so `.session.stdout`, `.session.stderr`,
`.session.pipe`, `.task.stdout`, `.task.stderr` and
`.session.agent2llm_inject_messages.jsonl` all resolve to the same session. A
file is skipped when any of the following holds:

| Condition | Reported reason |
|---|---|
| The control channel answers a heartbeat | `owning session is still alive` |
| The owner PID is `ALIVE` in the local process table | `owning session is still alive` |
| Liveness cannot be determined | `owning session liveness cannot be verified` |
| A process still holds the file open | `file is still held open by a process` |

An unverifiable owner is never treated as an absent owner, so an unanswerable
probe blocks the deletion instead of authorizing it. Files whose names carry no
session owner, such as `.agent-launch.log` records and generic `*.stdout` files,
have no session lifecycle to protect and are governed by the open-descriptor
check and the active launch lease alone.

Liveness is re-probed immediately before each deletion rather than reused from
the inventory pass, so a session that starts using a file while the confirmation
prompt is open keeps its files. `/clean` without arguments additionally requires
a file to be older than three days, and both forms require an explicit `y`
confirmation that defaults to `N`.

### Non-interactive clean

```text
topsailai workspace clean [-s ID1,ID2] [-p PID1,PID2] [--yes] [--json]
```

`workspace clean` applies the same inventory rule as `/clean` without arguments:
a file must be idle and older than three days, and the same liveness and
launch-lease guards decide eligibility. Both commands read one shared expiry
constant and one shared inventory helper, so the interactive and non-interactive
paths cannot drift.

The command previews by default. Nothing is deleted unless `--yes` is given,
because a non-interactive caller must never trigger an irreversible action
through an implicit default. `-s/--session ID1,ID2` restricts the inventory to
the named comma-separated sessions using the same selector syntax as
`workspace list`; an empty or whitespace-only selector is a usage error with
exit code `2` rather than a silent "select everything", and two different `-s`
values in one invocation are rejected as ambiguous.

`-p/--pid PID1,PID2` narrows the inventory to the named session instances. A
session ID alone selects every instance of that session, so the PID is the only
way to target one run. The value matches the owning session PID, which is the
`{session_id}.{pid}` prefix that groups a session's related files, not the child
PID of a task file that the session produced; selecting a child PID therefore
selects nothing. The syntax and validation match `-s`: comma-separated, whitespace
around each value stripped, duplicates removed, and an empty, non-numeric,
zero or negative value rejected with exit code `2` because no process can own
such a PID and silently ignoring it would widen the inventory instead of
narrowing it. Two different `-p` values in one invocation are rejected as
ambiguous, while repeating the same value is accepted. `-s` and `-p` may be used
independently and combine as an intersection when both are given.

Launch logs carry no session owner and no owner PID, so they are excluded
whenever either selector is active. A selector that matches nothing reports an
empty inventory with `nothing_to_delete` and exit code `0`, not a failure.

Every deletion is revalidated immediately before removal, exactly as in the
interactive path: a file that became an active launch log, whose owner started
answering the control channel, or whose modification time changed after the
inventory pass is skipped instead of deleted. When every candidate is skipped
this way, the command reports `nothing_to_delete` rather than claiming a
deletion that never happened.

With `--json`, stdout contains exactly one receipt and every human diagnostic
line goes to stderr. The receipt uses the shared workspace field set, and
`response` carries `expired_age_seconds`, `selectors`, `candidates`,
`candidate_count`, `deleted`, `deleted_count`, `failed`, and `failed_count`.
`selectors` echoes the effective `session_ids` and `pids` filters, so a caller
can confirm which filter produced the inventory instead of inferring it from the
rows. `deleted` lists the paths actually removed, so a caller never infers the
outcome from a count. `delivery_state` is `preview`, `nothing_to_delete`,
`deleted`, or `partial`.

Exit codes: `0` for a preview, an empty inventory, or a complete deletion; `1`
when the task directory cannot be read or at least one removal failed; `2` for a
usage error.

### Non-interactive reclaim inspection

```text
topsailai workspace reclaim [-s ID1,ID2] [--dry-run] [--verbose] [--json]
```

`workspace reclaim` reports which session owner records the agent will reclaim
at its next startup and why every other session is blocked. It is read-only by
design: it never deletes, renames, or truncates anything, so `--dry-run` is an
explicit alias for the default behaviour rather than a mode switch.

The command exists because `workspace clean` cannot answer this question. That
command discovers `.stdout` and `.stderr` log files only, while the reclaim
paths act on the wider owner-record set that includes metadata, `stats.jsonl`,
`events`, and socket endpoints. A session whose metadata is already gone is
invisible to `workspace clean` even though the agent will still reclaim its
remaining records.

The report reuses the framework's own owner-record pattern and the framework's
activity probe, so it describes the same population and the same authorization
the production paths use. Two production paths are mirrored: a session that
still owns metadata is reclaimed by the metadata retention path together with
its artifacts, and a session that lost its metadata is reclaimed by the orphan
path, which removes only its own expired records. Both paths require a provably
stopped owner, so the liveness gate is evaluated first and is identical.

A socket endpoint is not a regular file and is owned by the channel that created
it, so it is never reported as a reclaimable record. A session whose only
remaining record is a socket endpoint is reported as blocked with that reason
instead of being described as a retention-window decision.

`-s/--session ID1,ID2` restricts the report to the named comma-separated
sessions using the same selector syntax as `workspace list`. The display
spelling `(temp)` selects the records whose on-disk prefix is `topsailai`, so
both spellings reach the same rows. An empty or whitespace-only selector is a
usage error with exit code `2` rather than a silent "select everything", and two
different `-s` values in one invocation are rejected as ambiguous.

`--verbose` adds one line per owner record with its own size, modification time,
age, and expiry verdict, so a blocked session can be explained down to the file
that keeps it alive.

With `--json`, stdout contains exactly one receipt and every human diagnostic
line goes to stderr. `response` carries `retention_days`, `meta_max_count`,
`selectors`, `sessions`, `session_count`, `reclaimable_sessions`,
`reclaimable_session_count`, `blocked_session_count`,
`reclaimable_record_count`, and `reclaimable_bytes`. Each entry in `sessions`
carries `session_id`, `owner_pids`, `record_count`, `socket_count`,
`has_metadata`, `activity_state`, `activity_reason`, `expired_count`,
`expired_bytes`, `decision`, `reason`, and `records`. `decision` is
`reclaimable` or `blocked`, and `reason` states why. `delivery_state` is
`inspected` or `nothing_to_inspect`.

A non-positive `TOPSAILAI_SESSION_META_RETENTION_DAYS` disables both production
paths, so the command reports `nothing_to_inspect` instead of claiming records
that no path would remove.

Exit codes: `0` for a completed inspection or an empty inventory; `1` when the
task directory cannot be read; `2` for a usage error.

### Non-interactive task-record deletion

```text
topsailai workspace delete-task-records [--yes] [--dry-run]
    [--kind {all,task,pidfile}] [--min-age-days DAYS]
    [--allow-content] [--archive-dir PATH] [--verbose] [--json]
```

`workspace delete-task-records` reclaims two record families that no automatic
path removes: `.task` files and `.driver.pid` files in
`{TOPSAILAI_HOME}/workspace/task/`. Both are produced by CLI processes, so the
CLI owns their cleanup. The command previews by default and deletes only with
`--yes`, matching `workspace clean`.

A `.task` file is not a diagnostic artifact. It is a JSON document carrying
`session_messages`, so it can hold real conversation text that the database does
not duplicate. The command therefore keeps any record that holds messages unless
`--allow-content` is given, and it archives such a record before removing it.

A record that no longer parses is not automatically empty. A writer interrupted
mid-write leaves a truncated file that keeps its keys and its text but loses its
closing structure, so the raw bytes are inspected for content markers. A
truncated record that still holds conversation text is refused even when
`--allow-content` is given, because the archive copy would be the only remaining
copy of text the operator cannot read.

`--kind` restricts the inventory to one family. `--min-age-days` overrides the
default 7-day window and rejects negative values as a usage error.
`--archive-dir` overrides the archive location, which defaults to
`{TOPSAILAI_HOME}/workspace/task/task-record-archive`. `--verbose` lists every
kept record with its own reason instead of grouping them by reason.

A `.driver.pid` file names the process that owns a driver. It is reclaimable only
when that process is provably gone. An unreadable pid protects nothing and is
reclaimable, while an unreadable process table fails closed and authorizes no
deletion.

Every removal re-checks the file identity captured during inspection, so a record
that changed in between is skipped rather than deleted. Each removal prints a
`DELETED:` line.

With `--json`, stdout contains exactly one receipt and every human diagnostic
line goes to stderr. `response` carries `task_dir`, `min_age_days`,
`allow_content`, `applied`, `records`, `record_count`, `reclaimable_records`,
`reclaimable_record_count`, and `reclaimable_bytes`. Each entry in `records`
carries `filename`, `kind`, `bytes`, `age_days`, `deletable`, `reason`,
`message_count`, `empty`, and `content_hint`. `delivery_state` is `inspected` or
`applied`.

Exit codes: `0` for a preview, an empty inventory, or a complete deletion; `1`
when the task directory cannot be read or at least one removal failed; `2` for a
usage error.

### Workspace task list columns

When the CLI starts, it prints the workspace task list built by scanning `{TOPSAILAI_HOME}/workspace/task/` for `.stdout` and `.stderr` log files produced by running sessions and their tasks. Each row represents a discovered log file and shows:

| Column | Description |
|---|---|
| `No` | Row number used to select the file |
| `Session Name` | Session name, or `-` when no source resolves one; prefixed with `[drive] ` while that session's driver is `ON` |
| `Session ID` | Session ID, or `(temp)` for temporary sessions |
| `PID` | Process ID for the row; see [Field resolution and metadata fallback](#field-resolution-and-metadata-fallback) |
| `Hostname` | Host recorded in the session metadata, or empty |
| `Status` | `INPUT`, `RUN`, `DONE`, or `-` |
| `LLM` | Current request rate, request-duration p95, and nonzero trailing-five-minute failure counts |
| `Model` | Model name in use, from the live process when its runtime data resolved, otherwise from the session metadata record, or `-` |
| `CTS` | Current turn runtime in seconds, from the live process, or `-` when no turn is active or the runtime data is unavailable |
| `Created` | Creation time |
| `Project Workspace` | Recorded project workspace, or `-` |

### Field resolution and metadata fallback

`Session Name`, `Project Workspace`, `Hostname`, and the displayed `PID` are resolved from a primary source first, then from the row's exact session metadata file `{TOPSAILAI_HOME}/workspace/task/{session_id}.{pid}.session.meta` when the primary source yields nothing. The metadata read is a fallback only: a value the primary source resolves is never replaced, so a renamed session keeps its primary name.

| Field | Primary source | Metadata fallback |
|---|---|---|
| `Session Name` | one batched `topsailai_sessions_info --json <id>...` call for all listed sessions | `session_name` from the exact metadata record |
| `Project Workspace` | the same lookup, then the recorded project-workspace index | `project_workspace` from the exact metadata record, only when it is an absolute path |
| `Hostname` | metadata only | `hostname` from the exact metadata record |
| `PID` | the PID embedded in the filename, kept only while that process is alive | `pid` from the exact metadata record, display only |
| `Model` | the live process's `runtime.data.model.name` when its runtime record resolved to `ok` and reports a real name | `model_name` from the exact metadata record |

The fallback binds to the row's own `(session_id, pid)` pair and re-validates both against the record's stored `session_id` and `pid`. A record for another session or another PID is never substituted, and one session ID may own several metadata files, so no newest-file selection is made. A blank `session_name` or a relative `project_workspace` is treated as absent. Temporary rows are displayed as `(temp)` but stored under the reserved `topsailai` prefix, so their `Hostname` is read through that prefix; their `Session Name`, `Project Workspace`, and `PID` stay unresolved because a temporary session has no real identifier.

The primary lookup is a single batched call: every unresolved session ID in the current refresh is passed to one `topsailai_sessions_info --json` invocation instead of one `topsailai_session_info` call per session. That command bounds both of its costs independently of the number of requested identifiers: it resolves every identifier with one storage query, and it derives all running statuses from one scan of the session stdout directory, whereas the single-session command scans that directory once per session. Because that command exits `1` when any requested identifier is unknown, a non-zero exit code is not treated as a failure by itself; the JSON array on stdout is authoritative, and an identifier absent from it is simply left unresolved and retried on the next refresh rather than cached as a failure. Only an unusable response (timeout, missing command, unparseable or non-array payload) is treated as a transient failure, and a timed-out lookup kills its whole process group so no orphaned child keeps consuming CPU. Diagnostics are written to stderr, so a failed lookup leaves stdout empty rather than carrying an `[ERROR]` line that would make the payload unparseable.

The metadata `PID` is display evidence only and never grants signal authority: `workspace_pid` stays liveness-gated, `/kill` still signals only a live row PID, and the JSON `process_generation` stays `null` for a row whose process is not verified to hold its exact stdout file, so non-interactive `workspace kill` remains impossible for an exited row.

### Where `model_name` comes from

`model_name` on a workspace list JSON item is not produced by the row body, which has no such key. It arrives with the session lookup record that the batched `topsailai_sessions_info --json` call returns, merged in for every key the item does not already own. That record's `model_name` is the session row's database column, which holds the most recently settled model name: a settled attempt writes it, and an empty value never erases a known name. A task row keeps only the session-scoped keys of that lookup record, so `model_name` is absent there instead of reporting the manager's model.

Two other fields carry a model name from separate sources and may disagree with it. `metafile.model_name` is the row's exact `{session_id}.{pid}.session.meta` record, written when the session metadata is created (empty when no model was available at that point) and refreshed when the model is switched. `runtime.data.model.name` is read directly from the live process's `llm_model.model_name` when `--include-runtime` is requested and the row's runtime record resolved to `ok`, and is the literal `unavailable` when that attribute is missing or null; `runtime` is `null` when runtime data was not requested or the collector failed, and a per-row failure reports its own `state` and `data` rather than a model name.

The prompt `[workspace]>` indicates workspace scope (the task list). Choosing a session switches to `[session:<session_id>]>` scope.

For non-interactive task-list output, `topsailai workspace list` defaults to the human-readable table. Scope-level `-f json` / `--format json` selects JSON, and `topsailai workspace list --json` explicitly selects JSON, overriding the scope format. Every listed process is queried once through its own control channel for live Agent statistics. The JSON item publishes four sibling fields—`token_stat`, `tool_stat`, `llm_request_stat`, and `turn_stat`—including task/member rows; unavailable endpoints carry an explicit unavailable state instead of borrowing the parent Agent's values. There is no `agent_stats` wrapper and no second copy of `llm_request_stat`. The table consumes that same complete bundle and renders the `LLM` column as `<requests_per_minute>/m <request_duration_p95_whole_seconds>s`. P95 is rounded to whole seconds with no decimal places. When any trailing-five-minute count is nonzero, it appends `ERR/5m:<request failures>,<tool failures>,<content mistakes>` and always shows all three positions; when all three are zero, the suffix is absent. In a color terminal the entire suffix is red while RPM, p95, padding, and separators keep the row color. `--no-color`, `NO_COLOR`, and redirected output preserve the complete text without ANSI escapes. When no completed request has produced a p95 yet, only the second value is `-`, while an unavailable snapshot renders the whole cell as `-`. Collection is concurrent, bounded to 20 requests, and uses a two-second per-process transport budget. Below the table, one dim summary line aggregates the LLM column over the running rows only: a row that is not running (input-waiting, idle) issues no model requests, so it contributes neither rate nor p95. The request rates are summed. The p95 values feed an arithmetic mean, reported with the maximum and minimum of the individual rows so the spread stays visible; a p95 is a per-process quantile, so this mean is not a quantile of the merged samples, which is why it carries the `avg` label. It reads `LLM(rpm=<sum>,p95avg=<seconds>s,p95max=<seconds>s,p95min=<seconds>s)`; durations print as whole seconds while the measured value keeps its precision in the data. A component no running row measured is omitted from the line, and a table where no running row measured either component prints no summary line at all.

`topsailai workspace list -s ID1,ID2` (long form `--session`) restricts the output to the named sessions. The value is one comma-separated list; whitespace around each ID is stripped, empty segments are dropped, and duplicates are removed while preserving first-seen order. A session's task rows carry the same session ID and are therefore listed with it. The on-disk temporary identity `topsailai` and the display label `(temp)` select the same rows. Filtering happens before any session-metadata read or session-info lookup, so unselected rows cost no extra I/O. `-a/--all` still applies inside the selected subset, and the JSON document keeps its shape with `items` and `total` describing the filtered subset. An empty or whitespace-only selector is a usage error with exit code `2` rather than a silent "select everything", and a selector that matches no session prints a warning naming the requested IDs. Without `-s`, behavior is unchanged.

`topsailai workspace list --local` restricts the output to rows produced on the machine running the CLI. A row is kept when its resolved `Hostname` equals `socket.gethostname()` or is empty. An empty value means the origin host is unknown — the row's metadata record is absent or carries no usable hostname — so such a row is kept rather than hidden, because a local session must never disappear merely because its metadata is missing. The comparison is exact and case-sensitive, since a hostname is an operating-system identifier rather than a display label. The filter runs after hostname resolution, so it reads exactly the value the table and the JSON `hostname` field report, and it never re-reads metadata. `items` and `total` describe the retained subset. `--local` composes with `-a/--all` and `-s/--session` instead of overriding them. When every discovered row came from another host, the table prints a warning naming the local hostname instead of claiming the task directory is empty. This option is useful when one task directory is shared between hosts or containers, where the unfiltered list would otherwise mix sessions from every machine. Without `--local`, behavior is unchanged.

`topsailai workspace list --include-runtime` adds a `runtime` object to every JSON item, collected from each listed session process through its own control channel. The flag is a request for the data rather than a modifier of an already-chosen format, so it selects the JSON document by itself: `topsailai workspace list --include-runtime` prints JSON even without `--json`, and the table is never printed. This is deliberate, because runtime data has no table representation and silently dropping the request would be worse than changing the format.

Collection asks each row's owner process for `runtime.static-data json=1`, so the CLI never reads another process's memory or log files. That instruction reads plain attributes, collection lengths, and a lock-protected snapshot of the process-owned session runtime tracker; it performs no token counting or other expensive derived computation. The payload reports the session identity, live `session.runtime.started_at`, `active_seconds`, `waiting_seconds`, `state`, `turn_count`, `turn_started_at`, and `current_turn_seconds`, the model name and maximum tokens, the Agent2LLM and User2Agent message counts, the number of available tools, and the total tool-call count. `turn_started_at` and `current_turn_seconds` describe the turn in progress and are `null` and `0.0` while no turn is active. Because each request is dominated by waiting on another process rather than by computation, requests run concurrently in a thread pool of at most 20 workers. Collection runs after every filter, so a row excluded by `-a/--all`, `-s/--session`, or `--local` is never queried.

Each row's `runtime` is `{"state", "error_code", "pid", "is_task", "data"}`. `state` is `ok` when usable data is present, and otherwise one of `rejected` (the answering process reported an error, which in practice means it does not know the `runtime.static-data` instruction because it started before that instruction existed), `timeout` (the process did not answer within the transport budget), `unavailable` (no socket, a stale socket, a refused connection, or an instruction that reported its own failure), `invalid_payload` (the answer could not be decoded), or `unsupported_row` (the row has no resolvable owner PID or no safe session identity). `error_code` preserves the original transport code for diagnosis and is `null` for `ok`. `pid` is the PID that was actually probed. Every agent process starts its own control server keyed by its own PID, so a row is answered by its own process whenever that process owns a channel; a task row falls back to its parent session PID only when its own channel is absent, and a row with no channel at all reports its own PID so the failure names the process the row describes. `is_task` describes the answering process rather than the row kind: it is `true` only when a task agent answered for itself, and `false` whenever a session process answered, including a task row answered by its parent and a subagent that shares its parent's process. `data` is the decoded instruction payload for `ok`, the raw payload for a self-reported failure, and `null` otherwise. A session running several agents therefore reports a different `pid`, `is_task` and payload per row, because each row is answered by its own process.

A per-row failure never aborts the document and never changes the exit code, so one wedged agent cannot make the whole list unusable. Collection is best effort as a whole: if the collector itself fails, every item's `runtime` stays `null` and the document is still printed, because runtime data is an optional enrichment rather than the reason the command was run. Without `--include-runtime` the `runtime` key is still present on every item and is `null`, so the item schema never changes shape between invocations and a consumer can tell "not requested" from "requested but unavailable".

`topsailai workspace list --include-session-status` adds a `session_status` object to every JSON item, reporting whether a task currently holds the session lock. It answers a different question than the item's `status` field, and the two are independent: `status` reports what the agent process is doing (`input`, `running`, `idle`), while `session_status` reports the lock (`processing` when a task holds the session, `idle` when the session is free). A session can be `idle` while its process still exists, and `processing` while no process is visible, so neither value can be derived from the other. Like `--include-runtime`, the flag is a request for the data rather than a modifier of an already-chosen format, so it selects the JSON document by itself and the table is never printed, because lock state has no table column.

Collection runs the existing `topsailai_session_status` command as a child process instead of probing the lock itself, so "locked" cannot come to mean two different things in two places. The child runs through the shared lookup runner, which starts it as a process-group leader and kills the whole group on timeout, so a slow answer cannot leave an orphaned `uv run` grandchild behind. Several rows of one session share one lock, so each distinct on-disk session identity is queried once per invocation and the answer is reused for every row of that session; the cost therefore grows with the number of sessions, not with the number of rows. Collection runs after every filter, so a row excluded by `-a/--all`, `-s/--session`, or `--local` is never queried.

Each row's `session_status` is `{"status", "error_code", "message"}`. `status` is `idle` or `processing` on success, and `null` on failure. `error_code` is `null` on success, and otherwise one of `command_missing` (the child command is not installed), `timeout` (the child did not answer within the transport budget), `status_unavailable` (the child exited non-zero, with its own diagnostic in `message`), `invalid_payload` (the answer could not be decoded or carried a status outside the two documented values), `unsupported_row` (the row has no usable session identity), or `internal_error` (an unexpected failure while querying). The child's own `error_code` is forwarded when it reports one, so a failure keeps the vocabulary of the command that detected it.

A per-row failure never aborts the document and never changes the exit code. Collection is best effort as a whole: if the collector itself fails, every item's `session_status` stays `null` and the document is still printed, because lock state is an optional enrichment rather than the reason the command was run. Without `--include-session-status` the `session_status` key is still present on every item and is `null`, so the item schema never changes shape between invocations and a consumer can tell "not requested" from "requested but unavailable". The flag composes with `--include-runtime`, so one invocation can report both the process state and the lock state for every row.


The legacy `--list-docs` and `--read-doc` options are deprecated and print a warning; use `topsailai docs list` and `topsailai docs read <name>` instead.

### Doc scope commands

When the CLI is showing the documentation list (`[doc]>`), the following commands are available:

| Command | Description |
|---|---|
| `<number>` | Read the selected usage documentation file. |
| `/refresh` (alias `/list`, `/l`) | Re-scan the `docs/usage/` directory and refresh the list. |
| `/help` | Show available commands. |
| `q`, `quit`, or `cd` | Return to workspace scope. |

### Project scope commands

When the CLI is showing the project scope (`[project]>`), the following commands are available:

| Command | Description |
|---|---|
| `<number>` | Watch the selected session log file. |
| `/session <number>` (alias `/messages`) | Retrieve the full session context for the selected entry. |
| `/refresh` (alias `/list`, `/l`) | Reload the project session list. |
| `/agent <number\|folder>` | Launch an agent in the selected project workspace. |
| `/resume <number> [-d DRIVER]` | Resume the selected idle session; chats is the default driver. |
| `r [limit]` or `recent [limit]` | Refresh the recent project session list. If `[limit]` is provided, update the maximum number of records shown (default 30). |
| `p` or `projects` | Switch to the managed project list. |
| `p add [path] [name]` | Add a project to the managed project list. |
| `p del <number>` | Delete the managed project at the displayed row number. |
| `/help` | Show available commands. |
| `q`, `quit`, or `cd` | Return to workspace scope. |

### Managed project list

The managed project list is stored independently from session history in `{TOPSAILAI_HOME}/.projects.jsonl`. Each line is a JSON object:

```json
{"name": "my-project", "path": "/work/my-project", "created_at": "2026-07-25T08:09:58", "updated_at": "2026-07-25T08:09:58"}
```

- `r` / `recent` displays the recent session/project list, which is the default view when entering project scope.
- `p` / `projects` displays the managed list sorted oldest-first by creation time.
- `p add` resolves the path to an absolute path and rejects non-existent directories or duplicate paths.
- `p del <number>` asks for `y/N` confirmation and only removes the registry entry; it does not delete the project folder on disk.
- When the managed project list is active, `agent <number>` launches an agent in the selected project's folder.

### start

`start` launches an agent in a project folder. It is available in workspace scope only; project, session and doc scope reject it with `/start is only available in workspace scope.`, and the restricted managed-project view keeps its documented command set and rejects it too. The leading `/` is optional, so `start` and `/start` are the same command.

Two forms are accepted:

| Form | Behavior |
|------|----------|
| `start` | Display the managed project list, then ask for a row number. The list is exactly the one `p` displays, and the number selects from that list. |
| `start -f <folder>` | Launch in `<folder>` directly. The list is not displayed and no prompt is issued. |

Accepted folder spellings are `-f <folder>`, `--folder <folder>`, `-f=<folder>` and `--folder=<folder>`. The folder is the whole remainder of the line, so a path containing spaces needs no quoting. The path is expanded, made absolute, and must be an existing directory; otherwise `[ERROR] Folder is not a directory: <path>` is printed and nothing is launched.

When the list is shown, the prompt is `Project number (q to cancel): `. Entering `q` or `quit` cancels, and an answer that is not a number in `1..N` prints `[ERROR] Invalid project number. Please enter 1-N.` and launches nothing. An empty managed list prints the existing warning and does not prompt.

The launched agent uses the same launch boundary as `/agent` and `p agent <number>`, so the effective model selection and the `--agent-mode` value apply to the child process.

### Interactive message commands

When watching a session, you can inject messages through three different paths. They differ in target layer, delivery mechanism, and when they take effect.

| Command | Target layer | Mechanism | When it takes effect |
|---|---|---|---|
| `/send` | Running agent process | Writes to the session's named pipe | Immediately; the running process receives it right now |
| `/ctx.btw` | `agent2llm` context | Calls `topsailai_session_add_agent2llm_message` to append to `*.session.agent2llm_inject_messages.jsonl` | Immediately; the running agent reads the JSONL before its next LLM call |
| `/ctx.add_msg` | `user2agent` context | Calls `topsailai_session_add_message` to append to the session message store | Only after the agent restarts; not visible to a running agent |

Use `/send` for urgent process-level messages, `/ctx.btw` for extra instructions you want the current agent to pick up on the fly, and `/ctx.add_msg` for context that should persist until the next agent run.

### Runtime scope dual-pane UI

When you choose to watch a session, the CLI enters **runtime scope** and streams the selected log file. If the terminal supports it, a two-pane curses UI is used:

```text
┌─────────────────────────────────────────────┐
│  Log pane                                   │
│  - streams the session/task stdout          │
│  - scrolls automatically to the latest line │
├─────────────────────────────────────────────┤
│  [runtime:<session_id>]> /send hello        │
│  Input pane (fixed at the bottom)           │
└─────────────────────────────────────────────┘
```

The top pane shows the streaming log. The bottom pane is a fixed input bar where you can type commands without the log output pushing your input off-screen.

#### Multi-line input

When `/send`, `/ctx.btw`, or `/ctx.btw-all` is used without a message argument, the input pane temporarily expands to about one third of the terminal height so you can type or paste multiple lines. Finish with `Ctrl+D` (EOF). Cancel with `Esc`.

#### Resizing the terminal

The UI handles terminal resizes automatically. If the terminal becomes too small to render both panes, drawing is skipped until the window is large enough again.

#### Fallback mode

If `curses` is unavailable or stdout is not a TTY (for example in a pipe or CI environment), the CLI automatically falls back to the legacy single-pane mode. In that mode the log and input share the same screen area and you press `q` then `Enter` to quit. When the fallback has a TTY, its raw single-line editor measures ANSI-colored prompts and double-width Unicode characters by visible terminal columns, so cursor movement, deletion, and wrapping remain aligned for CJK input.

#### Windows support

The dual-pane UI relies on the Python `curses` module. On Windows install the `windows-curses` package to enable it:

```bash
pip install windows-curses
```

Without `windows-curses` the CLI still works, but it uses the legacy single-pane fallback.

## Model Registry and Selection

Model definitions are read from `{TOPSAILAI_HOME}/.models.jsonl`, with one JSON object per line. Each entry requires `id`, `name`, `provider`, `protocol`, and `model`; the initial implementation supports `openai-compatible`. Optional connection fields include `base_url`, `api_key_env`, `organization_env`, and `project_env`.

Credential fields name existing source environment variables. The registry must not contain raw API keys, tokens, passwords, or secrets. Additional non-secret variables may be supplied through `environment`, while protected TopsailAI runtime variables cannot be overridden.

Selections persist in `{TOPSAILAI_HOME}/.model_selection.json`. A project override takes precedence over the workspace default, which takes precedence over the inherited process environment. Invalid, missing, disabled, or unsupported selected entries stop the launch with an error instead of silently falling back.

The selected configuration is resolved immediately before `/agent` or `/resume`. It sets `OPENAI_MODEL`; when configured, it also sets identical `OPENAI_BASE_URL` and `OPENAI_API_BASE` values and maps referenced credentials to `OPENAI_API_KEY`, `OPENAI_ORG_ID`, and `OPENAI_PROJECT_ID`. These values apply only to the launched child process and do not alter the parent shell.

## Runtime Commands

Every command in this table is accepted with or without the leading `/`, so `send hello` and `/send hello` are the same command. Input that matches no command keeps the send-as-message prompt.

| Command | Description |
|---------|-------------|
| `/send [message]` | Send a message to the running session through its named pipe. If no message is given, the input pane expands for multi-line input. |
| `/ctx.btw [message]` (alias `/btw`) | Inject a by-the-way message into the `agent2llm` context of the watched session. If no message is given, the input pane expands for multi-line input. The alias `btw` is the same command and shares its arguments and errors. |
| `/ctx.btw-all [message]` | Queue the message for all discoverable live PIDs in the current named session. The command takes one evidence snapshot after message acquisition, matches the exact session, deduplicates PIDs with session evidence preferred, and revalidates each original evidence path before one append attempt. The temporary ids `topsailai` and `(temp)` are rejected. Results are reported incrementally with queued, skipped, failed, and uncertain categories; no retry or rollback occurs, and queue success does not prove receiver consumption. New processes after the snapshot are excluded; missing evidence, liveness uncertainty, PID reuse, and receiver consumption remain limitations. |
| `/control <command> [args_json]` or `/control.<subcommand>` | Send a control request through `topsailai_send_control`. Runtime scope passes `--pid` for the PID identified from the watched log entry or filename and reports an error if no PID can be resolved. |
| `/control.heartbeat` | Check the watched process control channel with an empty payload. Returns `alive`, `pid`, `hostname` and nullable `session_id`; does not prove Agent or LLM progress. Also available in session scope. |
| `/agent.<instruction> [args...]` (alias `/model` for `/agent.models`) | Runtime shortcut that forwards a registered agent instruction through the control channel as `call_instruction` with instruction `agent.<name>`. Positional args are split on whitespace; kwargs are not supported. Requires a resolvable watched session PID, matching `/control`. The alias `model` expands to `/agent.models` and shares its arguments and errors. `/agent.models` accepts `json=1` and then prints one stable JSON document instead of text, for both the listing and the selection result; `json=0` and an absent flag keep the text output. Because positional args are whitespace-split, `json=1` may stand as its own token (`/agent.models 2 json=1`) or be joined to the preceding argument with `;` (`/agent.models 2;json=1`); both forms are equivalent on this transport. |
| `/meta` | Print `{task_dir}/{session_id}.{pid}.session.meta` for the watched process. The PID is the one embedded in the watched log filename, so a task log prints the task agent's own metadata rather than its manager's; the parent session PID is used only when the watched file carries no PID of its own. |
| `/messages` (alias `messages`) | Print the watched process's history, with the same retrieval path and output as the workspace-scope `messages` command. No argument is accepted, because runtime scope already targets the watched session; an argument is a usage error. A real session id is read from the message store, while a temporary session (`(temp)` / `topsailai`) is read through its control socket by invoking `ctx.history`. The control socket is the watched file's own PID, so a task log reads the task agent's history rather than its manager's. |
| `/help` | Show the list of available streaming commands. |
| `q` or `quit` | Leave runtime scope and return to the file list. |

## Non-interactive Runtime

`topsailai runtime` executes one operation and exits, without entering a scope, initializing interactive input, or executing shell commands. Its entry point is `topsailai_cli.py`. There are two exceptions: `logs -f/--follow`, which keeps streaming appended records until the host interrupts, and `events -f/--follow`, which keeps streaming pushed events until the target process exits. The following commands are illustrative; replace selectors with the intended session (delivery operations require it to be running). They are not evidence of live-session delivery.

### Syntax and actions

```bash
# Instruction form: slash command and literal body in one argument
topsailai runtime -s SESSION -p PID -i '/send hello'
topsailai runtime -s SESSION -i '/ctx.btw remember this detail'
topsailai runtime -s SESSION -i '/control get_session_messages {}'
topsailai runtime -s SESSION -i '/control.get_session_messages {}'

# Structured form: same operations, without slash parsing
topsailai runtime send -s SESSION -p PID -m 'hello'
topsailai runtime btw -s SESSION --message 'remember this detail'
topsailai runtime control get_session_messages -s SESSION -a '{}' --json

# Explicit stdin: files or pipes, never an interactive terminal
topsailai runtime btw -s SESSION --stdin < message.txt
topsailai runtime -s SESSION -i '/send' --stdin < message.txt

# A body beginning with -- requires an explicit assignment
topsailai runtime send -s SESSION --message='--literal text'
```

`send` writes session input to its FIFO. `btw` queues an agent2llm injection through the existing writer. `control ACTION` sends a JSON-object payload, default `{}`, and requires a valid successful acknowledgement. Available control actions come from the existing dynamic registry, including plugins; this document intentionally does not duplicate its complete action list. ACTION is positional, not `-c`. `-a/--args` must be a JSON object, not an array or scalar. `get_session_messages` fills a missing `session_id` key from the selected target, without replacing an explicitly supplied value. `call_instruction` requires a nonempty `instruction` field; there is no interactive wizard. `logs` prints recent records. `events` streams pushed events. `info` publishes one workspace item. `stop` sends `SIGTERM` to one verified agent process, or to every verified process of the session with `--all`; see [Stop agents](#stop-agents).

### Send channel selection

`send` chooses its transport from the target's observed state. The decision is published in the result document as `channel`, `channel_reason` and `session_status`.

| Observed state | `channel` | `channel_reason` |
|---|---|---|
| The process holds its own input pipe | `pipe` | `pipe_waiting` |
| The process is alive but holds no input pipe | `injection` | `pipe_not_held` |
| The session lock reports `processing` | `injection` | `lock_processing` |
| The lock cannot answer | `pipe` | `lock_unavailable` |

The pipe check runs first, because a missing pipe answers "not held" without any subprocess. The session lock is consulted only when the pipe is held, and it fails open: an unavailable, failed or malformed answer keeps the `pipe` transport rather than rerouting a message. The lock reports `processing` only when `TOPSAILAI_ENABLE_SESSION_LOCK=1`, which defaults to `0`; the pipe check is the signal that tracks a working agent regardless of that setting.

`--pipe` forces the FIFO transport and skips both observations. It applies to `send` only, in both the structured and the instruction form, and is rejected by `btw`, `control`, `logs`, `events`, `info` and `stop`. `btw` always uses the injection transport and never observes the target.

```bash
# Let the CLI choose the transport
topsailai runtime send -s SESSION -p PID -m 'hello' --json

# Force the FIFO transport
topsailai runtime send -s SESSION -p PID -m 'hello' --pipe
```

### Selectors and options

| Option | Meaning |
|---|---|
| `-s`, `--session-id`, `--session_id` | Exact session identifier. |
| `-p`, `--pid` | Positive session PID; with `--is-task`, the positive task child PID. |
| `--timeout` | Positive finite transport budget in seconds; default 5. |
| `--json` | Emit one public result document on stdout, including failures. |
| `-i`, `--instruction` | One allowed slash instruction; mutually exclusive with structured action syntax. |
| `-m`, `--message` | Literal send/btw body, not the global interactive agent-mode option. |
| `--stdin` | Explicit bounded non-TTY UTF-8 body source for send/btw only. |
| `-a`, `--args` | Control JSON object; default `{}`. |
| `-f`, `--follow` | `logs`: keep printing appended records until interrupted. `events`: reconnect after a link drop and keep streaming until the target process exits. |
| `--is-task` | Select the task stdout kind instead of the session stdout kind; applies to `logs`, `events`, `send`, `btw` and `control`. Rejected by `info` and `stop`, which select one process by PID. |
| `--pipe` | `send` only: force the FIFO transport and skip the channel observation. Rejected by every other action. |

At least session or PID is required, except for `events`, which requires both in every mode. Providing both means strict intersection: neither may be relaxed. Discovery considers session stdout records under `{TOPSAILAI_HOME}/workspace/task/` by default, and task stdout records when `--is-task` is given. `control` has one guarded automatic-discovery exception: without `--is-task`, it tries an exact task stdout after no session stdout matches; when neither stdout kind matches and both session and PID are supplied, it constructs that identity's exact control Socket and requires a successful matching heartbeat before sending the requested action. A stale pathname, invalid endpoint, failed heartbeat or different returned identity is not a found target. Other actions never use this Socket fallback, and mismatch, stale or ambiguous stdout evidence is never bypassed. The CLI never chooses the newest, filters ambiguity by endpoint availability, or broadcasts.

Common options may appear before or after the structured action. Identical repeated value options are permitted; conflicting repeated values are rejected. Unknown options, leftover arguments and option abbreviations are rejected. Runtime `-m raw` and `-m tmux` are literal messages. Use `--message=VALUE` (or `-m=VALUE`) when a body starts with `--`. Help is offline: `runtime --help`, `runtime send --help`, `runtime btw --help`, `runtime control --help`, `runtime logs --help`, `runtime events --help`, `runtime info --help`, and `runtime stop --help` do not resolve a target, read stdin, or load control handlers/injection writers.

### Recent session and task logs

```bash
topsailai runtime logs -s SESSION -p PID
topsailai runtime logs -s SESSION -p PID -n 100 --json
topsailai runtime logs -s SESSION -p PID -n 100 -f
topsailai runtime logs -s SESSION --is-task -p TASK_PID
```

`logs` reads recent physical LF-delimited records once and exits; it does not contact the agent. `-n/--lines` defaults to 20, accepts integers 1–10000, and applies only to `logs`, not slash instructions. `-f/--follow` keeps printing appended records after that initial tail until the host interrupts, so `-n 100 -f` behaves like `tail -n 100 -f`. At least one exact session/PID selector is required; both mean strict intersection. Idle and exited logs are supported without process probes. By default discovery considers only immediate regular, non-symlink `.session.stdout` files. `--is-task` switches discovery to immediate regular, non-symlink `.task.stdout` files, matching the `is_task=true` rows from `topsailai workspace list --json`; in this mode `-p/--pid` is the task child PID encoded in the task filename, not the parent session PID. The two log kinds never fall back to or merge with each other. Multiple matches are ambiguous and fail rather than choosing the newest. If several task stdout files have the same session and child PID, the command returns `ambiguous_target` because the current selectors cannot distinguish those files. A runtime command without an action remains invalid.

Reject message, stdin, payload, instruction, explicit timeout and extra positional arguments for logs. Accept `--is-task` for `logs`, `send`, `btw` and `control`, where it selects the task stdout kind. A slash instruction that normalizes to `send` or `btw` carries the selector too, because it resolves the same target; only an instruction that names no delivery action is rejected. Identical repeated counts are accepted; conflicting counts fail before filesystem access. The interactive top-level `-n/--tail-lines` option remains separate. `-f/--follow` is rejected together with `--json` and for `send`, `btw`, `control` and instruction form, because a followed stream has no single bounded result document.

Tail scanning uses portable binary reads in 64 KiB blocks, with an 8 MiB scan budget and a captured initial EOF. It never loads an unbounded file or counts the entire file in an extra pass. Blank records and unterminated final records count as lines; terminal LF creates no phantom line. LF and preceding CR are removed, lone CR is preserved, and malformed UTF-8 is decoded with replacement. Unicode separators are not line boundaries. If the byte budget cuts a leading record, that fragment is dropped: a huge single line can return zero records with `scan_limited=true`, which does not mean the file is empty.

Plain output contains only chronological log records, one output newline each; empty logs emit nothing. Scan-limited plain output warns on stderr. JSON uses the existing envelope with `action="logs"`, `delivery_state="log_read"`, null `bytes_written`/`request_id`, and `delivery_unknown=false`. Its `response` contains:

| Field | Meaning |
|---|---|
| `filename` | Absolute selected session or task stdout path. |
| `lines` | Chronological decoded records without LF/CRLF terminators. |
| `requested_lines`, `returned_lines` | Requested count and number actually returned. |
| `total_lines` | Exact count only when scanning reaches file start; otherwise null. |
| `truncated` | Earlier records or content were omitted. |
| `scan_limited` | Byte budget prevented satisfying the count or proving file start. |
| `bytes_read`, `snapshot_size_bytes` | Bounded bytes scanned and initial descriptor size. |

Empty files return zero counts and false flags. Requests larger than available records return all records if the budget permits. Scan-limited results succeed with explicit partial flags, without a separate JSON warning. Exit 2 is invalid arguments, 3 is missing/mismatched/ambiguous target, 4 is permission or missing/invalid file endpoint, and 5 is `log_read_failed` or `log_changed`. Failed reads emit no partial log content. Missing task directories are target errors; a selected file disappearing before open is an endpoint error.

Appends after snapshot capture are excluded. Rotation keeps reading the opened descriptor where supported. Short reads, shrinkage and detected identity changes fail without retries. Same-size in-place rewrites cannot always be detected: this is a best-effort snapshot, not a transactional guarantee. Filesystem I/O has no hard timeout. Portable checks require trusted per-user storage and cannot guarantee resistance to hostile replacement races. Log content may contain secrets or terminal escape sequences; handle raw output accordingly. Windows uses ordinary Python file I/O without shell tail or POSIX transports; real Windows validation is separate from portable-path unit tests.

### Following session or task logs

`-f/--follow` turns the same command into a bounded-start, unbounded-duration stream. The initial tail is printed exactly as in snapshot mode, then appended records are printed as they are written, until the host interrupts the process. `-n` keeps its snapshot meaning, so `-n 100 -f` is `tail -n 100 -f`, and `-f` alone starts from the default 20 records.

- The target is resolved once and its descriptor is opened once, so a later poll can never select another session or task log. Rotation therefore keeps reading the original file, like `tail -f` rather than `tail -F`; a new file created by rotation is not followed.
- Only complete LF-delimited records are printed. An unterminated trailing record is held in a buffer bounded to 1 MiB and printed once when the follow ends, so a partial write is never emitted twice or split arbitrarily. A record longer than that bound is emitted in bounded pieces.
- Appended bytes are read in bounded chunks under the same 8 MiB per-poll budget, and the loop waits 0.5 seconds between polls. Follow never probes the process, so following an exited log simply stops producing output.
- Shrinkage restarts reading at the new beginning of the file. A detected identity change fails with `log_changed` instead of silently switching files.
- An interrupt is the normal end of a follow and exits `0`, after the held record is printed. Other failures keep the snapshot exit codes: `2` invalid arguments, `3` missing/mismatched/ambiguous target, `4` permission or missing/invalid file endpoint, `5` `log_read_failed` or `log_changed`.
- Follow prints only records and never a JSON document, so `-f` with `--json` is rejected with exit `2`. It is also rejected for `send`, `btw`, `control` and the instruction form.
- A scan-limited initial tail warns on stderr exactly as in snapshot mode. Follow output is unbounded in duration but not in memory: no file content is accumulated beyond the bounded pending buffer.

### Session record with runtime data

```bash
topsailai runtime info -s SESSION -p PID
```

`info` publishes the `topsailai workspace list --json --include-runtime` item for one exact process, minus the keys that exist only to render a listing. The item is produced by the workspace list's own builder and the runtime record by the list's own collector, so fields, values, states and error codes cannot drift between the two commands; a parity test asserts the projected document equals the corresponding list item minus the excluded keys.

Both selectors are mandatory. One session may run several agents, so a session identity alone does not name the process whose runtime should be reported, and a PID alone does not prove which session the caller meant. Omitting either one is `usage_error` with exit `2`.

The rule is an exclusion, not a keep-list. Every field the list carries is published, so a session-record field the list gains later appears here without a change to this command; a keep-list would silently drop it. The excluded keys are `no`, `filename`, `hostname`, `created_at`, `completed`, `driver` and `process_generation`. `no`, `filename`, `created_at` and `completed` describe the listing (row number, log file, file birth time, DONE marker). `hostname` is excluded because `metafile.hostname` already carries the same stored value. `driver` and `process_generation` are excluded because they are display and signal authority, and this command is read-only. The outer envelope (`host`, `pwd`, `home`, `task_dir`, `items`, `total`) is not printed either, because this command describes one record rather than a listing.

For a live session process the document therefore carries the full session record: `session_id`, `session_name`, `project_workspace`, `is_task`, `session_qualifier`, `pid`, `status`, `status_raw`, `category`, `create_time`, `create_time_relative`, `is_running`, `model_name`, `pwd`, `task`, `topsailai_home`, the token counters (`total_prompt_tokens`, `total_completion_tokens`, `total_usage_tokens`, `total_cached_tokens`, `max_prompt_tokens`), the turn counters (`turn_total_count`, `turn_failure_count`, `turn_back_count`, `turn_interrupt_count`), the request counters (`llm_request_count`, `llm_request_failure_count`, `llm_request_duration_ms_sum`, `requests_per_minute_max`, `response_content_errors`), the tool counters (`tool_call_count`, `tool_error_count`, `tool_duration_ms_sum`), the first-byte counters (`first_byte_count`, `first_byte_avg_ms`, `first_byte_sum_ms`), the heavy-task counters (`heavy_task_warning_count`, `heavy_task_block_count`), `summary_count`, plus `runtime` and `metafile`. `status_raw` appears only when the list item carries it, because the list omits it when the session lookup produced no record; emitting `null` would claim an observation that never happened.

A task row receives only the session-scoped subset of the lookup record, because the lookup describes the session rather than the individual Agent. Its document therefore carries the identity keys, `category`, `pwd`, `task`, `topsailai_home`, `runtime`, `metafile` and `last_stats`, and no token, turn, request or tool counters from the lookup. Current per-Agent counters come from the row's own `token_stat`, `tool_stat`, `llm_request_stat`, and `turn_stat` control snapshot; `last_stats` remains the row's durable last-settled evidence.

`metafile` is the static `.session.meta` registration written at startup, so it is `null` only when no record exists for that session. It is attached by the hostname enrichment that the driver enrichment invokes, so the command runs the same enrichment chain the list runs instead of composing the record itself.

`token_stat`, `tool_stat`, `llm_request_stat`, and `turn_stat` are sibling live control-channel snapshots from one request to the row's exact process. Their available forms carry `state`, `pid`, `is_task` and the tracker-specific values; their unavailable forms carry `state`, `reason`, `pid` and `is_task`. `llm_request_stat` includes total requests, current and peak requests per minute, outcomes, and duration minimum, average, maximum and p95. `turn_stat` counts settled User2Agent attempts only; an active first Member task can therefore report zero while token, tool, and LLM counters are already non-zero. A Member row always targets its own PID and never falls back to the Manager's trackers. The four fields are published once at the row top level; no `agent_stats` wrapper exists. This differs from `last_stats`: the persisted per-attempt record updates only after settlement and intentionally marks current RPM and p95 as not computed.

`last_stats` is the last complete record of the row's own `{session_id}.{pid}.session.stats.jsonl`, returned as the stored JSON object. That file is an append-only log of cumulative snapshots, so every record restates the totals observed so far and only the last complete line describes the current state; earlier lines are history, not increments. The file is per-PID, so it is the one source that describes this exact agent rather than the session it belongs to, which is why a task row receives its own counters here even though the lookup record is filtered to session-scoped keys. The record carries `schema_version`, `record_id`, `session_id`, `pid`, `thread_id`, `writer_instance_id`, `agent_instance_id`, `current_time`, `attempt_seq`, `outcome`, `sources`, `availability`, `diagnostics`, `agent_name`, `agent_type`, `agent_role`, `model_name`, `token_stat`, `llm_request_stat` and `tool_stat`. The value is `null` when the file is absent, holds no complete record, or its newest record names another process; a record written by a different PID is rejected rather than published as this row's counters. A trailing fragment without its newline is discarded, because the writer may be mid-append and a partial record is not a record. When the active file is empty after a rotation, the newest record is read from the `{stem}.1.jsonl` backup. The read is a bounded tail seek, never a full-file read, and only JSON producers perform it, so a table listing pays nothing. `last_stats` is evidence only and grants no signal authority.

The row is selected by the PID recorded in its filename, not by the session identity, because a session may run several agents. A session process writes `{session}.{pid}.session.stdout`; a task agent runs with session tee disabled, so it writes `{session}.{pid}[.{task_id}].task.stdout` instead and never creates a session stdout file. Both kinds are accepted, because a worker PID is otherwise unreachable. A PID with no process log is `target_not_found`, and a PID recorded for another session is `target_mismatch`; both exit `3`. Reporting another session's runtime data would be worse than failing.

A temporary session has no stored session record, so its files use the reserved `topsailai` prefix while discovery reports the row as `(temp)`. Both spellings are accepted and resolve the same row, and the published `session_id` is the empty string the list publishes for a temporary row.

`is_task` and `session_qualifier` describe the row, and the `runtime` object carries its own `is_task` describing the answering process. The two agree for a live worker, because the row's own control channel answers. A worker that has already exited has no channel, so the list falls back to its parent session and the row reports the parent's `pid` with `is_task: false`; the row is still selected by its filename PID, so the record remains reachable after the agent exits.

The document is always JSON, so `--json` is accepted and changes nothing. `info` accepts only the two selectors and `--timeout`. Message, stdin, payload, instruction, line-count, follow and `--is-task` options are rejected with exit `2`, following the same "log options apply only to logs" pattern. `--timeout` is forwarded to the collector; omitting it keeps the collector's own budget, which is the same transport cost the list pays per row. Only one row is collected, so the command costs one transport call instead of a directory-wide fan-out.

Every failure prints one JSON object with `session_id`, `error_code` and `message`, never a text line, so a machine consumer always receives a parseable document. Exit `0` is success, `1` is `session_not_found` or `lookup_failed`, `2` is `usage_error`, and `3` is `target_not_found` or `target_mismatch`. Without `--json` a usage error prints a text line on stderr with empty stdout, which is the same behaviour every other runtime subcommand has.

### Stop agents

```bash
topsailai runtime stop -s SESSION -p PID
topsailai runtime stop -s SESSION -p PID --json
topsailai runtime stop -s SESSION -p PID --graceful
topsailai runtime stop -s SESSION -p PID --graceful --json
topsailai runtime stop -s SESSION --all
topsailai runtime stop -s SESSION --all --json
topsailai runtime stop -s SESSION --all --graceful
topsailai runtime stop -s SESSION --all --graceful --json
```

`stop` tries `/exit` by default and falls back to verified SIGTERM if the graceful gate or FIFO delivery fails. With `--graceful`, the cooperative path is strict: a gate refusal or delivery failure is returned without sending SIGTERM. It performs the same termination `topsailai workspace kill` performs, but selects the target with the two selectors the runtime scope already uses instead of a process generation, so a caller who already knows the PID does not have to look up the generation first.

Two selection modes exist and they are mutually exclusive. `-p PID` stops exactly one process and requires both selectors, because one session may run several agents, so a session identity alone does not name the process to stop, and a PID alone does not prove which session the caller meant. `--all` stops every verified process of the session and requires only the session identity. Passing `-p` together with `--all` is `usage_error` with exit `2`, because a caller who named one process did not ask for the whole session and silently widening the scope would signal processes that were never named. Omitting both is also `usage_error` with exit `2`.

The evidence chain is shared with `workspace kill`, not reimplemented. Candidate collection, the filename ownership rule, the process start-token probe, the "still holds its own stdout file" probe and the pidfd binding all come from the same module, so the two commands cannot disagree about which process is authorized or how a signal is delivered. A PID is signalled only when all of the following hold:

- a discovered row of the requested session carries that PID in its own filename;
- the process is alive and its start token can be read;
- the process still holds the exact stdout file that row names.

Both stdout kinds are accepted, because the row's own filename is the ownership evidence. A session process writes `{session}.{pid}.session.stdout` and a task agent writes `{session}.{pid}[.{task_id}].task.stdout`, so a member agent is reachable through the same selector as its manager. `--is-task` is rejected rather than ignored, because the PID already names one process and the flag would suggest a second selection rule.
A PID selector is not merely a convenience over a generation. The generation is the process start time in clock ticks, so processes started within the same tick share one generation; a manager and the members it spawns in the same instant therefore collide, and `workspace kill -g` refuses that set as `multiple_live_instances`. A PID names exactly one process, so `stop -p` remains able to terminate a single agent in that case.

A PID that belongs to another session is `target_not_alive`, and a PID that no live instance of the requested session carries is `pid_mismatch`; both exit `3`. The caller's own PID is never a signal-eligible target. A process whose identity cannot be proven is `target_identity_unavailable`, and one that changed between resolution and delivery is `target_changed`; both exit `3`. A platform that cannot signal a verified instance safely is `safe_signal_unsupported` with exit `5`, and an operating-system failure during delivery is `signal_failed` with exit `4`.

`stop` accepts only the selectors, `--all` and `--graceful`. Message, stdin, payload, instruction, line-count, follow, `--is-task` and `--timeout` options are rejected with exit `2`, because a caller who passed one of them expected a different operation. `--is-task` is rejected even with `--all`, because the stdout kind is decided by the authorizing row itself and a global override would point at a different file than the evidence.

When automatic mode falls back, success means the signal was submitted, not that the process exited. The receipt reports `delivery_state: signal_sent` with `response.exit_confirmed: false`, and `response.binding` names the guarantee actually obtained: `pidfd` when the signal was bound to the exact process instance, or `identity_recheck` when the identity was re-verified immediately before `os.kill` and a residual PID-reuse race remains. The receipt also carries `response.signal`, `response.signal_number` and `response.generation`.

`--all` stops every verified process of the session in one invocation. The candidate set is the same one the single-target path and `workspace kill` use, so a batch can never authorize a process the single-target form would refuse; each target still has to satisfy the filename, liveness and stdout-holding conditions above. Task agents are stopped before session processes, because a task agent holds the session lock and releasing it first lets a following manager pass the graceful gate. A session with no verified process is `target_not_alive` with exit `3`, the same code `workspace kill` reports for an empty candidate set.

A batch reports one receipt for the whole invocation. `delivery_state` is `signal_sent` or `pipe_written` when every target succeeded, `partial` when some did, and `not_delivered` when none did. `response` carries `all`, `graceful`, `total`, `stopped`, `failed`, `unverified` and a `targets` array holding each target's own `pid`, `filename`, `generation`, `ok`, `exit_code`, `delivery_state`, `error_code`, `message` and delivery detail. The exit code is the most severe failure among the targets, so a capability gap reported as `5` is never masked by a refusal reported as `3`, and a partial success never exits `0`. `error_code` is the first target's code when every target failed, and `partial_failure` when only some did.

`--all` is not a process-group kill. A member runs in its own session and is not a child of the manager's process group, so the batch works by enumerating verified rows rather than by signalling a group, and a process that left no discoverable stdout file is not a candidate.

#### Graceful stop

Every stop first attempts the `/exit` message, which the agent consumes on its own input channel. `--graceful` makes this cooperative path mandatory. It is a request for cooperation, not a termination, so the message is delivered only if both preconditions are observed to hold at the same moment:

- the session lock is `idle`, so no task currently holds the session;
- the agent state is `input`, so the process is alive and waiting on **its own** input pipe.

The two facts come from different authorities and neither implies the other. A session can be `idle` while its process still runs, and a process can be waiting for input while a task holds the session. When either condition fails, or either cannot be observed, no `/exit` message is delivered. In default automatic mode, the stop command records the graceful failure and falls back to the same verified, identity-bound `SIGTERM` path. A failed or raised FIFO delivery follows the same fallback. With `--graceful`, the command returns the graceful error and never sends SIGTERM. The fallback is attempted only after the target has passed the existing process-identity checks; target-resolution and identity failures remain fail-closed.

The agent state is judged on the row's own pipe, never on its parent's. A task row records its parent manager as its session PID, and the pipe probe falls back to that value, so a member would otherwise be judged by its manager's pipe and authorized for a delivery it cannot consume. The gate therefore probes the row's own PID only.

The gate and the delivery are the ones `topsailai workspace kill --graceful` uses, so the two commands cannot disagree about when a cooperative exit is safe. Only the receipt action differs, because the caller invoked `stop`. The delivery is addressed to the stdout kind the evidence came from, so a member is delivered to as a task agent instead of being reported as `target_not_found`.

| Error code | Meaning | Exit |
|---|---|---|
| `graceful_session_busy` | The session lock is held by a task. | 3 |
| `graceful_agent_not_waiting` | The agent is not waiting on its own input pipe. | 3 |
| `graceful_status_unavailable` | A required state could not be observed. | 3 |
| `graceful_delivery_failed` | The `/exit` message did not reach the pipe. | 4 |

Success means the message reached the input pipe, not that the agent exited. The receipt reports `delivery_state: pipe_written` with `response.graceful: true`, `response.message: "/exit"`, `response.exit_confirmed: false`, and the two observed states as `response.session_status` and `response.agent_status`.

A member agent only has its own pipe while it is blocked on input. A member that is mid-task has no pipe of its own. Default automatic mode then uses the verified `SIGTERM` fallback and records the graceful failure under `response.graceful_fallback`; strict `--graceful` mode returns that failure without signalling.

### Event stream

```bash
topsailai runtime events -s SESSION -p PID
topsailai runtime events -s SESSION -p PID --event-types 'tool_call.*,llm.*'
topsailai runtime events -s SESSION -p PID --max-events 20
topsailai runtime events -s SESSION -p PID -f
topsailai runtime events -s SESSION --is-task -p TASK_PID -f
topsailai runtime events -s SESSION -p PID --exclude-event-types 'tool_call.*'
topsailai runtime events -s SESSION -p PID --no-tool-calls
```

`events` subscribes to one agent process's event channel and prints one JSON object per line on stdout. It is the structured counterpart of `logs`: `logs` reads the stdout text file, `events` reads the server-push event socket. Both selectors are required in every mode, because one session can run several agents and each owns its own event socket.

Without `-f` the call is bounded: it returns when the link ends, when `--max-events` is reached, or when the `--timeout` budget expires. The budget is required because an idle but live agent sends no event and never closes the link, so without it the command would hang and break the one-operation-then-exit contract.

With `-f` the call is long-running, the second exception after `logs -f`. It reconnects after a link drop and returns only when the target process is gone, so an agent that exits ends the command. The exit decision rechecks the runtime target evidence chain, which validates both the stdout evidence file and the process state; it never treats a missing socket file as proof of death, because a crash or `SIGKILL` leaves a stale socket behind.

The channel has no replay. A subscriber receives only events produced after it subscribes, so a reconnect continues from the current moment and events produced while the link was down are not recovered. Read `{session}.{pid}.session.events` for the retained history.

`--json` is rejected, matching `logs -f`: the output is already one JSON object per line, so a single result document would be ambiguous. `-f` and `--max-events` are mutually exclusive. `-m`, `-a`, `-i`, `-n`, `--stdin`, `--graceful` and `--all` are rejected.

`--exclude-event-types` filters on the client, after a frame is decoded and before it is printed. The server filter cannot express negation: it accepts `*`, an exact type, or a trailing `.*` prefix, and nothing else. An excluded event is neither printed nor counted, so `--max-events` always counts events the caller actually sees. Exclusion is applied after inclusion, so `--event-types 'tool_call.*,llm.*' --exclude-event-types 'tool_call.*'` prints only `llm.*`.

Excluding `tool_call.*` does not remove reasoning. The thought text lives in `llm.response.raw`'s `content` field, not in any `tool_call` event, so it survives every tool-call exclusion. What an exclusion removes is the tool payload: the result body, the duration, and the success flag.

`--no-tool-calls` is the shorthand for `--exclude-event-types 'tool_call.start,tool_call.end,tool_call.denied'`. It deliberately names the three payload events instead of the `tool_call.*` wildcard, because `tool_call.warning` reports repeated tool use and is a diagnostic rather than a payload; the shorthand keeps it visible. A refused call is a payload, not a diagnostic: `tool_call.denied` carries the arguments the caller tried to use, so it is excluded with the other two. The shorthand adds to an explicit exclusion list rather than replacing it.

Client-side exclusion saves screen output only. Excluded events still cross the socket and still occupy the subscriber queue, which is bounded and drops the oldest entry when full. The observable signal for that pressure is `event.channel.dropped` in `runtime info`; when it grows, reduce the server-side `--event-types` set instead of relying on exclusion.

| Option | Meaning |
|---|---|
| `--event-types` | Comma-separated server-side filter patterns such as `tool_call.*`; omitted means every type. A value that names no pattern is a usage error rather than "every type". |
| `--exclude-event-types` | Comma-separated client-side exclusion patterns; omitted means exclude nothing. Applied after inclusion and before printing and counting. A value that names no pattern is a usage error rather than "exclude nothing". |
| `--no-tool-calls` | Shorthand for excluding `tool_call.start`, `tool_call.end` and `tool_call.denied`; keeps `tool_call.warning`. Adds to an explicit exclusion list. |
| `--max-events` | Positive event count after which the call returns; bounded mode only. Counts printed events, never excluded ones. |
| `--heartbeat-interval` | Positive seconds between heartbeats; default 10. |

Exit codes follow the shared table: `0` for a normal end, including the target exiting in follow mode; `2` for a usage error; `3` when the target cannot be proven; `4` when the endpoint is absent or of the wrong type; `5` for a transport or admission failure; `6` when the server rejects the subscription.


### Literal input and bounds

Send/btw require exactly one body source: structured message, instruction body, or explicit stdin. With instruction plus stdin, the instruction must be only `/send` or `/ctx.btw`, without an inline body. Control does not support stdin or message arguments; there is no message-file option.

The instruction starts immediately with its command token, without leading whitespace. Parsing consumes exactly one whitespace character between command and body (and between `/control` and ACTION); remaining body whitespace, quotes, Unicode and newlines are retained. Control payloads retain normal JSON whitespace. No `shlex` reconstruction or whole-body trimming occurs. Whitespace-only bodies are invalid. Shell operators and slash commands inside a send body are inert data, not recursively executed.

Messages have a 1 MiB UTF-8 byte limit. Explicit stdin is checked only after syntax validation; TTY stdin is rejected. Reading is bounded to 1 MiB + 1 bytes, then decoded strictly as UTF-8. Malformed encoding, excess size and empty/blank content are usage errors. Ordinary stdin device failures, including `isatty()` and reads failing after partial input, instead produce `input_read_failed` with exit code 5 before target resolution or delivery.

Send rejects a standalone `EOF` line (including CRLF framing equivalents) because it collides with the receiver terminator. An ordinary substring containing `EOF` is allowed. This FIFO restriction is not an injection-message terminator rule.

### Output and exit codes

Ordinary mode writes success to stdout and failure diagnostics to stderr, without echoing submitted bodies. `--json` produces exactly one JSON document on stdout on success or failure, including recognized parameter errors; help remains ordinary help. A body whose value is `--json` does not enable JSON output. Internal exceptions (`cause`) are never serialized.

Public result fields are `ok`, `exit_code`, `action`, `session_id`, `pid`, `delivery_state`, `error_code`, `message`, `bytes_written`, `request_id`, `response`, and `delivery_unknown`. Syntax errors can have empty action and absent selectors because normalization did not finish. Control responses may include receiver-provided application data; handle them according to that application's confidentiality requirements. Routine local diagnostics do not echo input bodies or raw stdin-device exceptions.

`send` additionally publishes `response.channel` (`pipe` or `injection`), `response.channel_reason` and `response.session_status`, so a caller can tell which transport was chosen and why. `btw` publishes `response.channel` as `injection` with `channel_reason` `forced_btw`, because it never observes the target.

| Exit | Meaning |
|---|---|
| 0 | Success at the stated delivery boundary. |
| 2 | `usage_error`: invalid syntax, selectors, timeout, input, JSON, action, size or forbidden EOF line. |
| 3 | Target not found, mismatch, stale target or ambiguity. |
| 4 | Missing/invalid endpoint, permission denial or unsupported transport. |
| 5 | Transport error, timeout, injection failure or `input_read_failed` device failure. |
| 6 | Control rejected or invalid/oversized/uncorrelated response. |

### Delivery guarantees and limitations

- `pipe_written` means FIFO bytes were written, not that the agent processed them.
- `injection_queued` means the writer queued the message, not that the next LLM call consumed it.
- `control_acknowledged` means a correlated valid response reported `status=ok`, not that asynchronous business work finished.
- Failed writes/sends/appends may carry partial evidence or `delivery_unknown=true`. Do not blindly retry: a duplicate operation can have real effects. The CLI never automatically retries the whole operation.
- The default 5-second timeout bounds FIFO open/write or control connect/send/response operations. It does not cover stdin acquisition or the external writer's blocking injection append. No hard cancellation guarantee is provided for those boundaries.
- FIFO requires platform FIFO support; control uses Unix-domain sockets and fails on unsupported platforms. No cross-platform fallback transport is silently selected.
- The task directory is assumed to be trusted local per-user storage. Endpoint/type/path checks and PID liveness are not authenticated receiver identity. PID reuse and filesystem replacement races remain possible, especially between injection validation and the external writer opening the file. This interface is not a security boundary against a hostile task directory or other local users.
- Non-interactive runtime supports only `/send`, `/ctx.btw`, `/control`, `/control.ACTION`. It does not support arbitrary shell/YAML dispatch, multiple commands, broadcast, log following, or runtime `/ctx.add_msg`. Existing interactive scope commands remain separate.

## Subcommands

The global `--json` flag applies to every subcommand below. A subcommand that
already declares its own `--json` option accepts it in either position. The
subcommands that have no structured form — `project add`, `project del`,
`project launch` and `project resume` — refuse the request with a JSON failure
document and exit status `2` instead of printing a table.

| Command | Description |
|---------|-------------|
| `runtime` | Execute one exact send, btw, control, logs, info or stop operation; see the contract above. |
| `session <ACTION>` | Inspect or update one session without entering session scope: `info`, `list`, `status`, `history`, `search`, `input-history`, `add-msg`, `clear-opening-context`, `delete`. See [topsailai_session](topsailai_session.md). |
| `workspace [-f json] [list [-s ID1,ID2] [--json] [--no-color]]` | Display the workspace task list and exit. The default is the human-readable table; `-f/--format json` sets the workspace-scope format, while `list --json` explicitly selects JSON and takes precedence. `list -s/--session ID1,ID2` restricts the output to the named comma-separated sessions, including their task rows, and is applied before any metadata read. `list --no-color` disables ANSI in table output; redirected table output is also ANSI-free. |
| `workspace kill <session_id> (-g GENERATION | -p PID) [--graceful] [--json]` | By default, try guarded `/exit` first and fall back to SIGTERM for one exact process instance only when it is still verified. Both ordinary session rows and task rows are eligible, so a member agent created by a team manager can be terminated individually even though it shares its parent's session identity. Exactly one selector is required: `-g/--generation` from `workspace list --json` or `workspace -f json`, or `-p/--pid` when several processes of the session started within the same clock tick and therefore share one generation. Success means the OS accepted the signal, not that process exit was confirmed. `--graceful` requires `/exit` when the session lock is `idle` and the agent is waiting for input; if the gate or FIFO delivery fails, it returns that failure without sending SIGTERM. See [Graceful-first shutdown](#graceful-first-shutdown). For PID-based selection the `runtime stop` subcommand is an equivalent entry point that additionally supports `--all` batch termination; see [Stop agents](#stop-agents). |
| `workspace agent [<folder>] [-m MODE] [-b/--background] [--task MESSAGE] [--non-interactive] [--driver DRIVER] [--session-id ID] [--env KEY=VALUE] [--json]` | Launch a configured agent in the foreground; the folder defaults to the caller's working directory. `--task` supplies the initial user task so a fresh agent starts without manual input. `--driver` runs the named agent driver instead of the settings.yaml `ai_agent_driver` while keeping settings.yaml context injection. `--session-id` fixes the launched session identity instead of minting one, and `--env` supplies a launch environment value that outranks settings.yaml. Background defaults to raw and honors an explicit `-m raw|tmux|dtach`, failing closed with exit code 4 when that mechanism is unavailable. `--non-interactive` suppresses launcher prompts for this launch only. |
| `workspace resume -s SESSION [-d DRIVER] [-m MODE] [-b/--background] [--json]` | Resume one exact persisted idle session; success requires the resumed process to answer on its control channel within 7 seconds. |
| `workspace driver <start/status/stop> -s SESSION [-p PID] [--json]` | Start, inspect or stop one exact session driver; see below. |
| `workspace clean [-s ID1,ID2] [-p PID1,PID2] [--yes] [--json]` | List expired session files without prompting, and delete them only with `--yes`. `-s/--session` restricts the inventory to the named comma-separated sessions, and `-p/--pid` narrows it to the named session instances by owning PID; the two combine as an intersection. `--json` emits one receipt on stdout with diagnostics on stderr. See [Non-interactive clean](#non-interactive-clean). |
| `workspace reclaim [-s ID1,ID2] [--dry-run] [--verbose] [--json]` | Report which session owner records the agent will reclaim at its next startup and why every other session is blocked. Read-only: it never deletes, so `--dry-run` is an explicit alias for the default. `-s/--session` restricts the report to the named comma-separated sessions, and `--verbose` lists every owner record with its own expiry verdict. `--json` emits one receipt on stdout with diagnostics on stderr. See [Non-interactive reclaim inspection](#non-interactive-reclaim-inspection). |
| `workspace delete-task-records [--yes] [--dry-run] [--kind {all,task,pidfile}] [--min-age-days DAYS] [--allow-content] [--archive-dir PATH] [--verbose] [--json]` | Reclaim expired `.task` and `.driver.pid` records, which no automatic path removes. Previews by default and deletes only with `--yes`. A `.task` record holding conversation messages is kept unless `--allow-content` is given, and is archived before removal; a truncated record that still holds text is refused even then. `--json` emits one receipt on stdout with diagnostics on stderr. See [Non-interactive task-record deletion](#non-interactive-task-record-deletion). |
| `docs list [--json]` | List all usage documentation files and exit. `--json` outputs a JSON array of document records instead of a table. |
| `docs read <name> [--json]` | Read a specific usage documentation file and exit. `--json` outputs one structured result object instead of the raw content. |
| `project add <path> [name]` | Add a project to the managed project list. |
| `project del <path>` | Remove a project from the managed project list. |
| `project list [--json]` | Display all managed projects; `--json` outputs a JSON array instead of a table. |
| `project list_sessions [--json]` (alias `history`) | Display recent sessions with project workspaces (default limit: 30); `--json` outputs JSON instead of a table. The alias `history` is the same subcommand: it accepts the same `--json` option, prints the same document, and returns the same exit codes. The page holds the most recently modified sessions, because the database query orders by `update_time` before pagination, and rows are displayed oldest-first by that same modification time. The `Modified` column shows the stored `update_time`, falling back to the session stdout file timestamp and then to `create_time` when a row has no modification time. Internal `agent_driver` sessions are excluded from the default list, because the session agent driver exports the target session's project workspace into its own process and those rows would otherwise occupy the page and shift every selectable row number. The exclusion is applied by the database query before pagination, so a page still holds the requested number of user sessions. An explicit session ID lookup is never filtered. Each `--json` entry keeps every field that `topsailai_list_sessions --json` emits (`category`, `create_time`, `update_time`, `pwd`, `topsailai_home`, token totals, `cache_hit_rate` and all execution metrics) and adds the project-scope fields `no`, `modified_time`, `modified_time_raw` and `status`. |
| `project launch <folder>` | Launch an agent in `<folder>` using the same behavior as the project-scope `/agent <folder>` command. |
| `project resume <session> [-d DRIVER]` | Resume an idle session; the default driver is `topsailai_agent_chats`. |
| `models list` | Display all model registry entries. |
| `models add <json-or-key=value...>` | Add a model entry to `.models.jsonl`. |
| `models update <number-or-name> <json-or-key=value...>` | Update an existing model entry. |
| `models delete <number-or-name>` | Delete a model entry. Use `--yes` to skip confirmation. |
| `models get <number-or-name>` | Print one model entry as formatted JSON. |
| `models current [--project PATH]` | Show the effective model and the scope that selected it. |
| `models set <number-or-name> [--project PATH]` | Set the workspace default model, or a project override with `--project`. |
| `models clear [--project PATH]` | Clear the workspace model selection, or one project override with `--project`. |

The `docs list --json` document is a JSON array of document records, ordered oldest-first by creation time. Each record contains `row_number`, `folder`, `rel_path`, `path`, `title`, `size_bytes`, and `created`. `row_number` is the 1-based row number that matches the table row, so a caller can pass it to the interactive doc browser. An empty documentation folder returns `[]` and exit code `0`.

The `docs read --json` document is one result object containing `status`, `content`, `path`, `rel_path`, and `options`. `status` is `ok`, `not_found`, or `conflict`. `content` is the document text for `ok` and `null` otherwise. `options` lists the candidate `folder/name.md` paths for `conflict` and is `null` otherwise. Exit code is `0` for `ok` and `1` for `not_found` or `conflict`, so a caller never has to distinguish an error message from document content on stdout.

The JSON workspace document contains `host`, `pwd`, `home`, `task_dir`, `items`, and `total`. The live `llm_request_stat` block carries `request_failures_5m`, cumulative `content_mistakes`, and `content_mistakes_5m`; the sibling `tool_stat` block carries `tool_call_failures_5m`. Each item contains `no`, `filename`, `session_name`, `session_id`, `is_task`, `session_qualifier`, `pid`, `process_generation`, `status`, `session_status`, `completed`, `driver`, `created_at`, `project_workspace`, `hostname`, `metafile`, `last_stats`, `token_stat`, `tool_stat`, `llm_request_stat`, `turn_stat`, and `runtime`, plus the merged session lookup fields described below. `session_qualifier` is `task` for a task row and `null` for an ordinary session row, so a machine consumer can tell the two row kinds apart without re-deriving the filename convention; the key is always present, so the item schema never changes shape between row kinds. `session_name`, `project_workspace`, and `pid` follow the same primary-then-metadata resolution documented in [Field resolution and metadata fallback](#field-resolution-and-metadata-fallback), so `pid` may be the metadata PID of an exited row. A temporary row has no real session identity, so its `session_id` is `""` rather than the table's `(temp)` display label; the label is a human escape, not a data value, and an empty string matches the convention used by `topsailai_session_info`, the JSON `hostname` field and a temporary session's stored metadata record. Because an empty selector is a usage error rather than "select everything", a caller that needs to select a temporary row must pass the literal `(temp)` or `topsailai` to `-s/--session`, or select it by `filename` or `pid`. `hostname` is the origin host recorded in the row's exact metadata record, which lets callers distinguish sessions that appear in a task directory shared between several hosts or containers; it is the raw stored value, so it is `""` when the record is absent or the stored value is not a string, and the local hostname is never substituted for a missing value. The document-level `host` is the host running the CLI, so `hostname` and `host` differ for a row produced elsewhere. `hostname` is display evidence only and grants no signal authority. `metafile` is the row's exact `{session_id}.{pid}.session.meta` record, returned as the stored JSON object so a consumer receives the complete session description (`version`, `session_id`, `session_name`, `category`, `pid`, `hostname`, `start_ts`, `end_ts`, `status`, `project_workspace`, `pwd`, `agent_name`, `agent_type`, `agent_role`, `model_name`, `task_id`, `files`, `feature_flags`) without running `workspace meta` once per row. It is the same record the `hostname` and metadata fallbacks already read, so exposing it adds no subprocess call, directory scan, or file read. The value is `null` when the record is absent, unreadable, or not a JSON object, so a consumer can tell "no record" from "record with no fields"; the key is always present, so the item schema never changes shape between row kinds. `metafile` is evidence only and grants no signal authority: its stored `pid` is a historical registration value, so it never authorizes `workspace kill`, which requires either a verified `process_generation` or a PID that is the row's own live process still holding its stdout file. `last_stats` is the last complete record of the row's own `{session_id}.{pid}.session.stats.jsonl`, returned as the stored JSON object. That file is an append-only log of cumulative snapshots, so only its last complete line describes the current state, and it is per-PID, so it is the one source that describes this exact agent rather than the session it belongs to. A task row therefore receives its own counters here even though the merged lookup record is filtered to session-scoped keys. The value is `null` when the file is absent, holds no complete record, or its newest record names another process; a record written by a different PID is rejected rather than published as this row's counters. A trailing fragment without its newline is discarded, because the writer may be mid-append. When the active file is empty after a rotation, the newest record is read from the `{stem}.1.jsonl` backup. The read is a bounded tail seek, never a full-file read, and only JSON producers perform it, so a table listing pays nothing. `last_stats` is evidence only and grants no signal authority. The session lookup record is merged into the item body rather than nested, so a consumer receives the live session state (`task`, `is_running`, `create_time`, `create_time_relative`, `total_prompt_tokens`, `total_completion_tokens`, `total_usage_tokens`, `total_cached_tokens`, `model_name`, `summary_count`, `llm_request_count`, `llm_request_duration_ms_sum`, `llm_request_failure_count`, `tool_call_count`, `tool_error_count`, `tool_duration_ms_sum`, `turn_total_count`, `turn_failure_count`, `turn_back_count`, `turn_interrupt_count`, `first_byte_count`, `first_byte_avg_ms`, `first_byte_sum_ms`, `max_prompt_tokens`, `requests_per_minute_max`, `response_content_errors`, `heavy_task_warning_count`, `heavy_task_block_count`, `topsailai_home`) from the batched lookup the name and workspace resolution already performs, so the merge adds no subprocess call, directory scan, or file read. A key the item body already owns keeps its body value, so `session_id`, `session_name`, and `project_workspace` are never replaced. The lookup's own `status` is coarser and capitalized (`Running` covers the body's `input` state), so it is exposed as `status_raw` instead of overwriting the finer-grained `status`. When the lookup fails, these merged fields are absent rather than `null`, because an absent field states that the session state was not observed while `null` would claim it was observed as empty; `metafile` keeps its own always-present `null` contract because it comes from a separate source. `process_generation` is the positive operating-system process generation that non-interactive `workspace kill -g` matches; it is present only when the row's own process is currently verified to hold that row's exact stdout file, which is `.session.stdout` for an ordinary session row and `.task.stdout` for a task row, and otherwise is `null`. A task row therefore carries its own generation, so a member agent created by a team manager is individually addressable even though it shares its parent's session identity. A non-null `pid` therefore never implies signal authority on its own: `workspace kill -p` accepts a PID only when that exact PID is the row's own live process still holding its stdout file, so a caller must not substitute a metadata PID, a timestamp, a row number, or an older generation. `created_at` is the local creation time in ISO 8601 format with a timezone offset (`YYYY-MM-DDTHH:MM:SS+/-HHMM`), or `null` when the creation time is unavailable. Items retain the default oldest-first order. An empty workspace returns `"items": []` and `"total": 0`.

The `project list --json` document is a JSON array of managed project records, ordered oldest-first by `created_at`. Each record contains the stored fields `name`, `path`, `created_at`, and `updated_at`, plus the 1-based `no` row number that matches the table row. An empty registry returns `[]` and exit code `0`, so callers never have to parse a warning message. The public parser tolerates unknown arguments, so an unrecognized option is ignored and the default table is printed; the usage error with exit code `2` applies only when the internal handler receives an option other than `--json`.

## Workspace agent

```text
topsailai workspace agent [<folder>] [-m raw|dtach|tmux] [-b|--background] [--task MESSAGE] [--non-interactive] [--driver DRIVER] [--session-id ID] [--env KEY=VALUE] [--json]
```

The folder is optional and defaults to the caller's working directory, so `topsailai workspace agent` launches in the directory the command was invoked from. An explicit folder is resolved relative to the caller's startup directory. `--task MESSAGE` supplies the first user task to a fresh launcher, which starts the selected agent without waiting for manual task input; multiline and Unicode text are preserved, while an empty or whitespace-only value is rejected with exit code `2`. The task is passed as launcher argv rather than through the process environment and is not copied into JSON receipts, status output, or ordinary launch messages. `--non-interactive` is forwarded to the launcher in every mechanism, so a launch that would otherwise prompt for a missing `.topsailai/settings.yaml` or for a context-item choice proceeds without asking. It governs the launch only: the launched agent's own interactive mode remains controlled by `TOPSAILAI_INTERACTIVE_MODE` and is not modified. Foreground mode attaches to the launcher, prints `[INFO] Launching agent: ...`, restores the caller's environment and working directory, and returns its observed exit code. Background mode closes stdin and defaults to `raw`, an independent new process; an explicit `-m raw|tmux|dtach` selects that mechanism and fails with `4` when it is unavailable, with no silent fallback. In every mechanism the detached supervisor spawns the launcher itself, so the reported PID is the actual launcher, and it writes a private rotating `.agent-launch.log` under `TOPSAILAI_HOME/workspace/task/`. Submission is not readiness, there is no terminal reattachment, and active launch leases protect logs from expiry cleanup. Exit code `2` means generic usage failure; `3` means the folder is missing or not a directory; `4` means preparation failure, including an unavailable background mechanism or a refused caller-fixed identity; `5` means spawn or launcher wait failure; `6` means startup acknowledgement or owned custody cannot be confirmed; `130` means cancellation; otherwise observed child statuses `0..255` are preserved and a signal maps to `128 + signal`. A dtach/tmux wrapper client exit is not agent completion. With `--json`, stdout contains exactly one receipt and ordinary launcher output is redirected to stderr; without it, foreground stdin and standard streams retain their existing behavior. Background success reports `submitted`, not readiness, while foreground execution reports the observed launcher outcome.

`--driver DRIVER` selects the agent driver the fresh launcher runs instead of the `ai_agent_driver` declared in `.topsailai/settings.yaml`, so a one-shot driver such as `topsailai_agent_chat` can be launched without editing the project configuration. The value is forwarded to the launcher as its own `--driver` flag, which means the launcher still resolves the rest of its configuration: settings.yaml context injection, environment merging, model selection, and session tee all still happen. This is deliberately different from a resume driver, which replaces the whole launcher argv. The value is a command line, so a multi-word driver such as `python app.py` is quoted as one shell word when the dtach or tmux wrapper is built. An unresolvable driver is reported by the launcher, which falls back to `topsailai_agent_chats` with a warning, so the CLI does not duplicate that validation. When `--driver` is omitted the launch inherits the settings.yaml driver and the JSON `response` keeps its previous shape; when it is supplied, `response.driver` publishes the selected value.

`--session-id ID` fixes the identity of the launched session instead of letting the CLI mint one. The launched agent runs under exactly that value, with `TOPSAILAI_SESSION_ID` and `SESSION_ID` both set to it and every session artifact named after it, so a caller can address the agent by a stable name across restarts. The value must match `[A-Za-z0-9_-]{1,128}`; a dot is rejected with exit code `2` because session filenames are parsed by splitting on dots, so a dot-containing identity would be misparsed by every reader. The identity is validated before any process is spawned, so a rejected value leaves no partial launch behind.

A caller-fixed identity is refused with exit code `4` and `error_code: identity_conflict` when its liveness is `live` or `unknown`, because a running session must never be silently replaced and an unverifiable one must fail closed. An `idle` identity is allowed and starts a fresh launch under that name; artifacts are per-PID, so the previous run's evidence is never overwritten. The check runs twice: once before preparation and once at the launch boundary immediately before the child is spawned, so a session that started in between is still protected. A caller-fixed identity also writes a per-attempt launch log named `{session_id}.{attempt}.agent-launch.log`, so a relaunch under the same name keeps every attempt's diagnostics instead of colliding with the exclusive create of the previous attempt's log.

`--env KEY=VALUE` supplies one environment variable for the launched agent and may be repeated. The values travel to the launcher as its own `--env` flags, so they are applied after the base and item sections of the target project's `.topsailai/settings.yaml` and therefore outrank that configuration. The precedence order is: the OS environment, then `_`, then `_default`, then the item section, then `--env`. The one exception is `TOPSAILAI_AGENT_DRIVER`, which the launcher still overrides with the driver it actually runs, because the child must advertise the driver that is really running. `TOPSAILAI_SESSION_ID` and `SESSION_ID` are rejected with exit code `2` because `--session-id` owns the identity, so the receipt can never report an identity set through a second path. A malformed entry, an invalid variable name, or a repeated name with a different value is also rejected with exit code `2`. An empty value is preserved rather than treated as unset.

The JSON `response` publishes `env_overrides` as the sorted list of overridden variable names only, never their values, so a caller can confirm which variables it set without the receipt disclosing them. The key is absent when no `--env` was given, so a launch without overrides keeps its previous receipt shape. `session_id` in the receipt carries the honored identity, so a caller can verify the request was applied rather than inferred.

`workspace agent`, `workspace kill`, and `workspace resume` use the same stable receipt fields when `--json` is selected: `ok`, `exit_code`, `action`, `session_id`, `pid`, `delivery_state`, `error_code`, `message`, `bytes_written`, `request_id`, `response`, and `delivery_unknown`. Command-specific established facts are placed in `response`. For kill, `signal_sent` means the OS accepted `SIGTERM`, not that the process exited, and `pipe_written` means the `/exit` message reached the input pipe, not that the agent consumed it or terminated. For background agent or resume, `submitted` means a launcher was submitted, not that it is ready. For foreground agent or resume, `launcher_exited` reports the observed launcher outcome and does not promote a wrapper exit into agent completion.

## Examples

```bash
# Start the interactive CLI
./topsailai_cli.py

# Display the workspace task list without entering interactive mode
./topsailai_cli.py workspace

# Display the workspace task list as JSON
topsailai workspace list --json

# Display only two specific sessions
topsailai workspace list -s 20261107021807,20261107023139

# Display only those sessions as JSON
topsailai workspace list -s 20261107021807,20261107023139 --json

# Display those sessions as JSON with per-row runtime data (implies JSON)
topsailai workspace list -s 20261107021807,20261107023139 --include-runtime

# List all usage documentation files
./topsailai_cli.py docs list

# Read a specific usage documentation file
./topsailai_cli.py docs read topsailai.md

# List usage documentation files as JSON
./topsailai_cli.py docs list --json

# Read a usage documentation file as JSON
./topsailai_cli.py docs read topsailai.md --json

# Add the current directory to the managed project list
./topsailai_cli.py project add .

# List managed projects
./topsailai_cli.py project list

# List managed projects as JSON
./topsailai_cli.py project list --json

# List recent project sessions as JSON (the `history` alias is equivalent)
./topsailai_cli.py project history --json

# List model registry entries
./topsailai_cli.py models list

# Add a model with key=value pairs
./topsailai_cli.py models add name="My Model" provider=openai protocol=openai-compatible model=gpt-4o api_key_env=OPENAI_API_KEY

# Add a model with a JSON object
./topsailai_cli.py models add '{"id":"my-model","name":"My Model","provider":"openai","protocol":"openai-compatible","model":"gpt-4o","api_key_env":"OPENAI_API_KEY"}'

# Update the first model's base URL
./topsailai_cli.py models update 1 base_url=https://api.example.com/v1

# Select the first model as the workspace default
./topsailai_cli.py models set 1

# Select a model as the override for one project
./topsailai_cli.py models set 1 --project /path/to/project

# Show the current workspace selection
./topsailai_cli.py models current

# Clear the workspace selection
./topsailai_cli.py models clear
```

## Design Reference

The design notes, rules, caveats and index for this CLI live in `../../topsailai.md`. That file records no usage; this document is the single source of truth for usage.

The original high-level scope outline is preserved there as a scope index:

- workspace — task list
- runtime — stream log of one session
- project — project workspace
- session — enter one session
- doc — usage documentation list and read usage documentation

## Command Design Convention

- Interactive parameters use option flags, for example `--agent-mode`.
- Non-interactive parameters use subcommands, for example `project list`.


## Workspace session drivers

Use `/driver start <number>` to start the driver for a currently running (`RUN`) or waiting-for-input (`INPUT`) session row. Use `/driver status <number>` to read state, reason, driver PID, run ID and verification. The driver commands are restricted to the ordinary workspace task list; project, session, runtime, doc and managed-project views reject them. Task rows, temporary sessions, malformed or legacy identities, changed targets and multiple live PIDs for one session are not eligible; select the session stdout row, not a task or temporary row. Status and stop can select an exited authoritative session row. Use `/driver stop <number>` to stop only its verified driver. The bare `/driver <number>` form is a reader, not a launcher: it is the same command as `/driver meta <number>`, so starting a driver always requires the explicit `start` method.

`/driver log <number>` reads the active session-level record at `{TOPSAILAI_HOME}/workspace/task/session_agent_driver/{session_id}.log` once and prints at most the last 20 physical lines in chronological order. The reader scans at most 8 MiB, does not follow or select rotated backups, and does not start, follow, or mutate a driver. `/driver meta <number>` reads the active session-level record at the same directory with the `.meta` suffix, at most 65,536 bytes and 64 JSON nesting levels, and prints the complete validated JSON; its embedded `pid` is the driver PID, not the selected session PID. Both records may be absent because normal driver cleanup removes them; historical rows for the same session share the same active record, which represents only the latest run and may already be cleaned up. No fallback record is selected. These two read-only commands return to the current workspace list without reloading, resorting or redrawing it, including handled read failures; use `/refresh` when a new list is needed.

### Non-interactive driver operations

```bash
topsailai workspace driver start -s SESSION -p PID --json
topsailai workspace driver status -s SESSION -p PID --json
topsailai workspace driver stop -s SESSION -p PID --json
```

Replace SESSION/PID with the intended session. All three commands exit without entering the interactive watcher. `-s/--session` is required and exact (no wildcards); optional `-p/--pid` is a positive integer and intersects the session selector. Conflicting repeated selectors are rejected. Help performs no discovery or launch. Existing `topsailai workspace [-f json]` list behavior is unchanged; `workspace list --json` overrides the scope-level format.

Start requires a live RUN/INPUT authoritative session stdout row. Task, temporary, legacy, changed and ambiguous identities are rejected. Multiple live PIDs for the session remain rejected even with `-p`. Status can inspect exited rows; multiple historical rows require PID rather than choosing newest. All three commands reuse default authority resolution and driver identity observations. Invalid configuration fails closed. Start reuses the interactive launcher's fresh target checks and driver-owned duplicate exclusion; a verified existing owner returns `already_running` without spawning another driver. Status is read-only and never retries or repairs evidence.

Plain successes go to stdout and failures to stderr. `--json` emits exactly one JSON document, including recognized syntax failures; help is ordinary text. The envelope uses the runtime fields `ok`, `exit_code`, `action`, `session_id`, `pid`, `delivery_state`, `error_code`, `message`, `bytes_written`, `request_id`, `response`, `delivery_unknown`. Action is `start`, `status` or `stop`; PID is the session PID, not the driver PID. `bytes_written` and `request_id` are null. Response is nullable driver evidence containing `state`, `reason`, `driver_pid`, `run_id`, `metadata_status`, `verification`, with semantic states rather than emoticons. Start delivery state is the launch outcome; status uses `status_read`. Unknown status evidence (`?`) returns exit 4 while retaining its observation.

The following table covers start/status; stop outcomes are specified in the graceful stop contract below.

| Exit | Meaning |
|---|---|
| 0 | Verified fresh publication (`launched`), verified existing owner (`already_running`), or a readable known status. |
| 2 | Invalid syntax or selector (`usage_error`). |
| 3 | Missing, ineligible, changed or ambiguous target. |
| 4 | Invalid configuration, unavailable inspection, rejected launch/preflight, or unknown status evidence. |
| 5 | Spawn failure or child exit before confirmation. |
| 6 | Startup unconfirmed before the existing bounded deadline; `delivery_unknown=true`. |

Publication proves driver liveness, not model readiness or analysis completion. An unconfirmed child may still run: do not blindly retry. Non-interactive commands do not terminate detached drivers when the CLI exits unless an explicit stop is requested.

### Graceful stop contract

Stop re-discovers the selected session row and verifies metadata session, driver PID, run ID, exact entry/command and process creation time before control. `-p` selects the session PID, never the driver PID. Ambiguous or changed targets and unclear owner identity are rejected without signaling. Stop can select exited session rows; multiple historical rows require `-p`, and multiple live session PIDs remain rejected even with it.

On supported POSIX systems, stop sends exactly one SIGTERM to the verified driver and waits up to 3 seconds for the original process to exit. It does not stop the session, broadcast, signal descendants, retry or escalate to SIGKILL. Unsupported graceful-stop platforms explicitly reject. The CLI never deletes metadata, logs or locks.

Stop delivery state is `stopped`, `already_stopped`, `rejected`, `failed` or `unconfirmed`. `stopped` proves original-process absence, not business completion or descendant cleanup. `already_stopped / no_recorded_driver` proves only missing recorded ownership, not absence of all untracked drivers. Stop exit codes are 0 for stopped/already_stopped, 2 for invalid arguments, 3 for target selection failure, 4 for validation rejection, 5 for definite signal submission failure and 6 for unconfirmed exit. Exit 6 sets `delivery_unknown=true`; never blindly retry uncertain delivery. Owner replacement is not reported as stopping the replacement.

Metadata v1 has no authoritative birth baseline or binding to a specific historical session PID. Command/birth rechecks provide best-effort PID-reuse protection only; a verification/signaling race remains. This is not a guarantee of full cleanup or cross-platform graceful shutdown.

### Default deployment paths and optional overrides

No additional configuration is needed in the standard installation layout. The CLI resolves the driver entry from its own package location (not the current working directory), preferring the sibling compiled executable `scripts/session_agent_driver/session_agent_driver` and otherwise using `scripts/session_agent_driver/session_agent_driver.py`. Compiled entries run directly without a Python interpreter; an existing but invalid compiled entry is rejected rather than silently replaced with source. For a `.py` entry, it prefers its current Python interpreter (`sys.executable`), falling back to a validated `sys._base_executable` when necessary. A packaged non-Python executable is not accepted, and arbitrary `PATH` entries are not searched.

A resolution failure names the installation kind it actually observed, so the guidance matches what the package ships. When the runtime is a compiled binary rather than a Python interpreter, a missing entry reports that the compiled installation lacks the driver entry and asks for a package reinstall, instead of pointing at `session_agent_driver.py`, which a compiled package never contains. The same distinction applies when a source entry was selected under a compiled runtime: the error states that a compiled installation has no Python interpreter rather than blaming the interpreter filename. An invalid explicit override reports the override itself and never blames the installation. When no runtime candidate is supplied at all, the generic interpreter guidance is kept, because an absent runtime is not evidence of a compiled installation.

Each CLI-specific environment variable independently overrides its default when set before starting the CLI:

| Variable | Meaning |
|---|---|
| `TOPSAILAI_CLI_SESSION_DRIVER_ENTRY` | Optional absolute path to a driver entry file; `.py` requires read access, compiled entries require execute access; defaults to the standard sibling scripts layout. |
| `TOPSAILAI_CLI_SESSION_DRIVER_PYTHON` | Optional absolute path to a compatible executable Python interpreter whose filename starts with `python`; defaults to the validated CLI runtime for `.py` entries and is unused for compiled entries. |

Both driver variables also accept their previous unprefixed names as deprecated fallbacks: `TOPSAILAI_SESSION_DRIVER_ENTRY`
and `TOPSAILAI_SESSION_DRIVER_PYTHON`. The prefixed name wins when both are set, an empty value counts as configured, and
the first use of an old name prints one `[WARN]` deprecation notice on stderr.

The CLI validates these files once at its configuration boundary. An invalid explicit override is rejected rather than silently replaced with a default. Missing default files or an invalid interpreter print an `[ERROR]` with correction guidance and safely block launch. The chosen interpreter must have the driver dependencies installed; file validation alone does not prove import compatibility. Read-only metadata remains available, but unverifiable running evidence shows `?`. Configuration changes require restarting the CLI. The driver receives the resolved `TOPSAILAI_HOME` explicitly, with noninteractive detached standard streams. Environment contents and process command lines are not printed.

### Driver marker and outcomes

The Session Name cell is prefixed with `[drive] ` while the session's driver observation is `ON`, independent of the target session status. It uses one read-only observation per valid session ID, so every associated row for that session shares the same marker. This table-level sharing does not make every row eligible for driver commands; start/status/stop retain their existing target-selection rules. The other driver states are not shown in the table; their legend is part of the `/driver start <number>` command description in workspace `/help` and `/help driver`, not a separate help footer or a line beneath the task list:

| Table display | Semantic state | Meaning |
|---|---|---|
| `[drive]` prefix | `ON` | Running metadata with verified driver process identity. |
| none | `-` | Metadata absent, normally also after clean exit. |
| none | `STALE` | Running metadata whose recorded driver PID is confirmed absent. |
| none | `EXIT` | Residual stopped metadata without a contradictory live process. |
| none | `FAIL` | Residual failed metadata without a contradictory live process. |
| none | `?` | Invalid, inaccessible, conflicting or unverifiable evidence, including an ON observation without a valid PID. |

Workspace JSON adds nullable `driver` with `state`, `reason`, `driver_pid`, `run_id`, `metadata_status` and `verification`. Ineligible rows have `driver: null`. Table display uses a session-level observation, while JSON and status retain their existing operational eligibility and shared read-only observation rules. JSON `driver.state` and `/driver status` retain semantic values (`ON`, `STALE`, `EXIT`, `FAIL`, `-`, `?`); the PID is not written into that state. Driver start/status/stop commands refresh the table afterward; the log/meta readers do not; there is no automatic refresh polling.

The external driver alone owns duplicate-start exclusion, its lock, metadata and log cleanup. The CLI never writes, acquires or deletes these records. Lock-file presence does not prove a running owner. Clean finalization normally removes metadata and logs, so EXIT/FAIL are residual observations, not durable exit history. Stop also leaves record cleanup to the external driver.

Launch reports `launched` only for fresh verified publication matching the new child. `already_running` identifies verified existing ownership; `failed` means spawn failure or exit before confirmation; `rejected` means validation/preflight did not authorize startup. `unconfirmed` means a live child did not publish matching evidence before the bounded confirmation deadline: do not blindly retry. Publication proves liveness, not model readiness or analysis completion. The CLI retains live child handles in memory and reaps exits on later interactions without terminating resident drivers when leaving the CLI.

Process identity checks are conservative and cannot prove complete PID-reuse protection without an authoritative stored birth baseline. Target checks occur before launch; the external driver selects by session ID, not a strictly bound target PID. A preflight/spawn race is possible and driver-owned exclusion is the final authority. This does not promise exactly one spawned process or full descendant supervision.


## Workspace Session Metadata

Use `/meta 3` in the ordinary workspace task list to read row 3 of the currently displayed list. Exactly one positive row number is required; bare `/meta`, extra arguments and `--json` produce usage errors. The command remains in workspace scope without refreshing or sorting the list.

Only standard session stdout/stderr rows are supported, including exited sessions. The raw session ID and integer PID must agree with the filename and any recorded session PID. Task rows must be replaced with the corresponding session row; legacy and incomplete identities are rejected. Temporary rows are supported: they are displayed as `(temp)` and stored under the reserved `topsailai` prefix, and their record carries an empty `session_id`, which denotes the same absent identity. No parent PID is guessed and no newest-file fallback is used.

The fixed target is `{TOPSAILAI_HOME}/workspace/task/{session_id}.{pid}.session.meta`, not driver metadata; a temporary row substitutes the reserved `topsailai` prefix for its display marker. Success prints an identity line followed by the original UTF-8 JSON text, preserving all fields and adding a final newline if needed. The JSON must be an object with a matching integer PID and a session ID that matches exactly, except that a temporary record's empty `session_id` is accepted. Unknown status values are displayed unchanged.

Reads are limited to 65,536 bytes and 64 nesting levels. Missing, unreadable, oversized, malformed, excessively nested or identity-mismatched metadata produces an `[ERROR]` category without its body or a traceback. Path traversal, nonregular files and symlinks beneath the trusted home are rejected. Platforms without safe no-follow directory reads fail closed. On those platforms, the workspace list also cannot apply the metadata-based completed-to-idle override and retains its original derived process status. Reads are bounded snapshots, not transactions; incomplete concurrent writes report an error without automatic retries.

Runtime `/meta` remains unchanged: it reads the watched parent session metadata without a row argument. This increment adds no non-interactive workspace meta subcommand.

## Workspace session history

`/session <number>` in the ordinary workspace task list prints the selected row's context messages. A row with a real session id keeps the database retrieval path (`topsailai_retrieve_messages <session_id> --max-chars 1000`).

A row without a session id — a temporary session displayed as `(temp)` and stored under the reserved `topsailai` prefix — cannot be served by that database lookup. When such a row's control channel exists, the CLI instead sends exactly one `call_instruction` request with the payload `{"instruction": "ctx.history"}` over the row's Unix-domain control socket and prints the returned history text. The display marker is translated to the reserved `topsailai` file prefix before the socket path is composed, so the socket is `{TOPSAILAI_HOME}/workspace/task/topsailai.{pid}.session.sock`.

Preconditions and limits:

- The socket must already exist as a socket inode. A missing path, a regular file or a symlink at that path is not a channel.
- A socket file outlives its owner process, so a socket whose owner PID is not provably alive is not a channel either. A stale socket therefore never hides the single live owner of the same identity.
- A task row is served only through its parent session PID. A task row whose parent session PID is ambiguous is rejected instead of guessed.
- A literal `/session (temp)` argument resolves the single live `topsailai.{pid}.session.sock` in the task directory. Several live matching sockets are reported as ambiguous rather than guessed.
- An identifier that could escape the task directory (containing `/`, `\`, a NUL byte, `..`, or equal to `.`/`..`) is rejected before any path is composed.
- The control path returns the instruction's own formatted text, so `--max-chars` truncation does not apply to it.
- Returned text is printed with ANSI escape sequences and control characters stripped, so a remote process cannot recolor or clear the local terminal. Real newlines, tabs and indentation are preserved.

When no control channel exists, the previous message is kept unchanged: `[ERROR] No session ID available for this file.` for a selected row, and `[ERROR] No session ID available for session '(temp)'.` for the literal form. A rejected request, an invalid response and a transport failure each print one `[ERROR]` line carrying the classified error code. The request is never retried, because a duplicate instruction call can have real effects.

## Workspace process termination

Interactive `/kill 3` targets row 3 of the currently displayed ordinary workspace task list. Exactly one positive row number is required. Project, runtime, session, doc and managed-project views reject this command. Rows whose PID column is `-` are not eligible; PID 1 and the CLI's own PID are also rejected.

The interactive confirmation identifies the row, session and exact PID and warns that unsaved work may be lost. Enter `y` or `yes` to send SIGTERM; Enter, other answers, EOF or Ctrl+C cancel without signaling. The target is only the PID column, including a task child PID when selecting a task row, never the driver marker in Session Name or an inferred parent session PID. No process group or descendant traversal is performed. This interactive legacy path does not verify process-instance identity, so refresh stale lists before use.

Non-interactive termination uses a stricter contract:

```text
topsailai workspace kill SESSION (-g GENERATION | -p PID) [--graceful] [--json]
```

Exactly one selector is required. `-g/--generation` names one process by its immutable start token; `-p/--pid` names one process by its PID. Both are matched against the same verified candidates, so the authorization evidence is identical and only the matching key differs.

Obtain `SESSION` and its non-null `process_generation` from the same recent `topsailai workspace -f json` snapshot. The command examines every exact stdout row for that session, both ordinary session rows and task rows, ignores rows whose original process is authoritatively absent, and requires exactly one live process that still holds its matching stdout file. Because a team manager and each member agent share one session identity, several rows of that session can be live at once; the selector is what names one of them, so a member agent is terminated by passing its own generation or PID rather than its parent's. A bare session never authorizes termination. Stale generations, PID reuse, unavailable identity evidence, changed file ownership and multiple live instances fail without sending a signal.

The generation is the process start token in clock ticks, so processes started within the same tick share one generation. A manager and the members it spawns in the same instant therefore collide, and `-g` refuses that set as `multiple_live_instances` instead of guessing. A PID names exactly one process, so `-p` remains able to terminate a single agent in that case; this is the same reason `runtime stop -p` exists.

The command first checks whether guarded FIFO `/exit` delivery is available. If it is, the command uses it and does not signal. If it is unavailable and `--graceful` was not supplied, then on supported Linux systems the command opens a pidfd for the verified PID, revalidates its process identity, and submits exactly one SIGTERM through that bound handle. When the running interpreter does not expose the pidfd bindings, it re-verifies the process identity immediately before `os.kill` and reports `response.binding="identity_recheck"` instead of `"pidfd"`, so the weaker guarantee is visible rather than implied; that fallback keeps a residual PID-reuse race between the identity check and the signal. Authoritative identity evidence is still mandatory, so an unverifiable target fails closed. Success means the OS accepted the signal for that verified process instance; it does not confirm exit, stop descendants, retry, escalate to SIGKILL, or delete logs. JSON success reports `delivery_state="signal_sent"` and returns the verified generation in `response.generation`. Exit `2` is invalid syntax or selector, `3` is target/identity/generation rejection, `4` is signal submission failure, and `5` is an environment capability gap that retrying the same command cannot resolve. The failure `message` is derived from `error_code`, so a capability gap never reports a target-selection failure.

### Graceful-first shutdown

```text
topsailai workspace kill SESSION (-g GENERATION | -p PID) --graceful [--json]
```

Without `--graceful`, the command attempts the `/exit` message first so a waiting agent can leave on its own, then falls back to SIGTERM through the same verified target binding when the gate refuses or FIFO delivery fails. With `--graceful`, the command permits only `/exit`: the same refusal or delivery failure is returned and no signal is sent.

`/exit` is not a new command. It is one member of the exit spellings the agent already understands, and the agent's own input path turns it into a normal exit. Delivery reuses the existing FIFO transport, so the framing, endpoint identity check and process-group-safe timeout are the ones already in use.

Two independently observed facts must hold at the same moment before anything is delivered:

| Precondition | Meaning | Source |
|---|---|---|
| `session_status` is `idle` | No task currently holds the session lock | The existing `topsailai_session_status` command |
| `agent_status` is `input` | The process is alive and waiting for input | The same collector behind the workspace `status` column |

Neither fact implies the other. A session can be `idle` while its process is still running, and a process can be waiting for input while a task holds the session. Both are therefore read, and delivery happens only when both agree.

If either condition does not hold, or either cannot be observed, no `/exit` message is delivered. Automatic mode then attempts the existing identity-bound SIGTERM fallback and reports the graceful failure alongside the fallback result. Strict `--graceful` mode returns the graceful failure without signalling. An unknown state is never treated as satisfied: a `null` status, a missing record, or a collector error all refuse graceful delivery and take the fallback path.

Only the target row is queried, so one invocation runs at most one child process. Exactly one selector stays mandatory; the flag never relaxes the identity requirement, and a stale generation or an unknown PID is rejected before any state is observed.

JSON success reports `delivery_state="pipe_written"` with `response.graceful=true`, `response.message="/exit"`, `response.exit_confirmed=false`, and the observed `response.session_status` and `response.agent_status`. Delivery is not exit: a written line proves the bytes reached the pipe, not that the agent consumed them or terminated.

| Exit | Meaning |
|---|---|
| `0` | `/exit` was written, or the SIGTERM fallback was submitted |
| `2` | Invalid syntax or selector, including a missing selector or both selectors given |
| `3` | The verified SIGTERM fallback was refused or could not prove the target identity |
| `4` | The SIGTERM fallback failed during delivery |
| `5` | Environment capability gap that retrying the same command cannot resolve |

When fallback occurs, its JSON receipt reports `delivery_state="signal_sent"` if SIGTERM was submitted and includes the original graceful `error_code`, `message` and `exit_code` in `response.graceful_fallback`. A successful signal submission does not confirm process exit. If the SIGTERM fallback itself fails, the command reports that failure rather than a success receipt.

The interactive `/kill <number>` command accepts no flags, so it has no graceful variant.


## Current-request first-byte control shortcuts

Interactive runtime and session scopes accept this exact no-argument command:

| Command | Current-request operation |
|---------|---------------------------|
| `/control.fbt.force_retry` | Retry within the existing retry budget and backoff |

It sends `llm_control` with only the `operation`, omitting `target` and
`command_id`. The backend freezes the current target at admission; it may reject
an idle, completed or otherwise ineligible request. The first decoded stream
record closes the first-byte window, including a metadata-only record. The
command does not queue control for future requests. Runtime targets the watched
PID and refuses to send if that PID is unavailable; session retains its existing
session-selector behavior. `/control.hard_interrupt` remains the separate legacy
interrupt and is not an alias for this FBT operation.

The former `/control.fbt.hard_interrupt` shortcut was removed; use
`/control.hard_interrupt` for an interrupt.

Extra arguments are not accepted. For stable-ID retransmission or explicit
targets, use the generic `/control llm_control` JSON form instead.

These interactive aliases are not supported by non-interactive runtime instruction
parsing. Use the existing structured equivalent (replace selectors as needed):

```text
topsailai runtime control hard_interrupt -s SESSION -p PID
topsailai runtime control llm_control -s SESSION -p PID -a '{"operation":"force_retry"}'
```

## Workspace resume

```text
topsailai workspace resume -s SESSION [-d DRIVER] [-m raw|dtach|tmux] [-b|--background] [--json]
```

`-s` / `--session` identifies one literal persisted session, never a row number,
prefix, newest session, or process PID. The command uses the recorded absolute
workspace and defaults to `topsailai_agent_chats`, preserving the session identity.
Use `-d` / `--driver` to select one of `topsailai_agent_chats`,
`topsailai_agent_plan_tasks`, or `ai-team-flow-dev`; an explicit driver overrides
the default. Resume driver selection does not use `ai_agent_driver` or
`TOPSAILAI_AGENT_DRIVER`.
Missing records fail with 3; unavailable or ambiguous lookup, invalid workspace,
and live or unverifiable processes fail with 4. No directory is created and
there is no fallback to the current directory.

Foreground is the default, with `dtach` as the default mode. `-m raw` waits for
the driver and propagates its exit status; terminal wrappers can detach before
the agent finishes. `-b` defaults to headless raw, closes stdin, and reuses the
workspace-agent supervisor, rotating log, active lease, and expiry cleanup.
An explicit `-m raw|tmux|dtach` with `-b` selects that mechanism and fails with
4 when it is unavailable; there is no silent fallback. Repeated identical
options are accepted; conflicting options, extra positionals, abbreviations, PID and confirmation options are rejected.

Background success means submitted, not ready or completed. Plain output includes
the actual launcher PID and a private per-attempt log path; repeated resumes do
not overwrite earlier diagnostics. With `--json`, stdout contains exactly one
receipt and ordinary resume and child output is redirected to stderr; the
receipt's `response` contains the established workspace, mode, driver, background
flag, launcher PID, log path, startup-confirmation state, and observed child status.
Inspect the printed or reported log path or workspace task list; there is no
terminal reattachment promise. Spawn or early-exit failure is 5, unresolved
process custody is 6, and confirmed cancellation is 130.

Session lookup runs once. All relevant session stdout candidates are checked,
and workspace/liveness are checked again before launch. These local checks do
not provide a runtime lock: concurrent external starts and PID reuse remain
possible. Task storage must be trusted and available; permission and I/O errors
are not interpreted as an idle session. Interactive `/resume` and `project resume` use chats by default, accept the same built-in `-d/--driver` choices, and retain their boolean/refusal behavior.

### Startup confirmation

A launcher exit status only reports what the wrapper did, so it cannot prove the
resumed agent is running: `dtach` and `tmux` exit as soon as they have detached,
and a background submission only proves delivery. The resumed process therefore
has to prove itself on the control channel it publishes.

After a launch that returned `0`, the command probes the session's control
channel every `0.2` seconds for up to `7` seconds. A heartbeat answer confirms the
startup and reports the answering PID in `startup_pid` with
`startup_reason: heartbeat_answered`. The answering identity is deliberately not
compared with the PID in the socket filename, because a channel that answers
proves the session is in use even when its owner runs in a sibling container.

Only PIDs that appeared after the launch are probed. The pre-launch stdout
snapshot is the baseline, so a leftover socket or stdout file from an earlier run
is never mistaken for the process this resume started. Both the stdout file and
the socket file are inspected, because either one may be published first.

A foreground `raw` resume is the one exception: the agent itself is the child, so
its exit status already reports the completed run and no channel survives it.
That case reports `startup_reason: foreground_raw_exited`.

When no channel answers inside the window, the resume is not confirmed and
returns 4 with `startup_reason: heartbeat_unreachable`. A launch that already
failed keeps its own status (5, 6, or 130) instead of being reported as an
unconfirmed startup.

The window is configurable through `TOPSAILAI_CLI_RESUME_CONFIRM_SECONDS`. The
default is `7` seconds and `7` is also the enforced minimum: a smaller configured
value is raised to `7` seconds with a warning, because a shorter window would
report a healthy but slow startup as unreachable. An unset, non-numeric, or
non-positive value falls back to the default. The value is read when the
confirmation starts, so it applies to the current run without restarting
anything. An explicit `timeout` argument passed by a caller takes precedence over
the environment variable.

### Leftover cleanup

A confirmed resume also removes the session's own invalid stdout leftovers. The
resume already proved every stdout candidate of that session idle, so those
candidates are exactly the files it validated. Each candidate is re-proven
immediately before removal: the control channel is consulted first, then the
process table, then the open-descriptor check. A session that answers a heartbeat
is never removed, even when the local process table cannot see its owner because
it runs in a sibling container that shares this filesystem. Cleanup is scoped to
the resumed session and runs only after the startup was confirmed; a cleanup
problem is reported as a warning and never changes the resume result. Every
removal prints `[INFO] Deleted invalid session stdout: <path>`, and the `--json`
receipt reports the removed paths in `cleaned_stdout`.
