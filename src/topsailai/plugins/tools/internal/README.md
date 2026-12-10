---
maintainer: AI
author: DawsonLin
---
# internal plugin workspace

This folder is one independent plugin workspace. Treat it as the project root when working inside it: it owns its plugin package, its tests, and its build entry point, and it can be run without touching any other workspace.

```text
internal/
├── Makefile          # runnable on its own: make test / test-unit / test-bdd
├── plugin_internal/  # the plugin package, named plugin_<name>
│   ├── __init__.py
│   ├── agent_tool.py
│   └── bigfile_tool.py
└── tests/
    ├── README.md     # test conventions for this workspace
    ├── features/
    ├── plugin_harness.py
    └── test_*.py
```

## The plugin package

`plugin_internal/` is the only Python package here, and its name is what the loader imports. Point `TOPSAILAI_PLUGIN_TOOLS` at this folder — not at the workspace and not at the category — because the loader scans direct child modules of the path it is given.

Both bundled modules default to disabled. Enable them with `TOPSAILAI_ENABLED_TOOLS=agent_tool;bigfile_tool`, or `*` for all tools.

## Running the tests

`make test` runs both layers; `make test-unit` and `make test-bdd` run one each. The plugins root Makefile discovers this workspace automatically, and the core workspace reaches it through `make plugins-test`.

Run through `make`, not a bare `pytest`: the Makefile supplies the `PYTHONPATH` entries for the package root, `plugin_internal/` and `tests/`, plus an isolated `TMPDIR` and `TOPSAILAI_HOME`.

Test conventions, including the unit/BDD filename split and where a shared helper belongs, live in [tests/README.md](./tests/README.md).
