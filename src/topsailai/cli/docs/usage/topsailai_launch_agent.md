---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
---

# topsailai_launch_agent

Launch an AI agent driver based on a local `.topsailai/settings.yaml` configuration.

## Purpose

Reads `.topsailai/settings.yaml` from the current working directory, resolves the agent driver, merges environment variables, reads configured context files, injects the workspace instruction files described in "Automatic Workspace Context Files", appends a workspace folder tree to `TOPSAILAI_CONTEXT_USER_MESSAGE`, and launches the configured driver.

## Automatic Workspace Context Files

`AGENTS.md`, `LEARN.md`, and `MEMORY.md` are project-level instruction files, so the launcher injects them into the default context automatically whenever they exist. No `settings.yaml` entry is required.

- **Search roots:** the workspace root first, then `TOPSAILAI_PROJECT_FOLDER` when it names a different directory. Roots are compared by real path, so a project folder that is the workspace (or a symlink to it) is searched once.
- **Order:** `AGENTS.md`, then `LEARN.md`, then `MEMORY.md`, within each root.
- **Regular files only:** a directory named `AGENTS.md` is not a context file.
- **No duplicates:** a file already configured in `settings.yaml` is skipped. Deduplication compares resolved real paths, so `LEARN.md`, `./LEARN.md`, an absolute path, and a symlink to the same file all count as one source and the content appears exactly once.
- **Default context:** these files belong to the default context, so `--no-base-context` suppresses them together with the shared `_`/`_default` sources.
- **Reporting:** the launcher prints `[TopsailAI-Launcher] Auto context files: <paths>` when it injects at least one file, and `--dry-run` adds an `auto:` line above the context source list.

Because the files are discovered rather than configured, deleting one stops its injection without any configuration change, and adding one starts it on the next launch.


## Context Source Order

The assembled context is a fixed, deterministic sequence. Nothing is sorted or
shuffled, so the same configuration always produces the same bytes in the same
order, and a diff between two runs shows only real content changes.

1. Base context sources: `_default` first, then `_`, each in the order written
   in `settings.yaml`.
2. The selected item's own sources, in the order written in `settings.yaml`.
3. Automatic workspace instruction files: `AGENTS.md`, then `LEARN.md`, then
   `MEMORY.md`, within each search root, the workspace root first and
   `TOPSAILAI_PROJECT_FOLDER` second. A file already configured in
   `settings.yaml` is skipped, so it keeps its configured position.
4. The workspace folder tree, appended last.

`--no-base-context` removes steps 1 and 3 and leaves steps 2 and 4 in that order.

## Context Delivery Mode

The top-level `context_delivery` setting controls where launcher-produced context lands:

```yaml
context_delivery:
  mode: static
  script: "topsailai_launch_agent"
```

`mode` accepts `static` and `dynamic`; omitting the section is identical to `static`. Static mode keeps the current behavior: configured context, automatic workspace instruction files, command output, and the workspace tree are passed in `TOPSAILAI_CONTEXT_USER_MESSAGE` and become the persisted opening user observation.

Dynamic mode sets `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` to the configured `script`. An empty or omitted `script` means the default launcher command, which receives `--print-context`, the selected project workspace, the resolved item, and the effective `--no-base-context` choice. Any other `script` value is used verbatim: it owns its own arguments, and the launcher exports `TOPSAILAI_PROJECT_WORKSPACE` and `TOPSAILAI_CONTEXT_ITEM` so the script can read the workspace and item from the environment. Both names are added to `TOPSAILAI_CMD_ENV_KEYS` for a custom script, because the command-execution tool builds a whitelist environment. The command carries no cache path, so every Environment-prompt regeneration re-runs the context-only assembly path and re-reads the configured files, command output, automatic workspace instruction files, and workspace tree; a source document edited while the session runs reaches the model at the next refresh point. The launcher still writes one assembled context file under `{workspace}/.tmp/` for its own launch-time token count, and removes it when the driver exits.

Before launching the driver, the launcher runs the dynamic context command once itself (skipped by `--dry-run`) and prints a `[TopsailAI-Launcher] Warning:` line on stderr when the command exits non-zero, times out, or prints no content. The probe uses the same whitelist environment the command-execution tool gives the script, so a variable the probe sees is a variable the agent's run sees. When the assembled context is empty and the script is disabled, the launcher warns on stderr as well.

Dynamic delivery moves only the context assembled by this launcher. Tool `OBSERVATION` blocks and automatic `USER.md` loading are produced later by `PromptBase`, so they remain in the opening user observation. `--clear-opening-context` still clears an existing persisted opening observation before launch, and `release_opening_observation_after_summary` still applies to the residual tool/`USER.md` observation; neither option removes the dynamic Environment content. A failed or empty environment-prompt command keeps the last successful output of that same command for the process lifetime. If dynamic context is empty at launch, the launcher clears the command instead of replacing an existing Environment fragment with a command that can only fail.
## Project Folder Scoping

When `TOPSAILAI_PROJECT_FOLDER` is set, the workspace folder tree appended to `TOPSAILAI_CONTEXT_USER_MESSAGE` is scoped to that folder instead of the entire workspace.

This variable is read from the merged environment with the following priority:

1. The selected item's environment section in `.topsailai/settings.yaml`.
2. The base `_` environment section in `.topsailai/settings.yaml`.
3. The OS environment (`os.environ`).

If `TOPSAILAI_PROJECT_FOLDER` points to a directory inside the workspace, only that directory is scanned. If it points outside the workspace, both the workspace and the external project folder are scanned so the agent sees the full workspace context alongside the external project.

Example configuration:

```yaml
environment:
  _:
    TOPSAILAI_PROJECT_FOLDER: "./src/my-service"
```

Or via the OS environment:

```bash
TOPSAILAI_PROJECT_FOLDER=./src/my-service topsailai_launch_agent
```

## Hidden Files

Files and directories whose names start with `.` are excluded from the generated folder tree by default. This includes entries such as `.git`, `.venv`, `.env`, and `.tmp`. Only non-hidden project content is included in `TOPSAILAI_CONTEXT_USER_MESSAGE`.

## Invocation

```bash
./topsailai_launch_agent.py
./topsailai_launch_agent.py --item memo
./topsailai_launch_agent.py --driver topsailai_agent_chats --dry-run
```

Because the script is registered in `../bin/` as `topsailai_launch_agent`, you can also run it as:

```bash
topsailai_launch_agent
```

## Options

| Option | Description |
|--------|-------------|
| `--item <name>` | Select a context/environment item defined in `settings.yaml`. |
| `--project-workspace <path>` | Assemble the context from this project workspace's `.topsailai/settings.yaml` instead of the current working directory. Relative paths in that configuration resolve against this workspace. The path must be an existing directory. |
| `--print-context` | Assemble the context message and print it to stdout, then exit without launching an agent: no session id, no workspace `.tmp` reset, no message file, no driver process. Launcher progress lines go to stderr so stdout carries only the context. Cannot be combined with `--setup`, `--select-driver`, `--clear-opening-context`, `--dry-run`, `--task`, or `--scan`. |
| `--output-file <path>` | Write the assembled context message to this file instead of stdout. Implies `--print-context`, so no agent is launched. A relative path resolves against the caller's working directory and the parent directory must already exist. |
| `--task <message>` | Supply the initial user task through the existing `TOPSAILAI_TASK` startup channel so the agent starts without waiting for manual task input. The selected driver still determines whether the process runs one turn or continues interactively. |
| `--no-base-context` | Ignore the shared base context sources configured under `context._` (and the legacy `context._default`), and skip the automatic workspace instruction files (`AGENTS.md`, `LEARN.md`, `MEMORY.md`). Only the selected item's own context sources are injected. Base environment variables are still merged. |
| `--driver <command>` | Override the `ai_agent_driver` value. |
| `--session-id <id>` | Use this validated session identifier for the launched agent instead of generating one. The value must match `[A-Za-z0-9_.-]{1,128}`. |
| `--env KEY=VALUE` | Set one environment variable for the launched driver. May be repeated. Applied after the base and item sections of `settings.yaml`, so a caller-supplied value wins over the project configuration. `TOPSAILAI_SESSION_ID` and `SESSION_ID` are rejected because `--session-id` owns them. |
| `--select-driver` | Open the interactive agent-driver menu before launching, even when the context-item page is not shown. The chosen driver overrides `--driver` and every `settings.yaml` source for this run. Ignored with a warning when stdin is not a terminal. |
| `--dry-run` | Print the resolved command, working directory, and merged environment variables without executing. |
| `--subprocess` | Use `subprocess.run()` instead of `os.system()` (default). |
| `--setup` | Force the guided interactive setup to create `.topsailai/settings.yaml` when it is missing. |
| `--non-interactive` | Never prompt. A missing `.topsailai/settings.yaml` uses the built-in default configuration, an existing configuration uses the `default` context item when present, and any remaining ambiguity falls back to the base item `_` so an agent is always launched. Cannot be combined with `--setup` or `--select-driver`. |
| `--scan <folder>` | Scan the specified folder and print its tree structure, then exit. Reuses the same ignore rules and formatting as the workspace scan. Only folders are listed unless files are explicitly requested. |
| `--include-files` | Also list files in the scanned tree (both `--scan` output and the folder tree appended to `TOPSAILAI_CONTEXT_USER_MESSAGE`). Overrides `TOPSAILAI_CLI_SCAN_INCLUDE_FILES`. |
| `--folders-only` | List folders only, suppressing files. This is the default behavior; the flag is provided to override `TOPSAILAI_CLI_SCAN_INCLUDE_FILES`. Mutually exclusive with `--include-files`. |
| `--exclude <names>` | Ignore these file or folder names while scanning. Accepts comma-separated names with fnmatch wildcards (for example `build,dist,*.log`). May be repeated. Merged with `TOPSAILAI_CLI_SCAN_EXCLUDE`. |

## Scan Mode (Folders Only vs. Files)

The scan lists folders only by default, for both the `--scan` output and the workspace folder tree appended to
`TOPSAILAI_CONTEXT_USER_MESSAGE`. Files are omitted from the tree, which keeps the first-turn context small on large
repositories while still showing the directory layout the agent can navigate. Markdown files are the one exception:
they stay visible by default (see "Preferred Extensions").

Pass `--include-files` to list files as well:

```bash
# Folders only (default)
topsailai_launch_agent --scan ./src/topsailai/cli

# Folders and files
topsailai_launch_agent --scan ./src/topsailai/cli --include-files
topsailai_launch_agent --include-files
```

`--folders-only` forces the folders-only mode and takes precedence over an enabling environment variable or setting. The
two flags are mutually exclusive.

Precedence:

1. `--include-files` or `--folders-only` on the command line.
2. `TOPSAILAI_CLI_SCAN_INCLUDE_FILES` from the merged environment (selected item, then base `_`, then the OS environment).
3. `scan.include_files` from `.topsailai/settings.yaml`.
4. Folders only.

A symlinked folder stays visible as a leaf entry in folders-only mode (it is not descended into); a symlinked file is
hidden like any other file unless its extension is preferred. Hidden names, `.gitignore` rules, and the exclusion filters
described below apply unchanged in both modes.

### Preferred Extensions

`scan.preferred_extensions` in `.topsailai/settings.yaml` keeps selected files in the tree even while the scan is in
folders-only mode. This gives a compact middle ground between "folders only" and "every file": the agent sees the
directory layout plus the source files that matter, without listing build outputs, logs, or other noise.

```yaml
scan:
  include_files: false
  preferred_extensions: [".py", ".md"]
```

- **Default:** when `include_files` is `false` and `preferred_extensions` is absent from `settings.yaml`, the scan
  defaults to `[".md"]`, so markdown files stay visible in the compact tree.
- **Opting out:** an explicit `preferred_extensions: []` disables the default and lists no extra files.
- Matching is case-insensitive, so `README.MD` matches `.md`.
- A leading dot is optional; `py` and `.py` are equivalent.
- The list is only consulted while `include_files` is false. When files are listed anyway (via `--include-files`,
  `TOPSAILAI_CLI_SCAN_INCLUDE_FILES`, or `scan.include_files: true`), every file is already included.
- Hidden names, `.gitignore` rules, `TOPSAILAI_CLI_SCAN_EXCLUDE*`, and `--exclude` still apply to preferred files.
- The list may also be given as a single comma-separated string (`preferred_extensions: "py,md"`).


## Scanning a Folder

Use `--scan <folder>` to preview the folder tree that would be generated for a given directory. This option does not launch an agent driver; it only prints the tree and exits.

```bash
./topsailai_launch_agent.py --scan ./src/topsailai/cli
topsailai_launch_agent --scan ./src/topsailai/cli
```

The output uses the same ignore rules and tree formatting as the workspace scan appended to `TOPSAILAI_CONTEXT_USER_MESSAGE`, including the folders-only default (see "Scan Mode (Folders Only vs. Files)"). Hidden files and directories are excluded, and `.gitignore` patterns are respected. Add `--include-files` to list files as well, and `--exclude <names>` to ignore extra file or folder names for a single run (see "Command-Line Exclusions"). The tree is also bounded by the same `TOPSAILAI_CLI_SCAN_MAX_TOKENS` budget (see "Folder Tree Token Budget").

## Environment Variables

The variables below are consumed only by `topsailai_launch_agent`. They are intentionally kept out of the global
`docs/usage/Environment_Variables.md`; this section is their single source of truth.

| Variable | Applies to | Accepted format | Default | Example |
|----------|------------|-----------------|---------|---------|
| `TOPSAILAI_SESSION_ID` / `SESSION_ID` | launched agent session identity | non-empty string | current local time as `YYYYMMDDHHMMSS` when both are unset or empty | `my-session` |
| `TOPSAILAI_CLI_SCAN_EXCLUDE` | both files and directories | comma-separated names, fnmatch wildcards | unset (filter disabled) | `node_modules,.cache,tmp` |
| `TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS` | directory names only | comma-separated names, fnmatch wildcards | unset (filter disabled) | `vendor,build,dist` |
| `TOPSAILAI_CLI_SCAN_EXCLUDE_FILES` | file names only | comma-separated names, fnmatch wildcards | unset (filter disabled) | `*.log,*.tmp,Makefile` |
| `TOPSAILAI_CLI_SCAN_MAX_TOKENS` | size of the scanned folder tree | integer | `20000` | `5000` |
| `TOPSAILAI_CLI_SCAN_INCLUDE_FILES` | whether the scanned folder tree lists files | boolean-like string (`1`/`true`/`yes`/`on`, `0`/`false`/`no`/`off`) | unset (folders only) | `true` |
| `TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS` | stale-file cleanup in `{workspace}/.tmp/` on launch | float greater than zero | `1` | `0.5` |
| `TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB` | minimum available memory required to launch an agent | integer MiB; `0` disables the gate | `300` | `500` |

When either session variable is supplied, the launcher uses its value and passes the same value through both variables. When neither is supplied, it creates one before launching the driver.

### Legacy Variable Names

Every renamed variable in the table above still accepts its previous unprefixed name as a deprecated fallback, so an
environment that still exports `TOPSAILAI_SCAN_MAX_TOKENS` keeps working without a change. Resolution rules:

- The prefixed name always wins when both names are set, so a variable can be migrated one at a time.
- An empty value counts as configured and does not fall back to the legacy name.
- The first use of a legacy name prints one `[WARN] <old> is deprecated; use <new> instead.` notice on stderr; the
  notice is not repeated for the same variable within one process.

| Prefixed name | Accepted legacy name |
|---------------|----------------------|
| `TOPSAILAI_CLI_SCAN_EXCLUDE` | `TOPSAILAI_SCAN_EXCLUDE` |
| `TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS` | `TOPSAILAI_SCAN_EXCLUDE_DIRS` |
| `TOPSAILAI_CLI_SCAN_EXCLUDE_FILES` | `TOPSAILAI_SCAN_EXCLUDE_FILES` |
| `TOPSAILAI_CLI_SCAN_MAX_TOKENS` | `TOPSAILAI_SCAN_MAX_TOKENS` |
| `TOPSAILAI_CLI_SCAN_INCLUDE_FILES` | `TOPSAILAI_SCAN_INCLUDE_FILES` |
| `TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS` | `TOPSAILAI_TMP_CLEANUP_MAX_AGE_DAYS` |

### Scan Exclusion Filters

`TOPSAILAI_CLI_SCAN_EXCLUDE`, `TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS`, and `TOPSAILAI_CLI_SCAN_EXCLUDE_FILES` filter specific names out of
the scanned workspace folder tree — the tree appended to `TOPSAILAI_CONTEXT_USER_MESSAGE` and the tree printed by `--scan`.

- All three accept comma-separated names and support fnmatch wildcards (for example `*.log`, `build*`).
- Unset or empty values disable the corresponding filter.
- Names starting with `.` are already excluded by default and do not need to be listed here.

```bash
# Exclude names whether they are files or directories
export TOPSAILAI_CLI_SCAN_EXCLUDE="node_modules,.cache,tmp"

# Exclude only directories
export TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS="vendor,build,dist"

# Exclude only files
export TOPSAILAI_CLI_SCAN_EXCLUDE_FILES="*.log,*.tmp,Makefile"
```

They can also be seeded from `.topsailai/settings.yaml`, because the launcher loads `self_environs` into its own process
environment before scanning:

```yaml
self_environs:
  TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS: "vendor,dist"
```

### Scan File Inclusion

`TOPSAILAI_CLI_SCAN_INCLUDE_FILES` controls whether the scanned folder tree lists files or only folders. It applies to the
tree appended to `TOPSAILAI_CONTEXT_USER_MESSAGE` and to the tree printed by `--scan`.

- Unset, empty, or any falsy value (`0`, `false`, `no`, `n`, `off`) keeps the default folders-only tree.
- `1`, `true`, `yes`, `y`, `on` (case-insensitive) list files together with folders.
- Any other value prints a warning to stderr and falls back to the folders-only default.
- `--include-files` / `--folders-only` on the command line always take precedence over this variable.

```bash
# List files as well as folders
export TOPSAILAI_CLI_SCAN_INCLUDE_FILES=true
```

It can also be seeded from `.topsailai/settings.yaml` through `self_environs`:

```yaml
self_environs:
  TOPSAILAI_CLI_SCAN_INCLUDE_FILES: "true"
```

### Command-Line Exclusions

`--exclude <names>` is the command-line counterpart of `TOPSAILAI_CLI_SCAN_EXCLUDE`. It applies to both the workspace folder
tree appended to `TOPSAILAI_CONTEXT_USER_MESSAGE` and the tree printed by `--scan`.

- It accepts comma-separated names and supports the same fnmatch wildcards (for example `*.log`, `build*`).
- It can be repeated; every occurrence is merged.
- It is merged with (not replacing) `TOPSAILAI_CLI_SCAN_EXCLUDE`, so environment-based defaults stay in effect.
- Use `TOPSAILAI_CLI_SCAN_EXCLUDE_DIRS` / `TOPSAILAI_CLI_SCAN_EXCLUDE_FILES` when a name must be filtered only as a directory or
  only as a file; `--exclude` matches either kind.

```bash
# Ignore these names in addition to the environment-based filters
topsailai_launch_agent --exclude "build,dist,*.log"

# Repeat the option for readability
topsailai_launch_agent --exclude node_modules --exclude "*.tmp"

# Preview the resulting tree before launching
topsailai_launch_agent --scan ./src/topsailai/cli --exclude "tests,*.md"
```

### Folder Tree Token Budget

`TOPSAILAI_CLI_SCAN_MAX_TOKENS` bounds the size of the scanned workspace folder tree, which is the largest single contributor
to the agent's first-turn context. It applies to the tree appended to `TOPSAILAI_CONTEXT_USER_MESSAGE` and to the tree
printed by `--scan`.

- Default is `20000` tokens. Set it to `0` or a negative value to scan without any limit.
- When the value is unset, empty, or not an integer, the launcher prints a warning to stderr and uses the default.
- Tokens are counted with the project tokenizer (`cl100k_base`). If that tokenizer is unavailable, a character-based
  estimate of about four characters per token is used instead, so scanning never fails.
- The budget is charged one complete line at a time, so every listed folder and file name is always whole; a name is
  never cut in half.
- As soon as the next entry would exceed the budget, scanning stops there. No deeper folder is visited and no further
  sibling is listed, so the tree is a prefix of the full scan rather than a sparse sample.
- In the default folders-only mode, fewer lines are emitted, so the same budget reaches deeper into the tree. Raise the
  budget or use `--include-files` deliberately when the agent needs file names.
- When both the workspace and an external project folder are scanned, the two trees share one budget.
- The `> <root>` header and the `.` root marker are always kept so the tree stays attributable, even if they alone
  exceed a very small budget.
- Truncation is reported twice: a `[TopsailAI-Launcher] Warning: ...` line on stderr and a trailing
  `[... folder tree truncated at N tokens ...]` line inside the tree itself.

```bash
# Keep the folder tree small on a large repository
TOPSAILAI_CLI_SCAN_MAX_TOKENS=5000 topsailai_launch_agent

# Restore the previous unlimited behavior
TOPSAILAI_CLI_SCAN_MAX_TOKENS=0 topsailai_launch_agent

# Preview how much of the tree survives a budget
TOPSAILAI_CLI_SCAN_MAX_TOKENS=5000 topsailai_launch_agent --scan ./src/topsailai/cli
```

Prefer narrowing the scan with `TOPSAILAI_CLI_SCAN_EXCLUDE*`, `--exclude`, or `TOPSAILAI_PROJECT_FOLDER` over raising the
budget, so the retained entries stay the most relevant part of the tree.

### Stale `.tmp/` Cleanup Threshold

`TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS` sets the age threshold (in days) used when the launcher clears stale files from
`{workspace}/.tmp/` on launch. Files older than this many days are removed; fresher files are kept. The value accepts a
float (for example `1` or `0.5`) and must be greater than zero. When it is unset, non-numeric, or not greater than zero,
the launcher prints a warning to stderr and falls back to the default of `1` day.

```bash
TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS=0.5 topsailai_launch_agent
```

### Stale `.tmp/` Cleanup Report

Cleanup still walks every depth of `{workspace}/.tmp/`, but the report is aggregated to the first level so a large
temporary tree does not flood the terminal:

- Each depth-1 file (including a file symlink) is printed once as `Removed stale temporary file: <name>`.
- Each depth-1 directory (including a directory symlink) is printed once as
  `Removed stale temporary entries: <name>/ (<count> removed)`.
- `<count>` is the number of files and symlinks removed beneath that depth-1 name. A depth-1 directory that is removed
  while holding no stale file counts itself as one removed entry, and directories pruned only because they became empty
  do not add to the count.
- Entries with no removals are not printed, and lines are sorted by name.
- Removal failures keep their full path and are written to stderr so they stay diagnosable.

Example:

```
[TopsailAI-Launcher] Cleaning stale files in temporary directory: /work/my-project/.tmp
[TopsailAI-Launcher] Removed stale temporary file: context.data
[TopsailAI-Launcher] Removed stale temporary entries: cache/ (3 removed)
```

## Launch Memory Gate

Before an agent is actually launched, the launcher measures the memory the kernel reports as available for new work and refuses the launch when that value is below the configured floor. The floor defaults to 300 MiB and is set by `TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB`; `0` disables the gate, and a non-numeric or negative value prints a warning and falls back to the default.

- **Measurement:** `/proc/meminfo` `MemAvailable` is read first, because it is the kernel's own estimate and already accounts for reclaimable page cache. `psutil.virtual_memory().available` is the fallback on platforms without `/proc/meminfo`. When neither source answers, the launcher prints a warning and lets the launch proceed, so an unmeasurable platform is never blocked.
- **Refusal:** the launcher prints the measured value, the required minimum, the measurement source, and what the user can do (free memory or lower the variable), then exits with status `1` without starting the driver.
- **Scope:** only the launch path is gated. Context-only output (`--print-context`, `--scan`) and the `--dry-run` preview return before the gate, so inspecting what would be launched is never refused.

## Missing Settings File

If `.topsailai/settings.yaml` is missing, the launcher asks how to proceed:

- In an interactive terminal (TTY), you are prompted to choose:
  - `[r] Run with the default agent driver` — uses the built-in default configuration (`ai_agent_driver: topsailai_agent_chats`) and launches the driver without creating a settings file. This is the default choice.
  - `[s] Run guided setup` — runs the interactive setup to create `.topsailai/settings.yaml`, then continues launching with the new configuration.
- In a non-interactive terminal, the launcher automatically runs with the built-in default configuration and does not create a settings file.
- Pass `--setup` to force the guided setup regardless of terminal type.
- Pass `--non-interactive` to skip every prompt regardless of terminal type: a missing settings file uses the built-in default configuration, an existing configuration uses the `default` context item when present, and multiple items without `default` fall back to the base item `_` with a warning.

You can still override the driver with `--driver` or the `TOPSAILAI_AGENT_DRIVER` environment variable when running with the default configuration.

## Environment Merge Order

Environment variables are merged in this order, with later sources taking precedence:

1. The system (OS) environment.
2. `_default` — legacy backward compatibility.
3. `_` — the base configuration shared by all items.
4. Item-specific values.
5. `--env KEY=VALUE` supplied by the caller on the command line.

Context sources are read in the same order: `_default` first, then `_`, then item-specific sources. See "Context Source Order" for the full fixed sequence.

`TOPSAILAI_AGENT_DRIVER` is the one value a caller cannot override through `--env`: the launcher always sets it to the driver it actually runs, because the child must advertise the driver that is really running. Every other name supplied through `--env` wins over the project configuration. An empty value is preserved rather than treated as unset, a malformed entry or an invalid variable name is a usage error, and a repeated name with a different value is rejected instead of silently keeping one of them.

The selected settings `environment` names belong to the launched manager. The launcher passes a versioned, names-only internal manifest in `TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST`. Before an AI-team manager starts a delegated member, the plugin removes every manifest-listed name and the manifest itself from the copied environment. The fresh member can therefore load its current same-named value from `.env.local`; unrelated inherited variables continue unchanged. A settings-owned name remains manager-only when `--env` overrides its manager value. The manifest contains no configuration values.

## Launch Pipeline

- Reads `.topsailai/settings.yaml` from the current working directory.
- Selects a configured context item via `--item`, or automatically chooses one based on the `context` section.
- Merges environment variables in the order described above.
- Reads the configured context sources. Each source is either a file path or a command whose stdout is captured.
- Appends `AGENTS.md`, `LEARN.md`, and `MEMORY.md` from the workspace (and `TOPSAILAI_PROJECT_FOLDER`) when they exist and are not already configured. See "Automatic Workspace Context Files".
- Appends a workspace folder tree to the assembled launcher context.
- Writes the assembled context once to a temporary file under `{workspace}/.tmp/` to avoid exceeding environment-variable size limits.
- In `static` mode, passes that file through `TOPSAILAI_CONTEXT_USER_MESSAGE`; in `dynamic` mode, exposes a re-assembling `TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT` command and leaves the launcher portion of the opening observation empty.
- Checks available memory and refuses the launch when it is below the configured floor. See "Launch Memory Gate".
- Launches the configured `ai_agent_driver` using `os.system` by default, or `subprocess.run` when `--subprocess` is passed.
- Cleans up the temporary context file on exit, uncaught exceptions, and `SIGINT`/`SIGTERM`.
- Loads the optional top-level `self_environs` section into the launcher's own process environment (`os.environ`) at startup as initial settings. These variables are NOT merged into the launched driver's environment.
- Loads the optional top-level `env_file` file(s) into the launcher's own process environment (`os.environ`) at startup, without replacing a value already present. See "Environment File (`env_file`)".

## Context Item Selection

When `--item` is omitted:

- If the `context` section is completely empty, the launcher enters an interactive setup in TTY mode.
- If only `_` is configured, `_` is used automatically.
- If exactly one non-base item is configured, that item is used automatically.
- If multiple non-base items are configured, a numbered list is shown; `default` is pre-selected if it exists.

The numbered list accepts a row number or an exact item name. It also accepts `d` (or `driver`) to open the interactive
driver menu described in [Interactive Driver Selection](#interactive-driver-selection); after the menu returns, the same
item page is rendered again so the item can still be chosen. An exact item name or a valid row number always wins over the
`d` command, so an item literally named `d` remains selectable.

## Initial Task

Pass `--task <message>` to provide the launched agent's first user task without waiting for manual task input:

```bash
topsailai_launch_agent --item default --task "Run the focused unit tests and summarize failures"
```

The launcher writes the exact UTF-8 task text to a unique file under `{workspace}/.tmp/` and passes that file path through `TOPSAILAI_TASK`. The task is not appended to `TOPSAILAI_CONTEXT_USER_MESSAGE`; startup context and the active user task remain separate. The temporary task file is removed after the driver exits, including failure paths and handled `SIGINT` or `SIGTERM` termination.

An explicit `--task` takes precedence over `TOPSAILAI_TASK` inherited from the OS environment or merged settings. When `--task` is omitted, an existing `TOPSAILAI_TASK` is preserved unchanged. Empty or whitespace-only `--task` values are rejected with a usage error.

The selected driver controls what happens after consuming the task: a single-turn driver exits after its normal turn, while a multi-turn driver may continue interactively. `--task` does not change the selected driver or `TOPSAILAI_INTERACTIVE_MODE`. It can be combined with `--non-interactive` to suppress launcher prompts as well:

```bash
topsailai_launch_agent --non-interactive --item default --task "Review the current workspace"
```

With `--dry-run`, the launcher does not create a task file or execute the driver. It reports that the initial task is configured and prints only its character count and a redacted `TOPSAILAI_TASK=<configured>` environment value; the task body is not printed.

## Non-Interactive Mode

`--non-interactive` guarantees that the launcher itself performs no interactive action. It always proceeds to launch an
agent, and it never reads from stdin.

| Situation | Result |
|---|---|
| `.topsailai/settings.yaml` is missing | The built-in default configuration is used and no settings file is created. |
| Settings exist and `default` is configured | `default` is used. |
| Settings exist with exactly one non-base item | That item is used. |
| Settings exist with multiple items and no `default` | A warning is printed and the base item `_` is used. |
| Settings exist with an empty `context` section | `_` is used and the context-setup prompt is skipped. |
| `--item <name>` is given | That item is used unchanged. |

Behavior details:

- The flag governs only this CLI's own prompting. It does not change the launched agent's `TOPSAILAI_INTERACTIVE_MODE`,
  which keeps whatever the configuration and OS environment provide.
- `--setup` and `--select-driver` exist only to open an interactive flow, so combining either of them with
  `--non-interactive` is rejected with a usage error (exit code 2) instead of silently ignoring one of the two requests.
- When several items exist and none is `default`, the fallback is reported on stderr so the arbitrary choice is visible:
  `[TopsailAI-Launcher] Warning: multiple context items are configured (...) and none is 'default'. Using the base item '_' (--non-interactive).`
  Pass `--item` to choose one explicitly.
- The flag is independent of terminal type: it behaves the same on a TTY and on a pipe, which makes it suitable for
  scripts, cron jobs, and other unattended callers.

```bash
# Unattended launch: never prompt, always start an agent
topsailai_launch_agent --non-interactive

# Unattended launch with an explicit context item
topsailai_launch_agent --non-interactive --item memo
```

## Ignoring the Base Context

`context._` (and the legacy `context._default`) is the shared base context that is injected into every launch. Pass
`--no-base-context` to ignore it for a single run:

```bash
topsailai_launch_agent --item memo --no-base-context
```

Behavior:

- Only the selected item's own context sources are read and injected into `TOPSAILAI_CONTEXT_USER_MESSAGE`.
- The automatic workspace instruction files (`AGENTS.md`, `LEARN.md`, `MEMORY.md`) are suppressed as well, because they
  belong to the default context. See "Automatic Workspace Context Files".
- Base environment variables from `environment._` / `environment._default` are still merged, so driver resolution and
  runtime settings are unchanged. The flag affects context sources only.
- When `--item` is omitted and only `_` is configured, the auto-selected item is `_`; with the flag the injected context
  is empty and the launcher prints `[TopsailAI-Launcher] Base context ignored (--no-base-context): N base source(s) skipped.`
- The interactive item-selection summary and the `--dry-run` header describe the effective sources, so base sources are
  not advertised when they will not be used.

## Driver Resolution Priority

1. Driver chosen from the interactive driver menu (item page `d` command or `--select-driver`)
2. `--driver` CLI argument
3. `TOPSAILAI_AGENT_DRIVER` from the selected item or `_` environment section
4. `ai_agent_driver` field in `settings.yaml`
5. `TOPSAILAI_AGENT_DRIVER` from the OS environment

A driver chosen from the menu is the user's most recent explicit action, so it outranks every other source for that run.
It is not persisted; the next launch resolves the driver from the sources above again.

## Interactive Driver Selection

The context-item page offers a `d` command that opens a driver menu and then returns to the same item page, so a driver
can be chosen before the context item is confirmed:

```text
Context Items:
  1. memo
  2. review

Current driver: topsailai_agent_chats
  d. Select the agent driver

Select context item (1-2, default: memo): d

Select the agent driver to launch:
  1. topsailai_agent_chats (current)
  2. topsailai_agent_plan_tasks
  3. ai-team-flow-dev
  c. Custom driver command
  b. Back to context item selection
```

Menu behavior:

- Candidates are the current effective driver followed by the built-in drivers, deduplicated.
- A number or an exact driver name selects that driver; `c` accepts a custom driver command.
- The choice is validated with the same lookup used for launching. An unresolvable driver is rejected immediately and the
  menu is shown again, so a typo never reaches the later degrade-to-default path.
- `b`, an empty answer, or a prompt timeout keeps the current driver and returns to the item page.
- After a successful selection the launcher prints `[TopsailAI-Launcher] Driver selected: <driver>` and re-renders the
  item page with the new driver shown as `Current driver:`.
- An item literally named `d` or `driver` is never shadowed: an exact item name or a valid row number always wins, and
  the `d` command is only interpreted when no item matches.

`--select-driver` opens the driver menu before launching even when the item page is not shown, which happens when zero or
one non-base item is configured or when the built-in default configuration is used. When stdin is not a terminal the flag
is ignored with a warning and the normally resolved driver is used.

## Configuration File

The settings file is `.topsailai/settings.yaml` in the current working directory. Example structure:

```yaml
ai_agent_driver: "topsailai_agent_chats"
workspace: "."
env_file: "path.env.local"
context_delivery:
  mode: static
  script: "topsailai_launch_agent"
scan:
  include_files: false
  preferred_extensions: [".md"]
context:
  _: []
  default: []
  memo: []
environment:
  _:
    TOPSAILAI_INTERACTIVE_MODE: "1"
  default: {}
  memo:
    TOPSAILAI_AGENT_DRIVER: "topsailai_agent_chats"
```

- `_` is the base configuration shared by all items.
- `_default` is still supported for backward compatibility.
- Context sources are file paths (strings), `skill://` sources (strings or dicts), or command sources (dicts).
- File paths are relative to `workspace` unless they start with `/`.
- `skill://` sources load a document from a skill folder; see "Skill Context Sources".
- The optional `scan` section controls the workspace folder tree: `include_files` (boolean, default `false`) lists
  files as well as folders, and `preferred_extensions` (list of strings) keeps selected files in folders-only mode,
  defaulting to `[".md"]` when the key is absent. See "Scan Mode (Folders Only vs. Files)" and "Preferred Extensions".

### Skill Context Sources

A `skill://` context source loads a document from a skill folder instead of the workspace:

```text
skill://<skill-name>/<relative-path-inside-the-skill-folder>
```

The skill name is the skill folder basename (the name the skill registry uses) or the `name`
declared in the skill's `SKILL.md` front-matter. The relative path is resolved inside the
matched skill folder and must not escape it. An unknown skill, an ambiguous skill name, a
missing document, or a path containing `..` raises an error instead of being skipped.

```yaml
context:
  _:
    - "README.md"
    - "skill://topsailai-agent-worker/references/model-usage-statistics.md"
    - type: skill
      path: "topsailai-agent-worker/references/runtime-emergency-env-override.md"
      label: "runtime-override"
```

Supported fields for skill sources (dict form):

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `type` | string | required | Must be `skill`. |
| `path` | string | required | `skill://<skill-name>/<relative-path>` or just `<skill-name>/<relative-path>`. |
| `label` | string | the source string | Label used in the formatted context block. |

Skill content is formatted as:

```text
> Skill: <label> > START
<content>
> Skill: <label> > END
```

### Command Context Sources

A command context source runs a shell command and captures its stdout as context content.

```yaml
context:
  _:
    - "README.md"
    - type: command
      command: "git log --oneline -10"
      timeout: 5
      label: "recent-commits"
    - type: command
      command: "git status --short"
      shell: true
      label: "git-status"
```

Supported fields for command sources:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `type` | string | required | Must be `command`. |
| `command` | string | required | The command to execute. |
| `shell` | bool | `true` | Whether to run the command through a shell. |
| `timeout` | number | `30` | Maximum execution time in seconds. |
| `label` | string | command string | Label used in the formatted context block. |
| `on_error` | string | `abort` | Behavior when the command fails or times out: `include` (include error message), `skip` (skip the block), or `abort` (raise an error). |
| `cwd` | string | `workspace` | Working directory for the command. |
| `environ` | dict | `{}` | Extra environment variables for this command only. |

Command output is formatted as:

```text
> Command: <label> > START
<stdout>
> Command: <label> > END
```

## Examples

```bash
# Launch with the default item
topsailai_launch_agent

# Launch a specific item
topsailai_launch_agent --item memo

# Preview what would be executed
topsailai_launch_agent --item default --dry-run

# Use subprocess.run instead of os.system
topsailai_launch_agent --subprocess

# Force interactive setup
topsailai_launch_agent --setup

# Unattended launch that never prompts
topsailai_launch_agent --non-interactive

# Scan a folder and print its tree structure
topsailai_launch_agent --scan ./src/topsailai/cli
```

## Notes

- A temporary context message file is written under `{workspace}/.tmp/` and cleaned up on exit, uncaught exceptions, and `SIGINT`/`SIGTERM`.
- On launch, the launcher clears stale files in `{workspace}/.tmp/`. Only files older than the configured age threshold are removed; fresher files are preserved so ongoing work is not lost on relaunch. Empty subdirectories left behind are pruned and the `.tmp/` directory is recreated if missing. The report is aggregated to the first level of `.tmp/`: each depth-1 file is printed once, and each depth-1 directory is printed once with the number of entries removed beneath it, so repeated names never appear. Symlinks are handled safely: if the `.tmp/` directory itself is a symlink, only the symlink is removed (never the data it points to), and any symlink entry inside `.tmp/` is removed as a link only, never its target, so cleanup never deletes files outside the workspace. See `TOPSAILAI_CLI_TMP_CLEANUP_MAX_AGE_DAYS` and "Stale `.tmp/` Cleanup Report" above.
- The launcher changes to the configured `workspace` before running the driver.
- In `--dry-run` mode, command context sources are listed but not executed.
- In `--dry-run` mode, the launcher prints `[TopsailAI-Launcher] Context token count: N` for the assembled context message. The count is informational only; when it cannot be computed the launcher prints a warning and continues. Use it to check how much of the first-turn context the folder tree consumes before raising `TOPSAILAI_CLI_SCAN_MAX_TOKENS`.

### Self Environs (Initial Settings)

The optional top-level `self_environs` section is a flat mapping of
environment-variable name to value. Its variables are loaded into the
launcher's OWN process environment (`os.environ`) at startup as initial
settings. Unlike the `environment` section, these variables are NOT merged
into the launched driver's environment; they only seed the launcher process
itself (for example `TOPSAILAI_HOME`, proxy settings, or `PYTHONPATH`).

```yaml
self_environs:
  TOPSAILAI_HOME: "/custom/home"
  HTTPS_PROXY: "http://proxy.example:3128"
```

### Environment File (`env_file`)

The optional top-level `env_file` key names one environment-variable file, or a
list of them, that the launcher loads into its OWN process environment
(`os.environ`) at startup. Use it to keep local values such as workspace paths
out of the settings file itself.

```yaml
env_file: "path.env.local"
```

```yaml
env_file:
  - "path.env.local"
  - "secrets.env.local"
```

- A relative path is resolved against the configured `workspace`, matching the
  rule for context file paths; an absolute path is used as given.
- Files are loaded in the listed order with `override=False`, so a value already
  present in the process environment is never replaced. A caller's exported
  value therefore outranks the file, and `self_environs` (applied first) outranks
  the file as well.
- A missing file is ignored. A malformed value (not a path or a list of paths, or
  a blank entry) prints a warning and the launch continues.
- Like `self_environs`, these variables seed the launcher process environment.
  The launched driver inherits them because its environment is built from the
  launcher's process environment, and the `environment` section still outranks
  them for a name it also sets.
- The key is honored on the `--scan` path as well as the normal launch path.

