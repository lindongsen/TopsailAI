---
maintainer: AI
author: DawsonLin
---
# ai_tool plugin workspace

This folder is one independent plugin workspace. Treat it as the project root when
working inside it: it owns its plugin package, its tests, and its build entry point,
and it can be run without touching any other workspace.

```text
ai_tool/
├── Makefile          # runnable on its own: make test / test-unit / test-bdd
├── plugin_ai_tool/   # the plugin package, named plugin_<name>
│   ├── __init__.py
│   ├── ai_tool.py    # tool definitions, validation, deny list
│   └── cli_runner.py # entry-point resolution and subprocess execution
├── docs/
│   └── Environment_Variables.md
└── tests/
    ├── features/
    ├── plugin_harness.py
    └── test_*.py
```

## What the plugin does

`ai_tool` drives TopsailAI agent lifecycle management through the non-interactive
`topsailai --json ...` CLI. It is a thin wrapper: every command, option, confirmation
rule and error message belongs to the CLI, and the plugin only finds the entry point,
runs the command without a shell, and parses the JSON document the CLI writes.

Two tools are exported:

| Tool | Purpose |
|---|---|
| `execute_topsailai_command(argv, timeout=120, stdin_text=None)` | Run one `topsailai --json <argv...>` command and return its parsed JSON document. |
| `list_agents()` | Run `workspace list` and return the discovered session and task rows as `items` / `total`. |

The global `--json` flag is inserted for you, so write the command as it would appear
after that flag: `["workspace", "list"]`, `["session", "info", "wa-123"]`,
`["runtime", "logs", "-s", "wa-123", "-p", "456", "-n", "50"]`.

`argv` is an argument list, never a shell command line. No shell runs, so a message
body containing spaces, newlines, quotes or shell metacharacters reaches the CLI
verbatim. A long payload can travel on stdin instead: pass the CLI's `--stdin` flag
and supply `stdin_text`.

Two command classes are refused before the CLI is launched, because they never return
on their own:

- the streaming forms (`logs -f`, `logs --follow`, `events -f`, `events --follow`);
- a foreground launch (`workspace agent` / `workspace resume` without `-b`), which
  attaches to the launcher and returns only when the agent exits. Pass `-b` to launch
  in the background and get a receipt.

## Enabling the plugin

`plugin_ai_tool/` is the only Python package here, and its name is what the loader
imports. Point `TOPSAILAI_PLUGIN_TOOLS` at this folder — not at the workspace and not
at the category — because the loader scans direct child modules of the path it is
given.

The module sets `FLAG_TOOL_ENABLED = False`, so it is disabled by default and must be
granted explicitly: list the module name `ai_tool` in `TOPSAILAI_ENABLED_TOOLS`
(`TOPSAILAI_ENABLED_TOOLS="ai_tool"`). A trailing `+` does not pick it up, because the
loader checks `FLAG_TOOL_ENABLED` before the `+` fallback.

## Running the tests

`make test` runs both layers; `make test-unit` and `make test-bdd` run one each. The
plugins root Makefile discovers this workspace automatically, and the core workspace
reaches it through `make plugins-test`.

Run through `make`, not a bare `pytest`: the Makefile supplies the `PYTHONPATH`
entries for the package root, `plugin_ai_tool/` and `tests/`, plus an isolated
`TMPDIR` and `TOPSAILAI_HOME`.

See [docs/Environment_Variables.md](./docs/Environment_Variables.md) for the plugin's
environment-variable reference.
