"""Unit tests for topsailai_send_control.py CLI."""
from contextlib import ExitStack

import json
import os
import socket
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure cli/ is importable.
CLI_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(CLI_DIR))

import topsailai_send_control as cli_module
from topsailai_send_control import (
    build_socket_path,
    discover_socket_paths,
    format_human_response,
    send_control_request,
)


#: Listening sockets opened by a test, closed by the autouse fixture below.
_LISTENING = []


@pytest.fixture(autouse=True)
def _close_listening_sockets():
    """Close every listening socket a test opened, so no descriptor leaks."""
    yield
    while _LISTENING:
        _LISTENING.pop().close()


def _listen(path):
    """Bind and listen on a real UDS so the liveness probe accepts it.

    Discovery now asks whether a server accepts connections, not whether a file
    exists, so a fixture must be a real endpoint. A regular file is exactly the
    stale shape the filter is meant to reject.
    """
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    sock.listen(8)
    _LISTENING.append(sock)
    return path


class TestBuildSocketPath:
    def test_build(self, tmp_path):
        path = build_socket_path(str(tmp_path), "abc", "123")
        assert ".session.sock" in path
        assert path.endswith("abc.123.session.sock")
        assert os.path.isabs(path)

    def test_session_id_with_dots(self, tmp_path):
        path = build_socket_path(str(tmp_path), "my.session", "456")
        assert path.endswith("my.session.456.session.sock")

class TestDiscoverSocketPaths:
    def test_specific_session_and_pid(self, tmp_path):
        stdout = tmp_path / "abc.123.session.stdout"
        stdout.write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        result = discover_socket_paths(
            str(tmp_path),
            session_id="abc",
            pid="123",
        )
        assert len(result) == 1
        assert result[0].endswith("abc.123.session.sock")

    def test_skips_missing_sockets(self, tmp_path):
        stdout = tmp_path / "abc.123.session.stdout"
        stdout.write_text("")

        result = discover_socket_paths(
            str(tmp_path),
            session_id="abc",
            pid="123",
        )
        assert result == []

    def test_all_sessions_sorted_by_mtime(self, tmp_path):
        older = tmp_path / "abc.123.session.stdout"
        older.write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        newer = tmp_path / "def.456.session.stdout"
        newer.write_text("")
        _listen(tmp_path / "def.456.session.sock")

        import time
        time.sleep(0.01)
        newer.touch()

        result = discover_socket_paths(
            str(tmp_path),
            session_id=None,
            pid=None,
        )
        assert len(result) == 2
        assert result[0].endswith("def.456.session.sock")
        assert result[1].endswith("abc.123.session.sock")

    def test_task_stdout(self, tmp_path):
        stdout = tmp_path / "abc.123.step-1.task.stdout"
        stdout.write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        result = discover_socket_paths(
            str(tmp_path),
            session_id="abc",
            pid="123",
        )
        assert len(result) == 1
        assert result[0].endswith("abc.123.session.sock")

    def test_filter_by_session(self, tmp_path):
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        (tmp_path / "def.456.session.stdout").write_text("")
        _listen(tmp_path / "def.456.session.sock")

        result = discover_socket_paths(
            str(tmp_path),
            session_id="abc",
            pid=None,
        )
        assert len(result) == 1
        assert result[0].endswith("abc.123.session.sock")

    def test_filter_by_pid(self, tmp_path):
        (tmp_path / "abc.123.step-1.task.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        (tmp_path / "abc.456.step-2.task.stdout").write_text("")
        _listen(tmp_path / "abc.456.session.sock")

        result = discover_socket_paths(
            str(tmp_path),
            session_id=None,
            pid="123",
        )
        assert len(result) == 1
        assert result[0].endswith("abc.123.session.sock")

    def test_no_task_folder(self, tmp_path):
        nonexistent = tmp_path / "does_not_exist"
        result = discover_socket_paths(str(nonexistent))
        assert result == []

    def test_ignores_non_stdout_files(self, tmp_path):
        (tmp_path / "abc.123.session.stderr").write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        result = discover_socket_paths(str(tmp_path))
        assert result == []


class TestStaleSocketIsNotATarget:
    """A socket file whose owner is gone must never be reported as a target.

    A socket file survives a crash, a ``SIGKILL`` and an ``os._exit``, so its
    existence proves only that a channel once existed. Discovery must ask
    whether a server accepts connections, not whether a file is present.
    """

    def _stale(self, tmp_path, session_id="wa-dead", pid="999999999"):
        """Create a stdout file plus a socket file with no listener."""
        (tmp_path / f"{session_id}.{pid}.session.stdout").write_text("")
        stale = tmp_path / f"{session_id}.{pid}.session.sock"
        stale.write_text("")
        return stale

    def test_stale_socket_with_dead_owner_is_excluded(self, tmp_path):
        self._stale(tmp_path)

        assert discover_socket_paths(str(tmp_path)) == []

    def test_stale_socket_is_counted_as_unreachable(self, tmp_path):
        """The counts must distinguish "nothing matched" from "all endpoints gone"."""
        self._stale(tmp_path)

        targets, matched, unreachable = cli_module._discover(str(tmp_path))

        assert targets == []
        assert matched == 1
        assert unreachable == 1

    def test_live_socket_is_kept(self, tmp_path):
        """The filter must not drop a real endpoint."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        targets, matched, unreachable = cli_module._discover(str(tmp_path))

        assert len(targets) == 1
        assert matched == 1
        assert unreachable == 0

    def test_stale_socket_is_excluded_while_a_live_one_survives(self, tmp_path):
        """One dead endpoint must not hide or displace a live one."""
        self._stale(tmp_path)
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        targets = discover_socket_paths(str(tmp_path))

        assert len(targets) == 1
        assert targets[0].endswith("abc.123.session.sock")

    def test_missing_socket_file_is_still_excluded(self, tmp_path):
        """A path that does not exist cannot be reached, whatever the owner does."""
        (tmp_path / "abc.123.session.stdout").write_text("")

        targets, matched, unreachable = cli_module._discover(str(tmp_path))

        assert targets == []
        assert matched == 1
        assert unreachable == 1

    def test_failed_probe_with_a_live_owner_is_kept(self, tmp_path):
        """A probe can miss a server between bind() and listen().

        Dropping a live session is worse than one wasted connect, so a failed
        probe alone must not remove the candidate.
        """
        live_pid = str(os.getpid())
        (tmp_path / f"abc.{live_pid}.session.stdout").write_text("")
        (tmp_path / f"abc.{live_pid}.session.sock").write_text("")

        targets, matched, unreachable = cli_module._discover(
            str(tmp_path), pid=live_pid,
        )

        assert len(targets) == 1
        assert matched == 1
        assert unreachable == 0

    def test_unclassifiable_owner_is_kept(self, tmp_path):
        """An unanswerable liveness question must not be read as absence."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        (tmp_path / "abc.123.session.sock").write_text("")

        assert cli_module._endpoint_is_reachable(
            str(tmp_path / "abc.123.session.sock"), None,
        ) is True

    def test_all_endpoints_gone_reports_the_real_reason(self, tmp_path, capsys):
        """The message must not claim nothing matched when files did match."""
        self._stale(tmp_path)

        with patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path)):
            with patch.object(sys, "argv", ["script", "-c", "heartbeat"]):
                code = cli_module.main()

        assert code == 1
        err = capsys.readouterr().err
        assert "every control endpoint is gone" in err
        assert "No matching session/task stdout file" not in err

    def test_nothing_matched_keeps_the_original_message(self, tmp_path, capsys):
        """A genuinely empty folder keeps the pre-change wording."""
        with patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path)):
            with patch.object(sys, "argv", ["script", "-c", "heartbeat"]):
                code = cli_module.main()

        assert code == 1
        assert "No matching session/task stdout file" in capsys.readouterr().err

    def test_stale_endpoint_is_never_sent_to(self, tmp_path):
        """A dead endpoint must not consume a send attempt."""
        self._stale(tmp_path)
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        with patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path)):
            with patch.object(cli_module, "send_control_request", mock_send):
                with patch.object(sys, "argv", ["script", "-c", "heartbeat"]):
                    code = cli_module.main()

        assert code == 1
        mock_send.assert_not_called()

class TestSendControlRequest:
    def test_shared_transport_export(self):
        """The old helper delegates to the same hardened public protocol."""
        from cli_topsailai import runtime_control
        assert send_control_request is runtime_control.send_control_request

    @pytest.mark.parametrize("status", ["ok", "error"])
    def test_valid_response_compatibility(self, monkeypatch, status):
        """Correlated rejection remains a transport-success tuple."""
        from cli_topsailai import runtime_control as transport
        response = {"request_id": "id", "status": status}
        def deliver(*args, **kwargs):
            """Simulate structured response without opening a real endpoint."""
            if status == "error":
                raise transport.ControlDeliveryError("rejected", "control_rejected",
                                                     6, "id", False, response)
            return transport.ControlDeliveryResult("id", response)
        monkeypatch.setattr(transport, "send_to_control", deliver)
        assert send_control_request("/fixture/control.sock", "hard_interrupt", {}, 5) == (True, response)

    def test_protocol_failure_compatibility(self, monkeypatch):
        """Malformed correlation remains failure in the old tuple."""
        from cli_topsailai import runtime_control as transport
        def deliver(*args, **kwargs):
            """Reject untrusted response via structured facts."""
            raise transport.ControlDeliveryError("invalid response", "invalid_response", 6)
        monkeypatch.setattr(transport, "send_to_control", deliver)
        assert send_control_request("/fixture/control.sock", "hard_interrupt", {}, 5) == (False, {"error": "invalid response"})


class TestFormatHumanResponse:
    def test_ok_without_result(self):
        text = format_human_response({"status": "ok", "request_id": "abc"}, color=False)
        assert text == "status: ok    request_id: abc"

    def test_ok_with_result(self):
        text = format_human_response({
            "status": "ok",
            "request_id": "abc",
            "result": {"count": 3},
        }, color=False)
        assert "status: ok" in text
        assert "request_id: abc" in text
        assert '  "count": 3' in text

    def test_multiline_string_result_keeps_real_newlines(self):
        """Instruction help output must not be escaped into one line."""
        result = "-----\nInstructions:\n\n  /env.set\n    - set_env\n-----"
        text = format_human_response(
            {"status": "ok", "request_id": "abc", "result": result}, color=False)
        assert result in text
        assert "\\n" not in text
        assert text.endswith(result)

    def test_error(self):
        text = format_human_response({
            "status": "error",
            "request_id": "abc",
            "error": "unknown action",
        }, color=False)
        assert text == "status: error    request_id: abc\nerror: unknown action"

    def test_error_still_prints_non_empty_result(self):
        """A non-empty result is never hidden, even when the status is error."""
        text = format_human_response({
            "status": "error",
            "request_id": "abc",
            "error": "boom",
            "result": "line1\nline2",
        }, color=False)
        assert "error: boom" in text
        assert "line1\nline2" in text

    def test_unknown_status(self):
        text = format_human_response({"request_id": "abc"}, color=False)
        assert "status: unknown" in text

    def test_unknown_status_still_prints_result(self):
        text = format_human_response(
            {"request_id": "abc", "result": {"state": "queued"}}, color=False)
        assert "status: unknown" in text
        assert '"state": "queued"' in text

    @pytest.mark.parametrize("result", [None, "", "   ", {}, [], ()])
    def test_empty_result_is_omitted(self, result):
        """Only an empty result may be hidden."""
        text = format_human_response(
            {"status": "ok", "request_id": "abc", "result": result}, color=False)
        assert text == "status: ok    request_id: abc"

    def test_ansi_and_control_characters_are_stripped(self):
        text = format_human_response({
            "status": "ok",
            "request_id": "abc",
            "result": "\x1b[31mred\x1b[0m\x00ok\r\nnext",
        }, color=False)
        assert "\x1b" not in text
        assert "\x00" not in text
        assert "redok" in text

    def test_error_text_is_sanitized(self):
        text = format_human_response({
            "status": "error",
            "request_id": "abc",
            "error": "\x1b[2Jcleared",
        }, color=False)
        assert "\x1b" not in text
        assert "cleared" in text

    def test_color_disabled_emits_no_escape_codes(self):
        text = format_human_response(
            {"status": "ok", "request_id": "abc", "result": "x"}, color=False)
        assert "\x1b" not in text

    def test_color_enabled_emits_escape_codes(self):
        text = format_human_response(
            {"status": "ok", "request_id": "abc", "result": "x"}, color=True)
        assert "\x1b" in text

    def test_no_color_environment_disables_color(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
        text = format_human_response({"status": "ok", "request_id": "abc"})
        assert "\x1b" not in text

    def test_non_tty_disables_color(self, monkeypatch):
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
        text = format_human_response({"status": "ok", "request_id": "abc"})
        assert "\x1b" not in text


class TestGetParams:
    def test_control_actions_match_the_fallback_list(self):
        """Discovery must agree with the built-in list used when it is unavailable."""
        from cli_topsailai.runtime_cli import _FALLBACK_CONTROL_ACTIONS

        assert cli_module.get_control_actions() == sorted(_FALLBACK_CONTROL_ACTIONS)

    def test_control_actions_fall_back_when_the_registry_is_unavailable(self):
        """An unavailable registry must degrade to the built-in list, not crash."""
        from cli_topsailai import runtime_cli

        with patch("cli_topsailai.runtime_control.get_control_actions",
                   side_effect=ImportError("registry unavailable")):
            assert runtime_cli._help_control_actions() == runtime_cli._FALLBACK_CONTROL_ACTIONS

    def test_call_instruction_command_is_accepted(self):
        with patch.object(sys, "argv", ["script", "-c", "call_instruction", "--all"]):
            params = cli_module.get_params()

        assert params["command"] == "call_instruction"

    def test_invalid_json_args_exits(self, capsys):
        with patch.object(sys, "argv", ["script", "-c", "hard_interrupt", "-a", "not-json"]):
            with pytest.raises(SystemExit) as exc_info:
                cli_module.get_params()
            assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "not-json" in captured.err

    def test_non_object_args_exits(self, capsys):
        with patch.object(sys, "argv", ["script", "-c", "hard_interrupt", "-a", "[1, 2]"]):
            with pytest.raises(SystemExit) as exc_info:
                cli_module.get_params()
            assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "[1, 2]" in captured.err

    def test_valid_args(self):
        with patch.object(sys, "argv", [
            "script",
            "-s", "abc",
            "-p", "123",
            "-c", "hard_interrupt",
            "-a", '{"reason": "test"}',
            "--timeout", "10.0",
            "--json",
        ]):
            params = cli_module.get_params()

        assert params["session_id"] == "abc"
        assert params["pid"] == "123"
        assert params["command"] == "hard_interrupt"
        assert params["payload"] == {"reason": "test"}
        assert params["timeout"] == 10.0
        assert params["json_output"] is True

    def test_empty_args_default_to_empty_object(self):
        with patch.object(
            sys,
            "argv",
            ["script", "-c", "hard_interrupt", "-a", "", "--all"],
        ):
            params = cli_module.get_params()

        assert params["payload"] == {}

    def test_unknown_command_rejected(self):
        with patch.object(sys, "argv", ["script", "-c", "unknown_action"]):
            with pytest.raises(SystemExit):
                cli_module.get_params()


class TestMain:
    def _run_main(self, argv, tmp_path, mock_send=None):
        """Run the CLI main with patched task folder and argv."""
        patches = [
            patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path)),
            patch.object(sys, "argv", argv),
        ]
        if mock_send is not None:
            patches.append(patch.object(cli_module, "send_control_request", mock_send))

        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            return cli_module.main()

    def test_no_matches_exits_nonzero(self, tmp_path, capsys):
        code = self._run_main(
            ["script", "-s", "missing", "-p", "99999", "-c", "hard_interrupt"],
            tmp_path,
        )
        assert code != 0
        captured = capsys.readouterr()
        assert "No matching" in captured.err

    def test_successful_send_readable_by_default(self, tmp_path, capsys):
        """The default output is readable text, not escaped JSON."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        mock_response = {
            "request_id": "server-id",
            "status": "ok",
            "result": {"handled": True},
        }
        mock_send = MagicMock(return_value=(True, mock_response))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "hard_interrupt"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        captured = capsys.readouterr()
        output = captured.out
        assert "status: ok" in output
        assert "request_id: server-id" in output
        assert '  "handled": true' in output
        assert '"request_id": "server-id"' not in output

    def test_default_output_keeps_multiline_result_readable(self, tmp_path, capsys):
        """A multi-line instruction result must not be escaped into one line."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        result = "-----\nInstructions:\n\n  /env.set\n    - set_env\n-----"
        mock_send = MagicMock(return_value=(True, {
            "request_id": "server-id",
            "status": "ok",
            "result": result,
        }))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "call_instruction"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        output = capsys.readouterr().out
        assert result in output
        assert "\\n" not in output

    def test_default_output_prints_result_for_error_status(self, tmp_path, capsys):
        """A non-empty result is printed even when the status is not ok."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        mock_send = MagicMock(return_value=(True, {
            "request_id": "server-id",
            "status": "error",
            "error": "unknown action",
            "result": {"detail": "kept"},
        }))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "hard_interrupt"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code != 0
        output = capsys.readouterr().out
        assert "error: unknown action" in output
        assert '"detail": "kept"' in output

    def test_default_output_omits_empty_result(self, tmp_path, capsys):
        """Only an empty result may be hidden."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        mock_send = MagicMock(return_value=(True, {
            "request_id": "server-id",
            "status": "ok",
            "result": {},
        }))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "hard_interrupt"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        assert capsys.readouterr().out.strip() == "status: ok    request_id: server-id"

    def test_successful_send_json_output(self, tmp_path, capsys):
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        mock_response = {
            "request_id": "server-id",
            "status": "ok",
            "result": {"handled": True},
        }
        mock_send = MagicMock(return_value=(True, mock_response))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "hard_interrupt", "--json"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        captured = capsys.readouterr()
        output = json.loads(captured.out.strip())
        assert output["status"] == "ok"

    def test_json_output_preserves_escaped_multiline_result(self, tmp_path, capsys):
        """--json keeps the pre-change escaped single-line result."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        result = "-----\nInstructions:\n-----"
        mock_response = {
            "request_id": "server-id",
            "status": "ok",
            "result": result,
        }
        mock_send = MagicMock(return_value=(True, mock_response))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "call_instruction", "--json"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        output = capsys.readouterr().out
        assert json.loads(output) == mock_response
        assert "\\n" in output

    def test_multi_target_human_mode_prints_headers(self, tmp_path, capsys):
        """Each target block is headed by its socket path in human mode."""
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        (tmp_path / "def.456.session.stdout").write_text("")
        _listen(tmp_path / "def.456.session.sock")

        mock_send = MagicMock(return_value=(True, {
            "request_id": "server-id",
            "status": "ok",
            "result": "line1\nline2",
        }))

        code = self._run_main(
            ["script", "-c", "hard_interrupt", "--all"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        output = capsys.readouterr().out
        assert output.count("=== ") == 2
        assert "abc.123.session.sock ===" in output
        assert "def.456.session.sock ===" in output
        assert output.count("line1\nline2") == 2

    def test_server_error_exits_nonzero(self, tmp_path, capsys):
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")

        mock_response = {
            "request_id": "server-id",
            "status": "error",
            "error": "unknown action",
        }
        mock_send = MagicMock(return_value=(True, mock_response))

        code = self._run_main(
            ["script", "-s", "abc", "-p", "123", "-c", "hard_interrupt"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code != 0
        captured = capsys.readouterr()
        assert "unknown action" in captured.out

    def test_connection_failure_continues_to_next(self, tmp_path, capsys):
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        (tmp_path / "def.456.session.stdout").write_text("")
        _listen(tmp_path / "def.456.session.sock")

        def side_effect(socket_path, action, payload, timeout):
            if "abc" in socket_path:
                return False, {"error": "connection refused"}
            return True, {"status": "ok", "request_id": "server-id", "result": {}}

        mock_send = MagicMock(side_effect=side_effect)

        code = self._run_main(
            ["script", "-c", "hard_interrupt", "--all"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        captured = capsys.readouterr()
        assert "connection refused" in captured.out
        assert "1/2 targets succeeded" in captured.out

    def test_all_targets_fail(self, tmp_path, capsys):
        (tmp_path / "abc.123.session.stdout").write_text("")
        _listen(tmp_path / "abc.123.session.sock")
        (tmp_path / "def.456.session.stdout").write_text("")
        _listen(tmp_path / "def.456.session.sock")

        mock_send = MagicMock(return_value=(False, {"error": "down"}))

        code = self._run_main(
            ["script", "-c", "hard_interrupt", "--all"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code != 0
        captured = capsys.readouterr()
        assert "All 2 targets failed" in captured.err
        assert "abc" in captured.err
        assert "def" in captured.err

    def test_socket_path_override(self, tmp_path, capsys):
        override_path = str(tmp_path / "custom.sock")
        mock_send = MagicMock(return_value=(True, {"status": "ok", "request_id": "id"}))

        code = self._run_main(
            ["script", "--socket-path", override_path, "-c", "hard_interrupt"],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        mock_send.assert_called_once()
        call_args = mock_send.call_args[0]
        assert call_args[0] == override_path


class TestEnsureSessionIdInPayload:
    def test_injects_session_id_for_get_session_messages(self):
        params = {
            "command": "get_session_messages",
            "session_id": "20260804T191116",
            "payload": {},
        }
        result = cli_module._ensure_session_id_in_payload(params)
        assert result["payload"]["session_id"] == "20260804T191116"

    def test_preserves_explicit_payload_session_id(self):
        params = {
            "command": "get_session_messages",
            "session_id": "from-cli",
            "payload": {"session_id": "explicit-id"},
        }
        result = cli_module._ensure_session_id_in_payload(params)
        assert result["payload"]["session_id"] == "explicit-id"

    def test_no_injection_without_session_id(self):
        params = {
            "command": "get_session_messages",
            "session_id": None,
            "payload": {},
        }
        result = cli_module._ensure_session_id_in_payload(params)
        assert result["payload"] == {}

    def test_no_injection_for_other_commands(self):
        params = {
            "command": "hard_interrupt",
            "session_id": "20260804T191116",
            "payload": {},
        }
        result = cli_module._ensure_session_id_in_payload(params)
        assert result["payload"] == {}


class TestMainGetSessionMessages:
    def _run_main(self, argv, tmp_path, mock_send=None):
        patches = [
            patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path)),
            patch.object(sys, "argv", argv),
        ]
        if mock_send is not None:
            patches.append(patch.object(cli_module, "send_control_request", mock_send))

        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            return cli_module.main()

    def test_main_injects_session_id_for_get_session_messages(self, tmp_path, capsys):
        (tmp_path / "20260804T191116.439605.session.stdout").write_text("")
        _listen(tmp_path / "20260804T191116.439605.session.sock")

        mock_send = MagicMock(return_value=(True, {
            "status": "ok",
            "request_id": "server-id",
            "result": {"count": 0, "messages": []},
        }))

        code = self._run_main(
            [
                "script",
                "-s", "20260804T191116",
                "-p", "439605",
                "-c", "get_session_messages",
            ],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        mock_send.assert_called_once()
        _, action, payload, _ = mock_send.call_args[0]
        assert action == "get_session_messages"
        assert payload["session_id"] == "20260804T191116"

    def test_main_preserves_explicit_session_id(self, tmp_path, capsys):
        (tmp_path / "20260804T191116.439605.session.stdout").write_text("")
        _listen(tmp_path / "20260804T191116.439605.session.sock")

        mock_send = MagicMock(return_value=(True, {
            "status": "ok",
            "request_id": "server-id",
            "result": {"count": 0, "messages": []},
        }))

        code = self._run_main(
            [
                "script",
                "-s", "20260804T191116",
                "-p", "439605",
                "-c", "get_session_messages",
                "-a", '{"session_id":"explicit-id"}',
            ],
            tmp_path,
            mock_send=mock_send,
        )

        assert code == 0
        mock_send.assert_called_once()
        _, action, payload, _ = mock_send.call_args[0]
        assert action == "get_session_messages"
        assert payload["session_id"] == "explicit-id"


class TestBroadcastAuthorization:
    """A state-changing action must not fan out without --all.

    Confirmation and broadcast are separate axes: --yes states what the action
    does, while the targeting options decide how many targets it reaches.
    Omitting every targeting option makes discovery return every socket on the
    host, so any state-changing action without --all would reach every agent at
    once. Read-only actions and dry runs send nothing, so they stay untargeted.
    """

    def _params(self, argv):
        with patch.object(sys, "argv", ["script"] + argv):
            return cli_module.get_params()

    def test_confirmed_stop_without_a_target_is_refused(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            self._params(["-c", "stop", "--yes"])

        assert exc_info.value.code == 1
        assert "would reach every agent on this host" in capsys.readouterr().err

    def test_confirmed_stop_with_all_is_accepted(self):
        params = self._params(["-c", "stop", "--yes", "--all"])

        assert params["all_targets"] is True
        assert params["payload"] == {}

    @pytest.mark.parametrize(
        "target",
        [["-s", "sess"], ["-p", "123"], ["--socket-path", "/tmp/x.sock"]],
    )
    def test_all_conflicts_with_an_explicit_target(self, target, capsys):
        with pytest.raises(SystemExit) as exc_info:
            self._params(["-c", "stop", "--yes", "--all"] + target)

        assert exc_info.value.code == 1
        assert "--all conflicts with" in capsys.readouterr().err

    def test_targeted_confirmed_stop_needs_no_all(self):
        params = self._params(["-c", "stop", "--yes", "-s", "sess"])

        assert params["all_targets"] is False
        assert params["payload"] == {}

    def test_unconfirmed_stop_is_a_dry_run(self):
        params = self._params(["-c", "stop"])

        assert params["dry_run"] is True
        assert params["payload"] == {}

    def test_confirmed_stop_is_not_a_dry_run(self):
        params = self._params(["-c", "stop", "--yes", "-s", "sess"])

        assert params["dry_run"] is False

    def test_non_destructive_action_is_never_a_dry_run(self):
        params = self._params(["-c", "heartbeat"])

        assert params["dry_run"] is False

    def test_all_is_accepted_for_a_non_destructive_action(self):
        params = self._params(["-c", "heartbeat", "--all"])

        assert params["all_targets"] is True

    @pytest.mark.parametrize(
        "command",
        [a for a in cli_module.MUTATING_ACTIONS if a not in cli_module.CONFIRMABLE_ACTIONS],
    )
    def test_every_mutating_action_without_a_target_is_refused(self, command, capsys):
        """The guard covers the whole effect class, not one action name.

        Actions with a confirmation step are excluded because an unconfirmed
        request is a dry run, which sends nothing and is covered separately.
        """
        with pytest.raises(SystemExit) as exc_info:
            self._params(["-c", command])

        assert exc_info.value.code == 1
        assert "would reach every agent on this host" in capsys.readouterr().err

    @pytest.mark.parametrize("command", cli_module.READ_ONLY_ACTIONS)
    def test_every_read_only_action_stays_untargeted(self, command):
        """Observation changes nothing, so it needs no broadcast authorization."""
        params = self._params(["-c", command])

        assert params["command"] == command
        assert params["all_targets"] is False

    @pytest.mark.parametrize("command", cli_module.MUTATING_ACTIONS)
    def test_every_mutating_action_with_all_is_accepted(self, command):
        params = self._params(["-c", command, "--all"])

        assert params["all_targets"] is True

    @pytest.mark.parametrize("command", cli_module.MUTATING_ACTIONS)
    def test_every_mutating_action_with_a_target_needs_no_all(self, command):
        params = self._params(["-c", command, "-s", "sess"])

        assert params["all_targets"] is False

    def test_mutating_and_read_only_partition_the_registry(self):
        """Every registered action is classified exactly once."""
        assert set(cli_module.READ_ONLY_ACTIONS) <= set(cli_module.CONTROL_ACTIONS)
        assert set(cli_module.MUTATING_ACTIONS).isdisjoint(cli_module.READ_ONLY_ACTIONS)
        assert set(cli_module.MUTATING_ACTIONS) | set(cli_module.READ_ONLY_ACTIONS) == set(
            cli_module.CONTROL_ACTIONS
        )

    def test_confirmation_is_a_separate_axis_from_effect(self):
        """--yes is limited to the actions this CLI refuses to send unconfirmed."""
        assert set(cli_module.CONFIRMABLE_ACTIONS) <= set(cli_module.MUTATING_ACTIONS)

    def test_mutating_action_without_a_confirmation_step_is_not_a_dry_run(self):
        """pause is not in CONFIRMABLE_ACTIONS, so it must not be silently previewed."""
        params = self._params(["-c", "pause", "-s", "sess"])

        assert params["dry_run"] is False

    def test_retired_confirm_key_is_refused(self, capsys):
        """Refuse --args confirm, because the handler rejects every payload key.

        A caller that still passes the retired key would otherwise get an
        ``invalid_payload`` rejection from the server with no hint that the key
        itself is the problem.
        """
        with pytest.raises(SystemExit) as exc_info:
            self._params(["-c", "stop", "--yes", "-s", "sess", "-a", '{"confirm": true}'])

        assert exc_info.value.code == 1
        assert "must not carry 'confirm'" in capsys.readouterr().err

    def test_yes_never_adds_a_payload_key(self):
        """--yes is a local gate, so the payload it sends stays empty."""
        params = self._params(["-c", "stop", "--yes", "-s", "sess"])

        assert params["payload"] == {}

    def test_dry_run_previews_a_broadcast_without_all(self):
        """A preview sends nothing, so it may list every target."""
        params = self._params(["-c", "stop"])

        assert params["dry_run"] is True
        assert params["all_targets"] is False


class TestBroadcastRefusalSendsNothing:
    """A refused broadcast must not open a socket.

    These cases use a fake socket directory and a mocked transport, so no real
    agent is addressed. The assertion is on the send count, not on the exit
    code, because an exit code alone cannot prove that nothing was written.
    """

    def _fake_sockets(self, tmp_path, count=3):
        """Create reachable fake endpoints, so discovery keeps every one.

        A plain file is the stale shape the liveness filter rejects, so each
        endpoint is a real listening UDS built through the shared ``_listen``
        helper.
        """
        for index in range(count):
            stem = f"sess{index}.{1000 + index}.session"
            (tmp_path / f"{stem}.stdout").write_text("")
            _listen(tmp_path / f"{stem}.sock")
        return count

    def _run_main(self, argv, tmp_path, mock_send):
        with ExitStack() as stack:
            stack.enter_context(
                patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path))
            )
            stack.enter_context(patch.object(sys, "argv", argv))
            stack.enter_context(
                patch.object(cli_module, "send_control_request", mock_send)
            )
            return cli_module.main()

    @pytest.mark.parametrize(
        "command",
        [a for a in cli_module.MUTATING_ACTIONS if a not in cli_module.CONFIRMABLE_ACTIONS],
    )
    def test_untargeted_mutating_action_sends_to_no_socket(self, command, tmp_path, capsys):
        """The whole effect class is refused before discovery opens anything."""
        self._fake_sockets(tmp_path)
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        with pytest.raises(SystemExit) as exc_info:
            self._run_main(["script", "-c", command], tmp_path, mock_send)

        assert exc_info.value.code == 1
        mock_send.assert_not_called()
        assert "would reach every agent on this host" in capsys.readouterr().err

    def test_untargeted_unconfirmed_stop_previews_and_sends_nothing(self, tmp_path, capsys):
        """stop without --yes is a dry run, so it lists targets and sends none."""
        count = self._fake_sockets(tmp_path)
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        code = self._run_main(["script", "-c", "stop"], tmp_path, mock_send)

        assert code == 0
        mock_send.assert_not_called()
        out = capsys.readouterr().out
        assert "[DRY RUN]" in out
        assert out.count(".session.sock") == count

    @pytest.mark.parametrize("command", cli_module.READ_ONLY_ACTIONS)
    def test_untargeted_read_only_action_reaches_every_socket(self, command, tmp_path):
        """Observation keeps its broadcast behaviour."""
        count = self._fake_sockets(tmp_path)
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        code = self._run_main(["script", "-c", command], tmp_path, mock_send)

        assert code == 0
        assert mock_send.call_count == count

    def test_authorized_broadcast_reaches_every_socket(self, tmp_path):
        """--all is the explicit opt-in and still fans out."""
        count = self._fake_sockets(tmp_path)
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        code = self._run_main(
            ["script", "-c", "pause", "--all"], tmp_path, mock_send
        )

        assert code == 0
        assert mock_send.call_count == count

    def test_targeted_mutating_action_reaches_only_that_socket(self, tmp_path):
        """Naming a target is the other authorization path."""
        self._fake_sockets(tmp_path)
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        code = self._run_main(
            ["script", "-c", "pause", "-s", "sess1"], tmp_path, mock_send
        )

        assert code == 0
        assert mock_send.call_count == 1
        assert "sess1" in mock_send.call_args[0][0]


class TestBlankSocketOverride:
    """A blank ``--socket-path`` must be refused, never read as "no override".

    The guard decides whether a request is targeted and the dispatcher decides
    whether to skip discovery. If the two disagree about a blank value, the
    request is authorized as targeted and then broadcast to every discovered
    session, which is the defect this class pins.
    """

    def _params(self, argv):
        with patch.object(sys, "argv", ["script"] + argv):
            return cli_module.get_params()

    @pytest.mark.parametrize(
        "argv",
        [
            ["-c", "stop", "--yes", "--socket-path", ""],
            ["-c", "stop", "--yes", "--socket-path="],
            ["-c", "stop", "--yes", "--socket-path", " "],
            ["-c", "stop", "--yes", "--socket-path", "\t"],
        ],
    )
    def test_blank_socket_override_is_refused(self, argv, capsys):
        with pytest.raises(SystemExit) as exc_info:
            self._params(argv)

        assert exc_info.value.code == 1
        assert "must be a non-empty path" in capsys.readouterr().err

    def test_blank_socket_override_is_refused_for_a_non_destructive_action(self, capsys):
        """The refusal is about the value, not about the action being destructive."""
        with pytest.raises(SystemExit) as exc_info:
            self._params(["-c", "heartbeat", "--socket-path", ""])

        assert exc_info.value.code == 1
        assert "must be a non-empty path" in capsys.readouterr().err

    def test_guard_refuses_a_blank_override_directly(self, capsys):
        """A direct caller of the guard must not be authorized by a blank value."""
        with pytest.raises(SystemExit) as exc_info:
            cli_module._guard_broadcast("stop", True, False, None, None, "")

        assert exc_info.value.code == 1
        assert "must be a non-empty path" in capsys.readouterr().err

    def test_omitted_socket_override_stays_none(self):
        params = self._params(["-c", "heartbeat"])

        assert params["socket_path"] is None

    def test_non_blank_socket_override_is_preserved(self):
        params = self._params(["-c", "heartbeat", "--socket-path", "/tmp/x.sock"])

        assert params["socket_path"] == "/tmp/x.sock"

    @pytest.mark.parametrize("blank", ["", " ", "\t"])
    def test_blank_socket_override_never_fans_out(self, tmp_path, blank, capsys):
        """The dispatcher must not reach discovery when the override is blank.

        Three fake targets exist, so a broadcast would attempt three sends. The
        assertion is on the send count rather than on the exit code, because a
        fan-out that fails on every target also exits non-zero.
        """
        for index in (1, 2, 3):
            (tmp_path / f"wa-fake{index}.100{index}.session.stdout").write_text("")
            _listen(tmp_path / f"wa-fake{index}.100{index}.session.sock")

        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        with patch.object(cli_module, "FOLDER_WORKSPACE_TASK", str(tmp_path)):
            with patch.object(cli_module, "send_control_request", mock_send):
                with patch.object(
                    sys, "argv",
                    ["script", "-c", "stop", "--yes", "--socket-path", blank],
                ):
                    with pytest.raises(SystemExit) as exc_info:
                        cli_module.main()

        assert exc_info.value.code == 1
        mock_send.assert_not_called()
        assert "must be a non-empty path" in capsys.readouterr().err


class TestDryRunSendsNothing:
    """A dry run must report its targets without opening a socket."""

    def test_dry_run_reports_targets_and_sends_nothing(self, tmp_path, capsys):
        socket_path = str(tmp_path / "probe.sock")
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        with patch.object(sys, "argv", ["script", "-c", "stop", "--socket-path", socket_path]):
            with patch.object(cli_module, "send_control_request", mock_send):
                code = cli_module.main()

        assert code == 0
        mock_send.assert_not_called()
        out = capsys.readouterr().out
        assert "[DRY RUN]" in out
        assert socket_path in out
        assert "Nothing was sent." in out

    def test_dry_run_json_document(self, tmp_path, capsys):
        socket_path = str(tmp_path / "probe.sock")
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        with patch.object(
            sys, "argv",
            ["script", "-c", "stop", "--socket-path", socket_path, "--json"],
        ):
            with patch.object(cli_module, "send_control_request", mock_send):
                code = cli_module.main()

        assert code == 0
        mock_send.assert_not_called()
        document = json.loads(capsys.readouterr().out)
        assert document["dry_run"] is True
        assert document["command"] == "stop"
        assert document["targets"] == [socket_path]

    def test_confirmed_stop_does_send(self, tmp_path):
        socket_path = str(tmp_path / "probe.sock")
        mock_send = MagicMock(return_value=(True, {"status": "ok"}))

        with patch.object(
            sys, "argv",
            ["script", "-c", "stop", "--yes", "--socket-path", socket_path],
        ):
            with patch.object(cli_module, "send_control_request", mock_send):
                code = cli_module.main()

        assert code == 0
        mock_send.assert_called_once()
        _, action, payload, _ = mock_send.call_args[0]
        assert action == "stop"
        # --yes authorizes the send locally; the handler accepts no payload keys.
        assert payload == {}
