---
maintainer: AI
author: DawsonLin
---
# Plugin Workspace Tests

Tests for one plugin workspace. They live here rather than in the core test tree because the workspace is maintained independently: core code must not import it, and these suites must be runnable without the core suite.

## One Workspace, One Test Folder

A workspace is `plugins/<category>/<workspace>/`, and its tests sit in that workspace's own `tests/` folder:

```text
plugins/tools/internal/
├── plugin_internal/          # the plugin package under test
└── tests/
    ├── features/
    │   └── agent_plugin.feature
    ├── plugin_harness.py
    ├── test_agent_plugin.py
    ├── test_agent_plugin_bdd.py
    ├── test_agent_tool.py
    └── test_bigfile_tool.py
```

Because the tests live beside the package they cover, a workspace can be copied, reviewed, or run on its own. The plugins root Makefile discovers workspaces by location, so a new category or workspace needs no edit there.

## Unit and BDD Are Separated by Name, Not by Folder

Both layers live in the same `tests/` folder, because they cover the same plugin. The split is by filename:

| Pattern | Target | Meaning |
|---|---|---|
| `test_*_bdd.py` | `test-bdd` | Gherkin scenarios driven through `pytest-bdd` |
| everything else | `test-unit` | Direct unit tests |

Keeping the two layers side by side means a change to one plugin touches one folder, and the BDD feature file stays next to the steps that read it.

## Adding a Category or a Workspace

Create `plugins/<category>/<workspace>/` with a `plugin_<name>/` package, a `tests/` folder, and a `Makefile` copied from an existing workspace. No edit to the plugins root Makefile is needed: it discovers a workspace as a directory two levels down that owns both a `Makefile` and a `tests/` folder, and each workspace Makefile derives its own paths and BDD file list.

A workspace with no `tests/` folder is not discovered, which is why a reserved category needs no placeholder file.

## Shared Helpers Sit Beside Their Tests

A helper used by several tests in one workspace lives in that workspace's `tests/` folder, for example `plugin_harness.py`. It is imported by plain module name (`from plugin_harness import inspect_plugin`) because the workspace Makefile puts `tests/` on `PYTHONPATH`.

A helper that derives a path from its own location must count every level. `plugin_harness.py` resolves the package root as `parents[4]`: the file sits at `plugins/<category>/<workspace>/tests/plugin_harness.py`, so four levels up is the `topsailai` package root. Getting this index wrong is silent in a helper that only builds a string and loud in one that spawns a child process, where the child fails to import the package.

The harness also derives the plugin package folder from the workspace rather than hardcoding its name, so renaming `plugin_internal` does not silently point the probe at a folder that no longer exists.

## Running

From this workspace, `make test` runs both layers; `test-unit` and `test-bdd` run one each. From the plugins root, `make test` runs every workspace. From the core workspace, `make plugins-test`, `plugins-unit-test` and `plugins-bdd-test` delegate to the plugins root and also run as part of the aggregate `test` and `test-unit` / `test-bdd` targets.

Run the suites through `make`, not a bare `pytest`. The Makefile supplies the `PYTHONPATH` entries for the package root, the `plugin_<name>` folder and `tests/`, plus an isolated `TMPDIR` and `TOPSAILAI_HOME`. A bare `pytest` from this directory cannot import `topsailai` or the tool modules and fails during collection.

Test artifacts go under the core workspace's `.tmp/plugins-workspace/<workspace>/` directory. No model service is contacted.
