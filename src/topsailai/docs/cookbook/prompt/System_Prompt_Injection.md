---
maintainer: AI
author: DawsonLin
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
---

# System Prompt Injection

How to give the agent deployment-specific instructions that are not in the package under test.

## Why This Exists

The same agent package runs on every node, but a production node needs facts the repository cannot
hold: its release channel, its machine architecture, its operating constraints. Pasting that text
into a project file forces the package to be edited per node, and a fork drifts. Instead the agent
framework has a small number of named entry points that append content to the first system message
when the prompt is built, or place a custom block into the Environment message beside it.

| Entry point | Value shape | Where it lands | Owner |
|---|---|---|---|
| `SYSTEM_PROMPT` | One file path or literal text | The main system prompt (first system message) | `utils/file_tool.py:get_file_content_fuzzy` |
| `SYSTEM_PROMPT_EXTRA_FILES` | `,` or `;` separated file list | The ReAct/PlanAndExecute base prompt (`prompt_extra`) | `prompt_hub/prompt_tool.py:get_extra_prompt` |
| `TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT` | A **command** | Appended to the main system prompt after a `---` separator | `ai_base/prompt_base.py:get_prompt_by_script` |
| `TOPSAILAI_OBTAIN_TOOL_PROMPT_SCRIPT` | A **command** | Appended to the tool prompt after a `---` separator | `ai_base/prompt_base.py:get_prompt_by_script` |
| `ENV_PROMPT` | One file path or literal text | The Environment message (second system message) | `context/prompt_env.py:generate_prompt_for_env` |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` | A **command** | Appended to the Environment message after a `---` separator | `context/prompt_env.py:get_prompt_by_env_script` |

Each of them appends or splices; none of them replaces another. `SYSTEM_PROMPT` is only consulted
when the caller passes no explicit `system_prompt` (`workspace/agent_shell.py`), and a script fragment
is appended after the base prompt with its own `---` line. The full reference for each variable is in
[Environment Variables](../../Environment_Variables.md), so this document records only what a recipe
needs to know.

## Quick Start

A command is needed when the fragment must be computed, not stored. Run the example through the
loader:

```bash
cd /TopsailAI/src
export TOPSAILAI_PROMPT_CHANNEL=staging
export TOPSAILAI_CMD_ENV_KEYS=TOPSAILAI_PROMPT_CHANNEL
export TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT="python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/render_system_prompt/render_system_prompt.py"
uv run python -c "from topsailai.ai_base.prompt_base import PromptBase; print(repr(PromptBase('You are a worker.').system_prompt))"
```

```text
'You are a worker.\n---\nRelease channel: staging\nArchitecture: x86_64'
```

The fragment was printed by the command and appended after `---`; the base prompt is untouched. The
example reads `TOPSAILAI_PROMPT_CHANNEL` from its child environment, which is why
`TOPSAILAI_CMD_ENV_KEYS` has to name that variable. Without it the command receives no such variable
and prints nothing:

```text
'You are a worker.'
```

## Example: Release Channel and Architecture

The example lives at `examples/render_system_prompt/render_system_prompt.py`. One operator runs the
same package on a staging node and a production node, and the model must know which channel it is
acting on and which architecture its commands will run on before it triages an alert. The fragment is
computed on the node, so it cannot be committed.

```python
#!/usr/bin/env python3
"""Render the deployment-specific system prompt fragment for one environment.

Scenario: the same agent package runs on a staging node and on a production node,
and the operator wants the model to know which release channel it is acting on and
which machine architecture it will run commands on before it triages an alert. The
package code is shared, so the fragment cannot live in the repository. It is
printed by this command instead and appended to the system prompt at prompt
construction.
"""

import os
import platform
import sys


def main() -> int:
    """Print the release channel and architecture, or fail when the channel is unset.

    Returns:
        0 after printing the fragment, 1 when the required variable is absent.
    """
    channel = os.environ.get("TOPSAILAI_PROMPT_CHANNEL", "")
    if not channel:
        print("render_system_prompt: TOPSAILAI_PROMPT_CHANNEL is unset", file=sys.stderr)
        return 1

    print(f"Release channel: {channel}")
    print(f"Architecture: {platform.machine()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Run it by hand and the failure is visible:

```bash
env -u TOPSAILAI_PROMPT_CHANNEL python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/render_system_prompt/render_system_prompt.py
```

```text
render_system_prompt: TOPSAILAI_PROMPT_CHANNEL is unset
```

The exit code is `1`. The same failure through the loader does not raise; it leaves the prompt
unchanged:

```text
'You are a worker.'
```

That trade-off is worth stating plainly. The example fails loudly when run by hand, and the framework
silently ignores that failure. A missing fragment therefore never breaks a launch, and it also never
announces itself. Put the check on the node side, or assert the fragment in a launch smoke test, not
on the prompt side.

## Giving a File or Literal Text

`SYSTEM_PROMPT` accepts either one path or the content itself, decided by whether the path exists:

```text
file: ('/tmp/prompt-cookbook-probe/sys.md', 'file system prompt\n')
text: ('', 'literal prompt text')
missing: ('', '/no/such/file.md')
```
A value that does not exist on disk is not an error: the string is used as the prompt text. A typo in
a path therefore becomes a system prompt containing that typo. `ENV_PROMPT` differs: a path-like
value (absolute, or starting with `./` or `../`) that is not a readable regular file contributes no
content and logs a warning, so a momentarily missing document never leaks its path into the prompt.
`ENV_PROMPT` always lands in the Environment message rather than the main system prompt:

```text
literal -> env message: True | main system: False
file -> env message: True
missing path -> no content, warning logged
```

The `ENV_PROMPT` file is read again on every regeneration, so a document whose content changes often
reaches the model at the next refresh point without any additional mechanism.

`SYSTEM_PROMPT_EXTRA_FILES` is different; it is a list and it expects files to exist. Both `,` and `;`
separate entries, the resulting order is not the written order, and a missing file raises:

```text
comma: 'EXTRA-A\n---\n\nEXTRA-B\n---\n\n'
semicolon: 'EXTRA-B\n---\n\nEXTRA-A\n---\n\n'
FileNotFoundError: [Errno 2] No such file or directory: '/tmp/prompt-cookbook-probe/no_such.md'
```

The two orders differ between runs because the list is parsed into a set before reading. Do not rely
on an order to make one file override another; both files are simply concatenated.

The extra-file list is also read once, when `PromptHubExtractor` is built at import time. Assigning
`SYSTEM_PROMPT_EXTRA_FILES` after the import leaves the prompt unchanged:

```text
before: False
after get_extra_prompt: True
after attr: False
```

## The Environment Prompt

A fact that changes while the session runs — whether the maintenance window is open, which node is
primary — cannot live in the main system prompt, because that prompt is built once when the prompt
object is constructed. The framework keeps a second system-prompt category for exactly this: the
environment prompt.

`PromptBase.messages` holds three system-prompt categories: the main/default prompt, the environment
prompt, and the tool prompt. `ENV_PROMPT` and `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` feed the second
one, which is message 1. Immediately before an LLM request the default
`TOPSAILAI_HOOK_BEFORE_LLM_CHAT` handler merges all system-role messages into one leading system
message, so the environment text reaches the model joined to the main and tool prompts with two
newlines.

The main prompt is built once, and the tool prompt is rebuilt only when the tool set changes. `generate_prompt_for_env()` is the Environment message's single funnel: every regeneration reads the `ENV_PROMPT` file and runs `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`, with no cache and no timer. Regeneration timing depends on whether Agent-to-LLM messages persist across turns:

| Point | Persistence disabled (`0`) | Persistence enabled (`1`) |
|---|---|---|
| `PromptBase.__init__` | Builds messages 0, 1 and 2 | Builds messages 0, 1 and 2 |
| `PromptBase.init_prompt()` / `new_session()` | Resets the prompt and regenerates message 1 | Preserves the existing messages and Environment content |
| End of an Agent iteration | Preserves message 1 (the per-iteration trigger is accepted but ignored for now) | Preserves message 1 |
| `LLMChat.chat(need_env_message=True)` | Regenerates message 1 | Preserves message 1 |
| Summary generation request | Passes `need_env_message=False`; no regeneration | Passes `need_env_message=False`; no regeneration |
| Successfully applied summary | Regenerates the active message 1 once | Regenerates the active message 1 once |

A changing fact therefore reaches a preserved Agent context after that context is actually rebuilt by a summary. Without persistence, it continues to reach the model through the existing turn and requested direct-chat refresh points; the end of an ordinary Agent iteration no longer refreshes, because the per-iteration trigger is accepted but ignored for now. The same rule applies to both `ENV_PROMPT` and command-produced Environment content because both use `generate_prompt_for_env()`.

### Launcher-Managed Dynamic Context

`topsailai_launch_agent` can move its configured context from the opening user observation into this Environment message:

```yaml
context_delivery:
  mode: dynamic
  script: "topsailai_launch_agent"
```

The launcher selects the context item normally and configures `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`. An empty or omitted `script` means the default launcher command, which is called with `--print-context`, the selected project workspace, the resolved item, and the effective `--no-base-context` choice. Any other `script` value is used verbatim, with no appended arguments; the launcher exports `TOPSAILAI_PROJECT_WORKSPACE` and `TOPSAILAI_CONTEXT_ITEM` and adds both names to `TOPSAILAI_CMD_ENV_KEYS`, so a custom script reads the workspace and item from the environment. The command carries no cache path, so every Environment refresh re-runs the context-only assembly path and re-reads the configured files, command output, automatic workspace instruction files, and workspace tree. A source document edited while the session runs therefore reaches the model at the next refresh point. The launcher still writes one assembled context file under `{workspace}/.tmp/` for its own launch-time token count, and removes it when the driver exits.

Before launching the driver, the launcher runs the dynamic context command once itself (skipped by `--dry-run`) and prints a `[TopsailAI-Launcher] Warning:` line on stderr when the command exits non-zero, times out, or prints no content. The probe uses the same whitelist environment the command-execution tool gives the script, so a variable the probe sees is a variable the agent's run sees.

This switch does not move tool `OBSERVATION` blocks or automatic `USER.md` content because those are added later by `PromptBase`; they remain in the opening user observation. Opening-observation clear and post-summary release behavior therefore continues to apply only to that residual observation, not to the dynamic Environment content. The environment-script failure contract is unchanged: after one success, a failed or empty result keeps the last successful content of that same command for the process lifetime.

## Example: Maintenance Window in the Environment Prompt

The example lives at `examples/env_prompt_refresh/refresh_env_prompt.py`. An operator runs the agent
during a maintenance window, and the model must know, before it decides whether a restart is safe,
whether the window is open right now and how long it has left. The window itself is a small state
file the operator edits, but "open now" and "minutes remaining" change every minute, so no file can
hold them. The command computes them from the window file and the current clock.

```python
#!/usr/bin/env python3
"""Report whether the maintenance window is open, for the environment prompt.

Scenario: an operator runs the agent during a maintenance window, and the model
must know, before it decides whether a restart is safe, whether the window is
open right now and how long it has left. The window itself is a small state
file the operator edits, but "open now" and "minutes remaining" change every
minute, so no file can hold them. This command computes them from the window
file and the current clock and prints them for the environment prompt.
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

WINDOW_ENV = "TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE"


def _read_window(path: Path) -> tuple[datetime, datetime]:
    """Parse the start and end timestamps from the window state file.

    Args:
        path: The window state file.

    Returns:
        The start and end timestamps.

    Raises:
        ValueError: When the file does not hold two offset-aware ISO 8601
            timestamps in ascending order.
    """
    lines = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(lines) != 2:
        raise ValueError("expected two lines: start and end")
    start = datetime.fromisoformat(lines[0])
    end = datetime.fromisoformat(lines[1])
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("timestamps must carry a UTC offset")
    if end <= start:
        raise ValueError("end must be later than start")
    return start, end


def main() -> int:
    """Print the window state and the minutes remaining, or fail loudly.

    Returns:
        0 after printing the fragment, 1 when the window file is unusable.
    """
    raw = os.getenv(WINDOW_ENV, "").strip()
    if not raw:
        print(f"refresh_env_prompt: {WINDOW_ENV} is unset", file=sys.stderr)
        return 1
    path = Path(raw)
    if not path.is_file():
        print(f"refresh_env_prompt: {raw} is not a readable file", file=sys.stderr)
        return 1
    try:
        start, end = _read_window(path)
    except ValueError as exc:
        print(f"refresh_env_prompt: {raw}: {exc}", file=sys.stderr)
        return 1

    now = datetime.now(timezone.utc)
    if now < start:
        state = "CLOSED"
        detail = f"opens in {int((start - now).total_seconds() // 60)} minutes"
    elif now >= end:
        state = "CLOSED"
        detail = "the window has ended"
    else:
        state = "OPEN"
        detail = f"{int((end - now).total_seconds() // 60)} minutes remaining"
    print(f"Maintenance window: {start.isoformat()} .. {end.isoformat()}")
    print(f"State: {state}, {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

The window file holds two offset-aware ISO 8601 timestamps, start then end, one per line:

```text
2026-12-27T22:00:00+00:00
2026-12-28T02:00:00+00:00
```

Run the command by hand and the state is printed:

```bash
export TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE=/tmp/env-prompt-cookbook/window.txt
python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/env_prompt_refresh/refresh_env_prompt.py
```

```text
Maintenance window: 2026-12-27T22:00:00+00:00 .. 2026-12-28T02:00:00+00:00
State: OPEN, 154 minutes remaining
```

The minutes depend on the clock at the moment of the run. An ended window prints
`State: CLOSED, the window has ended`, and a window that has not started prints
`State: CLOSED, opens in N minutes`.

The failure path is loud when run by hand:

```bash
env -u TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/env_prompt_refresh/refresh_env_prompt.py
```

```text
refresh_env_prompt: TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE is unset
```

The exit code is `1`. A malformed window file fails the same way:

```bash
printf 'not-a-timestamp\n' > /tmp/env-prompt-cookbook/bad.txt
TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE=/tmp/env-prompt-cookbook/bad.txt python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/env_prompt_refresh/refresh_env_prompt.py
```

```text
refresh_env_prompt: /tmp/env-prompt-cookbook/bad.txt: expected two lines: start and end
```

## Wiring the Command Into the Environment Message

Point `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` at the command and name the window variable in
`TOPSAILAI_CMD_ENV_KEYS`, because the command is a new process and inherits only the allowlisted
child environment:

```bash
cd /TopsailAI/src
export TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE=/tmp/env-prompt-cookbook/window.txt
export TOPSAILAI_CMD_ENV_KEYS=TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE
export TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT="python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/env_prompt_refresh/refresh_env_prompt.py"
uv run python -c "from topsailai.context.prompt_env import generate_prompt_for_env; print(generate_prompt_for_env().split('PWD=\n')[-1])"
```

```text
Maintenance window: 2026-12-27T22:00:00+00:00 .. 2026-12-28T02:00:00+00:00
State: OPEN, 153 minutes remaining
```

Without `TOPSAILAI_CMD_ENV_KEYS` the command receives no window variable, exits `1`, and the
framework logs a warning and contributes nothing:

```text
TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT produced no content: cmd=python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/env_prompt_refresh/refresh_env_prompt.py, ret=(1, '', 'refresh_env_prompt: TOPSAILAI_COOKBOOK_MAINTENANCE_WINDOW_FILE is unset\n'), contributing no content
```

The environment message still renders; only the fragment is missing.

A failure after a successful run is different: the command already produced a fragment, so the
framework keeps it and the environment prompt is unchanged. Break the window file and call again:

```text
first: 'Maintenance window: 2026-12-27T22:00:00+00:00 .. 2026-12-28T02:00:00+00:00\nState: OPEN, 128 minutes remaining'
after failure: 'Maintenance window: 2026-12-27T22:00:00+00:00 .. 2026-12-28T02:00:00+00:00\nState: OPEN, 128 minutes remaining'
```

The warning says so: `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT produced no content: cmd=..., ret=(1, '',
'...'), keeping the previously obtained content`. The retained fragment belongs to the command that
produced it, so changing `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` to a command that fails contributes
nothing instead of inheriting the old output, and clearing the variable drops the retained value.
It lives for the process lifetime only, so a new process starts with nothing to keep.

Two calls with a changed window file show the refresh:

```text
first: '\nMaintenance window: 2026-12-28T02:00:00+00:00 .. 2026-12-28T04:00:00+00:00\nState: CLOSED, opens in 160 minutes'
second: '\nMaintenance window: 2026-12-28T00:00:00+00:00 .. 2026-12-28T23:00:00+00:00\nState: CLOSED, opens in 40 minutes'
```

The same holds for an `ENV_PROMPT` file: rewriting the file between two calls changes the message
(`FIRST-CONTENT` then `SECOND-CONTENT`).

`ENV_PROMPT` and the command compose. The command output is appended after the `ENV_PROMPT` content
with a `---` line, and is used alone when `ENV_PROMPT` is empty:

```text
'\nRestart is allowed only inside the maintenance window.\n---\nMaintenance window: 2026-12-27T22:00:00+00:00 .. 2026-12-28T02:00:00+00:00\nState: OPEN, 153 minutes remaining'
```

Use `ENV_PROMPT` for the rule that does not change and the command for the fact that does.

## Pitfalls of a Refreshing Prompt

- **No cache means the command runs on every regeneration.** A command that costs a second costs a
  second per Agent iteration. Keep it cheap, or move the expensive part into a file that `ENV_PROMPT`
  reads.
- **The child environment is allowlisted.** Only `HOME`, `PYTHONPATH`, `PATH`, `HOSTNAME`, `SHELL`,
  `GOCACHE`, `GOPATH`, `GOMODCACHE` and the names in `TOPSAILAI_CMD_ENV_KEYS` reach the command. A
  variable exported in the operator's shell is not visible to it.
- **A file path in the script variable is not a script.** The value is run by a shell, so a document
  path produces `Permission denied` and a warning, not the document:
  `ret=(126, '', '/usr/bin/bash: line 1: /tmp/env-prompt-cookbook/window.txt: Permission denied\n')`.
- **A daemonizing command can outlive the timeout.** The 60-second timeout fires, but the cleanup
  path waits for the stdout pipe without a timeout, so a command that escapes the process group
  (`setsid`, `ssh -f`) can block past it. Measured: `exec_cmd("setsid sh -c 'sleep 4' &", timeout=1)`
  raised `TimeoutExpired` after 4.0 seconds. Do not start a daemon from a prompt command.
- **A timeout is logged, not raised.** Unlike the system and tool prompt scripts, a timeout here
  logs a warning, because this command runs on every regeneration and an exception would abort the
  Agent iteration. Measured on a first run: `sleep 65` produced
  `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT failed: Command 'sleep 65' timed out after 60 seconds, contributing no content`
  after 60.1 seconds. After a successful run the same timeout logs
  `..., keeping the previously obtained content` and the fragment stays in the prompt.
- **A failed run keeps the last successful output of the same command.** A non-zero exit, empty
  stdout, timeout or exception returns the content that command last produced, so a transient
  failure leaves the environment prompt unchanged. The retained value lives for the process lifetime
  only, is dropped when `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` is cleared, and is never inherited by a
  different command. On the first run, or after the command changed, there is nothing to keep and
  the fragment is empty.
- **A path-like `ENV_PROMPT` that is missing contributes nothing.** An absolute path, or one starting
  with `./` or `../`, that is not a readable regular file logs a warning and adds no content. A bare
  name that is not a file is used as literal text, so `ENV_PROMPT=ops.md` with no such file becomes
  the prompt text `ops.md`. Relative paths resolve against `TOPSAILAI_WORK_FOLDER`.

## What Is Not the System Prompt

Two names look like system-prompt switches and are not.

- **`settings.yaml` `context:`** is not an environment variable and does not enter the system prompt.
  The launcher reads the configured sources and writes their combined text into
  `TOPSAILAI_CONTEXT_USER_MESSAGE` (through a file under `{workspace}/.tmp/`), and
  `PromptBase._build_context_message()` turns that into the opening user observation. Probed: the
  marker appears in a `user` message, never in a system message.
- **`TOPSAILAI_SYSTEM_PROMPT`** is not a user-facing switch. The `ai_team` plugin writes the launch
  state temp prompt path into it next to `SYSTEM_PROMPT`, and `ai_team/member_agent.py` reads it only
  to detect a precomposed team prompt. Setting it by hand changes nothing for a normal launch.

## Requirements and Limitations

| Requirement | Behavior |
|---|---|
| `TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT` is a command | The value is run by a shell; a file path in it produces no output and is silently ignored. |
| Command timeout | 60 seconds. A command that exceeds it raises `TimeoutExpired` out of `PromptBase(...)`; it is not silently ignored. |
| Command failure | Non-zero exit, empty stdout, or an unset variable all yield an empty fragment. |
| Command child environment | Only `HOME`, `PYTHONPATH`, `PATH`, `HOSTNAME`, `SHELL`, `GOCACHE`, `GOPATH`, `GOMODCACHE` and the keys named in `TOPSAILAI_CMD_ENV_KEYS` are inherited. |
| Runs per construction | Once per `PromptBase` construction. Two constructions ran the command twice. |
| Separator | The fragment is appended as `"\n---\n" + stdout.strip()`. |
| `SYSTEM_PROMPT_EXTRA_FILES` separator | Both `,` and `;`; the order of entries is not preserved. |
| `SYSTEM_PROMPT_EXTRA_FILES` missing file | Raises `FileNotFoundError` while the prompt module is imported. |
| Load timing of `SYSTEM_PROMPT_EXTRA_FILES` | Read at import time. Setting it after import has no effect (`False` before, `True` through `get_extra_prompt()`, `False` through the base prompt attribute). |
| `SYSTEM_PROMPT` missing path | Used as literal text, not reported. |
| `ENV_PROMPT` missing path | Contributes no content and logs a warning; relative values resolve against `TOPSAILAI_WORK_FOLDER`. |
| `ENV_PROMPT` refresh | The file is read on every regeneration, so changing content reaches the model at the next refresh point. |
| `ENV_PROMPT` placement | The Environment message, not the main system prompt (`True` in message 1, `False` in message 0). |
| A file path in `TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT` | Ignored silently, as shown in Quick Start. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` is a command | The value is run by a shell; a file path in it produces no output and logs a warning (`ret=(126, '', '... Permission denied\n')`), unlike the system prompt script. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` timeout cleanup | The 60-second timeout fires, but the cleanup waits for the stdout pipe without a timeout, so a command that escapes the process group (`setsid`, `ssh -f`) can block past it. Measured: `exec_cmd("setsid sh -c 'sleep 4' &", timeout=1)` raised `TimeoutExpired` after 4.0 seconds. |
| `ENV_PROMPT` refresh points | Always at `PromptBase.__init__` and after each applied summary. With `TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS=0`, also at `PromptBase.init_prompt()` / `new_session()` and `LLMChat.chat(need_env_message=True)`. The end of an ordinary Agent iteration calls the refresh entry point with the per-iteration trigger, which is accepted but ignored for now, so it does not regenerate. With persistence enabled, those ordinary refreshes preserve the existing message. Summary generation requests pass `need_env_message=False`; regeneration occurs only after successful application. |
| `ENV_PROMPT` bare name | A value that is not path-like and is not a file is used as literal text, so `ENV_PROMPT=ops.md` with no such file becomes the prompt text `ops.md`. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` timeout | 60 seconds. Unlike the other prompt scripts, a timeout is logged instead of raised, because this command runs on every regeneration. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` failure | A non-zero exit, empty stdout, timeout or exception logs a warning and keeps the content the same command last produced successfully, so a transient failure leaves the environment prompt unchanged. The retained value lives for the process lifetime only, is dropped when the variable is cleared, and is never inherited by a different command; on the first run, or after the command changed, the fragment is empty. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` refresh | Runs on every regeneration of the environment prompt, so changed output reaches the model at the next refresh point. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` placement | The Environment message, after the `ENV_PROMPT` content with a `---` separator, or alone when `ENV_PROMPT` is empty. |

The child-environment row is the trap that costs the most time: a command is a new process, so a
variable exported in the operator's shell is not automatically visible to it. Add the name to
`TOPSAILAI_CMD_ENV_KEYS` and the same command starts working.

The load-timing row has the same shape. `prompt_extra` is a class attribute evaluated when
`prompt_hub.prompt_tool` is imported, so an interactive session cannot pick up a changed file list
without a restart.

## Related Documents

- [Environment Variables](../../Environment_Variables.md) — full reference for `SYSTEM_PROMPT`, `SYSTEM_PROMPT_EXTRA_FILES`, `ENV_PROMPT`, `TOPSAILAI_OBTAIN_SYSTEM_PROMPT_SCRIPT`, `TOPSAILAI_OBTAIN_TOOL_PROMPT_SCRIPT`, `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`, and `TOPSAILAI_CMD_ENV_KEYS`
- [External Custom Tools](../tool/External_Custom_Tools.md) — the same model for functions the model may call
- [External Custom Skills](../skill/External_Custom_Skills.md) — procedures injected into the prompt at startup
- [Plugin Mechanisms](../../../features/feature-plugin-mechanisms.md) — how plugins, hooks, and events differ
- [Launcher context sources](../../../cli/docs/usage/topsailai_launch_agent.md) — how `settings.yaml` `context:` becomes the opening user message
