---
maintainer: AI
author: DawsonLin
---

# `session history` reports success for a session that does not exist

> **Resolved on 2026-12-09.** `session history` now reports an absent session as
> `session_not_found` with exit status `3`, on both the JSON and the
> human-readable path, and the backing script `topsailai_retrieve_messages`
> enforces the same distinction when called directly. An existing session with
> no stored messages still returns `ok: true`, an empty list, and exit `0`.

## Symptom

`session history` answers `ok: true` with exit code 0 for a session identifier the provider does not
know. The caller cannot distinguish "this session has no messages" from "this session does not exist".

Measured on `staging` at `/TopsailAI`, 2026-12-08:

```text
$ topsailai session history no-such-session-xyz --json
{"ok": true, "exit_code": 0, "action": "history", "session_id": "no-such-session-xyz",
 "message_count": 0, "messages": [], "error_code": null, "message": null}
$ echo $?
0
```

The sibling command answers differently for the same identifier:

```text
$ topsailai session info no-such-session-xyz --json
{ "session_id": "no-such-session-xyz", ... }
$ echo $?
1
```

So one command in the same family reports absence and the other reports an empty success.

## Reproduction

1. Choose a session identifier that does not exist.
2. Run `topsailai session history <id> --json`: `ok: true`, `message_count: 0`, exit 0.
3. Run `topsailai session info <id> --json`: exit 1.

Both commands were executed for this report; the outputs above are the actual captured results.

## Root cause

`session history` treats "no rows returned" as a successful empty result. A history read that finds no
messages and a history read whose session does not exist both produce an empty message list, and the
command reports the empty list without first establishing that the session exists.

`session info` does establish it, which is why the two disagree.

The failure direction is the dangerous one: a caller that trusts `ok` and the exit code concludes the
session exists and simply has no messages. That is a claim nobody made.

## Impact

Any consumer that reads `session history` without a separate existence check will present a
nonexistent session as an empty one. The downstream Agent Cluster project already compensates by
calling `session info` first and mapping its `error_code` to a not-found result
(`providers/topsailai/src/query.go:499-510`), which costs an extra provider call on every messages
read purely to recover a distinction this command discards.

That workaround is evidence of the defect rather than a fix for it: every other consumer must
reproduce the same extra call, and a consumer that does not will silently misreport.

## Requested change

Make `session history` distinguish the two outcomes, consistently with `session info`:

- A session the provider does not know returns a non-zero exit and a machine-readable error code, so a
  caller can tell absence from emptiness without a second call.
- A session that exists with no messages keeps returning `ok: true` and an empty list, because that is
  a real answer.

The distinction must be made inside the command, not left to callers, because only the command knows
which of the two it observed.

## Acceptance criteria

- `session history` on an unknown session returns a non-zero exit and a stable error code.
- `session history` on a known session with no messages returns `ok: true`, an empty list, and exit 0.
- A test covers both cases, and the unknown-session test fails if the distinction is removed.
- The error code matches the one `session info` uses for the same condition, so one condition has one
  code.

## Resolution

The distinction is made at the layer that observes it, and it is enforced twice so no entry point
keeps the old behaviour.

- `cli/ai_retrieve_messages.py` probes `manager.get_session(session_id)` before reading messages and
  exits with `_SESSION_NOT_FOUND` (`3`) when the session is absent. The probe reuses the manager built
  from the same `--db-conn`, so a session in a custom database is not misreported as missing. This is
  the standalone entry point `topsailai_retrieve_messages`, which is on `PATH` and can be called
  without going through `session history`.
- `cli/cli_topsailai/session_cli.py` maps that exit status to `error_code: "session_not_found"` in the
  JSON document and returns the same status, instead of folding it into `history_unavailable`.
- The human-readable path is covered too. Before the fix it printed a single bare newline and exited
  `0`, which was worse than the JSON path because there was no `message_count` to raise suspicion. It
  now prints `Session not found: <id>` and exits `3`.
- `session_not_found` is the code `topsailai_session_info.py` already uses, so one condition has one
  code as the acceptance criteria require.

Verified on 2026-12-09:

```text
$ topsailai session history no-such-session-xyz --json
{"ok": false, "exit_code": 3, "action": "history", "session_id": "no-such-session-xyz",
 "message_count": null, "messages": null, "error_code": "session_not_found",
 "message": "Session not found: no-such-session-xyz"}
$ echo $?
3

$ topsailai session history no-such-session-xyz
Session not found: no-such-session-xyz
$ echo $?
3

$ topsailai session history 20261013134507 --json
{"ok": true, "exit_code": 0, ..., "message_count": 17, ...}
$ echo $?
0
```

Tests: `tests/unit/ai_retrieve_messages/test_ai_retrieve_messages.py` gains
`TestMainSessionNotFound` (absent session on both output paths, existing-but-empty still succeeds,
probe reuses the given connection), and `tests/unit/topsailai/test_session_cli.py` gains the
`session_not_found` classification cases. The negative control was run: disabling the existence probe
made exactly three of the new tests fail, so they observe the distinction rather than merely passing.

`docs/usage/topsailai_session.md` records exit status `3` for `history` and states the
empty-versus-absent contract.

## Not analyzed here

- Whether other read commands in the same family share this behaviour. Only `session history` and
  `session info` were compared; a full audit of every read command's not-found behaviour was not
  performed.
- Whether the downstream workaround should be removed once this is fixed. That is a change in the
  consuming project and belongs to its own review.
