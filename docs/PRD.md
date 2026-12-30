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

Keep environment values selected from workspace `settings.yaml` local to the manager agent while delegated members dynamically use their own environment configuration. Record how long an AI Core session runs without treating time spent waiting for human input as active work. Refresh dynamic Environment context after a real context summary, and avoid refreshing it on ordinary turns while Agent-to-LLM messages persist across turns.

## Approved requirement

### PRD-M01 Manager and member environment ownership

A manager receives the selected base and item values from `settings.yaml` `environment`. A delegated member does not inherit those settings-owned values and remains able to load current values from its own `.env.local`. Other required process environment continues to be inherited.

### PRD-M02 Session runtime recording

Each new session metadata record reports when work first started, when the session ended, elapsed wall time, active work time, input-wait time, and settled turn count. Partial values are retained at persisted lifecycle boundaries while the session is running and are available live through runtime inspection, which also reports the current turn's start time and elapsed time while a turn is in progress. A terminal session appends one historical summary row. Legacy metadata remains valid without migration.

### PRD-M03 Dynamic Environment context refresh timing

The Environment system message is regenerated after an applied context summary. When Agent-to-LLM messages persist across turns, ordinary turns and iterations retain that message unchanged; when persistence is disabled, turn start and requested direct-chat refresh points regenerate it, while the end of an ordinary Agent iteration does not (the per-iteration trigger is accepted but ignored for now).

### PRD-M04 Launch memory gate

Before an agent is launched, the launcher measures the memory available for new work and refuses the launch when it is below a floor that defaults to 300 MiB and is configurable through `TOPSAILAI_CLI_LAUNCH_MIN_AVAILABLE_MEMORY_MB` (`0` disables the gate). A refusal reports the measured value, the required minimum, the measurement source and the remediation on stderr and exits non-zero without starting the driver. Context-only output and the dry-run preview are not gated.

## Goals and non-goals

- Keep manager-specific workspace settings out of delegated members.
- Preserve dynamic member configuration without hardcoded fallback values.
- Preserve unrelated environment inheritance.
- Keep dynamic Environment context current after context compaction without changing it during an otherwise preserved cross-turn context.
- Do not change workspace settings files or restart running services.
- Distinguish active work from idle time spent waiting for input.
- Preserve partial values across lifecycle transitions without writing metadata for every turn.
- Do not add a historical migration.
- Append terminal summaries to the shared session statistics history without rewriting earlier rows.

## Roles and user stories

- As a team manager operator, I can tune manager context behavior without silently changing every member.
- As a member agent, I use my current local environment configuration when the manager has a setting with the same name.
- As an operator, I can compare wall time with active and waiting time for a current or completed session.
- As an agent operator, I receive refreshed Environment context after compaction without unnecessary regeneration on every preserved turn.

## Volume index

| Volume ID | Scope | Status | Owning module |
|---|---|---|---|
| PRD-M01 | Manager/member environment ownership | Approved | Launcher and AI-team plugin |
| PRD-M02 | Session runtime recording | Approved | AI Core session lifecycle |
| PRD-M03 | Dynamic Environment context refresh timing | Approved | AI core prompt and context runtime |
| PRD-M04 | Launch memory gate | Approved | Launcher |

## Priority

PRD-M01, PRD-M02, PRD-M03, and PRD-M04 are required.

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
- Each applied context summary regenerates the active Environment system message once.
- With Agent-to-LLM message persistence enabled, an ordinary turn or iteration does not regenerate the Environment message.
- With Agent-to-LLM message persistence disabled, turn start and requested direct-chat regeneration remain unchanged, while the end of an ordinary Agent iteration does not regenerate the Environment message.
- A launch is refused with a non-zero exit and a stderr message naming the measured value, the threshold and the remediation when available memory is below the floor.
- A launch proceeds when available memory is at or above the floor.
- Context-only output and the dry-run preview are never refused by the memory gate.

## Assumptions, constraints, and open questions

The launcher and member run as separate processes. A manager not started by a manifest-aware launcher keeps the legacy inheritance behavior for compatibility. Session durations use seconds with millisecond precision. The existing metadata boundary retains its owner and gains additive fields. The runtime-inspection boundary gains live timing values, and the terminal lifecycle owns one append-only summary row. Contract impact for PRD-M03: none; Environment refresh timing is internal to the AI core and does not change a cross-boundary seam.
Contract impact for PRD-M04: none; the memory gate is internal to the launcher and adds no cross-boundary seam.
