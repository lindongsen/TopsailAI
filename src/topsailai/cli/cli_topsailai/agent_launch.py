"""Shared configured-agent launch boundary."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import uuid

from cli_topsailai.agent_launch_command import launcher_command
from cli_topsailai.core import _detect_agent_mode
from cli_topsailai.project_scope import (
    _LAUNCH_ENV_KEYS,
    _PROJECT_WORKSPACE_ENV_KEY,
    _SESSION_TEE_ENV_KEY,
    _apply_selected_model_environment,
    _wrap_command_for_agent_mode,
)


def _spawn_process(*args, **kwargs):
    """Create the directly owned production child process."""
    return subprocess.Popen(*args, **kwargs)


def _session_id() -> str:
    """Create an explicit identity for a fresh workspace launch.

    The identifier stays short enough to read in the workspace list while
    keeping 48 bits of randomness, which matches the entropy already used for
    terminal attempt directories. It must not contain a dot because stdout
    filenames are parsed by splitting on dots.
    """
    return f"wa-{uuid.uuid4().hex[:12]}"


def _prepare_environment(folder: str, session_id: str):
    """Apply launch identity and selected model environment."""
    keys = _LAUNCH_ENV_KEYS
    original = {key: os.environ.get(key) for key in keys}
    os.chdir(folder)
    os.environ.update({
        "TOPSAILAI_PWD": folder,
        "PWD": folder,
        _PROJECT_WORKSPACE_ENV_KEY: folder,
        "TOPSAILAI_SESSION_ID": session_id,
        "SESSION_ID": session_id,
    })
    model = _apply_selected_model_environment(folder)
    if model is None:
        raise RuntimeError("selected model configuration could not be applied")
    model_original, forwarded = model
    return keys, original, model_original, forwarded


def _enable_session_tee() -> None:
    """Export the session tee switch for the child this launch is about to start.

    A worker that dies before it can report anything still leaves a stdout file
    behind. The switch is exported here, at the launch boundary, because that is
    the only layer that knows a launch is happening; core defaults stay
    untouched so unrelated agent entry points are unaffected. An operator who
    already exported the variable keeps that value.
    """
    os.environ.setdefault(_SESSION_TEE_ENV_KEY, "1")


def _stop_owned_child(child) -> bool:
    """Terminate and reap the directly owned child after interruption."""
    try:
        if child.poll() is not None:
            return True
        # Give a child that received the terminal interrupt a bounded grace
        # period before escalating; only this directly owned child is touched.
        try:
            child.wait(timeout=1.0)
            return True
        except subprocess.TimeoutExpired:
            pass
        child.terminate()
        try:
            child.wait(timeout=1.0)
            return True
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=1.0)
            return True
    except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt):
        return False


def launch_configured_agent(folder: str, *, mode: str | None, background: bool = False, spawn=None,
                            entrypoint_base: str | None = None,
                            session_id: str | None = None,
                            driver: str | None = None,
                            launcher_driver: str | None = None,
                            prelaunch_check=None,
                            receipt: dict | None = None,
                            child_stdout=None,
                            non_interactive: bool = False,
                            task: str | None = None,
                            env_overrides: dict[str, str] | None = None,
                            enable_session_tee: bool = True,
                            clear_opening_context: bool = False,
                            resume: bool = False,
                            on_spawned=None) -> int:
    """Launch an agent and make restoration failure observable.

    *session_id* fixes the identity of the launch. Two cases share it and must
    not be confused: with *driver* the launch resumes that persisted identity,
    and without *driver* it starts a fresh session under a caller-chosen
    identity. The receipt fact ``resumed`` therefore reports the resume case
    only, because a caller-fixed fresh launch is not a resume.

    *launcher_driver* selects the driver the fresh launcher itself runs, so it
    is forwarded as the launcher's own ``--driver`` flag and settings.yaml
    context injection still happens. It is deliberately separate from *driver*,
    which replaces the whole argv with a resume executable.

    *non_interactive* asks the launcher never to prompt while it resolves its
    configuration. It governs the launch only: the agent's own interactive mode
    remains controlled by ``TOPSAILAI_INTERACTIVE_MODE`` and is not modified.
    *task* supplies the first user task to a fresh launcher without adding it to
    receipts or status output.

    *env_overrides* are caller-supplied environment values for the launched
    agent. They travel to the launcher as ``--env`` flags so they outrank the
    target project's settings.yaml, which the launcher merges over its inherited
    environment.

    *prelaunch_check* is an optional late revalidation invoked after
    preparation and immediately before the child is spawned or the supervisor
    is submitted; it returns ``None`` to proceed or a status code to refuse.

    *receipt* is an optional mutable mapping that the launch fills with the
    facts it actually established, so a caller can publish a machine-readable
    result without re-deriving them. *child_stdout* optionally redirects the
    directly owned foreground child's stdout, which keeps the caller's stdout
    free for a single result document.
    """
    original_cwd = os.getcwd()
    original_environment = os.environ.copy()
    result = None
    restore_errors = []
    try:
        launch_kwargs = {"mode": mode, "background": background, "spawn": spawn}
        if entrypoint_base is not None:
            launch_kwargs["entrypoint_base"] = entrypoint_base
        if session_id is not None:
            launch_kwargs["session_id"] = session_id
        if driver is not None:
            launch_kwargs["driver"] = driver
        if launcher_driver is not None:
            launch_kwargs["launcher_driver"] = launcher_driver
        if prelaunch_check is not None:
            launch_kwargs["prelaunch_check"] = prelaunch_check
        if receipt is not None:
            launch_kwargs["receipt"] = receipt
        if child_stdout is not None:
            launch_kwargs["child_stdout"] = child_stdout
        if non_interactive:
            launch_kwargs["non_interactive"] = True
        if task is not None:
            launch_kwargs["task"] = task
        if env_overrides:
            launch_kwargs["env_overrides"] = dict(env_overrides)
        if not enable_session_tee:
            launch_kwargs["enable_session_tee"] = False
        if clear_opening_context:
            launch_kwargs["clear_opening_context"] = True
        if resume:
            launch_kwargs["resume"] = True
        if on_spawned is not None:
            launch_kwargs["on_spawned"] = on_spawned
        result = _launch_configured_agent_impl(folder, **launch_kwargs)
    finally:
        try:
            os.chdir(original_cwd)
        except OSError as error:
            restore_errors.append(f"cwd: {error}")
        try:
            os.environ.clear()
            os.environ.update(original_environment)
        except OSError as error:
            restore_errors.append(f"environment: {error}")
        if restore_errors:
            print(
                "[ERROR] Failed to restore launch environment: " + "; ".join(restore_errors),
                file=sys.stderr,
            )
            result = 6
    return result


def _launch_configured_agent_impl(
    folder: str, *, mode: str | None, background: bool = False, spawn=None,
    entrypoint_base: str | None = None,
    session_id: str | None = None,
    driver: str | None = None,
    launcher_driver: str | None = None,
    prelaunch_check=None,
    receipt: dict | None = None,
    child_stdout=None,
    non_interactive: bool = False,
    task: str | None = None,
    env_overrides: dict[str, str] | None = None,
    enable_session_tee: bool = True,
    clear_opening_context: bool = False,
    resume: bool = False,
    on_spawned=None,
) -> int:
    """Launch one configured agent and return its boundary status."""
    if spawn is None:
        spawn = _spawn_process

    def record(**facts) -> None:
        """Publish only facts this boundary actually established."""
        if receipt is not None:
            receipt.update(facts)

    def refuse_if_not_ready() -> int | None:
        """Run the caller's late revalidation at the launch boundary."""
        if prelaunch_check is None:
            return None
        return prelaunch_check()
    # A supplied identity is either a resume (a resume driver replaced the
    # launcher argv, or the caller declared a resume through the launcher) or a
    # caller-fixed fresh launch. Only the first is a resume, so the receipt fact
    # is derived from the driver or the explicit resume flag rather than from
    # the mere presence of an identity.
    fixed_session = session_id
    resumed = fixed_session is not None and (driver is not None or resume)
    child = None
    result = 4
    # The detached supervisor entry point is resolved against the caller's
    # invocation directory, which is captured before any folder change.
    invocation_cwd = entrypoint_base or os.getcwd()
    try:
        session_id = fixed_session or _session_id()
        record(session_id=session_id, workspace=folder, background=background,
               resumed=resumed)
        try:
            effective_mode = (mode or "raw") if background else (mode or _detect_agent_mode())
        except (RuntimeError, ValueError, OSError) as error:
            print(f"[ERROR] Agent launch preparation failed: {error}", file=sys.stderr)
            return 4
        record(mode=effective_mode)
        if background:
            from cli_topsailai.agent_launch_background import (
                BackgroundUnconfirmed,
                launch_background,
                launch_log_identity,
            )
            from cli_topsailai.agent_launch_terminal import (
                TerminalUnavailable,
                TerminalUnconfirmed,
                resolve_mechanism,
                submit_terminal,
            )

            try:
                effective_mode = resolve_mechanism(effective_mode)
            except TerminalUnavailable as error:
                print(f"[ERROR] Agent launch preparation failed: {error}", file=sys.stderr)
                return 4
            record(mode=effective_mode)
            print(
                f"[INFO] Submitting agent: workspace={folder} mode={effective_mode} "
                f"background=yes session={session_id}"
            )

            try:
                _prepare_environment(folder, session_id)
                if enable_session_tee:
                    _enable_session_tee()
            except (RuntimeError, ValueError, OSError) as error:
                print(f"[ERROR] Agent launch preparation failed: {error}", file=sys.stderr)
                return 4
            # Late fail-closed revalidation: the caller rechecks liveness and
            # the workspace after preparation and immediately before the
            # supervisor is submitted.
            refusal = refuse_if_not_ready()
            if refusal is not None:
                return refusal
            submit_kwargs = {
                "environment": os.environ.copy(),
                "spawn": spawn,
                "entrypoint_base": invocation_cwd,
                # A fixed identity writes a distinct per-attempt log so an
                # earlier attempt's diagnostics are never truncated and a
                # relaunch under the same name cannot collide with the
                # exclusive create of the previous attempt's log. A minted
                # identity is unique per launch, so it keeps its historical
                # single log name.
                "log_identity": (launch_log_identity(session_id, uuid.uuid4().hex)
                                 if fixed_session else None),
                "driver": driver,
                "non_interactive": non_interactive,
            }
            if launcher_driver is not None:
                submit_kwargs["launcher_driver"] = launcher_driver
            if task is not None:
                submit_kwargs["task"] = task
            if env_overrides:
                submit_kwargs["env_overrides"] = dict(env_overrides)
            if clear_opening_context:
                submit_kwargs["clear_opening_context"] = True
            record(submission_attempted=True)
            try:
                if effective_mode == "raw":
                    background_result = launch_background(
                        folder, session_id, **submit_kwargs)
                else:
                    background_result = submit_terminal(
                        folder, session_id, mechanism=effective_mode, **submit_kwargs)
            except (BackgroundUnconfirmed, TerminalUnconfirmed) as error:
                record(effect_uncertain=True)
                print(f"[ERROR] Agent launch custody unresolved: {error}", file=sys.stderr)
                return 6
            except (OSError, ValueError, RuntimeError) as error:
                print(f"[ERROR] Agent launch failed: {error}", file=sys.stderr)
                return 5
            if background_result.get("outcome") == "cancelled":
                exit_code = background_result.get("exit_code", 6)
                if exit_code != 130 or not background_result.get("cleanup_confirmed"):
                    record(effect_uncertain=True)
                    return 6
                record(cancellation_confirmed=True)
                print(f"[INFO] Agent launch cancelled: session={session_id}")
                return 130
            launcher_pid = background_result["launcher_pid"]
            log_path = background_result["log_path"]
            record(launcher_pid=launcher_pid, log_path=log_path,
                   startup_confirmed=False, submission_confirmed=True)
            print(
                f"[INFO] Agent submitted: session={session_id} "
                f"launcher_pid={launcher_pid} mode={effective_mode} background=yes"
            )
            print(f"[INFO] Launch log: {log_path}")
            print("[INFO] Startup is not confirmed; inspect the launch log and workspace task list")
            print("[INFO] Watch: topsailai workspace")
            print(f"[INFO] Resume when idle: topsailai project resume {session_id}")
            return 0

        print(
            f"[INFO] Launching agent: workspace={folder} mode={effective_mode} "
            f"background=no session={session_id}"
        )
        command = launcher_command(session_id, driver=driver,
                                   non_interactive=non_interactive, task=task,
                                   launcher_driver=launcher_driver,
                                   env_overrides=env_overrides,
                                   clear_opening_context=clear_opening_context)
        try:
            forwarded = _prepare_environment(folder, session_id)[3]
            if enable_session_tee:
                _enable_session_tee()
            if effective_mode == "raw":
                argv = command
                kwargs = {"cwd": folder, "env": os.environ.copy()}
            else:
                # A driver value is a command line, so the wrapped shell command
                # must quote each argv element; a plain space join would split a
                # driver such as "python app.py" into two shell words.
                argv = _wrap_command_for_agent_mode(
                    shlex.join(command), effective_mode, forwarded)
                kwargs = {"cwd": folder, "env": os.environ.copy(), "shell": True}
        except (RuntimeError, ValueError, OSError) as error:
            print(f"[ERROR] Agent launch preparation failed: {error}", file=sys.stderr)
            return 4
        if child_stdout is not None:
            # Keep the caller's stdout free for one result document; the
            # launched agent's own output stays observable on stderr.
            kwargs["stdout"] = child_stdout
        # Late fail-closed revalidation immediately before the owned child is
        # spawned, after all preparation has completed.
        refusal = refuse_if_not_ready()
        if refusal is not None:
            return refusal
        try:
            child = spawn(argv, **kwargs)
        except (OSError, ValueError) as error:
            print(f"[ERROR] Agent launch failed: {error}", file=sys.stderr)
            return 5
        record(launcher_pid=getattr(child, "pid", None), startup_confirmed=False,
               spawn_confirmed=True)
        if on_spawned is not None:
            # The caller observes the spawned child before this boundary blocks
            # on its exit, so a foreground resume can still probe the session.
            on_spawned()
        try:
            code = child.wait()
        except KeyboardInterrupt:
            if not _stop_owned_child(child):
                record(effect_uncertain=True)
                print(f"[ERROR] Agent launch custody unresolved: session={session_id}", file=sys.stderr)
                return 6
            record(cancellation_confirmed=True)
            print(f"[ERROR] Agent launch interrupted: session={session_id}", file=sys.stderr)
            return 130
        except (OSError, subprocess.TimeoutExpired) as error:
            print(f"[ERROR] Agent launcher wait failed: {error}", file=sys.stderr)
            if not _stop_owned_child(child):
                record(effect_uncertain=True)
                print(f"[ERROR] Agent launch custody unresolved: session={session_id}", file=sys.stderr)
                return 6
            return 5
        output = (
            f"[INFO] Agent launcher exited: code={code} session={session_id}"
            if code == 0
            else f"[ERROR] Agent launcher exited: code={code} session={session_id}"
        )
        print(output, file=sys.stdout if code == 0 else sys.stderr)
        record(child_exit_code=code, launcher_exit_observed=True)
        result = code if code >= 0 else 128 + (-code)
    except KeyboardInterrupt:
        if child is not None and not _stop_owned_child(child):
            record(effect_uncertain=True)
            print(f"[ERROR] Agent launch custody unresolved: session={session_id}", file=sys.stderr)
            result = 6
        else:
            record(cancellation_confirmed=True)
            print(f"[ERROR] Agent launch interrupted: session={session_id}", file=sys.stderr)
            result = 130
    except (RuntimeError, ValueError, OSError) as error:
        if child is not None:
            print(f"[ERROR] Agent launcher failed after spawn: {error}", file=sys.stderr)
            if not _stop_owned_child(child):
                record(effect_uncertain=True)
                result = 6
            else:
                result = 5
        else:
            print(f"[ERROR] Agent launch preparation failed: {error}", file=sys.stderr)
            result = 4
    except Exception as error:
        from cli_topsailai.agent_launch_background import BackgroundUnconfirmed

        if isinstance(error, BackgroundUnconfirmed):
            record(effect_uncertain=True)
            print(f"[ERROR] Agent launch custody unresolved: {error}", file=sys.stderr)
            result = 6
        else:
            print(f"[ERROR] Agent launch failed: {error}", file=sys.stderr)
            if child is not None and not _stop_owned_child(child):
                record(effect_uncertain=True)
                result = 6
            else:
                result = 5
    return result
