# Projects under `src/`

## What this folder is

`src/` is the working root of the TopsailAI ecosystem. It holds two kinds of
entries:

- **Ordinary directories** whose source code lives in this repository, such as
  `topsailai/`.
- **Symlinks** that point at separate repositories checked out elsewhere on the
  machine.

The symlinks exist for one reason only: **management convenience**. They let a
single `src/` view show the whole ecosystem, so anyone can find every project in
one place without remembering where each repository was cloned. They carry no
build, packaging, or dependency meaning. Nothing here is vendored, merged, or
submoduled.

## Each symlink is an independent project

Every symlink below points at its own git repository, with its own history,
branches, releases, and remote. This repository does not contain their source
code; it records only the link.

| Entry under `src/` | Repository |
| --- | --- |
| `topsailai_agent_cluster` | TopsailAI-Agent-Cluster |
| `topsailai_agent_community` | TopsailAI-Agent-Community |
| `topsailai_agent_daemon` | TopsailAI-Agent-Daemon |
| `topsailai_connector` | TopsailAI-Connector |
| `topsailai_data` | TopsailAI-Data |
| `topsailai_scheduler` | TopsailAI-Scheduler |

To see where a link actually resolves on the current machine:

```sh
readlink src/topsailai_data
```

## Make changes in the project, not here

**This is the rule that matters most.**

Each project must be changed inside its own repository. Do not edit files by
walking through a symlink from this folder, and do not commit a project's
changes from this repository.

The reason is context, not ceremony. A symlink makes the file reachable from
here, but the work still belongs to the other repository. Editing through the
link mixes two projects into one working session:

- The change lands in another repository's working tree while the editor, the
  task notes, and the commit are prepared here, so the diff no longer matches
  the project it claims to describe.
- Unrelated files from the other project appear in this repository's status and
  review, which hides the real change and invites accidental commits.
- The other project's conventions, tests, and build commands are not loaded, so
  the change is made without the context that governs it.

Open the project at its own path, run its own tests, and commit there. This
folder stays a map, not a workshop.

## Why the links are absolute

The links store absolute paths, so they resolve only on a machine where the
sibling repositories are checked out at those exact locations. A fresh clone of
this repository will show them as broken links.

That is expected. The links are a local convenience for a working machine, not a
portable part of the repository. Recreate them after cloning if the aggregated
view is wanted:

```sh
ln -s /path/to/TopsailAI-Data/src/topsailai_data src/topsailai_data
```

## The one internal alias

`topsailai_agent` is different from the entries above. It is a relative link to
`topsailai` inside this same repository, kept as a compatibility alias for the
older name. It is not a separate project and needs no special handling.
