---
maintainer: AI
author: DawsonLin
workspace: /TopsailAI
ProjectFolder: /TopsailAI
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
---

# Development Guide

Setup, build, run, and test instructions for the TopsailAI repository.

## Repository layout

This repository holds the core project and a set of symlinks to sibling
repositories. Only `src/topsailai` lives here.

| Path | What it is |
| --- | --- |
| `src/topsailai/` | The core project, tracked in this repository |
| `src/topsailai_agent_cluster` | Symlink to its own repository |
| `src/topsailai_agent_community` | Symlink to its own repository |
| `src/topsailai_agent_daemon` | Symlink to its own repository |
| `src/topsailai_connector` | Symlink to its own repository |
| `src/topsailai_data` | Symlink to its own repository |
| `src/topsailai_scheduler` | Symlink to its own repository |
| `src/topsailai_agent` | Relative alias pointing at `src/topsailai` |
| `build/` | Packaging resources |
| `docker/` | Container image definitions |
| `scripts/` | Repository-level helper scripts |

The symlinks are absolute and machine-local. A fresh clone will show them as
broken until they are recreated. See `src/README.md` for the reason they exist
and how to rebuild them.

Change a sibling project inside its own repository, never through the symlink
here.

## Prerequisites

- Python 3.13 or newer.
- `uv` for dependency and environment management.
- Go, only when working on a sibling project that is written in Go.
- Docker, only for the container image targets.

## Setup

Install the Python dependencies declared in `pyproject.toml`:

```bash
uv sync
```

The core project is imported from the repository root, so `src/` must be on the
import path. Running through the entry point in `src/topsailai/bin/` sets this up
for you.

## Configuration

Configuration is read from environment variables. A template lives in
`src/topsailai/env_template/`. Copy it to `.env.local` at the repository root and
fill in the values you need.

The service loads `.env.local` or `.env` from the working directory at startup.
Every configuration item has a default so the service can start without manual
tuning, except the ones that identify an external dependency you must supply.

## Run

The main entry point is `src/topsailai/bin/topsailai`. It is an interactive
session watcher and manager.

```bash
src/topsailai/bin/topsailai -h
```

The tool can read its own documentation:

```bash
src/topsailai/bin/topsailai --list-docs
src/topsailai/bin/topsailai --read-doc usage/topsailai.md
```

## Test

Tests live under `src/topsailai/tests/`, split into `bdd/`, `integration/`,
`manual/`, and `demo/`.

Run the suite without colour:

```bash
uv run pytest --color=no src/topsailai/tests
```

For a quick pass while iterating:

```bash
uv run pytest -q --tb=line --disable-warnings src/topsailai/tests
```

A sibling project carries its own test suite and its own command. Run it inside
that project's repository.

## Build

The `Makefile` at the repository root is the single entry point for packaging.

```bash
make help
make deb
make image
make clean
```

| Target | Result |
| --- | --- |
| `deb` | Debian package for the core agent, as a development build |
| `image` | Container image built from that package |
| `release` | Build, tag and push a release; `REVISION` defaults to 1 |
| `clean` | Removes build output |
| `build-deb` | Compatibility alias for `deb` |
| `build-docker` | Compatibility alias for `image` |

`OUTPUT_DIR` sets where packages are written and defaults to `build/output`.
`DOCKER_TAG` sets the image tag and defaults to the version of the package that
was just built, so one build produces one string.

`DATA_DEB_DIR` sets where the optional `topsailai-data` package is read from and
defaults to `src/topsailai_data/build/output`. It is a separate directory because
that project packages itself, and because `deb` clears `OUTPUT_DIR` before
packaging, so a data package placed there could not survive the build. Only the
client package is staged into the image; the server package carries no
executable, only the skill that documents `serve`, and the image runs no server.

## Version

The project-root `VERSION` file is the single source of truth for the product
version, written as `0.x.y`. `pyproject.toml` declares `dynamic = ["version"]`
instead of carrying a copy, so the packaging metadata has no second answer to
drift from; a test asserts the declaration and fails if a literal is
reintroduced. `build/build.yaml` carries no version number and no longer decides
the scheme, because the build passes `-s` explicitly.

A development build does not consume a version number. It produces

```
0.x.y-0.dev<commit-time>.<short-commit>
```

where the timestamp comes from the commit, not from the build. That one string is
both the Debian package version and the Docker image tag, so a running container
can be matched to an installed package without a lookup table. Neither `~` nor
`+` appears in it, because Docker rejects both as an invalid reference format.

The packaged binary reports the base `0.x.y`; the package carries the build stamp.
That is deliberate, not a mismatch: the binary answers "which product version is
this", and the package answers "which build of it".

`--version` and `-v` print the same document, and `--version --json` prints the
same fields as one JSON object: `component`, `version`, `commit`, `treeState`,
`buildDate`, `toolchain`, `compiler`, `os`, `arch`. The commit is the full
40-character hash, and a modified working tree is reported in `treeState` rather
than appended to the version string.

### Releasing

```bash
make release
```

The revision defaults to 1: `0.x.y-1` is the first packaging of upstream `0.x.y`,
and `-2` means the same upstream version repackaged because the packaging itself was
wrong. It resets to 1 whenever the upstream version changes. It is not a build number
and not a release counter. State it only when it differs:

```bash
make release REVISION=2
```

A default can only be wrong in a way the tag guard already refuses, because the tag is
`v0.x.y` and carries no revision: a second releaser is stopped by the existing-tag
refusal, which names `REVISION=2` as the remedy. The target refuses on a non-numeric or
zero revision, a dirty working tree, a `VERSION` that differs from the value in `HEAD`,
and an existing tag — all before anything irreversible happens. It prints the full
version it is about to release while that is still reversible, then builds
`0.x.y-<revision>`, tags the image `sha-<commit>` and `latest`, creates an annotated
`v0.x.y` tag, pushes it, and verifies on the remote that the tag points at the released
commit.

The version scheme is passed to the packager as `-s <name>`, which takes precedence
over `build/build.yaml`. Development builds use `semver-dev` and the release target
overrides it with `semver-release`, so no build modifies a tracked file to select its
own behaviour. An unknown scheme name is rejected by the packager, which prints the
accepted list.

### Upgrading from the bare-timestamp scheme

Packages built before this contract carried a version such as
`20261210224932+18b83fb0`. The new string sorts *below* that one, so `dpkg`
treats the install as a downgrade and refuses it. This is a one-time migration,
not a permanent property of the scheme.

**The chosen path is uninstall, then install.** It settles the ordering problem
once, and every later package compares normally because both sides then use
`0.x.y`:

```bash
dpkg -r topsailai
dpkg -i <package>.deb
```

Two alternatives were considered and rejected:

- `dpkg -i --force-downgrade <package>.deb` — works, but it suppresses the
  ordering check for that one install while leaving the old version's files
  behind, so the result depends on which files the two packages happen to share.
  It also teaches an operator to reach for a force flag, which is the habit that
  hides a real downgrade later.
- Adding an epoch (`1:0.1.0-...`) — makes the new string sort above the old one
  permanently, but an epoch is a permanent property of the version string: it
  must be carried by every future package and every Docker tag, and it can never
  be removed without another ordering break. Paying a permanent cost to avoid a
  one-time step is the wrong trade.

Uninstalling first is safe here because the package owns no state that must
survive the upgrade; configuration under `/etc` is preserved by `dpkg -r`, which
removes the package but not its conffiles.

## Documentation

The core project keeps its design notes and usage documents under
`src/topsailai/docs/`. They are readable through the entry point with
`--read-doc`, so the documentation ships with the tool.

## Conventions

- Commit messages follow `<type>: <description>` in the imperative mood.
- Temporary files belong under `.tmp/` and are not committed.
- Each logical change is committed on its own.
