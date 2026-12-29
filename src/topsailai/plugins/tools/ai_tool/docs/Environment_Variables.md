---
maintainer: AI
author: DawsonLin
workspace: <plugin-workspace>
ProjectFolder: <plugin-workspace>
ProjectCode: TOPSAILAI_AI_TOOL
programming_language: python
---

# Environment Variables

This document lists environment variables read by the `ai_tool` plugin. Variables
inherited from TopsailAI core are identified separately.

## Plugin Configuration

| Variable | Default | Valid values | Description |
|---|---:|---|---|
| `TOPSAILAI_CLI_PATH` | `""` | Absolute path to the `topsailai` entry point | Overrides the entry point the plugin runs. Unset or empty means the `topsailai` command on `PATH` is used. Set it when the product's bin directory is not on `PATH`. |

## Inherited TopsailAI Configuration

These are core TopsailAI variables that decide whether the plugin is loaded and which
of its tools are offered. Their authoritative definitions belong to TopsailAI core
documentation.

| Variable | Default | Valid values | Plugin use |
|---|---:|---|---|
| `TOPSAILAI_PLUGIN_TOOLS` | `""` | Plugin directory paths separated by `;` | Must name this workspace's `plugin_ai_tool` folder, because the loader scans direct child modules of the path it is given. |
| `TOPSAILAI_ENABLED_TOOLS` | `""` | Tool-name list separated by `;` | The module sets `FLAG_TOOL_ENABLED = False`, so it is disabled by default and must be granted explicitly by listing the module name `ai_tool`. A trailing `+` does not pick it up. |
| `TOPSAILAI_DISABLED_TOOLS` | `""` | Tool-name list separated by `;` | Listing `ai_tool` removes the plugin's tools even when it is enabled. |

## Runtime Variables Produced for the CLI Child

These variables are set by the plugin for the child process it spawns and are not
operator configuration for this plugin.

| Variable | Value source | Purpose |
|---|---|---|
| `PYTHONPATH` | The entry point's sibling `cli` directory, prepended to the inherited value | Added only when that directory holds the CLI bootstrap module, so a compiled entry can import its sibling bootstrap. An unrelated override path is left untouched. |
