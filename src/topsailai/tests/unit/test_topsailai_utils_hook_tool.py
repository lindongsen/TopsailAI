"""
Unit tests for hook_tool module.

Test coverage for:
- get_hook_scripts_info()
- build_cmd_parameters()
- call_hook_scripts()

Author: mm-m25
"""

import pytest
from unittest.mock import patch, MagicMock


class TestGetHookScriptsInfo:
    """Tests for get_hook_scripts_info() function."""

    @patch('topsailai.utils.hook_tool.env_tool.EnvReaderInstance')
    def test_get_hook_scripts_info_single_script(self, mock_env_reader):
        """Test parsing a single script with options."""
        from src.topsailai.utils.hook_tool import get_hook_scripts_info

        mock_env_reader.get_list_str.return_value = ['script.py timeout=30']

        result = get_hook_scripts_info('TEST_KEY')

        assert result == {'script.py': {'timeout': '30'}}
        mock_env_reader.get_list_str.assert_called_once_with('TEST_KEY', separator=';')

    @patch('topsailai.utils.hook_tool.env_tool.EnvReaderInstance')
    def test_get_hook_scripts_info_multiple_scripts(self, mock_env_reader):
        """Test parsing multiple scripts with options."""
        from src.topsailai.utils.hook_tool import get_hook_scripts_info

        mock_env_reader.get_list_str.return_value = [
            'script1.py timeout=30',
            'script2.py timeout=60 env_keys=KEY1,KEY2'
        ]

        result = get_hook_scripts_info('TEST_KEY')

        assert result == {
            'script1.py': {'timeout': '30'},
            'script2.py': {'timeout': '60', 'env_keys': ['KEY1', 'KEY2']}
        }

    @patch('topsailai.utils.hook_tool.env_tool.EnvReaderInstance')
    def test_get_hook_scripts_info_empty_env(self, mock_env_reader):
        """Test when environment variable is not set."""
        from src.topsailai.utils.hook_tool import get_hook_scripts_info

        mock_env_reader.get_list_str.return_value = []

        result = get_hook_scripts_info('EMPTY_KEY')

        assert result == {}

    @patch('topsailai.utils.hook_tool.env_tool.EnvReaderInstance')
    def test_get_hook_scripts_info_no_separator(self, mock_env_reader):
        """Test script without semicolon separator."""
        from src.topsailai.utils.hook_tool import get_hook_scripts_info

        mock_env_reader.get_list_str.return_value = ['script.py']

        result = get_hook_scripts_info('TEST_KEY')

        assert result == {'script.py': {}}


class TestBuildCmdParameters:
    """Tests for build_cmd_parameters() function."""

    def test_build_cmd_parameters_default_timeout(self):
        """Test building parameters with default timeout."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters, DEFAULT_CMD_TIMEOUT

        result = build_cmd_parameters('script.py', {})

        assert result['cmd'] == 'script.py'
        assert result['timeout'] == DEFAULT_CMD_TIMEOUT
        assert 'SESSION_ID' in result['env_keys']
        assert 'TOPSAILAI_SESSION_ID' in result['env_keys']
        assert 'TOPSAILAI_TASK_ID' in result['env_keys']

    def test_build_cmd_parameters_custom_timeout(self):
        """Test building parameters with custom timeout."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters

        result = build_cmd_parameters('script.py', {'timeout': '60'})

        # The parsed option is a string, but exec_cmd requires a number.
        assert result['timeout'] == 60
        assert isinstance(result['timeout'], int)

    @pytest.mark.parametrize("raw", ["30", "60", "10"])
    def test_build_cmd_parameters_coerces_string_timeout(self, raw):
        """A documented timeout= option must reach exec_cmd as an int."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters

        result = build_cmd_parameters('script.py', {'timeout': raw})

        assert result['timeout'] == int(raw)
        assert isinstance(result['timeout'], int)

    @pytest.mark.parametrize("raw", ["abc", "0", "-5", "", "1.5"])
    def test_build_cmd_parameters_rejects_invalid_timeout(self, raw):
        """An unusable timeout falls back to the default instead of crashing."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters, DEFAULT_CMD_TIMEOUT

        result = build_cmd_parameters('script.py', {'timeout': raw})

        assert result['timeout'] == DEFAULT_CMD_TIMEOUT
        assert isinstance(result['timeout'], int)

    def test_build_cmd_parameters_timeout_from_parsed_env(self, monkeypatch):
        """The real env parsing path yields an int, not the raw string."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters, get_hook_scripts_info

        monkeypatch.setenv('TOPSAILAI_HOOK_SCRIPTS_PROBE', '/tmp/probe.py timeout=10')
        parsed = get_hook_scripts_info('TOPSAILAI_HOOK_SCRIPTS_PROBE')

        assert parsed['/tmp/probe.py']['timeout'] == '10'
        result = build_cmd_parameters('/tmp/probe.py', parsed['/tmp/probe.py'])
        assert result['timeout'] == 10
        assert isinstance(result['timeout'], int)

    def test_build_cmd_parameters_with_env_keys(self):
        """Test building parameters with additional env keys."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters

        result = build_cmd_parameters('script.py', {'env_keys': 'CUSTOM_KEY'})

        # env_keys are appended as a list element
        assert 'CUSTOM_KEY' in result['env_keys']

    def test_build_cmd_parameters_with_multiple_env_keys(self):
        """Test building parameters with comma-separated env keys string."""
        from src.topsailai.utils.hook_tool import build_cmd_parameters

        result = build_cmd_parameters('script.py', {'env_keys': 'KEY1,KEY2,KEY3'})

        # format_tool.to_list returns the string as a single list element
        assert 'KEY1,KEY2,KEY3' in result['env_keys']


class TestCallHookScripts:
    """Tests for call_hook_scripts() function."""

    def test_call_hook_scripts_no_scripts(self):
        """Test when no scripts are configured."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_get_info:
            mock_get_info.return_value = {}
            result = hook_tool.call_hook_scripts('EMPTY_KEY', {})
            assert result == {}

    def test_call_hook_scripts_single_script_success(self):
        """Test executing a single script successfully."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_get_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build_params, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec_cmd:

            mock_get_info.return_value = {'script.py': {'timeout': '30'}}
            mock_build_params.return_value = {'cmd': 'script.py', 'timeout': 30, 'env_keys': []}
            mock_exec_cmd.return_value = (0, 'output', '')

            result = hook_tool.call_hook_scripts('TEST_KEY', {})

            assert result == {'script.py': (0, 'output', '')}
            mock_exec_cmd.assert_called_once()

    def test_call_hook_scripts_multiple_scripts(self):
        """Test executing multiple scripts sequentially."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_get_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build_params, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec_cmd:

            mock_get_info.return_value = {
                'script1.py': {'timeout': '30'},
                'script2.py': {'timeout': '60'}
            }
            mock_build_params.side_effect = [
                {'cmd': 'script1.py', 'timeout': 30, 'env_keys': []},
                {'cmd': 'script2.py', 'timeout': 60, 'env_keys': []}
            ]
            mock_exec_cmd.side_effect = [
                (0, 'output1', ''),
                (0, 'output2', '')
            ]

            result = hook_tool.call_hook_scripts('TEST_KEY', {})

            assert result == {
                'script1.py': (0, 'output1', ''),
                'script2.py': (0, 'output2', '')
            }
            assert mock_exec_cmd.call_count == 2

    def test_call_hook_scripts_with_env_info(self):
        """Test executing script with env_info passed."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_get_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build_params, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec_cmd:

            mock_get_info.return_value = {'script.py': {}}
            mock_build_params.return_value = {'cmd': 'script.py', 'timeout': 300, 'env_keys': []}
            mock_exec_cmd.return_value = (0, 'output', '')

            env_info = {'CUSTOM_VAR': 'value'}
            hook_tool.call_hook_scripts('TEST_KEY', env_info)

            # Verify env_info was added to cmd_parameters
            call_kwargs = mock_exec_cmd.call_args[1]
            assert 'env_info' in call_kwargs
            assert call_kwargs['env_info']['CUSTOM_VAR'] == 'value'

    def test_call_hook_scripts_script_failure(self):
        """Test handling script execution failure."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_get_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build_params, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec_cmd:

            mock_get_info.return_value = {'script.py': {}}
            mock_build_params.return_value = {'cmd': 'script.py', 'timeout': 300, 'env_keys': []}
            mock_exec_cmd.side_effect = Exception('Command failed')

            result = hook_tool.call_hook_scripts('TEST_KEY', {})

            # Should return None for failed script
            assert result == {'script.py': None}


class TestDefaultCmdTimeout:
    """Tests for DEFAULT_CMD_TIMEOUT constant."""

    def test_default_cmd_timeout_is_integer(self):
        """Test that DEFAULT_CMD_TIMEOUT is a positive integer."""
        from src.topsailai.utils.hook_tool import DEFAULT_CMD_TIMEOUT

        assert isinstance(DEFAULT_CMD_TIMEOUT, int)
        assert DEFAULT_CMD_TIMEOUT > 0

    def test_default_cmd_timeout_value(self):
        """Test DEFAULT_CMD_TIMEOUT value is reasonable."""
        from src.topsailai.utils.hook_tool import DEFAULT_CMD_TIMEOUT

        # Should be at least 1 second and not more than 1 hour
        assert 1 <= DEFAULT_CMD_TIMEOUT <= 3600


class TestBoundEnvValue:
    """Tests for bound_env_value(), the single byte budget for child env values."""

    def test_value_under_budget_is_returned_unchanged(self):
        """A value that already fits is not rewritten."""
        from src.topsailai.utils.hook_tool import bound_env_value

        assert bound_env_value("Deploy to prod?") == "Deploy to prod?"

    def test_value_exactly_at_budget_is_returned_unchanged(self):
        """The boundary itself is inclusive, so no needless truncation happens."""
        from src.topsailai.utils.hook_tool import bound_env_value

        text = "Q" * 100
        assert bound_env_value(text, max_bytes=100) == text

    def test_oversized_value_is_truncated_with_visible_marker(self):
        """An oversized value keeps a marker so the reader knows it was shortened."""
        from src.topsailai.utils.hook_tool import (
            bound_env_value, ENV_VALUE_TRUNCATE_SUFFIX,
        )

        result = bound_env_value("Q" * 500, max_bytes=100)
        assert result.endswith(ENV_VALUE_TRUNCATE_SUFFIX)
        assert len(result.encode("utf-8")) <= 100

    def test_budget_is_measured_in_bytes_not_characters(self):
        """CJK text costs three bytes per character, so a character budget would overflow."""
        from src.topsailai.utils.hook_tool import bound_env_value

        result = bound_env_value("中" * 1000, max_bytes=300)
        assert len(result.encode("utf-8")) <= 300
        # A character-based budget would have allowed 300 characters = 900 bytes.
        assert len(result) < 300

    def test_truncation_never_splits_a_multibyte_character(self):
        """A cut inside a multi-byte character must not raise or leave a replacement."""
        from src.topsailai.utils.hook_tool import bound_env_value

        result = bound_env_value("中" * 100, max_bytes=100)
        assert "\ufffd" not in result
        result.encode("utf-8")  # must not raise

    def test_non_string_value_is_returned_unchanged(self):
        """Only strings are bounded; other types pass through untouched."""
        from src.topsailai.utils.hook_tool import bound_env_value

        assert bound_env_value(42) == 42
        assert bound_env_value(None) is None

    def test_default_budget_stays_below_the_kernel_limit(self):
        """The default must leave room for the rest of the environment block."""
        from src.topsailai.utils.hook_tool import MAX_ENV_VALUE_BYTES

        # MAX_ARG_STRLEN is 131072 bytes on Linux; stay well under it.
        assert MAX_ENV_VALUE_BYTES < 131072
        assert MAX_ENV_VALUE_BYTES > 0


class TestCallHookScriptsBoundsEnv:
    """Tests that call_hook_scripts bounds every value it hands to a child."""

    def test_oversized_env_value_is_bounded_before_launch(self):
        """An oversized payload must not reach the child, or the launch fails with E2BIG."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec:

            mock_info.return_value = {'script.py': {}}
            mock_build.return_value = {'cmd': 'script.py', 'timeout': 30, 'env_keys': []}
            mock_exec.return_value = (0, 'ok', '')

            hook_tool.call_hook_scripts(
                'TEST_KEY', env_info={'TOPSAILAI_INPUT_TIPS': 'Q' * 200000})

            sent = mock_exec.call_args.kwargs['env_info']['TOPSAILAI_INPUT_TIPS']
            assert len(sent.encode('utf-8')) <= hook_tool.MAX_ENV_VALUE_BYTES

    def test_small_env_value_is_forwarded_verbatim(self):
        """A value under the budget must arrive byte-identical."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec:

            mock_info.return_value = {'script.py': {}}
            mock_build.return_value = {'cmd': 'script.py', 'timeout': 30, 'env_keys': []}
            mock_exec.return_value = (0, 'ok', '')

            hook_tool.call_hook_scripts(
                'TEST_KEY', env_info={'TOPSAILAI_INPUT_TIPS': 'Deploy to prod?'})

            sent = mock_exec.call_args.kwargs['env_info']['TOPSAILAI_INPUT_TIPS']
            assert sent == 'Deploy to prod?'

    def test_every_script_receives_the_bounded_value(self):
        """The bound is applied once and shared, so no script sees the raw payload."""
        from src.topsailai.utils import hook_tool

        with patch.object(hook_tool, 'get_hook_scripts_info') as mock_info, \
             patch.object(hook_tool, 'build_cmd_parameters') as mock_build, \
             patch.object(hook_tool.cmd_tool, 'exec_cmd') as mock_exec:

            mock_info.return_value = {'a.py': {}, 'b.py': {}}
            mock_build.side_effect = [
                {'cmd': 'a.py', 'timeout': 30, 'env_keys': []},
                {'cmd': 'b.py', 'timeout': 30, 'env_keys': []},
            ]
            mock_exec.return_value = (0, 'ok', '')

            hook_tool.call_hook_scripts(
                'TEST_KEY', env_info={'TOPSAILAI_INPUT_TIPS': 'Q' * 200000})

            assert mock_exec.call_count == 2
            for call in mock_exec.call_args_list:
                sent = call.kwargs['env_info']['TOPSAILAI_INPUT_TIPS']
                assert len(sent.encode('utf-8')) <= hook_tool.MAX_ENV_VALUE_BYTES
