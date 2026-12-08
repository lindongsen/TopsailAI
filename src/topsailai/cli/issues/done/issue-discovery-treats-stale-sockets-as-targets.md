---
maintainer: AI
author: DawsonLin
---
# Socket discovery treats a stale socket file as a live target

## Status

Resolved. Reported by the core-code project agent while analysing the
`stop` broadcast incident. The defect was in `cli/topsailai_send_control.py`,
so it belonged to this project; the core side already provided the probe this
project needed and did not require a change.

Confirmed against live data before the fix: 12 candidates, 11 live, 1 dead
(`wa-bcfceea4e0ee.1017553.session.sock`, owner absent from `/proc`, connect
refused). After the fix the same folder yields 12 targets, the stale socket is
excluded, and an independent raw-connect cross-check found 12 live sockets with
zero live endpoints dropped.

## Symptom

`discover_socket_paths()` decides that a session is reachable by testing whether
the socket **file exists**. A socket file survives a crash, a `SIGKILL`, and an
`os._exit`, so a session that died days ago is still returned as a target. Every
request aimed at it fails with `Connection refused`, and the failure is counted
as a real target failure.

This is the source of the `[INFO] 1/9 targets succeeded.` line that made the
2026-12-07 `stop` incident hard to read: eight of the nine "targets" were not
sessions at all, and the one success was the only real one.

## Evidence

Measured on this host against the real task folder
`{TOPSAILAI_HOME}/workspace/task`:

```
stdout files (session + task) : 267
socket files                  : 173
discover_socket_paths()       : 12 candidates
  live (a server accepts)     : 11
  dead (file exists, refused) :  1
```

The single dead candidate:

```
wa-bcfceea4e0ee.1017553.session.sock
  pid 1017553              : not alive
  socket mtime             : Dec  1 18:24
  meta status              : "running"
  meta end_ts              : null
```

That session died on 2026-12-01 and its socket file is still on disk seven days
later. `discover_socket_paths()` returns it, and a request to it produces:

```
control transport failed: [Errno 111] Connection refused
```

The candidate set is small only because discovery iterates `*.stdout` files and
then looks for a matching socket, not the other way round. Of the 173 socket
files on disk, 162 are dead, but only the one that still has a matching stdout
file reaches the candidate set. The mechanism is therefore "a stale socket with
a surviving stdout file", not "every stale socket".

## Defect location

`cli/topsailai_send_control.py`

```
:40   def discover_socket_paths(
:78       if not os.path.exists(socket_path):
:79           continue
```

Line `:78` is the whole liveness test. `os.path.exists()` answers "is there a
file here", which is a different question from "will a connect succeed".

The docstring at `:53-55` states the intent as "Only sockets that actually exist
on disk are returned, avoiding wasted connection attempts." The first half is
implemented; the second half is not, because a file that exists but refuses
connections still costs a full connection attempt and a failure record.

## Impact

- **Misleading counts.** `[INFO] N/M targets succeeded.` mixes real sessions with
  corpses, so the number cannot be read as "how many sessions were reached".
- **Misleading all-failed message.** When every candidate is dead, the dispatch
  loop prints `[ERROR] All N targets failed:` followed by N identical
  `Connection refused` lines, which reads as "N sessions rejected me" rather
  than "N sessions are gone".
- **Wasted connect attempts.** Each dead candidate costs a connect plus a
  timeout budget before it is classified.
- **No destructive risk on its own.** A dead socket cannot execute a command, so
  this defect does not by itself cause a wrong kill. It corrupts the reporting
  that a human uses to judge whether a destructive broadcast was safe, which is
  why it is worth fixing separately from the broadcast guard.

## Fix direction

Reuse the probe the core project already ships instead of writing a third one.
Two exist:

```
topsailai/workspace/control_channel/transport.py:20   is_socket_live(path, timeout=0.5)
topsailai/context/session_activity.py:78              observe_control_endpoint(path)
```

`is_socket_live()` is the better fit: it lives in the control-channel module this
project already talks to, its docstring describes exactly this case ("A socket
file may exist even when no server is listening (e.g. after a crash)"), and it
catches `OSError` and `socket.timeout`. `observe_control_endpoint()` additionally
rejects a non-socket file via `S_ISSOCK` and is already wired into session
activity detection, so either is defensible; pick one and do not add a third.

The CLI already imports from `topsailai.workspace.folder_constants`, so importing
`is_socket_live` from `topsailai.workspace.control_channel.transport` adds no new
dependency direction.

### Two consequences the fix must handle

**1. Seventeen existing tests fail, not five.** The cases that create a fake
socket do so as a **regular file**:

```
cli/tests/unit/topsailai_send_control/test_topsailai_send_control.py
  (tmp_path / "abc.123.session.sock").write_text("")
```

A liveness probe rejects that shape. Verified:

```
regular file -> is_socket_live: False
regular file -> observe_control_endpoint: False
```

Measured by applying the filter to a copy of the module and running the whole
test module:

```
17 failed, 66 passed
```

The original report claimed 5 failures because its harness redirected only the
`from ... import` line, leaving `cli_module` bound to the real module, so the
`TestMain` and `TestMainGetSessionMessages` cases never saw the patched filter.
Redirecting `import ... as cli_module` as well produced the true count.

The 17 are the 5 in `TestDiscoverSocketPaths` plus 12 in `TestMain` and
`TestMainGetSessionMessages`, which also build regular-file sockets. The cases
that create no socket at all (`test_skips_missing_sockets`, `test_no_task_folder`,
`test_ignores_non_stdout_files`) are unaffected.

So the socket fixtures must become real bound-and-listening sockets, or the filter
must be injectable so the tests can pin it. Do not weaken the filter to keep the
old fixtures passing; that would leave the defect in place.

Both were done. All 25 socket fixtures now bind and listen, and `_discover()`
accepts an injectable `probe`. Converting every fixture to a live socket made the
suite green but also made the negative control green, because no fixture was stale
any more; a dedicated `TestStaleSocketIsNotATarget` class was therefore added to
pin stale-socket rejection explicitly. Reverting the filter to existence-only now
turns exactly 5 of those tests red.

**2. The empty-result message becomes wrong.** After filtering, a folder whose
candidates are all dead yields `targets == []`, and `main()` prints:

```
[ERROR] No matching session/task stdout file found in {folder}.
```

That is false: stdout files did match, their sockets are just dead. The message
should distinguish "nothing matched" from "matched but every endpoint is dead",
because the operator's next action differs.

### Caveat worth recording

A probe can false-negative a server that is between `bind()` and `listen()`.
Measured:

```
bound, not listening -> observe_control_endpoint: False
after listen()       -> observe_control_endpoint: True
```

`create_unix_socket()` in `workspace/control_channel/transport.py:45` binds and
listens inside one function, so the window is very short, but it is not zero. A
filtered-out live session is a worse outcome than a wasted connect, so consider
whether discovery should keep a candidate whose probe failed but whose owning pid
is still alive, and let the connect decide.

## Out of scope

- The broadcast guard for an empty `--socket-path` is a separate defect, already
  fixed under `done/issue-empty-socket-path-bypasses-stop-broadcast-guard.md`.
- Recording the caller identity in control-handler logs is a core-project change,
  already implemented there.
- An explicit `--socket-path` override bypasses discovery entirely, so this
  filter does not apply to it. That is correct: an explicitly named endpoint
  should be attempted and report its own error rather than be silently dropped.
- Whether stale socket files should be reclaimed at all is a retention question
  owned by the core project's session cleanup, not by this CLI.
