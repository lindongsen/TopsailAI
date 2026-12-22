'''
  Author: DawsonLin
  Email: lin_dongsen@126.com
  Created: 2026-03-25
  Purpose:
'''

import os

from topsailai.logger import logger
from topsailai.utils import (
    env_tool,
    json_tool,
)
from topsailai.utils.print_tool import print_info, print_warning
from topsailai.prompt_hub.prompt_tool import get_observation_by_tools
from topsailai.workspace.folder_constants import FOLDER_ROOT
from topsailai.workspace.plugin_instruction.base import arguments
from topsailai.workspace.plugin_instruction.base.cache import get_ai_agent

# Path to the user-defined model registry (JSON Lines).
FILE_MODELS_REGISTRY = os.path.join(FOLDER_ROOT, ".models.jsonl")


def _load_models_registry() -> dict:
    """
    Load the user-defined model registry from ${TOPSAILAI_HOME}/.models.jsonl.

    Returns:
        dict: Mapping from model name to model configuration dict.
    """
    registry = {}
    if not os.path.exists(FILE_MODELS_REGISTRY):
        return registry

    try:
        with open(FILE_MODELS_REGISTRY, encoding="utf-8") as fd:
            for line in fd:
                line = line.strip()
                if not line:
                    continue
                try:
                    config = json_tool.safe_json_load(line)
                except Exception:
                    print_warning(f"Invalid JSON line in {FILE_MODELS_REGISTRY}: {line}")
                    continue
                if not isinstance(config, dict):
                    continue
                name = config.get("name")
                if not name:
                    continue
                registry[name] = config
    except Exception as e:
        print_warning(f"Failed to load models registry from {FILE_MODELS_REGISTRY}: {e}")

    return registry


def _sync_session_meta_model_name(model_name: str) -> None:
    """Project the applied model name onto the current session metadata file.

    The metadata file records ``model_name`` once at session creation, so a
    later model switch must refresh it. This mirrors the best-effort metadata
    projection used by ``ctx_manager.update_session_name``: the session
    identifier comes from the ambient environment, and any failure is logged
    without interrupting the instruction flow.

    Args:
        model_name (str): The model name that was just applied.
    """
    try:
        from topsailai.workspace.session_meta import update_session_meta_field

        update_session_meta_field("model_name", model_name)
    except Exception:
        logger.warning(
            "model_name metadata sync failed: model_name=%s", model_name,
            exc_info=True,
        )


def _apply_model_config(agent, config: dict, details: dict | None = None) -> str:
    """Apply one model configuration without exposing partial client state.

    A connection change acquires its replacement before publishing any model
    fields. The concrete model then releases only its own leases; the shared
    process-global SDK client remains available to every other model owner.

    Args:
        agent: The current agent instance.
        config (dict): Model configuration containing model, endpoint,
            credentials, and environment.
        details (dict | None): Optional out-mapping filled with the resolved
            transition facts (`previous_model`, `applied_model`,
            `previous_api_base`, `applied_api_base`, `connection_changed`).
            Callers that only need the text summary pass nothing.

    Returns:
        str: Human-readable summary of the applied changes.
    """
    llm_model = agent.runtime.llm_model
    old_model_name = llm_model.model_name
    old_api_base = (
        getattr(llm_model.model_config, "api_base", "")
        or llm_model.model_config.get("api_base", "")
        or os.getenv("OPENAI_API_BASE", "https://api.openai.com/v1")
    )
    old_api_key = (
        getattr(llm_model.model_config, "api_key", "")
        or llm_model.model_config.get("api_key", "")
        or os.getenv("OPENAI_API_KEY", "")
    )

    new_model_name = config.get("model_name") or config.get("model") or config.get("name") or old_model_name
    new_api_base = config.get("api_base") or config.get("base_url") or old_api_base
    api_key_env = config.get("api_key_env")
    configured_api_key = os.getenv(api_key_env) if api_key_env else config.get("api_key")
    new_api_key = configured_api_key if configured_api_key is not None else old_api_key
    connection_changed = new_api_base != old_api_base or new_api_key != old_api_key

    if connection_changed:
        old_model = llm_model.model
        old_failover_models = [
            route.get("_model")
            for route in llm_model.models
            if isinstance(route, dict) and route.get("_model") is not None
        ]
        # replace_llm_model acquires first and releases the exact old default
        # lease second. This remains correct when both leases expose the same
        # chat resource from the process-global SDK client pool.
        new_model = llm_model.replace_llm_model(
            old_model,
            api_key=new_api_key,
            api_base=new_api_base,
        )
        llm_model.model = new_model
        llm_model.model_config = {"api_key": new_api_key, "api_base": new_api_base}
        llm_model.models = []
        # Failover routes own independent leases even when their SDK object is
        # globally shared. Release those leases only after the new default is
        # published, rather than closing or invalidating the shared client.
        for failover_model in old_failover_models:
            llm_model.release_llm_model(failover_model)

    # Model-only switches are request-scoped and deliberately retain the
    # current SDK client and failover leases.
    llm_model.model_name = new_model_name
    _sync_session_meta_model_name(new_model_name)

    environment = config.get("environment")
    if isinstance(environment, dict):
        for env_name, env_value in environment.items():
            os.environ[env_name] = str(env_value)
            print_info(f"Set environment variable: {env_name}={env_value}")

    # Keep process-level OpenAI-compatible settings aligned with the selected
    # model so later clients and model-dependent hooks observe the same provider.
    os.environ["OPENAI_MODEL"] = str(new_model_name)
    if new_api_base:
        os.environ["OPENAI_BASE_URL"] = str(new_api_base)
        os.environ["OPENAI_API_BASE"] = str(new_api_base)
    if new_api_key:
        os.environ["OPENAI_API_KEY"] = str(new_api_key)

    credential_mappings = (
        (config.get("organization_env"), "OPENAI_ORG_ID"),
        (config.get("project_env"), "OPENAI_PROJECT_ID"),
    )
    for source_name, target_name in credential_mappings:
        if source_name and os.getenv(source_name) is not None:
            os.environ[target_name] = os.environ[source_name]

    if details is not None:
        details.update(
            previous_model=old_model_name,
            applied_model=new_model_name,
            previous_api_base=old_api_base,
            applied_api_base=new_api_base,
            connection_changed=connection_changed,
        )

    result = (
        f"model_name: {old_model_name} -> {new_model_name}, "
        f"api_base: {old_api_base} -> {new_api_base}"
    )
    return result


def get_system_prompt() -> str:
    """
    Print system prompt
    """
    agent = get_ai_agent()
    if agent:
        return agent.messages[0]["content"]
    return None

def get_env_prompt() -> str:
    """
    Print env prompt
    """
    agent = get_ai_agent()
    if agent:
        return agent.messages[1]["content"]
    return None

def get_tool_prompt() -> str:
    """
    Print tool prompt
    """
    agent = get_ai_agent()
    if not agent:
        return None

    sections = []
    if env_tool.is_use_tool_calls():
        from topsailai.tools.base.common import get_tools_for_chat
        content = get_tools_for_chat(agent.available_tools)
        sections.append(json_tool.safe_json_dump(content, indent=2))
    sections.append(agent.messages[2]["content"])
    return "\n\n---\n\n".join(sections)

def get_messages() -> str:
    """
    Print current messages
    """
    agent = get_ai_agent()
    if agent:
        return json_tool.json_dump(agent.messages) + f"\n\n---\n\nTotalCount: {len(agent.messages)}\n"
    return

def get_tools() -> str | None:
    """Return the sorted names of tools available to the active agent."""
    agent = get_ai_agent()
    if agent:
        return str(sorted(agent.available_tools.keys()))
    return None


def get_tools_observation() -> str:
    """Return observations exposed by the active agent's tool modules."""
    agent = get_ai_agent()
    if not agent:
        return

    tool_names = sorted(agent.available_tools.keys())
    return get_observation_by_tools(tool_names)

def set_llm(*args) -> str:
    """
    Change LLM configuration for the active agent.

    Supported forms:
      /set_llm <model_name>
      /set_llm model=<model_name>
      /set_llm model=<model_name> base_url=<api_base> api_key=<api_key>
      /set_llm model=<model_name> api_key_env=MY_API_KEY

    Args:
        *args: Positional arguments from the instruction parser.
    """
    agent = get_ai_agent()
    if not agent:
        return "No active agent"

    if not args:
        return f"Current model: {agent.runtime.llm_model.model_name}"

    config = {}

    # Single positional argument: treat as model name.
    if len(args) == 1 and "=" not in str(args[0]):
        config["model_name"] = args[0]
    else:
        # Parse key=value pairs.
        for arg in args:
            arg = str(arg)
            if "=" not in arg:
                continue
            key, value = arg.split("=", 1)
            key = key.strip().lower()
            value = value.strip()
            if key in ("model", "model_name"):
                config["model_name"] = value
            elif key in ("base_url", "api_base"):
                config["api_base"] = value
            elif key == "api_key":
                config["api_key"] = value
            elif key == "api_key_env":
                config["api_key"] = os.getenv(value, "")

    if not config:
        return f"Current model: {agent.runtime.llm_model.model_name}"

    result = _apply_model_config(agent, config)
    return result


def get_llm() -> str:
    """
    Print LLM name
    """
    agent = get_ai_agent()
    if not agent:
        return

    llm = agent.runtime.llm_model.model_name
    return llm


_MODELS_USAGE = "Usage: /agent.models [<name>|<index>] [json=1]"


def _normalize_model_arguments(args: tuple, kwargs: dict) -> tuple[str | None, bool, str | None]:
    """Resolve the optional model target and the `json` flag from either form.

    Terminal dispatch delivers named parameters as keyword arguments while the
    control channel forwards them as positional `name=value` strings, so both
    forms are flattened through the shared Instruction argument convention.

    Returns:
        A `(target, json_enabled, error)` triple. `target` is the raw positional
        model name or 1-based index, `json_enabled` reports the requested output
        format, and `error` is a stable token when the arguments are unusable.
    """
    segments, error = arguments.split_named_parameters(args, kwargs)
    if error:
        return None, False, error

    # Resolve the output format first so every later error uses that format.
    json_enabled = arguments.resolve_json_flag(segments)

    positional = []
    for name, value in segments:
        if name == arguments.JSON_PARAM:
            continue
        if name is None:
            positional.append(value)
        else:
            return None, json_enabled, arguments.USAGE_UNKNOWN_PARAMETER

    if len(positional) > 1:
        return None, json_enabled, arguments.USAGE_TOO_MANY_ARGUMENTS
    return (positional[0] if positional else None), json_enabled, None


def _current_registry_names(registry: dict, current_model: str) -> set:
    """Return the registry names that represent the currently running model.

    A registry entry carries two names: the display ``name`` used as the
    registry key, and the API model id in ``model``. The running
    ``model_name`` holds the API id, so matching on the registry key alone
    reports a false "not in registry" whenever an entry declares a separate
    ``model`` field. An exact display-name match wins so one entry is never
    marked twice.
    """
    if current_model in registry:
        return {current_model}
    return {
        name for name, config in registry.items()
        if isinstance(config, dict)
        and current_model in (config.get("model"), config.get("model_name"))
    }


def _models_list_payload(registry: dict, current_model: str, model_names: list) -> dict:
    """Build the structured model listing shared by the JSON output path."""
    matched_names = _current_registry_names(registry, current_model)
    models = []
    for idx, name in enumerate(model_names, start=1):
        config = registry[name]
        models.append({
            "index": idx,
            "name": name,
            "api_base": config.get("api_base") or config.get("base_url", ""),
            "current": name in matched_names,
        })
    return {
        "ok": True,
        "current_model": current_model,
        "current_in_registry": bool(matched_names),
        "registry_file": FILE_MODELS_REGISTRY,
        "models": models,
    }


def _selection_payload(registry_name: str, details: dict) -> dict:
    """Build the structured selection result shared by the JSON output path."""
    return {
        "ok": True,
        "selected": details["applied_model"],
        "registry_name": registry_name,
        "previous_model": details["previous_model"],
        "api_base": {
            "previous": details["previous_api_base"],
            "current": details["applied_api_base"],
        },
        "connection_changed": details["connection_changed"],
    }


def select_model(*args, **kwargs) -> str:
    """
    List or select a model from the user-defined model registry.

    Supported forms:
      /models                    # list available models
      /models <model_name>       # select and apply the named model
      /models <number>           # select and apply the model by 1-based index
      /models [<name>|<number>] json=1  # emit a stable JSON document

    Args:
        *args: Positional arguments from the instruction parser.
        **kwargs: Named parameters from the terminal dispatcher.
    """
    target, json_enabled, error = _normalize_model_arguments(args, kwargs)
    if error:
        return arguments.error_response(error, _MODELS_USAGE, json_enabled)

    agent = get_ai_agent()
    if not agent:
        if json_enabled:
            return arguments.json_dump({"ok": False, "error": "no_agent"})
        return "No active agent"

    registry = _load_models_registry()
    current_model = agent.runtime.llm_model.model_name
    model_names = sorted(registry.keys())

    if target is None:
        if json_enabled:
            return arguments.json_dump(
                _models_list_payload(registry, current_model, model_names),
            )
        if not registry:
            return f"Current model: {current_model}\nNo models found in {FILE_MODELS_REGISTRY}"

        lines = []
        matched_names = _current_registry_names(registry, current_model)
        if not matched_names:
            lines.append(f"Current model: {current_model} (not in registry)")
        elif current_model not in matched_names:
            registry_names = ", ".join(sorted(matched_names))
            lines.append(f"Current model: {current_model} (registry name: {registry_names})")
        lines.append("Available models:")
        for idx, name in enumerate(model_names, start=1):
            config = registry[name]
            api_base = config.get("api_base") or config.get("base_url", "")
            marker = "* " if name in matched_names else ""
            lines.append(f"  {idx}. {marker}{name} ({api_base})")
        return "\n".join(lines)

    arg = str(target).strip()
    # Numeric 1-based index selection.
    if arg.isdigit():
        index = int(arg)
        if index < 1 or index > len(model_names):
            if json_enabled:
                return arguments.json_dump({
                    "ok": False,
                    "error": "invalid_index",
                    "index": index,
                    "valid_range": f"1-{len(model_names)}",
                })
            return f"Invalid model index: {index}. Valid range: 1-{len(model_names)}"
        model_name = model_names[index - 1]
    else:
        model_name = arg

    config = registry.get(model_name)
    if not config:
        if json_enabled:
            return arguments.json_dump({
                "ok": False,
                "error": "not_found",
                "model": model_name,
            })
        return f"Model not found: {model_name}"

    if not json_enabled:
        return _apply_model_config(agent, config)

    details = {}
    _apply_model_config(agent, config, details)
    return arguments.json_dump(_selection_payload(model_name, details))


def _format_estimated_tokens(token_count: int | None) -> str:
    """Format an estimated token count for human-readable output."""
    if token_count is None:
        return "unavailable"
    return f"{token_count:,}"


def _tokens_payload(
    model_name: str,
    agent2llm_messages: list,
    agent2llm_tokens: int | None,
    user2agent_messages: list | None,
    user2agent_tokens: int | None,
    session_id: str,
    watermark,
) -> dict:
    """Build the structured token report shared by the JSON output path."""
    payload = {
        "ok": True,
        "model": model_name,
        "agent2llm": {
            "messages": len(agent2llm_messages),
            "estimated_tokens": agent2llm_tokens,
        },
        "user2agent": {
            "messages": len(user2agent_messages) if user2agent_messages is not None else 0,
            "estimated_tokens": user2agent_tokens,
            "ephemeral": not session_id,
        },
    }
    if watermark is None:
        payload["context"] = {"model_maximum": None}
        return payload
    usage = (
        agent2llm_tokens / watermark.send_limit * 100
        if watermark.send_limit > 0 else 0
    )
    payload["context"] = {
        "model_maximum": watermark.model_max_context,
        "completion_reserve": watermark.max_tokens,
        "input_send_limit": watermark.send_limit,
        "agent2llm_usage_percent": round(usage, 1),
        "watermark": watermark.level,
    }
    return payload


def get_tokens(ctx_runtime_data=None, json_enabled: bool = False) -> str:
    """Report real-time token estimates for Agent2LLM and User2Agent messages."""
    agent = getattr(ctx_runtime_data, "ai_agent", None) or get_ai_agent()
    if not agent:
        if json_enabled:
            return json_tool.safe_json_dump(
                {"ok": False, "error": "no_agent"}, indent=2,
            )
        return "No active agent"

    agent_messages = getattr(agent, "messages", None)
    agent2llm_messages = list(agent_messages) if agent_messages is not None else []
    user2agent_messages = None
    session_id = ""
    if ctx_runtime_data is not None:
        runtime_messages = getattr(ctx_runtime_data, "messages", None)
        user2agent_messages = list(runtime_messages) if runtime_messages is not None else []
        session_id = getattr(ctx_runtime_data, "session_id", "") or ""

    agent2llm_tokens = None
    user2agent_tokens = None
    if ctx_runtime_data is not None:
        agent2llm_tokens = ctx_runtime_data._get_current_tokens(agent2llm_messages)
        if user2agent_messages is not None:
            user2agent_tokens = ctx_runtime_data._get_current_tokens(user2agent_messages)

    llm_model = getattr(agent, "llm_model", None)
    model_name = getattr(llm_model, "model_name", "") or "unavailable"
    completion_reserve = getattr(llm_model, "max_tokens", 0) or 0

    watermark = None
    if ctx_runtime_data is not None and agent2llm_tokens is not None:
        watermark = ctx_runtime_data._classify_context_watermark(
            current_tokens=agent2llm_tokens,
            model_name=model_name,
            max_tokens=completion_reserve,
        )

    if json_enabled:
        return json_tool.safe_json_dump(
            _tokens_payload(
                model_name,
                agent2llm_messages,
                agent2llm_tokens,
                user2agent_messages,
                user2agent_tokens,
                session_id,
                watermark,
            ),
            indent=2,
        )

    lines = [
        f"Model: {model_name}",
        "",
        "Agent2LLM:",
        f"  Messages: {len(agent2llm_messages)}",
        f"  Estimated tokens: {_format_estimated_tokens(agent2llm_tokens)}",
        "",
        "User2Agent:" + (" (ephemeral/unsaved session)" if not session_id else ""),
        f"  Messages: {len(user2agent_messages) if user2agent_messages is not None else 0}",
        f"  Estimated tokens: {_format_estimated_tokens(user2agent_tokens)}",
        "",
        "Context:",
    ]

    if watermark is None:
        lines.append("  Model maximum: unavailable")
        return "\n".join(lines)

    usage = (
        agent2llm_tokens / watermark.send_limit * 100
        if watermark.send_limit > 0 else 0
    )
    lines.extend([
        f"  Model maximum: {watermark.model_max_context:,}",
        f"  Completion reserve: {watermark.max_tokens:,}",
        f"  Input send limit: {watermark.send_limit:,}",
        f"  Agent2LLM usage: {usage:.1f}%",
        f"  Watermark: {watermark.level}",
    ])
    return "\n".join(lines)


INSTRUCTIONS = dict(
    system_prompt=get_system_prompt,
    env_prompt=get_env_prompt,
    tool_prompt=get_tool_prompt,
    tools=get_tools,
    tools_observation=get_tools_observation,
    set_llm=set_llm,
    models=select_model,
    llm=get_llm,
    messages=get_messages,
)
