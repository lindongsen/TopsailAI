---
maintainer: AI
author: DawsonLin
---

> **Superseded on 2026-12-09 by a Human decision.** The control-channel `stop` handler no
> longer requires `confirm: true`; it accepts an empty payload and terminates, and any
> payload key is rejected with `invalid_payload`. The human-facing confirmation now lives
> entirely in `topsailai_send_control --yes`, which previews by default and sends nothing
> without it. The premise of this issue — that a script caller must discover a payload
> confirmation key — therefore no longer exists. The documentation gap it describes was
> closed in the same change: the `/control` catalog entry and
> `cli/docs/usage/topsailai_send_control.md` both state the new contract. Kept for the
> record rather than deleted, because the reasoning about a silent dry run reporting
> success remains valid for any future action that reintroduces a handler-level gate.

# The `stop` confirmation requirement is documented only in the interactive REPL, so a script caller cannot discover it

## Symptom

`runtime control stop` requires the payload key `confirm: true`. Without it the handler performs a dry
run and terminates nothing. That requirement is stated in exactly one place, and it is the place a
noninteractive caller never reads.

| Surface | States that `stop` needs `confirm: true`? |
|---|---|
| Interactive REPL catalog (`/control` help entry) | **yes** |
| `topsailai runtime control --help` | **no** |

The interactive catalog entry
(`src/topsailai/cli/cli_topsailai/help_text.py:401`) is explicit:

```text
/control.stop ends the target agent process immediately after the response is sent and runs no
cleanup, so the session metadata keeps running; it accepts only the payload key confirm set to the
boolean true, and a request without that confirmation is a dry run that reports the target and
terminates nothing.
```

The noninteractive help does not mention confirmation at all:

```text
$ topsailai runtime control --help | grep -ci "confirm\|dry run"
0
```

It also does not enumerate the supported actions, so a script author reading `--help` learns neither
that `stop` exists as a control action nor that it needs a confirmation key.

## Reproduction

1. Run `topsailai runtime control --help` and search for `confirm`: no match.
2. Run `topsailai runtime control stop -s <session> -p <pid> -a '{}' --json`.
3. The response is `state: "dry_run"`, `confirmed: false`, exit 0, and nothing is terminated.
4. The caller has no way to have learned this from the noninteractive help.

Evidence basis: the `--help` output and the `grep` count above were captured on `staging` at
`/TopsailAI` on 2026-12-08. The dry-run response shape was read from
`src/topsailai/workspace/control_handlers/stop.py:106-125`; the guarded path was exercised against a
nonexistent target, which returned `target_not_found` and therefore proves the argv parsed and the
handler was reached, but the dry-run branch itself was not executed against a live session.

## Root cause

The confirmation guard was added to the control handler, and the documentation was added to the
interactive catalog entry for `/control`, because that is where the action is described to a human
operator.

The noninteractive `runtime control` subcommand has no per-action documentation at all: its help
describes the flags and says `control ACTION_NAME`, without listing actions or their payload
requirements. So there was no natural place for the confirmation note to land, and it did not.

The two surfaces therefore disagree about what a caller can know. A human at the REPL is told; a
script is not.

## Impact

A script or automation that terminates an agent through `runtime control stop` will send `-a '{}'`,
receive `ok` with exit code 0, and conclude the agent was stopped. The agent keeps running.

The failure is silent in the direction that matters: the exit code is 0, the status is `ok`, and the
only evidence that nothing happened is the `state: "dry_run"` field inside the response body, which a
caller that checks only the exit code never reads.

This is not hypothetical for the downstream Agent Cluster project: it classifies a mutation by exit
status, so a dry run reaches its operator as a successful stop. That project avoids the case today
only because its shipped control-action catalog happens to contain no `stop` entry.

## Requested change

Document the confirmation requirement where a noninteractive caller will find it. Two shapes are
acceptable:

- **Enumerate the control actions in `runtime control --help`,** with each action's payload
  requirement, so the subcommand's own help is complete. This is the more useful form, because the
  help currently does not even list which actions exist.
- **At minimum, state the `stop` confirmation requirement in the `-a/--args` help text,** since that
  is the flag whose value carries the confirmation.

Whichever is chosen, the statement should be reachable from `--help` alone, without requiring the
caller to start an interactive session.

## Acceptance criteria

- `topsailai runtime control --help` states that `stop` requires `confirm: true` and that a request
  without it is a dry run.
- A test asserts the help output contains that statement, so a later help rewrite cannot drop it.
- The interactive catalog entry keeps its existing wording, so the two surfaces agree rather than one
  replacing the other.

## Not analyzed here

- Whether the dry-run response should also be distinguishable by exit code. That is a separate
  interface decision: an exit code would make the condition visible to a caller that checks only the
  status, but it would also change the meaning of a currently successful invocation.
- Whether other control actions have payload requirements that are similarly undocumented. Only
  `stop` was checked; a full audit of every action's documented payload was not performed.
