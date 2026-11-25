"""Tests for Milestone 2B item 5: proactive health alerts are held during a conversation.

No audio, network, microphone or real memory.db: save_alert, speak_text and
event_bus.emit are mocked, and Groq is a fake client.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import io
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


def _wait_for(predicate, timeout=1.0):
    """_fire_alert speaks from a background thread; wait briefly for it."""
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class AlertHoldTests(unittest.TestCase):

    def setUp(self):
        self.mocks = {}
        for name, p in [("recent", mock.patch.object(main, "was_alert_recent", return_value=False)),
                        ("save", mock.patch.object(main, "save_alert")),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("emit", mock.patch.object(main.event_bus, "emit"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.monitor = main.SystemHealthMonitor()  # not started; we call _fire_alert directly
        self.assertFalse(main.is_conversation_active(), "test started with a leaked conversation")

    def _fire(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.monitor._fire_alert("ram_high", "RAM usage is high.", 91.0)
        return out.getvalue()

    def test_alert_fires_when_no_conversation(self):
        self._fire()
        self.mocks["save"].assert_called_once()
        self.assertTrue(_wait_for(lambda: self.mocks["speak"].called))

    def test_alert_is_held_during_conversation(self):
        main._conversation_enter()
        try:
            output = self._fire()
            output += self._fire()  # second check while still talking
        finally:
            main._conversation_exit()
        time.sleep(0.1)
        self.mocks["save"].assert_not_called()   # no cooldown started
        self.mocks["speak"].assert_not_called()
        self.mocks["emit"].assert_not_called()
        self.assertEqual(output.count("Alert held during conversation: ram_high"), 1)  # logged once

    def test_held_alert_fires_after_conversation_ends(self):
        main._conversation_enter()
        try:
            self._fire()
        finally:
            main._conversation_exit()
        self._fire()  # next 30-second check, conversation over
        self.mocks["save"].assert_called_once()
        self.assertTrue(_wait_for(lambda: self.mocks["speak"].called))

    def test_nested_conversation_stays_active_until_outer_ends(self):
        main._conversation_enter()          # e.g. wake-word session
        main._conversation_enter()          # a turn inside it
        main._conversation_exit()           # the turn ends
        self.assertTrue(main.is_conversation_active())
        main._conversation_exit()           # the session ends
        self.assertFalse(main.is_conversation_active())


class ProcessUserQueryMarksConversationTests(unittest.TestCase):

    def test_active_during_turn_and_cleared_even_on_error(self):
        seen = {}

        def failing_groq(**_kwargs):
            seen["active_during_call"] = main.is_conversation_active()
            raise RuntimeError("simulated Groq failure")

        client = mock.MagicMock()
        client.chat.completions.create.side_effect = failing_groq
        # A fallback reply is produced on error; it raises here to prove the
        # conversation is still unmarked when an exception escapes the turn.
        with mock.patch.object(main, "speak_text"), \
             mock.patch.object(main, "set_state"), \
             mock.patch.object(main, "save_message"), \
             mock.patch.object(main, "build_system_prompt", return_value={"role": "system", "content": "x"}), \
             mock.patch.object(main.event_bus, "emit"), \
             mock.patch.object(main, "_fallback_reply", side_effect=RuntimeError("escape")), \
             contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError):
                main.process_user_query(client, "test-model", [{"role": "system", "content": "x"}], "hello")
        self.assertTrue(seen["active_during_call"])
        self.assertFalse(main.is_conversation_active())


if __name__ == "__main__":
    unittest.main()
