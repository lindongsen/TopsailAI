---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
---

# Tool-call arguments became unpairable after the event deduplication

## Symptom

Commit `4788d123` removed `args` from `tool_call.end` so the arguments are
recorded once, by `tool_call.start`. That is correct only while the two records
can be paired reliably. Measured on the real events folder, they cannot always
be paired, and the failure is silent.

## Evidence

Measured over 780 real `*.session.events` files, of which 486 contain tool-call
records: 65,255 `tool_call.start` and 65,246 `tool_call.end` records.

1. **Nested tool calls exist.** The maximum number of simultaneously open calls
   is 6, with histogram `{1: 59666, 2: 426, 3: 76, 4: 87, 5: 855, 6: 4145}`.
   A real probe that calls `exec_tool_func` from inside a tool body emits
   `start outer, start inner, end inner, end outer`, so an `end` record is not
   preceded by its own `start`. The README sentence "read the `start` record
   that immediately precedes the `end` record" was therefore wrong.
2. **Adjacency is not the correct pairing rule.** LIFO stack pairing resolves
   all 65,246 ends with 0 tool-name mismatches, which proves the stack is the
   correct positional rule and that adjacency is not.
3. **Concurrent agents share one collector.** `tools/agent_tool_utils/multitasks.py`
   starts up to 10 agent threads in one process, and the collector is a
   process-wide singleton, so their tool calls interleave.
4. **Ambiguity is real and measurable.** In the 4 files that contain a leaked
   `start`, 4,478 `tool_call.end` records have two or more open same-name
   `start` records whose arguments differ, which is 6.863% of all ends. In those
   cases position alone cannot identify which arguments belong to the result.
5. **Buffer overflow can drop the `start` and keep the `end`.** `EventBuffer`
   is a `deque(maxlen=...)` with drop-oldest. A probe matrix over buffer sizes
   4, 5 and 8 with 10 and 20 interleaved noise events produced
   `start=False end=True args=False` in every case: the `start` carrying the
   arguments was evicted while the `end` survived. Before `4788d123` the `end`
   record still carried the arguments in that case.

## Impact

An operator reading the events file cannot tell a correctly paired call from a
mis-paired one, and a dropped `start` loses the arguments with no marker. This
is silent audit-data corruption rather than a visible gap.

## Root cause

The deduplication assumed that record adjacency is a reliable correlation key.
It is not: tool calls nest, unrelated events interleave, concurrent agents share
one collector, and the buffer can drop either record independently.

## Fix

Give both records an explicit correlation identifier, following the existing
project convention of a payload-level pairing field (`operation_id` for LLM
requests, `instance_id` for approvals). A reader then pairs by identity instead
of by position, and an `end` whose `start` was dropped is detectable rather than
silently mis-paired. Correct the README pairing sentence at the same time.

## Regression scope

`events/decorators.py`, `events/README.md`, the tool-call unit tests and the
events-file BDD feature. The `llm.response.raw` change from the same commit is
unaffected: a streaming response object has exactly three fields, all reproduced
by sibling payload fields.
