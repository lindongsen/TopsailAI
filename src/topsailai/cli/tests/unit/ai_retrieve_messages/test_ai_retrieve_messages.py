#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for ai_retrieve_messages.py."""

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import ai_retrieve_messages


class TestTruncateMessageContent(unittest.TestCase):
    """Tests for truncate_message_content helper."""

    def test_no_max_chars_returns_original(self):
        """When max_chars is None, messages are returned unchanged."""
        messages = [{"role": "user", "content": "hello world"}]
        result = ai_retrieve_messages.truncate_message_content(messages, None)
        self.assertEqual(result, messages)
        self.assertIs(result, messages)

    def test_zero_max_chars_returns_original(self):
        """When max_chars is zero, messages are returned unchanged."""
        messages = [{"role": "user", "content": "hello world"}]
        result = ai_retrieve_messages.truncate_message_content(messages, 0)
        self.assertEqual(result, messages)
        self.assertIs(result, messages)

    def test_negative_max_chars_returns_original(self):
        """When max_chars is negative, messages are returned unchanged."""
        messages = [{"role": "user", "content": "hello world"}]
        result = ai_retrieve_messages.truncate_message_content(messages, -1)
        self.assertEqual(result, messages)
        self.assertIs(result, messages)

    def test_long_content_truncated_with_ellipsis(self):
        """Long content is truncated and suffixed with '...'."""
        messages = [{"role": "user", "content": "hello world"}]
        result = ai_retrieve_messages.truncate_message_content(messages, 5)
        self.assertEqual(result, [{"role": "user", "content": "hello..."}])

    def test_short_content_unchanged(self):
        """Content within the limit is returned unchanged."""
        messages = [{"role": "user", "content": "hi"}]
        result = ai_retrieve_messages.truncate_message_content(messages, 10)
        self.assertEqual(result, [{"role": "user", "content": "hi"}])

    def test_exact_length_content_unchanged(self):
        """Content exactly matching the limit is not truncated."""
        messages = [{"role": "user", "content": "hello"}]
        result = ai_retrieve_messages.truncate_message_content(messages, 5)
        self.assertEqual(result, [{"role": "user", "content": "hello"}])

    def test_empty_content(self):
        """Empty content is handled gracefully."""
        messages = [{"role": "user", "content": ""}]
        result = ai_retrieve_messages.truncate_message_content(messages, 5)
        self.assertEqual(result, [{"role": "user", "content": ""}])

    def test_missing_content_key(self):
        """Messages without a content key are preserved."""
        messages = [{"role": "user"}]
        result = ai_retrieve_messages.truncate_message_content(messages, 5)
        self.assertEqual(result, [{"role": "user"}])

    def test_non_string_content_converted(self):
        """Non-string content is converted to string before truncation."""
        messages = [{"role": "user", "content": 12345}]
        result = ai_retrieve_messages.truncate_message_content(messages, 3)
        self.assertEqual(result, [{"role": "user", "content": "123..."}])

    def test_multiple_messages(self):
        """Each message is truncated independently."""
        messages = [
            {"role": "user", "content": "short"},
            {"role": "assistant", "content": "a much longer message"},
        ]
        result = ai_retrieve_messages.truncate_message_content(messages, 10)
        self.assertEqual(result, [
            {"role": "user", "content": "short"},
            {"role": "assistant", "content": "a much lon..."},
        ])

    def test_original_messages_not_mutated(self):
        """The original message list and dicts are not modified."""
        messages = [{"role": "user", "content": "hello world"}]
        ai_retrieve_messages.truncate_message_content(messages, 5)
        self.assertEqual(messages, [{"role": "user", "content": "hello world"}])


class TestParseArgs(unittest.TestCase):
    """Tests for command-line argument parsing."""

    def test_session_id_only(self):
        """Only session_id is required."""
        args = ai_retrieve_messages.parse_args(["abc123"])
        self.assertEqual(args.session_id, "abc123")
        self.assertIsNone(args.db_conn)
        self.assertIsNone(args.max_chars)

    def test_session_id_and_db_conn(self):
        """Optional database connection string is parsed positionally."""
        args = ai_retrieve_messages.parse_args(["abc123", "sqlite:///custom.db"])
        self.assertEqual(args.session_id, "abc123")
        self.assertEqual(args.db_conn, "sqlite:///custom.db")
        self.assertIsNone(args.max_chars)

    def test_max_chars_long_option(self):
        """--max-chars is parsed as an integer."""
        args = ai_retrieve_messages.parse_args(["abc123", "--max-chars", "100"])
        self.assertEqual(args.session_id, "abc123")
        self.assertEqual(args.max_chars, 100)

    def test_max_chars_short_flag(self):
        """-c is parsed as an integer."""
        args = ai_retrieve_messages.parse_args(["abc123", "-c", "50"])
        self.assertEqual(args.session_id, "abc123")
        self.assertEqual(args.max_chars, 50)

    def test_max_chars_with_db_conn(self):
        """--max-chars can be combined with a database connection string."""
        args = ai_retrieve_messages.parse_args([
            "abc123", "sqlite:///custom.db", "--max-chars", "25"
        ])
        self.assertEqual(args.session_id, "abc123")
        self.assertEqual(args.db_conn, "sqlite:///custom.db")
        self.assertEqual(args.max_chars, 25)

    def test_json_defaults_to_false(self):
        """--json is off unless it is requested."""
        args = ai_retrieve_messages.parse_args(["abc123"])
        self.assertFalse(args.json)

    def test_json_flag_is_parsed(self):
        """--json is accepted together with the other options."""
        args = ai_retrieve_messages.parse_args(
            ["abc123", "sqlite:///custom.db", "--max-chars", "25", "--json"]
        )
        self.assertTrue(args.json)
        self.assertEqual(args.db_conn, "sqlite:///custom.db")
        self.assertEqual(args.max_chars, 25)


class TestFormatMessages(unittest.TestCase):
    """Tests for format_messages helper."""

    def test_empty_messages(self):
        """Empty messages list returns a friendly notice."""
        result = ai_retrieve_messages.format_messages([])
        self.assertEqual(result, "No messages found for this session.")

    def test_single_message_char_count(self):
        """Header includes the character count for a single message."""
        messages = [{"role": "user", "content": "Hello"}]
        result = ai_retrieve_messages.format_messages(messages)
        self.assertIn("Message #1 (chars: 5):", result)
        self.assertIn('"role": "user"', result)
        self.assertIn('"content": "Hello"', result)
        self.assertIn("Total: 1 messages", result)

    def test_multiple_message_char_counts(self):
        """Each message header includes its own character count."""
        messages = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello world"},
        ]
        result = ai_retrieve_messages.format_messages(messages)
        self.assertIn("Message #1 (chars: 2):", result)
        self.assertIn("Message #2 (chars: 11):", result)

    def test_missing_content_counts_as_zero(self):
        """Messages without content show chars: 0."""
        messages = [{"role": "system"}]
        result = ai_retrieve_messages.format_messages(messages)
        self.assertIn("Message #1 (chars: 0):", result)

    def test_non_string_content_char_count(self):
        """Non-string content is converted to string for counting."""
        messages = [{"role": "user", "content": 12345}]
        result = ai_retrieve_messages.format_messages(messages)
        self.assertIn("Message #1 (chars: 5):", result)

    def test_non_dict_message_char_count(self):
        """Non-dict messages use str() length for counting."""
        messages = ["plain text"]
        result = ai_retrieve_messages.format_messages(messages)
        self.assertIn("Message #1 (chars: 10):", result)


class TestMain(unittest.TestCase):
    """Tests for the main entry point."""

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_main_without_max_chars(self, mock_get_manager, mock_print):
        """main calls print_context_messages with no truncation by default."""
        mock_manager = MagicMock()
        mock_manager.retrieve_messages.return_value = [
            {"role": "user", "content": "hello world"}
        ]
        mock_get_manager.return_value = mock_manager

        ai_retrieve_messages.main(["abc123"])

        mock_get_manager.assert_called_once_with(None)
        mock_manager.retrieve_messages.assert_called_once_with("abc123")
        mock_print.assert_called_once_with(
            [{"role": "user", "content": "hello world"}],
            content_max_length=None,
        )

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_main_with_max_chars(self, mock_get_manager, mock_print):
        """main passes content_max_length to the shared formatter."""
        mock_manager = MagicMock()
        mock_manager.retrieve_messages.return_value = [
            {"role": "user", "content": "hello world"}
        ]
        mock_get_manager.return_value = mock_manager

        ai_retrieve_messages.main(["abc123", "--max-chars", "5"])

        mock_get_manager.assert_called_once_with(None)
        mock_manager.retrieve_messages.assert_called_once_with("abc123")
        mock_print.assert_called_once_with(
            [{"role": "user", "content": "hello world"}],
            content_max_length=5,
        )

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_main_with_db_conn(self, mock_get_manager, mock_print):
        """main passes the optional database connection string to the manager."""
        mock_manager = MagicMock()
        mock_manager.retrieve_messages.return_value = []
        mock_get_manager.return_value = mock_manager

        ai_retrieve_messages.main(["abc123", "sqlite:///custom.db"])

        mock_get_manager.assert_called_once_with("sqlite:///custom.db")
        mock_manager.retrieve_messages.assert_called_once_with("abc123")
        mock_print.assert_called_once_with([], content_max_length=None)

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_main_error_exits_with_failure(self, mock_get_manager, mock_print):
        """main exits with code 1 when retrieval fails."""
        mock_get_manager.side_effect = RuntimeError("database error")

        with self.assertRaises(SystemExit) as cm:
            ai_retrieve_messages.main(["abc123"])

        self.assertEqual(cm.exception.code, 1)
        mock_print.assert_not_called()


class TestMainJson(unittest.TestCase):
    """Tests for the machine-readable ``--json`` output of main."""

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_json_prints_one_array(self, mock_get_manager, mock_print):
        """--json prints the stored messages as one JSON array."""
        mock_manager = MagicMock()
        mock_manager.retrieve_messages.return_value = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ]
        mock_get_manager.return_value = mock_manager

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            ai_retrieve_messages.main(["abc123", "--json"])

        document = json.loads(stdout.getvalue())
        self.assertEqual(document, [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ])
        mock_print.assert_not_called()

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_json_applies_max_chars(self, mock_get_manager, mock_print):
        """--max-chars keeps its meaning in JSON mode."""
        mock_manager = MagicMock()
        mock_manager.retrieve_messages.return_value = [
            {"role": "user", "content": "hello world"},
        ]
        mock_get_manager.return_value = mock_manager

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            ai_retrieve_messages.main(["abc123", "--json", "--max-chars", "5"])

        document = json.loads(stdout.getvalue())
        self.assertEqual(document, [{"role": "user", "content": "hello..."}])
        mock_print.assert_not_called()

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_json_empty_history_is_empty_array(self, mock_get_manager, mock_print):
        """An empty history is an empty array, not a human-readable notice."""
        mock_manager = MagicMock()
        mock_manager.retrieve_messages.return_value = []
        mock_get_manager.return_value = mock_manager

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            ai_retrieve_messages.main(["abc123", "--json"])

        self.assertEqual(json.loads(stdout.getvalue()), [])
        mock_print.assert_not_called()

    @patch("ai_retrieve_messages.get_session_manager")
    def test_json_error_keeps_stdout_clean(self, mock_get_manager):
        """A failure writes the diagnostic to stderr and exits 1."""
        mock_get_manager.side_effect = RuntimeError("database error")

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as cm:
                    ai_retrieve_messages.main(["abc123", "--json"])

        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("database error", stderr.getvalue())


class TestMainSessionNotFound(unittest.TestCase):
    """An absent session must not be reported as an empty history.

    A session that was never created and a session that exists with no stored
    messages both retrieve zero messages, so the exit status is the only signal
    that separates them. These tests pin that separation on both output paths.
    """

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_absent_session_exits_with_not_found(self, mock_get_manager, mock_print):
        """An absent session exits with the not-found status, not success."""
        mock_manager = MagicMock()
        mock_manager.get_session.return_value = None
        mock_get_manager.return_value = mock_manager

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with self.assertRaises(SystemExit) as cm:
                ai_retrieve_messages.main(["abc123"])

        self.assertEqual(cm.exception.code, ai_retrieve_messages._SESSION_NOT_FOUND)
        self.assertIn("Session not found: abc123", stdout.getvalue())
        mock_manager.retrieve_messages.assert_not_called()
        mock_print.assert_not_called()

    @patch("ai_retrieve_messages.get_session_manager")
    def test_absent_session_json_keeps_stdout_clean(self, mock_get_manager):
        """In JSON mode the not-found diagnostic goes to stderr, not stdout."""
        mock_manager = MagicMock()
        mock_manager.get_session.return_value = None
        mock_get_manager.return_value = mock_manager

        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            with patch("sys.stderr", new_callable=io.StringIO) as stderr:
                with self.assertRaises(SystemExit) as cm:
                    ai_retrieve_messages.main(["abc123", "--json"])

        self.assertEqual(cm.exception.code, ai_retrieve_messages._SESSION_NOT_FOUND)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("Session not found: abc123", stderr.getvalue())

    @patch("ai_retrieve_messages.print_context_messages")
    @patch("ai_retrieve_messages.get_session_manager")
    def test_existing_empty_session_still_succeeds(self, mock_get_manager, mock_print):
        """A session that exists with no messages stays a successful empty read."""
        mock_manager = MagicMock()
        mock_manager.get_session.return_value = MagicMock()
        mock_manager.retrieve_messages.return_value = []
        mock_get_manager.return_value = mock_manager

        ai_retrieve_messages.main(["abc123"])

        mock_manager.retrieve_messages.assert_called_once_with("abc123")
        mock_print.assert_called_once_with([], content_max_length=None)

    @patch("ai_retrieve_messages.get_session_manager")
    def test_existence_probe_uses_the_same_connection(self, mock_get_manager):
        """The probe reuses the manager built from the given connection string."""
        mock_manager = MagicMock()
        mock_manager.get_session.return_value = None
        mock_get_manager.return_value = mock_manager

        with patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaises(SystemExit):
                ai_retrieve_messages.main(["abc123", "sqlite:///custom.db"])

        mock_get_manager.assert_called_once_with("sqlite:///custom.db")
        mock_manager.get_session.assert_called_once_with("abc123")



if __name__ == "__main__":
    unittest.main()
