---
maintainer: AI
author: DawsonLin
workspace: <plugin-workspace>
ProjectFolder: <plugin-workspace>
ProjectRootFolder: <plugin-workspace>
ProjectCode: ai-team
programming_language: python
---

# test_ai_team_tool.py fails when run alone

## Reported symptom

Running the tool test file by itself fails one test:

```text
python -m pytest tests/test_ai_team_tool.py -q --color=no
FAILED tests/test_ai_team_tool.py::test_execute_agent_publishes_under_the_registry_key_not_the_token
1 failed, 71 passed in 5.23s
```

The same test passes when the pool test file runs in the same session:

```text
python -m pytest tests/test_ai_team_task_pool.py tests/test_ai_team_tool.py -q --color=no
178 passed in 14.61s
```

## Root cause

`tests/test_ai_team_tool.py` does not put `src/` on `sys.path`. It relies on
another test module having done so earlier in the same pytest session.

`tests/test_ai_team_task_pool.py` does insert `src/` into `sys.path` (two
occurrences), so when both files run together the import succeeds. When the
tool test runs alone, nothing has inserted the path.

The failure surfaces inside `_cancel_requested()` in `src/ai_team_tool.py`,
which imports `ai_team_utils` lazily:

```text
src/ai_team_tool.py:413: ImportError
src/ai_team_tool.py:466: in _execute_agent
    if _cancel_requested(registry_key):
src/ai_team_tool.py:415: ModuleNotFoundError: No module named 'ai_team_utils'
```

The lazy import inside the function is what turns a missing `sys.path` entry
into a runtime failure instead of an import-time failure at collection.

## Evidence

- `grep -c "sys.path" tests/test_ai_team_tool.py` -> `0`
- `grep -c "sys.path" tests/test_ai_team_task_pool.py` -> `2`
- `git diff -U0 -- src/ai_team_tool.py | grep -c "_cancel_requested"` -> `0`,
  so `_cancel_requested` was not modified by the btw change.

## Impact

The defect is pre-existing and unrelated to the `btw` action. It matters
because a single-file run is the normal way to debug one test, and a developer
who runs the tool test alone sees a failure that has nothing to do with the code
under test. It also means the suite's result depends on file ordering, so a
future reordering or a `-p no:randomly` style change can surface the same
failure in CI.

## Suggested fix

Add the same `sys.path` bootstrap that the pool test already uses, so the file
is self-sufficient:

```python
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
```

Prefer extracting that bootstrap into a shared `tests/conftest.py` so both test
files inherit it and a third file cannot forget it.

## Constraints for the fix

- Do not modify unrelated dirty files owned by other agents.
- No `git reset`, `git checkout`, `git add -f`, `git push -f`.
- Temporary files and test artifacts go under `ai_team/.tmp`.
- No `killall` / `pkill -f`; address processes by exact PID.

## Status at report time

Open. Not fixed as part of the `btw` change, because that change does not touch
the failing path and the fix belongs to a separate logical unit.

## Resolution

Fixed by adding `tests/conftest.py`, which inserts the plugin root and its `src/`
folder once for the whole session. The per-file `sys.path` inserts in
`test_ai_team_task_pool.py`, `test_ai_team_cancel_acceptance.py`, and
`test_subagent_stop_acceptance.py` were removed, so the bootstrap now has a
single source of truth and a new test file cannot forget it.

The `sys.path.insert` calls inside the generated child program in
`test_subagent_stop_acceptance.py` were kept: that program runs in a separate
process and does not inherit the pytest session's import path.

Evidence, each file run alone:

```text
tests/test_ai_team_tool.py                    72 passed
tests/test_ai_team_task_pool.py               109 passed
tests/test_ai_team_cancel_acceptance.py       3 passed
tests/test_subagent_stop_acceptance.py        4 passed
tests/test_bdd_support.py                     6 passed
tests/test_live_bdd_probe.py                  4 passed
tests/test_team_test_environment.py           2 passed
```

Full suite: `python -m pytest tests/ -q --color=no --ignore=tests/bdd/test_team_live_message_layers.py`
-> 202 passed.

Committed as `59992a7` (`test: bootstrap plugin import paths once in conftest`).

## Status

Resolved.
