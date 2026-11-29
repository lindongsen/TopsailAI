---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
status: resolved
---

# Issue: A single-turn run abandons the turn on an exhausted provider timeout

## Symptom

An interactive agent run configured with a single turn (`times=1`) that exhausts its
`APITimeOutError` retries does not exit with an exception. It abandons the turn,
prompts for input that can never be used, and then ends gracefully when the input
channel reports EOF.

The operator's report:

> `APITimeOutError` retried many times must not directly exit the process. In
> interactive mode it should end only the current turn. When there is only one turn,
> it must exit the process with an exception.

The first sentence was already satisfied. The second was not.

## Root cause

`workspace/agent/agent_shell_base.py` decided recoverability with
`allow_multi_turn_only=times != 1`, which used the turn budget as a boolean proxy for
"is this a multi-turn session". That proxy was applied to the whole recoverable set,
so a provider timeout, a connection failure, a read failure and an expired request
budget all abandoned the turn even when `times=1` left no conversation to return to.

`times` is a turn budget, not a multi-turn flag: `0` means unlimited, `1` means a
single turn and `N` means exactly `N` turns. The current turn is 1-based in
`curr_count`, and the abandon path decrements `curr_count`, so an abandoned turn
never consumes budget. The correct predicate is therefore "does this run still have
turn budget left", not "is `times` different from 1".

## Fix

- Added `_has_remaining_turn_budget(times, curr_count)` returning
  `times == 0 or curr_count < times`.
- Added `_may_abandon_turn(recoverable_error, *, has_turn_budget)` so a spent budget
  blocks request failures while a content verdict stays exempt.
- The guard now requires `_may_abandon_turn(...)` in addition to the interactive and
  main-thread conditions.

## Why a content verdict stays exempt

`RECOVERABLE_CONTENT_ERRORS` holds `LLMSevereRepetitionError`, which is computed from
the response content. A fresh user message can steer the next attempt even when the
budget is spent, so an interactive repetition verdict must keep the session alive in a
single-turn run as well. Two pre-existing tests in
`tests/unit/test_topsailai_workspace_agent_agent_shell_base_content_error.py` pin that
contract, and they failed when the budget rule was first applied to every recoverable
error. The exemption restores the documented behavior instead of rewriting the tests.

## Verification

- `tests/unit/test_topsailai_workspace_agent_agent_shell_base_provider_error.py`:
  53 passed.
- All eight `agent_shell_base` unit suites: 133 passed.
- `tests/bdd/test_single_turn_provider_failure_fatal.py`: 5 passed.
- Neighbouring BDD features (`multiturn_bad_request_survival`,
  `severe_repetition_interactive_recovery`, `db_io_failure_interactive_survival`):
  18 passed together with the new feature.
- Pristine control at `cf5e7c46`: 6 unit tests and 3 BDD scenarios fail there with
  `returned 'failed due to abort by Human'`, which is the reported symptom.

## Deliberate contract change

Three pre-existing unit tests asserted that a `times=1` run abandons a provider or
request failure. They encoded the defect, so they were rewritten to `times=0` with an
explicit `EOFError()` terminator. The single-turn fatality is now asserted by the new
tests instead.
