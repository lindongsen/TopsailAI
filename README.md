[繁體中文](README.zh-TW.md)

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

## What it is

A place to hand work to AI assistants and stay in charge of what they do.

You describe an outcome, the assistants take it on, and the work keeps moving
while you are somewhere else. You can look in at any moment, correct the
direction, and read the finished result later.

## Who it is for

- People with more work than hours, who want help that does not stop when they
  close a window.
- Teams where several assistants need to cooperate on one job instead of each
  answering a separate question.
- Anyone who needs to reach their own computers from elsewhere without exposing
  those computers to the open internet.
- People who want recurring chores handled on a schedule without remembering to
  start them.

## The problem it solves

Today an assistant is usually a single conversation window. It forgets what
happened yesterday. It stops the moment you leave. It cannot open the files on
your own machine. It cannot be told to do something every morning. And while it
works, you cannot see what it is doing or change its mind.

That makes assistants good for questions and poor for work.

## Three everyday situations

**The overnight job.** You describe what you need before you leave for the day.
The next morning the result is waiting, with a record of how it got there.

**The team of assistants.** One assistant plans, another writes, a third checks
the result. You watch the whole exchange and step in when something drifts.

**The file from home.** You are at a client site and need a document that lives
on your home computer. You ask for it, it comes back, and your home network was
never opened to anyone.

## How a day with it looks

```mermaid
flowchart LR
    A["You describe the outcome"] --> B["Assistants take it on"]
    B --> C["Work continues while you are away"]
    C --> D["You look in and steer"]
    D --> E["You read the finished result"]
```

## What makes it different

- **The work outlives the window.** Closing your laptop does not end the job.
- **You can always look in.** Every step is recorded, so you can see what
  happened and why, not just the final answer.
- **Several assistants can share one job.** They hand work to each other instead
  of each starting from nothing.
- **Your own machines stay private.** They reach out; nothing reaches in.
- **Recurring work is a first-class idea.** A chore can simply exist on a
  schedule, without anyone remembering to start it.
- **You adopt one piece at a time.** Each part stands on its own, so you can
  begin with the piece that solves your problem today.

## See it in action

There is no public demo or screenshot yet. The product is still being built, and
this section will be filled in when there is something real to show.

## Current status

In development. The core is usable for daily work by its authors, and the
surrounding parts are being brought up to the same level. Expect rough edges and
changing behaviour.

## License and contact

Released under the Apache License 2.0. See [LICENSE](LICENSE).

Maintained by DawsonLin.

Developers: see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).
