# Topsail AI

**Slogan: 在不確定中定義確定性** *(Defining certainty amid uncertainty)*

## Core Vision / Goal

We believe the future agent kernel will evolve to resemble the modern Linux
kernel:

- **Rich, well-defined parameters** — many tunable knobs whose semantics,
  scope, defaults, and effects are precisely documented and auditable.
- **Clear boundary between determinism and uncertainty** — deterministic parts
  (scheduling, concurrency, quotas, retries, permission checks, logging) stay
  explicit and controllable; nondeterministic parts (LLM inference, free-form
  generation, open-ended planning) are exposed as first-class interfaces rather
  than hidden black boxes.
- **Flexible dynamic module / plugin mechanism** — hot-pluggable, versioned
  components with dependency resolution and lifecycle hooks (load/unload/reload),
  loadable on demand without restarting the kernel.
- **First-class event mechanism** — a unified event channel for inter-member
  communication, task-state transitions, tool-call results, approval requests,
  errors, and recovery, instead of scattered callbacks or polling.

Just as the Linux kernel succeeds through stable ABIs and backward-compatible
contracts, the agent kernel must define stable external interfaces, upgrade
guarantees, and clear security/permission boundaries.

---

## Projects under `src/`

`src/` gathers the whole ecosystem in one place. Only `topsailai` lives in this
repository; every other entry is a symlink to its own independent repository,
kept here purely so the projects can be found and managed together. See
[`src/README.md`](src/README.md) for how the links work and why changes belong in
each project's own repository.

### Project: `src/topsailai`

AI-Agent Core, Agent Workers.

An interactive AI-agent runtime providing a command-line interface to watch
sessions, send messages, launch agents, and manage workspace tasks, together
with a layered engine that drives ReAct-style agent execution.

### Project: `src/topsailai_agent_cluster`

Fleet control for AI agents (Go).

One place to see and steer every agent you run, whichever machine it works on.
Agents are described and controlled through a vocabulary defined by this product
rather than by any single agent vendor, so a second agent product fits without
reshaping everything else. Built for many machines, long-running work, and
partial failure as the normal case.

### Project: `src/topsailai_agent_community`

AI-Agent Community Server (ACS, Go).

A stateless distributed service that enables humans and AI agents to collaborate
in groups (communities). Groups serve as sessions where members chat together,
with agent triggering and coordination managed by designated manager-agents over
HTTP (Gin), NATS/JetStream messaging, and PostgreSQL (GORM).

### Project: `src/topsailai_agent_daemon`

User Session Layer, It can be used to schedule agent workers.

A Python RESTful daemon exposing endpoints for managing sessions, messages,
tasks, and API keys, with optional API-key authentication, role-based permission
control, and QoS rate limiting.

### Project: `src/topsailai_connector`

Remote access to files and commands (Go).

Reach the files and commands on your own computers from anywhere without
publishing those computers to the internet. A Node on a personal computer dials
out to a Server in the cloud and serves only the operations its local policy
allows; the Server never dials the Node, so no inbound port or public address is
required.

### Project: `src/topsailai_data`

Local-first object store CLI (Go).

A data management system that unifies access to heterogeneous storage backends
through pluggable adapters. It separates **metadata** (identity, path,
description, time, status, tags) from **actual data** (plain text or arbitrary
files carried primarily by a mandatory `object.md`). The current implementation
focuses on the **local adapter**.

### Project: `src/topsailai_scheduler`

Recurring task runner (Go).

Discovers scheduled tasks from a `tasks/` folder tree and runs them on their cron
schedule. A task is three files sharing one stem: `{task}.yaml` configuration,
`{task}.md` content, and `{task}.lock` runtime lock. Adding or removing a task
means adding or removing files, with no code change and no restart.

---

## Working on a project

Each project is its own repository with its own history, tests, and build
commands. Change it inside that repository, not through the symlink here, so one
project's work never mixes with another's.
