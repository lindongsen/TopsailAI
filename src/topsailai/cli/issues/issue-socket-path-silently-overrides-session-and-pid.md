---
maintainer: AI
author: DawsonLin
---
# `--socket-path` silently discards `--session_id` and `--pid`

## Status

Open. Found while reviewing the blank `--socket-path` bypass
(`done/issue-empty-socket-path-bypasses-stop-broadcast-guard.md`). That issue is
resolved and is a different defect: it concerned a blank value being read as
"no override". This one concerns a non-blank value being read as "ignore every
other targeting option".

## Summary

`main()` chooses between the override and discovery with a single branch:

```python
if socket_path_override is not None:
    targets = [os.path.abspath(socket_path_override)]
else:
    targets, matched, unreachable = _discover(...)
```

When `--socket-path` is supplied, `--session_id` and `--pid` are never consulted.
They are not rejected, not warned about, and not cross-checked against the
override. The request is sent to the override path even when the caller named a
different session, so the two options disagree silently and the override wins.

This is the same class of defect as the resolved blank-path issue: two places
read one value through different tests. There, the guard tested `is not None`
while the dispatcher tested truthiness. Here, the dispatcher tests
`is not None` and then discards the sibling targeting options entirely.

## Reproduction

Two reachable endpoints in an isolated directory, so no live agent is addressed:

```text
/tmp/sp_probe/sess0.2000.session.stdout + sess0.2000.session.sock
/tmp/sp_probe/sess1.2001.session.stdout + sess1.2001.session.sock
```

`send_control_request` replaced with a recorder, then:

```text
-c heartbeat -s sess0 --socket-path /tmp/sp_probe/sess1.2001.session.sock
```

Observed:

```text
TARGETS USED: ['/tmp/sp_probe/sess1.2001.session.sock']
session_id given: sess0  -> expected sess0.2000.session.sock
```

The request reached `sess1` while the caller asked for `sess0`. Exit code was
`0`, so nothing signalled that the named session was ignored.

## Why it matters

`--session_id` is the option an operator reaches for when they want one specific
session. A stale or copy-pasted `--socket-path` in the same command silently
redirects the request to a different session, and the exit code reports success.
For a read-only action the result is a wrong answer attributed to the wrong
session. For a mutating action the result is a state change applied to a session
the operator did not name.

The broadcast guard does not help here. The request is genuinely targeted, so
the guard is satisfied; the defect is that it is targeted at the wrong session.

## Contrast with `--all`

`--all` combined with any targeting option is already refused:

```text
[ERROR] --all conflicts with --session_id, --pid and --socket-path. Drop one of them.
```

So the project already treats "two targeting options at once" as a mistake worth
refusing. `--socket-path` with `--session_id` or `--pid` is the same mistake and
is currently accepted.

## Suggested direction

Advisory only. Either shape is consistent with the existing `--all` refusal:

1. Refuse `--socket-path` combined with `--session_id` or `--pid`, reusing the
   wording and the pre-discovery placement of the existing `--all` conflict
   check, so a refused request opens no socket.
2. Keep the combination but require the override to agree with the named
   session, refusing when the override path does not belong to it.

Shape 1 is smaller and matches the existing convention. Shape 2 needs a rule for
matching a path to a session, which the codebase does not currently have.

## Scope note

The blank-value normalizer `_socket_override()` is the right place to read the
option, and this fix should extend it rather than add a second normalizer. Do not
reintroduce a separate emptiness test.

## Not covered here

Whether a `--socket-path` pointing at a socket outside the task folder should be
allowed at all is a separate question and is not part of this issue.
