---
maintainer: AI
author: DawsonLin
workspace: <plugin-workspace>
ProjectFolder: <plugin-workspace>
ProjectRootFolder: <plugin-workspace>
ProjectCode: ai-team
programming_language: python
---

# Grandchild cancel tests race on an empty pid file

## Reported symptom

`test_cancel_kills_a_grandchild_after_the_direct_child_is_reaped` failed once
during a full suite run:

```text
ValueError: invalid literal for int() with base 10: ''
```

The same test passed on re-run and in isolation, so the failure looked random.

## Root cause

The child publishes its pid with:

```python
open(sys.argv[1], 'w').write(str(os.getpid()))
```

`open(path, 'w')` creates the file before the write completes. The parent waited
only for the file to exist:

```python
while time.monotonic() < deadline and not pid_file.exists():
    time.sleep(0.02)
grandchild = int(pid_file.read_text(encoding="utf-8"))
```

The existence check can therefore succeed while the file is still empty, and
`int("")` raises `ValueError`. The window is short, which is why the failure was
intermittent rather than constant.

`test_cancel_kills_a_grandchild_that_ignores_sigterm` used the identical pattern
and carried the same latent race.

## Detection gap

The tests assert process-tree behaviour, not pid publication, so a failure in the
setup phase looked like a flaky test rather than a defect in the test itself. The
race only appears when the scheduler happens to preempt the child between
`open` and `write`, so repeated passing runs gave false confidence.

## Fix

Added `_wait_for_pid_file`, which polls the file content until it holds a
parseable integer and fails with an explicit message when the deadline expires.
Both grandchild tests now use it.

## Evidence

Direct proof that the helper handles the exact window, and that the old logic
reproduces the reported error on the same state:

```text
helper returned: 4242
OLD logic fails as reported: invalid literal for int() with base 10: ''
```

Repeated runs of both tests: 20 iterations, `pass=20 fail=0`.

Full suite: `python -m pytest tests/ -q --color=no --ignore=tests/bdd/test_team_live_message_layers.py`
-> 202 passed.

Committed as `72733a5` (`test: wait for a complete pid file instead of its existence`).

## Constraints for the fix

- Do not modify unrelated dirty files owned by other agents.
- No `git reset`, `git checkout`, `git add -f`, `git push -f`.
- Temporary files and test artifacts go under `ai_team/.tmp`.
- No `killall` / `pkill -f`; address processes by exact PID.

## Status

Resolved.
