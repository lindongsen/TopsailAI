"""Help text rendering for the TopsailAI CLI."""

from typing import Any, Dict, List, Optional

from cli_topsailai.colors import Colors, colored, cprint


def _command_matches(item: Dict[str, Any], keyword_lower: str) -> bool:
    """Check whether a command definition matches a keyword."""
    texts = [str(item.get("cmd", ""))]

    desc = item.get("desc", "")
    if isinstance(desc, str):
        texts.append(desc)

    example = item.get("example", "")
    if isinstance(example, str):
        texts.append(example)

    aliases = item.get("alias", [])
    if isinstance(aliases, str):
        aliases = [aliases]
    for alias in aliases:
        texts.append(str(alias))

    return any(keyword_lower in t.lower() for t in texts)


def _render_command(item: Dict[str, Any], is_yaml: bool = False) -> None:
    """Render a single command definition to the terminal."""
    cmd = item.get("cmd", "")
    desc = item.get("desc", "")
    example = item.get("example", "")

    alias_str = ""
    aliases = item.get("alias", [])
    if isinstance(aliases, str):
        aliases = [aliases]
    if aliases:
        alias_str = (
            " "
            + colored(
                "(alias: " + ", ".join(str(a) for a in aliases) + ")",
                Colors.WHITE,
                dim=True,
            )
        )

    print(f"\n  {colored(cmd, Colors.YELLOW, bold=True)}{alias_str}")
    print(f"      {colored(desc, Colors.WHITE)}")
    if example:
        print(f"      {colored(example, Colors.WHITE, dim=True)}")


def print_instruction_help(instruction: Dict[str, Any]) -> None:
    """Display detailed help for a single YAML instruction.

    Args:
        instruction: YAML instruction dictionary.
    """
    width = 80
    cprint("=" * width, color=Colors.CYAN, bold=True)
    cprint("  TopsailAI - Command Help", color=Colors.CYAN, bold=True)
    cprint("=" * width, color=Colors.CYAN, bold=True)

    _render_command(instruction, is_yaml=True)

    cprint("=" * width, color=Colors.CYAN)
    print()


def print_scopes() -> None:
    """Display detailed introductions for every interactive CLI scope."""
    width = 80
    scopes = [
        (
            "workspace",
            "The default task-watcher scope. It lists discovered session and task log files so you can monitor and manage work across the current TopsailAI home.",
            "Select a numbered log, read exact session metadata with /meta <number>, retrieve session context, refresh or clean the task list, auto-refresh the list every 5 seconds with /watch until you type anything, terminate a displayed PID with /kill <number> after confirmation, launch agents, use /driver <number> (alias /driver meta <number>) to read driver metadata, /driver start <number> to start a session driver, or /driver status <number>, /driver stop <number> and /driver log <number> for session drivers, enter project or doc scope, and show help.",
        ),
        (
            "runtime",
            "The live log-streaming scope entered after selecting a workspace log file. It follows output for the watched session or task while keeping session messaging available.",
            "Send process messages with /send, inject agent2llm context to the watched PID with /ctx.btw (alias /btw) or to all discoverable live PIDs with /ctx.btw-all, print session metadata with /meta, print the watched session's history with /messages, send control requests with /control, forward agent instructions with /agent.<instruction> (alias /model for /agent.models), recall previous and next runtime messages with the Up/Down arrow keys, show help, or leave the stream with q or quit. The leading '/' is optional for every runtime command, so send hello and /send hello are the same command.",
        ),
        (
            "project",
            "A navigation scope that lists recent sessions with recorded project workspaces, including their running or idle status. It also supports an independently managed project list via the p command.",
            "Select or cd to a session, retrieve session context, refresh the list, launch or resume an agent in a project workspace, switch between recent sessions (r) and managed projects (p), manage projects with p/p add/p del, show help, or use cd to return to workspace scope.",
        ),
        (
            "session",
            "A focused scope for one session ID, used to inspect its context and interact with that session without selecting it repeatedly.",
            "Retrieve or stream session data, send runtime messages, add agent2llm or persistent context messages, use configured session commands, show help, or use cd to return to workspace scope. Stateless equivalents are available outside the scope as topsailai session info, list, status, history, search, input-history, add-msg, clear-opening-context and delete.",
        ),
        (
            "doc",
            "A documentation browser for Markdown files grouped under the single-level folders in docs/.",
            "Select a numbered document to read it, refresh the documentation list, show help, or use q, quit, or cd to return to workspace scope.",
        ),
    ]

    cprint("=" * width, color=Colors.CYAN, bold=True)
    cprint("  TopsailAI - Scope Guide", color=Colors.CYAN, bold=True)
    cprint("=" * width, color=Colors.CYAN, bold=True)
    for name, introduction, actions in scopes:
        print(f"\n  {colored(name, Colors.YELLOW, bold=True)}")
        print(f"      {colored(introduction, Colors.WHITE)}")
        print(f"      {colored('Available actions: ' + actions, Colors.WHITE, dim=True)}")
    cprint("=" * width, color=Colors.CYAN)
    print()


def print_help(
    yaml_commands: Optional[List[Dict[str, Any]]],
    current_scope: str,
    keyword: Optional[str] = None,
) -> None:
    """Display available commands with descriptions and examples.

    Includes built-in commands and YAML-loaded commands for the current scope.
    When ``keyword`` is provided, only commands whose cmd/alias/desc/example
    contain the keyword (case-insensitive) are shown.

    Args:
        yaml_commands: List of loaded YAML command definitions.
        current_scope: The current command scope (e.g. ``"global"`` or
            ``"session"``).
        keyword: Optional search keyword for fuzzy filtering.
    """
    width = 80
    cprint("=" * width, color=Colors.CYAN, bold=True)
    if keyword:
        cprint(
            f"  TopsailAI - Commands matching '{keyword}'",
            color=Colors.CYAN,
            bold=True,
        )
    else:
        cprint("  TopsailAI - Available Commands", color=Colors.CYAN, bold=True)
    cprint("=" * width, color=Colors.CYAN, bold=True)

    commands = [
        {
            "cmd": "/kill <number>",
            "desc": "Send SIGTERM to exactly the selected row's displayed PID after y/N confirmation; ordinary workspace task list only. No force escalation or confirmed-exit guarantee.",
            "example": "Example: /kill 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/driver <number>",
            "desc": "Read the validated driver metadata snapshot for the selected session; this is the same command as /driver meta <number> and is distinct from /meta session metadata.",
            "example": "Example: /driver 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/driver start <number>",
            "desc": (
                "Start a session driver for an unambiguous RUN/INPUT session in the ordinary workspace task list only."
                + (" [drive] in Session Name means a verified running driver (ON); "
                   "same-session rows share that observation, but may remain ineligible for driver operations; "
                   "use /driver status for other states: - no record/ineligible; "
                   ":( STALE absent process; x( EXIT/FAIL residual terminal record; ? unverified"
                   if current_scope == "workspace" else "")
            ),
            "example": "Example: /driver start 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/driver status <number>",
            "desc": "Read driver state, reason, PID, run ID and verification; unavailable in managed-project mode.",
            "example": "Example: /driver status 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/driver log <number>",
            "desc": "Read the last 20 lines of the selected session-level driver log once; ordinary workspace only and no follow mode.",
            "example": "Example: /driver log 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/driver meta <number>",
            "desc": "Read the validated driver metadata snapshot for the selected session; this is distinct from /meta session metadata.",
            "example": "Example: /driver meta 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/driver stop <number>",
            "desc": "Gracefully stop one verified driver, not its session; wait up to 3 seconds without force-kill. Ordinary workspace only; unsupported platforms reject.",
            "example": "Example: /driver stop 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "!<command>",
            "desc": "Execute a shell command line (like /git).",
            "example": "Example: !git status",
            "scopes": ["workspace", "runtime", "project", "session", "doc"],
        },
        {
            "cmd": "<number>",
            "desc": "Select a log file by its number to stream output in real-time.",
            "example": "Example: 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "Workspace table columns",
            "desc": (
                "No: displayed row number used by numbered commands; "
                "Session Name: human-readable session name, prefixed with [drive] while that session's driver is ON; "
                "Session ID: session identity, prefixed with (task) for a member-agent row; "
                "PID: process ID represented by the row; "
                "Hostname: host recorded for the session; "
                "Status: INPUT waiting for input, RUN active, DONE completed, or - idle/unknown; "
                "LLM: live requests per minute and whole-second request-duration p95, with - when unavailable; "
                "below the table one summary line aggregates the LLM column over running rows only, "
                "summing the request rates and reporting the p95 average, maximum and minimum as whole seconds; "
                "Model: the model name in use, taken from the live process when its runtime data resolved, "
                "otherwise from the session metadata record, or - when neither has one; "
                "CTS: current turn runtime in seconds, taken from the live process, or - when no turn is active "
                "or the runtime data is unavailable; "
                "Created: stdout-log creation time; "
                "Project Workspace: project working directory recorded for the session."
            ),
            "example": "Example LLM value: 4/m 27s",
            "scopes": ["workspace"],
        },
        {
            "cmd": "<number>",
            "desc": "Enter the selected session by its number.",
            "example": "Example: 3",
            "scopes": ["project"],
        },
        {
            "cmd": "<number>",
            "desc": "Read the selected documentation file.",
            "example": "Example: 3",
            "scopes": ["doc"],
        },
        {
            "cmd": "/refresh",
            "alias": ["list", "l"],
            "desc": "Re-scan the task directory and refresh the file list. In workspace scope, r all or /refresh all also shows rows whose session metadata records status=completed.",
            "example": "Example: r all",
            "scopes": ["workspace", "project", "doc"],
        },
        {
            "cmd": "/watch",
            "desc": "Refresh the workspace task list every 5 seconds and print one watching hint per cycle; ordinary workspace task list only. Any typed input stops watching and returns to the prompt.",
            "example": "Example: /watch",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/session <number>",
            "alias": ["messages"],
            "desc": "Retrieve detailed messages for the session ID of the selected file.",
            "example": "Example: /session 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/git.status",
            "desc": "Alias for '/git status'. Show git status for the project workspace of the current session.",
            "example": "",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/git.diff",
            "desc": "Alias for '/git diff'. Show git diff for the project workspace of the current session.",
            "example": "",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/resume <number> [-d DRIVER]",
            "desc": "Resume an idle session without a driver menu. The default driver is topsailai_agent_chats; -d/--driver accepts topsailai_agent_chats, topsailai_agent_plan_tasks, or ai-team-flow-dev. In workspace scope the number refers to the task list; in project scope it refers to the project session list. The selected session must not be running. Use --agent-mode raw|dtach|tmux to control launch mode.",
            "example": "Example: /resume 3 -d topsailai_agent_plan_tasks",
            "scopes": ["workspace", "project"],
        },
        {
            "cmd": "/git <subcommand> [args...]",
            "desc": "Run an arbitrary git command in the project workspace of the current session.",
            "example": "Example: /git status  or  /git diff --cached  or  /git log --oneline -10",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/clean [<number> [<number>...]]",
            "desc": "Clean up .stdout files. Without arguments: deletes idle files older than 3 days. With numbers: deletes the specified files by their list number.",
            "example": "Example: /clean 3 5 7",
            "scopes": ["workspace"],
        },
        {
            "cmd": "topsailai workspace resume -s SESSION [-d DRIVER] [-m MODE] [-b|--background] [--json]",
            "desc": "Resume one exact persisted idle session in its recorded workspace using the chats driver by default. Explicit -d/--driver accepts the three built-in drivers. Foreground defaults to dtach; background defaults to raw and honors an explicit -m raw|tmux|dtach, failing closed when unavailable. Lookup and liveness errors fail closed. Background success is submission, not readiness. --json emits one machine-readable receipt on stdout while ordinary output goes to stderr; no PID selector is provided. See docs/usage/topsailai.md#workspace-resume.",
            "example": "Example: topsailai workspace resume -s my-session --background",
            "scopes": ["workspace"],
        },
        {
            "cmd": "topsailai workspace agent [<folder>] [-m MODE] [-b|--background] [--task MESSAGE] [--non-interactive] [--driver DRIVER] [--session-id ID] [--env KEY=VALUE] [--json]",
            "desc": "Workspace-agent launch in foreground or detached headless background mode. See docs/usage/topsailai.md#workspace-agent. The folder is optional and defaults to the caller's working directory; an explicit folder is resolved against the caller's startup directory. --task supplies the initial user task so a fresh agent starts without waiting for manual input; blank tasks are rejected and the task is not included in JSON receipts or status output. --non-interactive suppresses launcher prompts for this launch only and does not change the agent's own interactive mode. --driver runs the named agent driver instead of the settings.yaml ai_agent_driver while keeping settings.yaml context injection; it is forwarded to the launcher as --driver rather than replacing the launcher command, so a one-shot driver such as topsailai_agent_chat can be selected, and an unresolvable value falls back to the launcher's own default with a warning. --session-id fixes the launched session identity instead of minting one; the value must match [A-Za-z0-9_-]{1,128} and must not contain a dot, and an identity that is live or unverifiable is refused with exit code 4 and error_code identity_conflict rather than reused. --env KEY=VALUE supplies one launch environment value that outranks settings.yaml and may be repeated; the identity aliases are rejected because --session-id owns them, and the receipt publishes the overridden names without their values. Omit -m for automatic foreground mode selection. Background defaults to raw mode and honors an explicit -m raw|tmux|dtach, failing closed when that mechanism is unavailable; it closes stdin, reports the actual launcher PID and rotating launch-log path, and submission is not readiness. Exit codes: 0..255 observed child status, 128+signal, 2 usage failure, 3 invalid folder, 4 preparation failure including an unavailable background mechanism or a refused caller-fixed identity, 5 spawn/wait failure, 6 unresolved custody, 130 cancellation. A wrapper exit is not agent completion. Background logs and backups participate in expiry cleanup while active launch leases protect live logs. There is no terminal reattachment. --json emits one machine-readable receipt on stdout while ordinary output goes to stderr; the receipt carries driver only when --driver was given.",
            "example": "Example: topsailai workspace agent --task 'Review the project'  or  topsailai workspace agent /path/to/project -m raw  or  topsailai workspace agent -b --non-interactive --task 'Run tests'  or  topsailai workspace agent --driver topsailai_agent_chat --task 'One-shot review'  or  topsailai workspace agent -b --session-id bot-weixin --env TOPSAILAI_INTERACTIVE_MODE=0",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/agent <number|folder>",
            "desc": "Launch an agent. In workspace scope, `agent` or `/agent` (no arguments) runs the YAML-configured agent command. `agent <number|folder>` or `/agent <number|folder>` changes to the selected project workspace folder and launches topsailai_launch_agent; the number refers to the log file list in workspace scope or the project session list in project scope. An absolute/relative folder path can also be used. Use `--agent-mode raw|dtach|tmux` to control how the agent process is launched (default: dtach).",
            "example": "Example: agent  or  /agent  or  /agent 3  or  /agent /path/to/project  or  topsailai --agent-mode tmux",
            "scopes": ["workspace", "project"],
        },
        {
            "cmd": "/models [current|clear]",
            "desc": "List and select model configurations, show the effective selection, or clear the selection for the current workspace or project scope. Project selections override the workspace default for subsequent agent launches and resumes.",
            "example": "Example: /models  or  /models current  or  /models clear",
            "scopes": ["workspace", "project"],
        },
        {
            "cmd": "p  or  projects",
            "desc": "Switch to the managed project list. The list is stored in .projects.jsonl under TOPSAILAI_HOME and is sorted oldest-first. In workspace scope this view only accepts r (return to task list), p (refresh list), q (quit), cd (return to task list), and p agent <number>.",
            "example": "Example: p",
            "scopes": ["workspace", "project"],
        },
        {
            "cmd": "r [limit]  or  recent [limit]",
            "desc": "Refresh the recent project session list. If `[limit]` is provided, update the maximum number of records shown (default 30).",
            "example": "Example: r  or  r 30",
            "scopes": ["project"],
        },
        {
            "cmd": "p add [path] [name]",
            "desc": "Add a project to the managed project list. The path must exist and be a directory. If path or name is omitted, you will be prompted interactively.",
            "example": "Example: p add /work/my-project my-project",
            "scopes": ["workspace", "project"],
        },
        {
            "cmd": "p del <number>",
            "desc": "Delete the managed project at the displayed row number. You will be asked for y/N confirmation. Only the registry entry is removed; the project folder on disk is not deleted.",
            "example": "Example: p del 2",
            "scopes": ["workspace", "project"],
        },
        {
            "cmd": "p agent <number>",
            "desc": "Launch an agent in the managed project at the displayed row number. This command is only available when the workspace is showing the managed project list (after typing `p` or `projects`). The number is the 1-based row number shown in the managed project table. Use `--agent-mode raw|dtach|tmux` to control how the agent process is launched (default: dtach).",
            "example": "Example: p agent 2  or  topsailai --agent-mode tmux",
            "scopes": ["workspace"],
        },
        {
            "cmd": "start [-f <folder>]",
            "desc": "Launch an agent in a project folder. Without an option the managed project list is displayed and one row number is requested, so the selection uses exactly the list `p` shows. With -f/--folder the list is skipped and the named folder is launched directly; the folder must exist. Use `--agent-mode raw|dtach|tmux` to control how the agent process is launched (default: dtach).",
            "example": "Example: start  or  start -f /work/my-project  or  start --folder=/work/my-project",
            "scopes": ["workspace"],
        },
        {
            "cmd": "project add <path> [name]",
            "desc": "Non-interactive: add a project path to the managed project list stored in .projects.jsonl under TOPSAILAI_HOME. Duplicate paths are rejected.",
            "example": "Example: topsailai project add /work/my-project my-project",
            "scopes": ["cli"],
        },
        {
            "cmd": "project del <path>",
            "desc": "Non-interactive: remove a project path from the managed project list. Only the registry entry is removed; the project folder on disk is not deleted.",
            "example": "Example: topsailai project del /work/my-project",
            "scopes": ["cli"],
        },
        {
            "cmd": "project list [--json]",
            "desc": "Non-interactive: list all managed projects stored in .projects.jsonl under TOPSAILAI_HOME. Output includes row number, name, path, and creation time; --json outputs the entries as a JSON array.",
            "example": "Example: topsailai project list --json",
            "scopes": ["cli"],
        },
        {
            "cmd": "project list_sessions [--json]",
            "alias": ["history"],
            "desc": "Non-interactive: list recent sessions with project workspaces using the same default 30-entry limit as interactive project scope; --json outputs the entries as JSON. The alias `history` is the same subcommand and shares its arguments and errors.",
            "example": "Example: topsailai project list_sessions --json  or  topsailai project history --json",
            "scopes": ["cli"],
        },
        {
            "cmd": "/send [session_id_or_index] [message...]",
            "desc": "Send a message to a running session through its named pipe. In session scope, omit the session id. If no message is provided, enter multi-line input mode (finish with EOF). While streaming a log, /send defaults to the watched session and the leading '/' is optional, so send hello is the same command.",
            "example": "Example: /send 1 hello  or  /send my-session hello  or  while streaming: /send hello",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/ctx.btw [message...]",
            "desc": "Inject a by-the-way message into the agent2llm runtime context of the watched session. In session scope, omit the session id. If no message is provided, enter multi-line input mode (finish with EOF). While streaming a log, /ctx.btw defaults to the watched session.",
            "example": "Example: /ctx.btw remember to check the logs  or  while streaming: /ctx.btw hello",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/ctx.btw-all [message...]",
            "desc": "Runtime-only best-effort broadcast to every discoverable live PID for the named watched session. Temporary sessions are rejected; each target reports queue status separately, and queueing does not confirm consumption. If no message is provided, enter multi-line input mode (finish with EOF).",
            "example": "Example: /ctx.btw-all share this context",
            "scopes": ["runtime"],
        },
        {
            "cmd": "/btw [message...]",
            "desc": "Runtime-only alias of /ctx.btw: inject a by-the-way message into the agent2llm runtime context of the watched session. Accepted with or without the leading '/', and shares /ctx.btw's arguments and errors. If no message is provided, enter multi-line input mode (finish with EOF).",
            "example": "Example: btw remember to check the logs",
            "scopes": ["runtime"],
        },
        {
            "cmd": "/model [args...]",
            "desc": "Runtime-only alias of /agent.models: forward the registered agent.models instruction through the control channel. Accepted with or without the leading '/', and shares /agent.models's arguments and errors. Positional args are split on whitespace; requires a resolvable watched session PID.",
            "example": "Example: model  or  model 1",
            "scopes": ["runtime"],
        },
        {
            "cmd": "/meta <number>",
            "desc": "Read exact session metadata from the current ordinary workspace row without refreshing. Task rows are unsupported; temporary rows are read through the reserved topsailai prefix; --json is not supported.",
            "example": "Example: /meta 3",
            "scopes": ["workspace"],
        },
        {
            "cmd": "/meta",
            "desc": "Print the metadata file for the watched parent session. Task logs use their parent session PID rather than the child task PID.",
            "example": "Example: /meta",
            "scopes": ["runtime"],
        },
        {
            "cmd": "/messages",
            "desc": "Print the watched session's history, with the same retrieval path and output as the workspace-scope messages command. No arguments: runtime scope already targets the watched session, so an argument is rejected.",
            "example": "Example: messages  or  /messages",
            "scopes": ["runtime"],
        },
        {
            "cmd": "/control <command> [args_json]  |  /control.<subcommand>",
            "desc": "Send a control request to the current session through its UDS control socket. Supported commands: heartbeat, call_instruction, hard_interrupt, soft_interrupt, clear_interrupt, get_agent_stats, get_llm_request_stats, get_runtime_messages, get_session_messages, pause, clear_pause, llm_control, stop. args_json is an optional JSON object; defaults to {}. Actions that need no payload can be invoked without JSON via /control.heartbeat, /control.hard_interrupt, /control.clear_interrupt, /control.get_runtime_messages, /control.pause, /control.clear_pause, /control.stop. /control.soft_interrupt takes a JSON object whose message field replaces the default stop-and-summarize text, so a bare word is not valid. /control.call_instruction without a JSON payload starts an interactive wizard that prompts for instruction, args, and kwargs. /control.stop ends the target agent process immediately after the response is sent and runs no cleanup, so the session metadata keeps running; it accepts no payload keys at all, so any key is rejected as an invalid payload, and reaching the handler is the authorization. A state-changing action with no session, pid or socket target would reach every agent on the host, so the CLI refuses it unless --all is also passed; heartbeat, get_agent_stats, get_llm_request_stats, get_runtime_messages and get_session_messages only observe the target and stay allowed untargeted.",
            "example": "Example: /control.hard_interrupt  or  /control.soft_interrupt {\"message\":\"timeout\"}  or  /control.call_instruction  or  /control.stop  or  /control call_instruction {\"instruction\":\"ctx.history\",\"args\":[\"arg1\"],\"kwargs\":{\"key\":\"value\"}}",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/control.heartbeat",
            "desc": "Check control-channel responsiveness and return alive, pid, hostname and session_id. This does not prove Agent or LLM progress. No arguments; runtime targets the watched PID.",
            "example": "Example: /control.heartbeat",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/control.fbt.force_retry",
            "desc": "Retry the current request before its first decoded stream record within the existing budget. No arguments; backend admission may reject. For interruption use /control.hard_interrupt. Runtime requires the watched PID; session uses the existing session selector.",
            "example": "Example: /control.fbt.force_retry",
            "scopes": ["session", "runtime"],
        },
        {
            "cmd": "/agent.<instruction> [args...]",
            "desc": "Runtime shortcut that forwards a registered agent instruction through the control channel as call_instruction with instruction 'agent.<name>'. Positional args are split on whitespace; kwargs are not supported. Requires a resolvable watched session PID. /model is an alias of /agent.models.",
            "example": "Example: /agent.models  or  /agent.models 1",
            "scopes": ["runtime"],
        },
        {
            "cmd": "<free-form text>",
            "desc": "While streaming a log, any input that is not a recognized command prompts 'Send as message? [y/N]'. Answering yes sends the input to the watched session via /send. A recognized command is matched with or without the leading '/', so send hello and /send hello are the same command, while hello world matches no command and keeps this prompt.",
            "example": "Example: hello  (then answer y to send it)",
            "scopes": ["runtime"],
        },
        {
            "cmd": "Up / Down arrows",
            "desc": "While streaming a log, press Up to recall the previous runtime message and Down to move to the next newer message. When at the newest end, Down returns to an empty prompt.",
            "example": "",
            "scopes": ["runtime"],
        },
        {
            "cmd": "/help [<keyword>]",
            "desc": "Display this help message with all available commands. Use /help <keyword> to search commands by name, alias, or description.",
            "example": "Example: /help ctx",
        },
        {
            "cmd": "scopes",
            "desc": "Display detailed introductions and available actions for all CLI scopes.",
            "example": "",
            "scopes": ["workspace"],
        },
        {
            "cmd": "cd project",
            "desc": "Enter project scope to show recent records (default limit 30).",
            "example": "",
            "scopes": ["workspace"],
        },
        {
            "cmd": "cd doc  or  cd docs  or  cd <folder>",
            "desc": "Enter doc scope to list documentation files under docs/ (grouped by single-level subfolders such as usage/ and memo/). The folder name can also be used as a shortcut (e.g., cd usage or cd memo).",
            "example": "",
            "scopes": ["workspace"],
        },
        {
            "cmd": "q  or  quit  or  cd",
            "desc": "Exit the current scope. From session, runtime, project, or doc scope, return to workspace scope.",
            "example": "",
        },
        {
            "cmd": "Ctrl+C",
            "desc": "Interrupt and exit gracefully, cleaning up all child processes.",
            "example": "",
        },
    ]

    keyword_lower = keyword.lower() if keyword else None
    if keyword_lower:
        builtin_matches = [c for c in commands if _command_matches(c, keyword_lower)]
    else:
        builtin_matches = [
            c
            for c in commands
            if current_scope
            in c.get("scopes", ["workspace", "project", "session", "runtime"])
        ]

    for item in builtin_matches:
        _render_command(item)

    yaml_matches: List[Dict[str, Any]] = []
    if yaml_commands:
        # When searching, look across all scopes so users can discover
        # commands that are not available in the current scope.
        scope_cmds = [
            inst
            for inst in yaml_commands
            if keyword_lower or current_scope in inst.get("scopes", [])
        ]
        if keyword_lower:
            yaml_matches = [
                inst for inst in scope_cmds if _command_matches(inst, keyword_lower)
            ]
        else:
            yaml_matches = scope_cmds

        if yaml_matches and not keyword:
            print(f"\n  {colored('--- YAML Commands ---', Colors.CYAN, bold=True)}")

        for inst in yaml_matches:
            _render_command(inst, is_yaml=True)

    if keyword_lower and not builtin_matches and not yaml_matches:
        message = f"No commands found matching '{keyword}'."
        print(f"\n  {colored(message, Colors.YELLOW)}")

    cprint("-" * width, color=Colors.CYAN)
    print(
        f"  {colored('Tip: Running processes are shown in ', Colors.WHITE, dim=True)}"
        f"{colored('green', Colors.GREEN)}"
        f"{colored(', idle files in ', Colors.WHITE, dim=True)}"
        f"{colored('gray', Colors.GRAY)}"
        f"{colored('.', Colors.WHITE, dim=True)}"
    )
    cprint("=" * width, color=Colors.CYAN)
    print()
