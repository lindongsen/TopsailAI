---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
status: done
---

# Issue: Artifact Trust Rejects a Source Root Whose Ancestry Is Owned By Another Uid

## Symptom

`pytest tests/unit/test_topsailai_hooks` reported 368 failures, all converging on
`ArtifactValidationError("trust_rejected")`. The same files pass when the pytest
basetemp is a real directory owned by the running uid under `/root`.

## Root Cause

The rejection is the **owner check on the source root's ancestors**, not a symlink
and not the `mode & 0o022` rule.

`hooks/artifact_validation.py::_validate_directory_status()` required
`status.st_uid in (0, expected_uid)`, where `expected_uid` is `os.geteuid()`. The
process runs as root, and this host's workspace lives under a shared parent:

```text
/opt/git/ai              real dir, uid 1000, mode 0755
/opt/git/ai/lindongsen   real dir, uid 1000, mode 0755
```

Both components are non-world-writable and therefore harmless, but their owner is
uid 1000, so every artifact capture below them was rejected.

The raise site was measured by instrumenting `_validate_directory_status`, not
inferred from reading the code:

```text
deployment_script_authorization.py:125 _read_source
  <- artifact_validation.py:625 _open_absolute_file
  <- artifact_validation.py:657 _validated_ancestry
ERROR artifact trust rejected: directory owned by uid 1000, expected root or 0
```

## Measured Evidence

Walking the real ancestry with the production flags
(`O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`):

| Path | Result |
|---|---|
| `/opt/git/ai/lindongsen/TopsailAI/src/topsailai/.tmp/probe-r30` | 9 components open; `uid=1000` at `ai` and `lindongsen` |
| `/TopsailAI/src/topsailai/.tmp/probe-r30` | `OSError errno=20 (ENOTDIR)` at component `TopsailAI` |

Controlled result, same file, only the basetemp differs:

| Basetemp | Result |
|---|---|
| `.tmp/probe-r3` (foreign-owned ancestry) | 10 failed / 11 passed |
| `/root/probe_bt/run1` (root-owned, 0700) | 21 passed |

Whole directory: 368 failed / 4590 passed with a foreign-owned basetemp, and
3 failed / 4959 passed with a root-owned one.

## Resolution

The owner check is now skipped for the declared source root and its ancestors, and
kept for every component below the root. The mode check still applies to every
component, so a group- or world-writable ancestor is still rejected.

`hooks/artifact_validation.py`:

- `_validate_directory_status()` gained keyword-only `require_owner: bool = True`.
- `_root_chain_exempt_indexes(root)` returns the descriptor indexes belonging to the
  root's own ancestry.
- `validate_source_roots()`, `open_validated_source()`, `revalidate_source()`,
  `_open_absolute_file()` and `_revalidate_interpreter()` thread the exemption
  through, so admission and revalidation apply the same policy.
- `_reject(reason)` logs the exact failing rule before raising the stable
  `trust_rejected` token, so an operator no longer sees an opaque token.

`hooks/deployment_script_authorization.py`:

- `_within_roots()` returns the single matched root.
- `_read_source()` accepts it and forwards the exemption to all three ancestry
  checks.

Why this keeps the boundary: the root is operator-declared configuration, so its own
ancestry carries no attacker-controlled content. Everything below the root keeps the
full owner check, the mode check, and `O_NOFOLLOW`.

## Verification

| Check | Result |
|---|---|
| `test_hook_artifact_validation.py`, root basetemp | 25 passed |
| same file on pristine `f3cfa4ef` | 4 failed / 21 passed |
| whole hooks dir, foreign basetemp | 368 failed → 15 failed / 4943 passed |
| whole hooks dir, root-owned `0755` basetemp | **4962 passed, 0 failed** |
| failure-set diff current vs pristine | 0 new failures |

The whole Hook suite passes once the basetemp is both root-owned and traversable by
an unprivileged child. An earlier run reported 3 failures with a basetemp under
`/root`; that directory is mode `0700`, so the privilege-dropped child running as
uid 65534 could not traverse it and died with
`PermissionError: [Errno 13] Permission denied: '/root/...'` before reaching any
product code. Those 3 were an artifact of the probe's basetemp, not pre-existing
product failures, and the earlier "pre-existing" classification is withdrawn.

The 15 failures under a foreign-owned basetemp are the artifact storage root's own
ancestry, which this change deliberately does not exempt: only the declared source
root chain is exempt, and the storage root keeps the full owner check.

## Separate Confirmed Defect: Symlinked Ancestry Still Fails

A symlinked component cannot be opened at all, because
`hooks/artifact_cleanup.py::open_directory_chain()` uses `O_NOFOLLOW` and
`artifact_validation.py` converts any `OSError` into `trust_rejected`. Measured:
`/TopsailAI` is a symlink to `/github/lindongsen/TopsailAI`, and opening it with the
production flags returns `errno=20 (ENOTDIR)` at component 0.

This is **not** what blocked the unit tests, because the source root reaches the walk
already resolved. It remains a real defect for any path that is not pre-resolved,
including the production home `/root/.topsailai`, which is a symlink to
`/work/hosts/.topsailai`. `hooks/configured_bootstrap.py::_path()` decodes a manifest
root as "one normalized absolute path without filesystem resolution", so a symlinked
root is accepted at decode time and rejected at capture time. The live log shows zero
`trust_rejected` records, so the configured Hook bootstrap is not enabled on this
host and the defect is latent rather than active.

`chmod` cannot repair it: a symlink's mode is fixed at `0777` and `chmod` on a
symlink is a no-op.

## Correction To A Previous Attribution

An earlier investigation recorded these failures as "the Hook trust guard rejects the
`777`-mode ancestry of a symlink". That was wrong in mechanism. The symlink's `0777`
is never examined, because the open fails first with `ENOTDIR`, and the failing test
path contains no symlink at all. The `mode & 0o022` rule is real but applies to a
different case, the `/tmp` basetemp recorded in
`issues/done/issue-artifact-tests-reject-tmp-basetemp-ancestry.md`.

## Related Security Finding

`/opt/git/ai/lindongsen/work/hosts/.topsailai` was `uid=1000 mode=0777`, so any local
user could write into the production home. It is now `mode=700`. This is independent
of the trust guard and was reported separately rather than folded into the fix.

## Reproduction

```bash
cd /TopsailAI/src/topsailai
# fails: foreign-owned ancestry
PYTHONPATH=/TopsailAI/src/topsailai:/TopsailAI/src uv run python -m pytest \
  tests/unit/test_topsailai_hooks/test_hook_artifact_validation.py -q --color=no \
  --basetemp=/TopsailAI/src/topsailai/.tmp/probe-r1 -p no:cacheprovider
# passes: root-owned basetemp
mkdir -p /root/probe_bt && chmod 700 /root/probe_bt
PYTHONPATH=/TopsailAI/src/topsailai:/TopsailAI/src uv run python -m pytest \
  tests/unit/test_topsailai_hooks/test_hook_artifact_validation.py -q --color=no \
  --basetemp=/root/probe_bt/run1 -p no:cacheprovider
```
