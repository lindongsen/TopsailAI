---
maintainer: AI
author: DawsonLin
references:
  - context/llm_request_stat.py
  - context/llm_state_visualizer.py
  - ai_base/llm_control/request_tracking.py
  - ai_base/llm_control/llm_call_mixin.py
  - ai_base/llm_control/first_byte_timeout.py
  - workspace/control_handlers/llm_request_stats.py
  - workspace/session_stats_projection.py
---

# Feature: LLM Request Statistics

## Overview

`LLMRequestStat` in `context/llm_request_stat.py` is the agent-owned tracker for LLM provider request volume, outcomes, content errors, and durations. `AgentBase` creates one instance and passes it to `LLMModel`, so every provider attempt made by that agent's model updates the same tracker; `AgentRuntime.llm_request_stat` exposes it.

Four consumers read the snapshot:

- `LLMStateVisualizer` prints it immediately before each `Thinking...` line through `print_request_stat()`.
- The read-only `get_llm_request_stats` control action returns only this snapshot for compatibility.
- The read-only `get_agent_stats` action returns it once beside the same process's token, tool, and settled-turn snapshots.
- The session statistics projection copies the scalar counters into `{session_id}.{pid}.session.stats.jsonl`.

`get_agent_stats` is the Workspace collection boundary. One request to each exact process returns four sibling blocks: `token_stat`, `tool_stat`, `llm_request_stat`, and `turn_stat`. Workspace publishes those blocks once as top-level row fields and never publishes an `agent_stats` container, so `llm_request_stat` has one canonical location. The old LLM-only action remains available, but Workspace does not call both actions for the same row.

The live blocks and `last_stats` have different time semantics. Live blocks describe the current process when queried. `last_stats` is durable evidence from the most recently settled User2Agent attempt; a long-running Member task can therefore have current live statistics while `last_stats` is still null. `turn_stat` counts settled attempts only, so an in-progress first Member task reports `total_count: 0` until it settles.

## Snapshot Fields

| Field | Meaning |
|---|---|
| `total_requests` | Provider attempts started since the tracker was created |
| `requests_per_minute` | Attempts inside the trailing 60-second window |
| `requests_per_minute_max` | Highest `requests_per_minute` value observed |
| `request_successes` | Attempts that returned a validated response |
| `request_failures` | Attempts that raised before a validated response |
| `request_failures_5m` | Failed attempts in the trailing 300 seconds |
| `content_mistakes` | Failed attempts caused by unusable LLM content; one maximum per attempt |
| `content_mistakes_5m` | Content mistakes in the trailing 300 seconds |
| `response_content_errors` | Tool-execution errors attributed to a model response; separate from content mistakes |
| `request_duration_count` | Finished timing tickets |
| `request_duration_min_sec` | Smallest finished duration |
| `request_duration_avg_sec` | Mean of all finished durations |
| `request_duration_max_sec` | Largest finished duration |
| `request_duration_p95_sec` | Interpolated P95 of the retained duration samples |

## Recent failure windows

The request tracker owns `request_failures_5m` and both content-mistake fields. `ToolStat` separately owns `tool_call_failures_5m`; these values are combined only for workspace display. Content mistakes cover `JsonError`, `LLMNullResponseError`, `LLMServiceSpecialResponseError`, and `LLMSevereRepetitionError`. Local programming failures, transport failures, rate limits, timeouts, and provider 5xx failures do not count as content mistakes.

Both trackers reuse a small lock-external trailing-window helper. Timestamps come from `time.monotonic()`, and reads and writes discard events whose timestamp is at or before `now - 300.0`. The values reset on process restart and on tracker clear/reset. The session-statistics projection omits `request_failures_5m`, `content_mistakes`, `content_mistakes_5m`, and `tool_call_failures_5m`, so neither the live windows nor cumulative content mistakes are persisted to session history.

## Duration Measurement

### What one sample covers

Each provider attempt receives a `RequestTimingTicket` from `start_request()`. The ticket accumulates only provider I/O time:

- `pause()` runs immediately after a provider I/O operation returns.
- `resume()` runs immediately before the next provider I/O operation.
- `finish()` records the accumulated seconds once; later calls return `None`.

For a non-streaming call the ticket starts when the provider create call begins and finishes when the response object is published, before content extraction and response checks. For a streaming call the ticket pauses after stream creation, then resumes before each `next()` on the provider iterator and pauses after it, so chunk processing (content extraction, senders, hooks) is excluded; it finishes when the iterator is exhausted or raises.

### What is not in a sample

- Retry backoff sleeps and the retry loop's own bookkeeping: every attempt has its own ticket, and the sleep between attempts happens outside any ticket.
- Human interaction time, such as retry prompts and pause prompts.
- Local post-processing after the provider response: token accounting, response formatting, content checks, and tool execution.
- Requests that never finish: a ticket that is never finished contributes no sample, so a request still blocked does not appear in the duration metrics until it ends.

### Failures are included

`record_llm_request_outcome` finishes the ticket on the exception path, so a failed attempt contributes a duration sample as well as a failure count. Success and failure durations are not separated.

## P95 Definition

`request_duration_p95_sec` is computed from `_request_duration_samples`, a `deque(maxlen=10000)` of finished durations:

1. Sort the retained samples ascending.
2. Compute `rank = (n - 1) * 0.95`.
3. Interpolate linearly between `samples[floor(rank)]` and `samples[ceil(rank)]`.
4. Round to three decimals.

For samples `1, 2, 3, 4, 5` the result is `4.8`; for `1, 2, 3, 4` it is `3.85`. This is the interpolated percentile form, not the nearest-rank form (`ceil(n * 0.95)`-th sample), so small sample counts differ from that form.

## Interpretation Caveats

- The P95 describes single provider attempts, not end-to-end user latency. A logical request that retried five times contributes five samples, and the backoff between them is not counted, so the user-visible wait can be much larger than any sample.
- The sample window is bounded by count, not by time: the most recent 10000 finished attempts. In a low-traffic session, samples from long ago stay in the window.
- The window differs from the cumulative aggregates in the same snapshot. `request_duration_count`, `min`, `avg`, and `max` are cumulative since the tracker was created, while P95 covers only the retained 10000 samples. After more than 10000 samples, `avg` and P95 can describe different populations; a high cumulative average with a low P95 is expected when early attempts were slow and recent ones are fast.
- `request_duration_count` counts finished tickets only, while `total_requests` counts every started attempt, so the two differ while requests are in flight.
- The session statistics projection deliberately omits `request_duration_p95_sec`, `requests_per_minute`, and the recent failure fields (see `OMITTED` in `workspace/session_stats_projection.py`). It also temporarily omits cumulative `content_mistakes`; these live operational values are not session-history fields.
- `print_request_stat()` prints every snapshot but writes a log record at most once per minute.

## Related

- `docs/Model_Stats_Document.md` — per-model cumulative document, which stores sums only and derives averages.
- `tests/bdd/features/llm_request_stat.feature` — user-visible request statistics scenarios.
