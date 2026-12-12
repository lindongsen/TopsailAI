# AI Team Templates

This directory contains copy-paste templates for creating new ai_team members and teams.

## Conceptual Model

A team member has two independent dimensions:

- **Agent dimension** — the runtime working environment that executes the member. This is configured through `TOPSAILAI_*` environment variables inside `.agent` and `.chat` launchers. The member (the LLM itself) does not need to understand or care about these details.
- **Member dimension** — the identity, capabilities, and supplementary context of the LLM. This is expressed as prompts inside `.member` and `.values` files.

## Files

| Template | Destination | Purpose |
|----------|-------------|---------|
| `member.values` | `<team>/<member-id>.values` | Supplementary context prompt for the member. Provides background information that may be needed when the member performs its work. |
| `member.member` | `<team>/<member-id>.member` | Member capability/identity prompt. Describes who the member is and what it can do. |
| `member.agent` | `<team>/<member-id>.agent` | Executable launcher for `team_agent`. Sets up the `TOPSAILAI_*` working environment, either inline or by sourcing a sibling `<member-id>.env`. |
| `member.chat` | `<team>/<member-id>.chat` | Executable launcher for `team_chat`. Sets up the `TOPSAILAI_*` working environment for interactive chat, either inline or by sourcing a sibling `<member-id>.env`. |

## Relationship Between Files

- `.values` is a **member-dimension prompt**. It supplies extra background or contextual information that the member may reference while working. It is not a place for environment variables.
- `.member` is a **member-dimension prompt**. It declares the member's identity, expertise, and scheduling rules so the team manager can decide which member should handle a task.
- `.agent` is an **agent-dimension launcher**. It exports the `TOPSAILAI_*` environment variables that configure the runtime working environment for autonomous task execution, either inline or by sourcing a sibling `<member-id>.env` file. The member should not be aware of these details.
- `.chat` is an **agent-dimension launcher**. It exports the `TOPSAILAI_*` environment variables that configure the runtime working environment for interactive conversation, either inline or by sourcing a sibling `<member-id>.env` file.
- `<member-id>.env` is an **optional agent-dimension configuration file**. It holds the variables that the launcher would otherwise set inline. See [Recommended: Keep Configuration in a Sibling `.env` File](#recommended-keep-configuration-in-a-sibling-env-file).

## Quick Start: Create a Member Named `alice`

```bash
cd <plugin-workspace>

# Create a new team directory
mkdir -p team_example

# Copy the templates
cp template/member.values team_example/alice.values
cp template/member.member team_example/alice.member
cp template/member.agent team_example/alice.agent
cp template/member.chat team_example/alice.chat

# Make launchers executable
chmod +x team_example/alice.agent team_example/alice.chat
```

Edit each file and replace the placeholders:

- `team_example/alice.values` — write supplementary background/context prompts for the member.
- `team_example/alice.member` — write the member's identity, role, skills, and capabilities.
- `team_example/alice.agent` — set `OPENAI_MODEL` and any `TOPSAILAI_*` runtime environment variables.
- `team_example/alice.chat` — set `OPENAI_MODEL` and any chat-specific `TOPSAILAI_*` runtime environment variables.

Run the member:

```bash
./team_example/alice.agent "Plan a small feature"
./team_example/alice.chat
```

## Required vs Optional Variables

The following variables belong to the **agent dimension** and are configured in `.agent` and `.chat` launchers. When the recommended `.env` layout is used, the same variables are set in the sibling `<member-id>.env` file instead; the `File` column below then names the launcher whose configuration the variable belongs to.

### Required

| Variable | File | Description |
|----------|------|-------------|
| `OPENAI_MODEL` | `.agent`, `.chat` | Model used by the member. Example: `DeepSeek-V3.2`. |

### Optional

| Variable | File | Description |
|----------|------|-------------|
| `OPENAI_API_BASE` | `.agent`, `.chat` | Custom API endpoint. Leave empty to use the default. |
| `TOPSAILAI_USE_TOOL_CALLS` | `.agent`, `.chat` | `1` enables native tool calls. |
| `TOPSAILAI_PLUGIN_SKILLS` | `.agent` | Semicolon-separated skill directories. |
| `TOPSAILAI_HOOK_AFTER_LLM_CHAT` | `.agent` | Semicolon-separated hook modules. |
| `TOPSAILAI_HOOK_BEFORE_LLM_CHAT` | `.agent` | Semicolon-separated hook modules. |
| `TOPSAILAI_DISABLED_TOOLS` | `.agent` | Tools to disable. |
| `TOPSAILAI_ENABLED_TOOLS` | `.agent` | Tools to enable. |
| `TOPSAILAI_SANDBOX_SETTINGS` | `.agent` | Sandbox configuration for sandbox-only members. |
| `CONTEXT_MESSAGES_SLIM_THRESHOLD_LENGTH` | `.agent`, `.chat` | Message-count threshold for context slimming. |
| `CONTEXT_MESSAGES_SLIM_THRESHOLD_TOKENS` | `.agent`, `.chat` | Token threshold for context slimming. |
| `TOPSAILAI_CONTEXT_MESSAGES_QUANTITY_THRESHOLD` | `.agent`, `.chat` | Summarization trigger. |
| `TOPSAILAI_TEAM_SESSION_HEAD_AND_TAIL_OFFSET` | `.agent`, `.chat` | Head/tail offset for team session truncation. |

## Recommended: Keep Configuration in a Sibling `.env` File

Inline assignments inside `.agent` and `.chat` are supported and remain the simplest option
for a one-off member. For a team with several members, the recommended layout keeps each
launcher generic and moves every variable into a sibling `<member-id>.env` file, so a
member's runtime configuration can be read and changed without touching the launcher.

The launcher only sources its own `.env` and then starts the runtime:

```bash
#!/bin/bash
# Author: DawsonLin
# Email: lin_dongsen@126.com
# Created: YYYY-MM-DD
# Purpose: Launch a team_agent instance for member <member-id>.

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
# Edit this file to change the member's runtime configuration.
TOPSAILAI_MODEL_MAX_CONTEXT_DEFAULT=1024000
TOPSAILAI_AGENT2LLM_TOKEN_SUMMARIZE_THRESHOLD=512000
TOPSAILAI_LLM_FIRST_BYTE_TIMEOUT=300
TOPSAILAI_USE_TOOL_CALLS=1
OPENAI_API_BASE=<provider-base-url>
OPENAI_MODEL=DeepSeek-V3.2
```

Notes on this layout:

- `set -a` exports every assignment made while sourcing, so the `.env` file needs no `export` keyword.
- `_SCRIPT_DIR` resolves the launcher's own directory, so the member can be started from any working directory.
- The `.env` file is plain Bash syntax; validate it with `bash -n <member-id>.env`.
- Keep the `.env` file non-executable (`644`); only the launcher needs the executable bit.
- `team_dev` uses this layout for all of its members.

## Notes

- Prefer `TOPSAILAI_`-prefixed variable names in new templates. Some existing team launchers still use short legacy names (`DISABLED_TOOLS`, `ENABLED_TOOLS`, `SANDBOX_SETTINGS`) for backward compatibility.
- `team_chat` relies on the caller's `SESSION_ID` environment variable to attach to an existing session. It does not use `TOPSAILAI_TEAM_AGENT_SESSION_NEED_SAVE_MESSAGE`, which is specific to `team_agent` launchers.
- After editing `.agent`, `.chat`, or `<member-id>.env` files, validate the syntax with `bash -n <file>`.
