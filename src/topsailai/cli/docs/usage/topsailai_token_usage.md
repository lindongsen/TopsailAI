---
maintainer: AI
workspace: /TopsailAI/src/topsailai/cli
ProjectFolder: /TopsailAI/src/topsailai/cli
ProjectRootFolder: /TopsailAI/src/topsailai
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
---

# topsailai_token_usage

Report total token usage grouped by LLM model, with an optional start time.

## Purpose

Answers "how many tokens has each model consumed" in two ways, because the two
on-disk stores answer different questions:

- **Cumulative mode** (default): the per-model documents under
  `{TOPSAILAI_HOME}/workspace/stats/*.model.stats.json`. These hold monotonic
  all-time totals per model and are the authoritative source for a total.
- **Windowed mode** (`--since` or `--until`): the per-attempt records under
  `{TOPSAILAI_HOME}/workspace/task/*.session.stats.jsonl`. These are the only
  records that carry a timestamp, so they are the only source that can answer
  "how much was consumed since a start time".

The windowed mode converts each chain's cumulative `total_*` counters into
per-attempt deltas. The `current_*` counters are deliberately not used: they
reset when the context is compacted, so they are not monotonic and would
produce negative deltas.

## Invocation

```bash
topsailai token-usage
topsailai token-usage --since 2026-12-30
topsailai token-usage --since 2026-12-30T09:00:00 --until 2026-12-30T18:00:00
topsailai token-usage --json
```

The same report is available through the standalone entry point, which is
dispatched by the `../bin/topsailai_token_usage` symlink:

```bash
./topsailai_token_usage.py --since 2026-12-30
topsailai_token_usage --since 2026-12-30
```

## Options

| Option | Description |
|--------|-------------|
| `--since <time>` | Start time. An ISO-8601 timestamp (`2026-12-30T09:00:00`, optionally with an offset) or a bare calendar date (`2026-12-30`, read as local midnight). A naive timestamp is read as host-local time, matching the timestamps the writers emit. Supplying it switches the report to the windowed aggregation. |
| `--until <time>` | End time, same formats. Defaults to now. Supplying it without `--since` also switches the report to the windowed aggregation. |
| `--home <path>` | Override the `TOPSAILAI_HOME` directory. Defaults to `TOPSAILAI_HOME`, then `~/.topsailai`. |
| `--json` | Emit one structured JSON document instead of a table. |

## Output

### Cumulative mode

One row per model, sorted by prompt plus completion tokens, descending:

```text
Token usage by model (cumulative, {TOPSAILAI_HOME})

  MODEL                                      PROMPT     COMPLETION           CACHED            TOTAL
  --------------------------------------------------------------------------------------------------
  DeepSeek-V4-Flash-Preview          45,516,149,998    283,723,318   43,867,798,208   45,799,873,316
  ...

  14 model(s). Totals are cumulative across all sessions.
```

`TOTAL` is prompt plus completion. `CACHED` is the cached subset of the prompt
tokens and is reported for information; it is not added to `TOTAL`.

### Windowed mode

One row per model over the selected window, with the same columns:

```text
Token usage by model (window 2026-12-29T00:00:00+08:00 .. - (approximate: earlier records were rotated away), {TOPSAILAI_HOME})

  MODEL                                      PROMPT     COMPLETION           CACHED            TOTAL
  --------------------------------------------------------------------------------------------------
  deepseek0 *                         6,857,908,079     41,504,866    6,676,192,000    6,899,412,945
  ...

  * partial: the chain's earlier records were rotated away, so its
    first in-window delta covers an unknown amount of earlier work.
  5 model(s), 690 record(s) in window.
```

A model marked `*` is **partial**: the earliest retained record of one of its
chains is not `attempt_seq == 1`, so the work before that record is not in the
report. When any model is partial, the header says `approximate` so the number
is never read as a complete total.

### JSON

`--json` prints exactly one JSON object.

Cumulative mode:

```json
{"mode":"cumulative","home":"{TOPSAILAI_HOME}","models":[{"model":"DeepSeek-V4-Flash-Preview","prompt_tokens":45516149998,"completion_tokens":283723318,"cached_tokens":43867798208,"first_seen":"2026-11-03T10:47:23.584839+08:00","last_updated":"2026-12-25T19:08:07.583786+08:00"}],"total":14}
```

Windowed mode:

```json
{"mode":"window","home":"{TOPSAILAI_HOME}","since":"2026-12-29T00:00:00+08:00","until":null,"models":{"deepseek0":{"prompt":6857908079,"completion":41504866,"cached":6676192000}},"partial_models":["Qwen4-35B-A3B","deepseek0","gpt-5.6-luna","gpt-5.6-sol"],"record_count":690,"chain_count":2888}
```

`models` in windowed mode maps a model name to its `prompt`, `completion` and
`cached` deltas. `partial_models` lists the models whose chains lost their
earliest records. `record_count` counts the records inside the window and
`chain_count` counts every chain found in the retained files.

## Accuracy limits

The windowed totals are derived from the retained per-attempt records, so they
are bounded by what those records still hold:

- The per-attempt files are size-bounded and rotated, so records older than the
  retention are gone. A window that starts before the oldest retained record
  therefore reports only the work after that point, and the header marks the
  result `approximate`.
- A chain whose first retained record is not `attempt_seq == 1` has an unknown
  baseline and is listed in `partial_models`.
- Records that cannot be decoded are skipped rather than aborting the report,
  so a damaged line lowers the total instead of failing the command.

Use the cumulative mode when an exact all-time total is required.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success, including an empty report. |
| 2 | Usage error: an unparseable `--since`/`--until` value, or `--since` after `--until`. |
| 4 | Operation failure while reading the statistics stores. |

## Environment Variables

None. The command reads only the `TOPSAILAI_HOME` resolution performed by
`cli_topsailai/paths.py` and the `--home` override.

## Related documents

- `../../../workspace/model_stats_writer.py` — the cumulative per-model store.
- `../../../workspace/session_stats_writer.py` and
  `../../../workspace/session_stats_projection.py` — the per-attempt store.
- [topsailai_count_tokens](topsailai_count_tokens.md) — counts tokens in text
  or files, not usage across sessions.