---
maintainer: AI
author: DawsonLin
workspace: .
ProjectFolder: .
ProjectRootFolder: .
ProjectCode: TOPSAILAI
programming_language: python
---

# Engineering Contract

## Boundary map

### S-01 Launcher to manager process

- Sides: agent launcher and selected manager driver.
- Direction: launcher to manager.
- Transport: process environment.
- Semantics: selected `settings.yaml` values and `TOPSAILAI_MANAGER_SETTINGS_ENV_MANIFEST` reach the manager. The versioned JSON manifest contains sorted variable names only.
- Error behavior: no setting values are placed in the manifest.
- Timeout and retry: not applicable to process creation.
- Compatibility: existing manager environment precedence is preserved.
- Owner: launcher.
- Related requirement: PRD-M01.

### S-02 Manager to member process

- Sides: AI-team manager plugin and delegated member launcher.
- Direction: manager to member.
- Transport: process environment.
- Semantics: ordinary inherited process configuration and member runtime values cross the boundary; manifest-listed settings values and the manifest itself do not.
- Error behavior: a missing manifest preserves legacy behavior; a present malformed, unsupported, or structurally invalid manifest prevents member launch and reports the reason.
- Timeout and retry: member execution uses the existing process lifecycle.
- Compatibility: member-local `.env.local` remains the source for a filtered name; unrelated inherited values retain existing behavior.
- Owner: AI-team plugin.
- Related requirement: PRD-M01.

### S-03 Agent process to runtime observer

- Sides: running Agent process and control-channel runtime observer.
- Direction: Agent process to observer.
- Transport: existing control-channel instruction response.
- Semantics: the process publishes its current session start, active time, waiting time, lifecycle state, settled turn count, and the current turn's start time and elapsed time from its in-memory tracker; the current-turn values are absent while no turn is active.
- Error behavior: existing per-process runtime collection errors remain isolated to that runtime record.
- Timeout and retry: the existing control-channel timeout and no-retry behavior apply.
- Compatibility: live timing fields are additive.
- Owner: AI Core session lifecycle.
- Related requirement: PRD-M02.

## Ownership and invariants

- The launcher owns settings-origin provenance.
- The manager owns selected workspace setting values.
- The member owns values loaded from its local environment files.
- The manifest contains names only, uses version `1`, and must not cross into the member process.

## Forbidden crossings

- A manager's selected `settings.yaml` environment value must not enter a delegated member through inherited process state.
- The implementation must not hardcode a replacement member value.

## Non-goals

This contract does not remove ordinary environment inheritance or redefine the existing settings precedence order.
