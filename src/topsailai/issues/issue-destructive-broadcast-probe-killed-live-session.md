---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
---

# A destructive broadcast was executed as a probe and killed a live session

## Symptom

While verifying the new `--all` authorization guard, the probe command
`topsailai_send_control -c stop --yes --all` was executed against the real
`{TOPSAILAI_HOME}/workspace/task` folder. It returned `RC=0`, meaning at least
one live target accepted a real stop.

One live session was terminated:

- session `wa-<session-id>`, pid `<pid>`, name `<session-name>`
- runtime log: `2026-12-08 08:16:18,583 WARNING ... stop requested for
  session=wa-<session-id> pid=<pid>`
- the process is now gone; its metadata keeps `status: running` with
  `end_ts: null`, which is the documented consequence of a forced exit

No other session was affected: the log contains exactly one stop request in that
window, and all 11 previously listed agent PIDs were still alive afterwards.

## Root cause

The probe was written to check exit codes for a guard that *permits* the
combination. Every other case in the same probe was expected to be refused, so
the one case that is accepted was not recognized as destructive. The command was
run against the production task folder because the CLI resolves
`FOLDER_WORKSPACE_TASK` from `TOPSAILAI_HOME` and the probe did not override it.

## Detection gap

The probe asserted exit codes only. `RC=0` was read as "the guard allowed it",
which is true, but the same exit code also means "a real stop was delivered".
Nothing in the probe distinguished "authorization accepted" from "action
executed", and no synthetic target folder was used, so the accepted path reached
live sockets.

## Prevention rule

When probing a guard that authorizes a destructive action, never let the accepted
path run against real targets. Point the probe at a synthetic task folder (patch
`FOLDER_WORKSPACE_TASK` or pass `--socket-path` to a throwaway socket), and treat
`RC=0` on a destructive command as evidence that the action ran, not merely that
the guard allowed it. Assert the refusal cases by exit code and the acceptance
case by a mocked transport, never by a live broadcast.
