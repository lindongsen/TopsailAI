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

# Issue: Skill Loader Does Not Skip Dot-Prefixed Directories

## Symptom

A directory whose name starts with `.` and that sits directly under the skill
root silently replaces the real skill of the same basename. The loader registers
the copy inside the dot-prefixed directory first, then rejects the real directory
as a conflicting duplicate. Every file-level check still reports success: the
files exist, their sizes match, and the directory listing looks correct. Only the
loaded skill content is wrong.

This was observed on a deployment host on 2026-12-09. A backup directory
`.backup-20261209/` had been created under the skill root. All seven
`skills-dev` skills were loaded from that backup instead of from the real
directories, and `software-engineering-development-and-testing` was rejected
outright as a conflict. The host had been running skill content from 2026-11-23
for weeks while every verification reported success.

## Reproduction

The ordering that causes the failure is a property of `os.listdir`, not of any
project code:

```text
os.listdir order: ['.backup-20261209', 'real-skill']
sorted order    : ['.backup-20261209', 'real-skill']
```

`.` is ASCII 46, lower than any letter, so a dot-prefixed entry sorts first. The
loader therefore visits the backup before the real directory.

A two-directory simulation reproduces the registration outcome:

```text
scan order: ['.backup-20261209/real-skill', 'real-skill']

--- registration (skill_tool.py:381-411) ---
.backup-20261209/real-skill: registered as real-skill
real-skill: CONFLICT -> REJECTED (name="")

final g_skills: {'real-skill': '.backup-20261209/real-skill'}
```

On the affected host the two copies of the rejected skill differed:

| Copy | Size | md5 | Date |
| --- | --- | --- | --- |
| Backup | 19,791 B | `23f1e94b...` | 2026-11-23 |
| Real | 21,777 B | `b0126e32...` | 2026-12-04 |

## Root Cause

Two independent defects combine.

1. **No dot-prefix skip in either scan loop.** Both directory scans iterate
   `os.listdir` and recurse into every entry that `os.path.isdir` accepts:
   - `skill_hub/skill_repo.py:74` inside `_scan_folder()`:
     `for item in os.listdir(base_path):`
   - `skill_hub/skill_tool.py:442` inside
     `get_skill_markdown_with_subfolders()`:
     `for item in os.listdir(parent_folder):`

   A search across `skill_hub/` and `workspace/plugin_instruction/` for
   `startswith('.')` or any equivalent hidden-directory guard returns no match.
2. **First-registration-wins deduplication.** `skill_hub/skill_tool.py:381-411`
   keys loaded skills by folder basename. A later folder with the same basename
   and an identical `SKILL.md` hash returns the cached entry, which is harmless.
   A later folder with the same basename and a different hash is treated as a
   conflict: the incoming `skill_info.name` is cleared and the skill is rejected.
   Because the dot-prefixed directory is visited first, the stale copy wins and
   the current copy is discarded.

The fingerprint of this combination is: a dot-prefixed directory under the skill
root, a basename collision with a real skill, and a conflict rejection logged for
the real path.

## Impact

- Silent use of stale skill content. The agent runs instructions, references and
  scripts from an older snapshot while every file-level check passes.
- A real skill can disappear entirely when its content differs from the backup,
  because the conflict branch rejects it rather than preferring it.
- No test covers the behavior. Neither
  `tests/unit/test_topsailai_skill_hub_skill_repo.py` nor
  `tests/unit/test_topsailai_skill_hub_skill_tool.py` contains a dot-prefixed
  directory case, so the defect is neither prevented nor locked down.
- The failure is latent rather than fixed. The affected host currently has no
  `.backup-*` directory, but a plain file such as `.sync-delete.log` is harmless
  only because `os.path.isdir` filters it. Any future dot-prefixed directory
  under the skill root reproduces the defect immediately.

## Fix

Applied on 2026-12-10 as the minimal change: skip dot-prefixed entries in both
scan loops, two lines each, with no change to the deduplication logic.

- `skill_hub/skill_repo.py:75-76` inside `_scan_folder()`
- `skill_hub/skill_tool.py:443-444` inside `get_skill_markdown_with_subfolders()`

```python
for item in os.listdir(base_path):
    if item.startswith('.'):
        continue
```

This is a behavior change affecting every deployment that sets
`TOPSAILAI_PLUGIN_SKILLS`. It is safe because skill folder names follow
kebab-case and must not begin with `.`.

Scope note: this closes the dot-prefixed path only. The underlying
first-registration-wins deduplication still rejects a later same-basename folder
whose content differs, so two ordinary skill roots that contain a same-named
folder still resolve by `os.listdir` order. That is a separate defect and is not
addressed here.

## Verification

- Both scan loops confirmed to lack a dot-prefix guard by reading
  `skill_hub/skill_repo.py:60-89` and `skill_hub/skill_tool.py:431-451`.
- Deduplication semantics confirmed by reading `skill_hub/skill_tool.py:381-411`.
- Ordering confirmed by comparing `os.listdir` output with `sorted()` output on a
  two-entry directory.
- Registration outcome confirmed by a two-directory simulation, which produced
  `final g_skills: {'real-skill': '.backup-20261209/real-skill'}`.
- Absence of test coverage confirmed by searching both skill test files for
  backup and dot-prefix references, which returned no match.
- Simulation directories were removed after inspection and the deletion was
  logged.

## Regression Scope

`tests/unit/test_topsailai_skill_hub_skill_repo.py`,
`tests/unit/test_topsailai_skill_hub_skill_tool.py`,
`tests/unit/test_topsailai_skill_hub.py`,
`tests/unit/test_topsailai_workspace_plugin_instruction_skill_repo.py`,
`tests/unit/test_topsailai_tools_skill_tool.py`.

## Notes

- The immediate incident was resolved by deleting the backup directory after
  verifying that no file existed only in the backup. That removed the symptom,
  not the defect.
- A related but separate defect remains open: the caller appends
  `sub_skill_info.markdown` even after a deduplication cache hit, so a duplicated
  skill header is injected twice. The payload is a few hundred bytes and the body
  is not repeated, so it is cosmetic.
- Skill synchronization on the affected host is a manual step with no cron job,
  systemd timer or script. A dot-prefixed backup directory is therefore easy to
  create by hand and easy to forget, which is how this defect was triggered.
