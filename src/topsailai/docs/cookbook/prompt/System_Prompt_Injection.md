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
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` is a command | The value is run by a shell; a file path in it produces no output and is silently ignored. |
| `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` timeout | 60 seconds. Unlike the other prompt scripts, a timeout is logged and contributes no content instead of raising, because this command runs on every regeneration. |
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
