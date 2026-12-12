---
maintainer: AI
author: DawsonLin
---
# An empty `--socket-path` bypasses the stop broadcast guard and fans out to every session

## Status

Resolved on 2026-12-08. Confirmed as a real defect and reproduced before any
edit: on an isolated synthetic home holding three fake `*.session.stdout` +
`*.session.sock` pairs, `-c stop --yes --socket-path ''` and
`-c stop --yes --socket-path=` both exited non-zero after attempting all three
targets, printing `[ERROR] All 3 targets failed:` with every discovered socket
path, while `-c stop --yes` alone was correctly refused with the guard message.
The targets failed only because the fixtures are regular files rather than real
sockets, so the dispatch decision was the defect.

The fix adds `_socket_override()` as the single normalizer for the option and
reads it at all three sites: `get_params()`, `_guard_broadcast()` and `main()`.
A supplied blank value is now refused with exit `1` before any socket is opened,
so "supplied" and "non-blank" are the same fact and the guard and the dispatcher
cannot disagree again. Whitespace-only values are refused by the same rule.

Verified with 9 new unit tests (all 9 fail against the restored old
implementation, while the 2 tests pinning unchanged behaviour stay green), the
module suite at 83 passed, the full unit suite at 5156 passed with 2 pre-existing
unrelated failures reproduced against the unmodified file, and the shipped
`../bin/topsailai_send_control` wrapper exiting `1` for both blank spellings.

## Symptom

`_guard_broadcast()` decides whether a confirmed `stop` is targeted by testing
`socket_path is not None`. `main()` decides whether to use the override by
testing truthiness. An empty string satisfies the first and fails the second, so
the request is authorized as targeted and then dispatched as a broadcast.

Measured on an isolated synthetic home containing three fake
`*.session.stdout` + `*.session.sock` pairs, so no live agent was reachable:

| Invocation | Result |
| --- | --- |
| `-c stop` | dry run, nothing sent |
| `-c stop --yes` | refused, exit 1 |
| `-c stop --yes --all` | allowed, 3 targets attempted |
| `-c stop --yes -s wa-fake1` | allowed, 1 target |
| `-c stop --yes --all -s wa-fake1` | refused, exit 1 |
| `-c stop --yes -s ''` | exit 1, no matching target |
| `-c stop --yes -p ''` | exit 1, no matching target |
| **`-c stop --yes --socket-path ''`** | **exit 0, guard bypassed, 3 targets attempted** |
| **`-c stop --yes --socket-path=`** | **exit 0, guard bypassed, 3 targets attempted** |
| `-c stop --yes --socket-path /nonexistent.sock` | 1 target, `control endpoint missing` |

The two bypassing rows printed `[ERROR] All 3 targets failed:` followed by all
three discovered socket paths, which proves the fan-out happened rather than a
single-target attempt. The targets failed only because the probe fixtures are
regular files, not real sockets; the dispatch decision is the defect.

## Defect location

`cli/topsailai_send_control.py`, 532 lines at `a5fb2705`.

- `:389` — `targeted = session_id is not None or pid is not None or socket_path is not None`
  An empty string is not `None`, so the guard classifies the request as targeted.
- `:470` — `if socket_path_override:`
  An empty string is falsy, so the request falls through to
  `discover_socket_paths()` at `:473` and fans out.
- `:354` — `DESTRUCTIVE_ACTIONS = ("stop",)`

One parameter, two different emptiness tests. The guard and the dispatch
disagree about the same value.

## Why the existing tests do not catch it

`tests/unit/topsailai_send_control/test_topsailai_send_control.py:747`
parametrizes the conflict cases as:

```python
[["-s", "sess"], ["-p", "123"], ["--socket-path", "/tmp/x.sock"]],
```

No case passes an empty value for any of the three targeting options. A grep for
`socket-path", ""` across the CLI unit tests and
`tests/bdd/features/control_stop.feature` returns nothing, so the empty spelling
is untested in both layers.

## Impact

A confirmed `stop` reaches every discovered session while the guard reports the
request as targeted. This is the same defect class as the original report: a
destructive action reaching targets the caller did not name. The blast radius is
every agent on the host, and the failure is silent because the guard's own
message never appears.

## Suggested direction, not a conclusion

- Reject an empty `--socket-path` in the guard, or make both sites use one
  predicate. Prefer a single shared helper so the two cannot drift again.
- Note that a whitespace-only value (`--socket-path ' '`) does **not** broadcast:
  it is truthy, so it takes the single-target branch and reports
  `control endpoint missing`. Only the empty string is a broadcast risk, so a
  fix that only rejects whitespace would not close this.
- Add a parametrized case for `--socket-path ""` and `--socket-path=` to the
  broadcast-authorization tests.

## Not in scope here

Two related gaps were found during the same analysis and belong to the core-code
project, not to this workspace:

- Discovery checks only that the socket file exists, never that a process is
  listening, so a dead socket still enters the candidate set. A reusable probe
  already exists at `context/session_activity.py:78 observe_control_endpoint()`.
- The stop log records the victim's session and pid but not the caller's
  identity, because `ControlContext` has no peer field and
  `server.py:203` discards the peer address from `accept()`.

## Environment

- Host: a Linux development host (name redacted)
- File: `cli/topsailai_send_control.py` (532 lines)
- Verified at: `a5fb2705`
- Date: 2026-12-08
