[繁體中文](README.zh-TW.md)

# Topsail AI

**Slogan: 在不確定中定義確定性** *(Defining certainty amid uncertainty)*

Hand work to AI assistants and stay in charge of what they do, while the work
keeps moving after you close the window.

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

## Real situations it is built for

Grouped by how you meet them in a day. The first three groups are what its
authors use every day. The last gathers what it will and will not do on its own,
and what it carries from one job to the next.

### Work that runs without you

**The job you leave in a folder.** On Friday you write what you want done as a
plain Markdown file and drop it into a folder, beside a small settings file that
says when to run it. Monday morning the result is waiting. You started nothing
and restarted nothing: TopsailAI Scheduler found the file, handed it to an agent
at the time you set, and the agent worked through it. Adding a job means adding
files, removing one means deleting them. A third file marks a run as in progress,
so the same job never starts twice at once. If the machine was off when the time
came, that run is skipped rather than replayed, the same way ordinary cron
behaves.

**The alert that arrives at night.** An on-call engineer asks for a first read on
an alert. The answer is delivered to the queue the rest of the rotation reads, so
it is still there when someone opens the terminal in the morning.

### Watch it, and step in

**Which of them is still running.** You have agents on several machines. Instead
of logging into each one, you ask once and get the whole picture: what is running
where, and how far each one has got. TopsailAI Agent Cluster keeps that view,
because every machine reports what it is doing.

**What it actually received.** An agent is drifting and you want to know why. You
read the conversation as it was really delivered to the model, not the agent's own
account of it. That is usually where the misunderstanding is.

**One more thing, while it works.** It is halfway through a job and you remember
a case it should also cover. You add one sentence to the running conversation. It
picks that up in the same context and carries on; nothing is interrupted and
nothing starts over.

**A clean desk, and then it is gone.** A new piece of work should not be mixed
with the last one. You start a fresh agent with its own empty working folder, so
its files and its history are its own. When the job is done you shut it down, and
the machine goes back to what it was doing.

**Why last night's run failed.** It gives you the twenty lines that matter and
tells you how many more it skipped, instead of pasting everything and getting cut
off. You do not have to go digging yourself.

**"What did it actually do?"** After something goes wrong, you ask what ran on
this machine. You get a short summary of what happened, not a pile of raw files
to read through.

### Reach it from your phone

**A photo from the site.** You are standing in front of something and cannot
describe it well in words. You take a photo and send it to the assistant in
WeChat, asking what is wrong with it. The picture reaches the agent as a file it
can look at, and the answer comes back in the same chat, on the phone, without
opening a laptop.

**It says it is working.** A long job is quiet, and quiet looks the same as
broken. While it works, short notices come back into the WeChat conversation: the
message arrived, the agent started, the work is under way. You do not have to sit
and watch, and you do not have to wonder whether it heard you.

### It stays inside the lines

**The command it should not run on its own.** You ask it to clean up a directory.
It stops and asks you first, because that command is on the list of things a
person has to approve. You say yes, and only then does it run. You do not have to
watch every step; you only decide that one.

**The release you were about to publish.** Before publishing, you ask whether the
tree is safe to release. The assistant only looks; it cannot improvise a command
that would throw away uncommitted work.

**The thing it learned last month.** You ask about something you dealt with weeks
ago, and it answers. The same note is also in the shared index your team's other
tools read, so it is not trapped inside one assistant.

**The same task, different machine.** The same task works on one machine and
misbehaves on another. You ask what settings it is actually running with. It shows
you the list with the passwords masked, because printing them in full would put
them somewhere they should not be.

**The file from home.** You are at a client site and need a document that lives
on your home computer. You ask for it, it comes back, and your home network was
never opened to anyone.

**The team of assistants.** One assistant plans, another writes, a third checks
the result. They work on the same job instead of each starting from nothing, and
you watch the exchange and step in when something drifts.

## How a day with it looks

```mermaid
flowchart LR
    A["A message reaches you in WeChat"] --> B["You answer in the same chat"]
    B --> C["An agent starts on it"]
    C --> D["A short notice comes back: it is working"]
    E["A job you left in a folder"] --> F["TopsailAI Scheduler hands it to another agent at the set time"]
    F --> G["Two jobs run at once, on different work"]
    D --> G
    G --> H["From your phone you see which one is still running"]
    H --> I["In the evening you read the finished result"]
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
- **It lives where you already talk.** You can reach it from a chat app on your
  phone, including sending a photo, instead of opening a terminal.
- **You adopt one piece at a time.** Each part stands on its own, so you can
  begin with the piece that solves your problem today.

## How to start

There is no public release yet, so there is nothing to download and no demo to
click. Today the only way in is to build it from source on a machine you control,
which is a developer task rather than a user one.

If you want to try it early, the honest path is to follow the repository and
build it yourself when you are ready.

## Current status

In development. The core is usable for daily work by its authors, and the
surrounding parts are being brought up to the same level. There is no public
demo, screenshot, or release yet; this page will show one when there is something
real to show. Expect rough edges and changing behaviour.

## License and contact

Released under the Apache License 2.0. See [LICENSE](LICENSE).

Maintained by DawsonLin.

Developers: see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).
