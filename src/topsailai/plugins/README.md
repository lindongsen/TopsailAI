---
maintainer: AI
author: DawsonLin
---
# Optional plugin workspace

This directory is maintained independently from core business code. Core code must not directly import this workspace; the plugin loader imports tool modules only after explicit configuration. The tool implementations currently depend on TopsailAI core helpers; this is not a standalone distribution.

## Layout: Category, Then Workspace

`plugins/` is not flat. It holds one folder per plugin category, and each category holds one or more independent workspaces:

```text
plugins/
├── Makefile                  # discovers every workspace and delegates
├── README.md
└── tools/                    # category: tool modules
    └── internal/             # workspace: one independent unit
        ├── Makefile          # runnable on its own
        ├── plugin_internal/  # the plugin package, named plugin_<name>
        │   ├── __init__.py
        │   ├── agent_tool.py
        │   └── bigfile_tool.py
        └── tests/
            ├── features/
            │   └── agent_plugin.feature
            ├── plugin_harness.py
            ├── test_agent_plugin.py
            ├── test_agent_plugin_bdd.py
            ├── test_agent_tool.py
            └── test_bigfile_tool.py
```

A category groups plugins of the same kind (`tools/`, `hooks/`, ...). A workspace is the unit of ownership: it owns exactly one `plugin_<name>` package plus its own `tests/`, and may add `docs/` and other project files. Treat a workspace as the project root when working inside it.

The `plugin_<name>` folder is the only Python package in a workspace, and its name is what the loader imports. Everything above it — the workspace, the category, and `plugins/` itself — carries no `__init__.py`, so discovery stays by folder rather than by package marker.

## Loading tools

Set `TOPSAILAI_PLUGIN_TOOLS` to the absolute path of a workspace's `plugin_<name>` folder, for example `plugins/tools/internal/plugin_internal`. The loader scans direct child modules exporting `TOOLS` and optional `TOOLS_INFO`; it does not recursively search, so the path must name the package folder itself, not the workspace or the category. Configure before process startup. Leave the variable empty to omit these plugins.

Both bundled modules default to disabled. Set `TOPSAILAI_ENABLED_TOOLS` to `agent_tool;bigfile_tool` to enable them explicitly, or `*` to enable all tools. Existing disabled-tool rules still apply. Do not use `topsailai.plugins.tools.internal.plugin_internal` as a core-package dependency. Directory configuration still uses Python's import machinery internally, so avoid mixing unrelated same-named plugin packages in one process.

## Tests

Run `make test` from this directory to run every workspace, or `make -C tools/internal test` to run one. From the core workspace, `make plugins-test`, `plugins-unit-test` and `plugins-bdd-test` delegate here and also run as part of the aggregate `test` and `test-unit` / `test-bdd` targets. `make list-workspaces` prints the discovered workspaces.

Run the suites through `make`, not a bare `pytest`. Each workspace Makefile supplies the `PYTHONPATH` entries for the package root, its `plugin_<name>` folder and its `tests/` folder, plus an isolated `TMPDIR` and `TOPSAILAI_HOME`. A bare `pytest` cannot import `topsailai` or the tool modules and fails during collection.

Test artifacts go under the core workspace's `.tmp/plugins-workspace/` directory, one subfolder per workspace. No model service is contacted.

The workspace conventions — the unit/BDD filename split, how to add a category or workspace, and where a shared helper belongs — live in [tools/internal/tests/README.md](./tools/internal/tests/README.md).
