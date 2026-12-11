#!/bin/sh
# Start the ai-team CLI for the message-layer BDD scenarios.
#
# The manager and its member both talk to a loopback mock LLM server supplied by
# the scenario, so no real provider is contacted. The team is `team_test`, whose
# member env fails closed unless OPENAI_API_BASE points at that mock.
#
# The extra settings below exist only to make the two message layers observable:
# a scenario-owned SQLite history, an explicit Human Context observation, and
# message retention across turns.
set -eu
endpoint=$1
run_dir=$2
# Resolve the plugin root from this script's own location so the fixture carries
# no machine-specific absolute path.
root=$(cd "$(dirname "$0")/../../.." && pwd)
mkdir -p "$run_dir/home" "$run_dir/tmp"
printf '%s\n' 'Minimal BDD test prompt.' > "$run_dir/minimal.prompt"
export HOME="$run_dir/home" XDG_CONFIG_HOME="$run_dir/home/config" XDG_CACHE_HOME="$run_dir/home/cache" TMPDIR="$run_dir/tmp"
export OPENAI_API_KEY=mock OPENAI_MODEL=bdd-manager OPENAI_API_BASE="$endpoint" OPENAI_BASE_URL="$endpoint"
export TOPSAILAI_CHAT_INTERACTIVE_MODE=0
export LLM_RESPONSE_STREAM=0 TOPSAILAI_USE_TOOL_CALLS=1 TOPSAILAI_AUTO_SESSION_NAME_ENABLED=0
export TOPSAILAI_SESSION_ID="$(basename "$run_dir")" SESSION_ID="$(basename "$run_dir")"
export TOPSAILAI_INPUT_PIPE_ENABLED=1 TOPSAILAI_INPUT_PIPE_TIMEOUT=60
export PURE_SYSTEM_PROMPT=1 TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED=0
export SYSTEM_PROMPT="$run_dir/minimal.prompt" SYSTEM_PROMPT_EXTRA_FILES=""
export TOPSAILAI_HOME="$run_dir/home/.topsailai"
export CONTEXT_HISTORY_MANAGERS="sql.ChatHistorySQLAlchemy conn=sqlite:///$run_dir/session.db;"
export TOPSAILAI_CONTEXT_USER_MESSAGE='---
# Human Context

## Authorize
Human authorize the use of git add/commit
---'
export TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS=1
export TOPSAILAI_PRINT_COLOR_ENABLED=0 NO_COLOR=1
export TOPSAILAI_DISABLED_TOOLS='human_tool;story_memory_tool;skill_tool' DISABLED_TOOLS='human_tool;story_memory_tool;skill_tool'
# The launcher belongs to the framework, not to this workspace, so resolve it from
# the plugin root: three levels up is the framework package, whose bin/ holds it.
launcher=$(cd "$root/../../../bin" && pwd)/topsailai_agent_team
exec "$launcher" --team "$root/tests/fixtures/team_test"
