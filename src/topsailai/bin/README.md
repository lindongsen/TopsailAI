# `bin/` — Executable Command Registry

This directory contains the command-line entry points that are intended to be exposed on the user's `PATH`.

Each entry here is one of:

- a **shell script** that bootstraps and dispatches to a CLI implementation,
- a **symbolic link** to such a shell script, or
- a **compiled binary**.

## Quick Start

Add this directory to your shell's `PATH`:

```bash
export PATH="/TopsailAI/src/topsailai/bin:$PATH"
```

Then run any registered command by name, for example:

```bash
topsailai --help
ai_agent "task content"
llm_chat "hello"
```

## Layout

```text
bin/
├── topsailai.cli              # Generic dispatcher for ../cli/<name>.py
├── <custom-wrapper>           # Special-purpose shell scripts (e.g. ai_agent, llm_chat)
├── <cli-name> -> topsailai.cli           # Symlink to the generic CLI dispatcher
├── <topsailai_xxx> -> <custom-wrapper>   # Symlink to a custom wrapper
└── <alias> -> <existing-command>         # Alias symlink for shorter invocation
```

### Alias Symlinks

Some commands are exposed under an additional, shorter alias by symlinking one name to another existing command in `bin/`. These aliases are purely for convenience and do **not** introduce new dispatch logic.

Example alias symlinks:

- `topsailai_agent_chats` → `agent_chats` (shorter invocation for `agent_chats`)
- `topsailai_agent_chat` → `agent_chat` (shorter invocation for `agent_chat`)
- `topsailai_llm_chat` → `llm_chat` (shorter invocation for `llm_chat`)
- `topsailai_llm_chats` → `llm_chats` (shorter invocation for `llm_chats`)

When adding an alias, create a symlink that points to the canonical command name already present in `bin/`, not to a dispatcher script directly. This keeps alias behavior identical to the canonical command and avoids duplicating dispatch logic.

> **Note:** When modifying a command, edit the **canonical script** (the real file) rather than its alias symlinks. Alias symlinks only forward invocations and should not contain logic.

## How Commands Are Resolved

### 1. Generic Python CLI Dispatcher

`topsailai.cli` is the default dispatcher for Python-based CLI scripts.

When a symlink named `<cli-name>` points to `topsailai.cli`, the dispatcher:

1. resolves `WORK_DIR` to the project root (`bin/../`),
2. determines the runner (`uv run` by default, or `python` when `UV_NO_DEV=1`),
3. executes `cli/<cli-name>.py` with all original arguments.

Example symlinks using this mechanism:

- `topsailai` → `topsailai.cli` → runs `cli/topsailai.py`
- `ai_team` → `topsailai.cli` → runs `cli/ai_team.py`
- `topsailai_session_status` → `topsailai.cli` → runs `cli/topsailai_session_status.py`

### 2. Custom Wrapper Scripts

Some commands require special argument handling or environment setup. These are implemented as standalone shell scripts in `bin/` and may also be exposed through symlinks.

Examples:

- `ai_agent` — wraps `cli/AgentReAct.py` and handles `SYSTEM_PROMPT`, `ENABLED_TOOLS`, `DISABLED_TOOLS`.
- `agent_chat` — wraps `cli/agent_chat.py` and handles `SESSION_ID` / `SYSTEM_PROMPT`.
- `llm_chat` — wraps `cli/llm_chat.py` and handles `SESSION_ID` / `SYSTEM_PROMPT`.
- `ai_team` — wraps `cli/ai_team.py`.

## Conventions

### Prefer the `topsailai` Prefix

Command names in `bin/` should generally start with `topsailai` (or `topsailai_`). This makes it obvious that the command belongs to the TopsailAI project and reduces the chance of colliding with other tools on the user's `PATH`.

Preferred forms:

- `topsailai` for the main entry point.
- `topsailai_<subcommand>` for project-branded commands (e.g. `topsailai_query_msg`, `topsailai_session_status`).

Short aliases without the prefix are acceptable for frequently used commands (e.g. `ai_agent`, `llm_chat`, `agent_chat`), but the canonical `bin/` entry should still have a `topsailai_` prefixed form when practical.

When using the generic dispatcher, keep the `topsailai_` command name consistent with the underlying `cli/<name>.py` script whenever possible.

### Adding a New Command

1. If the command maps directly to `cli/<name>.py` with no extra logic, create a symlink:

   ```bash
   ln -s topsailai.cli <cli-name>
   ```

2. If the command needs special environment handling, write a dedicated shell script in `bin/` and optionally expose it through symlinks.

3. Update this `README.md` to document the new command and its mechanism.

### Help Flag Convention

A wrapper that accepts a task argument must treat a single `-h` or `--help`
argument as an explicit help request: print the usage text and exit with status
`0`. Any other dash-leading argument keeps the original rejection behaviour —
print the same usage text and exit with status `1` — and a lone `-` is never an
option, because it means "read the task from standard input".

Keep one `print_usage()` function per wrapper and call it from both paths, so the
help text and the rejection text cannot drift apart. The check must require
exactly one argument, so `-h` combined with a task is not silently treated as a
help request.

The wrappers that follow this convention are `ai_agent`, `agent_chat`,
`agent_chats`, `llm_chat` and `llm_chats`. Their usage documents under
`../cli/docs/usage/` state the exit-code contract.

## Environment Variables Used by Dispatchers

| Variable | Used by | Description |
|----------|---------|-------------|
| `UV_NO_DEV` | Generic dispatcher, custom wrappers | When set to `1`, run Python scripts with `python` instead of `uv run`. |
| `TOPSAILAI_AGENT_TYPE` | Generic dispatcher, custom wrappers | Default agent type passed to the CLI (defaults to `react`). |
| `TOPSAILAI_PWD` | Custom wrappers | Preserves the original working directory before `cd` into `WORK_DIR`. |
| `SYSTEM_PROMPT` | `ai_agent`, `agent_chat`, `llm_chat` | File path or content used as the system prompt. |
| `SESSION_ID` | `agent_chat`, `llm_chat` | Session identifier for persistent memory. |
| `TOPSAILAI_SESSION_ID` | `agent_chat`, `llm_chat` | Fallback session identifier used when `SESSION_ID` is not set. |
| `TOPSAILAI_ENABLED_TOOLS` | `ai_agent` | Comma-separated list of enabled tool patterns (default `*`). |
| `TOPSAILAI_DISABLED_TOOLS` | `ai_agent` | Comma-separated list of disabled tools (default `subagent_tool`). |

## Process Confinement

`_sandbox_exec.sh` is a shared helper, not a command. Every wrapper sources it and
calls `sandbox_reexec` before choosing an interpreter, so the confined environment
is in place before any dispatch decision. When no configuration resolves, the
helper returns and the wrapper runs unchanged.

The confinement binary is **not** shipped in this repository. It is taken from
`{TOPSAILAI_HOME}/bin/pnut` when that file is executable, otherwise from `PATH`.
The agent workspace is preferred because it is the one location the operator
controls per deployment and it survives a package upgrade. When a configuration
resolves but no binary is found, startup aborts with exit status 78 rather than
running unconfined.

To install it, place an executable `pnut` at `{TOPSAILAI_HOME}/bin/pnut`. Nothing
else in this directory needs to change.

### Extra mounts

The committed template cannot name a machine-specific path, and a functional
variable such as `TOPSAILAI_PLUGIN_TOOLS` must not decide what the sandbox can
see, because whoever sets it would then choose the mount set. Extra mounts are
therefore declared through a dedicated variable:

```text
TOPSAILAI_SANDBOX_MOUNTS=/data/plugins,mode=ro;/data/team,mode=rw
```

Entries are separated by `;`, and a path is separated from its options by `,`.
The only option is `mode=ro` or `mode=rw`; a missing mode means read-only, so a
forgotten option fails toward less access. At most ten entries, and a longer
list aborts startup rather than being truncated. A path must be absolute and
must not contain a double quote.

Each entry is mounted at the same path it names, so the agent sees the host
path rather than a rewritten one. Entries are appended after every mount the
template declares, which means a read-only entry can never shadow a writable
template mount. An entry naming an absent path is dropped together with the
template entries whose paths are absent.

The variable has no effect when `TOPSAILAI_SANDBOX_PNUT_TOML_FILE` or
`TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT` supplies the configuration, because those
are finished files and are never rendered.

### Container limitation

Confinement cannot be entered when the process already runs inside a user
namespace, which is the normal situation inside a container. The confinement
binary cannot create a nested namespace there, so the command runs unconfined
and a warning is printed. The switch stays on and the exit status is unaffected;
only the confinement is skipped. Start the process outside the namespace, or
leave the switch off, to avoid the ambiguity. A process that is already confined
by this mechanism never warns about its own namespace.

## Notes

- Do **not** edit compiled binaries directly; rebuild them from their source packages.
- When renaming or removing a command, update all symlinks that point to it.
- Keep wrapper scripts small and focused on dispatch logic; business logic belongs in `cli/` or `src/`.
