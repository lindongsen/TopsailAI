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

# Issue: The Compiled Driver Entry Cannot Import `topsailai`, So `workspace driver start` Always Fails

## Symptom

On a node installed from the deb package, `topsailai workspace driver start -s <session> --json`
always fails. The receipt is identical on every attempt:

```json
{"ok": false, "exit_code": 5, "action": "start",
 "delivery_state": "failed", "error_code": "child_exited",
 "response": {"state": "-", "reason": "metadata_missing",
              "driver_pid": null, "run_id": null, "verification": "unknown"}}
```

The same command succeeds on a node running from the source tree, with the same session, the same
provider revision and the same CLI version. The discriminator is the installation shape, not the
session, the target or the configuration.

`metadata_missing` is a consequence, not the cause: the driver child dies before it can publish its
metadata record. `child_exited` is the real event.

## Root Cause

The deb package ships a Cython-compiled driver entry and does not ship the `.py` source entry.
`resolve_driver_authority` prefers the compiled entry whenever it exists:

```python
# cli/cli_topsailai/session_driver_config.py:85-88
compiled = directory / "session_agent_driver"
entry = (Path(entry_override) if entry_override is not None else
         compiled if compiled.exists() else directory / "session_agent_driver.py")
```

Because the entry has no `.py` suffix, the same function then sets `interpreter=None`
(`session_driver_config.py:94-101`), so the launcher spawns the entry alone with no interpreter:

```python
# cli/cli_topsailai/session_driver_launcher.py:192-193
command = ([str(authority.entry)] if authority.interpreter is None else
           [str(authority.interpreter), str(authority.entry)])
```

The source entry works because it inserts its own package roots into `sys.path` before importing:

```python
# scripts/session_agent_driver/session_agent_driver.py:169-174
SRC_DIR = str(SCRIPT_DIR.parent.parent.parent)   # /TopsailAI/src/
PROJECT_DIR = str(SCRIPT_DIR.parent.parent)      # /TopsailAI/src/topsailai/
CLI_DIR = str(SCRIPT_DIR.parent.parent / "cli")
for _path in (SRC_DIR, PROJECT_DIR, CLI_DIR, str(SCRIPT_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from topsailai.context import ctx_manager        # line 176
```

In the compiled entry those same statements run, but `SCRIPT_DIR` resolves to the compiled module's
own location rather than the source tree, so the inserted paths are wrong and line 176 raises
`ModuleNotFoundError`. Nothing compensates for it: the Endpoint process environment carries no
`PYTHONPATH` (verified: zero `PYTHONPATH=` entries in `/proc/<endpoint-pid>/environ`), and the
launcher passes that environment through unchanged (`session_driver_launcher.py:173,187`).

## Evidence

### The child's real error

Running the installed compiled entry directly, with a probe that cannot start a driver:

```
$ /TopsailAI/src/topsailai/scripts/session_agent_driver/session_agent_driver --help
Could not find platform dependent libraries <exec_prefix>
Traceback (most recent call last):
  File "topsailai/scripts/session_agent_driver/session_agent_driver.py", line 176,
    in init session_agent_driver
ModuleNotFoundError: No module named 'topsailai.context'
EXIT=1
```

The source entry, run from the launcher's own working directory with no `PYTHONPATH`, exits 0:

```
$ cd ~/.topsailai && /TopsailAI/src/topsailai/scripts/session_agent_driver/session_agent_driver.py --help
EXIT=0
```

### `PYTHONPATH` alone does not fix it

With `PYTHONPATH=/TopsailAI/src` the import succeeds and the compiled entry then fails at a second,
independent site:

```
File "topsailai/tools/base/common.py", line 88, in expand_plugin_tools
File "topsailai/utils/module_tool.py", line 132, in get_function_map
TypeError: 'NoneType' object is not iterable
EXIT=1
```

`list_sub_mods_name` returns `None` when `get_mod(path)` fails (`utils/module_tool.py:67-84`), and
`get_function_map` iterates that result unconditionally (`utils/module_tool.py:132`). Running with
`cwd=/TopsailAI/src` fails at the same site, so this is not a working-directory problem either.

### The package is the producer

The compiled entry is built by the packaging pipeline, not by the driver's own Makefile, whose only
compile target is `compileall`:

```make
# Makefile:38
@REQUIRE_NEW_SO=$(REQUIRE_NEW_SO) dev-tools deb-build-cython-py3 -p $(PROJECT_HOME) -o $(OUTPUT_DIR)
```

Inspecting the shipped package confirms the shape:

| Check | Result |
|---|---|
| `session_agent_driver/session_agent_driver` in the deb | present |
| `session_agent_driver/session_agent_driver.py` in the deb | **absent** |
| Type of the packaged entry | `ELF 64-bit LSB shared object, x86-64, stripped` |
| `.so` files in the package | 494 |
| `.py` files in the installed driver directory | 0 |

The packaged entry's mtime matches the package build timestamp exactly, so the artifact in the
package is the artifact that fails.

### Why the operator only ever sees `metadata_missing`

The launcher discards the child's stderr:

```python
# cli/cli_topsailai/session_driver_launcher.py:186-187
kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, env=env, cwd=str(home), shell=False)
```

A clear `ModuleNotFoundError` therefore reaches the operator as `child_exited` / `metadata_missing`,
which reads like a missing record rather than a crashed child. The real cause cannot be recovered
from the receipt, the CLI output or any log; it required running the entry by hand.

## Affected Scope

Every node installed from the deb package is affected, because the package always ships the compiled
entry and never the `.py`. A node running from the source tree is unaffected, because
`session_driver_config.py:88` falls back to `session_agent_driver.py`.

This is not a Cluster, protocol or permission defect. The cluster-side gate passes correctly (live
generation, `drive.state=none`), the argv is valid, and the provider revision is identical on working
and failing nodes.

## Candidate Fix

Two directions, and they are not equivalent:

**A. Ship a working entry.** Either ship `session_agent_driver.py` alongside the compiled entry so
`:88` can fall back, or make the compiled entry insert the correct package roots itself. If the
source entry is used on a compiled installation, `TOPSAILAI_CLI_SESSION_DRIVER_PYTHON` must also be
set, because `_interpreter_error` refuses a compiled runtime with no interpreter
(`session_driver_config.py:69-72`).

**B. Fix the compiled runtime.** Make the compiled entry resolve `SRC_DIR`/`PROJECT_DIR`/`CLI_DIR`
correctly, and fix `expand_plugin_tools` so package discovery works under the compiled runtime. This
is the durable fix but the larger one, and it must be verified on a real installed node rather than
only in a source checkout.

**C. Independent of A and B, fix diagnosability.** Stop discarding the child's stderr. Write it to a
bounded driver log file so the next failure of this class is visible from the receipt instead of
requiring manual reproduction. This is small, and it is the change that would have made this issue
unnecessary.

## Decision Needed

Which direction to take, and whether the compiled entry is intended to be the supported production
form at all. If it is, then A is not a fix but a workaround, and B is required before the package can
be considered to support `workspace driver start`.

## Verification Required Before Closing

Any fix must be proven on a node installed from the deb package, not in a source checkout:

1. Run the installed entry directly and confirm it stays alive past import.
2. Run `workspace driver start -s <session> --json` and confirm `delivery_state` is not `failed` and
   the receipt reports a real `driver_pid` and `run_id`.
3. Confirm the driver metadata record is written and `state` becomes `ON`.
4. Confirm the same command still works on a source-tree node, so the fix does not trade one
   installation shape for the other.

## Resolution

Fixed in `55cfe6d9` (`fix: anchor the compiled driver entry on argv0 instead of a relative file`),
4 files, +306/−8. Direction **B** was taken, and the "larger one" assessment in Candidate Fix was
wrong: the defect is two anchor sites plus one dispatch path, not a runtime rewrite.

### Corrected mechanism

The compiled entry does not resolve to "its own location". Cython `--embed` stores a **relative**
filename in `__file__`:

```text
strings <entry> | grep 'session_agent_driver\.py$'
-> topsailai/scripts/session_agent_driver/session_agent_driver.py
```

So `Path(__file__).resolve()` resolves against the **current working directory**, and the launcher
always starts the child with `cwd=<topsailai_home>`. Measured on the packaged entry with `env -i`:

| cwd | Result |
| --- | --- |
| driver directory | `EXIT=0`, usage printed |
| `/TopsailAI/src` | `EXIT=1`, `TypeError: 'NoneType' object is not iterable` |
| `/tmp/zz` | `EXIT=1`, `ModuleNotFoundError: topsailai.context` |
| `/root/.topsailai` (launcher cwd) | `EXIT=1`, same |

The installed absolute path already computes the correct roots, so the path arithmetic was never
wrong; only the anchor fed to it was.

### Changes

- `session_agent_driver.py`: `_resolve_script_path()` anchors on an absolute `__file__`, else
  `sys.argv[0]`, else `/proc/self/exe`. `SCRIPT_DIR`, `SCRIPT_ENV_FILE` and `PROMPT_TEMPLATE_FILE`
  derive from it.
- `driver_reaper.py`: `_resolve_module_path()` and `_runtime_is_compiled()`; `build_reaper_command()`
  re-enters the same binary with `--reaper` when compiled, instead of handing a script path to
  `sys.executable`; `_ensure_project_paths()` uses the same anchor.
- `session_agent_driver.py`: `_dispatch_reaper()` runs before `_parse_args`, because argparse rejects
  the unknown flag with exit code 2.
- `tests/test_driver_anchor.py`: 16 regression tests.

Anchor precedence is deliberate: an absolute `__file__` wins, because a module imported by pytest or a
plugin host has a correct absolute `__file__` while `sys.argv[0]` names the host program. Inverting it
made the driver believe it lived in `/usr/local/bin/pytest`.

### Evidence

- Driver suite: 284 passed (268 pre-existing + 16 new).
- Source entry from `/tmp`, `/root`, `/root/.topsailai`, `/TopsailAI/src`: all `EXIT=0`.
- Compiled-shape simulation (launcher cwd + relative `__file__`): `SRC_DIR`, `PROJECT_DIR`, `CLI_DIR`
  all `exists=True`.
- Reaper dispatch: live parent waits (`EXIT=124`), dead parent completes (`EXIT=0`), normal invocation
  does not dispatch.
- Negative controls: reverting the anchor yields `PosixPath('/usr/local/bin/pytest')`; reverting the
  compiled dispatch yields a `.py` path in the command.

### Not verified

No deb could be rebuilt on this host (Cython is absent from both the system interpreter and
`/TopsailAI/.venv`), and no `topsailai` package is installed, so the four checks under Verification
Required Before Closing remain outstanding. The compiled shape was simulated against the real packaged
binary, not against a freshly built artifact. A fifth check should be added: run the packaged entry
from a foreign working directory, because the launcher always creates that condition and no existing
test covered it.

### Still open

Direction **C** (stop discarding the child's stderr) is not implemented. It is independent of this fix
and remains the reason this class of failure is invisible from the receipt.
