---
maintainer: AI
workspace: /TopsailAI/src/topsailai
ProjectFolder: /TopsailAI/src/topsailai
ProjectRootFolder: /TopsailAI
ProjectCode: TOPSAILAI
programming_language: python
author: DawsonLin
status: fixed
---

# Issue: `TOPSAILAI_PROMPT_EXTRA_TOOLS` Crashed Agent Startup When Set

The variable was named `TOPSAILAI_EXTRA_TOOLS` when this issue was filed. It was
renamed to `TOPSAILAI_PROMPT_EXTRA_TOOLS` in the same change that fixed the
defect, because the old name read as a tool-selection switch while the variable
only contributes prompt text.

## Symptom

Setting the variable to any non-empty value raised
`AttributeError: 'list' object has no attribute 'split'` while the tool prompt was
being generated. The exception was not caught, so it aborted agent startup.

Measured on the tree before the fix:

```
TOPSAILAI_EXTRA_TOOLS="<abs path>/t.md"
  generate_prompt_by_tools(['cmd_tool-exec_cmd'])
  -> CRASH: AttributeError 'list' object has no attribute 'split'

TOPSAILAI_EXTRA_TOOLS unset
  generate_prompt_by_tools(['cmd_tool-exec_cmd'])
  -> OK len= 836
```

The empty-value case was safe: `""` returns `''` because `get_list_str` returns
the empty string and the `if extra_tools:` guard is false.

## Root Cause

`prompt_hub/prompt_tool.py::get_extra_tools()` read the variable through
`EnvReaderInstance.get_list_str(..., separator='')`, which returns a `list[str]`,
and then called `.split(';')` on that list:

```python
extra_tools = env_tool.EnvReaderInstance.get_list_str("TOPSAILAI_EXTRA_TOOLS", separator='') or \
    env_tool.EnvReaderInstance.get_list_str("EXTRA_TOOLS", separator='')
if extra_tools:
    # split by ';'
    extra_tools = extra_tools.split(';')
```

`get_list_str` already splits on `;` when `separator` is empty
(`env_var.replace(',', ';').split(';')`), so the extra `.split(';')` was both
redundant and wrong. The line was written when the reader was `os.getenv()`,
which returns a string; commit `d5a929d42` replaced the reader with
`get_list_str` and left the `.split(';')` in place.

## Detection Gap

`tests/unit/test_topsailai_prompt_hub_prompt_tool.py::test_get_extra_tools_with_tools`
mocked the reader with a **string**:

```python
mock_env_reader.get_list_str.return_value = "tool1.md;tool2.md"
```

The real function returns a `list[str]`, so the mock encoded a return type the
production code never produces. The test therefore exercised the `.split(';')`
branch successfully and passed, while every real non-empty configuration crashed.
The whole file reported 57 passed. The same string-typed double existed in
`test_topsailai_prompt_hub_prompt_hub.py` at two call sites.

## Impact

Any deployment that advertised an externally implemented tool through this
variable could not start. The feature is documented in
`docs/Environment_Variables.md`, `env_template`, and
`features/feature-plugin-mechanisms.md`, so the documented configuration was
unusable.

## Reproduction

```bash
cd /TopsailAI/src/topsailai
printf '# remote tool doc\n' > /tmp/t.md
PYTHONPATH=/TopsailAI/src TOPSAILAI_PROMPT_EXTRA_TOOLS="/tmp/t.md" \
  python -c "from topsailai.prompt_hub.prompt_tool import generate_prompt_by_tools; \
             print(generate_prompt_by_tools(['cmd_tool-exec_cmd']))"
```

## Resolution

1. Removed the redundant `.split(';')` so the list is iterated directly, keeping
   the existing strip / empty / non-existent-file guards.
2. Renamed the primary variable to `TOPSAILAI_PROMPT_EXTRA_TOOLS` and kept the
   legacy `EXTRA_TOOLS` name as a fallback, matching the alias pattern already
   used by `ENABLED_TOOLS`, `DISABLED_TOOLS`, and `PLUGIN_TOOLS`.
3. Repaired the three string-typed test doubles so they return `list[str]`.
4. Added three tests that drive the real `get_list_str` through a real
   environment value with no mock: a two-file value, the legacy name, and a
   blank value. These are the tests that would have caught the original defect.

Verified after the fix: the same `generate_prompt_by_tools` call returns
`OK len= 934` with the `# Extra Tools Start` block present, and the new tests
fail on pristine `4717137c` with the original `AttributeError` while passing on
the fixed tree.
