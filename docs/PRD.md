---
maintainer: AI
author: DawsonLin
workspace: .
ProjectFolder: .
ProjectRootFolder: .
ProjectCode: TOPSAILAI
programming_language: python
---

# Product Requirements

## Original request

Keep environment values selected from workspace `settings.yaml` local to the manager agent while delegated members dynamically use their own environment configuration. Record how long an AI Core session runs without treating time spent waiting for human input as active work.

## Approved requirement

### PRD-M01 Manager and member environment ownership

A manager receives the selected base and item values from `settings.yaml` `environment`. A delegated member does not inherit those settings-owned values and remains able to load current values from its own `.env.local`. Other required process environment continues to be inherited.

### PRD-M02 Session runtime recording

Each new session metadata record reports when work first started, when the session ended, elapsed wall time, active work time, input-wait time, and settled turn count. Partial values are retained at persisted lifecycle boundaries while the session is running and are available live through runtime inspection. A terminal session appends one historical summary row. Legacy metadata remains valid without migration.

## Goals and non-goals

- Keep manager-specific workspace settings out of delegated members.
- Preserve dynamic member configuration without hardcoded fallback values.
- Preserve unrelated environment inheritance.
- Do not change workspace settings files or restart running services.
- Distinguish active work from idle time spent waiting for input.
- Preserve partial values across lifecycle transitions without writing metadata for every turn.
- Do not add a historical migration.
- Append terminal summaries to the shared session statistics history without rewriting earlier rows.

## Roles and user stories

- As a team manager operator, I can tune manager context behavior without silently changing every member.
- As a member agent, I use my current local environment configuration when the manager has a setting with the same name.
- As an operator, I can compare wall time with active and waiting time for a current or completed session.

## Volume index

| Volume ID | Scope | Status | Owning module |
|---|---|---|---|
| PRD-M01 | Manager/member environment ownership | Approved | Launcher and AI-team plugin |
| PRD-M02 | Session runtime recording | Approved | AI Core session lifecycle |

## Priority

PRD-M01 and PRD-M02 are required.

## Global acceptance criteria

- The manager observes selected `settings.yaml` environment values.
- A member does not inherit those values.
- The member dynamically loads its own `.env.local` values.
- Unrelated inherited environment remains available to the member.
- Invalid ownership metadata prevents member launch instead of leaking manager values.
- A completed session reports wall, active, waiting, and turn metrics.
- Runtime inspection reports live session timing directly from the running process.
- Terminal completion appends one session summary containing identity, model endpoint, timing, request, and token totals.
- Waiting for input increases waiting time rather than active time.
- An old metadata record without runtime fields remains readable and unchanged.

## Assumptions, constraints, and open questions

The launcher and member run as separate processes. A manager not started by a manifest-aware launcher keeps the legacy inheritance behavior for compatibility. Session durations use seconds with millisecond precision. The existing metadata boundary retains its owner and gains additive fields. The runtime-inspection boundary gains live timing values, and the terminal lifecycle owns one append-only summary row.
