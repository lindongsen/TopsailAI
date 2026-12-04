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
make build-deb
make build-docker
make clean
```

| Target | Result |
| --- | --- |
| `build-deb` | Debian packages for the core agent and the data tool |
| `build-docker` | Container image built from those packages |
| `clean` | Removes build output |

`OUTPUT_DIR` sets where packages are written and defaults to `build/output`.
`DOCKER_TAG` sets the image tag and defaults to a date-based auto-increment.

## Documentation

The core project keeps its design notes and usage documents under
`src/topsailai/docs/`. They are readable through the entry point with
`--read-doc`, so the documentation ships with the tool.

## Conventions

- Commit messages follow `<type>: <description>` in the imperative mood.
- Temporary files belong under `.tmp/` and are not committed.
- Each logical change is committed on its own.
