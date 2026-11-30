---
maintainer: AI
author: DawsonLin
workspace: /TopsailAI/src/topsailai_agent_cluster
ProjectFolder: /TopsailAI/src/topsailai_agent_cluster
ProjectRootFolder: /TopsailAI
ProjectCode: topsailai_agent_cluster
programming_language: go
---

# The Server's channel writes are still unbounded

## Trigger

Found while fixing the Endpoint side of
`issues/done/blocked-channel-write-outlives-server-liveness-window.md`. The Endpoint
now bounds every channel write, but the Server writes through the same library with
no bound at all.

## Symptom

The same failure appears in the opposite direction. A Server that is inside a
blocked write cannot answer a heartbeat, so the Endpoint's own liveness rule
declares the Server unhealthy and closes the link. The Server process is healthy
throughout, and its log explains nothing, because writing a log line travels the
same blocked path.

## What the evidence shows

Every Server write goes through `wsjson.Write` with a context that carries no
deadline:

- `internal/channel/server.go` — the heartbeat acknowledgement inside the read loop,
  and command dispatch to a peer.
- `internal/channel/detail.go`, `history.go`, `launch.go`, `model.go`, `project.go`,
  `refresh.go` — the query replies.

`SetWriteDeadline` appears nowhere in the project, so no write anywhere has a bound
of its own.

## Root cause

The write path was written against a context that is expected to be cancelled by
the caller, and no caller supplies a deadline for a write. The library therefore
waits for the kernel to give up on the path, which can take minutes.

## Why this matters

The Endpoint's unhealthy window is 30 seconds. A Server write that blocks for longer
than that makes the Endpoint close a link to a healthy Server, so the fleet view
shows the Endpoint reconnecting while the Server reports it online. Each side's
evidence contradicts the other, and neither log alone explains it.

## Scope

Server side only. The Endpoint side is fixed and covered by
`internal/channel/write_timeout_test.go`.

## Suggested direction

Apply the same shape the Endpoint now uses: one helper that wraps a write in a
bounded child context, used by every Server write site, plus a slow-write report so
a slow-but-successful write is visible. The bound must be shorter than the
Endpoint's unhealthy window for the same reason it is on the Endpoint side: the
write has to fail before the peer decides the writer is silent.

The Server has one extra consideration the Endpoint does not. Its read loop answers
the heartbeat inline, so a bound on that write is what keeps a blocked peer from
delaying the acknowledgement owed to a healthy one. The existing per-peer business
queue already separates business frames from the heartbeat, so the bound applies to
the write itself rather than to the queue.

## Verification

Reproduce by making one peer's socket stop reading while the Server writes to it,
then confirm the Server's write fails within the bound and the peer is removed
instead of the Server blocking. Prove the bound has teeth by removing it and
observing the write block until the kernel gives up.
