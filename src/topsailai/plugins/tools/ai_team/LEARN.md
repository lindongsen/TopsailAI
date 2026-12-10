# Lessons Learned

Lessons the agent discovered in this project: root causes, detection failures, and
reusable pitfalls. Human-directed rules belong in `MEMORY.md`, not here.

## A process group id must be captured at spawn, not probed at cancel time

### Trigger

`_cancel_agent_process` originally probed the group id when a cancel arrived. A
member that forked a SIGTERM-ignoring grandchild and then exited left the group
alive with no probeable parent, so `os.getpgid` raised `ProcessLookupError`, the
cancel reported `already_exited`, and the grandchild survived as an orphan.

### Root cause

`os.getpgid(pid)` answers for a live process, not for a process group. Once the
direct child is reaped its pid no longer names anything, even though the group it
led and every surviving member of that group still exist. Probing at cancel time
therefore measures the wrong object at the wrong moment.

### Detection gap

The first implementation judged liveness from `process.poll()`, which reports only
the direct child. A reaped child made the tree look empty, so the escalation path
never ran and the orphan was invisible to every test that checked only the child's
exit status.

### Prevention rule

Capture the group id at spawn time, while the child is certainly alive, and store
it beside the process handle. Judge liveness with `os.killpg(pgid, 0)` rather than
the child's poll state, treat `PermissionError` as alive so escalation still
happens, and escalate SIGTERM to SIGKILL after a bounded grace period. Verify with
a fixture whose grandchild ignores SIGTERM and whose direct child exits first,
because that is the only shape that exposes the defect.

## A cancel that only signals the direct child leaves the real work running

### Trigger

`_stop_process` sent SIGTERM to `process.pid`. A member that had spawned a helper
kept working after the cancel reported success, because the helper was a separate
process in the same group and never received the signal.

### Root cause

A member is a process tree, not a process. `subprocess.Popen` with
`start_new_session=True` makes the child a group leader, so its descendants share
the group but not the pid. Signalling the pid reaches exactly one process.

### Detection gap

The cancel receipt reported the outcome of the signal it sent, and the signal
succeeded, so every assertion on the return value passed while the tree was still
alive. Nothing compared the receipt against the actual process table.

### Prevention rule

Signal the group with `os.killpg(pgid, sig)` and confirm the whole tree is gone
with `os.killpg(pgid, 0)` before reporting a terminal outcome. Only fall back to
`process.kill()` when the child is not a group leader, and refuse rather than
guess when the captured pgid does not equal the child pid. Prove the fix with a
fixture that has a grandchild, because a single-process fixture cannot distinguish
the two implementations.

## A control handler's ok does not mean the instruction did its job

### Trigger

`btw` reported `ok` whenever the `call_instruction` control request returned
`status="ok"`. The handler sets that status as soon as the instruction ran, but
`/ctx.btw` itself returns a plain string and answers
`no active agent, cannot add Agent2LLM message` when the member has no live
agent. A message that was never added to the context was therefore reported as
delivered.

### Root cause

The transport acknowledgement and the business outcome were treated as one
fact. `call_instruction` acknowledges that the instruction was invoked, not that
it succeeded, because the instruction's return value is passed through as an
opaque `result` string.

### Detection gap

Every test asserted on the request payload and on `status == "ok"`, and the
double always returned a success string. Nothing exercised the instruction's own
failure reply, so the gap was invisible while the happy path passed.

### Prevention rule

When a control action returns an opaque `result`, check that result against the
instruction's documented success reply before reporting success, and treat any
other reply as a failure. Add a test that feeds the instruction's own failure
string through the success status, because that is the only case that
distinguishes the two implementations.

## A support script resolves the plugin root by the wrong number of parent hops

### Trigger

A test fixture script lives under `tests/bdd/support/` and locates the plugin
root with `$(dirname "$0")/../..`.

### Root cause

`tests/bdd/support/` is three levels below the plugin root, not two. The
expression resolved to `tests/`, so the script looked for `tests/ai-team`, which
does not exist.

### Detection gap

The isolated run passed because the earlier hardcoded absolute path was still in
effect. The defect only appeared after switching to the relative path, and only
the full suite exercised the startup script from a different working directory.

### Prevention rule

Count the hops from the script's own directory to the target, then assert the
resolved path exists before using it, for example `test -x "$root/ai-team"`.
Never rely on an isolated run to validate a path expression that the full suite
resolves differently.

## A mock member that echoes its task envelope produces no result file

### Trigger

A scripted mock LLM answers a member request by returning the member's task text
verbatim.

### Root cause

The task text carries a `topsailai.task` marker. Echoing it back makes the
framework treat the reply as another task envelope instead of a final answer, so
no result file is written and the manager reports that the member may be
suspended.

### Detection gap

The assertion only checked that the expected text appeared somewhere in the
reply, which an echoed envelope also satisfies. Nothing asserted that a result
file existed or that the manager received a member result.

### Prevention rule

A mock member must return only the payload the scenario asked for, never the
envelope it received. Assert on the manager's observed member result, not on a
substring of the raw reply, because an echoed envelope contains the same
substring.

## A manager-only denylist must not be forwarded to members

### Trigger

`team_wxbot.env` set `TOPSAILAI_DISABLED_TOOLS=cmd_tool` so the manager could not run
shell commands. Every delegated member then had no `cmd_tool` either, so a member could
not run a command or report back over the CLI.

### Root cause

`_build_agent_environment` built the child value as
`"ai_team;" + manager_value + ";" + legacy_value`. The stated purpose of that line is the
recursion guard — a member must not invoke this plugin again — but it also carried the
manager's whole policy down. `topsailai/tools/base/init.py` checks `DISABLED_TOOLS`
before `ENABLED_TOOLS`, so a member's own `TOPSAILAI_ENABLED_TOOLS=cmd_tool,+` could not
re-admit the tool: the inherited denylist won.

### Detection gap

The asymmetry was invisible because the same function already cleared
`TOPSAILAI_ENABLED_TOOLS` and `ENABLED_TOOLS` for the member. Clearing one direction and
forwarding the other looked deliberate, and the documentation described the forwarding as
the recursion guard, so a reader concluded the guard was all it did. No test asserted the
child's denylist value at all.

### Prevention rule

When a parent process builds a child environment, forward only the entries the child
needs, never the parent's whole policy list. Keep the guard as a fixed value
(`TOPSAILAI_DISABLED_TOOLS=ai_team`) and clear the legacy alias, then let the child's own
configuration file decide the rest — the launcher sources it after the parent builds the
environment, so it is the last word. Assert the child's exact value in a test, including
that a parent-only entry is absent, because a substring check on the guard passes even
when the leak is present.
