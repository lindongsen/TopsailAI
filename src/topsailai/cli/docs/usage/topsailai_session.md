---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
---

# topsailai session

Inspect and update one session without entering session scope.

## Purpose

Session scope is a stateful interactive context: it remembers the current
session, loads its own readline history, and changes the prompt. A one-shot
subcommand cannot enter it, so this subcommand provides the stateless
equivalents of the session-scope commands.

The boundary with `topsailai runtime` is deliberate:

- `topsailai runtime` acts on a **live** session: send, btw, control, logs.
- `topsailai session` reads and updates the session's **stored record**.

Operations that already exist under `topsailai runtime` are not duplicated
here.

## Invocation

```bash
topsailai session <ACTION> [OPTIONS]
```

A bare `topsailai session` and `topsailai session --help` both print the help
and exit with status 0.

## Actions

| Action | Description |
|--------|-------------|
| `info <SESSION_ID> [<SESSION_ID> ...]` | Show one session's detail, or several sessions' detail in one call. One identifier uses the single-session renderer; two or more use the batch renderer. |
| `list [OPTIONS]` | List stored sessions from the session database. |
| `status <SESSION_ID>` | Report the lock-based `idle` or `processing` state of one session. |
| `history <SESSION_ID> [--max-chars N] [--json]` | Print the stored context messages of one session. |
| `search <SESSION_ID> <KEYWORD>` | Search one session's context by keyword. |
| `input-history [OPTIONS]` | Query the JSONL input history stored in `TOPSAILAI_HOME`. |
| `add-msg <SESSION_ID> -m <TEXT>` | Append one persistent user-to-agent message to a session. |
| `clear-opening-context <SESSION_ID>` | Delete the leading contiguous startup-observation messages of a session. |
| `delete <SESSION_ID> <PID>` | Delete exactly one invalid session stdout file. |

### `info`

```bash
topsailai session info 20261107021807
topsailai session info 20261107021807 20261106093012 --json
topsailai session info 20261107021807 --include-runtime
```

Options: `--json`, `--include-runtime`, `--no-color`, `--db-conn <string>`, `--home <path>`.

`--include-runtime` fetches live runtime data for a running session and selects
JSON output by itself; see [`topsailai_session_info`](topsailai_session_info.md).

`info` runs its renderer as a child command (`topsailai_session_info` for one
identifier, `topsailai_sessions_info` for several) and returns that child's exit
status. A compiled build ships each top-level script as a standalone executable
that cannot be imported, so the renderer is never called in-process.

### `list`

```bash
topsailai session list --limit 20
topsailai session list --has-project --sort desc --json
topsailai session list --included-categories agent,chat
topsailai session list --excluded-categories agent_driver
topsailai session list --excluded-categories agent_driver,agent --limit 5
```

Options: `--json`, `--no-color`, `--has-project`, `--category <name>`,
`--included-categories <names>`, `--excluded-categories <names>`, `--limit <N>`,
`--offset <N>`, `--sort asc|desc`, `--db-conn <string>`.

`--category` accepts exactly one value made of lowercase letters, digits, and
underscores, or an empty value for uncategorized sessions; a repeated option or
any other character is rejected with exit code `2`.

`--included-categories` and `--excluded-categories` accept comma-separated names
and may be repeated; an empty value selects or excludes uncategorized sessions,
and an invalid name is rejected with exit code `1`. Both are applied in the
database, so `--offset` and `--limit` select a page of surviving rows. See
`ai_list_sessions.md` for the full semantics.

### `status`

```bash
topsailai session status 20261107021807
topsailai session status 20261107021807 --json
```

Options: `--json`.

`status` and `info` answer different questions and may disagree:

- `status` reads the **session lock**. It reports whether a task currently
  holds the session, as `idle` or `processing`.
- `info` reports **process liveness** derived from the session stdout file and
  the owning process.

A session can be `idle` while a process still exists, or `processing` while no
stdout file is present. Use `status` for "is a task running" and `info` for
"what is this session".

### `history`

```bash
topsailai session history 20261107021807
topsailai session history 20261107021807 --max-chars 200
topsailai session history 20261107021807 --json
```

Options: `--max-chars <N>`, `--json`, `--db-conn <string>`.

`--max-chars` keeps one meaning in both modes: each message `content` is
limited to N characters and an ellipsis is appended when truncation happens.
In `--json` mode the limit is applied to the message objects before they are
serialized, so a machine consumer sees exactly the truncation a human sees.

A session with no stored messages is an empty array with `message_count` `0`,
not an error. A session that does not exist is a different outcome: it exits
with status `3` and reports `session_not_found`, because an absent session and
an empty one both retrieve zero messages and would otherwise be
indistinguishable.

### `search`

```bash
topsailai session search 20261107021807 timeout
```

This invokes the registered `/ctx.search` instruction, which runs one agent
turn. It is not a read-only database query.

### `input-history`

```bash
topsailai session input-history
topsailai session input-history --session 20261107021807 --json
topsailai session input-history --keyword timeout --limit 20
```

Options: `--session <SESSION_ID>`, `--keyword <TEXT>`, `--limit <N>`,
`--offset <N>`, `--json`, `--home <path>`.

Reads `{TOPSAILAI_HOME}/.input_history.jsonl` line by line and returns the
matching entries **newest first**. `--session` matches the recorded
`session_id` exactly; `--keyword` matches `text` case-insensitively; `--offset`
skips the newest N matches and `--limit` caps the returned matches, so the
window is selected after filtering.

The default limit is **1000**. It is a query limit, not the core
`TOPSAILAI_HISTORY_LOAD_MAX_ENTRIES` loading default (100), which this action
does not use. A missing history file is an empty result with exit status `0`,
not an error.

### `add-msg`

```bash
topsailai session add-msg 20261107021807 -m 'please retry'
topsailai session add-msg 20261107021807 -m 'please retry' --json
```

Options: `-m/--message <TEXT>` (required), `--json`.

The message is persistent and is delivered on the session's next agent run. An
empty or whitespace-only message is rejected as a usage error.

### `clear-opening-context`

```bash
topsailai session clear-opening-context 20261107021807
topsailai session clear-opening-context 20261107021807 --json
```

Options: `--json`.

Deletes the leading contiguous startup-observation messages of one session so a
resumed launch injects its context once instead of duplicating it. The span is
recomputed on the persisted rows and is trimmed at the first tool-result row, so
a later user-role tool observation that became contiguous after a summary is
never removed. A session with no opening observation, or a second call, removes
zero rows and still succeeds.

### `delete`

```bash
topsailai session delete 20261107021807 2175537
topsailai session delete '(temp)' 2175537 --json
```

Options: `--json`, `--home <path>`.

`delete` removes exactly one file:

```text
{TOPSAILAI_HOME}/workspace/task/{session_id}.{pid}.session.stdout
```

The session ID and PID together identify the target, so a different PID of the
same session and a different session with the same PID are both untouched.

The file is deleted **only** when it is provably invalid:

1. The file exists.
2. The owning process is proven dead.
3. No process holds the file open.

Liveness is checked in this order:

1. **Control-channel heartbeat (first priority).** When
   `{session_id}.{pid}.session.sock` exists, a bounded `heartbeat` request is
   sent with a 3-second timeout. Any correlated `ok` reply proves the session is
   running and the deletion is refused with `target_alive`. The reply payload is
   deliberately not inspected: the answering process may live in a sibling
   container whose PID namespace differs from the one recorded in the filename,
   so a session that answers is alive even when its recorded PID differs. This
   is the only probe that sees a session running in a sibling container that
   shares the same filesystem, because the local process table cannot observe
   that owner.
2. **Process table.** When the socket is absent, the heartbeat times out, or
   the endpoint is refused, the process-table probe decides instead.

A live owner is refused. An owner whose state cannot be verified is also
refused, because "cannot prove it is gone" is not "it is gone". A refused
connection (`ECONNREFUSED`) proves the listener is gone and falls through to the
process-table probe rather than being treated as a live session.

Related `stderr`, `pipe` and `inject` files are **not** deleted. They are
reported as `remaining_related_files` and left to the existing orphan cleanup.

Every successful deletion is logged with the removed path. In `--json` mode the
log goes to stderr so stdout stays machine-parseable.

For a temporary session, pass the display sentinel `(temp)`; it is translated to
the on-disk prefix `topsailai`.

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `TOPSAILAI_CLI_INPUT_HISTORY_LIMIT` | `1000` | Default maximum number of entries `topsailai session input-history` returns. Unset or empty selects `1000`; a non-empty value that is not a positive integer logs one warning to stderr and selects `1000`. An explicit `--limit` overrides it. |

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success. |
| 1 | `history` only: the stored messages could not be read, or the retrieval command returned an unusable document. `clear-opening-context` only: the opening observation could not be cleared. |
| 2 | Usage error: unknown action, missing or invalid argument, conflicting repeated option, empty message, non-positive `input-history` limit or negative offset. |
| 3 | `history` only: the session does not exist (`session_not_found`). `delete` only: the target is not a deletable invalid stdout (`target_not_found`, `target_alive`, `target_identity_unavailable`, `file_in_use`). |
| 4 | `delete` only: the file exists and is invalid, but removal failed. |
| 127 | A required child command is not installed. |

## JSON output

`info`, `list`, `status`, `history`, `input-history`, `add-msg`, `clear-opening-context` and `delete` accept `--json`.

`delete` and `status` emit one JSON object:

```json
{
  "ok": true,
  "exit_code": 0,
  "action": "delete",
  "session_id": "20261107021807",
  "pid": 2175537,
  "path": "/root/.topsailai/workspace/task/20261107021807.2175537.session.stdout",
  "error_code": null,
  "message": null,
  "remaining_related_files": []
}
```

A refusal sets `ok` to `false` and fills `error_code` and `message`.

`history` emits one JSON object whose `messages` is the stored message array:

```json
{
  "ok": true,
  "exit_code": 0,
  "action": "history",
  "session_id": "20261107021807",
  "message_count": 2,
  "messages": [
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": "hi"}
  ],
  "error_code": null,
  "message": null
}
```

A failed read keeps stdout a single parseable object: `ok` is `false`,
`messages` and `message_count` are `null`, and `error_code` is
`history_unavailable` or `command_missing`. A child diagnostic is never mixed
into stdout.

A session that does not exist is reported as its own outcome, not as an empty
history: `ok` is `false`, `error_code` is `session_not_found`, and the exit
status is `3`. An existing session with no stored messages stays a successful
read with `ok` true, an empty `messages` array, and `message_count` `0`, so a
caller can always tell "this session is empty" from "this session was never
created".

`input-history` emits one JSON object whose `entries` is the matching entry array,
newest first:

```json
{
  "ok": true,
  "exit_code": 0,
  "action": "input-history",
  "session_id": "20261107021807",
  "keyword": null,
  "limit": 1000,
  "offset": 0,
  "entry_count": 1,
  "entries": [
    {"ts": "2026-12-21T14:34:00+0800", "session_id": "20261107021807", "text": "yes"}
  ],
  "error_code": null,
  "message": null
}
```

`limit` reports the effective limit after the environment variable and
`--limit` are resolved, so a caller can see which limit produced `entry_count`.

## Relationship to session scope

| Session-scope command | Non-interactive equivalent |
|---|---|
| `/ctx.history` | `topsailai session history <id>` |
| `/ctx.search` | `topsailai session search <id> <keyword>` |
| `/ctx.add_msg` | `topsailai session add-msg <id> -m <text>` |
| `/send` | `topsailai runtime send` |
| `/ctx.btw` | `topsailai runtime btw` |
| `/control`, `/control.*` | `topsailai runtime control <action>` |
| `/cd` | none; entering a scope is interactive only |

`/git.status`, `/git.diff` and `/git {args}` have no non-interactive
equivalent here by design.

## Notes

- `search` runs one agent turn and therefore needs a usable session; it is not
  a pure read.
- `history` runs as a child process because the backing script changes its
  working directory while importing and resolves its default database relative
  to that directory.
- `info` runs as a child process for a different reason: a compiled build ships
  each top-level script as a standalone executable, so importing one script from
  another raises `ModuleNotFoundError`. Shared renderers therefore live in the
  `cli_topsailai` package, and script-to-script calls go through the installed
  command.
- `delete` is a filesystem operation on the task directory. It is not a
  security boundary against a hostile task directory or other local users.
- `input-history` reads the JSONL file streaming and keeps only the requested
  window, so its cost does not grow with the file size. It does not use the core
  `TOPSAILAI_HISTORY_LOAD_MAX_ENTRIES` loading default (100); the query default
  is `1000` from `TOPSAILAI_CLI_INPUT_HISTORY_LIMIT`.
