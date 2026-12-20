"""Tests for the non-interactive workspace agent command."""

import json
import os
from unittest.mock import patch

import pytest

from cli_topsailai.workspace_agent_cli import run_workspace_agent_cli


def test_relative_folder_uses_startup_cwd(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=7) as launch:
        assert run_workspace_agent_cli(["project", "-m", "raw"], startup_cwd=str(tmp_path)) == 7
    launch.assert_called_once_with(
        str(folder), mode="raw", background=False, entrypoint_base=str(tmp_path),
        non_interactive=False,
    )


def test_missing_folder_is_rejected(tmp_path):
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(["missing"], startup_cwd=str(tmp_path)) == 3
    launch.assert_not_called()


@pytest.mark.parametrize("mechanism", ["raw", "tmux", "dtach"])
def test_background_forwards_each_selected_mechanism(tmp_path, mechanism):
    """Background launch forwards every supported mechanism unchanged."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([str(folder), "-b", "-m", mechanism]) == 0
    launch.assert_called_once_with(
        str(folder), mode=mechanism, background=True, entrypoint_base=os.getcwd(),
        non_interactive=False,
    )


def test_json_option_emits_foreground_receipt(tmp_path, capsys):
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(_folder, **kwargs):
        kwargs["receipt"].update(
            session_id="session-1", workspace=str(folder), mode="raw",
            background=False, resumed=False, launcher_pid=321,
            startup_confirmed=False, child_exit_code=0,
            launcher_exit_observed=True,
        )
        print("child output", file=kwargs["child_stdout"])
        return 0

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli([str(folder), "--json"]) == 0
    captured = capsys.readouterr()
    receipt = json.loads(captured.out)
    assert receipt["ok"] is True
    assert receipt["action"] == "agent"
    assert receipt["session_id"] == "session-1"
    assert receipt["pid"] == 321
    assert receipt["delivery_state"] == "launcher_exited"
    assert receipt["response"] == {
        "workspace": str(folder), "mode": "raw", "background": False,
        "resumed": False, "launcher_pid": 321, "log_path": None,
        "startup_confirmed": False, "child_exit_code": 0,
    }
    assert captured.err == "child output\n"


def test_json_foreground_pid_without_observed_exit_is_uncertain(tmp_path, capsys):
    """A spawned launcher is not reported exited when wait and cleanup are unresolved."""
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(_folder, **kwargs):
        kwargs["receipt"].update(
            session_id="session-1", workspace=str(folder), mode="raw",
            background=False, launcher_pid=321, spawn_confirmed=True,
            effect_uncertain=True,
        )
        return 6

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli([str(folder), "--json"]) == 6
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["delivery_state"] == "delivery_unknown"
    assert receipt["delivery_unknown"] is True
    assert "retry blindly" in receipt["message"]


def test_json_background_unconfirmed_effect_is_not_not_delivered(tmp_path, capsys):
    """An unresolved background acknowledgement preserves uncertain side effects."""
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(_folder, **kwargs):
        kwargs["receipt"].update(
            session_id="session-1", workspace=str(folder), mode="raw",
            background=True, submission_attempted=True, effect_uncertain=True,
        )
        return 6

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli([str(folder), "-b", "--json"]) == 6
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["delivery_state"] == "delivery_unknown"
    assert receipt["delivery_unknown"] is True


def test_default_mode_is_forwarded_without_auto(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(["project"], startup_cwd=str(tmp_path)) == 0
    launch.assert_called_once_with(
        str(folder), mode=None, background=False, entrypoint_base=str(tmp_path),
        non_interactive=False,
    )


def test_repeated_conflicting_modes_are_usage_errors(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli([str(folder), "-m", "raw", "-m", "tmux"]) == 2
    launch.assert_not_called()


def test_core_main_propagates_startup_cwd_to_workspace_agent(tmp_path, monkeypatch):
    """The real core dispatch forwards the caller startup directory."""
    from cli_topsailai import core
    target = tmp_path / "project"
    target.mkdir()
    seen = {}
    monkeypatch.setattr(core.main, "startup_cwd", str(tmp_path), raising=False)
    with patch("cli_topsailai.workspace_agent_cli.run_workspace_agent_cli", side_effect=lambda argv, startup_cwd: seen.update(argv=argv, startup_cwd=startup_cwd) or 17):
        with pytest.raises(SystemExit) as error:
            core.main(["workspace", "agent", "project", "-m", "raw"])
    assert error.value.code == 17
    assert seen == {"argv": ["project", "-m", "raw"], "startup_cwd": str(tmp_path)}


def test_omitted_folder_defaults_to_startup_cwd(tmp_path):
    """An omitted folder launches in the caller's working directory."""
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([], startup_cwd=str(tmp_path)) == 0
    launch.assert_called_once_with(
        str(tmp_path), mode=None, background=False, entrypoint_base=str(tmp_path),
        non_interactive=False,
    )


def test_omitted_folder_without_startup_cwd_uses_process_cwd(tmp_path, monkeypatch):
    """Without a recorded startup directory the process working directory is used."""
    monkeypatch.chdir(tmp_path)
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([]) == 0
    launch.assert_called_once_with(
        str(tmp_path), mode=None, background=False, entrypoint_base=str(tmp_path),
        non_interactive=False,
    )


@pytest.mark.parametrize(
    "argv, expected_mode, expected_background",
    [(["-m", "raw"], "raw", False), (["-b"], None, True), (["-b", "-m", "tmux"], "tmux", True)],
)
def test_options_only_invocation_uses_default_folder(
    tmp_path, argv, expected_mode, expected_background
):
    """Options without a folder still launch in the caller's working directory."""
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(argv, startup_cwd=str(tmp_path)) == 0
    launch.assert_called_once_with(
        str(tmp_path), mode=expected_mode, background=expected_background,
        entrypoint_base=str(tmp_path),
        non_interactive=False,
    )


@pytest.mark.parametrize("argv", [["folder", "extra"], ["folder", "--agent"], ["folder", "--session", "x"], ["folder", "--pid", "1"]])
def test_argument_error_matrix_is_usage_error(argv, capsys):
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(argv, startup_cwd="/tmp") == 2
    assert launch.call_count == 0
    assert capsys.readouterr().err


def test_dedicated_parser_help_is_offline_and_describes_background_contract(capsys):
    from cli_topsailai.workspace_agent_cli import build_parser
    with pytest.raises(SystemExit) as error:
        build_parser().parse_args(["--help"])
    assert error.value.code == 0
    output = capsys.readouterr().out
    normalized = " ".join(output.split())
    assert "Background mode is headless" in normalized
    assert "submission rather than readiness" in normalized


@pytest.mark.parametrize("tool, expected", [("tmux", "tmux"), ("dtach", "dtach"), (None, "raw")])
def test_real_capability_detection_selects_effective_mode(tool, expected, monkeypatch):
    from cli_topsailai import core
    def which(name):
        return "/usr/bin/" + name if name == tool else None
    monkeypatch.setattr(core.shutil, "which", which)
    assert core._detect_agent_mode() == expected


def test_target_path_forms_are_literal(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    spaced = tmp_path / "space folder"
    spaced.mkdir()
    numeric = tmp_path / "123"
    numeric.mkdir()
    dash = tmp_path / "-folder"
    dash.mkdir()
    monkeypatch.setenv("HOME", str(home))
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(["space folder"], startup_cwd=str(tmp_path)) == 0
        assert run_workspace_agent_cli(["123"], startup_cwd=str(tmp_path)) == 0
        assert run_workspace_agent_cli(["--", "-folder"], startup_cwd=str(tmp_path)) == 0
        assert run_workspace_agent_cli(["~"], startup_cwd=str(tmp_path)) == 0
    assert [call.args[0] for call in launch.call_args_list] == [
        str(spaced), str(numeric), str(dash), str(home)
    ]


def test_real_core_parser_resolves_relative_folder_against_startup_cwd(tmp_path, monkeypatch):
    from cli_topsailai import core
    target = tmp_path / "project"
    target.mkdir()
    monkeypatch.setattr(core.main, "startup_cwd", str(tmp_path), raising=False)
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        with pytest.raises(SystemExit) as error:
            core.main(["workspace", "agent", "project", "-m", "raw"])
    assert error.value.code == 0
    launch.assert_called_once_with(
        str(target), mode="raw", background=False, entrypoint_base=str(tmp_path),
        non_interactive=False,
    )


class _StatusChild:
    """Finite child double for status and wrapper contract tests."""

    def __init__(self, returncode):
        self.returncode = returncode
        self.calls = []

    def wait(self, timeout=None):
        self.calls.append(("wait", timeout))
        return self.returncode

    def poll(self):
        self.calls.append(("poll", None))
        return self.returncode

    def terminate(self):
        self.calls.append(("terminate", None))

    def kill(self):
        self.calls.append(("kill", None))


def test_status_matrix_and_output_channels(tmp_path, capsys):
    from cli_topsailai.agent_launch import launch_configured_agent
    for code in (0, 1, 2, 42, 127, 255, -2, -15):
        child = _StatusChild(returncode=code)
        with patch("cli_topsailai.agent_launch._apply_selected_model_environment", side_effect=lambda _: ({}, set())), \
             patch("cli_topsailai.agent_launch._session_id", return_value="fixed"):
            result = launch_configured_agent(str(tmp_path), mode="raw", spawn=lambda *a, **k: child)
        expected = code if code >= 0 else 128 + -code
        assert result == expected
        captured = capsys.readouterr()
        launch_line = (
            f"[INFO] Launching agent: workspace={tmp_path} mode=raw "
            "background=no session=fixed\n"
        )
        exit_line = (
            f"[INFO] Agent launcher exited: code={code} session=fixed\n"
            if code == 0
            else f"[ERROR] Agent launcher exited: code={code} session=fixed\n"
        )
        assert captured.out == launch_line + (exit_line if code == 0 else "")
        assert captured.err == ("" if code == 0 else exit_line)
        assert child.calls == [("wait", None)]


def test_wrapper_exit_does_not_terminate_server_or_claim_completion(tmp_path, capsys):
    from cli_topsailai.agent_launch import launch_configured_agent
    child = _StatusChild(returncode=0)
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment", side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="fixed"), \
         patch("cli_topsailai.agent_launch._wrap_command_for_agent_mode", return_value="tmux command") as wrap:
        assert launch_configured_agent(str(tmp_path), mode="tmux", spawn=lambda *a, **k: child) == 0
    assert child.calls == [("wait", None)]
    output = capsys.readouterr()
    assert "completed" not in output.out.lower() + output.err.lower()
    wrap.assert_called_once()


def test_non_interactive_flag_is_forwarded_to_the_launch(tmp_path):
    """The flag reaches the launch boundary instead of being parsed and dropped."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--non-interactive"], startup_cwd=str(tmp_path)
        ) == 0
    launch.assert_called_once_with(
        str(folder), mode=None, background=False, entrypoint_base=str(tmp_path),
        non_interactive=True,
    )


def test_non_interactive_flag_is_forwarded_in_json_mode(tmp_path):
    """JSON mode forwards the flag through the same boundary."""
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(folder_arg, **kwargs):
        kwargs["receipt"].update(session_id="s", launcher_pid=1, child_exit_code=0)
        return 0

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch) as boundary:
        assert run_workspace_agent_cli(
            [str(folder), "--non-interactive", "--json"], startup_cwd=str(tmp_path)
        ) == 0
    assert boundary.call_args.kwargs["non_interactive"] is True


def test_non_interactive_flag_is_forwarded_in_background_mode(tmp_path):
    """Background submission carries the flag to the detached supervisor."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "-b", "--non-interactive"], startup_cwd=str(tmp_path)
        ) == 0
    assert launch.call_args.kwargs["non_interactive"] is True
    assert launch.call_args.kwargs["background"] is True


def test_non_interactive_flag_is_optional_and_defaults_to_off(tmp_path):
    """Omitting the flag keeps the previous launch request unchanged."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([str(folder)], startup_cwd=str(tmp_path)) == 0
    assert launch.call_args.kwargs["non_interactive"] is False


def test_non_interactive_flag_does_not_change_the_agent_interactive_mode(tmp_path):
    """The flag governs the launch only and never touches the agent's own mode.

    The agent's internal interactive mode is an environment concern, so the
    proof is that the launched environment is identical with and without the
    flag rather than that the variable is absent from the ambient environment.
    """
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(non_interactive):
        child = _StatusChild(returncode=0)
        calls = []

        def spawn(argv, **kwargs):
            calls.append((argv, kwargs))
            return child

        with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
                   side_effect=lambda _: ({}, set())), \
             patch("cli_topsailai.agent_launch._session_id", return_value="fixed"):
            from cli_topsailai.agent_launch import launch_configured_agent
            assert launch_configured_agent(
                str(folder), mode="raw", spawn=spawn,
                non_interactive=non_interactive,
            ) == 0
        return calls[0]

    plain_argv, plain_kwargs = launch(False)
    flagged_argv, flagged_kwargs = launch(True)

    assert flagged_argv == plain_argv + ["--non-interactive"]
    # Only the argv differs; the environment the agent receives is untouched.
    assert flagged_kwargs["env"] == plain_kwargs["env"]


def test_non_interactive_flag_is_absent_from_argv_when_not_requested(tmp_path):
    """A launch without the flag produces the historical argv exactly."""
    folder = tmp_path / "project"
    folder.mkdir()
    child = _StatusChild(returncode=0)
    calls = []

    def spawn(argv, **kwargs):
        calls.append((argv, kwargs))
        return child

    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="fixed"):
        from cli_topsailai.agent_launch import launch_configured_agent
        assert launch_configured_agent(str(folder), mode="raw", spawn=spawn) == 0
    assert calls[0][0] == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "fixed",
    ]


def test_resume_launcher_argv_carries_session_id_and_clear_flag():
    """A resume runs the launcher with its driver and the clear flag."""
    from cli_topsailai.agent_launch_command import launcher_command

    assert launcher_command(
        "s", launcher_driver="topsailai_agent_chats",
        clear_opening_context=True, non_interactive=True,
    ) == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "s",
        "--non-interactive", "--driver", "topsailai_agent_chats",
        "--clear-opening-context",
    ]
    assert launcher_command("s", non_interactive=True) == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "s",
        "--non-interactive",
    ]


# Initial task forwarding: keep the task on the fresh-launch command contract.
def test_task_is_forwarded_without_normalizing_multiline_unicode(tmp_path):
    """The public parser preserves the exact first-task text."""
    folder = tmp_path / "project"
    folder.mkdir()
    task = "检查项目\n修复失败测试 🚀"
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--task", task], startup_cwd=str(tmp_path)
        ) == 0
    launch.assert_called_once_with(
        str(folder), mode=None, background=False, entrypoint_base=str(tmp_path),
        non_interactive=False, task=task,
    )


@pytest.mark.parametrize("task", ["", " ", "\n\t"])
def test_blank_task_is_a_usage_error_before_launch(tmp_path, capsys, task):
    """An explicit task must contain at least one non-whitespace character."""
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(
            [str(tmp_path), "--task", task], startup_cwd=str(tmp_path)
        ) == 2
    launch.assert_not_called()
    assert "--task must contain a non-whitespace message" in capsys.readouterr().err


def test_json_task_is_forwarded_but_never_copied_into_receipt(tmp_path, capsys):
    """Structured launch output does not disclose the first-task text."""
    task = "private task marker 9d6e"

    def launch(_folder, **kwargs):
        assert kwargs["task"] == task
        kwargs["receipt"].update(
            session_id="s", workspace=str(tmp_path), mode="raw",
            background=False, child_exit_code=0, launcher_exit_observed=True,
        )
        return 0

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli(
            [str(tmp_path), "--task", task, "--json"], startup_cwd=str(tmp_path)
        ) == 0
    captured = capsys.readouterr()
    assert task not in captured.out
    assert task not in captured.err
    assert json.loads(captured.out)["ok"] is True


def test_foreground_launcher_argv_contains_exact_task(tmp_path):
    """The fresh launcher receives the task as one exact argv value."""
    from cli_topsailai.agent_launch import launch_configured_agent

    task = "first line\n第二行"
    child = _StatusChild(returncode=0)
    calls = []
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="fixed"):
        assert launch_configured_agent(
            str(tmp_path), mode="raw", task=task,
            spawn=lambda argv, **kwargs: calls.append((argv, kwargs)) or child,
        ) == 0
    assert calls[0][0] == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "fixed",
        "--task", task,
    ]
    assert task not in calls[0][1]["env"].values()


def test_resume_launcher_argv_has_no_task():
    """A resume launcher argv carries no initial task flag."""
    from cli_topsailai.agent_launch_command import launcher_command

    argv = launcher_command(
        "s", launcher_driver="topsailai_agent_chats",
        clear_opening_context=True, non_interactive=True,
    )
    assert "--task" not in argv
    assert argv == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "s",
        "--non-interactive", "--driver", "topsailai_agent_chats",
        "--clear-opening-context",
    ]


def test_driver_option_is_forwarded_as_launcher_driver(tmp_path):
    """--driver reaches the launch boundary as the launcher's own driver."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--driver", "topsailai_agent_chat"]) == 0
    launch.assert_called_once_with(
        str(folder), mode=None, background=False, entrypoint_base=os.getcwd(),
        non_interactive=False, launcher_driver="topsailai_agent_chat",
    )


def test_absent_driver_option_keeps_the_historical_call_shape(tmp_path):
    """An omitted --driver must not add a keyword the launch never received."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([str(folder)]) == 0
    launch.assert_called_once_with(
        str(folder), mode=None, background=False, entrypoint_base=os.getcwd(),
        non_interactive=False,
    )


def test_driver_option_is_forwarded_in_background_mode(tmp_path):
    """Background submission carries the driver into the supervisor request."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "-b", "--driver", "topsailai_agent_chat"]) == 0
    launch.assert_called_once_with(
        str(folder), mode=None, background=True, entrypoint_base=os.getcwd(),
        non_interactive=False, launcher_driver="topsailai_agent_chat",
    )


def test_json_receipt_publishes_driver_only_when_selected(tmp_path, capsys):
    """The receipt names the driver only when the caller chose one."""
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(_folder, **kwargs):
        kwargs["receipt"].update(
            workspace=str(folder), mode="raw", background=False, resumed=False,
            launcher_pid=321, startup_confirmed=False, child_exit_code=0,
            launcher_exit_observed=True,
        )
        return 0

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli(
            [str(folder), "--json", "--driver", "topsailai_agent_chat"]) == 0
    selected = json.loads(capsys.readouterr().out)
    assert selected["response"]["driver"] == "topsailai_agent_chat"

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli([str(folder), "--json"]) == 0
    inherited = json.loads(capsys.readouterr().out)
    assert "driver" not in inherited["response"]


def test_foreground_launcher_argv_carries_the_selected_driver(tmp_path):
    """A fresh launcher receives --driver before --task."""
    from cli_topsailai.agent_launch import launch_configured_agent

    child = _StatusChild(returncode=0)
    calls = []
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="fixed"):
        assert launch_configured_agent(
            str(tmp_path), mode="raw", launcher_driver="topsailai_agent_chat",
            non_interactive=True, task="t",
            spawn=lambda argv, **kwargs: calls.append((argv, kwargs)) or child,
        ) == 0
    assert calls[0][0] == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "fixed",
        "--non-interactive", "--driver", "topsailai_agent_chat", "--task", "t",
    ]


def test_wrapped_launcher_command_quotes_a_multi_word_driver(tmp_path):
    """A driver value is a command line, so the wrapped shell command quotes it."""
    from cli_topsailai.agent_launch import launch_configured_agent

    child = _StatusChild(returncode=0)
    calls = []
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="fixed"), \
         patch("cli_topsailai.agent_launch._wrap_command_for_agent_mode",
               side_effect=lambda command, mode, forwarded: command) as wrap:
        assert launch_configured_agent(
            str(tmp_path), mode="dtach", launcher_driver="python app.py",
            spawn=lambda argv, **kwargs: calls.append((argv, kwargs)) or child,
        ) == 0
    wrapped = wrap.call_args[0][0]
    assert "--driver 'python app.py'" in wrapped
    assert calls[0][1]["shell"] is True


def test_background_supervisor_request_carries_the_selected_driver(tmp_path):
    """The supervisor request is the only channel a detached launch has."""
    from cli_topsailai import agent_launch_background as bg

    seen = {}
    original = bg.launcher_command

    def spy(session_id, **kwargs):
        seen.update(kwargs)
        return original(session_id, **kwargs)

    def popen(command, **kwargs):
        seen["command"] = command
        raise RuntimeError("stop-after-argv")

    with patch.object(bg, "launcher_command", side_effect=spy):
        # _supervise reports failures through its ack channel instead of
        # raising, so the captured argv is the observable result here.
        bg._supervise(
            {"session_id": "s", "folder": str(tmp_path),
             "log_path": str(tmp_path / "launch.log"),
             "launcher_driver": "topsailai_agent_chat",
             "non_interactive": True, "task": "t"},
            -1, popen=popen,
        )
    assert seen["launcher_driver"] == "topsailai_agent_chat"
    assert seen["command"] == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "s",
        "--non-interactive", "--driver", "topsailai_agent_chat", "--task", "t",
    ]


def test_terminal_request_carries_the_selected_driver(tmp_path):
    """The terminal transport request must carry the driver like the raw one."""
    from cli_topsailai import agent_launch_terminal as terminal

    written = {}

    class _Attempt:
        control_path = tmp_path / "control"
        record_path = tmp_path / "record"
        token = "token"
        request_path = tmp_path / "request.json"

        class directory:
            name = "attempt-1"

    with patch.object(terminal, "prepare_attempt", return_value=_Attempt()), \
         patch.object(terminal, "write_request",
                      side_effect=lambda path, request: written.update(request)), \
         patch.object(terminal, "open_listener", side_effect=RuntimeError("stop")):
        with pytest.raises(RuntimeError):
            terminal.submit_terminal(
                str(tmp_path), "s", mechanism="tmux",
                launcher_driver="topsailai_agent_chat",
                non_interactive=True, task="t",
            )
    assert written["launcher_driver"] == "topsailai_agent_chat"
    assert written["non_interactive"] is True
    assert written["task"] == "t"


def test_session_id_option_is_forwarded_to_the_launch(tmp_path):
    """A caller-fixed identity reaches the launch boundary unchanged."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.process_liveness.session_liveness", return_value="idle"), \
         patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--session-id", "bot-weixin"]) == 0
    kwargs = launch.call_args.kwargs
    assert kwargs["session_id"] == "bot-weixin"
    assert callable(kwargs["prelaunch_check"])


def test_absent_session_id_option_keeps_the_historical_call_shape(tmp_path):
    """An omitted --session-id must not add identity keywords."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([str(folder)]) == 0
    kwargs = launch.call_args.kwargs
    assert "session_id" not in kwargs
    assert "prelaunch_check" not in kwargs


@pytest.mark.parametrize("identity", ["bad.id", "bad/id", "bad id", ""])
def test_unusable_session_id_is_rejected_before_any_launch(tmp_path, capsys, identity):
    """A dotted or malformed identity never reaches a filename."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--session-id", identity]) == 2
    assert launch.call_count == 0
    assert capsys.readouterr().err


def test_unusable_session_id_emits_a_usage_error_receipt(tmp_path, capsys):
    """The JSON path reports the rejection as a parseable document."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--json", "--session-id", "bad.id"]) == 2
    assert launch.call_count == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["error_code"] == "usage_error"


def test_env_option_is_forwarded_to_the_launch(tmp_path):
    """Caller-supplied environment values reach the launch boundary."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--env", "A=1", "--env", "B=two"]) == 0
    assert launch.call_args.kwargs["env_overrides"] == {"A": "1", "B": "two"}


def test_absent_env_option_keeps_the_historical_call_shape(tmp_path):
    """An omitted --env must not add an empty override mapping."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent", return_value=0) as launch:
        assert run_workspace_agent_cli([str(folder)]) == 0
    assert "env_overrides" not in launch.call_args.kwargs


@pytest.mark.parametrize(
    "entry", ["NOEQUALS", "=value", "1BAD=x", "TOPSAILAI_SESSION_ID=other", "SESSION_ID=other"],
)
def test_unusable_env_entry_is_rejected_before_any_launch(tmp_path, capsys, entry):
    """A malformed or identity-bearing --env entry never reaches the launcher."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli([str(folder), "--env", entry]) == 2
    assert launch.call_count == 0
    assert capsys.readouterr().err


def test_conflicting_env_repeat_is_rejected_before_any_launch(tmp_path, capsys):
    """Two different values for one name cannot both be honored."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--env", "A=1", "--env", "A=2"]) == 2
    assert launch.call_count == 0
    assert "conflicting" in capsys.readouterr().err


@pytest.mark.parametrize("state", ["live", "unknown"])
def test_unreusable_identity_is_refused_with_exit_four(tmp_path, capsys, state):
    """A live or unverifiable identity is refused instead of being reused."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.process_liveness.session_liveness", return_value=state), \
         patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--session-id", "bot-weixin"]) == 4
    assert launch.call_count == 0
    assert "refused" in capsys.readouterr().err


@pytest.mark.parametrize("state", ["live", "unknown"])
def test_unreusable_identity_receipt_names_the_conflict(tmp_path, capsys, state):
    """The JSON refusal is a parseable document naming the conflict."""
    folder = tmp_path / "project"
    folder.mkdir()
    with patch("cli_topsailai.process_liveness.session_liveness", return_value=state), \
         patch("cli_topsailai.agent_launch.launch_configured_agent") as launch:
        assert run_workspace_agent_cli(
            [str(folder), "--json", "--session-id", "bot-weixin"]) == 4
    assert launch.call_count == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is False
    assert receipt["error_code"] == "identity_conflict"
    assert receipt["session_id"] == "bot-weixin"


def test_late_identity_conflict_is_reported_as_a_conflict(tmp_path, capsys):
    """A session that starts between preparation and spawn is still refused."""
    folder = tmp_path / "project"
    folder.mkdir()
    states = iter(["idle", "live"])

    def launch(_folder, **kwargs):
        assert kwargs["prelaunch_check"]() == 4
        kwargs["receipt"].update(identity_conflict="Session bot-weixin is already running")
        return 4

    with patch("cli_topsailai.process_liveness.session_liveness",
               side_effect=lambda _id: next(states)), \
         patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli(
            [str(folder), "--json", "--session-id", "bot-weixin"]) == 4
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["error_code"] == "identity_conflict"


def test_receipt_publishes_the_honored_identity_and_env_names(tmp_path, capsys):
    """The receipt names the effective identity and never discloses a value."""
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(_folder, **kwargs):
        kwargs["receipt"].update(
            session_id="bot-weixin", workspace=str(folder), mode="raw",
            background=False, resumed=False, launcher_pid=321,
            startup_confirmed=False, child_exit_code=0,
            launcher_exit_observed=True,
        )
        return 0

    with patch("cli_topsailai.process_liveness.session_liveness", return_value="idle"), \
         patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli(
            [str(folder), "--json", "--session-id", "bot-weixin",
             "--env", "SECRET_TOKEN=s3cr3t"]) == 0
    captured = capsys.readouterr().out
    receipt = json.loads(captured)
    assert receipt["session_id"] == "bot-weixin"
    assert receipt["response"]["env_overrides"] == ["SECRET_TOKEN"]
    assert "s3cr3t" not in captured


def test_receipt_omits_env_overrides_when_none_were_supplied(tmp_path, capsys):
    """A launch without overrides keeps the historical receipt shape."""
    folder = tmp_path / "project"
    folder.mkdir()

    def launch(_folder, **kwargs):
        kwargs["receipt"].update(
            session_id="s", workspace=str(folder), mode="raw", background=False,
            resumed=False, launcher_pid=1, startup_confirmed=False,
            child_exit_code=0, launcher_exit_observed=True,
        )
        return 0

    with patch("cli_topsailai.agent_launch.launch_configured_agent", side_effect=launch):
        assert run_workspace_agent_cli([str(folder), "--json"]) == 0
    assert "env_overrides" not in json.loads(capsys.readouterr().out)["response"]


def test_fixed_identity_launcher_argv_carries_identity_and_env(tmp_path):
    """The real launcher argv carries the identity and every --env pair."""
    from cli_topsailai.agent_launch import launch_configured_agent

    child = _StatusChild(returncode=0)
    calls = []
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="minted"):
        assert launch_configured_agent(
            str(tmp_path), mode="raw", session_id="bot-weixin",
            env_overrides={"A": "1", "B": "two"},
            spawn=lambda argv, **kwargs: calls.append(argv) or child,
        ) == 0
    assert calls[0] == [
        "topsailai_launch_agent", "--subprocess", "--session-id", "bot-weixin",
        "--env", "A=1", "--env", "B=two",
    ]


def test_fixed_identity_fresh_launch_is_not_reported_as_resumed(tmp_path):
    """A caller-fixed fresh launch is not a resume."""
    from cli_topsailai.agent_launch import launch_configured_agent

    child = _StatusChild(returncode=0)
    facts = {}
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="minted"):
        assert launch_configured_agent(
            str(tmp_path), mode="raw", session_id="bot-weixin",
            receipt=facts, spawn=lambda *a, **k: child,
        ) == 0
    assert facts["session_id"] == "bot-weixin"
    assert facts["resumed"] is False


def test_prelaunch_check_refuses_before_the_child_is_spawned(tmp_path):
    """The late revalidation runs before any process exists."""
    from cli_topsailai.agent_launch import launch_configured_agent

    spawned = []
    with patch("cli_topsailai.agent_launch._apply_selected_model_environment",
               side_effect=lambda _: ({}, set())), \
         patch("cli_topsailai.agent_launch._session_id", return_value="minted"):
        code = launch_configured_agent(
            str(tmp_path), mode="raw", session_id="bot-weixin",
            prelaunch_check=lambda: 4,
            spawn=lambda *a, **k: spawned.append(a) or _StatusChild(returncode=0),
        )
    assert code == 4
    assert spawned == []
