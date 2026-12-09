---
maintainer: AI
author: DawsonLin
---

> **Partly superseded on 2026-12-09 by a Human decision.** The premise that
> `runtime control stop` requires a payload confirmation is no longer true: the
> control-channel handler accepts an empty payload and terminates, and the
> human-facing confirmation lives entirely in `topsailai_send_control --yes`.
> The asymmetry this issue reports is therefore narrower than described, and the
> remaining half is still open by design: `runtime stop -p PID` and
> `runtime stop --all` keep their current behaviour, because naming one exact
> verified session and PID is itself the explicit act, and the Human explicitly
> declined to add a new flag there. The `--all` scope question is tracked
> separately in `all-flag-means-two-different-scopes.md`. Kept for the record,
> because the reasoning about a larger blast radius carrying a weaker guard
> remains valid for any future batch surface.

# `runtime stop --all` terminates a whole session's processes with no confirmation, while the single-target path requires one

## Symptom

Two termination surfaces in the same CLI disagree about how much destruction needs an explicit
confirmation, and the disagreement runs the wrong way: the surface with the larger blast radius has
the weaker guard.

| Surface | Scope of destruction | Confirmation required |
|---|---|---|
| `runtime control stop` | one process | **yes** — payload key `confirm: true`, otherwise a dry run |
| `runtime stop -p PID` | one process | no |
| `runtime stop --all` | **every verified process of the session** | **no** |

`runtime control stop` is guarded at the handler
(`src/topsailai/workspace/control_handlers/stop.py:56,106,122`): without `confirm: true` it returns
`status: "ok"`, `state: "dry_run"`, `confirmed: false` and terminates nothing. The handler docstring
states the reason the guard lives there rather than in the CLI: "`/control.stop` and any direct socket
caller reach this handler without passing through the CLI flag."

`runtime stop --all` reaches the same class of irreversible action through a different entry point and
has no equivalent guard. `_run_stop_all`
(`src/topsailai/cli/cli_topsailai/runtime_stop.py:442-500`) collects every verified candidate and
signals each one. The only precondition in the argument parser is mutual exclusion with `--pid`
(`:374-383`):

```text
if all_pids and pid is not None:
    # A caller who named one process did not ask for the whole session, and
    # silently widening the request would signal processes never named.
    ... "A PID and --all are mutually exclusive" ... return 2
```

That guard prevents *widening* a named target. It does not ask whether the caller meant to terminate
every process of the session.

## Reproduction

1. Start a session with a manager agent and at least one task agent, so the session owns several
   verified processes.
2. Run `topsailai runtime stop -s <session_id> --all --json`.
3. Every verified instance of the session is signalled. No confirmation was requested at any point.

Contrast with the guarded path:

1. Run `topsailai runtime control stop -s <session_id> -p <pid> -a '{}' --json`.
2. The response is `state: "dry_run"`, `confirmed: false`, and nothing is terminated. The caller must
   resend with `-a '{"confirm": true}'`.

Evidence basis, stated precisely: the asymmetry was established by reading the two code paths on
`staging` at `/TopsailAI` on 2026-12-08, and the guarded path's dry-run behaviour was confirmed by
executing `runtime control stop` against a nonexistent target (which returned `target_not_found`, i.e.
the argv parsed and the handler was reached). The batch path was **not** executed against a live
multi-process session for this report; the claim rests on `_run_stop_all` having no confirmation
parameter and no confirmation check.

## Root cause

The confirmation guard was added to the control-channel handler, because that handler is reachable
from `/control.stop` and from direct socket callers that never pass through a CLI flag. The guard was
therefore placed at the narrowest choke point for *that* entry point.

`runtime stop` is a separate entry point that does not route through the control handler. It resolves
targets from the task directory and signals them directly, so it never reaches the guarded code. When
`--all` was added to it, the batch case inherited the unguarded path.

The two entry points were each locally correct. The pair is not: one irreversible action is guarded
and the other, with a larger scope, is not.

## Requested change

Decide one policy and apply it to both entry points. Two shapes are acceptable, and the choice is a
product decision rather than an implementation detail:

- **Guard the batch path.** Require an explicit confirmation for `--all`, symmetric with
  `runtime control stop`. A dry run that lists the candidates it would signal is the natural form,
  because the operator needs to see how many processes the request reaches before authorizing it.
- **Guard both, or neither, by scope.** If the policy is "one exact verified process needs no
  confirmation, because the operator named it", then the same reasoning must not silently extend to
  "every process of the session". The scope is what changes, so the scope is what must be confirmed.

Whichever is chosen, the guard belongs where every caller reaches it, not only in the CLI flag
parser, for the same reason the control handler's docstring already gives.

## Acceptance criteria

- A batch termination request without explicit confirmation terminates nothing and reports the
  candidates it would have signalled.
- A batch termination request with explicit confirmation signals exactly the candidates it reported.
- The single-target path keeps its current behaviour, so an operator who named one process is not
  asked to confirm a scope they did not request.
- A test asserts that the unconfirmed batch request leaves every candidate alive, and that the test
  fails when the guard is removed.

## Not analyzed here

- Whether `--graceful` should share the same confirmation policy. Graceful delivery has its own
  preconditions (idle session lock, agent waiting on its input pipe) and is not the same action as a
  forced signal, so it is a separate decision.
- Whether the confirmation should be a payload key, a CLI flag, or both. The control handler uses a
  payload key because socket callers bypass flags; `runtime stop` has no socket caller, so a flag may
  be sufficient there. That is an interface decision for the owner of this CLI.
