---
maintainer: AI
author: DawsonLin
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
---

# Dynamic Environment Prompt

How to keep the launcher's context in the Environment message so a fact that changes while the
agent works reaches the model again.

## Why This Exists

`topsailai_launch_agent` reads its `settings.yaml` `context:` sources once, at launch, and passes
the assembled text in `TOPSAILAI_CONTEXT_USER_MESSAGE`, which becomes the opening user observation.
That is right for a rule that never changes and wrong for a fact that does: the branch the agent is
about to commit on, the release channel the node is serving, the maintenance window that is open
right now. The observation is written once, so a fact captured there is stale by the second turn.

`context_delivery` moves that same assembled context out of the opening observation and into the
Environment message, where it is regenerated at every refresh point. The launcher does not need a
second configuration format: it points `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` at a command that
re-assembles the context, and the framework runs that command again whenever it rebuilds the
Environment message. The mechanism itself, its refresh points and its failure contract are recorded
in [System Prompt Injection](System_Prompt_Injection.md) and
[Launcher context sources](../../../cli/docs/usage/topsailai_launch_agent.md); this document is the
recipe for using it.

## The Setting

`context_delivery` is a top-level key in the project's `.topsailai/settings.yaml`:

```yaml
context_delivery:
  mode: dynamic
  script: "topsailai_launch_agent"
```

| Key | Meaning |
|---|---|
| `mode` | `static` (the default, and what an omitted section means) keeps the context in the opening user observation. `dynamic` moves it to the Environment message. |
| `script` | The command that re-assembles the context. Empty or omitted means the default launcher command. Any other value is used verbatim, with no appended arguments. |

The section is read only at the top level. A `context_delivery` nested under `environment.<item>` is
not a delivery setting: it is merged as an ordinary environment key and the mode stays `static`.

An invalid value stops the launcher before it starts the driver:

```text
topsailai_launch_agent.py: error: 'context_delivery.mode' must be one of: static, dynamic
topsailai_launch_agent.py: error: 'context_delivery' must be a mapping
topsailai_launch_agent.py: error: 'context_delivery.script' must be a string command
```

## The Script Hook

In dynamic mode the launcher sets `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` and clears
`TOPSAILAI_CONTEXT_USER_MESSAGE`, so the context is no longer in the opening observation.

**The default command.** When `script` is empty or omitted, the launcher builds the command itself
and appends the arguments that reproduce the normal launch's selection: `--print-context`, the
project workspace, the resolved item, and `--no-base-context` when that flag was given. A script
whose name is the launcher (`topsailai_launch_agent`, `topsailai_launch_agent.py`, or
`topsailai.cli.topsailai_launch_agent`) is treated as the default and still receives those
arguments.

**A custom command.** Any other `script` value is used verbatim: it owns its own arguments. The
launcher exports `TOPSAILAI_PROJECT_WORKSPACE` and `TOPSAILAI_CONTEXT_ITEM` and adds both names to
`TOPSAILAI_CMD_ENV_KEYS`, because the command runs in a child process that inherits only the
allowlisted environment.

**What the command must print.** Its standard output is the fragment. It is appended to the
Environment message after the `ENV_PROMPT` content with a `---` separator, or used alone when
`ENV_PROMPT` is empty. A non-zero exit, empty stdout, or a run past the 60-second timeout logs a
warning and keeps the content the same command last produced successfully.

**The pre-launch probe.** Before starting the driver the launcher runs the command once itself and
prints a `[TopsailAI-Launcher] Warning:` line on stderr when it exits non-zero, times out, or prints
nothing. The probe uses the same whitelist environment the command-execution tool gives the script,
so a variable the probe sees is a variable the agent's run sees.

## Example: Minimal Dynamic Context

The smallest change is to select the mode and let the default command do the work. The workspace
holds one context source:

```yaml
context_delivery:
  mode: dynamic
context:
  _:
    - "release.md"
```

```text
Release channel: staging
```

The launcher's own context-only assembly path is what the default command runs, so the rendered
prompt is the same text the static mode would have put in the observation:

```bash
cd /TopsailAI/src/topsailai
uv run python cli/topsailai_launch_agent.py --project-workspace /tmp/dyn-context-cookbook/min --item _ --print-context
```

```text
> File: /tmp/dyn-context-cookbook/min/release.md > START
Release channel: staging

> File: /tmp/dyn-context-cookbook/min/release.md > END

---

# Workspace Folder Structure
> /tmp/dyn-context-cookbook/min
.
└── release.md
```

The driver receives the command and the two names the default command needs:

```text
TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT=topsailai_launch_agent --print-context --project-workspace /tmp/dyn-context-cookbook/min --item _
TOPSAILAI_CONTEXT_ITEM=_
TOPSAILAI_CONTEXT_USER_MESSAGE=
TOPSAILAI_CMD_ENV_KEYS=
TOPSAILAI_PROJECT_WORKSPACE=/tmp/dyn-context-cookbook/min
```

`TOPSAILAI_CMD_ENV_KEYS` stays empty here because the default command is the launcher itself and
needs no extra variable. A custom script gets both names added:

```text
TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT=python3 /tmp/dyn-context-cookbook/dump_env.py
TOPSAILAI_CONTEXT_ITEM=_
TOPSAILAI_CONTEXT_USER_MESSAGE=
TOPSAILAI_CMD_ENV_KEYS=TOPSAILAI_PROJECT_WORKSPACE;TOPSAILAI_CONTEXT_ITEM
TOPSAILAI_PROJECT_WORKSPACE=/tmp/dyn-context-cookbook/customenv
```

Existing keys are kept and the two names are appended, so a script that also needs its own variable
still sees it: `TOPSAILAI_CMD_ENV_KEYS=MY_VAR;OTHER_VAR;TOPSAILAI_PROJECT_WORKSPACE;TOPSAILAI_CONTEXT_ITEM`.

## Example: Git State at Every Refresh

The example lives at `examples/dynamic_context/git_state_context.py`. An operator asks the agent to
commit a finished change, and the model must know which branch it is on and whether the working tree
is dirty before it stages anything. The launcher's context sources are files and commands read once
per assembly, and the tree changes while the agent works, so the fact has to be recomputed at every
Environment refresh. This command reads the workspace and the selected context item from the
environment and prints the branch and the dirty-file count.

```python
#!/usr/bin/env python3
"""Report the git branch and working-tree state for the dynamic environment prompt.

Scenario: an operator asks the agent to commit a finished change, and the model
must know which branch it is on and whether the working tree is dirty before it
stages anything. The launcher's context sources are files and commands read once
per assembly, and the tree changes while the agent works, so the fact has to be
recomputed at every Environment refresh. This command reads the workspace and
the selected context item from the environment and prints the branch and the
dirty-file count.
"""

import os
import subprocess
import sys
from pathlib import Path

WORKSPACE_ENV = "TOPSAILAI_PROJECT_WORKSPACE"
ITEM_ENV = "TOPSAILAI_CONTEXT_ITEM"
MAX_LISTED_PATHS = 10


def _git(workspace: Path, *args: str) -> str:
    """Run one read-only git command in the workspace and return its stdout.

    Args:
        workspace: The project workspace directory.
        args: The git subcommand and its arguments.

    Returns:
        The standard output with only the trailing newline removed, so a
        porcelain status line keeps its leading space.

    Raises:
        RuntimeError: When git exits non-zero.
    """
    result = subprocess.run(
        ["git", "-C", str(workspace), *args],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "").strip() or "git failed")
    return result.stdout.rstrip("\n")


def main() -> int:
    """Print the branch and dirty-file count, or fail loudly.

    Returns:
        0 after printing the fragment, 1 when the workspace is unusable.
    """
    raw = os.getenv(WORKSPACE_ENV, "").strip()
    if not raw:
        print(f"git_state_context: {WORKSPACE_ENV} is unset", file=sys.stderr)
        return 1
    workspace = Path(raw)
    if not workspace.is_dir():
        print(f"git_state_context: {raw} is not a directory", file=sys.stderr)
        return 1
    try:
        branch = _git(workspace, "rev-parse", "--abbrev-ref", "HEAD").strip()
        status = _git(workspace, "status", "--porcelain")
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"git_state_context: {raw}: {exc}", file=sys.stderr)
        return 1

    paths = [line[3:] for line in status.splitlines() if line.strip()]
    item = os.getenv(ITEM_ENV, "").strip() or "(unset)"
    print(f"Context item: {item}")
    print(f"Git branch: {branch}")
    print(f"Dirty files: {len(paths)}")
    for path in paths[:MAX_LISTED_PATHS]:
        print(f"  {path}")
    if len(paths) > MAX_LISTED_PATHS:
        print(f"  ... and {len(paths) - MAX_LISTED_PATHS} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Run it by hand in a workspace with one modified file:

```bash
TOPSAILAI_PROJECT_WORKSPACE=/tmp/dyn-context-cookbook/gitws TOPSAILAI_CONTEXT_ITEM=_ python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/dynamic_context/git_state_context.py
```

```text
Context item: _
Git branch: main
Dirty files: 1
  NOTES.md
```

The failure path is loud when run by hand. Without the workspace variable:

```bash
env -u TOPSAILAI_PROJECT_WORKSPACE python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/dynamic_context/git_state_context.py
```

```text
git_state_context: TOPSAILAI_PROJECT_WORKSPACE is unset
```

The exit code is `1`. A directory that is not a git repository fails the same way:

```bash
TOPSAILAI_PROJECT_WORKSPACE=/tmp python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/dynamic_context/git_state_context.py
```

```text
git_state_context: /tmp: fatal: not a git repository (or any of the parent directories): .git
```

Point the launcher at the script and the fragment lands in the Environment message:

```yaml
context_delivery:
  mode: dynamic
  script: "python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/dynamic_context/git_state_context.py"
```

The launcher adds the two names to `TOPSAILAI_CMD_ENV_KEYS`, so the script sees the workspace and
the item without any further configuration. Through the loader the fragment is appended after the
`PWD=` line:

```bash
cd /TopsailAI/src
TOPSAILAI_PROJECT_WORKSPACE=/tmp/dyn-context-cookbook/gitws \
TOPSAILAI_CONTEXT_ITEM=_ \
TOPSAILAI_CMD_ENV_KEYS=TOPSAILAI_PROJECT_WORKSPACE\;TOPSAILAI_CONTEXT_ITEM \
TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT="python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/dynamic_context/git_state_context.py" \
uv run python -c "from topsailai.context.prompt_env import generate_prompt_for_env; print(generate_prompt_for_env().split('PWD=\n')[-1])"
```

```text

Context item: _
Git branch: main
Dirty files: 1
  NOTES.md
```

Without the workspace variable the command exits `1` and the framework logs a warning and
contributes nothing:

```text
WARNING:topsailai.context.prompt_env:TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT produced no content: cmd=python3 /TopsailAI/src/topsailai/docs/cookbook/prompt/examples/dynamic_context/git_state_context.py, ret=(1, '', 'git_state_context: TOPSAILAI_PROJECT_WORKSPACE is unset\n'), contributing no content
```

The environment message still renders; only the fragment is missing.

## Example: One Item, Base Context Dropped

A project with a shared base context and a per-item context keeps both in dynamic mode. The item is
selected at launch and the default command re-assembles the same selection:

```yaml
context_delivery:
  mode: dynamic
context:
  _:
    - "base.md"
  release:
    - "release.md"
```

```text
Base rule
```

```text
Release channel: staging
```

```bash
cd /TopsailAI/src/topsailai
uv run python cli/topsailai_launch_agent.py --project-workspace /tmp/dyn-context-cookbook/scen --item release --print-context
```

```text
> File: /tmp/dyn-context-cookbook/scen/base.md > START
Base rule

> File: /tmp/dyn-context-cookbook/scen/base.md > END

> File: /tmp/dyn-context-cookbook/scen/release.md > START
Release channel: staging

> File: /tmp/dyn-context-cookbook/scen/release.md > END

---

# Workspace Folder Structure
> /tmp/dyn-context-cookbook/scen
.
├── base.md
└── release.md
```

`--no-base-context` is carried into the default command, so the base sources and the automatic
workspace instruction files are dropped from every refresh, not only from the launch:

```bash
cd /TopsailAI/src/topsailai
uv run python cli/topsailai_launch_agent.py --project-workspace /tmp/dyn-context-cookbook/scen --item release --no-base-context --print-context
```

```text
> File: /tmp/dyn-context-cookbook/scen/release.md > START
Release channel: staging

> File: /tmp/dyn-context-cookbook/scen/release.md > END

---

# Workspace Folder Structure
> /tmp/dyn-context-cookbook/scen
.
├── base.md
└── release.md
```

The command the driver receives shows the flag:

```text
TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT=topsailai_launch_agent --print-context --project-workspace /tmp/dyn-context-cookbook/nbc --item release --no-base-context
```

## Verifying the Rendered Prompt

`--print-context` runs the context-only assembly path and prints it to stdout, so it shows exactly
what the default command will print on every refresh. Launcher progress lines go to stderr, so
stdout carries only the context. It cannot be combined with `--dry-run`:

```text
topsailai_launch_agent.py: error: --dry-run cannot be combined with --print-context/--output-file
```

A custom script is verified by running it with the two variables the launcher exports, as shown in
the git-state example. The pre-launch probe reports a broken command before the driver starts:

```text
[TopsailAI-Launcher] Warning: dynamic context command exited with 2: python3: can't open file '/no/such/script.py': [Errno 2] No such file or directory
[TopsailAI-Launcher] Warning: dynamic context command produced no content: python3 -c pass
[TopsailAI-Launcher] Warning: dynamic context command timed out after 60s: sleep 70
```

The timeout run took 66 seconds of wall time before the warning appeared.

## Pitfalls and Limits

| Fact | Behavior |
|---|---|
| Refresh | The command carries no cache path, so every Environment refresh re-runs the context-only assembly path and re-reads the configured files, command output, automatic workspace instruction files, and workspace tree. Editing a source document between two assemblies changes the fragment: `FIRST has rule one: True`, then `SECOND has rule one: False` and `SECOND has rule two: True`. |
| Refresh points | The Environment message is regenerated at `PromptBase.__init__` and after each applied summary; with `TOPSAILAI_AGENT2LLM_KEEP_MESSAGES_ACROSS_TURNS=0` also at `init_prompt()` / `new_session()` and `LLMChat.chat(need_env_message=True)`. The end of an ordinary Agent iteration does not regenerate it. |
| Timeout | 60 seconds. A timeout is logged, not raised, because the command runs on every regeneration. |
| Failure | A non-zero exit, empty stdout, timeout or exception logs a warning and keeps the content the same command last produced successfully. The retained value lives for the process lifetime only, is dropped when the variable is cleared, and is never inherited by a different command. |
| Child environment | Only `HOME`, `PYTHONPATH`, `PATH`, `HOSTNAME`, `SHELL`, `GOCACHE`, `GOPATH`, `GOMODCACHE` and the names in `TOPSAILAI_CMD_ENV_KEYS` reach the command. The launcher adds `TOPSAILAI_PROJECT_WORKSPACE` and `TOPSAILAI_CONTEXT_ITEM` for a custom script; any other variable must be named in `TOPSAILAI_CMD_ENV_KEYS` yourself. |
| Default script detection | A script whose name is `topsailai_launch_agent`, `topsailai_launch_agent.py`, or `topsailai.cli.topsailai_launch_agent` is treated as the default and still receives `--print-context`, the workspace, the item, and `--no-base-context`. |
| Custom script arguments | A custom script is used verbatim with no appended arguments, so it must read the workspace and item from the environment. |
| Setting location | `context_delivery` is read only at the top level. A nested `environment.<item>.context_delivery` is merged as an ordinary environment key (`Merged env keys: ['context_delivery']`) and the mode stays `static`. |
| What moves | Dynamic delivery moves only the context assembled by the launcher. Tool `OBSERVATION` blocks and automatic `USER.md` loading are produced later by `PromptBase` and remain in the opening user observation. |
| Opening-observation options | `--clear-opening-context` and `release_opening_observation_after_summary` still apply to the residual tool/`USER.md` observation; neither removes the dynamic Environment content. |
| Launch-time token count | The launcher still writes one assembled context file under `{workspace}/.tmp/` for its own launch-time token count and removes it when the driver exits. |
| Probe | The launcher runs the command once before starting the driver, skipped by `--dry-run`, using the same whitelist environment the command-execution tool gives the script. |
| `--print-context` conflicts | Cannot be combined with `--setup`, `--select-driver`, `--clear-opening-context`, `--dry-run`, `--task`, or `--scan`. |

## Related Documents

- [System Prompt Injection](System_Prompt_Injection.md) — the Environment message, `ENV_PROMPT`, `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`, and the refresh-point table
- [Launcher context sources](../../../cli/docs/usage/topsailai_launch_agent.md) — `context:` sources, source order, `--no-base-context`, and `--print-context`
- [Environment Variables](../../Environment_Variables.md) — full reference for `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT`, `TOPSAILAI_CMD_ENV_KEYS`, and `TOPSAILAI_CONTEXT_ITEM`
- [External Custom Tools](../tool/External_Custom_Tools.md) — the same command model for functions the model may call
