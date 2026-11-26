"""Tests for the fixes from the log review of 2026-11-26 (runs 15:54, 15:57, 16:05):

1. shut-down phrases that were missed ("You can shut down now.", "You can leave right now.")
2. Quit arriving while a recording is being transcribed: don't answer it
3. Whisper echoing its own hint text ("Ekaash, Hey Ekaash, my personal assistant Ekaash.")
4. price answers: more of the search results reach the model, plus a price rule
5. the hotkey message when the Ekaash shortcut owns Ctrl+Alt+E

No microphone, audio, Whisper model, network or Groq: all faked.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402

FROM_THE_LOG_QUIT = [
    "Okay, thanks for your assistance. You can shut down now.",
    "You can shut down yourself, Ekaash.",
    "I didn't ask for that Ekaash. You can leave right now. That's what I was saying. Thank you.",
    "Thanks, if you can leave now, shut down please.",
    "Nothing all good you can leave now. Shut down.",
]


class ShutdownPhraseTests(unittest.TestCase):

    def test_sentences_from_the_log(self):
        for text in FROM_THE_LOG_QUIT:
            self.assertTrue(main._is_quit_command(text), text)

    def test_more_ways_to_say_it(self):
        for text in ["Go ahead and shut down", "Switch off", "Go away", "Leave now", "You may go",
                     "Please leave", "Shut yourself down", "Ekaash, quit Ekaash", "Now you can go"]:
            self.assertTrue(main._is_quit_command(text), text)

    def test_near_misses_stay_normal_requests(self):
        for text in ["quit", "exit", "go", "leave it", "Let's go", "Close chrome", "turn off the lights",
                     "shut down my computer", "How do I shut down Windows?",
                     "You can go to settings and turn off Bluetooth", "I will leave now for college",
                     "See you later.", "Leave the dashboard open", "Can you switch off the wifi"]:
            self.assertFalse(main._is_quit_command(text), text)


class QuitWhileTranscribingTests(unittest.TestCase):
    """15:57 run: orb Quit was clicked during a 13 s transcription, and she still answered."""

    def setUp(self):
        self.addCleanup(main._quit_requested.clear)
        self.mocks = {}
        for name, p in [("state", mock.patch.object(main, "set_state")),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("rec", mock.patch.object(main, "record_audio_until_silence", return_value=np.zeros(16000))),
                        ("timing", mock.patch.object(main, "_print_turn_timing")),
                        ("session", mock.patch.object(main, "_run_conversation_session")),
                        ("pq", mock.patch.object(main, "process_user_query"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)

        def transcribe_then_quit(*_a, **_k):
            main._quit_requested.set()          # Quit clicked while Whisper was working
            return "Thank you so much."
        p = mock.patch.object(main, "transcribe_voice", side_effect=transcribe_then_quit)
        p.start()
        self.addCleanup(p.stop)

    def test_wake_turn(self):
        with contextlib.redirect_stdout(io.StringIO()):
            main._handle_wake_turn(mock.MagicMock(), "m", [])
        self.mocks["pq"].assert_not_called()
        self.mocks["session"].assert_not_called()

    def test_push_to_talk_turn(self):
        with contextlib.redirect_stdout(io.StringIO()):
            main._handle_push_to_talk_turn(mock.MagicMock(), "m", [], "hotkey")
        self.mocks["pq"].assert_not_called()

    def test_conversation_session(self):
        self.mocks["session"].stop()   # use the real session here
        with contextlib.redirect_stdout(io.StringIO()):
            main._run_conversation_session(mock.MagicMock(), "m", [])
        self.mocks["pq"].assert_not_called()


class PromptEchoTests(unittest.TestCase):

    def test_echoes(self):
        for text in ["Ekaash, Hey Ekaash, my personal assistant Ekaash.", "my personal assistant Ekaash",
                     "Hey Ekaash, Hey Ekaash, Hey Ekaash."]:
            self.assertTrue(main._is_prompt_echo(text), text)

    def test_real_speech(self):
        for text in ["Hey Ekaash", "Ekaash", "Hey Ekaash, what's the time?", "You are my personal assistant",
                     "Hello, my name is Eshaan.", ""]:
            self.assertFalse(main._is_prompt_echo(text), text)

    def test_transcribe_drops_the_echo(self):
        seg = SimpleNamespace(text=" " + main.WHISPER_PROMPT, no_speech_prob=0.3, avg_logprob=-0.5)
        fake_model = SimpleNamespace(transcribe=lambda *a, **k: (iter([seg]), None))
        with mock.patch.object(main, "_WHISPER_MODEL", fake_model), mock.patch.object(main, "load_whisper_model"), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main.transcribe_voice(np.zeros(16000, dtype="float32")), "")
        self.assertIn("hint text", out.getvalue())


class SearchResultLengthTests(unittest.TestCase):
    """16:05 run: with 500 characters she saw little more than Tavily's mixed-up summary."""

    def test_follow_up_gets_up_to_1500_characters_per_result(self):
        call = SimpleNamespace(id="c1", type="function",
                               function=SimpleNamespace(name="search_web", arguments='{"query": "macbook price"}'))
        first = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(role="assistant", content=None, tool_calls=[call]), finish_reason="tool_calls")])
        follow = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(role="assistant", content="It costs one lakh.", tool_calls=None), finish_reason="stop")])
        client = mock.MagicMock()
        client.chat.completions.create.side_effect = [first, follow]
        long_result = "A" * 1400 + "B" * 1000
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(main, "MEMORY_DB_PATH", os.path.join(d, "m.db")), \
             mock.patch.object(main, "speak_text"), mock.patch.object(main, "set_state"), \
             mock.patch.object(main, "execute_tool", return_value=long_result), \
             mock.patch.object(main.event_bus, "emit"), contextlib.redirect_stdout(io.StringIO()):
            main.init_memory_db()
            main.process_user_query(client, "m", [{"role": "system", "content": "x"}], "macbook price")
        sent = client.chat.completions.create.call_args_list[1].kwargs["messages"][-1]["content"]
        self.assertIn("A" * 1400, sent)            # far more than the old 500
        self.assertNotIn("B" * 200, sent)          # still capped near 1500

    def test_price_rule_in_prompt(self):
        with mock.patch.object(main, "get_all_facts", return_value=[]):
            prompt = main.build_system_prompt()["content"]
        self.assertIn("For prices, give the official or list price first", prompt)
        self.assertIn("Never present trade-in, exchange, cashback or EMI 'effective' prices as the price", prompt)


class HotkeyMessageTests(unittest.TestCase):

    def test_shortcut_detection(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"APPDATA": d}):
                self.assertFalse(main._ekaash_shortcut_installed())
                folder = os.path.join(d, "Microsoft", "Windows", "Start Menu", "Programs")
                os.makedirs(folder)
                open(os.path.join(folder, "Ekaash.lnk"), "wb").close()
                self.assertTrue(main._ekaash_shortcut_installed())


if __name__ == "__main__":
    unittest.main()
