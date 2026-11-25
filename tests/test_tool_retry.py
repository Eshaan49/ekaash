"""Tests for Milestone 2B item 3: tool-call arguments are validated, with one retry.

No microphone, network, audio or real Groq calls: Groq is a fake client,
execute_tool / speak_text / set_state / event_bus.emit are mocked, and
memory.db is a temporary file.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


def _call(name="search_web", arguments='{"query": "test"}', call_id="call_1"):
    return SimpleNamespace(id=call_id, type="function",
                           function=SimpleNamespace(name=name, arguments=arguments))


def _response(content=None, tool_calls=None, finish_reason="stop"):
    msg = SimpleNamespace(role="assistant", content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish_reason)])


class FakeToolUseFailed(Exception):
    status_code = 400
    body = {"error": {"code": "tool_use_failed", "message": "Failed to call a function",
                      "failed_generation": "MODEL OUTPUT"}}


class ValidatorTests(unittest.TestCase):
    """_invalid_tool_call_reason checks every tool against its schema in TOOLS."""

    def reason(self, name, arguments):
        return main._invalid_tool_call_reason([_call(name, arguments)])

    def test_valid_calls(self):
        self.assertIsNone(self.reason("search_web", '{"query": "nvidia news"}'))
        self.assertIsNone(self.reason("get_system_info", "{}"))
        self.assertIsNone(self.reason("get_system_info", ""))       # empty string = no arguments
        self.assertIsNone(self.reason("search_files", '{"query": "cv", "directory": "."}'))
        self.assertIsNone(main._invalid_tool_call_reason(None))      # no tool calls at all

    def test_missing_or_empty_required_string(self):
        self.assertIn("missing or empty 'query'", self.reason("search_web", "{}"))
        self.assertIn("missing or empty 'query'", self.reason("search_web", '{"query": "   "}'))
        self.assertIn("missing or empty 'query'", self.reason("search_web", '{"query": 5}'))
        self.assertIn("missing or empty 'path'", self.reason("read_file", "{}"))
        self.assertIn("missing or empty 'app_name'", self.reason("open_app", '{"app_name": ""}'))

    def test_gpt_oss_browser_style_arguments_rejected(self):
        reason = self.reason("search_web", '{"cursor": 0, "id": 1}')
        self.assertIn("unexpected argument(s) ['cursor', 'id']", reason)

    def test_invalid_json_and_non_object(self):
        self.assertIn("not valid JSON", self.reason("search_web", '{"query": '))
        self.assertIn("not an object", self.reason("search_web", '["query"]'))

    def test_unknown_tool(self):
        self.assertIn("unknown tool 'browser.open'", self.reason("browser.open", "{}"))

    def test_reason_never_contains_argument_values(self):
        reason = self.reason("search_web", '{"query": "", "secret_key": "VALUE-SHOULD-NOT-APPEAR"}')
        self.assertNotIn("VALUE-SHOULD-NOT-APPEAR", reason)


class RetryTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.mocks = {}
        for name, p in [("db", mock.patch.object(main, "MEMORY_DB_PATH", os.path.join(self._tmp.name, "m.db"))),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("exec", mock.patch.object(main, "execute_tool", return_value="fake search result")),
                        ("emit", mock.patch.object(main.event_bus, "emit"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        main.init_memory_db()
        self.client = mock.MagicMock()
        self.messages = [main.build_system_prompt()]

    def _run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main.process_user_query(self.client, "test-model", self.messages, "What's new with Nvidia?")
        return out.getvalue()

    def _last_db_row(self):
        conn = sqlite3.connect(main.MEMORY_DB_PATH)
        try:
            return conn.execute("SELECT role, content FROM conversations ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            conn.close()

    def test_bad_arguments_then_good_retries_and_runs_tool(self):
        self.client.chat.completions.create.side_effect = [
            _response(tool_calls=[_call(arguments='{"cursor": 0, "id": 1}')], finish_reason="tool_calls"),
            _response(tool_calls=[_call(arguments='{"query": "nvidia news"}')], finish_reason="tool_calls"),
            _response(content="Nvidia announced new chips."),
        ]
        output = self._run()
        self.assertEqual(output.count("[Tool Retry]"), 1)
        self.assertIn("unexpected argument(s) ['cursor', 'id']; retrying once.", output)
        self.mocks["exec"].assert_called_once_with("search_web", {"query": "nvidia news"})
        self.assertEqual(self.client.chat.completions.create.call_count, 3)  # first, retry, follow-up
        self.assertNotIn("[Reply Fallback]", output)
        self.assertEqual(self._last_db_row(), ("assistant", "Nvidia announced new chips."))

    def test_bad_arguments_twice_gives_fallback_and_runs_nothing(self):
        bad = _response(tool_calls=[_call(arguments="{}")], finish_reason="tool_calls")
        self.client.chat.completions.create.side_effect = [bad, bad]
        output = self._run()
        self.assertIn("missing or empty 'query'; retrying once.", output)
        self.assertIn("missing or empty 'query' again; giving up.", output)
        self.mocks["exec"].assert_not_called()
        self.assertEqual(self.client.chat.completions.create.call_count, 2)
        self.assertIn("[Reply Fallback] stage=tool_args", output)
        self.assertEqual(self._last_db_row(), ("assistant", main.FALLBACK_REPLY_ERROR))
        for msg in self.messages:  # nothing from the bad round is in history
            self.assertNotEqual(main._msg_role(msg), "tool")
            self.assertFalse(getattr(msg, "tool_calls", None))

    def test_groq_tool_use_failed_then_good_retries(self):
        self.client.chat.completions.create.side_effect = [
            FakeToolUseFailed("400"),
            _response(tool_calls=[_call()], finish_reason="tool_calls"),
            _response(content="Here you go."),
        ]
        output = self._run()
        self.assertIn("[Tool Retry] Groq rejected the tool call (tool_use_failed); retrying once.", output)
        self.assertNotIn("MODEL OUTPUT", output)
        self.mocks["exec"].assert_called_once_with("search_web", {"query": "test"})
        self.assertNotIn("[Reply Fallback]", output)

    def test_groq_tool_use_failed_twice_gives_fallback(self):
        self.client.chat.completions.create.side_effect = [FakeToolUseFailed("400"), FakeToolUseFailed("400")]
        output = self._run()
        self.assertIn("again; giving up.", output)
        self.assertIn("[Reply Fallback] stage=first_call", output)
        self.assertIn("code=tool_use_failed", output)
        self.mocks["exec"].assert_not_called()

    def test_valid_call_is_not_retried(self):
        self.client.chat.completions.create.side_effect = [
            _response(tool_calls=[_call()], finish_reason="tool_calls"),
            _response(content="Here you go."),
        ]
        output = self._run()
        self.assertNotIn("[Tool Retry]", output)
        self.assertEqual(self.client.chat.completions.create.call_count, 2)  # first + follow-up only

    def test_other_errors_are_not_retried(self):
        self.client.chat.completions.create.side_effect = RuntimeError("network down")
        output = self._run()
        self.assertNotIn("[Tool Retry]", output)
        self.assertEqual(self.client.chat.completions.create.call_count, 1)
        self.assertIn("[Reply Fallback] stage=first_call", output)

    def test_plain_reply_without_tools_is_not_retried(self):
        self.client.chat.completions.create.side_effect = [_response(content="I'm Ekaash.")]
        output = self._run()
        self.assertNotIn("[Tool Retry]", output)
        self.assertEqual(self.client.chat.completions.create.call_count, 1)


if __name__ == "__main__":
    unittest.main()
