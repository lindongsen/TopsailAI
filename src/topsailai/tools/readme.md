# AI Agent Tools

These tools will be called by the AI agent.

## Available Tools

| Module | Tool Name | Purpose |
|--------|-----------|---------|
| `cmd_tool.py` | `exec_cmd` | Execute arbitrary shell commands |
| `file_tool.py` | `read_file`, `write_file`, `append_file`, `check_files_existing`, `mkdirs`, `overwrite_lines_in_file`, `insert_content_to_file`, `list_dirs`, `read_files` | File and directory operations |
| `jev_tool.py` | `evaluate` | Evaluate typed JEV questions against bounded Agent2LLM user, assistant, and paired tool context while excluding system messages. |
| `self_tool.py` | `get_self_info` | Report the agent's own runtime identity and work details by reading its session metadata file, including absolute paths of related session files. |

## External Plugin Tools

A tool module does not have to live in this folder. `TOPSAILAI_PLUGIN_TOOLS` points at one or more
external plugin roots, and each root's direct child modules that export `TOOLS` are registered
alongside the built-in tools.

A plugin root is imported as a Python package whose name is the **folder name**, so the folder name
must not already resolve to another package or module. A colliding name loads nothing and reports
nothing, which is the one failure in this area that produces no error.

The full contract — folder rules, the folder-name constraint and how to diagnose a missing plugin
tool, `FLAG_TOOL_ENABLED` and allowlist interaction, the `{module}-{function}` naming rule, and a
worked example — lives in
[docs/cookbook/tool/External_Custom_Tools.md](../docs/cookbook/tool/External_Custom_Tools.md).

## Variables & Functions

- TOOLS: required, dict, func_name=func_call
- TOOLS_INFO: optional, dict, func_name={openai_tool_spec}; -> Do not set it unless necessary! (Only `cmd_tool.py` sets it today; runtime string-first tolerance is mandatory regardless. A schema declared inside a package under `tools/` is adopted automatically under the registered tool key.)
- PROMPT: optional, str, tool prompt; -> The usage of the tool should be included in the corresponding function comments, not here!
- OBSERVATION: optional, str, content appended once to the first user observation message for enabled tools.
- FLAG_TOOL_ENABLED: optional, bool, default True
- reload(): optional, callable function to reload sth.

## Prompt vs. Function Docstring

When a tool registers a function in `TOOLS`, its function `__doc__`, module-level `PROMPT`, and module-level `OBSERVATION` serve distinct purposes:

- Put **capability overviews, catalogs, and role lists** in the module-level `PROMPT` for the system prompt.
  - Example: `subagent_tool.py` loads `{role_name}.member` role files and appends the discovered role catalog to `PROMPT`. The catalog has two parts:
    - `## Available Subagent Roles` lists the discovered role names.
    - `## Subagent Role Details` contains each role's full `{role}.member` content wrapped in a fenced code block (e.g. ```text ... ```). Wrapping prevents markdown in the role file from interfering with the main tool prompt's own markdown structure.
- Put shared startup context such as Skill and Memory catalogs in the module-level `PROMPT`. Nested Manager and Subagent instances each build tool context; putting this shared content in `OBSERVATION` can copy it into inherited user messages and consume tokens twice.
- Keep the generic `OBSERVATION` mechanism for one-time or runtime context that intentionally belongs in a user-role message; moving shared startup content does not disable that mechanism.
- Use the function `__doc__` for **function-specific documentation**: signature, parameters, return value, and usage examples.
  - Example: `subagent_tool.py` keeps `call_assistant.__doc__` focused on the `role` parameter, explaining that a matching `{role}.member` file will prefix the message with `@{role}:` and inject the role definition into the sub-agent system prompt.
- Treat the docstring of every function registered in `TOOLS` as an LLM-facing interface contract. Every such docstring MUST have corresponding unit-test coverage. Docstrings of internal helper functions not registered in `TOOLS` do not require unit-test coverage.
- Function docstrings become factual instructions visible to the LLM, so write them to system-prompt standards: concise, unambiguous, easy to understand, and directly actionable, without implementation details, parsing narratives, or verbose explanations.

Do not duplicate the same catalog or overview in both places.

### Never Repeat the Function Docstring in `PROMPT`

A function registered in `TOOLS` already exposes its `__doc__` to the LLM: `get_tool_prompt()` and `get_tools_for_chat()` both read `TOOLS[name].__doc__` directly. The docstring is therefore the single source of truth for that function's signature, parameters, return value, and per-argument rules.

`PROMPT` MUST NOT restate any of it. Restating creates two copies of the same rule that drift apart, and the LLM then receives the same instruction twice in one system prompt, which wastes tokens and invites contradictions.

- **Docstring owns** everything about one function: parameter meaning, defaults, accepted and rejected values, return shape, and usage examples.
- **`PROMPT` owns** only what no single docstring can express: cross-tool routing ("read before you write"), mandatory workflow ordering, capability catalogs, and role lists.
- When a rule applies to exactly one function, put it in that function's docstring and delete it from `PROMPT`. When a rule spans several tools, keep it in `PROMPT` and do not copy it into each docstring.
- Before adding a line to `PROMPT`, check whether the owning docstring already states it. If it does, the `PROMPT` line is a duplicate and must be removed instead of added.
- A `PROMPT` section that only paraphrases docstrings is a defect, not extra safety: the docstring is what the LLM actually receives, so a stale `PROMPT` copy can contradict the live contract.

Reference: `tools/file_tool.py` keeps only `## Mandatory Tool Mapping` and `## Requirements for overwrite_lines_in_file` in `PROMPT`, because both span multiple tools; every per-argument rule lives in `read_file_lines()` and `overwrite_code_block()` docstrings.

## Utility Placement

Public/common methods closely related to tools in general belong in `base/`; public methods related to a specific tool belong in `{tool}_utils/`.

## Tool Parameter Types Must Assume String-Typed LLM Output

LLM response content is non-deterministic, so a tool must never assume that an argument arrives with the type it was declared with.

### Rule

Design tool parameters **string-first**. When a parameter is declared as `int`/`float`, convert it at runtime; when it is declared as `list`/`dict`, try `json.loads` first, because the LLM may well have serialized the container into a string.

### Why

- When `TOOLS_INFO` omits type information, the provider stringifies every argument before the call reaches us.
- Even with complete type information, the LLM still returns quoted numbers, values with surrounding whitespace, or JSON text for containers.
- Pushing type discrimination onto the caller means a malformed argument gets disguised as a business status, which makes the real failure invisible.

### Required practice

- Prefer `string` for parameter design; if a string can express the intent, do not use a container or numeric type.
- Numeric parameters: parse actively (strip whitespace, accept scientific notation), and always apply a **finite-value check** (reject `NaN` and `±inf`); preserve existing boundary semantics such as the meaning of `<= 0`.
- Boolean-semantics parameters: this project uses **integer (`1` = true, `0` = false)**, with `int()` applied to string input. Do not reintroduce a truthy/falsy string set (explicitly rejected by the human).
- Container parameters: attempt `json.loads` first; only treat the argument as invalid when parsing fails.
- On conversion failure, return a **machine-readable parameter-error status** (in this project: `invalid_request` plus a `reason` field). Never reuse a business/environment status such as `unavailable` for a bad argument.
- Keep the parameter-parsing path deliberately separate from the environment-variable path: env values may keep using `utils/env_tool.py::is_true()`, while parameters must not reuse that truthy set.

### Reference implementation

`tools/human_tool.py` - `_resolve_options()`, `_validate_request()`, `_resolve_timeout_seconds()`.
See `issues/done/issue-human-decision-input-source-detection-false-negative.md` for the full decision history.

### Known deviation

None. `ask_decision` accepts `options` as a JSON-array string (`_resolve_options()` parses it at runtime), so the tool now fully follows this principle.

## Tolerate Cosmetic Arguments on Reads, Reject Them on Destructive Writes

LLM argument mistakes are routine, so tolerance is a design decision, not a defect. The correct amount of tolerance depends on what a wrong value can destroy.

### Rule

- **Read-only tools coerce.** A cosmetic argument mistake must still produce a useful result. `read_file_lines(path, 0)` reads from the first line instead of failing, because a non-positive `start_num` can only mean "start from the beginning".
- **Destructive tools reject.** A write that can destroy data must fail loudly and let the LLM retry with a corrected argument. `overwrite_lines_in_file(path, 0, 0, content)` raises `Invalid start_num: 0. Must be >= 1.` and leaves the file untouched, because coercing `0` to `1` would silently rewrite the first line of a file the caller never intended to touch.
- **Never trade a safety guard for consistency.** Read and write tools may legitimately disagree on the same argument value. Reading extra lines is harmless; deleting the file tail is not.

### Why

- A read that fails on a cosmetic mistake costs a full extra LLM round trip and often produces a worse answer than the tolerant path.
- A write that silently coerces a wrong line number corrupts data with no error signal, and the caller cannot detect the damage afterwards.
- The asymmetry is intentional and must be documented per tool, so a future reader does not "unify" the two behaviours and remove the guard.

### Required practice

- Coerce only when every possible interpretation of the wrong value leads to the same harmless outcome. `start_num <= 0` always means "the first line", so coercion is unambiguous.
- Reject when a wrong value has a plausible destructive interpretation. `start_num = 0` on a write could mean "line 1" or "the whole file"; guessing is unacceptable.
- State the tolerance explicitly in the function docstring, including which values are coerced and which are rejected. Do not repeat it in the module `PROMPT`; see "Never Repeat the Function Docstring in `PROMPT`".
- Cover both directions with tests: a read test asserting the coerced result, and a write test asserting the rejection plus an unchanged file.

### Reference implementation

`tools/file_tool_utils/file_read_line.py` - `read_file_lines()` coerces a non-positive `start_num` to `1`.
`tools/file_tool_utils/file_write_code_block.py` - `overwrite_code_block()` raises on `start_num < 1`.
The per-tool argument table lives in those two docstrings; `tools/file_tool.py` `PROMPT` only states that the two tools differ and why.

## Keep LLM-Mistake Compatibility Parameters Out of the Docstring

Some parameters exist only to absorb a specific mistake the LLM is known to make. They are not part of the tool's intended interface, and documenting them turns a private safety net into a public feature.

### Rule

- A parameter that exists only to absorb an LLM mistake MUST NOT appear in the function docstring.
- Document it in a code comment at the exact branch that handles it, stating which mistake it absorbs and what the call is forwarded to.
- A parameter that is a genuine part of the interface MUST be documented, even when it is rarely used.

### Why

- The docstring is the LLM-facing contract. A documented compatibility parameter invites the model to use it deliberately, which converts a rare accident into a normal calling pattern and multiplies the paths that must stay correct.
- A compatibility branch is usually narrow: it fires only when the other arguments keep their defaults. Once the LLM treats it as a supported option, it will combine it with non-default arguments, and the branch silently stops matching.
- The comment keeps the knowledge where a maintainer needs it, without spending prompt tokens or advertising the shortcut.

### How to tell the two apart

Ask whether a correct caller would ever pass the parameter on purpose.

- If yes, it is interface: document it. Example: `cmd_tool.exec_cmd(cwd=...)` is declared in `TOOLS_INFO` and a caller legitimately chooses a working directory, so it belongs in the docstring.
- If no, it is mistake absorption: comment it. Example: `file_tool.read_file(files=...)` exists only because the model sometimes passes `files=[...]` to `read_file` instead of calling `read_files`; a correct caller never does that, so the docstring stays silent and the branch carries the explanation.

### Required practice

- Keep the compatibility branch narrow and explicit: require the other arguments to hold their defaults, so the shortcut cannot hijack a legitimate call.
- Never let a compatibility parameter change the meaning of a documented parameter.
- When a compatibility parameter is removed, delete its comment with it; a comment describing a branch that no longer exists is worse than no comment.

### Reference implementation

`tools/file_tool.py` - `read_file()` keeps `files` undocumented and explains it in a comment above the forwarding branch.
