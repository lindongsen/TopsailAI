---
maintainer: AI
author: DawsonLin
---

# The `human_tool` decision prompt fires no Hook point, so a blocked agent is never announced

## Symptom

Two ways an agent can stop and wait for a human behave differently, and the difference is invisible
to the operator:

- When a task finishes, the configured post-answer Hook script runs and a WeChat message is sent, so
  the operator sees the result on the phone without opening a terminal.
- When the agent calls `human_tool` `ask_decision` to ask for a decision, **no Hook point fires**, so
  no notice script runs and no message is sent. The question exists only in the agent's own terminal.

The silent state is the one that actually needs the human, because the agent cannot proceed without
an answer. An operator away from the machine sees nothing, assumes the agent is still working, and
the agent sits at the decision prompt until someone happens to look at a terminal.

Reported by the operator of a downstream project (a WeChat bridge embedding TopsailAI), normalized:
"when a task finishes a WeChat message is sent automatically, but when `human_tool` asks for a
decision no WeChat message is sent — is a configuration item missing?"

That last clause is the operator's hypothesis. It is refuted below.

## Reproduction

1. Configure a notice Hook script on the input path, for example
   `TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_MESSAGE=<script>`.
2. Run an agent interactively and let it finish a task: the post-answer script runs and the notice
   arrives.
3. Let the agent call `human_tool` `ask_decision`: the agent blocks at the prompt and **no** script
   runs, on either the `with_timeout` or the `plain` input branch.

Evidence basis, stated precisely: the asymmetry was reported by the downstream operator on
2026-12-07 and confirmed by code tracing against `staging` at `/TopsailAI` on the same day. The
decision path was **not** executed end to end for this report; the claim rests on the call graph and
on the absence of any Hook invocation in `input_from_pipe_session` and `input_one_line`. The
downstream project independently confirmed the working half by observing a real notice on task
completion and a real notice on the ordinary message prompt, with its notice script bound to
`TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_MESSAGE` and `TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_YES`.

## Root cause

The decision path never calls a Hook point. The two input paths that do work call one explicitly, and
the decision path bypasses both.

| Behaviour | Entry point | Fires a Hook point | Notice sent |
|---|---|---|---|
| Task completion | `workspace/agent/hooks/post_final_answer.py:15` (`TOPSAILAI_HOOK_SCRIPTS_POST_FINAL_ANSWER`) | yes | yes |
| Ordinary message prompt | `workspace/input_tool.py:404` `input_message`, Hook call at `:438` | yes | yes |
| Yes/no confirmation | `workspace/input_tool.py:528` `input_yes`, Hook call at `:552` | yes | yes |
| Decision prompt | `tools/human_tool.py:310` `ask_decision` | **no** | **no** |

The decision path in detail, all paths relative to `src/topsailai`:

- `tools/human_tool.py:310` `ask_decision` → `:358` `_validate_request` → `:368` `_build_prompt` →
  `:371` `_is_sub_agent_context` → `:377` `_resolve_input_funcs` → `:378` `_has_usable_input_source`
  → `:389` `raw_answer = with_timeout(prompt, timeout_seconds)`.
- That callable is installed by `workspace/agent/hooks/pre_run_input.py:45`
  `input_on_agent_runtime_with_timeout`, which at `:63` calls `input_from_pipe_session` **directly**.
- `input_from_pipe_session` is defined at `workspace/input_tool.py:580` and contains **no Hook call**
  (`sed -n '580,700p' workspace/input_tool.py | grep -c hook` → `0`).
- The `plain` fallback is no better: `input_one_line` at `workspace/input_tool.py:160` fires no Hook
  point either, so the gap is not specific to the pipe transport.
- `grep -n hook tools/human_tool.py` returns nothing: the tool layer itself never invokes a point.

So the defect is a **missing call in the decision path**, not a missing configuration value.

## No configuration item exists

The operator's "配置漏了" hypothesis is refuted by enumeration:

- The only Hook-script keys bound in the downstream service unit are
  `TOPSAILAI_HOOK_SCRIPTS_POST_FINAL_ANSWER` (line 40), `TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_MESSAGE`
  (line 46) and `TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_YES` (line 51).
- `grep -rn 'ENV_KEY = "TOPSAILAI_HOOK_SCRIPTS' --include="*.py" src/topsailai` returns exactly six
  lines: three production definitions —
  `workspace/agent/hooks/post_final_answer.py:15`,
  `hooks/points/workspace/before_input_message/modules/run_hook_scripts.py:25`,
  `hooks/points/workspace/before_input_yes/modules/run_hook_scripts.py:27` — one
  `EXTERNAL_HOOK_ENV_KEY` for memory writes at `tools/memory_tool_utils/memory_hooks.py:15`, and two
  test-module copies. **No production key exists for a decision prompt.**
- The workspace Hook points that exist are exactly: `after_attempt_settle_user2agent`,
  `after_heavy_task_warning`, `before_input_message`, `before_input_yes`,
  `error_heavy_task_terminated` (`ls hooks/points/workspace/`). **There is no human-decision point.**

No value of any existing key can make the decision path announce itself, because that path invokes
no point at all.

## Requested change

Add a dedicated Hook point for the decision prompt and call it from the decision path. This is the
standard fix because it puts the seam in the core project, so every embedding project gets the
behaviour by binding one environment variable instead of reimplementing the tool.

### Proposed point

`hook__workspace__before__input_decision`, mirroring `before_input_message`:

- Package `hooks/points/workspace/before_input_decision/` with `__init__.py`, `point.py` and
  `modules/run_hook_scripts.py`.
- `point.py`: `NAME = "hook__workspace__before__input_decision"`, `phase="before"`, `mode="sync"`,
  `owner="workspace.input_tool"`, `failure_policy="report"`, `latency_budget_ms=1_000`.
- Payload: `{"tips": <the built prompt>}`. The question text must travel, not only a "waiting"
  flag, so the operator can answer from the phone. `payload_limit_bytes=8192` matches the existing
  message point.
- **The prompt is not length-bounded today.** `_build_prompt` (`tools/human_tool.py:150`) applies no
  cap to `question`, and `freeze_json` (`hooks/validation.py:36`) **raises** when a payload exceeds
  `max_bytes` rather than truncating it. An oversized question would therefore make the point fail
  instead of announcing a shortened prompt. The call site must truncate `tips` to a fixed budget
  (for example 8000 characters with an explicit truncation marker) before invoking the point, and a
  test must cover a question far larger than the budget.
- `modules/run_hook_scripts.py`: `ENV_KEY = "TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_DECISION"`,
  `TIPS_ENV = "TOPSAILAI_INPUT_TIPS"`, and the same "log and never raise" behaviour as
  `before_input_message/modules/run_hook_scripts.py:30-37`.

No catalog registration is required. `hooks/point_entry.py:162` `execute_point` derives the folder
from the name at `:173-174` (`base / domain / f"{phase}_{action}"`) and auto-discovers `modules/` and
`scripts/` at `:177-178`, so a new package is picked up by name alone. `hooks/points/__init__.py`
states "without automatic registration" and `initialize_hook_points`
(`hooks/__init__.py:205`) only reads `TOPSAILAI_HOOK_POINTS` for extra resource selections, which is
not needed for a bundled module.

### Call site

In `tools/human_tool.py`, after `:368` `prompt = _build_prompt(...)` and after the guards at `:371`
and `:378` (so a sub-agent context or a missing input source does not announce a prompt nobody will
see), invoke the point before `:389`:

```python
from topsailai.hooks.points.workspace.before_input_decision import (
    hook__workspace__before__input_decision,
)
hook__workspace__before__input_decision(tips=prompt)
```

Import inside the function, matching the existing lazy-import style at
`workspace/input_tool.py:434` and `:548`. The call must be wrapped so a Hook failure never fails the
turn, consistent with `failure_policy="report"` and with the "observation, not a gate" contract
documented in `before_input_message/modules/run_hook_scripts.py:12-14`.

### Alternative considered and rejected

Reusing `hook__workspace__before__input_message` from the decision path was considered. It was
rejected because it would make one point mean two different things, and because a project that binds
the message point for ordinary prompts would silently start receiving decision notices with no way to
opt out. A separate point keeps the two behaviours independently bindable.

## Acceptance criteria

- A decision prompt fires `hook__workspace__before__input_decision` exactly once, carrying the
  prompt text in `tips`, truncated to the fixed budget with a visible marker when the question is
  longer, so an oversized question still announces rather than failing the payload.
- A project that binds `TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_DECISION` receives the question and can
  answer from a remote channel; the answer still reaches the decision prompt unchanged.
- A Hook failure is logged and never fails the turn, and never changes the returned
  `status`/`answer`.
- No point fires when `_validate_request` rejects the request, when `_is_sub_agent_context()` is
  true, or when `_has_usable_input_source` is false.
- The existing `before_input_message` and `before_input_yes` behaviour is unchanged.
- Unit tests cover: the point fires with the prompt text, the three suppression cases, a raising
  script does not fail the turn, and the answer path is unaffected.

## Impact

Every project embedding TopsailAI that relies on a Hook script to notify a human is affected: the
one state that requires human action is the one state that is silent. Downstream projects currently
have no supported way to fix this, because the decision path exposes no seam.

## Downstream workaround that this issue should retire

The reporting project (a WeChat bridge) currently works around the gap with a workspace plugin tool
that overrides the builtin `ask_decision` by registering the same registry key, sends a notice through
its existing bridge action, and then delegates to the builtin. It works and is verified, but it is a
per-project duplicate: every other embedding project would have to copy it, and it shadows a builtin
tool, which is fragile against upstream changes.

Once this issue is fixed, that override should be deleted and replaced by one line in the service
unit:

```text
Environment="TOPSAILAI_HOOK_SCRIPTS_BEFORE_INPUT_DECISION=<notice script> timeout=10 env_keys=..."
```

## Not analyzed here

- Whether the notice should be suppressed after the decision is answered or times out. The point
  fires before the prompt, so a "resolved" notice would need a second point or a return-path
  observation. That is a separate decision and is deliberately out of scope.
- Whether one message per question or one summary message is preferable for a long chain of
  decisions. The point fires per prompt; aggregation, if wanted, belongs in the notice script, not in
  the core point.
- Whether `input_one_line` (`workspace/input_tool.py:160`) should also fire the message point. It
  currently does not, which is a separate inconsistency from this issue and is not required to fix
  the decision path.
