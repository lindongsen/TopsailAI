# TopsailAI Agent

AI-Agent Core, Agent Workers

## Logical Components

1. Common Utils
2. Agent Core       -> Agent Enginering Framework
3. Agent Workers    -> Worker Entry

Folder Details:
```
- Common Utils
  - logger/
  - utils/
  - human/        -> General methods closely related to humans, such as defining names, identity identifiers, etc.

- Agent Core
  - prompt_hub/   -> Prompt Management & External
  - skill_hub/    -> Skill Management & External
  - tools/        -> Agent can use these Tools
  - context/      -> Context Messages Management
  - ai_base/      -> LLM/Agent Enginering Framework

- Agent Workers
  - ai_team/      -> A team work mode
  - workspace/    -> Worker Entry
```

## Split MEMO Documents

The detailed design notes, conventions, and known pitfalls for each logical component have been split into dedicated files:

- [MEMO.CommonUtils.md](./MEMO.CommonUtils.md) — Common Utils (`logger/`, `utils/`, `human/`)
- [MEMO.AgentCore.md](./MEMO.AgentCore.md) — Agent Core (`prompt_hub/`, `skill_hub/`, `tools/`, `context/`, `ai_base/`)
- [MEMO.AgentWorkers.md](./MEMO.AgentWorkers.md) — Agent Workers (`ai_team/`, `workspace/`)

## Architecture Notes

- The **Common Utils** layer provides cross-cutting infrastructure such as logging, thread-local utilities, instruction hooks, and environment/folder resolution.
- The **Agent Core** layer implements the LLM/agent engineering framework, including message constants, context runtime, prompt construction, skill hub, and tool execution.
- The **Agent Workers** layer exposes the user-facing worker entry points, including the workspace shell, agent chat loop, team mode, and session input/output conventions.

For implementation details, environment variables, and coding conventions, refer to the split MEMO files above.

## MEMO: System Prompt Composition

[MEMO.AgentCore.md](./MEMO.AgentCore.md#system-prompt-composition) — Agent Core maintains main/default, environment, and tool system-prompt categories, then merges them in that order into one system message before an LLM request; script providers extend existing categories rather than creating a fourth one.

## MEMO: `features/90ai-added.md` Is Only for Important Features

The full rule lives in [docs/Documentation_Conventions.md](./docs/Documentation_Conventions.md) — section "`features/90ai-added.md` Is Only for Important Features".

Summary: only important features are recorded there; minor changes go to source plus unit tests, `docs/Environment_Variables.md`, and the relevant `readme.md` / `MEMO.*.md` section instead.

## MEMO: Tool Parameter Types Must Assume String-Typed LLM Output

**Date:** 2026-08-27

The full rule lives in [tools/readme.md](./tools/readme.md) — section "Tool Parameter Types Must Assume String-Typed LLM Output".

Summary: LLM response content is non-deterministic, so tool parameters are designed **string-first**; declared `int`/`float` parameters must be converted at runtime and declared `list`/`dict` parameters must attempt `json.loads`, because an argument may arrive as a string. Conversion failures return a machine-readable parameter-error status instead of being disguised as a business status.

## MEMO: BDD Tests for LLM-Related Capabilities Must Drive `llm_mock_server`

**Date:** 2026-08-27

The full rule lives in [tests/bdd.md](./tests/bdd.md) — section "BDD Tests for LLM-Related Capabilities Must Drive `llm_mock_server`".

Summary: any BDD scenario that involves a real LLM interaction must drive `tests/mock/llm_mock_server.py` over the real HTTP/SSE protocol instead of stubbing internal functions, so the client, transport, and parsing layers stay inside the assertion boundary; assert server-side request counts and request bodies, never contact a real external endpoint, and close the scenario's own server and thread in teardown.

## MEMO: Tool-Call Pairing Invariant

**Date:** 2026-08-28

The full rule lives in [MEMO.AgentCore.md](./MEMO.AgentCore.md) — section "MEMO: Tool-Call Pairing Invariant".

Summary: every `role="tool"` message must have a preceding assistant message whose `tool_calls` declares its `tool_call_id`; the invariant is enforced at the request boundary by the default `TOPSAILAI_HOOK_BEFORE_LLM_CHAT` hooks and must not be violated by producers, which must reuse the shared helpers in `utils/message_tool.py` instead of writing their own pairing logic.

## MEMO: `MEMO.md` Is Index Only

The full rule lives in [docs/Documentation_Conventions.md](./docs/Documentation_Conventions.md) — section "`MEMO.md` Is Index Only".

Summary: `MEMO.md` is injected into the agent context, so each entry is only a heading, a relative link to the owning document, and one summary sentence; write the detail in the owning document first, then link here.

## MEMO: Plugin, Hook, and Event Responsibilities

The full rule lives in [features/feature-plugin-mechanisms.md](./features/feature-plugin-mechanisms.md) — section "Plugin, Hook, and Event Responsibilities".

Summary: Plugin extends what a component can do, Hook defines when and where additional behavior runs in an existing flow, and Event communicates what happened so decoupled components can observe or react; these are complementary dimensions that can be composed.

## Unified Hook Point implementation and remaining acceptance

[MEMO.AgentCore.md](MEMO.AgentCore.md#unified-hook-point-architecture) — Input and eight Summary checkpoints now use direct named entries without workspace owners; prepared/trust and application-access libraries remain legacy APIs with separate acceptance gates.


## MEMO: Unit Runner Scope and BDD Collection Boundaries

The full rule lives in [tests/bdd.md](./tests/bdd.md#unit-runner-scope-and-bdd-collection-boundaries).

Summary: `tests/run_tests.py` covers only `tests/unit`, so verify BDD separately and exclude unrelated collection blockers only with non-mutating flags while reporting the scoped result separately.

## MEMO: Attribute Suspected Regressions at Pristine HEAD

The full rule lives in [LEARN.md](./LEARN.md#an-autouse-timeout-fixture-equal-to-a-tests-sleep-turns-the-test-into-a-coin-flip).

Summary: before calling a failure a regression, compare identical runs at pristine HEAD with explicit `PYTHONPATH` and verified imported-module paths, separating pre-existing failures and flaky outcomes from change-caused regressions.

## MEMO: Native Tool Call SSE Mock Fixtures

The capability is documented in [tests/mock/README.md](./tests/mock/README.md#native-tool-call-sse-fixtures).

Summary: the LLM mock server supports opt-in native `tool_calls` SSE deltas while absent or empty native configuration preserves legacy content-only streaming with terminal `finish_reason="stop"`.

## MEMO: SQL Manager Methods Must Stay Pure

[MEMO.AgentCore.md](MEMO.AgentCore.md#memo-sql-manager-methods-must-stay-pure) — SQL managers contain only database-related logic; running-state detection and cleanup policy belong to context/session management, consumed by CLIs without duplication.

## MEMO: Per-Model Statistics Document

The field reference for `{TOPSAILAI_HOME}/workspace/stats/*.model.stats.json` lives in [docs/Model_Stats_Document.md](./docs/Model_Stats_Document.md).

Summary: one cumulative document per model name records turn, tool, request, token and first-byte totals merged under an advisory lock, and the document explains every field, its source tracker, the derived values and the retention rules.

## MEMO: Retention-Excluded Session Categories

[MEMO.AgentCore.md](MEMO.AgentCore.md#memo-retention-excluded-session-categories) — `agent_driver` sessions are filtered out before the retention threshold is computed and before eviction candidates are selected, so they neither consume the budget nor get evicted.


## MEMO: Agent Runtime Data

[MEMO.AgentCore.md](./MEMO.AgentCore.md#memo-agent-runtime-data) — each Agent owns bounded, lease-protected operational Runtime Data outside conversation context; LLM retry state is the first producer and `/runtime*` Instructions provide read-only public inspection.
