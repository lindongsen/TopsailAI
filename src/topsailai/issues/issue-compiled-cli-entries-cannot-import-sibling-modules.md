---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
status: open
---

# Issue: Compiled CLI Entries Cannot Import Their Sibling Modules

## Symptom

On a node installed from the deb package, every `topsailai` command fails before
it can parse arguments:

```text
Traceback (most recent call last):
  File "topsailai/cli/topsailai_cli.py", line 41, in init topsailai_cli
ModuleNotFoundError: No module named '_import_topsailai'
```

The same class of failure hits the sibling entries. Four were sampled directly:

```text
cli/topsailai_cli     ModuleNotFoundError: No module named '_import_topsailai'
cli/agent_chat        ModuleNotFoundError: No module named '_import_topsailai'
cli/ai_team           ModuleNotFoundError: No module named '_import_topsailai'
cli/topsailai_models  ModuleNotFoundError: No module named 'cli_topsailai'
```

Forty-seven compiled entries were present under `cli/` at install time.

## Root cause

Every `cli/*.py` entry bootstraps with a bare sibling import:

```python
import _import_topsailai  # adds the project root to sys.path
```

Run as `python cli/topsailai_cli.py`, the interpreter puts the script's own
directory on `sys.path[0]`, so the bare import resolves. A compiled entry gets
no such treatment: its directory is never added, so `_import_topsailai` — and
through it the whole `cli_topsailai` package — is unreachable.

`bin/topsailai` prefers the compiled entry whenever it exists:

```bash
if [ -x "${target}" ]; then
    exec "${target}" "$@"
else
    exec ${cmd0} "${target}.py" "$@"
fi
```

Before the package is installed the compiled entry is absent, so the source
path is used and everything works. Installing the deb creates the compiled
entry, the wrapper switches to it, and every command breaks.

## Evidence

The compiled entry is functional; only its bootstrap is missing. With the
entry's own directory placed on the path, the same binary runs and reports the
packaged version:

```bash
PYTHONPATH="$PWD/cli:$PWD/.." ./cli/topsailai_cli --version
# topsailai 0.1.5
#   commit:    f009db0950482ac07121305d5a92742dd1c0b074
```

Without that `PYTHONPATH` the identical binary fails with the error above. The
difference is solely whether `cli/` is on `sys.path`.

## Impact

- A packaged install is unusable: no `topsailai` command runs.
- The failure is total and invisible to the packager — the build succeeds, the
  install succeeds, and only the first invocation reveals the defect.
- The defect is systemic: it is not one entry but the shared bootstrap pattern
  repeated across the `cli/` entries.

## Related observation

The deb installs into `/TopsailAI/src/topsailai/`, which is a symlink to the
source checkout, and ships 510 `.so` files that shadow the `.py` sources.
Confirmed by import: `cli_topsailai.core` resolves to `core.so`, not `core.py`.
In a development checkout this silently defeats source edits until a rebuild.
The `*.so` entries in `.gitignore` keep them out of version control but do
nothing about the shadowing.

## Suggested direction

Give the compiled entries a self-locating bootstrap, following the pattern
already used by `scripts/session_agent_driver/session_agent_driver.py`: prefer
an absolute `__file__`, fall back to `sys.argv[0]`, then `/proc/self/exe`, and
insert the resolved directory into `sys.path` before the sibling import. The
same fix should cover every `cli/` entry that performs a bare sibling import,
not only `topsailai_cli`.