---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
---

# Live Agent Acceptance Tests Under tmux

How to prove a user-visible behavior by launching a real agent process inside
tmux against the loopback mock LLM server, driving it through a real terminal,
and asserting on the on-disk artifacts it produced.

This document is the method. It states when the method is required, how to build
the harness, and which traps make a run look green while proving nothing.

## When this method is required

Use it when the behavior under test only exists in a live interactive process:

- an approval prompt that a human must answer, including the timeout path;
- anything that reads a real terminal, such as `sys.stdin.isatty()` branches;
- a capability whose evidence is a file written by a process that must start,
  run, and exit normally;
- a scenario where the assertion target is the artifact an operator reads after
  the fact, not a value returned to a caller.

Do not use it for pure local logic. Threshold arithmetic, formatting, path
resolution, and parsing of already-obtained strings belong in fast in-process
tests. A live run costs seconds to minutes and adds a terminal, a port, and a
child process to the failure surface.

## Why tmux, and why a mock server

**tmux is mandatory, not a convenience.** An interactive process reads from a
terminal that a plain subprocess does not provide. Launched directly, it hangs,
loses its prompt, or exits on EOF, and the resulting evidence does not reflect
real interactive behavior. tmux supplies a real pseudo-terminal and a stable,
inspectable pane, so the run exercises the same path a human uses and the
captured output is trustworthy. The project rule in `MEMORY.md` requires this
for every interactive-mode test.

**The mock server is mandatory for the same reason BDD requires it.** A real
model answers in seconds and non-deterministically, so a scenario cannot control
which tool the agent calls or when. `tests/mock/llm_mock_server.py` answers over
real HTTP with a scripted response, so the agent's tool choice is fixed and the
run is repeatable.

## Harness structure

Three files, kept separate so startup and interaction can be re-run
independently. All of them live under `.tmp/`, which is git-ignored.

| File | Responsibility |
|---|---|
| `mock_launcher.py` | Build `MockServerConfig`, bind port `0`, publish the bound port, serve |
| `startup.sh` | Start the mock, wait for readiness, export the agent environment, run the agent |
| `interact.sh` | Wait for the prompt, send the answer through tmux, wait for exit, report the code |

### The mock server CLI cannot script tool calls

`parse_args()` exposes only `--host`, `--port`, `--model`, `--reply`,
`--chars-per-token`, `--cache-capacity`, and `--request-body-capacity`.
`tool_call_responses` exists only on `MockServerConfig`, so a scenario that needs
the agent to call a tool must construct the config in Python rather than pass
flags:

```python
from tests.mock.llm_mock_server import MockServerConfig, create_server

TOOL_CALL = {
    "id": "call_mock_1",
    "type": "function",
    "function": {
        "name": "get_file_size",
        "arguments": json.dumps({"file_path": "/tmp/denied-e2e-target.txt"}),
    },
}

server = create_server(MockServerConfig(port=0, tool_call_responses=((TOOL_CALL,),)))
```

`tool_call_responses` is indexed by request number, so the first request returns
the first tuple. A second request returns `None` and the server falls back to
`reply`, which is what lets the agent finish after the tool result.

### Publish the bound port instead of guessing it

Bind port `0` so concurrent runs never collide, then write the actual port to a
file and poll that file. Never `sleep` and assume the server is ready:

```python
port = server.server_address[1]
Path(port_file).write_text(str(port))
```

`startup.sh` polls the file, then polls the health endpoint, and only then starts
the agent. A fixed sleep is the most common cause of a run that fails for
harness reasons and looks like a product defect.

### Export the tool-call switch explicitly

`TOPSAILAI_USE_TOOL_CALLS` defaults to `0`. `customize_for_llm()` in
`topsailai/__init__.py` forces it to `1` only when `OPENAI_MODEL` starts with a
prefix listed in `TOPSAILAI_USE_TOOL_CALLS_MODEL_PREFIXES` (default
`minimax,gpt`). The mock model name `topsailai-mock` matches neither, so a
scenario that expects native `tool_calls` must export the variable itself:

```bash
export TOPSAILAI_USE_TOOL_CALLS=1
```

Without it the agent never emits a tool call, the approval gate is never
reached, and the scenario passes while testing nothing.

### Drive the prompt through the pane, not through a pipe

The approval prompt is written to the terminal and the answer is read from
stdin. `LocalApprovalTransport.send_request` spawns its stdin reader when
`sys.stdin.isatty()` is true **or** a thread-local
`agent_runtime_input_with_timeout` is registered, which is why the prompt works
inside tmux and not under a plain pipe.

`interact.sh` polls the agent log for the prompt marker, then sends the answer:

```bash
tmux send-keys -t "$SESSION" "deny" Enter
```

Poll for the marker rather than sleeping, because the prompt appears only after
the model request, the tool-call parse, and the rule match have all completed.

### Capture the exit code in its own file

The pane output is not a reliable place to read an exit status. Have
`startup.sh` write it explicitly, and have `interact.sh` poll for that file:

```bash
python cli/agent_chat.py
echo $? > "$RUN_DIR/agent.exit"
```

### Trap the teardown so no mock survives

`startup.sh` traps `EXIT` and kills the exact mock PID it started. Killing by
name is forbidden, and a leaked mock keeps its port and its thread alive for
every later run.

## Assertion target

Read the JSONL events file the production file backend wrote. Its path follows
the session convention:

```text
{session_id}.{pid}.session.events      when a session id is available
topsailai.{pid}.session.events         otherwise
```

Both live under the task folder. `TOPSAILAI_EVENTS_FILE_PATH` overrides the
location when a scenario needs a fixed path.

Assert on the file, not on the pane. The pane proves the prompt was displayed;
the file proves what the process recorded, which is what an operator reads after
the fact. Count event types and inspect payloads:

```python
types = {}
for line in open(events_path):
    event = json.loads(line)
    types[event["event_type"]] = types.get(event["event_type"], 0) + 1
```

## Scenario matrix

The matrix below was executed for the denied-approval audit feature. It is the
shape to copy: one row per branch that can produce a different record set.

| Scenario | Setup | Expected record set |
|---|---|---|
| Human refuses | rule `mode="require"`, answer `deny` | `tool_approval.request`, `tool_approval.decision`, `tool_call.denied` with `decision_by="user"`; no `tool_call.start` or `tool_call.end` |
| Timeout resolves to deny | rule `timeout=3`, `policy="deny"`, no answer | same three records with `decision_by="policy"` |
| Human approves | rule `mode="require"`, answer `approve` | `tool_call.start` and `tool_call.end` paired by `call_id`; no `tool_call.denied` |
| Rule bypasses approval | rule `mode="bypass"` | `tool_call.start` and `tool_call.end` only; no approval records |
| Exclusion filter | `--no-tool-calls` on the events reader | payload events excluded, diagnostic events still visible |

The timeout row is not redundant with the refusal row. A timeout is converted
into `denied` by `apply_timeout_policy`, so `status` alone cannot distinguish
"a human said no" from "nobody answered". Only a field such as `decision_by`
separates them, and only a live run can produce the timeout branch.

## Pitfalls

- **A fixed sleep instead of a readiness poll.** The most common false failure.
  Poll the port file, the health endpoint, the prompt marker, and the exit file.
- **Forgetting `TOPSAILAI_USE_TOOL_CALLS=1`.** The run completes, the events file
  exists, and no tool call was ever made.
- **Reading the exit code from the pane.** Scrollback is truncated and the code
  is not a line of output.
- **Killing the mock by name.** Use the exact PID captured at startup.
- **Asserting only on the pane.** The prompt proves display, not persistence.
- **Reusing one run directory for several scenarios.** Each scenario needs its
  own events file, port file, and exit file, or records from one run appear in
  another's assertion.
- **Leaving the tmux session alive.** Kill the exact session name after the run,
  and confirm with `tmux ls` that only unrelated sessions remain.

## Verification commands

Run the mock server and the agent from the project folder, with the source root
on `PYTHONPATH`:

```bash
cd /TopsailAI/src/topsailai
export PYTHONPATH=/TopsailAI/src/topsailai/cli:/TopsailAI/src
tmux new-session -d -s "$SESSION" "bash .tmp/e2e/startup.sh"
bash .tmp/e2e/interact.sh
```

Confirm the run left nothing behind:

```bash
tmux ls
ps -eo pid,cmd | grep -i "mock_launcher\|llm_mock_server" | grep -v grep
```

## Relationship to the other test layers

| Layer | Proves | Where |
|---|---|---|
| Unit | local logic and single functions | `tests/unit/` |
| BDD | user-visible behavior over the real HTTP/SSE boundary | `tests/bdd/`, conventions in `tests/bdd.md` |
| Live tmux | behavior that only exists in a running interactive process | this document |

A live run supplements the other layers; it does not replace them. When a live
run confirms repeatable behavior that can be automated in-process, convert it
into a BDD scenario and keep the live run only for the part that genuinely needs
a terminal.
