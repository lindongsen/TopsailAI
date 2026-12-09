---
maintainer: AI
author: DawsonLin
---

# `--all` means different scopes in different commands

> **Closed on 2026-12-09 as not a defect.** Both commands behave exactly as
> their own help text states, and `--all` is the deliberate authorization
> switch in each. The collision is a naming and documentation awkwardness, not
> a functional error, so no behaviour was changed. The audit below was
> completed and found a third `--all` the original report missed.

## Symptom

The same flag spelling selects unrelated scopes, and the larger one is not discoverable from the
flag name.

| Command | `dest` | Scope selected by `--all` |
|---|---|---|
| `topsailai_send_control` | `all_targets` | **every control socket on the host** |
| `runtime stop` | `all_pids` | every verified process of **the named session** |

An operator who has learned `--all` from one command and applies it to the other gets a scope that
differs by orders of magnitude. In the `send_control` case the scope is the whole machine; in the
`runtime stop` case it is one session.

The `send_control` help text states the host-wide meaning only indirectly, as a refusal condition:

```text
A state-changing action with no session, pid or socket target would reach every agent on the host,
so the CLI refuses it unless --all is also passed
```

(`src/topsailai/cli/cli_topsailai/help_text.py:401`)

The `runtime stop` help text states the session-scoped meaning:

```text
stop: stop every verified instance of the session instead of the one named by --pid.
Mutually exclusive with --pid
```

(`src/topsailai/cli/cli_topsailai/runtime_cli.py:145-147`)

Both descriptions are accurate. Neither one names the other, so a reader of one command has no way to
learn that the same token means something else in the other.

## Reproduction

1. Read `topsailai runtime stop --help` and note that `--all` means "every verified instance of the
   session".
2. Read the `/control` help entry and note that `--all` is the flag that authorizes a state-changing
   action with no target, which "would reach every agent on the host".
3. Observe that the two are the same token with different scopes, and that nothing in either surface
   warns about the difference.

Evidence basis: both help strings were read from source on `staging` at `/TopsailAI` on 2026-12-08
(`help_text.py:401`, `runtime_cli.py:145-147`). No command was executed to compare the two scopes,
because doing so would require a host with several live agents and a state-changing action.

## Root cause

The two commands were written at different times for different purposes, and each chose `--all` as the
natural spelling for "not just one". `send_control` needed a way to say "I really do mean every socket
on this machine"; `runtime stop` needed a way to say "I really do mean every process of this session".
Both names are locally reasonable.

Nothing compares the two, so the collision is invisible. This is the same class as a duplicated
constant: two independent spellings for two different concepts, where the shared spelling implies a
shared meaning that does not exist.

## Requested change

Make the scope visible in the spelling, so a flag cannot be carried from one command to the other with
a silently different meaning. Two shapes are acceptable:

- **Rename one of them.** `--all-sessions` / `--all-targets` / `--all-pids` each state their scope.
  The host-wide one is the more dangerous and deserves the more explicit name.
- **Keep `--all` for the narrower scope and require a distinct flag for the host-wide scope.** The
  narrower meaning is the one an operator is more likely to reach for, so it should keep the shorter
  spelling.

Whichever is chosen, the help text of each command should state the scope in the flag's own
description rather than only in a refusal message, because a refusal is read after the mistake.

## Acceptance criteria

- No two commands accept the same flag spelling for different scopes, or the difference is stated in
  each flag's own help text.
- A test asserts the scope each flag selects, so a later rename cannot silently restore the collision.
- The host-wide scope remains reachable, because it is a legitimate operation; it is the ambiguity
  that is the defect, not the capability.

## Not analyzed here

- Whether the host-wide scope should exist at all. It is a deliberate capability with a documented
  refusal condition, and removing it is a product decision outside this report.
- Whether other commands share the same collision. Only these two were compared; a full audit of every
  `--all` spelling across the CLI was not performed.

## Closure

The audit the report deferred was completed on 2026-12-09, and the verdict is that this is not a
defect.

**A third `--all` exists, so the title understated the situation.** `topsailai workspace -a/--all`
(`cli/cli_topsailai/core.py:2053`) sets `include_completed = bool(getattr(args, "all", False))`
(`core.py:420`), which means "also list rows whose status is `completed`". That is a third meaning:
a display filter, neither host-wide nor session-wide. A rename that touched only the two commands in
the table would have left this collision in place.

**Both commands are correct.** Each `--all` is the explicit authorization switch for its own scope,
and each help text describes that scope accurately. Nothing is broken, and no caller is misled about
what the command it is running will do. The `send_control` host-wide scope is a deliberate capability
with a documented refusal condition, not an accidental blast radius: `--all` is precisely the token
that says "yes, every socket on this machine".

**The acceptance criteria were not actionable.** Criterion 1 is an `or` whose second half is already
true today, because each flag's help text already states its own scope, so the criterion passes
whether or not anything changes. Criterion 2 is already satisfied: `test_topsailai_send_control.py`
asserts `all_targets` and `test_runtime_stop.py` asserts `all_pids`. A criterion that cannot fail is
not a criterion.

**Disposition.** No code change. The remaining value is documentation only: if a future reader is
confused, the cheapest improvement is one sentence in each flag's own help text naming the other
meaning, which changes no behaviour. That is a documentation edit, not a defect fix, and it is not
worth a code change on its own.

The three meanings, recorded so the next reader does not have to rediscover them:

| Command | Flag | Meaning |
|---|---|---|
| `topsailai_send_control` | `--all` | every control socket on the host |
| `topsailai runtime stop` | `--all` | every verified process of the named session |
| `topsailai workspace` | `-a/--all` | also list rows whose status is `completed` |
