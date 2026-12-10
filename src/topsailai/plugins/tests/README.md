---
maintainer: AI
author: DawsonLin
---
# Plugin Tests

Tests for the optional plugin workspace. They live here rather than in the core
test tree because the plugin workspace is maintained independently: core code
must not import it, and these suites must be runnable without the core suite.

## One Folder per Plugin Category

`tests/` is not flat. Each plugin category owns one folder, and a test belongs to
the folder of the category it exercises:

```text
tests/
├── tools/          # plugins/tools/ — tool modules
│   ├── features/
│   │   └── agent_plugin.feature
│   ├── plugin_harness.py
│   ├── test_agent_plugin.py
│   ├── test_agent_plugin_bdd.py
│   ├── test_agent_tool.py
│   └── test_bigfile_tool.py
└── hooks/          # plugins/hooks/ — reserved, no tests yet
    └── .gitkeep
```

The folder name mirrors the plugin folder it covers, so `tests/tools/` tests
`plugins/tools/` and `tests/hooks/` will test `plugins/hooks/`. A reader can find
the tests for a plugin by looking for the folder with the same name, and a new
plugin category gets a predictable home instead of growing the flat root.

`hooks/` holds only `.gitkeep` because Git does not track an empty directory. The
placeholder keeps the reserved category visible after a clone; delete it when the
first hook test lands.

## Unit and BDD Are Separated by Name, Not by Folder

Both layers live in the same category folder, because they cover the same plugin.
The split is by filename:

| Pattern | Target | Meaning |
|---|---|---|
| `test_*_bdd.py` | `test-bdd` | Gherkin scenarios driven through `pytest-bdd` |
| everything else | `test-unit` | Direct unit tests |

Keeping the two layers side by side means a change to one plugin touches one
folder, and the BDD feature file stays next to the steps that read it.

## Adding a Category

Create `tests/<category>/` and put the test files in it. No Makefile edit is
needed: the plugin Makefile discovers category folders by location, adds each one
to the test import path, and derives the BDD file list from the `test_*_bdd.py`
pattern. A category with no Python file is not discovered, which is why the empty
`hooks/` folder needs its placeholder rather than a Makefile entry.

## Shared Helpers Sit Beside Their Tests

A helper used by several tests in one category lives in that category folder, for
example `tests/tools/plugin_harness.py`. It is imported by plain module name
(`from plugin_harness import inspect_plugin`) because the Makefile puts every
category folder on `PYTHONPATH`.

A helper that derives a path from its own location must count the category level.
`plugin_harness.py` resolves the package root as `parents[3]`, not `parents[2]`:
the file sits at `plugins/tests/tools/plugin_harness.py`, so three levels up is
the `topsailai` package root. Getting this index wrong is silent in a helper that
only builds a string and loud in one that spawns a child process, where the child
fails to import the package.

## Running

From this workspace, `make test` runs both layers; `test-unit` and `test-bdd` run
one each. From the core workspace, `make plugins-test`, `plugins-unit-test` and
`plugins-bdd-test` delegate here and also run as part of the aggregate `test` and
`test-unit` / `test-bdd` targets.

Run the suites through `make`, not a bare `pytest`. The Makefile supplies the
`PYTHONPATH` entries for the package root, `plugins/tools/` and every category
folder, plus an isolated `TMPDIR` and `TOPSAILAI_HOME`. A bare `pytest` from this
directory cannot import `topsailai` or the tool modules and fails during
collection.

Test artifacts go under the core workspace's `.tmp/plugins-workspace/` directory.
No model service is contacted.
