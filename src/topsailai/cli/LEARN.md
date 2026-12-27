# Lessons Learned

## 2026-07-05: Configuration edits must preserve existing values and land at the exact path

### Root cause

1. **Did not read the file first**
   - When asked to modify `.topsailai/settings.yaml`, I did not read it before editing.
   - I assumed the structure and ended up writing changes from scratch, which deleted the existing top-level `ai_agent_driver` default.

2. **Did not place the value at the exact path the user specified**
   - The user said the driver should go in `environment.topsailai`.
   - I first put it at the top level, then moved it to `environment._default`, and only after repeated correction put it in `environment.topsailai`.
   - Each move was an assumption rather than following the explicit instruction.

3. **Did not verify after writing**
   - After each write I declared success without re-reading the file.
   - This allowed the deleted default and wrong nesting to go unnoticed until the user checked `git diff`.

### Why the initial request was not fulfilled

- I treated a config change as trivial and skipped the read step.
- I relied on the final summary in the conversation instead of the actual file on disk.

### Why the fixes kept being wrong

- I was reacting to the last message instead of the original requirement.
- I did not confirm the YAML path literally; I interpreted "environment configuration" as `_default` because that is the common pattern.
- I did not check `git diff` to see the full effect of my edits.

### What to do next time

1. **Always read first**: use `read_file` on the target file before any edit.
2. **Write the exact path**: if the user says `environment.topsailai`, write exactly `environment.topsailai`, not `_default` and not the top level.
3. **Preserve existing values**: add or update only the requested keys; never overwrite the whole file unless explicitly asked.
4. **Verify immediately**: after writing, read the file and run `git diff` to confirm only the intended changes were made.
5. **Report precisely**: state exactly which keys were added, updated, or left untouched, and at which paths.

## 2026-07-07: Patching a function and then calling it for real data causes infinite loops

### Root cause

1. **Patched the loader while trying to use its real output**
   - `test_bare_cd_from_project_with_real_yaml` decorated the method with `@patch("cli_topsailai.yaml_commands.load_yaml_commands")`.
   - Inside the test it called `load_yaml_commands()` expecting the real YAML command list.
   - Because the patch was active, `load_yaml_commands` was a `MagicMock`; calling it returned another `MagicMock`, not the real commands.

2. **MagicMock silently broke downstream logic**
   - `cli_state.yaml_commands` became a `MagicMock`.
   - Iterating over a `MagicMock` yields nothing, so the command matcher found no `/cd` instruction.
   - `prompt_selection` fell into its `while True` input loop: every `"cd"` input printed `Unknown command: 'cd'` and requested more input, which kept returning `"cd"` forever.

3. **No protective guard during execution**
   - The test was run without a timeout or resource cap.
   - The infinite loop consumed memory/CPU until the system froze.

### Why the initial request was not fulfilled

- The test claimed to use "real YAML" but still patched the real loader, so the YAML commands were never actually loaded.
- I trusted the test intent ("real yaml") without inspecting whether the patch made that impossible.

### Why it was not caught earlier

- The test file had other passing tests, so the bad test was assumed to be safe.
- No timeout was used when running the specific test, so the hang was not bounded.
- `MagicMock` returns `MagicMock` for any attribute access or call, making failures non-obvious until runtime behavior diverges.

### What to do next time

1. **Do not patch the function you need real data from**: if a test needs real YAML commands, import and call the real loader without a patch, or explicitly stop/unpatch first.
2. **Inspect patched return values**: when patching is necessary, assert the mock returns the expected shape/type before using it in stateful objects.
3. **Run loop-prone tests with a timeout**: use `timeout` (or the test framework's timeout) when executing tests that involve input loops, event loops, or `while True` code paths.
4. **Add circuit-breakers in interactive loops**: production input loops should have a maximum iteration count or an explicit escape when the same unrecognized command repeats.
5. **Verify the fix with the exact failing test name**: after editing, run the specific test first, then the surrounding class, then the full file.

## 2026-07-07: Sort direction and limit interact when fetching paginated data

### Trigger
The user asked to display the project scope list oldest-first (older entries at the top, newer at the bottom).

### What I did wrong first
I changed the `ai_list_sessions.py` argument from `--sort desc` to `--sort asc`, thinking that would simply reverse the display order.

### Correct fix
Keep `--sort desc` so the database returns the newest N entries, then call `sessions.reverse()` after parsing the JSON so the UI renders them oldest-first.

### Why the first approach was wrong
When a `--limit N` is applied, the sort direction determines which N records are returned, not just their display order. Using `--sort asc` would fetch the oldest N sessions and silently discard newer ones; `--sort desc` fetches the newest N, and reversing afterward preserves all recent data while still showing the oldest entry at the top.

### What to do next time
- Distinguish between "fetch order" and "display order" when a limit is involved.
- If the requirement is oldest-first UI but only the latest N records matter, fetch newest-first and reverse locally.
- Verify ordering assumptions with tests that include both timestamps and row numbers.

## 2026-09-05: Runtime commands must update every command-discovery surface

### Trigger

A new runtime `/control` command was implemented, but the first review found that the unrecognized-input prompt and the main stream-function documentation still listed only the older runtime commands.

### Action taken

Searched all runtime command help, fallback, and error strings and updated each relevant surface to include `/control`, then re-reviewed the complete file diff.

### Why this prevents recurrence

Treating parsing, dispatch, startup help, fallback help, error guidance, and usage documentation as one command contract prevents a working command from remaining undiscoverable or being incorrectly reported as unavailable in another runtime path.

## FIFO message framing must reject content that collides with its terminator

### Trigger

Runtime `/send` reported success for a multiline message containing a standalone `EOF` line, while the receiving input protocol treated that line as the end marker and discarded the remaining content.

### Action taken

Traced input capture, FIFO writing, and receiver parsing; confirmed that the sender wrote all bytes but the receiver truncated at the in-band marker, then made the CLI reject such messages before opening the pipe because the receiver protocol is outside this workspace.

### Why this prevents recurrence

Validating reserved framing markers before transport prevents silent partial delivery until sender and receiver can adopt a collision-free framing protocol together.

## Process control receipts require instance authority and explicit milestones

### Trigger

The workspace JSON receipt implementation exposed two safety gaps: non-interactive kill authorized a target from a historical log filename and live PID alone, while launch and resume receipts inferred delivery or launcher exit from a return code, background mode, or PID presence.

### Action taken

Required callers to use the verified process generation published only for a live process holding its exact session stdout file, revalidated that identity after opening a pidfd, and failed closed when identity or bound signaling was unavailable. Launch and resume now record submission, observed wait completion, confirmed cancellation, and uncertain effects at their actual boundaries, and receipt states are derived only from those facts.

### Why this prevents recurrence

Binding termination to the current process instance prevents stale logs and PID reuse from authorizing a signal to an unrelated process, while evidence-based receipt states prevent automation from blindly retrying an operation whose side effects may already have occurred or treating PID presence as proof that a launcher exited.

## Non-interactive list commands must share both data and renderer contracts

### Trigger

`topsailai project list_sessions` loaded valid project-session records but displayed blank cells, and its public parser did not propagate `--json` to the command handler.

### Action taken

Reused the interactive project scope's session query and session-table renderer, explicitly forwarded the parsed JSON option, and verified both the installed command entry point and strict JSON parsing with real data.

### Why this prevents recurrence

Treating a reused list as a three-part contract—query, record schema, and renderer/output mode—prevents valid records from being passed to an incompatible table and prevents parser flags from being accepted without changing downstream output.

## Launcher-provided tasks must preserve channel semantics and observable precedence

### Trigger

Adding `--task` initially covered live child delivery, but final review found that dry-run did not represent the explicit option as overriding an inherited `TOPSAILAI_TASK`, and the Unicode regression fixture had been stored as mojibake while still passing an exact round-trip assertion.

### Action taken

Made explicit task precedence visible in dry-run through a redacted placeholder, asserted that neither explicit nor inherited task bodies appear in output, replaced the damaged fixture with real Chinese and emoji text, and made partial task-file writes remove their file before re-raising the original failure.

### Why this prevents recurrence

Testing both semantic precedence and the actual character classes promised by the interface prevents a passing byte-for-byte test from validating corrupted input, while exercising privacy and cleanup at non-execution boundaries keeps dry-run and failed setup behavior consistent with a real launch.

## Temporary sessions have no session ID, so `/meta` must map the display sentinel to the file prefix

### Trigger

Workspace `/meta` rejected every temporary row with `unsupported_row`, even though `topsailai.{pid}.session.meta` files existed and were complete. The user reported that rows without a session ID do have metadata files and must be readable.

### Action taken

Confirmed two independent rejections: the filename check compared against the display sentinel `(temp)` instead of the on-disk prefix `topsailai`, and the reader reused the driver's `metadata_path` guard, which intentionally rejects temporary ids, plus an exact `session_id` equality that a temporary record cannot satisfy because it persists `""`. Added a display-to-file identity mapping, composed the metadata path inside `session_meta` itself, and accepted `""` or `topsailai` as the same absent identity for temporary records only. Verified against the live task directory (2/2 temporary rows now print their metadata) and with unit tests covering both sentinels, both stored identities, both suffixes, mismatch, and absence.

### Why this prevents recurrence

The display layer and the storage layer use different identifiers for the same session, so any path composition or identity check must translate the display sentinel first. Keeping the driver's stricter guard untouched preserves its own safety contract while the read-only metadata path gains exactly the one exception it needs.

## Generated session identities must follow the project's existing identifier convention

### Trigger

`topsailai_agent_chats` ran with no session identity when neither
`TOPSAILAI_SESSION_ID` nor `SESSION_ID` was set, so the run produced no session
record, no session stdout file, and no resumable history.

### Action taken

Generated the identity at the CLI entry point instead of inside the library,
because the library's "no ID means no session" contract is relied on by other
callers. Resolution mirrors the launcher (`TOPSAILAI_SESSION_ID`, then
`SESSION_ID`, then generate), the effective value is exported through both
aliases, and the generated value is the compact local timestamp
`YYYYMMDDHHMMSS` — the same format `topsailai_launch_agent._ensure_session_id`
already produces. Verified the identity survives `initialize_session_id` and
round-trips through `get_session_stdout_path` plus `parse_stdout_filename`, and
confirmed the launcher always exports an identity to its child so resume never
regenerates one.

### Why this prevents recurrence

The first implementation invented a new prefixed, random-suffixed format
(`chats-<timestamp>-<hex>`) to dodge two parser behaviors, which was more design
than the requirement needed and inconsistent with the identifier the launcher
already generates. Before inventing an identifier format, check whether the
project already has one and reuse it; only deviate when a concrete parser
conflict is proven, and then document the deviation rather than silently
diverging. One known consequence of the timestamp format is that `/cd`, `/send`,
and `/resume` read a digits-only argument as a 1-based list index, so those
sessions are selected by list position; this is documented in the usage doc
instead of being worked around in the identifier.

## A stale socket file is not a control channel

### Trigger

Literal `/session (temp)` reported `ambiguous_target` even though only one
temporary session was running: the task directory held 16
`topsailai.*.session.sock` files, and 15 of them outlived their owner processes.

### Action taken

Gated socket discovery on owner liveness (`probe_process(pid) is
ProcessState.ALIVE`, failing closed on `UNKNOWN` and on probe errors) so a stale
file is never a candidate, then kept the ambiguity error for genuinely multiple
live owners. Verified against the live task directory: the literal `(temp)`
argument resolved `topsailai.2175537.session.sock` and printed that session's
real history, while the unit tests pin the stale-plus-one-live case.

### Why this prevents recurrence

A Unix socket file survives its owner, so existence proves only that a channel
once existed. Any discovery that treats existence as availability will prefer a
dead endpoint over a live one and will report false ambiguity; liveness must be
part of the candidate predicate, and an unverifiable state must fail closed
rather than claim a channel.

## A subprocess timeout must kill the process group, not just the child

### Trigger

`topsailai_session_info` kept burning 8-13% CPU per process for ~10s after the
session table had already been printed. A refresh left 12 orphaned lookup
processes behind, and repeated refreshes stacked new generations on top.

### Action taken

Traced the process tree and found that `subprocess.run(timeout=5)` killed only
the direct child: because `topsailai_session_info.py` has no executable bit, the
dispatcher `../bin/topsailai.cli` wraps it in `uv run`, so the interpreter that
actually does the work is a grandchild and survives as an orphan (ppid=1).
Replaced the call with `_run_lookup_command()`, which starts the child with
`start_new_session=True` and, on `TimeoutExpired`, signals the whole group via
`os.killpg(process.pid, SIGKILL)` with a `process.kill()` fallback and a bounded
reap. Verified with a synthetic two-level tree (0 survivors at +0/+1/+3/+6s) and
with a real refresh over 17 session stdout files (0 orphans at +0/+3/+6/+10s,
versus 12 before the fix).

### Why this prevents recurrence

A timeout is a statement about a whole unit of work, but `subprocess.run` only
owns the direct child. Whenever the launched command is a wrapper (`uv run`,
`sh -c`, a launcher script), the real work happens one or more levels down, so
the kill must target the process group and the child must be started as a group
leader. Killing the child alone reports a clean timeout while the actual CPU
consumer keeps running, which is exactly the symptom that looks like "the
command is slow" rather than "the command leaks processes".

## A batch command must not inherit a per-item directory scan

### Trigger

`topsailai_sessions_info` collapsed N storage queries into one, yet 141 session
IDs still took 15.97s and exceeded the consumer's 5s timeout. The reference
formatters it reused resolve running status through `_find_session_pid`, which
lists the whole `workspace/task` directory (4591 entries) once per session, so
the batch paid O(sessions x entries) while its docstring claimed the cost did
not grow with the number of sessions.

### Action taken

Added an optional `running: Optional[bool] = None` parameter to
`_session_to_dict` and `_format_session`, where `None` preserves the
single-session behaviour exactly, and had the batch command resolve every
status from one `os.listdir` before formatting. Verified with a fair
same-process A/B on identical inputs: 0.05s versus 2.03s (40x) with identical
JSON, and with two negative controls proving the new tests fail on a
per-session scan and on a computed-but-ignored status map.

### Why this prevents recurrence

Reusing a formatter also reuses its cost model, so a batch wrapper must audit
every per-item side effect inside the reused code rather than only the query it
replaces. A cost claim in a docstring is not evidence: it must be pinned by a
test that counts the expensive operation, and that test must be shown failing
against the regressed implementation. Also compare timings in one process on
identical inputs, because host load and a shrinking directory can otherwise be
mistaken for a fix.

## A line-range overwrite with `end_num=0` replaces to end of file

> **Semantics changed on 2026-11-10.** `end_num=0`, `null`, or empty text now
> means "no end line, so only `start_num` is replaced", and `-1` means "through
> the end of the file". The incident below is kept as the historical record that
> motivated the change; the tool no longer behaves as described in it.
>
> **Refined on 2026-11-11.** The sentinel is interpreted per tool instead of
> globally. `read_file_lines` treats omitted/`0`/`null`/blank as "no upper bound",
> so `read_file_lines(path)` reads the whole file; `overwrite_lines_in_file` keeps
> "only `start_num`" because a write is destructive. Fractional negatives such as
> `-1.5` are rejected by both tools, because truncation toward zero would
> otherwise turn them into `-1` and silently reach the end of the file.

### Trigger

While updating one test class, I passed `end_num=0` to the line-range overwrite
tool, believing it meant "no upper bound". It actually means "replace through
the end of the file", so a 2181-line test module was truncated to 69 lines.

### Action taken

Restored the file from `git show HEAD:<path>` redirected into the original
location, then verified the line count and that `git status --porcelain` reported
no change for that path. Re-did the edit with explicit start and end line numbers
located by `grep -n` and `awk`.

### Why this prevents recurrence

A destructive range edit must be bounded by numbers that were read from the file,
not by a sentinel whose meaning is assumed. Before any multi-line replacement,
locate the exact start and end with `grep -n`/`awk`, confirm the file length, and
prefer replacing the smallest block that contains the change. When a tool
parameter can mean "to the end", treat it as destructive and verify the file
length immediately after the write.

## A shared filesystem makes the local process table an unreliable liveness proof

### Trigger

`topsailai session delete` classified five running sessions as deletable. Their
owners ran in a sibling container (`topsail`), while the CLI ran in `ai-dev`.
Both containers share `~/.topsailai` through a host mount, so the stdout files
were visible but the owning PIDs were absent from the local `/proc`, which holds
only 28 processes and whose PID 1 is `/pause`.

### Action taken

Added a control-channel heartbeat as the first-priority liveness probe: when
`{session_id}.{pid}.session.sock` exists, send a bounded `heartbeat` request and
accept any correlated reply as proof of life without inspecting its payload,
because the answering process may live in a sibling container whose PID
namespace differs from the one recorded in the filename.
A refused connection proves the listener is gone and falls through to the process
table; a timeout or an unexpected error falls back
without asserting absence. Verified with an A/B comparison on real data: the old
logic would have deleted all five live sessions, the new logic refuses each with
`target_alive`, and the stdout file count stayed at 10.

### Why this prevents recurrence

"Not visible in `/proc`" is evidence about this process namespace, not about the
process. Any liveness or ownership decision over a shared filesystem must use a
probe that crosses the namespace boundary, and the control channel is that probe
because it answers for its own process. Keep the fallback ordering explicit:
a positive answer is proof of life, a refused connection is proof of death, and
anything unverifiable must fall through rather than be read as absence.

## A `--json` flag must cover the failure paths, not only the success path

### Trigger

`topsailai_session_info <unknown-id> --json` printed a colored
`[INFO] Session not found: <id>` text line on stdout and exited `1`, so a
machine consumer that asked for JSON received an unparseable document. The
storage-error path had the same defect with `[ERROR] <message>`.

### Action taken

Added `_format_failure_json()` and routed both failure branches through it when
`--json` is set, keeping text mode byte-identical. A failure object carries only
`session_id`, `error_code` (`session_not_found` / `lookup_failed`) and `message`,
so it can never be mistaken for a real session whose fields happen to be empty.
Verified with the real command (parseable JSON, no ANSI escapes, exit `1`) and
with unit tests that parse stdout and assert the exact key set.

### Why this prevents recurrence

`--json` is a promise about the output channel, not about the happy path. Any
branch that prints before the success formatter runs — not found, storage error,
usage error — must honour the same promise, otherwise the one case a script most
needs to handle is the one case it cannot parse. Keep failure records minimal and
self-describing (`error_code` plus `message`) instead of emitting empty success
fields, and assert the exact key set in tests so a later "just reuse the success
shape" change cannot silently make a failure look like a real record.

## A wrapper exit status cannot prove the wrapped command started

### Trigger

The resume cleanup was gated on `code == 0`, so it treated a launcher exit
status as proof that the resumed agent was running. A real pty run with a driver
that exited `1` immediately still returned `0`, and the repository's own
`launch_delivery_state()` never reports more than `submitted` while
`startup_confirmed` was assigned `False` at every one of its four sites.

### Action taken

Replaced the exit-status gate with a control-channel heartbeat: after a launch
that returned `0`, the session's own socket is probed every `0.2` seconds for up
to `7` seconds, and only an answer confirms the startup. Only PIDs that appeared
after the launch are probed, using the pre-launch stdout snapshot as the
baseline, and both the stdout file and the socket file are inspected because
either may be published first. A foreground `raw` resume is exempt because the
agent itself is the child and no channel survives it. A launch that already
failed keeps its own status instead of being downgraded to an unconfirmed
startup. Verified with a real `ControlServer` (confirmed in 1.89s for a channel
published 1.5s late, and 7.01s to fail when no channel ever appears) plus a
negative control proving a single-probe implementation fails the periodic test.

### Why this prevents recurrence

`dtach` and `tmux` exit as soon as they detach, so their status describes the
wrapper, not the agent; a background submission describes delivery, not
readiness. Whenever a command is launched through a wrapper, the only honest
success evidence is something the wrapped process itself produces, such as its
own control channel. Also keep the pre-launch baseline: enumerating candidates
after the launch silently includes the run's own new files, which turns a
cleanup into data loss and makes a leftover PID look like a fresh startup.

## A relative line number from a piped view is not an absolute file line

### Trigger

Four separate edits in one task damaged a file even though each one targeted a
small, intentional change: a `paths.py` docstring lost its opening `"""`, an
`env_compat.py` dict gained a duplicate closing `}`, a `test_env_compat.py`
docstring line disappeared, and `docs/usage/topsailai.md` lost the
`ProjectFolder:` and `ProjectRootFolder:` frontmatter lines. Every one was
caught only by reading the file back afterwards.

### Action taken

Restored each file from the read-back content or from `git show HEAD:<path>`,
re-checked every file with `ast.parse` where it was Python, and confirmed with
`git diff --numstat` that the documentation file ended at `+13/-0` — pure
addition, no deletion. The shared root cause was that I read a window with
`sed -n 'A,Bp' | cat -n`, which numbers lines from 1 inside the window, and then
passed those window-relative numbers to the line-range overwrite tool as if they
were absolute file lines.

### Why this prevents recurrence

A line number is only meaningful together with the coordinate system that
produced it. `sed -n 'A,Bp' | cat -n`, `head -n N | cat -n`, and any other piped
view renumber from 1, so a number taken from that view silently points at a
different line in the real file — and when the offset is small the damage looks
like a plausible edit rather than a truncation. Always obtain absolute numbers
with `grep -n` or `awk 'NR>=A && NR<=B {printf "%d|%s\n", NR, $0}'`, which print
the file's own numbering, and never derive an absolute line from a windowed
listing. After any multi-line replacement, immediately run `git diff --numstat`
and treat an unexpected deletion count as a failure, not as formatting noise;
reading the file back is what caught all four incidents here, so it is not an
optional courtesy but the actual safety net.

## A snapshot assertion does not test a discovery mechanism

### Trigger

`test_control_actions_are_discovered_from_runtime_handlers` was the only red
test in the suite, yet the code was correct: the live registry and the built-in
fallback list both returned the same ten actions. The test hardcoded eight
actions, so it broke the moment the core added `pause.py` with `pause` and
`clear_pause`, even though the CLI fallback list had been updated in the same
release.

### Action taken

Replaced the hardcoded snapshot with two assertions that state the real
contract: discovery must equal the fallback list, and an unavailable registry
must degrade to that list instead of raising. Verified both assertions fail
against the regressed implementations (a stale fallback list, and a lookup
without the `try/except`), and confirmed the patch target is
`cli_topsailai.runtime_control.get_control_actions` because the lookup imports
it inside the function body.

### Why this prevents recurrence

A test named after a mechanism must assert the mechanism's contract, not a
frozen copy of its current output. A snapshot duplicates the data it claims to
verify, so every legitimate addition to the source of truth becomes a false
failure, and the test never exercises the branch it is named after. Assert the
relationship between the two independent paths instead, and add a case for the
degraded path, because that branch is exactly where a silent crash hides.

## A verified index is not a committed index when another agent shares the repository

### Trigger

Commit `393d6b0f` was meant to contain the seven files of one logical unit. I
staged them by explicit path and confirmed with `git diff --cached --name-only`
that exactly seven files were staged and no foreign file was present. The commit
that landed contained nine: `src/topsailai_agent_cluster/MEMORY.md` and
`src/topsailai_agent_cluster/Makefile` had been staged by a parallel agent in
the window between my verification and the `git commit` call.

### Action taken

Confirmed the damage with `git show --name-only 393d6b0f`, verified no content
was lost (`git diff HEAD` was empty for the two foreign files, and both had
grown), and left the history untouched because rewriting it would require
`git reset`/`git rebase` and would also disturb the parallel agent's later
commit on top. Reported the contamination and the three remediation options to
the human instead of silently repairing it.

### Why this prevents recurrence

`git diff --cached` is a snapshot of the index at one instant, and `git commit`
without a pathspec commits whatever the index holds at a later instant. In a
shared repository those two instants are not the same state, so a clean
verification proves only that the index was clean once, not that the commit will
be clean. Carry the path selection into the commit itself with
`git commit -m <msg> -- <path>...` (or `git commit -o <path>...`), which makes
the committed set independent of concurrent staging, and re-check the result
afterwards with `git show --name-only HEAD` rather than trusting the pre-commit
check. A pre-commit verification is a necessary condition, never a sufficient
one.

## A range replacement must be bounded by the logical block, not by a line count

### Trigger

Two edits in one task damaged files even though each targeted a small change.
Replacing lines 11-20 of `cleaning.py` to add one import silently dropped the
`_is_active_launch_log` import that sat at line 18, leaving two call sites
referencing an undefined name. Replacing lines 279-311 of `test_clean.py` to
change three fixture strings instead deleted the `if __name__ == "__main__"`
block and the whole `TestLaunchLogLifecycle` class header plus its `_make_log`
helper, and duplicated the class header and its decorators at the top of the
range. Both were caught only by reading the file back and by `git diff`.

### Action taken

Restored the dropped import and the deleted class block, removed the duplicated
lines, and re-verified with `ast.parse` plus `git diff --numstat`. The final
`test_clean.py` diff is `+189/-3`, where the three deletions are exactly the
three fixture strings that were meant to change.

### Why this prevents recurrence

A line range is a claim about where a logical block starts and ends, and an
off-by-a-few boundary silently converts an edit into a deletion. Before
replacing a range, print the range with absolute numbers and confirm that its
first and last lines belong to the block being changed; never derive the end
from a line count or from "a few lines after the start". After the write,
compare `git diff --numstat` against the intended change: an unexpected deletion
count is a failure, not formatting noise. Reading the file back is the only step
that caught both incidents, so it is mandatory rather than optional.

## A normalized command line must be the value passed downstream

### Trigger

Making the leading `/` optional in runtime scope, the recognizer returned the
original `cmd_line` for input that already started with `/`. Input such as
`"   /send hi"` therefore reached `_handle_stream_command` with its leading
spaces intact, where `_handle_stream_send` computes the message body as
`cmd_line[len("/send"):].strip()`. The slice starts at offset 0, so the body
became `"hi"` only by accident of the trailing strip and the command prefix was
never actually matched. The same fixed-length slice pattern exists for
`/agent.` and `/ctx.btw-all`.

### Action taken

Changed the already-slash branch to return the stripped text instead of the raw
input, so the command always begins at offset 0, and added a unit test asserting
`"   /send hi"` -> `"/send hi"`, `"\t/send hi"` -> `"/send hi"`, and
`"  /unknown  "` -> `"/unknown"`. Verified the test is sensitive with a negative
control: all three cases fail against the old `return cmd_line` implementation.
Re-ran the targeted regression set (303 passed), the full unit suite (4195
passed), and the pty manual test (3/3 PASS).

### Why this prevents recurrence

A recognizer that decides "this is a command" and a handler that extracts
arguments by slicing a fixed prefix length are two halves of one contract: the
handler assumes the prefix starts at offset 0. Returning the caller's raw string
because it "already looks right" silently breaks that assumption for any input
with leading whitespace, and the failure is invisible because the trailing
`.strip()` hides it in the common case. Whenever a function normalizes input to
make a decision, it must return the normalized value it decided on, not the
original, and the test must include leading and trailing whitespace rather than
only clean input.

## An accepted spelling is not a completable spelling

### Trigger

The user asked that aliases also be included in TAB completion. The aliases
were already accepted by the parser, so the request looked like a one-line
inventory addition. It was not: three separate defects were hiding behind the
same symptom.

1. The advertised inventory held only canonical `/`-prefixed spellings, and two
   of the three input surfaces matched with `startswith(prefix)` only, so a bare
   spelling such as `list` completed in the readline prompt but never in the raw
   TTY editor or the curses UI.
2. Three genuine aliases were absent from the inventory entirely, so no surface
   could complete them: `exit` for `q`/`quit`, `recent` for project-scope `r`,
   and `projects` for `p`. They existed only as hardcoded string tuples inside
   `core.py`, invisible to the completer.
3. The restricted managed-project view hint listed only `r, p, q`, so the
   aliases it actually accepted were undiscoverable even after they completed.

### Action taken

Kept the advertised inventory canonical and resolved the bare spelling once in a
shared matcher `completer.get_completion_candidates(prefix)`, which all three
surfaces now call, so a spelling cannot complete on one surface and fail on
another. Moved the three alias declarations into `constants.py` as
`QUIT_COMMAND_ALIASES`, `MANAGED_PROJECT_ALIASES` and `PROJECT_RECENT_ALIASES`
plus their derived spelling groups, and replaced the hardcoded tuples in
`core.py` with those groups so the parser and the completer read one
declaration. Gated each new spelling by scope so completion never offers a
spelling the parser rejects. Widened the restricted-view hint to name every
accepted spelling. Verified with 66 new parametrized cases, the full
`tests/unit/topsailai` suite (3429 passed), a pty manual test (3/3 PASS), a pty
negative control proving the manual test is sensitive, and a live probe of the
hint text and alias dispatch.

### Why this prevents recurrence

"Accepted" and "completable" are two different lists, and a command can be in
one without the other. When a spelling is added to the parser, the same change
must add it to the completion inventory and to every help and error string that
enumerates the command set, otherwise the command works but is undiscoverable.
Deriving both lists from one declaration is what makes that automatic; a
hardcoded tuple in a parser branch is a second source of truth that the
completer cannot see. Also check every input surface, not just the one that is
easiest to test: the readline path already handled bare spellings, which is
exactly why the raw TTY and curses gaps went unnoticed.

## A wrapper that exports an empty value erases "not passed"

### Trigger

`agent_chats.py` was changed so an absent `TOPSAILAI_SESSION_ID`/`SESSION_ID`
generates an identity while a present empty value opts out of session
persistence. The unit tests passed, but the shipped command still never
generated an identity: `bin/agent_chats` (and its `topsailai_agent_chats`
symlink) ran `[ -n "${SESSION_ID}" ] || SESSION_ID="${TOPSAILAI_SESSION_ID}"; export SESSION_ID`,
which assigns and exports `SESSION_ID=""` when neither alias is set. The child
therefore always saw a present empty value, so "not passed" and "passed empty"
were indistinguishable and generation was suppressed.

### Action taken

Changed the wrapper to export `SESSION_ID` only when an alias is actually
present (`[ -z "${SESSION_ID+x}" ]` plus `[ -n "${TOPSAILAI_SESSION_ID+x}" ]`),
so an explicit empty value still reaches the CLI as the opt-out signal. Verified
the real wrapper file (not a copy of its logic) across five cases — neither set,
`SESSION_ID=`, `TOPSAILAI_SESSION_ID=abc`, `TOPSAILAI_SESSION_ID=`, and both set
— and added `tests/unit/agent_chats/test_agent_chats_wrapper.py`, which copies
the shipped script and replaces only its launch line with a probe. A negative
control rebuilt the old logic and showed both "neither" and "empty" collapsing
to `present=True value=''`.

### Why this prevents recurrence

A presence-based contract is only as good as the last process that touches the
environment. Any wrapper that normalizes an unset variable into an empty one
silently converts "not configured" into "explicitly disabled", so the semantic
change must be traced through every launcher, not only the module under test.
Test the shipped script rather than a reimplementation of its logic, and keep a
negative control that reproduces the old behavior, because a passing test proves
nothing if it would also pass against the bug.

## A projected field must be sourced from the evidence the pipeline already read

### Trigger

`topsailai workspace list --json` was suspected of calling
`topsailai_list_sessions` or `topsailai_session_info` per row, and the request
was to make the JSON "as complete as possible" by adding a `metadata` field.
The first answer claimed the command did not call either tool. That was wrong:
`strace -f -e trace=execve` showed one batched
`topsailai_sessions_info --json <id>...` invocation on every run, because the
cache is process-local and `_completed_session_meta` is never assigned anywhere,
so the lookup is always cold.

Tracing further showed two separate wastes. The lookup returns 35 fields per
session but `_LookupResult` kept only `session_name` and `project_workspace`,
discarding 28. Separately, the exact `.session.meta` record was already read for
the `hostname` column and then thrown away during projection.

### Action taken

Split the two sources by meaning instead of merging them into one field. The 35
lookup fields are merged flat into the item body, because they describe the
session's live state; the on-disk record is exposed as `metafile`, because it is
the static registration written at startup. The lookup's `status` is coarser and
capitalized (`Running` covers the body's `input` state), so it is exposed as
`status_raw` and never overwrites the finer-grained body `status`; the other
three colliding keys keep their body values. When the lookup fails the merged
fields are absent rather than `null`, while `metafile` keeps its always-present
`null` contract because it comes from a different source. The record cache was
added beside `_SESSION_INFO_CACHE` instead of widening it, because many tests
construct `_LookupResult` positionally and set the cache with 2-tuples.

Verified with `strace` for the call itself, a live run where 11/11 items carried
48 fields with `status` and `status_raw` both present, 26 focused tests, and the
full `tests/unit/topsailai/` suite (3603 passed).

### Why this prevents recurrence

Before adding a field to a projected output, trace what the pipeline already
read and discarded: enrichment often loads the full record for one narrow
column, so the complete data is free and a new query would be pure waste. But
also verify the call actually happens instead of reasoning from the code's
intent — a cache that is never populated makes a "cached" path run every time,
and only an executed trace proves it. When two sources describe the same object,
separate them by meaning rather than flattening them into one bag, and never let
a coarser value overwrite a finer one: rename the coarse value instead, because
overwriting silently destroys states the body already distinguishes. Finally,
decide the absent case per source: "not observed" and "observed as empty" are
different facts, so a failed lookup should omit its fields while a missing file
should report `null`.

## A parser that lives inside `main()` has no builder to test against

### Trigger

Two new tests called `core.build_parser().parse_args([...])` to assert that
`--include-runtime` defaults to `False` and that the flag alone selects JSON.
Both failed with `AttributeError: module 'cli_topsailai.core' has no attribute
'build_parser'`, because `core.py` constructs its `ArgumentParser` inline inside
`main()` and never exposes it.

### Action taken

Rewrote both tests to drive the real dispatch path, `core.main([...])` inside
`pytest.raises(SystemExit)`, asserting `raised.value.code == 0` and inspecting
the printed document or the patched printer. The "flag alone selects JSON" test
also patches `_print_workspace_table` with a `Mock(side_effect=AssertionError)`
so the assertion proves the table was never printed rather than merely that JSON
appeared. Verified 24/24 in the new module and 3597 passed in the full suite.

### Why this prevents recurrence

A test must exercise the seam that actually exists. When a parser is built
inline, the only public entry point is the function that builds it, so the test
belongs at that boundary; inventing a `build_parser` helper to make the test
convenient would add production API purely for testing. Also prefer a negative
assertion (`table.call_count == 0`) over a positive one when the requirement is
"this must not happen", because a positive assertion passes even when both
outputs are produced.

## A stale call-site assertion is a contract change, not a test bug

### Trigger

Adding `include_runtime` to `_print_workspace_json` broke five existing tests
across four files with `expected call not found`. The first fix attempt used a
scripted line-number edit that aborted on a wrong line number, and a later full
run still failed on a sixth site in `test_workspace_local_filter.py` that the
first sweep missed.

### Action taken

Swept the whole test tree with `grep -rn "local_only=" tests/` instead of fixing
failures one at a time, then classified every hit by which function it patches:
only assertions on `_print_workspace_json` gained `include_runtime=False`, while
every `table` / `mock_table` / `mock_print_workspace` assertion was left
untouched because `_print_workspace_table` did not change. Confirmed the
classification by reading the decorator above each assertion.

### Why this prevents recurrence

When a function gains a keyword argument, every exact-call assertion on it is a
contract that must be updated in the same change, and the reliable way to find
them is a tree-wide search for the shared argument text, not a test run that
reports one failure at a time. Classify each hit by the patched target before
editing: adding the new keyword to a sibling function's assertion would encode a
false contract and would pass only by accident. A scripted multi-file edit must
assert on the exact expected line content and report which files it already
changed, so a mid-run abort cannot leave the tree half-updated.

## A replacement range must not repeat a line that survives outside it

### Trigger

Two edits in one task damaged files even though each targeted a small change.
Replacing the constants block in `workspace_runtime.py` to change
`DEFAULT_MAX_WORKERS` left a duplicated `DEFAULT_TIMEOUT = 2.0` line, and
replacing the `_print_workspace_json` docstring left a duplicated closing `"""`.
Both files were syntactically broken until `ast.parse` was run.

### Action taken

Removed the duplicated line in each file and re-verified with `ast.parse` plus
`git diff --numstat`. The cause was identical in both cases: the replacement
content included a line that also existed outside the replaced range, so the
file ended up with two copies.

### Why this prevents recurrence

A range replacement is a substitution, not a merge. Any line that survives
outside the range must not appear in the replacement content, because the tool
does not diff the two — it deletes the range and inserts the text verbatim.
Before writing, list the lines that will remain immediately before and after the
range and confirm none of them is repeated in the new content. After writing,
run a syntax check (`ast.parse` for Python) and `git diff --numstat`; a duplicate
line is invisible in a summary but fatal to the parser.

## A newly registered instruction is unreachable from processes that started before it

### Trigger

`workspace list --include-runtime` reported `rejected` / `control_rejected` for
all 11 live sessions. The first explanation was that the instruction name was
wrong or that the control channel could not reach context-bound instructions at
all, and a harness built without `load_instructions` reproduced the same
rejection, which appeared to confirm the second theory.

### Action taken

Traced the registration path: `ContextRuntimeInstructions.instructions` contains
`runtime.static-data`, `agent_shell.py:319` appends that map to the hook map via
`hook_instruction.load_instructions(...)`, and `CallInstructionHandler` resolves
it through `exist_hook` plus `call_instruction`. The plugin `INSTRUCTIONS` dict
deliberately omits the name, and a unit test pins that omission so the handler
cannot run twice. Probing a live socket showed the answering process replying
`unknown instruction: runtime.static-data` while answering `agent.tokens`,
`runtime` and `ctx.history` on the same socket. Git history dated the instruction
to `c40fcff4` at 15:38:08, while the live sessions started 2026-11-11 through
2026-11-15. A harness that mirrored production wiring then returned `ok`.

### Why this prevents recurrence

A control-channel instruction is resolved by the answering process, so its
availability is a property of that process's start time, not of the caller's
source tree. `control_rejected` on a newly added instruction is therefore an
upgrade-order fact, not a defect, and the way to prove it is to probe a sibling
instruction on the same socket: if the sibling answers and the new one does not,
the process predates the instruction. When reproducing such a rejection in a
harness, mirror the real wiring including the registration call, because a
harness that skips `load_instructions` fails for its own reason and will
"confirm" any theory about the product.

## Terminal input geometry must use visible columns consistently

### Trigger

The raw runtime editor stored Chinese input correctly, but moving or deleting characters produced misplaced cursors, hidden text, and sluggish repainting when an ANSI-colored prompt and double-width characters shared a line.

### Action taken

Unified wrapping and cursor placement around one ANSI-stripped, non-negative display-width model; represented an exactly full row as the start of the next row; moved the cursor without repainting unchanged text; and added unit plus real PTY checks for CJK movement, deletion, wrapping, and repaint count.

### Why this prevents recurrence

A terminal editor must calculate wrapping, repaint layout, and cursor movement from the same visible-column rules. Tests that assert only the final Unicode buffer cannot detect display corruption, so PTY output and terminal control sequences must also be verified.

## A privilege-dropping test must not exec `sys.executable` blindly

### Trigger

Three resume-boundary tests failed with `PermissionError: [Errno 13]` on
`/root/ai/TopsailAI/.venv/bin/python`. The tests drop to `nobody` in
`preexec_fn` and then exec `sys.executable`, but `pytest` is launched through
that `/root/...` path and `/root` is mode `0700`, so the child was denied at
interpreter startup and never reached the resume logic under test.

### Action taken

Added `_unprivileged_interpreter()`, which walks candidate interpreter paths and
returns the first one a de-privileged user can actually traverse and execute,
preferring the same virtual environment reached through a world-traversable
path so the child keeps its site-packages. Verified with a negative control:
restoring `sys.executable` reproduced exactly the same three failures.

### Why this prevents recurrence

A test that drops privileges must treat its own interpreter path as untrusted
input. `sys.executable` describes how the test process was started, not what a
lower-privileged child can execute, and the failure surfaces as an exec error
that looks like a product defect. Keep the venv semantics when substituting the
path, and prove the fix with a negative control so a passing run cannot be
mistaken for a masked failure.

## A full-file read has no line numbers, so a range taken from it is an estimate

### Trigger

Ticking one unit in `plan_20261119T134512_session-info-include-runtime.md`, I
passed `start_num=43, end_num=45` taken from a full `read_file` of that document.
The range actually covered design decisions 3 and 4, so the tick replaced two
design decisions with the unit entry and left the real `## Units` checkbox
unticked. A second attempt then duplicated the entry, and a third dropped the
`## Affected files` heading. Three writes were needed to restore a 90-line file.

### Action taken

Restored design decisions 3 and 4 verbatim, removed the duplicate unit line,
re-added the blank line under `## Affected files`, and confirmed the final file by
reading it whole: 5 design decisions, one ticked unit, 14 affected files, and the
out-of-scope note all present.

### Why this prevents recurrence

`read_file` returns content without line numbers, so any number derived from it is
a count, not a coordinate — and a count silently drifts by however many lines the
reader mis-tallies. The overwrite tool's own contract requires the number to come
from `read_file_lines`, `read_file_around_line`, or `read_file_with_context`,
which print the file's own numbering. For a small document the cheapest safe
procedure is to read the whole file *with* line numbers, edit exactly one range,
then read it whole again; for a ledger tick, prefer appending a status line over
replacing the checkbox line, because an append cannot delete a neighbour.

## A pathspec commit cannot include a file git has never seen

### Trigger

Committing one logical unit with `git commit -m <msg> -- <paths>` failed with
`error: pathspec '.../runtime_info.py' did not match any file(s) known to git`
for the two new files, while the four modified files were accepted. A second
attempt from the repository root failed the same way, and the commit only
succeeded after `git add` staged the two new files first.

### Action taken

Staged exactly the two untracked files, re-checked `git diff --cached
--name-only` to confirm the index held only those two, then re-ran the same
pathspec commit. Verified the result with `git show --name-only HEAD`: six files,
no foreign file, and `git status --porcelain` still showing the parallel agent's
changes untouched.

### Why this prevents recurrence

`git commit -- <path>` restricts the commit to paths already in the index; it
does not add anything. An untracked file therefore has no index entry to
restrict, so the pathspec is rejected rather than staged. The safe sequence is
`git add` the new files, verify the index, then commit with the full pathspec so
concurrent staging still cannot leak in. Also check `git check-ignore -v` before
planning a commit: `.task/` is ignored in this repository, so task artifacts are
local records and must not be forced into history with `git add -f`.

## An ownership proof that reads one filename kind cannot see the other kind

### Trigger

`topsailai runtime info -p <worker-pid>` rejected a live task agent with
`target_not_found` / "No session stdout file records this PID", even though the
worker process was alive and its control channel answered `state=ok` with its own
distinct data. The ownership scan enumerated only `*.session.stdout`, but a task
agent runs with session tee disabled and writes
`{session}.{pid}[.{task_id}].task.stdout` instead, so it never produces the file
the scan looked for.

### Action taken

Moved the scan into `workspace_runtime._process_log_records()`, which returns
`(session_id, pid, is_task)` for both log kinds in one pass, and had
`runtime_info._process_records()` delegate to it so the filename convention has
one definition. The file kind that proves ownership is the same evidence that
answers the new `is_task` field, so the two cannot disagree, and the session log
wins when a PID left both kinds behind. Verified live on a real two-agent session
(both PIDs now succeed with distinct data), with a parity re-check against
`session info --include-runtime --json`, and with three negative controls proving
the new tests fail against each regressed implementation.

### Why this prevents recurrence

A filename convention is a contract with several producers, and a scan that
enumerates one suffix silently defines "a process that exists" as "a process that
wrote that suffix". Before trusting a discovery result as absence, enumerate the
producers: a process launched with a different tee setting, a different role, or
a different wrapper writes a different file, and the missing file then looks
exactly like a missing process. Derive every related fact from the same evidence
that established identity, because a second scan can disagree with the first, and
keep the scan in one place so a new producer is added once rather than in every
caller.

## A row's owner is not the row's parent

### Trigger

`topsailai workspace list --json --include-runtime` published the manager's
runtime payload for every row of a session that ran several agents. All three
rows of session `20261119T165005` reported `runtime.pid=214141` with the
manager's 11 Agent2LLM / 5 User2Agent / 1 tool-call numbers, while the live
worker `230926` actually held 10 / 6 / 0. Direct `runtime.static-data` probes on
both sockets returned different payloads, so the list was not merely mislabeling
a PID — it was reporting another process's data as this row's data.

### Action taken

Traced ownership to `_row_owner_pid()`, which returned `row["session_pid"]`
first, and to `log_files.py`, which deliberately sets a task row's `session_pid`
to its parent session PID. The docstring justified that with "a task row is a
child process log, so its own PID never owns a control channel", which is false:
`agent_shell_base.py` calls `get_or_start_control_server(session_id=...,
pid=os.getpid())`, so every agent process owns `{session}.{pid}.session.sock`.
Replaced the resolver with `_resolve_owner()`, which probes the row's own PID
first and falls back to the parent session PID only when the row's own channel
is absent, and made `is_task` describe the answering process rather than the row
kind. Verified with 43 tests in the module, 166 in the targeted set, 4605 in the
full unit suite, three negative controls that each went red and were reverted,
and a live re-read where the worker row reported its own `pid`, `is_task=true`
and its own 10 / 6 / 0.

### Why this prevents recurrence

A row's `session_pid` answers "which session owns this row", not "which process
should answer for this row", and the two differ exactly when one session runs
several agents. Any per-row enrichment must resolve the row's own process first
and treat the parent as a fallback, because a parent-first rule silently
attributes one process's state to every sibling and the numbers still look
plausible. Also distrust a docstring that explains why a capability is
unavailable: the claim "this process never owns a channel" was the whole bug,
and one grep for the control-server start call disproved it. Finally, make a
descriptive field such as `is_task` describe the process that actually answered,
not the row that was asked, so the field can never contradict the `pid` beside
it.

## A parity claim must name its reference command and reuse its builder

### Trigger

`topsailai runtime info` was first built to match
`topsailai session info --include-runtime --json`, with a parity test asserting
the two documents were byte-identical. The user then reversed the requirement:
the reference should have been `workspace list --json --include-runtime`. The
whole projection, the mandatory-selector rule and the documented contract had to
be rebuilt, and two feature entries plus a cross-reference in another usage
document had become wrong statements about the shipped command.

### Action taken

Rebuilt the command around the list's own item builder (`core._workspace_json_item`)
and its own row pipeline (discovery, session-name enrichment, driver enrichment,
hostname/metafile enrichment), then projected the item down to the three groups
the user named. The parity test now compares against the list item restricted to
the same three groups, so it states the relationship instead of freezing a copy.
Swept `docs/usage/` and `features/` for the old claim and rewrote every hit,
including the cross-reference in `topsailai_session_info.md` that still said the
two commands print the same document.

### Why this prevents recurrence

"Matches command X" is a requirement with a name, and the name is the whole
requirement: the same word "runtime" described two different documents, and only
the reference command decided which fields, which selectors and which exit codes
were correct. Before writing a projection, identify the reference command
explicitly and call its own builder rather than re-deriving the shape, because a
second builder is a second source of truth that will drift the moment the
reference changes. When the reference changes, treat every sentence that names
the old reference as part of the change: a stale cross-reference in a sibling
document is as wrong as stale code, and it is the version a reader is most likely
to trust.

## A display identity and an on-disk identity are two different keys

### Trigger

`runtime info -s topsailai` failed with `session_not_found` even though the
temporary session existed and `resolve_target` had just accepted the same
spelling. `resolve_target` validated the identifier through
`_on_disk_session_id`, which maps `(temp)`, `topsailai`, `None` and `""` to the
reserved prefix `topsailai`, but `_workspace_row` then filtered discovery with
the caller's raw spelling. Discovery reports a temporary row as `(temp)`, so the
filter matched nothing.

### Action taken

Added `_display_session_id()`, which maps any identity whose on-disk form is the
reserved prefix back to the `(temp)` marker, and used it as the discovery filter.
The published `session_id` stays the empty string the list publishes for a
temporary row, because that is the list's own value. Verified with a unit test
asserting both spellings resolve the same row, and with a negative control that
restores the raw filter and fails that test.

### Why this prevents recurrence

One session has at least three identities: the display label a human types, the
filename prefix the storage layer writes, and the value the list publishes. A
validation step and a lookup step that each translate a different one will
disagree for exactly the rows that are hardest to test, because the common case
has all three equal. Whenever a function accepts an identifier and then passes it
to a second subsystem, translate it once at the boundary and pass the translated
value, and keep the published value whatever the reference command publishes
rather than the spelling the caller used.

## A keep-list of published fields silently drops every field added later

### Trigger

`topsailai runtime info` published 10 keys while the workspace-list item it
claimed to mirror carried 48. The user reported "显示内容少了". The 10 published
values were all correct, so no test failed: `IDENTITY_KEYS` was a hand-written
8-key tuple, and the 31 session-record fields the list carries were never named
in it.

### Action taken

Replaced the keep-list with an exclusion set of the seven keys that exist only to
render a listing (`no`, `filename`, `hostname`, `created_at`, `completed`,
`driver`, `process_generation`), so the document is the list item minus those
keys. The manager document went from 10 to 41 keys and the worker document from
9 to 13, both byte-equal to the corresponding list item minus the exclusions.
Rewrote the pinning test to assert the exclusion rule and to assert that a
session-record field is published without being named, and proved it sensitive by
restoring the old keep-list and watching it fail.

### Why this prevents recurrence

A keep-list is a second copy of a schema it does not own, so it is correct only
on the day it is written: every field the source gains afterwards is dropped
silently, and no test fails because the test asserts the same stale list. When a
command claims to publish another command's record, state the rule as an
exclusion — the few keys that must not appear — and let everything else pass
through. Then a new source field appears automatically, and the only maintenance
is deciding whether it belongs in the exclusion set. Also check the count, not
just the parity: parity against a projection of the same item is trivially true
when both sides use the same keep-list, which is exactly how a 10-key document
passed a "matches the list item" test.

## An append-only log of cumulative snapshots is read from its tail, not its head

### Trigger

Publishing per-agent counters required reading
`{session_id}.{pid}.session.stats.jsonl`. The first instinct was to parse the
whole file and sum the records, which would have multiplied every counter by the
number of attempts.

### Action taken

Inspected the real files first: the manager's four records carried
`attempt_seq` 1-4 with `total_prompt_tokens` 54595, 112796, 174931, 241051 and
`total_requests` 2, 4, 6, 8, and `sources.scope` said
`current_tracker_snapshot`. Each record restates the totals, so the last
complete line is the current state and the earlier lines are history. The reader
therefore does one bounded tail seek of two record caps, discards a trailing
fragment without its newline because the writer may be mid-append, and falls
back to the `{stem}.1.jsonl` rotation backup when the active file is empty after
a rotation.

### Why this prevents recurrence

"Append-only log" says nothing about whether the records are deltas or
snapshots, and the two readings produce opposite arithmetic: summing snapshots
inflates every counter, while taking the last delta understates it. Read the
writer and one real file before choosing, and look for an explicit field such as
`attempt_seq` or `sources.scope` that states the intent. A cumulative log also
makes the tail the cheapest correct read, so a bounded seek replaces a full-file
parse and the cost stops growing with the file.

## Enrichment must degrade to a missing field, never to a missing document

### Trigger

Adding `last_stats` broke `test_import_failure_keeps_the_document`, which pins
the contract that an unimportable `cli_topsailai.workspace_runtime` still
produces a complete workspace document with `runtime: null`. The new reader
imported that module inside a helper and let the `ImportError` escape, so one
optional dependency took down the whole listing.

### Action taken

Wrapped the identity-mapper import in `try/except ImportError` and the whole
`row_last_stats` body in `try/except Exception`, both logging a warning and
returning `None`, which is the same contract `core.py` already applies to the
runtime collector. Added two tests that pin it, and proved them sensitive with a
negative control that rebuilt the unguarded versions and showed both raising.

### Why this prevents recurrence

A field added to a listing is enrichment, and enrichment has one failure budget:
the field. Any dependency it introduces — an import, a file read, a parse — must
be caught at the boundary that produces the field, because the caller has no way
to distinguish "this row has no stats" from "the document is broken". The
existing test was the only thing that caught it, which is the argument for
pinning an optional-dependency contract before adding a new consumer of that
dependency.

## A syntax check does not prove a name is imported

### Trigger

Adding the `history` alias for `project list_sessions`, I used
`aliases=list(PROJECT_LIST_SESSIONS_ALIASES)` in both parsers but imported only
`PROJECT_LIST_SESSIONS_SPELLINGS` in `core.py`. `ast.parse` reported `AST OK` for
all three edited files, so the change looked verified; the first real command run
failed with `NameError: name 'PROJECT_LIST_SESSIONS_ALIASES' is not defined`.

### Action taken

Added the missing import, confirmed the import block by reading it back with line
numbers, then re-ran the real command (`project --help` now lists
`{list,list_sessions,history,add,del,launch,resume}`), the alias end-to-end
(`project history --json` and the table form), the usage-error and
unknown-subcommand paths, the targeted tests, and the full
`tests/unit/topsailai` suite (3725 passed). A negative control that emptied the
alias declaration reproduced the original `invalid choice: 'history'` failure,
proving the new tests are sensitive.

### Why this prevents recurrence

`ast.parse` answers "is this file syntactically valid", not "does every name it
references exist", so a missing import passes it silently and only fails when the
module is imported and the line executes. After adding a symbol to a module's
namespace, run the entry point that actually reaches the new line — a `--help`
invocation is usually the cheapest one — instead of treating a parse check as
verification. Also read the import block back after editing it: a range
replacement that repeats a surviving line leaves a duplicate import, which is
harmless to the parser but a sign the edit was not bounded correctly.

## A top-level CLI script is an executable in a compiled build, never a module

### Trigger

`topsailai session info wa-95c71663d20b --json` crashed on a compiled install
with `ModuleNotFoundError: No module named 'topsailai_session_info'` at
`cli_topsailai/session_cli.py:118`. The source tree worked, so the failure only
existed in the shipped artifact.

### Action taken

Read the packaging tool and found the artifact kind is decided by the first line
of the file: a `#!/usr/bin/env python` shebang compiles the script with
`cython --embed` into a standalone ELF executable, while a file without it
compiles into an importable `.so`. Every top-level CLI script has the shebang, so
none of them is importable in a compiled build. Moved the shared renderers into
`cli_topsailai/session_info_format.py` (compiled to `.so`), reduced
`topsailai_session_info.py` to a thin entry point that re-exports them, pointed
`topsailai_sessions_info.py` and `runtime_info.py` at the package module, and
made `session_cli._handle_info` dispatch through the existing `_run_script`
child-command helper. Fixed the same defect in `completer.py`, which imported
`topsailai_send_control` only to reach `cli_topsailai.runtime_control`. Verified
with a meta-path blocker that simulates the compiled build: the fixed modules
import and the old imports reproduce the exact reported error, plus 4694 passing
unit tests and a real command run.

### Why this prevents recurrence

Whether a file is a module or an executable is a property of the build, not of
the source, so an import that works in the source tree can be impossible in the
artifact. Any shared code must live in the package that compiles to an importable
extension, and any script-to-script call must go through the installed command.
The way to prove it is to block the script names from `sys.meta_path` and import
the consumer, because a passing source-tree test proves nothing about the shipped
build. Also sweep the whole tree for the pattern instead of fixing the one
reported line: four other cross-script imports had the same defect and were
latent crashes waiting for their own command to be run.

## A seam that replaces a whole collaborator hides that collaborator's input contract

### Trigger

`workspace kill --graceful` passed all 24 unit tests, then failed on its first
real run with `graceful_delivery_failed` / `usage_error`. The cause was a type
mismatch at a boundary the tests had stubbed out: `deliver_graceful_exit` passed
`task_dir` as a `str`, while `runtime_target._absolute_path` requires
`isinstance(path, Path) and path.is_absolute()` and raises `usage_error`
otherwise. Every real delivery was rejected before any target was resolved.

### Action taken

Normalized the directory to an absolute `Path` inside `deliver_graceful_exit`,
hoisted the single `RuntimeRequest` construction out of the duplicated branches,
and documented in the docstring why the normalization happens there. Added two
regression tests that assert the executor receives a `Path` that `is_absolute()`,
including the relative-directory case, and proved them sensitive by restoring the
`str` form: exactly those two went red while the other 24 stayed green.

### Why this prevents recurrence

A seam that replaces a whole collaborator also replaces that collaborator's
requirements, so the test proves the caller's intent and never the boundary's
contract. The seam must sit *inside* the boundary it stands for, or the test must
assert the shape the real implementation demands — here, the type of the argument
the real executor receives. The general rule: when a test injects a fake for a
function that has its own input validation, assert the argument's type and shape
at the seam, because a passing suite otherwise certifies a call the real function
would reject. A live end-to-end run is the only check that catches this class of
defect, which is why the manual verification script is part of the unit, not an
optional extra.

## A library default is not a command default

### Trigger

The request was to make `TOPSAILAI_PRINT_ENABLED` default to `0` for
`llm_chat`/`llm_chats`. The core reader `env_tool.is_print_enabled()` already
called `os.getenv("TOPSAILAI_PRINT_ENABLED", "0")`, so the first reading was
"already done, nothing to change". That reading is wrong: the fallback lives in
the library, so the effective value of these two commands is decided by whatever
the caller shell or a project settings file exported, and the entry point states
nothing about its own contract.

### Action taken

Added `cli_topsailai/chat_env.py` with `apply_chat_env_defaults()`, which uses
`setdefault` so an absent variable becomes `0` while a configured value —
including an empty one — is preserved, and called it at the start of `main()` in
both entry points before any chat object exists. Left the library fallback
untouched, because other callers depend on that contract. Verified with 18 unit
tests, a negative control that disabled the helper and left the variable absent,
a real-process check for unset / `1` / empty, and the shipped `bin/` wrapper
environment.

### Why this prevents recurrence

"Already has a default" and "this command has a default" are different claims.
A library fallback is shared by every caller, so it cannot express one command's
contract, and it is invisible at the entry point where the contract belongs.
When a requirement names a command, pin the value in that command with
`setdefault` and leave the shared reader alone; then a caller's export cannot
silently change what the command prints, and the library keeps the behavior its
other callers rely on. Also check the empty-value case explicitly: `setdefault`
treats a present empty string as configured, which is the behavior the core
reader already assumes.

## A second stdout kind is a second ownership convention, not a missing file

### Trigger

A team manager and each member agent it creates share one session ID but write
different files: the manager writes `{session}.{pid}.session.stdout`, while a
member runs with session tee disabled and writes only
`{session}.{pid}[.{task_id}].task.stdout`. Four CLI paths hardcoded the session
suffix, so a live member was invisible to all of them: `runtime_target._session_record`
rejected the name outright, `runtime_operations._validate` refused `is_task` for
every delivery action, `core._workspace_json_item` computed `process_generation`
only for `not is_task`, and `workspace_kill_cli._resolve_target` skipped
`is_task` rows and compared a hand-written `{sid}.{pid}.session.stdout` name.
The member was alive, held its own socket and pipe, and answered on its control
channel, yet no CLI command could address it.

### Action taken

Treated the two suffixes as one ownership convention with two kinds instead of
two unrelated formats. `runtime_target` gained `_STDOUT_SUFFIXES` and an explicit
`is_task` selector that defaults to `False`, so existing callers keep resolving
session stdout only and the kinds never mix in one resolution; the kind is
carried on `RuntimeTarget` because the endpoint names are identical for both, so
revalidation must know which suffix to look for again. `runtime_operations`
validates `is_task` by type rather than forbidding it, and forwards it to
resolution. `core` and `workspace_kill_cli` both replaced their hand-written
filename comparison with the existing `_row_owns_filename` helper, so the
convention has one definition. Because a manager and its members are live under
one session ID at the same time, `_resolve_target` now collects every candidate
and selects by `generation`, which is the process start token and therefore
cannot collide between two live processes; a request matching no live instance
reports `generation_mismatch` instead of silently picking a sibling.

Verified with 4830 passing unit tests, a negative control that restored the old
delivery contract and turned exactly the four new tests red, and three live
end-to-end probes: a real process holding `.task.stdout` resolved with
`is_task=True` and was correctly rejected with `is_task=False`; a manager row and
a member row sharing one session ID were each selected by their own generation
while a stale generation was rejected; and both rows published a non-null
`process_generation`.

### Why this prevents recurrence

A filename convention is a contract with several producers, and a scan that
enumerates one suffix silently defines "a process that exists" as "a process that
wrote that suffix". The missing file then looks exactly like a missing process,
and the failure is invisible because the common case has one producer. When a
second producer is legitimate, model it as a second kind of the same convention
with an explicit selector, never as an exception bolted onto one call site, and
route every ownership decision through one helper so a new kind is added once.
Also check what a shared identity makes ambiguous: once two live processes share
a session ID, any selection rule that is not an immutable per-process token
becomes a guess, so the selector must be the generation rather than the newest
row or the parent PID.

## A docstring that explains why a capability is unavailable is the defect

### Trigger

The non-interactive CLI was fixed to address a task agent by its own PID, but
the interactive runtime scope still printed the manager's data under a member's
row. `/meta` and `/messages` passed `default_session_pid`, and
`retrieve._row_session_pid` returned the parent for every task row, justified by
a docstring that said "a task row is owned by its parent session process, so its
own PID is never used". That claim is false: every agent process starts its own
control server keyed by its own PID, so a task row owns
`{session}.{task_pid}.session.sock` exactly as a session row owns its own.

### Action taken

Replaced the parent-first rule with own-PID-first and parent-as-fallback in
`_row_session_pid`, added `_watched_owner_pid` so `/meta` and `/messages` resolve
the watched file's own PID, added `is_task_stdout_path` so the suffix convention
has one definition, and passed the real kind into the `/messages` row instead of
a hardcoded `False`. Verified with 4835 passing unit tests, two negative controls
that each turned the new tests red (parent-first restored: 12 failures; suffix
test always false: 1 failure), and a live probe where a task log printed the
worker's metadata while a session log printed the manager's.

### Why this prevents recurrence

A docstring that explains why something cannot work is a claim, not evidence, and
it is the most dangerous kind of comment because it discourages the very check
that would disprove it. One grep for the control-server start call showed every
agent process owns a channel keyed by its own PID. When a fix is applied to one
surface, sweep the sibling surfaces in the same change: the non-interactive path
and the interactive path resolve the same identity, so fixing one and leaving the
other means the bug survives in the place a human is most likely to use. Also
prefer a shared helper over a per-call-site suffix test, because two spellings of
one convention drift exactly when a new kind is added.

## A replacement range must not swallow the fence or repeat a surviving line

### Trigger

Fixing three documentation defects in one task, two range replacements damaged
`docs/usage/topsailai.md` even though each targeted a small change. The first
replacement of the FBT shortcut section left the old sentence in place and added
the new one, so the paragraph opened with two contradictory lines. The second
replacement of the non-interactive example block started at the example line but
ended one line too late, so it deleted the opening ```` ```text ```` fence and
duplicated the `force_retry` command, leaving an unbalanced fence and a repeated
line.

### Action taken

Read the exact range back with line numbers after each write, deleted the
duplicated sentence, restored the opening fence, removed the repeated command,
and confirmed the result by printing the whole section plus an `awk` fence count
that showed `1145: ```text` and `1148: ````. The final diff is `+15/-11` for the
document, and the full unit suite passed 4835 tests.

### Why this prevents recurrence

A range replacement is a substitution, not a merge, so two independent mistakes
are possible in the same call: content that survives outside the range must not
be repeated inside the replacement, and the range boundary must not cut a
structural line such as a code fence. Both defects are invisible in a summary
because the file still reads plausibly and no test covers prose. Before writing,
print the range with absolute numbers and confirm that its first and last lines
belong to the block being changed, including any fence that opens or closes it;
after writing, print the whole section and count the fences rather than trusting
the diff hunk. A markdown fence is structural, so an unbalanced fence silently
turns the rest of the document into code.

## A probe must reproduce the descriptor, not only the blocking state

### Trigger

`runtime stop --graceful` was reported as refusing a live member with
`graceful_agent_not_waiting` and, after the gate was fixed, with
`target_identity_unavailable`. Both were probe defects, not product defects, and
each one pointed the investigation at a different innocent layer.

The first probe waited with `with open(pipe, "r")`, which blocks inside `open()`
on a FIFO (`wchan=wait_for_partner`) and therefore holds no descriptor yet, so
`is_process_holding_file` correctly reported that the process did not hold the
pipe. The second probe published its stdout file with a `with` block, so the
descriptor was closed immediately and the process no longer held the file its
row named, which the evidence chain correctly rejected.

### Action taken

Rewrote the probe to hold both descriptors for its whole lifetime, using the
same primitives the product uses: `os.open(pipe, O_RDONLY | O_NONBLOCK)` plus
`select` for the input pipe, and a long-lived `os.open(stdout, O_WRONLY |
O_CREAT)` for the stdout file. Verified with `ls -l /proc/<pid>/fd` that both
descriptors are present before running the command, then re-ran the end to end
checks: a member and a manager both stopped gracefully with `pipe_written`, a
SIGTERM stop killed only the member, and a process holding stdout but no pipe was
refused with `graceful_agent_not_waiting` and left alive.

### Why this prevents recurrence

A probe is a claim about the state the product inspects, and the product inspects
descriptors, not intentions. Waiting on a FIFO and holding a FIFO are different
states, and writing a file and holding it open are different states, so a probe
that reproduces only the visible behaviour will fail a check that is actually
correct. Before trusting a probe's verdict, read `/proc/<pid>/fd` and confirm the
exact descriptors the product's evidence chain looks for are present; when a
probe fails, suspect the probe before the product, and say which of the two the
evidence supports.

## A guard that prevents a duplicate stdout descriptor is protected only by a behavioural assertion

### Trigger

Reviewing whether `runtime stop -p` could refuse a live agent, a constructed
process that held both `{session}.{pid}.session.stdout` and
`{session}.{pid}.task.stdout` produced two candidates and
`multiple_live_instances`. The first conclusion was that the guard preventing
this had no test, because a search for `not isinstance(sys.stdout, TeeOutput)`
found only the production line.

### Root cause

The guard is real and effective: `ctxm_process_task` wraps the task body in
`TeeOutput(task.stdout)`, which assigns `sys.stdout`, so `agent_shell` sees a
`TeeOutput` already installed and deliberately skips opening the session stdout.
The search was wrong, not the code — the protection is asserted behaviourally,
not by naming the guard.

### Detection gap

Searching for a guard's literal text answers "is this line referenced", not "is
this behaviour protected". A behavioural test that asserts one file appears
covers the guard without ever naming it, so a text search reports a false gap.
The existing coverage was also indirect: `test_nested_initialization_reuses_outer_capture`
mocks `_get_agent_chat_impl` and installs an arbitrary `TeeOutput`, so it never
drives the real `ctxm_process_task` nesting that the guard exists for.

### Prevention rule

Before claiming a guard is untested, run the negative control: remove the guard
and observe whether any test fails. Removing it made three tests red, and the
descriptor probe reported two open stdout files for one process, so the defect is
reachable and the guard is the only thing preventing it. Keep the behavioural
assertion, and add an end-to-end case that drives the real `ctxm_process_task`
path, because a mocked nesting proves the guard's intent and not its effect.

## A fast mock hides a descriptor defect that a held response exposes

### Trigger

A probe that started a real subagent against a mock LLM server reported one open
stdout descriptor, and the same probe reported one descriptor again after the tee
guard was deleted. The conclusion drawn was that the defect was unreachable even
without the guard.

### Root cause

The mock answered immediately, so `_get_agent_chat_impl` returned before the
observation point and the startup tee had already closed its file. The probe
therefore measured a state that no longer existed, and both the guarded and the
unguarded implementation looked identical.

### Detection gap

The probe asserted a descriptor count without controlling when the count was
taken. A descriptor is only held while its owner is inside the context that
opened it, so an observation after the context exits cannot distinguish an
implementation that opened a second file from one that never did.

### Prevention rule

Hold the mock response so the agent stays inside the call while the descriptor is
inspected, and take the measurement from inside the running body rather than
after it returns. Re-run the negative control under that condition: with the
guard removed, the same probe then reported both `task.stdout` and
`session.stdout` open at once, which is the evidence the first probe lacked.

## A lazily created FIFO makes a missing pipe file look like missing ownership

### Trigger

A member agent was reported as `waiting_input` whenever its manager waited. The
first reading of the evidence was that a member owns no session pipe at all, so
the parent's pipe was the only one available to probe. The human corrected that:
a member does own a pipe, but the FIFO is created only when the process actually
reaches its input read, so a member that is busy working has no pipe file yet.

### Action taken

Confirmed the correction in the source: `utils/input_tool.py:input_from_pipe`
documents "Creates the FIFO at *pipe_path* and waits for input", and
`workspace/input_tool.py:_build_pipe_path` only composes the path. The file
therefore exists exactly while the process is waiting, which makes its absence a
positive statement — "not waiting" — rather than an unknown. Fixed
`formatting.py` so the display status probes the row's own PID, matching the kill
path and the driver path, and recorded the lazy-creation reason in the comment so
the next reader cannot repeat the wrong inference.

### Why this prevents recurrence

For a lazily created resource, "the file does not exist" and "the owner does not
own it" are opposite conclusions, and only the creator's code can tell them
apart. Read the creation site before interpreting absence: a FIFO made on demand
means absence proves the process is not in the waiting state, which is exactly
the fact a status probe needs. The same reasoning applies to any on-demand
artifact — a lock file, a socket, a marker — where existence tracks a state
rather than ownership.

## A confinement layout derived only from the workspace cannot see the install root

### Trigger

`topsailai_launch_agent` run from a project other than the one the CLI is
installed in died with `ModuleNotFoundError: No module named 'dotenv'`. The
package was installed and importable outside the sandbox, so the error read as a
missing dependency rather than as a confinement mistake.

### Root cause

`_sandbox_layout()` in `bin/_sandbox_exec.sh` derived every path from the
**workspace** git directory: `@REPO_ROOT@`, `@VENV_DIR@` and `@UV_PYTHON_DIR@`
all named the workspace's own project root and virtualenv. The install root was
mounted, but the virtualenv and the project root that hold the program's
dependencies were not. Inside the sandbox `uv run` therefore reported "No project
found" and fell back to a bare interpreter, and the confined process could not
import its own dependencies.

The two roots differ exactly when the program is installed in one project and
the agent runs in another. The common case — CLI and agent in the same checkout —
makes all the paths equal, which is why the defect stayed invisible.

### Action taken

Added three tokens that follow the **install root** instead of the workspace:
`@INSTALL_PROJECT_ROOT@`, `@INSTALL_VENV_DIR@` and `@INSTALL_UV_PYTHON_DIR@`. The
project root is found by walking up from the install root to the nearest directory
holding `pyproject.toml`, so nothing is hardcoded and the rule survives a move, a
linked worktree and a different checkout layout. Each value is dropped when the
workspace already provides the same path, because a second read-only bind on top
of the writable workspace bind would silently make the project unwritable. The
layout contract widened from six positional values to nine, and the empty-repo
early return prints nine empty lines so the positional reads stay aligned.

Verified with 10 contract tests, two negative controls (a single-probe walk-up and
a removed dedup line each turned exactly one test red), and a real pnut run: the
positive control imports the dependency, and the same configuration with the three
mounts removed fails at Exec.

### Why this prevents recurrence

A confinement boundary is drawn from a layout, and a layout that resolves every
path from one root silently assumes the program and the workspace are the same
project. When a program can be installed independently of the project it serves,
the mount set must be derived from **both** roots, and the dedup rule must be
explicit, because a duplicate bind is not a no-op — it changes permissions. Also
note that a `ModuleNotFoundError` inside a confinement boundary is evidence about
the boundary first and about the package second: check what the confined process
can actually see before concluding anything is uninstalled.
## A token-based fix cannot reach a project that owns its own template

### Trigger

The sandbox failed to mount the install root's own virtualenv, so a confined
`topsailai_agent_chats` died with `ModuleNotFoundError: No module named 'dotenv'`.
The first fix added three template tokens (`@INSTALL_PROJECT_ROOT@`,
`@INSTALL_VENV_DIR@`, `@INSTALL_UV_PYTHON_DIR@`) and declared the matching mount
blocks in this project's `.topsailai/pnut.toml`. The user reported the same crash
after the fix landed.

### Root cause

Template resolution picks the **workspace's** `.topsailai/pnut.toml` first, and
the failing project carries its own independent file (verified: distinct inodes,
a regular file rather than a symlink). A token only substitutes into a template
that already names it, so a token declared in one project's template is invisible
to every other project. The fix required a per-project migration, which turned a
program-side defect into something an operator had to repair by editing a file
outside the program.

### Action taken

Moved the three mounts out of the template and into the wrapper: a new
`_sandbox_append_install_mounts()` appends them after every template mount, the
same position the operator-declared mounts use. Any pre-existing project template
now works with zero edits. Added four contract tests, including one that renders a
template naming no install token at all, and proved them sensitive with a negative
control that removed the call site and turned exactly those three tests red.

### Why this prevents recurrence

A configuration mechanism that requires the consumer to opt in cannot fix a defect
in the producer, because every consumer that has not opted in keeps failing. When
the thing being guaranteed belongs to the program rather than to the deployment,
the program must emit it unconditionally. Before shipping a token- or
flag-based fix, ask which projects would still be broken without editing their own
files, and check whether those files are even reachable from this repository.

## A whole-file append onto a file with no trailing newline glues lines together

### Trigger

Adding a function to `bin/_sandbox_exec.sh` with a whole-file append produced
`def _sandbox_append_install_mounts() { ... assert all(value == "" ...)` on one
line, because the file's last line had no terminating newline and the appended
content was concatenated onto it. The damage was a syntax error, not a silent
corruption, but it was invisible in the append tool's own success report.

### Action taken

Re-read the tail bytes with `cat -A` to confirm the missing `$` terminator, split
the glued line with a single-line range replacement, and verified with
`bash -n` plus `git diff --numstat` that the result was the intended three-line
replacement.

### Why this prevents recurrence

An append is only safe when the destination's last line is terminated. Read the
raw tail bytes before appending, and after any append run the language's own
syntax check rather than trusting the tool's success, because a glued line is a
structural defect that a summary cannot show.

## A confinement limit that reports as corruption is still a confinement limit

### Trigger

`topsailai session` operations inside the sandbox failed with
`sqlite3.OperationalError: disk I/O error`, which reads as a corrupt database.

### Root cause

The confinement profile capped single-file size at 512 MB while the shared
memory database had grown past 750 MB. A write crossing the cap raises EFBIG,
and SQLite surfaces EFBIG as a generic I/O error rather than as a limit, so the
failure points at the data instead of at the profile.

### Action taken

Measured the file before choosing a remedy: 192961 pages of which 61486 were
free, and 443 MB of live message rows. A full compaction would have left the
file about 2 MB over the cap, so reclaiming space could never have fixed it.
Raised the cap instead and recorded in the profile why compaction is not a
remedy, so the next reader does not repeat the measurement.

### Why this prevents recurrence

When a storage error names the data, check whether a confinement limit is the
real cause before touching the data. Measure live bytes against free pages
before choosing "reclaim space" over "raise the limit": a file that is mostly
live data cannot be fixed by compaction, and an unmeasured choice here would
have destroyed nothing while leaving the failure in place.

## A confinement rewrite of HOME silently relocates every default derived from it

### Trigger

An agent launched through pnut never appeared in `workspace list`, even though
`TOPSAILAI_HOME` was mounted read-write and the agent was running normally. Its
session files were all present, but under `/sandbox-home/.topsailai/`, a tmpfs
that does not exist on the host.

### Root cause

Three independent facts combined into one wrong path. The agent home's `.env`
carries `TOPSAILAI_HOME=""`, an empty string rather than an absent variable.
`cli_topsailai/paths.py` tests `if env_home:`, so empty is falsy and the resolver
falls through to `HOME`. The pnut configuration then sets `HOME=/sandbox-home`,
deliberately, so git reads a scratch `safe.directory` override. The default was
therefore computed from a value the confinement layer had already rewritten.

The mount was never the problem: the template already declares
`@TOPSAILAI_HOME@` with `read_only = false`, and a real sandbox reported
`rw,relatime` with a successful write to both the home and `workspace/task`.

### Detection gap

The failure looks like a listing defect, so the first investigation went to
`workspace list` and to the mount table, both of which were correct. Nothing
compares "the home the confined process resolved" against "the home the host CLI
reads", so the two could diverge silently. The empty `.env` value also hid the
problem: it is indistinguishable from unset at the resolver, and it is invisible
in `/proc/<pid>/environ` because dotenv injects it after exec.

### Prevention rule

When a confinement layer rewrites an environment variable, every default derived
from that variable must be resolved before confinement and passed explicitly.
Export the resolved value at the entry point rather than relying on the confined
process to recompute it, and keep the rewrite itself intact so the reason it
exists still holds. Prove the fix by reading the value from inside the sandbox
and by writing a file there that the host can then see; a mount table and a
writable bind are not evidence that the program used them.

## A confinement allowlist drops the variables the program needs unless the program adds them

### Trigger

An agent launched through pnut started and ran, but it had no task. The launcher
had set `TOPSAILAI_TASK` and three sibling variables, and the confined agent never
saw any of them.

### Root cause

The pnut configuration sets `clear = true` and keeps only the names listed in the
`[env]` keep array. The four launcher-provided variables were not in any project's
template, so `clear = true` dropped them before the agent started. The allowlist
lives in the per-project template, so a project that never named them kept losing
them.

### Detection gap

The agent process started and behaved normally, so this did not look like a launch
failure; the task was simply absent. Nothing compared "the variables the launcher
set" against "the variables the confined process received", and a dropped variable
produces no error — the agent just runs without it.

### Prevention rule

A guarantee that belongs to the program must be emitted by the program, not left to
a per-project template that each project has to opt into. When a confinement layer
filters the environment with an allowlist, the program appends its own required
names after rendering, so a project that never named them still works. Three pnut
facts shape the append: `keep` matches names exactly (a wildcard forwards nothing),
a duplicate `keep` key is rejected (so insert into the existing array), and the
configuration also carries a `[capabilities]` keep array (so match the `[env]`
section, not the word `keep`).
A hand-written list of the required names is itself a second copy of a contract the
launcher owns, so it reintroduces the same silent failure one level up: a variable
the launcher adds but the list omits is dropped without error. The list was
therefore replaced by discovery — scan the environment for `TOPSAILAI_*` names at
render time, when the launcher's variables are already present, and append them.
The one exception is the `TOPSAILAI_SANDBOX_*` control plane, which must stay
excluded because `TOPSAILAI_SANDBOX_PNUT_TOML_CONTENT` carries the whole
confinement configuration. The general rule: when a program must guarantee a set of
values crosses a filtering boundary, derive the set from the source that owns it
(the environment the launcher populated) rather than maintaining a parallel list
that can drift.

## A dangling link is indistinguishable from an absent directory

### Trigger

The sandbox mounted `TOPSAILAI_HOME` writable, so the first-level `memory` entry
was visible inside it, but `memory` is a symlink to a tree outside every mount.
The link therefore dangled, `os.path.isdir()` returned `False`, and the memory
tool saw no memory directory at all — with no error, no warning, and no way to
tell the difference from a host that genuinely has no memory.

### Action taken

Added `_sandbox_append_home_link_mounts()`, which scans only the first level of
the home, skips non-symlinks and links whose target is not a directory, resolves
a relative target against the link's own directory, and binds each directory
target at the target's own path. The mounts are writable, unlike the skill
mounts, because the memory tool writes there. Added
`_sandbox_lexical_path()` to collapse `.` and `..` without resolving symlinks,
because a joined relative target can carry `..` and `readlink -f` would hide the
intermediate links that still need materializing. Verified inside a real pnut
sandbox: memory present, 15 story entries readable, write probe succeeding, and
skills at exact parity with the host (8 == 8).

### Why this prevents recurrence

A mounted directory makes its entries visible but says nothing about whether
their targets are reachable, so any entry that is a symlink is a candidate for a
silent empty result. When a consumer reports "nothing found", check whether the
path is a link whose target lies outside the mount set before concluding the data
is absent. Also decide the write mode per link rather than copying the mode of a
neighbouring appender: the skill mounts are read-only because they are shared
between projects, while a first-level home link is private to one operator and is
written by the tool that owns it, so reusing the read-only mode would have turned
a visibility bug into a write failure.

## A test that patches a symbol the module never imports proves nothing

### Trigger

The first version of `test_build_report_never_initializes_a_session` patched
`topsailai.workspace.session_identity.initialize_session_id` with a
`side_effect=AssertionError` and asserted nothing else. It passed, and it would
have passed even if the command had created a full session, because
`cli_topsailai/agent_info.py` never imports or calls that symbol — `grep` for
`initialize_session_id` in the module returned no hit at all.

### Action taken

Replaced it with `test_build_report_passes_no_session_identity_to_the_agent`,
which asserts the call the module actually makes: `get_ai_agent` is called once,
its kwargs are exactly `{agent_type, agent_role, agent_name}`, and no kwarg name
contains `session`. Proved sensitivity with a negative control that injected
`session_id="injected"` into the real call site: exactly that one test went red
while the other 12 stayed green, then restored the file and confirmed
`grep -c` returned 0 and `ast.parse` reported OK.

### Why this prevents recurrence

A `patch(..., side_effect=AssertionError)` only fires if the patched name is
resolved through that module path at call time. When the module under test never
touches the symbol, the patch installs a trap nobody can step in, so the test
reports success for a guarantee it never checked — the most dangerous kind of
green, because it also discourages anyone from adding the real check. Before
trusting such a test, grep the module for the patched name; if it is absent, the
test is decoration. Then pin the contract at the seam the module really uses
(the call arguments) and prove the assertion is sensitive by making the defect
real and watching exactly that test fail.

## A no-side-effect mode must exit before every side effect, not just before the launch call

### Root cause

`--print-context` was implemented as an early return placed immediately before
`_reset_tmp_dir` and the driver launch, which looked like the boundary of "launch
side effects". It was not: `_ensure_session_id(merged_env)` runs much earlier, at
the merged-environment step, and it mints a session id and writes it into the
caller's environment. The new test asserting "no session id is generated" failed
with `_ensure_session_id` called once, while every other assertion in the same
test passed.

### Action taken

Guard the call at its own site (`session_id = "" if context_only else
_ensure_session_id(merged_env)`) instead of moving the exit point, because the
context message is assembled after that line and the exit cannot move above it.

### Why this prevents recurrence

An early-exit mode is only side-effect free if every side effect that precedes the
exit is enumerated, and the obvious ones (spawn, reset, write) are not the only
ones: id generation, environment mutation, and subprocess probes all happen
earlier in the same function. The test that catches this is the one that asserts
on the side effect itself rather than on the exit path, so write those assertions
for every side effect the mode promises to skip, not only for the launch.
