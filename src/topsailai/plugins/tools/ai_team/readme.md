# AI Team Management System

## Overview

The AI Team Management System is a framework for creating and managing AI agent teams. It provides a structured way to organize AI agents with different expertise and allows them to collaborate on tasks through chat and agent interfaces.

## Project Structure

```text
plugins/tools/ai_team/
├── bin/
│   └── topsailai_agent_team      # The launcher this project owns
├── plugin_ai_team/
│   ├── ai_team_tool.py           # Plugin entry point and tool registration
│   └── ai_team_utils/            # Task pool registry and operators
├── template/                     # Starter templates for new teams and members
│   ├── README.md                 # Template conceptual model and usage guide
│   ├── member.values             # Member-dimension supplementary context prompt
│   ├── member.member             # Member-dimension identity/capability prompt
│   ├── member.agent              # Agent-dimension launcher for autonomous tasks
│   └── member.chat               # Agent-dimension launcher for interactive chat
├── docs/
│   └── Environment_Variables.md  # Environment variable reference
├── tests/
│   ├── conftest.py               # Shared import-path bootstrap
│   ├── fixtures/team_test/       # Test team used by the BDD suites
│   ├── test_ai_team_tool.py      # Plugin and entry-point tests
│   ├── test_ai_team_task_pool.py # Task pool tests
│   ├── test_ai_team_cancel_acceptance.py
│   ├── test_subagent_stop_acceptance.py
│   ├── test_bdd_support.py
│   ├── test_team_test_environment.py
│   └── bdd/
│       ├── features/             # Gherkin scenarios
│       ├── support/              # Mock LLM server and CLI drivers
│       ├── test_team_conversation.py
│       └── test_team_live_message_layers.py
├── Makefile                      # Workspace test entry point
├── issues/                       # Issue records
├── LEARN.md                      # Agent-discovered pitfalls
└── readme.md                     # This file
```

This workspace is an independent project. It owns the launcher: the real script is
`bin/topsailai_agent_team` here, and the framework's `src/topsailai/bin/topsailai_agent_team`
is a relative symlink pointing back into this workspace. The framework keeps only the
entry name on `PATH`; the behaviour, the plugin package it loads, and the teams it
resolves all belong to this project, so the plugin can be developed, tested, and
released on its own without the framework owning any of its logic.

The direction of the link matters. Because the real file lives here, the launcher's own
folder is this workspace's `bin/`, so a team placed beside it is found without any
configuration, and the tests exercise the same file a user runs instead of a copy. The
symlink target is relative, so it resolves in any checkout. A team is started through the
launcher directly or through a per-team symlink (see
[Quick Launch Through a Symlink](#quick-launch-through-a-symlink)).

Deployment teams live outside the repository, in `{TOPSAILAI_HOME}/teams/`. A team
name is resolved from the launcher's own folder first and then from that folder, so
a checkout-local team still wins over a deployed one with the same name.

## Two Dimensions of a Team Member

A team member has two independent dimensions:

- **Agent dimension** — the runtime working environment that executes the member. This is configured through `TOPSAILAI_*` environment variables inside `.agent` and `.chat` launchers, or in a sibling `<member-id>.env` file that the launcher sources. The member (the LLM itself) does not need to understand or care about these details.
- **Member dimension** — the identity, capabilities, and supplementary context of the LLM. This is expressed as prompts inside `.member` and `.values` files.

See `template/README.md` for the full conceptual model and a complete list of environment variables.

### Member Tool Set Belongs To The Member

The manager's tool configuration is not the member's. The plugin builds each member's
environment and then the member's own launcher sources `<member-id>.env`, so the member
file is the last word on that member's tools.

- `TOPSAILAI_ENABLED_TOOLS` and `ENABLED_TOOLS` are cleared for the member, so a manager
  allowlist does not leak down.
- `TOPSAILAI_DISABLED_TOOLS` is set to exactly `ai_team`, which keeps the recursion guard:
  a delegated member cannot invoke this plugin again. The manager's own denylist is
  deliberately **not** carried over, and the legacy `DISABLED_TOOLS` is cleared.
- Consequence: a manager that disables a tool for itself (for example `cmd_tool`, because
  the manager is a router and must not run shell commands) does not disable it for its
  members. A member that needs that tool enables it in its own `.env`, and a member that
  must not have it leaves it out or lists it in its own `TOPSAILAI_DISABLED_TOOLS`.
- A member that needs its own exclusions must write the prefixed name, because core reads
  `TOPSAILAI_DISABLED_TOOLS or DISABLED_TOOLS` and the plugin always sets the prefixed one.
  A member `.env` that writes only the legacy `DISABLED_TOOLS` is silently ignored. Keep
  `ai_team` in the member's value, or the member regains recursive delegation.

## How to Create a Team

### 1. Create a Team Directory
Create a new folder for your team within the workspace:
```bash
mkdir -p "${TOPSAILAI_HOME}/teams/your_team_name"
```

### 2. Copy the Templates
The easiest way to start is to copy the templates from this workspace's `template/` folder:

```bash
cd "${TOPSAILAI_HOME}/teams"
mkdir -p your_team_name
cp <plugin-workspace>/template/member.values your_team_name/alice.values
cp <plugin-workspace>/template/member.member your_team_name/alice.member
cp <plugin-workspace>/template/member.agent your_team_name/alice.agent
cp <plugin-workspace>/template/member.chat your_team_name/alice.chat
chmod +x your_team_name/alice.agent your_team_name/alice.chat
```

Rename `alice` to your member id and `your_team_name` to your team directory name.

### 3. Customize the Files

Each team member consists of four files, plus one optional file:

| File | Dimension | Purpose |
|------|-----------|---------|
| `<member-id>.values` | Member | Supplementary context prompt (background, conventions, domain knowledge, references) |
| `<member-id>.member` | Member | Identity/capability prompt (who am I, what can I do, working style, scheduling hints) |
| `<member-id>.agent` | Agent | Executable launcher for autonomous task execution |
| `<member-id>.chat` | Agent | Executable launcher for interactive chat |
| `<member-id>.env` | Agent | Optional. Holds the launcher's environment variables when the recommended `.env` layout is used. |

Edit the prompts in `.values` and `.member` to describe the member. Edit `.agent` and `.chat` to set the runtime environment, especially `OPENAI_MODEL` and any `TOPSAILAI_*` variables. A member may also have an optional `<member-id>.env` file that holds those variables instead of the launcher; see [Recommended: Keep Configuration in a Sibling `.env` File](#recommended-keep-configuration-in-a-sibling-env-file).

Example member prompt (`team_infra/ds-001.member`):
```markdown
A programmer who has deep expertise in the field of infrastructure.
Technical personnel familiar with k8s possess profound insights into cloud-native architecture.
```

### 4. Agent Scripts
Agent scripts are bash scripts that call the `team_agent` command with appropriate parameters:
```bash
#!/bin/bash
# Author: DawsonLin
# Email: lin_dongsen@126.com
# Created: 2026-01-20
# Purpose:

OPENAI_MODEL="DeepSeek-V3.1" team_agent "$@"
```

#### Recommended: Keep Configuration in a Sibling `.env` File

Inline assignments work, but they mix configuration into the launcher and make a member's
runtime settings hard to find. The recommended layout keeps the launcher generic and puts
every variable in a sibling `<member-id>.env` file:

```bash
#!/bin/bash
# Author: DawsonLin
# Email: lin_dongsen@126.com
# Created: 2026-01-20
# Purpose:
# trap "trap - SIGTERM && kill -- -$$" SIGINT SIGTERM EXIT

# Load member environment variables from <member-id>.env in the same folder.
_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -a
# shellcheck source=<member-id>.env
source "${_SCRIPT_DIR}/<member-id>.env"
set +a

team_agent "$@"
```

The matching `<member-id>.env` holds the variables as plain `KEY=value` lines:

```bash
# Environment variables for <member-id> member
TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT=300
TOPSAILAI_USE_TOOL_CALLS=1
OPENAI_API_BASE=<provider-base-url>
OPENAI_MODEL=gpt-6.1-sol
```

`set -a` exports every assignment made while sourcing, so the `.env` file needs no `export`
keyword. The launcher resolves its own directory, so it works from any working directory.
`team_dev` uses this layout for all of its members.

### 5. Chat Scripts
Chat scripts are similar to agent scripts but call `team_chat`:
```bash
#!/bin/bash
# Author: DawsonLin
# Email: lin_dongsen@126.com
# Created: 2026-01-20
# Purpose:

OPENAI_MODEL="DeepSeek-V3.1" team_chat "$@"
```

## Plugin System

The system includes a plugin architecture under this workspace's `plugin_ai_team/` folder. The main plugin `ai-team-4-topsailai` provides:
- Team management functionality
- Session-based message retrieval
- Task coordination between agents
- Final answer saving to sessions

## Core Features

### Chat Functionality
1. **Retrieve messages by session** - Maintains conversation context
2. **Save answers to session** - Persists results for future reference

### Agent Functionality
1. **Retrieve messages by session** - Access previous conversation context
2. **AI Team manager coordination** - Coordinates between team members
3. **Save final answers to session** - When tasks are completed, results are stored

`call_agent(member_id, task, timeout_seconds=0)` accepts a finite numeric timeout in seconds. A positive timeout below 86400 seconds is raised to 86400 seconds, values at or above 86400 are used without an upper limit, and zero or negative values wait indefinitely. Invalid or non-finite values return `status: invalid_request` without launching a member.

### Task-Pool Session-Message Persistence

`TOPSAILAI_TEAM_TASK_POOL_SESSION_MESSAGE_PERSIST` is on by default (`1`). When it is `1`, a task-pool member agent's task message and its final answer are written into the session record as before. When it is `0`, those two messages are kept out of the session record; the member still reports its answer through its result file, so nothing is lost. The manager forwards the value to every member it starts, and a member's own `.env` may override it. The manager's own record of the dispatch and of the member result is written by the manager's loop and is not affected by this switch.

### Parallel Agent Calls

When `TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED=1`, the plugin exposes `call_agents(requests, timeout_seconds=0)` for bounded concurrent autonomous work and removes `call_agent` from `TOOLS`. Parallel invocation is opt-in: when disabled or unset, only `call_agent(member_id, task)` is exposed and `call_agents` is omitted. The underlying Python functions remain available for internal compatibility, but the LLM-facing tools are mutually exclusive.

`requests` may be a list or a JSON-array string. Each item requires `member_id` and `task`, and may include a unique `request_id` plus an item-specific `timeout_seconds`. Duplicate member ids are allowed. Results are returned in input order and include `index`, `request_id`, `member_name`, `status`, `result`, `error`, and elapsed time. One failed or timed-out item does not cancel the remaining items.

Example request value:

```json
[
  {"request_id": "design", "member_id": "architect", "task": "Design the interface"},
  {"request_id": "review", "member_id": "reviewer", "task": "Review the constraints", "timeout_seconds": 600}
]
```

Batch statuses are `completed`, `completed_with_errors`, `failed`, and `invalid_request`. Item statuses are `succeeded`, `invalid_member`, `invalid_request`, `failed`, and `timed_out`.

### Parallel Agent Environment Variables

`TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED` (default `0`) selects the mutually exclusive agent tool exposed in `TOOLS`: `call_agents` when enabled, otherwise `call_agent`. `TOPSAILAI_TEAM_PARALLEL_AGENTS_MAX_CONCURRENCY` (default `4`, hard limit `16`) controls concurrency when the batch tool is enabled. Concurrency is intentionally controlled only by environment configuration, not by a tool argument.

### Async Task Pool

When `TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED=1`, the plugin exposes one factory tool, `operate_task_pool(action, ...)`, which submits member tasks to a background pool and lets the manager keep working while they run. Enabling the pool makes it the only launch entry point: `call_agent` and `call_agents` are removed from `TOOLS` regardless of `TOPSAILAI_TEAM_PARALLEL_AGENTS_ENABLED`, because two launch paths would let the model pick the blocking one, which cannot observe the inject file and therefore stays deaf to operator messages for the whole member run. The underlying Python functions remain available for internal compatibility.

The tool has seven actions:

| Action | Blocks | Parameters | Purpose |
|---|---|---|---|
| `submit` | no | `requests`, `timeout_seconds` (optional) | Submit one or many tasks, return their ids immediately |
| `wait` | yes | `timeout_seconds` (optional), `task_ids` (tolerated, ignored) | Block until a new message arrives or a hard interrupt is requested |
| `status` | no | `task_ids` (omit or empty to list retained tasks), `offset`, `limit`, `state` | Cheap poll: state plus a short result preview, paged and filterable |
| `detail` | no | `task_id` | One bounded full record: original task, result, error, timestamps, member identity |
| `cancel` | no | `task_ids` (required) | Stop the member process group of one or many tasks |
| `btw` | no | `task_id`, `message` | Leave a message for a task that is still running |
| `list_members` | no | none | List the member names `submit` accepts |

`member_id` inside a `submit` request is a member name such as `ds-dev`, or a path to a `.member` file. A bare name resolves against the team folder. `list_members` exists so a caller that receives an unresolvable member name can discover the valid ones instead of guessing again.

`requests` uses the same shape as `call_agents`. Each submitted task returns a `task_id`; that id is the tool result, so the call is paired normally. The task's own result never travels as a tool result: it is written to the Agent2LLM inject file and arrives as a user-role observation at the start of a later turn.

The intended sequence is submit, then wait, then read the injected message, then submit again if needed. `wait` breaks on any new message, not only on task completion, so an operator `/ctx.btw` also releases it. It never consumes the inject file, because consumption belongs to the loop's injection step.

Task detail lives in a process-scoped in-memory registry, because the task temp file is deleted when the member run ends and the inject file is cleared after it is consumed. `status` and `detail` are the only ways to read a finished task's original text and result. An id that was never submitted, or one evicted by the record cap, reports `unknown` rather than an error.

`status` pages its listing so one poll cannot flood the context: `offset` defaults to `0`, `limit` defaults to `20`, and `limit=0` means no limit. `state` keeps only tasks in that state. When `task_ids` and `state` are both omitted, running and queued tasks are listed first, each group in submission order, oldest first; explicit `task_ids` keep the order the caller named. The answer carries `count` (tasks in this page), `total` (matches before the page was cut), `offset`, `limit`, and `has_more`, plus a `note` on the listing path that says how many were shown of how many and how to continue.

`detail` bounds every field with a head/tail truncation and marks the field `truncated: true` when it was cut, so a large task cannot exhaust the context budget.

`cancel` stops the member's whole process group, not just the direct child, because a member agent may spawn its own children. It sends `SIGTERM` first and escalates to `SIGKILL` after a two-second grace period, so a member that ignores the polite signal cannot keep a worker blocked. The group is the unit that must be gone: a direct child that exits while a grandchild survives is escalated to `SIGKILL`, so no orphan is left behind. `task_ids` is required: an omitted value would stop unrelated work, so there is no "cancel everything" form. Each task reports one `outcome`: `signalled` (SIGTERM and the group exited), `killed` (ignored SIGTERM, got SIGKILL), `not_running` (no process published for that id), `already_exited`, `already_finished` (already final, left untouched so a repeated cancel is idempotent), `unknown` (never submitted or evicted), or `error` (signalling that one id raised; the remaining ids are still processed).

A task cancelled while still `queued` is finished immediately, because no process exists to signal and waiting for a worker would leave it queued behind a saturated pool. A task cancelled while `running` reports `state=cancelled` once its worker observes the stop, so poll `status` or `wait` for the completion message. The cancel request is recorded before the signal, which is what lets the worker report `cancelled` instead of a plain `failed` for the non-zero exit. A cancelled task still delivers exactly one completion message, so a caller blocked in `wait` is released.

`btw` delivers a message to a member that is still working, so the manager can add a late instruction without cancelling and resubmitting. It is accepted only while the task is `running` and its member control channel is published: a `queued` task has no member process yet, and a finished one has already stopped listening. A task whose worker has not yet observed the member's exit still looks `running` in the registry, so the published socket is what keeps a message from being sent to a channel nobody serves. A refused call sends nothing and reports `not_running` with a note naming the reason, or `unknown` for an id that was never submitted.

The message travels over the member's control channel, not through a file. The core already exposes both halves: the `call_instruction` control action invokes a registered `/` instruction inside the target agent process, and `/ctx.btw` appends a user-role observation directly to that agent's live ReAct context. So a btw is one acknowledged control request carrying `{"instruction": "ctx.btw", "args": [message]}`, and the member sees the text on its next turn without waiting for anything to be polled. The manager's own inject file is untouched, because that file is how a task result reaches the manager.

The member's socket is `{session_id}.{pid}.session.sock`, where `pid` is the member python process. The member runs as `bash` then `uv run` then `python`, so the manager never learns that pid directly. The process group supplies the link: the member is launched with `start_new_session=True`, which makes the bash child a group leader, and every descendant inherits that group id, so a candidate socket belongs to the member exactly when its pid is in the captured group. Matching on the group rather than on the newest file keeps the answer exact when several pool tasks run at once.

Because the request is synchronous and acknowledged, `ok` means the message really entered the member's context, and no sequence number is needed to order messages. The reply text is checked rather than trusted blindly: the control handler reports `ok` whenever the instruction merely ran, while `/ctx.btw` answers `no active agent, cannot add Agent2LLM message` when the member has no live agent, so that reply is reported as `failed` instead of as delivered.

### Task and Wait Timeouts

Both timeouts are tool arguments, not environment variables, and both default to unbounded.

`submit` accepts `timeout_seconds` as a batch default, and each request may override it with its own `timeout_seconds`. The default is `0`, which means the member process is awaited with no deadline and runs until it exits on its own. A positive value is used as given once it reaches the floor described below: the member's whole process group is stopped when it elapses and the task reports `state=timed_out`. A negative value, or a non-finite value such as `NaN` or `inf`, returns `status: invalid_request` without launching any member.

The pool applies the same `call_agent` minimum: any positive timeout below 86400 seconds is raised to 86400, so `timeout_seconds=600` really means one day. The floor exists because a member agent routinely needs longer than a few minutes, and a short bound would stop a healthy run and report a timeout the operator never intended. Zero and negative values are untouched, so an unbounded task stays unbounded. The batch default and a per-request override both pass through the same floor, so a caller cannot get a different timeout by choosing a different entry point.

`wait` blocks until a wake condition is observed and has no deadline by default, because a member task may legitimately run for minutes. `timeout_seconds` is an optional diagnostic bound, not a production timeout: when it elapses the call returns `{"status": "woke", "reason": "deadline"}` without consuming the inject file, and omitting the argument restores the unbounded wait.

`wait` also accepts `task_ids` and ignores it. A caller naturally passes the ids it just submitted, and rejecting them would fail a reasonable call for no benefit. The ids never become a wake condition: the inject file is the one transport a task result and an operator `/ctx.btw` share, so honouring the ids would either duplicate that signal or narrow it and go deaf to a human message.

A member's own `TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT` is unrelated to these values. It bounds how long the member waits for the first byte of a model response, not how long the member task may run.

### Async Task Pool Environment Variables

`TOPSAILAI_TEAM_ASYNC_AGENTS_ENABLED` (default `0`) exports `operate_task_pool` when enabled. `TOPSAILAI_TEAM_ASYNC_MAX_CONCURRENCY` (default `4`) bounds concurrent member runs. `TOPSAILAI_TEAM_ASYNC_WAIT_POLL_SECONDS` (default `0.2`) sets the wait poll interval. `TOPSAILAI_TEAM_ASYNC_MAX_RECORDS` (default `17`) caps retained registry records, evicting only terminal ones. `TOPSAILAI_TEAM_ASYNC_DETAIL_MAX_CHARS` (default `8000`) bounds each `detail` field.

See [docs/Environment_Variables.md](./docs/Environment_Variables.md) for the complete plugin environment-variable reference.

## Usage Examples

### Quick Launch Through a Symlink

The launcher is `topsailai_agent_team`. It infers the team from the suffix after the
last dot in the name it was invoked as, so a symlink named `<anything>.<team>` selects
`<team>` and needs no team argument at all. Every argument is then forwarded to the
team process, which is what makes the symlink a complete launcher.

Create one symlink per team, once, and afterwards start that team by name:

```bash
ln -s "$(command -v topsailai_agent_team)" ~/bin/ai-team.team_dev
ln -s "$(command -v topsailai_agent_team)" ~/bin/ai-team.team_wxbot

ai-team.team_dev "Coordinate this task"
ai-team.team_wxbot "Handle the incoming message"
```

The symlink name is free-form; only the part after the last dot matters. `ai-team.team_dev`,
`run.team_dev`, and `ai-team.group.team_dev` all select `team_dev`, because the suffix is
the last dot-separated segment. The suffix must match `[A-Za-z0-9_-]+`: an empty suffix is
ignored, and a suffix containing whitespace, non-ASCII characters, or any other character
is rejected with exit status `2`.

Keep the symlink anywhere on `PATH` or invoke it by path; it does not need to live in this
workspace.

#### Where the Launcher Lives

The real script is `bin/topsailai_agent_team` in this workspace. The framework's
`src/topsailai/bin/topsailai_agent_team` is a relative symlink back to it, so the
framework exposes the command name while this project keeps the implementation:

```bash
cd src/topsailai/bin
ln -s ../plugins/tools/ai_team/bin/topsailai_agent_team topsailai_agent_team
```

That direction is deliberate. The launcher resolves its own real path before doing
anything, so invoking the framework symlink runs this workspace's file and searches for
teams in this workspace's `bin/` folder. The plugin therefore behaves the same whether it
is started from the framework entry name or from its own folder, and the tests exercise
the file a user actually runs.

The script carries no team suffix, so it takes the team as its first argument:

```bash
bin/topsailai_agent_team team_dev "Coordinate this task"
```

Add a suffixed sibling when a team should be selected by the invoked name instead:

```bash
ln -s topsailai_agent_team bin/ai-team.team_dev
bin/ai-team.team_dev "Coordinate this task"
```

#### Where the Team Folder Is Found

The launcher resolves its own real path before searching, so a symlink does not change the
search locations. A team name is looked up in the launcher's own folder first, which is this
workspace's `bin/`, then in `$TOPSAILAI_HOME/teams` (default `~/.topsailai/teams`). A team
folder placed in `bin/` beside the launcher is therefore found with no configuration, and a
deployment team belongs under `$TOPSAILAI_HOME/teams`. An absolute path, a path starting
with `.`, and an explicit `--team` value are used as given and never searched.

#### Direct Invocation Still Works

Without a suffix the first argument is read as the team name, so the same launcher serves
both styles:

```bash
ai-team team_dev "Coordinate this task"
```

Because the first argument is always consumed as the team name in this form, a launcher
without a suffix cannot take a bare task string: `ai-team "Coordinate this task"` reads
`Coordinate this task` as a team name and fails. Use a suffixed symlink when the task text
should be the first argument.

To override a suffix explicitly, use `--team TEAM`; for example,
`ai-team.team_dev --team team_prod "Coordinate this task"` runs `team_prod` even though the
invoked name says `team_dev`.

#### Listing the Available Teams

`--list-teams` prints the teams visible from both search locations, grouped under the
location that supplies each one, and exits without launching. A name already supplied by an
earlier location is marked as shadowed, because the search stops at the first match:

```bash
ai-team.team_dev --list-teams
```

### Options and Exit Status

`topsailai_agent_team` parses options up to the first non-option argument or an explicit `--`, so an option is never mistaken for a team name or forwarded to the agent.

| Option | Effect |
| --- | --- |
| `--team TEAM` | Use `TEAM` explicitly, overriding a suffix inferred from the invoked name. `--team=TEAM` is equivalent. |
| `--list-teams` | List the teams visible from both search locations, then exit without launching. A name already supplied by an earlier location is marked as shadowed, because the search stops at the first match. |
| `-h`, `--help` | Show usage, then exit. A bare `help` is accepted as an alias. |
| `--` | End option parsing; every remaining argument is forwarded unchanged. |

Exit status is `0` when `ai_team` exits successfully or `--help` or `--list-teams` was requested, `1` when a team environment file cannot be sourced, and `2` for invalid usage such as an unknown option, a missing team, or an invalid team suffix. A usage error writes its reason to stderr before the usage text.

### Loading Team Environment Files

After resolving the final team path, `topsailai_agent_team` first loads `<team_path>/<team_name>.env`, where `team_name` is the team folder name, then `<team_path>/.env`, and finally `<team_path>/.env.local` when each file is present. Assignments are exported to the dispatched `ai_team` process, and files loaded later take precedence when multiple files assign the same variable. Missing files are ignored. These files use Bash syntax because the entry script sources them; if an existing file cannot be sourced successfully, startup stops with an error before `ai_team` is invoked.

### Starting a Chat Session
```bash
cd <plugin-workspace>/team_infra
./ds-001.chat "Hello, can you help with infrastructure design?"
```

### Using Agent Functionality
```bash
cd <plugin-workspace>/team_infra
./ds-001.agent "Design a cloud-native architecture for our application"
```

### Team Collaboration
Multiple agents can work together on complex tasks by sharing session context and coordinating through the AI Team manager.

## Member Expertise Configuration

Each `.member` file should contain:
- Professional title/role
- Areas of expertise
- Technical skills
- Experience level

Example member profiles:
- **Data Scientist**: Infrastructure, k8s, cloud-native architecture
- **Knowledge Manager**: Information organization, documentation, knowledge bases
- **Infrastructure Expert**: Cloud computing, IAAS architecture, system design

## Best Practices

1. **Clear Role Definition**: Each member should have a well-defined area of expertise
2. **Consistent Naming**: Use consistent naming conventions (e.g., ds-001, km-001)
3. **Session Management**: Utilize session-based messaging for context retention
4. **Plugin Integration**: Leverage the plugin system for extended functionality

## Testing

The suite runs entirely offline. Both BDD suites drive a real CLI process and a
real member launcher, but the model behind them is a loopback mock LLM server, so
no provider is contacted and no API key is needed.

### Running the suite

Use the workspace `Makefile`, which supplies every path the suite needs:

```sh
make test-unit
make test-bdd
```

The plugin is not an installed package, and the `topsailai` framework package is not
in `site-packages` either. `tests/conftest.py` puts the plugin root and its
`plugin_ai_team/` on the import path, but it cannot reach the framework, so the
framework source root has to be supplied through `PYTHONPATH`. The workspace root must
come first, because the framework also owns a `tests` package and a bare
`tests.bdd.support...` import would otherwise bind to the framework's copy.

To run pytest directly, reproduce that path order:

```sh
PYTHONPATH=.:plugin_ai_team:tests:<framework-source-root> python -m pytest tests/ -q --color=no
```

`<framework-source-root>` is the framework source root that contains the `topsailai` package.
Point it at the equivalent location when the framework is installed elsewhere.

Run a single file the same way. Every test file is self-contained: `tests/conftest.py`
bootstraps the plugin import path once, so no file depends on another having run first.

### Test layers

| File | Tests | What it covers |
| --- | --- | --- |
| `tests/test_ai_team_tool.py` | 72 | Plugin registration, entry point, argument handling |
| `tests/test_ai_team_task_pool.py` | 109 | Task pool lifecycle, including the `btw` action |
| `tests/test_ai_team_cancel_acceptance.py` | 3 | Cancellation reaches the whole process group |
| `tests/test_subagent_stop_acceptance.py` | 4 | Subagent stop semantics |
| `tests/test_bdd_support.py` | 6 | The mock LLM fixture itself |
| `tests/test_team_test_environment.py` | 2 | `team_test` fails closed without a mock endpoint |
| `tests/bdd/test_team_conversation.py` | 2 | A conversation turn end to end |
| `tests/bdd/test_team_live_message_layers.py` | 3 | Both message layers across direct and delegated turns |

### How the mock LLM works

`tests/bdd/support/mock_llm_server.py` serves OpenAI-compatible completions from
a scripted response list. A scenario supplies the responses it expects, and the
server records every request it received so a test can assert on what the agent
actually sent.

Two properties keep the fixture honest:

- **Fail closed.** `team_test/ds-dev.env` refuses to start unless `OPENAI_API_BASE`
  points at the mock, so a misconfigured run fails loudly instead of quietly
  reaching a real provider.
- **Observable.** The recorded requests prove the real launcher ran. The
  message-layer scenarios assert that a request with the member's model was
  actually received, rather than trusting a substring of the reply.

### Writing a new BDD scenario

1. Add the scenario to a `.feature` file under `tests/bdd/features/`.
2. Reuse `MockLLMServer` and `MockScript` from `tests/bdd/support/mock_llm_server.py`.
3. Start the CLI through a script under `tests/bdd/support/` that points
   `OPENAI_API_BASE` at the scenario's mock endpoint.
4. Assert on the recorded requests and on the observable message layers, not on
   the raw reply text.

A mock member must return only the payload the scenario asked for. Echoing the
task envelope back makes the framework treat the reply as another task, so no
result file is written.

## Dependencies

- TopsailAI framework
- `team_agent` and `team_chat` launchers from the TopsailAI framework
- OpenAI model integration (DeepSeek-V3.1)

## Contributing

To add new team members or plugins:
1. Follow the existing file structure
2. Maintain consistent naming conventions
3. Test functionality with existing team members
4. Update documentation accordingly

## Support

For issues or questions, please refer to the TopsailAI documentation or contact the development team.
