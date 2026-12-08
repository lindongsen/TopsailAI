---
maintainer: AI
author: DawsonLin
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
---

# Sandbox (pnut) Usage

Local process confinement for the `bin/` wrappers. This document records how the
mechanism works and how to configure it for a project, so a future change does
not have to rediscover it.

This is not a per-script usage document. The sandbox is a shared mechanism that
every wrapper in `bin/` applies, so it is documented once here instead of being
repeated in each script's usage page.

## Design philosophy: three confinement layers

Directed by the human on 2026-12-07. Confinement is not one mechanism but three
layers. They are **complementary, not interchangeable**, and each is classified by
who enforces it, what it can express, and what it costs to bypass.

| Layer | Enforced by | What it can express | Cost to bypass |
|---|---|---|---|
| Environment | the deployment, before the process starts | nothing about intent; only the machine's own boundary | none — there is no other entry point |
| `bin/` wrappers | the kernel, through pnut, at project launch | filesystem and syscall boundaries | start the program through another entry point |
| Agent tools | the agent's own code | intent: which command, which path, which approval | one bug, one direct subprocess call, one tool without the approval decorator |

### The layered model

The three layers are nested, not alternatives. Each one is drawn around the same
process, and each one is strictly weaker than the layer outside it:

```text
+---------------------------------------------------------------+
| Layer 3  environment      drawn by the deployment, before the  |
|                           process starts                       |
|  +---------------------------------------------------------+  |
|  | Layer 2  bin/ wrappers   drawn by the kernel at launch   |  |
|  |  |                                                   |  |        |  |
|  |  +-------------------------------------------+  |        |  |
|  |  | Layer 1  agent tools   drawn by the agent |  |        |  |
|  |  |              itself, inside the process   |  |        |  |
|  |  +-------------------------------------------+  |        |  |
|  +---------------------------------------------------------+  |
+---------------------------------------------------------------+
```

Read the nesting as three rules:

- **An outer layer does not require the inner one.** The environment boundary holds
  even when the project's own code is wrong; the `bin/` boundary holds even when no
  tool-level rule matched.
- **An inner layer cannot substitute for an outer one.** A tool-level rule that
  refuses a command does not stop a process started through another entry point, and
  a `bin/` boundary does not stop a process the deployment never confined.
- **An inner layer adds what the outer one cannot say.** The environment layer cannot
  tell `rm -rf` from `ls`; the `bin/` layer cannot tell an approved action from an
  unapproved one. Only the innermost layer sees intent.

The combination rule follows from that: **the effective boundary is the intersection
of every layer that is present, and it is never wider than the widest single layer.**
Removing a layer therefore never widens the boundary beyond what the remaining layers
already allow — but it does remove the guarantees that layer alone provided, which is
why a missing layer is a real loss and not a no-op:

| Missing layer | What is lost |
|---|---|
| Environment | the boundary that survives a wrong entry point or wrong project code |
| `bin/` | the kernel-enforced filesystem and syscall boundary at launch |
| Agent tools | any statement about intent, and any audit of what was attempted |

### The environment layer is the blast radius

This is the only layer that does not require the project's own code to be correct
for the boundary to hold. It also covers entry points the project does not know
about: the `bin/` layer is present only when the program is started through its own
wrappers, while an environment boundary is present however the process was started.
That is why it is the layer that should exist by default rather than by opt-in.

### The `bin/` layer is the project tightening itself

Kernel-enforced, so the confined agent cannot change it, but it applies only at the
project's own entry points. Its value is that the project actively narrows its own
runtime; it is not a guarantee that the runtime is narrow.

### The tool layer is authorization, not confinement

The tool layer sees semantics the kernel cannot: which command was requested, which
path, which rule matched. That is its irreplaceable value. But it is the agent's own
code, so it is bypassable, and calling it a sandbox hides both that weakness and
that value.

Current state, recorded so the next reader does not assume more than exists:
`tools/cmd_tool.py` performs no path or command restriction at all. The mechanism
that does exist is `ai_base/tool_approval/` — rule matching, an approval transport,
and a pending-approval queue. Treat it as authorization plus audit, and as a
supplement to the layers below, never as the guarantee.

### Per-action narrowing is a separate concern

An agent spawns children through `cmd_tool`, `subagent_tool` and `skill_tool`. Those
children inherit the process boundary, which is correct. What is *not* the same thing
is narrowing one action further — a build in a throwaway container, a test run on a
read-only mount. That is the legitimate shape of a "sandbox-like tool": it narrows a
single action, and it never replaces the process boundary.

### Known divergence from this philosophy

Two paths currently fail open, which conflicts with treating confinement as
enforced:

- no configuration resolves — the command runs unconfined;
- the process already runs inside a namespace, which is the normal container case —
  a warning is printed and the command runs unconfined.

One path fails closed: a configuration resolves but no pnut binary is found, and
startup aborts with exit status 78.

The container case is the one to notice: containers are the most common deployment
form and the most in need of the environment layer, and the `bin/` layer is exactly
where it stops working. Whether to make these paths fail closed is a human decision,
because it turns currently-working deployments into deployments that refuse to start.

## What confinement does

`pnut` is an unprivileged Linux sandbox. It creates new user, pid, mount, uts,
ipc and cgroup namespaces, applies a seccomp filter, and runs the command inside
them. The effect on a confined agent is:

- the repository is visible read-only, with the project workspace, the git
  directory and the agent home mounted writable on top;
- `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, `/etc` and `/proc` are read-only;
- `/tmp` is a private tmpfs, so a write to `/tmp` never reaches the host;
- `mount`, `umount2`, `pivot_root`, `chroot`, `ptrace`, `unshare`, `setns` and
  `clone3` are refused with `EPERM`;
- the environment is cleared and rebuilt from an allowlist.

Confinement is a filesystem and syscall boundary, not a network boundary. The
network namespace is shared unless a template sets `net = true`.

## Files involved

| File | Role |
|---|---|
| `bin/_sandbox_exec.sh` | The shared helper. Resolves, renders and applies the configuration. |
| `{workspace}/.topsailai/pnut.toml` | The project's configuration template. Committed, contains `@TOKEN@` placeholders. |
| `{workspace}/.topsailai/settings.yaml` | Sets `TOPSAILAI_SANDBOX_ENABLED` under `environment._` so the switch reaches the driver. |
| `{TOPSAILAI_HOME}/bin/pnut` | The confinement binary. Not shipped in this repository. |

The confinement binary is taken from `{TOPSAILAI_HOME}/bin/pnut` when that file
is executable, otherwise from `PATH`. The agent home is preferred because it is
the one location the operator controls per deployment and it survives a package
upgrade.

## How the configuration is resolved

Every wrapper in `bin/` sources `_sandbox_exec.sh` and calls `sandbox_reexec`
before it chooses an interpreter, so the confined environment is in place before
any dispatch decision. Resolution order, first match wins:

1. `TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT` — literal TOML text;
2. `TOPSAILAI_SANDBOX_PNUT_TOML_FILE` — path to a finished TOML file;
3. `{workspace}/.topsailai/pnut.toml` — the project template, rendered;
4. nothing — the command runs unconfined.

`{workspace}` resolves through `TOPSAILAI_PROJECT_WORKSPACE`, then
`TOPSAILAI_PROJECT_FOLDER`, then `TOPSAILAI_PWD`. It must not use `PWD`, because
every wrapper `cd`s into the project root before dispatch.

Sources 1 and 2 are finished files and are never rendered, so `@TOKEN@` text in
them is passed to pnut literally.

## Enabling confinement

Confinement is opt-in. `TOPSAILAI_SANDBOX_ENABLED` accepts `1`, `true`, `yes` or
`on`, case-insensitive. Any other value, including an empty value and a typo,
leaves the process unconfined, and no configuration file is read at all.

Set it in the target project's `.topsailai/settings.yaml`:

```yaml
environment:
  _:
    TOPSAILAI_SANDBOX_ENABLED: "1"
```

Do not set `TOPSAILAI_PROJECT_WORKSPACE` there. `topsailai_launch_agent` assigns
it from the resolved `workspace` value, and the helper resolves the template from
it; setting it in `settings.yaml` creates a second source of truth that can
disagree with the workspace the agent actually runs in.

Remove the line to turn confinement off for every agent launched in that project.

## Template tokens

Every token is replaced at launch time. A token that resolves to an empty value
causes its mount to be dropped, which is why one template serves a source
checkout, a linked worktree and a packaged install.

| Token | Meaning | Empty when |
|---|---|---|
| `@TOPSAILAI_HOME@` | Agent home: log, lock, task, memory | Never |
| `@PROJECT_WORKSPACE@` | The project directory the agent works in | Never |
| `@REPO_ROOT@` | Git top level, may be above the workspace | No git repository |
| `@GIT_DIR@` | Absolute git directory for this checkout | No git repository |
| `@GIT_COMMON_DIR@` | Shared git directory; differs from `@GIT_DIR@` in a worktree | No git repository |
| `@VENV_DIR@` | Virtualenv holding the interpreter | No virtualenv |
| `@UV_PYTHON_DIR@` | Interpreter store the virtualenv symlinks into | No virtualenv and no ELF in `cli/` |
| `@INSTALL_ROOT@` | Directory holding `bin/` and `cli/` | Install root equals the workspace or the repo root |

`@INSTALL_ROOT@` is reported empty when it is already covered by a writable
mount. pnut applies mounts in order, so keeping the entry would place a read-only
bind on top of the writable workspace bind and silently make the project
unwritable.

### The install root's own mounts are appended, not declared

Three more paths belong to the program rather than to the project: the install
root's **project root** (the nearest directory above it holding `pyproject.toml`),
its **virtualenv**, and the **interpreter store** that virtualenv symlinks into.

They are **not** template tokens. The wrapper appends them itself, after every
template mount, so a template does not have to name them.

| Appended path | Meaning | Skipped when |
|---|---|---|
| install project root | Nearest `pyproject.toml` above the install root | No `pyproject.toml` above it, or it equals the workspace or the repo root |
| install virtualenv | `.venv` beside that project root | No project root, no `.venv` beside it, or it equals `@VENV_DIR@` |
| interpreter store | The directory that virtualenv symlinks into | The virtualenv is skipped |

All three are appended read-only.

### Why they cannot be tokens

A token only substitutes into a template that already names it. Every project
carries its own `.topsailai/pnut.toml`, and template resolution picks the
workspace's file first, so a token declared only in this project's template is
invisible to every other project.

That turns a program-side defect into a per-project migration: a project whose
template predates the requirement would keep failing with a `ModuleNotFoundError`
that reads as a missing package, and the fix would depend on someone editing a
file outside the program. The mounts belong to the program, so the program is
what guarantees them.

The install project root is found by walking up from the install root to the
nearest directory holding `pyproject.toml`, so nothing is hardcoded and the rule
survives a move, a linked worktree and a different checkout layout. A packaged
install has no project root and no virtualenv, and all three paths then stay
empty on purpose.

Each path is skipped when the workspace already provides it, because a second
bind on the same path would replace the narrower permission with the wider one,
or the reverse, depending on order.

### The skill roots' link targets are appended, not declared

A skill root is a directory of symlinks. `{TOPSAILAI_HOME}/skill` holds entries
such as `skills-dev -> /some/other/tree/skills-dev`, and the directories inside
those point further out again. The home is mounted, so the **link files** are
visible in the sandbox, but a link whose target lies outside every mount dangles.

A dangling link is not an error to the skill loader. `os.path.isdir()` returns
`False` and `list_skills()` skips the entry silently, so the agent starts with no
skills and nothing reports why. Measured on a real host: 10 skills outside the
sandbox and 1 inside it, with no warning anywhere.

The wrapper therefore scans `{TOPSAILAI_HOME}/skill` and `{TOPSAILAI_HOME}/skills`
and appends a read-only bind for each link target, at the **target's own path**.
The link that already exists in the sandbox then resolves through it. Binding the
link path instead is not an option: pnut refuses a bind whose destination is
itself a symlink.

| Rule | Reason |
|---|---|
| The target is bound at its own path | The link file is already visible through the writable home mount, so only its target is missing |
| The chain is followed to its end | A shared skills tree contains its own links; a one-level resolution recovered 9 of 10 skills |
| An intermediate link is bound at its own path first | A target can itself run through a link component, which must resolve before the final bind |
| The skill root itself is never bound | It is already visible through the writable home mount, and a read-only bind on it would make skill installation fail |
| A target already inside an existing mount is skipped | A second bind would replace the existing permission depending on order |
| A dangling link is skipped | A stale link is a normal state and must not abort the render |
| Every skill mount is read-only | A writable bind on a shared skills tree would let one project's agent rewrite skills every other project uses |

The mounts are appended after the install-root mounts and before the operator
mounts, so an operator entry can still override one by naming the same path.

Two measured pnut behaviours shape the walk. A bind whose destination component is
a dangling symlink is refused with `Invalid argument (os error 22)`, so that
component's target is bound at the component's path first. A destination component
that is not inside any mount does not exist in the sandbox at all, and pnut creates
it as a plain directory, so materializing it is unnecessary and was measured to
fail with the same error for several top-level directories.

### The home's first-level link targets are appended too

The same defect exists one level up. A first-level entry of `TOPSAILAI_HOME` can
itself be a symlink, and the memory directory is the common case:
`{TOPSAILAI_HOME}/memory -> /some/other/tree/memory`. The home is mounted, so the
link file is visible, but its target lies outside every mount and the link
dangles. The memory tool then sees no memory directory at all and reports
nothing, because a dangling link is indistinguishable from an absent one.

The wrapper therefore scans the **first level only** of `TOPSAILAI_HOME` and
appends a bind for each directory link's target, at the target's own path.

| Rule | Reason |
|---|---|
| Only the first level is scanned | A deeper link belongs to the consumer that owns that subtree, and the skill roots already have their own appender |
| Only symlinks are considered | A real directory is already visible through the home mount, so binding it would be a duplicate |
| Only links whose target is a directory are considered | A link to a file needs no mount, and binding a file target would shadow the real file |
| A relative target resolves against the link's own directory | A link may name its target relative to itself |
| `.` and `..` are collapsed lexically, never resolved | A joined relative target can carry `..`, and resolving it would hide the intermediate links that still need materializing |
| The target is bound at its own path | pnut refuses a bind whose destination is itself a symlink |
| These mounts are writable | The memory directory is written by the memory tool, so a read-only bind would make every memory write fail |
| A target already inside an existing mount is skipped | A second bind would replace the existing permission depending on order |

Write access is safe here because a first-level link is a private part of one
operator's home rather than a tree shared between projects, so it cannot let one
project rewrite another project's data. That is the opposite of the skill mounts,
which are read-only for exactly that reason.

Measured on a real host: the memory directory is a link to a tree outside the
home, and the confined agent saw no memory at all. With the appender in place the
same sandbox reports the memory directory present, its story entries readable,
and a write probe succeeding.

## Two pnut 0.2.1 constraints

Both are structural, and violating either produces a failure that looks like
something else.

1. `seccomp_policy` must appear before the first `[[mount]]` block, because a
   TOML array of tables captures every following key.
2. A bind whose destination is the root is broken: the destination is trimmed to
   an empty string, no directory is created, and the mount fails with `ENOENT`.
   Every top-level directory must therefore be listed explicitly.

## Layout rule

Mount the whole repository read-only first, then the writable exceptions on top.
pnut applies entries in order, so a writable bind must follow the read-only bind
that covers the same path.

## The shared home is pinned before confinement

The configuration rewrites `HOME` to a private scratch directory so git reads a
temporary `safe.directory` override instead of the operator's real git config.
That rewrite is deliberate and must stay.

The consequence is that a home resolved from `HOME` *after* confinement names a
directory no other process can see. An unset or empty `TOPSAILAI_HOME` therefore
used to resolve to the scratch home, and every session file — stdout, events,
meta, socket, pipe, stats — landed in a tmpfs that disappears with the sandbox.
The host CLI reads the shared home, so the session was invisible to
`workspace list` even though the agent was running normally.

Both confinement entry points now export the resolved shared home before
exec'ing pnut, through one helper `_sandbox_home` that the renderer also uses, so
the value the template is rendered with and the value the confined process
receives cannot diverge. `HOME` is left untouched, so the git override keeps
working.

An empty `TOPSAILAI_HOME` counts as unset here, matching the resolver in
`cli_topsailai/paths.py`. A value supplied by `.env` is loaded with
`override=False`, so the exported value wins and the confined agent writes to the
same home the host CLI reads.

### What this does not fix

The sandbox creates a PID namespace, so the PID an agent records is
namespace-local. A host-side `workspace kill` would signal whatever host process
holds that number, which may be an unrelated process or a kernel thread. Listing,
reading logs, sending messages and control instructions all work, because the
control socket is addressed by the same recorded PID and answers across the
namespace boundary. Stopping a sandboxed agent by PID is not safe and needs a
separate decision.

## The launcher-provided variables are appended to the allowlist

The launcher and its wrappers set `TOPSAILAI_*` variables for the agent they start
(`TOPSAILAI_TASK`, `TOPSAILAI_USER_MESSAGE`, `TOPSAILAI_TASK_ID`,
`TOPSAILAI_AGENT_DRIVER`, and others). Because `clear = true` drops every variable
not named in `keep`, and the allowlist lives in the project template, a project
whose template predates these names would start the agent without its task or
driver. The wrapper appends the discovered names to the `[env]` keep array after
rendering, so a project that never named them still works. This is the same
reasoning as the appended install-root mounts: a guarantee that belongs to the
program must be emitted by the program, not left to a per-project template edit.

The names are discovered from the environment rather than kept in a hand-written
list. A list is a second copy of a contract the launcher owns: every variable the
launcher adds but the list omits fails silently, because the agent still starts and
simply runs without it. Discovery scans the environment for `TOPSAILAI_*` names at
render time, when the launcher's variables are already present, so a new variable
is passed through with zero maintenance.

Two pnut constraints and one security boundary shape the implementation:

- A wildcard such as `TOPSAILAI_*` is not supported; `keep` matches names exactly,
  so a wildcard would forward nothing. The names are therefore expanded one by one.
- A duplicate `keep` key is rejected, so the names are inserted into the existing
  array rather than appended as a second key.
- The `TOPSAILAI_SANDBOX_*` control plane is excluded. `TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT`
  carries the whole confinement configuration, and forwarding it would hand the
  confined process its own policy. These names match the prefix but are skipped.

Only the `[env]` section is touched. A configuration also carries a `[capabilities]`
keep array, and matching on the word `keep` alone would append capability names to
it and make pnut reject the whole file. A name already present is skipped, and a
name that is not a plain identifier is skipped because it would break the TOML
string. A configuration with no `[env]` keep array is left byte-identical, because
inventing an allowlist would change what the sandbox keeps.

One boundary is accepted: discovery also forwards a `TOPSAILAI_*` variable the
caller's shell happened to set, not only the ones the launcher set. This is
normally desirable, because a user who exports the variable wants it to take
effect, and those names are already in the template's `keep` array.

## Extra mounts

A machine-specific directory such as a plugin or team workspace cannot be
committed. Declare it through a dedicated variable:

```text
TOPSAILAI_SANDBOX_MOUNTS=/data/plugins,mode=ro;/data/team,mode=rw
```

Entries are separated by `;`, a path is separated from its options by `,`, and
the only option is `mode=ro` or `mode=rw`. A missing mode means read-only, so a
forgotten option fails toward less access. At most ten entries; a longer list
aborts startup rather than being truncated. A path must be absolute and must not
contain a double quote. Entries are appended after every template mount, so a
read-only entry can never shadow a writable template mount. The variable is
ignored when the content or file source supplies the configuration.

## The shipped template

`../../../.topsailai/pnut.toml` is the reference configuration for this project.
Read it as the worked example: every rule above appears in it, and the values
below are what it actually renders to on a source checkout.

### What the tokens resolve to here

Rendered with `TOPSAILAI_PROJECT_WORKSPACE=/TopsailAI/src/topsailai`:

| Token | Resolved value |
|---|---|
| `@REPO_ROOT@` | `/TopsailAI` |
| `@PROJECT_WORKSPACE@` | `/TopsailAI/src/topsailai` |
| `@GIT_DIR@` | `/TopsailAI/.git` |
| `@GIT_COMMON_DIR@` | `/TopsailAI/.git` |
| `@VENV_DIR@` | `/TopsailAI/.venv` |
| `@UV_PYTHON_DIR@` | `/usr/local` |
| `@INSTALL_ROOT@` | empty, mount dropped |
| `@TOPSAILAI_HOME@` | `~/.topsailai` |

The template declares 17 mounts and the rendered file has 17, because only one
resolved empty. `@INSTALL_ROOT@` is empty because the install root is the
workspace itself, which is already a writable mount, so keeping the entry would
place a read-only bind on top of it and silently make the project unwritable.
Pruning drops that entry, so the rendered file carries 16 usable mounts.

The three appended install paths are skipped for the same reason: the install
root is the workspace, so its project root is the repo root and its virtualenv is
`@VENV_DIR@`, both already mounted. Nothing is appended here.

### What is appended in a different project

The same template rendered with the workspace set to another project shows why
the appended mounts exist. The program stays installed at
`/TopsailAI/src/topsailai` while the agent works elsewhere:

| Path | Resolved value |
|---|---|
| `@REPO_ROOT@` | the other project's git top level |
| `@PROJECT_WORKSPACE@` | the other project's directory |
| `@VENV_DIR@` | the other project's `.venv` |
| `@INSTALL_ROOT@` | `/TopsailAI/src/topsailai` |
| appended install project root | `/TopsailAI` |
| appended install virtualenv | `/TopsailAI/.venv` |
| appended interpreter store | the store that virtualenv symlinks into |

All 20 template mounts survive, because none of the install paths collides with a
workspace path, and the three appended mounts are added on top. Without them the
confined process would have the other project's virtualenv but not the one its
own dependencies live in, and would fail with a `ModuleNotFoundError` naming a
package that is in fact installed.

This holds for a project template that names none of these paths, which is the
normal case: the other project's `.topsailai/pnut.toml` is its own file and does
not reference the install root at all.

The skill mounts are appended in the same way and for the same reason, but their
count is a property of the host rather than of the template: it is the number of
distinct link targets under `{TOPSAILAI_HOME}/skill` and `{TOPSAILAI_HOME}/skills`
that lie outside every mount. A host with no skill links appends nothing, so the
rendered file is unchanged.

`@UV_PYTHON_DIR@` resolves to `/usr/local` because `.venv/bin/python` is a
symlink to `/usr/local/bin/python3.13`. That store is mounted read-only so the
symlink resolves inside the sandbox; without it the wrapper falls back to the
system interpreter.

In a plain checkout `@GIT_DIR@` and `@GIT_COMMON_DIR@` are the same path, so the
rendered file contains the same mount twice. That is harmless, and it is what
lets a linked worktree work without a second template.

### Why the mount order matters

The file mounts `/TopsailAI` read-only first, then `/TopsailAI/src/topsailai`,
`/TopsailAI/.git` and `/TopsailAI/.venv` writable on top. pnut applies entries in
order, so reversing those two would leave the workspace read-only and the agent
would fail on its first write.

### Why the allowlist is long

`clear = true` drops every variable not named in `keep`, and the list is long
because the agent reads many switches at startup. Check it against the source
rather than trusting it:

```bash
grep -rhoE 'TOPSAILAI_[A-Z0-9_]+' --include=*.py cli --exclude-dir=tests | sort -u > /tmp/needed.txt
sed -n '/^keep = \[/,/\]/p' "$cfg" | grep -oE '"[A-Z0-9_]+"' | tr -d '"' | sort -u > /tmp/kept.txt
comm -23 /tmp/needed.txt /tmp/kept.txt
```

That first command over-matches: it also collects names from comments and from
string fragments, so it reports 59 candidates here while only 18 are actually
read. Narrowing it to real reads leaves 11 names absent from `keep`:

```bash
grep -rhoE '(getenv|environ\.get|environ\[)\(?["'"'"']TOPSAILAI_[A-Z0-9_]+' \
  --include=*.py cli --exclude-dir=tests | grep -oE 'TOPSAILAI_[A-Z0-9_]+' | sort -u \
  | comm -23 - /tmp/kept.txt
```

Read the list rather than counting it, because most entries are legitimate:

- assigned by the program itself, such as `TOPSAILAI_PROJECT_WORKSPACE_LOCK_ENABLED`
  in `team_agent.py` and `TOPSAILAI_CHAT_INTERACTIVE_MODE` in
  `topsailai_simulate_agent_execute.py`, so they are set inside the sandbox and
  never inherited;
- read by the launcher before confinement, such as `TOPSAILAI_AGENT_DRIVER`, so
  they never need to survive `clear = true`;
- read with a safe fallback, such as `TOPSAILAI_SESSION_META_RETENTION_DAYS` and
  `TOPSAILAI_SESSION_META_MAX_COUNT` in `workspace_reclaim_cli.py`, which fall
  back to a default when the value is absent.

The entries that matter are the ones whose absence changes behaviour silently.
`TOPSAILAI_SAVE_RESULT_TO_FILE` in `team_chat.py` is read with no fallback, so
`clear = true` turns the feature off without any error. `TOPSAILAI_SYMBOL_STARTSWITH_ANSWER`
in the same file does have a fallback, but the fallback is a *different* default
prefix, so an exported value is silently replaced rather than merely absent.
Either way the failure does not look like a confinement mistake — the feature
simply behaves differently — which is why this check is not optional.

### Adapting to another language

A non-Python project keeps the same structure and changes three things: the
toolchain mount, the cache location and the allowlist. A Go project needs no
toolchain mount, because `/usr/bin/go` is a symlink into `/usr/local/go<version>`
and the read-only `/usr` bind already covers it; it needs writable `GOPATH`,
`GOMODCACHE` and `GOCACHE` under `@TOPSAILAI_HOME@`; and its own variables must be
added to `keep`. Keep `net = false` unless the project genuinely needs network
isolation, because a first build downloads dependencies and a test suite may reach
a database on `127.0.0.1`.

## The scratch size must be measured

`/tmp` is a tmpfs, so its `size` is a memory bound, not a disk quota. The shipped
template uses 256 MB, which is ample for this project: a Python test run measured
a peak of **6 MB** in `TMPDIR`. A compiled project is a different matter — a cold
`go build` of a Go service peaked at **271 MB**, which a 256 MB tmpfs would fail
at the link step with `ENOSPC` while every earlier stage reported success.

Measure the peak for the target project rather than copying a number:

```bash
mkdir -p .tmp/probe
( while true; do du -sm .tmp/probe | cut -f1; sleep 0.1; done > .tmp/peak.txt & MON=$!; \
  TMPDIR=$PWD/.tmp/probe python -m pytest cli/tests/unit -q >/dev/null 2>&1; kill $MON )
sort -n .tmp/peak.txt | tail -1
```

Substitute the project's own build or test command for the `pytest` line. Raise
`size` only when the measured peak approaches the current value, and keep it a
bound: a tmpfs that is never filled is still memory the host cannot use.

## Verifying a change

A template that parses and starts can still be unusable. Verify the values that
make it usable, not only that it loads.

Run every command below from the project being configured, not from this
document's directory: they read `{workspace}/.tmp` and run the project's tests.

### Render and inspect

```bash
export TOPSAILAI_SANDBOX_ENABLED=1
export TOPSAILAI_PROJECT_WORKSPACE=/path/to/project
export TOPSAILAI_HOME=$HOME/.topsailai
bash -c 'source /TopsailAI/src/topsailai/bin/_sandbox_exec.sh; _sandbox_config'
```

The printed path is the rendered configuration, stored under `{workspace}/.tmp`
and named after its content. Inspect it:

```bash
cfg=$(ls -t .tmp/pnut.*.toml | head -1)
awk -F'"' '/^src = /{print $2}' "$cfg" | while read -r s; do [ -e "$s" ] || echo "MISS $s"; done
```

No `MISS` line means every bind source exists. A missing source fails the whole
launch.

### Prove the interpreter works inside

Run the project's tests with the environment the template builds, so a stale
cache or an inherited variable cannot hide a missing mount. Take the interpreter
from the rendered configuration instead of hardcoding it, which also proves the
`@VENV_DIR@` token resolved:

```bash
venv=$(awk -F'"' '/^src = /{print $2}' "$cfg" | grep -m1 '/\.venv$')
env -i PATH="$venv/bin:/usr/local/bin:/usr/bin:/bin" \
  HOME=/sandbox-home UV_NO_DEV=1 TMPDIR=/tmp \
  "$venv/bin/python" -m pytest cli/tests/unit/topsailai_count_tokens -q --color=no
```

A passing run proves the virtualenv is reachable, its interpreter symlink
resolves, and the workspace is writable. `env -i` matters: it reproduces
`clear = true`, so a variable the tests silently depend on shows up as a failure
here instead of in production.

### Prove the boundary

Resolve the binary the same way the helper does, because it is not on `PATH`:

```bash
pnut_bin=${TOPSAILAI_HOME:-$HOME/.topsailai}/bin/pnut
[ -x "$pnut_bin" ] || pnut_bin=$(command -v pnut)
"$pnut_bin" --config "$cfg" -- /bin/sh -c 'echo probe > /etc/probe; echo exit=$?'
```

The write must be refused. A successful write means the mount set is wrong. On a
host that cannot enter a namespace this command fails before reaching the write,
so read the error rather than the exit status; see the next section.

## Container limitation

pnut cannot create a namespace when the process already runs inside one, which is
the normal situation inside a container. The failure is not always the graceful
"already inside a user namespace" path: a container whose seccomp profile blocks
`clone3` makes the clone fail with `ENOSYS`, and the confined launch then fails
instead of degrading.

Diagnose it in one step:

```bash
python3 -c "
import ctypes, os
libc = ctypes.CDLL('libc.so.6', use_errno=True)
r = libc.syscall(435, 0, 0, 0)
print('clone3:', r, os.strerror(ctypes.get_errno()) if r < 0 else 'ok')
"
```

`Function not implemented` means the outer profile blocks `clone3`, so no pnut
configuration can work on that host. Confirm the cause is the host and not the
template by running a minimal configuration with no seccomp policy and no mounts:
if it fails identically, the template is not the problem.

Enable the switch on a host that can actually enter the sandbox. On a host that
cannot, leave it off rather than accepting a launch that fails.

## Troubleshooting

| Symptom | Cause | Action |
|---|---|---|
| `pnut: clone: clone3 failed: Function not implemented` | Outer seccomp profile blocks `clone3` | Run outside the container, or leave the switch off |
| `ERROR: a sandbox configuration resolved ... but pnut was not found` | No binary at `{TOPSAILAI_HOME}/bin/pnut` and none on `PATH` | Install pnut, or turn the switch off |
| `WARNING: ... already runs inside a user namespace` | Nested confinement attempted | Expected; the command runs unconfined |
| Build fails at the link step with `ENOSPC` | `/tmp` tmpfs too small | Re-measure the peak and raise `size` |
| Program starts but cannot reach its database | `net = true`, or the DSN missing from `keep` | Keep `net = false`; add the variable to `keep` |
| Dependency download fails | `net = true`, or the proxy variable dropped by `clear = true` | Keep `net = false`; keep the proxy variable in `keep` |
| Agent starts with no model endpoint | `OPENAI_*` missing from `keep` | Add the variable to `keep` |

## Related documents

- `topsailai_launch_agent.md` — how `environment._` reaches the driver.
- `../../../.topsailai/pnut.toml` — the shipped Python template this document explains.
- `../../../bin/README.md` — the wrapper registry and the confinement section.
