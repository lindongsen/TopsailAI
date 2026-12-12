"""Build one agent exactly as a real run does and report what it sees.

Author: DawsonLin

``topsailai_agent_info`` exists for troubleshooting and testing: it constructs the
same agent object a live run constructs, then prints the model configuration, the
assembled prompt messages with token counts, the resolved tool inventory and the
loaded skill registry. Comparing this snapshot against a misbehaving live agent is
what makes a context-window, missing-skill or wrong-model problem explainable.

Two properties make the command safe to run repeatedly:

* it never creates a session, so no session record, metadata file, session stdout
  file or project-history entry is written;
* it takes no project workspace lock and never prompts for input.

The seam is ``get_ai_agent()`` rather than ``get_agent_chat()``. The chat factory
additionally consumes and clears ``TOPSAILAI_TASK`` / ``TOPSAILAI_USER_MESSAGE``,
may block on an interactive prompt, records project history, writes session
metadata, runs two cleanup passes and acquires the workspace lock. None of that is
needed to report what an agent sees, and all of it would make the command mutate
state while the operator is investigating a problem.

Every ``topsailai`` import is deliberately lazy. Importing the tool registry loads
and prints the skill registry, so a module-level import would emit text before the
command can decide whether its output must be a single JSON document.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

#: Exit categories shared with the other read-only CLI commands.
EXIT_OK = 0
EXIT_FAILURE = 1

#: Report sections a caller may select.
SECTIONS = ("agent", "model", "prompt", "tools", "skills", "hooks")

#: Substrings that mark a configuration key as secret-bearing.
_SECRET_MARKERS = ("key", "token", "secret", "password", "credential")

#: Environment variable that gates the skill-load banner printed at import time.
#:
#: The banner is closed only for ``--json``. In text mode the banner is
#: INTENTIONAL and must stay: it tells the operator which skills the agent
#: actually loaded, which is exactly the kind of fact this command exists to
#: report. Do not suppress it in text mode, do not add a flag for it, and do not
#: "unify" the gate across both modes -- doing so removes information the human
#: reviewed and chose to keep.
_SKILL_PRINT_ENV = "TOPSAILAI_SKILL_LOAD_PRINT_ENABLED"

#: Invocation directory captured before ``topsailai`` is imported.
#:
#: Importing the package chdirs to ``TOPSAILAI_HOME`` (``topsailai/__init__.py``
#: calls ``__set_work_folder``), so ``os.getcwd()`` after the import describes the
#: framework work folder, not the directory the operator ran the command in. Both
#: facts are reported separately because a relative-path problem is diagnosed from
#: the invocation directory while a framework-relative problem is diagnosed from
#: the work folder.
_INVOCATION_PWD = os.getcwd()


def _iso_now() -> str:
    """Return the current local time as an ISO 8601 string with offset."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_secret_key(name: str) -> bool:
    """Return whether a configuration key name may carry a secret value."""
    lowered = str(name).lower()
    return any(marker in lowered for marker in _SECRET_MARKERS)


def _redact_mapping(mapping: Dict[str, Any]) -> Dict[str, Any]:
    """Project a configuration mapping, replacing secret values with a marker.

    A failover route is operator-authored, so its keys are not a fixed schema. The
    filter is therefore name-based: a key that looks secret-bearing is reported as
    ``<redacted>`` when it holds a value, so the report proves configuration
    presence without ever publishing the value.
    """
    projected: Dict[str, Any] = {}
    for name, value in (mapping or {}).items():
        if str(name).startswith("_"):
            # Internal handles such as ``_model`` are SDK objects, not config.
            continue
        if _is_secret_key(name):
            projected[name] = "<redacted>" if value else ""
            continue
        projected[name] = value
    return projected


def _safe_call(func, default=None):
    """Call *func* and return *default* when it raises.

    The report is diagnostic, so one unavailable attribute must degrade to a
    missing value instead of aborting the whole document.
    """
    try:
        return func()
    except Exception:
        return default


def _count_tokens(text: str) -> int:
    """Count tokens with the framework's own counter, degrading to an estimate."""
    if not text:
        return 0
    from topsailai.context.token import count_tokens

    return count_tokens(text)


def _collect_agent_section(agent) -> Dict[str, Any]:
    """Describe the agent identity and its context thresholds."""
    threshold = getattr(agent, "threshold_ctx_history", None)
    threshold_data: Dict[str, Any] = {}
    if threshold is not None:
        threshold_data = {
            "token_max": getattr(threshold, "token_max", None),
            "token_ratio": getattr(threshold, "token_ratio", None),
            "slim_len": getattr(threshold, "slim_len", None),
            "uncached_token_max": getattr(threshold, "uncached_token_max", None),
        }
    return {
        "agent_name": getattr(agent, "agent_name", ""),
        "agent_type": getattr(agent, "agent_type", ""),
        "agent_role": getattr(agent, "agent_role", ""),
        "threshold": threshold_data,
    }


def _collect_model_section(agent) -> Dict[str, Any]:
    """Describe the resolved model configuration without publishing any secret."""
    model = getattr(agent, "llm_model", None)
    if model is None:
        return {"available": False}

    model_config = getattr(model, "model_config", {}) or {}
    api_base = model_config.get("api_base") or _safe_call(
        lambda: model.get_api_base(), ""
    )
    api_key = model_config.get("api_key") or _safe_call(
        lambda: model.get_api_key(), ""
    )
    failover = [
        _redact_mapping(route) for route in (getattr(model, "models", None) or [])
    ]
    return {
        "available": True,
        "model_name": getattr(model, "model_name", ""),
        "provider": getattr(model, "provider", ""),
        "api_base": api_base or "",
        "api_key_configured": bool(api_key),
        "models_count": len(getattr(model, "models", None) or []),
        "failover_routes": failover,
        "max_tokens": getattr(model, "max_tokens", None),
        "temperature": getattr(model, "temperature", None),
        "top_p": getattr(model, "top_p", None),
        "frequency_penalty": getattr(model, "frequency_penalty", None),
    }


def _collect_prompt_section(agent, include_content: bool) -> Dict[str, Any]:
    """Describe the assembled prompt messages with character and token counts.

    The tool prompt is where the tool schemas and the skill registry actually live,
    so its size is the number that explains a context-window problem. Reporting the
    message list rather than only the prompt strings keeps the order the model
    receives.
    """
    messages = list(getattr(agent, "messages", None) or [])
    records: List[Dict[str, Any]] = []
    total_chars = 0
    total_tokens = 0
    for index, message in enumerate(messages):
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        chars = len(content)
        tokens = _count_tokens(content)
        total_chars += chars
        total_tokens += tokens
        record: Dict[str, Any] = {
            "index": index,
            "role": message.get("role", ""),
            "chars": chars,
            "tokens": tokens,
        }
        if include_content:
            record["content"] = content
        records.append(record)

    tool_prompt = getattr(agent, "tool_prompt", "") or ""
    tool_prompt_raw = getattr(agent, "tool_prompt_raw", "") or ""
    return {
        "message_count": len(records),
        "total_chars": total_chars,
        "total_tokens": total_tokens,
        "messages": records,
        "system_prompt_chars": len(getattr(agent, "system_prompt", "") or ""),
        "tool_prompt_chars": len(tool_prompt),
        "tool_prompt_raw_chars": len(tool_prompt_raw),
        "tool_prompt_generated_chars": max(0, len(tool_prompt) - len(tool_prompt_raw)),
        "skill_registry_in_tool_prompt": "Skill Registry" in tool_prompt,
    }


def _collect_tools_section(agent) -> Dict[str, Any]:
    """Describe the resolved tool inventory."""
    tools = getattr(agent, "available_tools", None) or {}
    names = sorted(tools.keys())
    return {"count": len(names), "names": names}


def _collect_skills_section() -> Dict[str, Any]:
    """Describe the loaded skill registry."""
    from topsailai.skill_hub import skill_tool

    skills = list(skill_tool.get_skills_from_cache() or [])
    items = []
    for skill in skills:
        description = getattr(skill, "description", "") or ""
        items.append(
            {
                "name": getattr(skill, "name", ""),
                "folder": str(getattr(skill, "folder", "")),
                "description_chars": len(description),
            }
        )
    items.sort(key=lambda item: item["name"])
    return {"count": len(items), "items": items}


def _collect_hooks_section(agent) -> Dict[str, Any]:
    """Describe the hooks and history managers attached to the agent."""
    ctx_history = [
        type(manager).__name__
        for manager in (getattr(agent, "hooks_ctx_history", None) or [])
    ]
    return {
        "ctx_history_managers": ctx_history,
        "after_init_prompt_count": len(
            getattr(agent, "hooks_after_init_prompt", None) or []
        ),
        "pre_chat_count": len(getattr(agent, "hooks_pre_chat", None) or []),
    }


def _collect_workspace_section() -> Dict[str, Any]:
    """Describe the environment the agent was built in."""
    from cli_topsailai.paths import get_topsailai_home

    return {
        "topsailai_home": get_topsailai_home(),
        "project_workspace": os.getenv("TOPSAILAI_PROJECT_WORKSPACE", ""),
        "invocation_pwd": _INVOCATION_PWD,
        "work_folder": os.getcwd(),
        "agent_type_env": os.getenv("TOPSAILAI_AGENT_TYPE", ""),
        "agent_role_env": os.getenv("TOPSAILAI_AGENT_ROLE", ""),
        "agent_name_env": os.getenv("TOPSAILAI_AGENT_NAME", ""),
    }


def build_report(
    *,
    agent_type: Optional[str] = None,
    agent_role: Optional[str] = None,
    agent_name: Optional[str] = None,
    include_prompt_content: bool = False,
) -> Dict[str, Any]:
    """Build the agent and return the complete diagnostic report.

    The agent is always closed, because ``close()`` releases pooled model leases
    and stops the state visualizer thread; leaving it open would leak both for the
    lifetime of the process.

    Args:
        agent_type: Explicit agent type; defaults to the environment.
        agent_role: Explicit agent role; defaults to the environment.
        agent_name: Explicit agent name; defaults to the environment.
        include_prompt_content: Include full prompt text in the prompt section.

    Returns:
        dict: The report document.

    Raises:
        Exception: Whatever agent construction raises, so the caller can report a
            clear message instead of a partial document.
    """
    from topsailai.workspace.agent_shell import get_ai_agent

    captured = io.StringIO()
    agent = None
    try:
        # Construction prints the agent banner and, on first import, the skill-load
        # banner. Both are captured so the report can show them without corrupting
        # a JSON document.
        with contextlib.redirect_stdout(captured):
            agent = get_ai_agent(
                agent_type=agent_type,
                agent_role=agent_role,
                agent_name=agent_name,
            )
            report: Dict[str, Any] = {
                "generated_at": _iso_now(),
                "pid": os.getpid(),
                "session_id": "",
                "workspace": _collect_workspace_section(),
                "agent": _collect_agent_section(agent),
                "model": _collect_model_section(agent),
                "prompt": _collect_prompt_section(agent, include_prompt_content),
                "tools": _collect_tools_section(agent),
                "skills": _collect_skills_section(),
                "hooks": _collect_hooks_section(agent),
            }
    finally:
        if agent is not None:
            with contextlib.redirect_stdout(captured):
                _safe_call(agent.close)

    report["startup_output"] = captured.getvalue()
    return report


def _format_scalar(value: Any) -> str:
    """Render one scalar for the text report."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _render_agent(report: Dict[str, Any]) -> List[str]:
    """Render the agent section."""
    agent = report["agent"]
    threshold = agent.get("threshold") or {}
    lines = [
        "## Agent",
        f"  agent_name: {_format_scalar(agent.get('agent_name'))}",
        f"  agent_type: {_format_scalar(agent.get('agent_type'))}",
        f"  agent_role: {_format_scalar(agent.get('agent_role'))}",
        f"  session_id: (none)",
    ]
    if threshold:
        lines.append(
            "  threshold: "
            + ", ".join(f"{key}={_format_scalar(value)}" for key, value in threshold.items())
        )
    return lines


def _render_model(report: Dict[str, Any]) -> List[str]:
    """Render the model section."""
    model = report["model"]
    if not model.get("available"):
        return ["## Model", "  (unavailable)"]
    lines = [
        "## Model",
        f"  model_name: {_format_scalar(model.get('model_name'))}",
        f"  provider: {_format_scalar(model.get('provider'))}",
        f"  api_base: {_format_scalar(model.get('api_base'))}",
        f"  api_key_configured: {_format_scalar(model.get('api_key_configured'))}",
        f"  models_count: {_format_scalar(model.get('models_count'))}",
        f"  max_tokens: {_format_scalar(model.get('max_tokens'))}",
        f"  temperature: {_format_scalar(model.get('temperature'))}",
        f"  top_p: {_format_scalar(model.get('top_p'))}",
        f"  frequency_penalty: {_format_scalar(model.get('frequency_penalty'))}",
    ]
    for index, route in enumerate(model.get("failover_routes") or []):
        rendered = ", ".join(f"{key}={_format_scalar(value)}" for key, value in route.items())
        lines.append(f"  failover[{index}]: {rendered}")
    return lines


def _render_prompt(report: Dict[str, Any]) -> List[str]:
    """Render the prompt section."""
    prompt = report["prompt"]
    lines = [
        "## Prompt",
        f"  messages: {prompt['message_count']}",
        f"  total_chars: {prompt['total_chars']}",
        f"  total_tokens: {prompt['total_tokens']}",
        f"  system_prompt_chars: {prompt['system_prompt_chars']}",
        f"  tool_prompt_chars: {prompt['tool_prompt_chars']}",
        f"  tool_prompt_raw_chars: {prompt['tool_prompt_raw_chars']}",
        f"  tool_prompt_generated_chars: {prompt['tool_prompt_generated_chars']}",
        "  skill_registry_in_tool_prompt: "
        + _format_scalar(prompt["skill_registry_in_tool_prompt"]),
    ]
    for message in prompt["messages"]:
        lines.append(
            f"  msg[{message['index']}] role={message['role']} "
            f"chars={message['chars']} tokens={message['tokens']}"
        )
        if "content" in message:
            lines.append("    ---8<---")
            for content_line in message["content"].splitlines():
                lines.append(f"    {content_line}")
            lines.append("    --->8---")
    return lines


def _render_tools(report: Dict[str, Any]) -> List[str]:
    """Render the tools section."""
    tools = report["tools"]
    lines = ["## Tools", f"  count: {tools['count']}"]
    lines.extend(f"  - {name}" for name in tools["names"])
    return lines


def _render_skills(report: Dict[str, Any]) -> List[str]:
    """Render the skills section."""
    skills = report["skills"]
    lines = ["## Skills", f"  count: {skills['count']}"]
    for item in skills["items"]:
        lines.append(
            f"  - {item['name']}  folder={item['folder']}  "
            f"description_chars={item['description_chars']}"
        )
    return lines


def _render_hooks(report: Dict[str, Any]) -> List[str]:
    """Render the hooks section."""
    hooks = report["hooks"]
    lines = [
        "## Hooks",
        "  ctx_history_managers: "
        + (", ".join(hooks["ctx_history_managers"]) or "-"),
        f"  after_init_prompt_count: {hooks['after_init_prompt_count']}",
        f"  pre_chat_count: {hooks['pre_chat_count']}",
    ]
    return lines


_RENDERERS = {
    "agent": _render_agent,
    "model": _render_model,
    "prompt": _render_prompt,
    "tools": _render_tools,
    "skills": _render_skills,
    "hooks": _render_hooks,
}


def render_text(report: Dict[str, Any], sections: List[str], verbose: bool) -> str:
    """Render the report as human-readable text."""
    workspace = report["workspace"]
    lines = [
        "# Agent info",
        f"  generated_at: {report['generated_at']}",
        f"  pid: {report['pid']}",
        f"  topsailai_home: {workspace['topsailai_home']}",
        f"  project_workspace: {_format_scalar(workspace['project_workspace'])}",
        f"  invocation_pwd: {workspace['invocation_pwd']}",
        f"  work_folder: {workspace['work_folder']}",
        "",
    ]
    for section in sections:
        lines.extend(_RENDERERS[section](report))
        lines.append("")
    if verbose and report.get("startup_output"):
        lines.append("## Startup output")
        lines.extend(f"  {line}" for line in report["startup_output"].splitlines())
        lines.append("")
    return "\n".join(lines).rstrip("\n")


def select_sections(requested: Optional[str]) -> List[str]:
    """Resolve the requested section selection into an ordered section list."""
    if not requested or requested == "all":
        return list(SECTIONS)
    return [requested]


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="topsailai_agent_info",
        description=(
            "Build the agent exactly as a real run does, without a session, and "
            "print the model configuration, assembled prompt messages with token "
            "counts, resolved tools and loaded skills."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print one JSON document instead of text.",
    )
    parser.add_argument(
        "--section",
        choices=("all",) + SECTIONS,
        default="all",
        help="Report only one section (default: all).",
    )
    parser.add_argument(
        "--prompt",
        action="store_true",
        help="Include the full prompt text of every message (large).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Also print the output captured while the agent was built.",
    )
    parser.add_argument(
        "--agent-type",
        default=None,
        help="Explicit agent type; defaults to TOPSAILAI_AGENT_TYPE.",
    )
    parser.add_argument(
        "--agent-role",
        default=None,
        help="Explicit agent role; defaults to TOPSAILAI_AGENT_ROLE.",
    )
    parser.add_argument(
        "--agent-name",
        default=None,
        help="Explicit agent name; defaults to TOPSAILAI_AGENT_NAME.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point for the agent-info CLI."""
    args = parse_args(argv)

    # A JSON document must be the only thing on stdout. Importing the tool registry
    # prints the skill-load banner, so the gate is closed before any import runs.
    #
    # This branch is deliberately JSON-only. In text mode the banner is intentional
    # and must NOT be gated: it reports which skills the agent really loaded, which
    # is information this command exists to surface. Never move this assignment out
    # of the ``if``, and never add a text-mode suppression flag.
    if args.json:
        os.environ[_SKILL_PRINT_ENV] = "0"

    try:
        report = build_report(
            agent_type=args.agent_type,
            agent_role=args.agent_role,
            agent_name=args.agent_name,
            include_prompt_content=args.prompt,
        )
    except Exception as error:  # noqa: BLE001 - reported, never swallowed
        print(
            f"Error: failed to build the agent: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        print(
            "Check TOPSAILAI_MODEL_SETTINGS, OPENAI_API_KEY and OPENAI_API_BASE.",
            file=sys.stderr,
        )
        return EXIT_FAILURE

    sections = select_sections(args.section)
    if args.json:
        document = {
            "generated_at": report["generated_at"],
            "pid": report["pid"],
            "session_id": report["session_id"],
            "workspace": report["workspace"],
        }
        for section in sections:
            document[section] = report[section]
        document["startup_output"] = report["startup_output"]
        print(json.dumps(document, ensure_ascii=False, indent=2))
        return EXIT_OK

    print(render_text(report, sections, args.verbose))
    return EXIT_OK
