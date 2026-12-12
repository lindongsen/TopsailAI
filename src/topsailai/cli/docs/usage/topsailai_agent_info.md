---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
---

# topsailai_agent_info

Build the agent exactly as a real run does, without a session, and print what that
agent sees: model configuration, the assembled prompt messages with token counts,
the resolved tool inventory and the loaded skill registry.

Use it to troubleshoot and test. A live agent that behaves unexpectedly can be
compared against a freshly built one: a wrong model, a missing skill, a tool that
was filtered out, or a prompt that has grown past the context threshold all become
visible as a number or a name in this report.

## Synopsis

```text
topsailai_agent_info [--json] [--section {all,agent,model,prompt,tools,skills,hooks}]
                     [--prompt] [--verbose]
                     [--agent-type TYPE] [--agent-role ROLE] [--agent-name NAME]
```

## Options

| Option | Description |
|---|---|
| `--json` | Print one JSON document instead of text. |
| `--section <name>` | Report only one section: `agent`, `model`, `prompt`, `tools`, `skills`, `hooks`, or `all` (default). |
| `--prompt` | Include the full text of every prompt message. Large: the tool prompt alone is about 140 KB. |
| `--verbose` | Also print the output captured while the agent was built. |
| `--agent-type <type>` | Explicit agent type; defaults to `TOPSAILAI_AGENT_TYPE`. |
| `--agent-role <role>` | Explicit agent role; defaults to `TOPSAILAI_AGENT_ROLE`. |
| `--agent-name <name>` | Explicit agent name; defaults to `TOPSAILAI_AGENT_NAME`. |

## What is reported

| Section | Content |
|---|---|
| header | Generation time, PID, `TOPSAILAI_HOME`, project workspace, invocation directory, framework work folder. |
| `agent` | Agent name, type, role, and the context thresholds (`token_max`, `token_ratio`, `slim_len`, `uncached_token_max`). |
| `model` | Model name, provider, API base, whether an API key is configured, failover route count and redacted routes, `max_tokens`, `temperature`, `top_p`, `frequency_penalty`. |
| `prompt` | Every assembled message with role, character count and token count, plus the system/tool prompt sizes and whether the skill registry is inside the tool prompt. |
| `tools` | Resolved tool count and every tool name. |
| `skills` | Loaded skill count, and each skill's name, folder and description length. |
| `hooks` | Attached context-history managers and the after-init/pre-chat hook counts. |

The prompt section is the part that explains most problems. The tool prompt is
where the tool schemas and the skill registry actually live, so its size is the
number that shows why a context window is filling up or why a skill is missing.

## No session, no lock, no prompt

The command builds the agent through `get_ai_agent()`, which takes no session id.
It therefore writes no session record, no `.session.meta`, no `.session.stdout`
and no `.project_history.jsonl` entry, takes no project workspace lock, and never
waits for input. It is safe to run repeatedly while investigating a live problem.

It deliberately does not use `get_agent_chat()`, which consumes and clears
`TOPSAILAI_TASK` and `TOPSAILAI_USER_MESSAGE`, may block on an interactive prompt,
records project history, writes session metadata, runs two cleanup passes and
acquires the workspace lock.

## Invocation directory versus work folder

Importing `topsailai` changes the working directory to `TOPSAILAI_HOME`, so the
report prints both values:

- `invocation_pwd` — the directory the command was run from, captured before the
  import. Use it to diagnose relative-path problems.
- `work_folder` — the framework work folder the agent actually runs in.

## Secrets

The API key is never printed. The model section reports only
`api_key_configured` (yes/no), and a failover route whose key name looks
secret-bearing is reported as `<redacted>` when it holds a value. Internal SDK
handles such as `_model` are omitted entirely.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Report produced. |
| `1` | The agent could not be built; the reason is printed on stderr. |
| `2` | Argument misuse (argparse). |

## Examples

Print the model configuration only:

```text
topsailai_agent_info --section model
```

Print the prompt sizes and token counts, without the prompt text:

```text
topsailai_agent_info --section prompt
```

Dump the full prompt text for inspection:

```text
topsailai_agent_info --section prompt --prompt
```

Produce a machine-readable snapshot for a test or a diff:

```text
topsailai_agent_info --json
```

## Environment Variables

| Variable | Effect |
|---|---|
| `TOPSAILAI_AGENT_TYPE` | Default agent type when `--agent-type` is not given. |
| `TOPSAILAI_AGENT_ROLE` | Default agent role when `--agent-role` is not given. |
| `TOPSAILAI_AGENT_NAME` | Default agent name when `--agent-name` is not given. |
| `TOPSAILAI_MODEL_SETTINGS` | Failover model routes; each route appears redacted in the model section. |
| `OPENAI_API_KEY`, `OPENAI_API_BASE` | Provider credentials and endpoint used to build the model. |
| `TOPSAILAI_SKILL_LOAD_PRINT_ENABLED` | Set to `0` automatically by `--json`, so the skill-load banner cannot corrupt the JSON document. |

## Notes

- The agent is always closed before the command exits, so pooled model leases are
  released and the state visualizer thread stops.
- Building the agent performs real work: it resolves the provider backend and
  acquires a pooled client. A missing or invalid model configuration fails with a
  clear message and exit code `1` rather than a traceback.
- `models_count` reports `0` when `TOPSAILAI_MODEL_SETTINGS` is unset. That is the
  honest value: no failover route is configured.
- **The skill-load banner on stdout in text mode is intentional.** Importing the
  tool registry prints one banner line per loaded skill, and in text mode that
  output is kept on purpose: it reports which skills the agent really loaded,
  which is information this command exists to surface. Do not treat it as noise,
  do not add a suppression flag, and do not extend the `--json` gate to text mode.
  `--json` alone closes the gate, because a JSON document must be the only thing
  on stdout.
