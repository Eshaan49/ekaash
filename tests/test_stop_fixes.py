"""Tests for the fixes after the 6d hand test (2026-11-26):

1. "shut down" anywhere in what was said        (live: "Nothing all good you can leave now. Shut down.")
2. natural ways to end a conversation session   (live: "Okay, thank you for that.  See you later.")
3. background noise not taken for speech         (live: 15 s noise recordings -> "Thank you.", "Okay.")
4. orb/dashboard control commands act at once   (live: orb Quit / Pause waited behind the session)

No microphone, audio, Whisper model or Groq: all faked.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import io
import os
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import command_queue as cq  # noqa: E402
import main  # noqa: E402


class QuitAnywhereTests(unittest.TestCase):

    def test_the_sentence_from_the_hand_test(self):
        self.assertTrue(main._is_quit_command("Nothing all good you can leave now. Shut down."))

    def test_other_shapes(self):
        for text in ["Shut down.", "Okay, shut down please", "Thanks Ekaash, quit Ekaash",
                     "That's all for now; power off", "ekaash shut down"]:
            self.assertTrue(main._is_quit_command(text), text)

    def test_mentions_are_not_commands(self):
        for text in ["Can you tell me how to shut down Windows?", "I will shut down my laptop later",
                     "Close chrome", "quit", "exit", "See you later.", ""]:
            self.assertFalse(main._is_quit_command(text), text)


class SessionEndTests(unittest.TestCase):

    def test_endings(self):
        for text in ["Okay, thank you for that.  See you later.", "Bye.", "Bye bye!", "Goodbye", "That's it.",
                     "Thats all", "End the session", "You can go now", "never mind", "Stop listening",
                     "that’s all"]:
            self.assertTrue(main._is_session_end(text), text)

    def test_not_endings(self):
        for text in ["Maybe later", "That's quite interesting", "What's the latest news?",
                     "Is that it?", "Can you see your dashboard"]:
            self.assertFalse(main._is_session_end(text), text)


class SessionFlowTests(unittest.TestCase):

    def setUp(self):
        self.addCleanup(main._quit_requested.clear)
        self.mocks = {}
        for name, p in [("state", mock.patch.object(main, "set_state")),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("rec", mock.patch.object(main, "record_audio_until_silence", return_value=np.zeros(16000))),
                        ("timing", mock.patch.object(main, "_print_turn_timing")),
                        ("pq", mock.patch.object(main, "process_user_query"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)

    def run_session(self, *utterances):
        with mock.patch.object(main, "transcribe_voice", side_effect=list(utterances)), \
             contextlib.redirect_stdout(io.StringIO()):
            main._run_conversation_session(mock.MagicMock(), "m", [])

    def test_see_you_later_ends_the_session(self):
        self.run_session("Okay, thank you for that.  See you later.")
        self.mocks["pq"].assert_not_called()
        self.assertIn("going back to sleep", self.mocks["speak"].call_args.args[0])

    def test_shut_down_inside_a_sentence_shuts_down(self):
        self.mocks["pq"].side_effect = lambda *a, **k: main._quit_requested.set()
        self.run_session("Nothing all good you can leave now. Shut down.")
        self.assertEqual(self.mocks["pq"].call_args.args[3], "Nothing all good you can leave now. Shut down.")
        self.assertTrue(main._quit_requested.is_set())

    def test_quit_mid_session_stops_before_the_next_recording(self):
        main._quit_requested.set()
        self.run_session("should never be heard")
        self.mocks["pq"].assert_not_called()


class FakeMic:
    """A fake sounddevice.InputStream: plays back a list of RMS levels, one per 100 ms chunk."""

    def __init__(self, levels, seed=1):
        self.levels = list(levels)
        self.rng = np.random.default_rng(seed)
        self.reads = 0

    def __call__(self, **_kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        level = self.levels[min(self.reads, len(self.levels) - 1)]
        self.reads += 1
        return (self.rng.normal(0, level, size=(n, 1)).astype("float32"), False)


class NoisyRoomTests(unittest.TestCase):

    def record(self, mic, **kwargs):
        with mock.patch.object(main, "sd", SimpleNamespace(InputStream=mic)), \
             mock.patch.object(main, "wavfile", None), contextlib.redirect_stdout(io.StringIO()):
            return main.record_audio_until_silence(**kwargs)

    def test_threshold_follows_the_room(self):
        self.assertEqual(main._silence_threshold(0.001), 0.01)                  # quiet room: base level
        self.assertAlmostEqual(main._silence_threshold(0.02), 0.04)             # noisy room: 2x the noise
        self.assertEqual(main._silence_threshold(0.2), main.SILENCE_THRESHOLD_CAP)   # never above the cap

    def test_noisy_room_still_detects_silence(self):
        # 1 s of speech (0.2) then steady room noise (0.02). A fixed 0.01 threshold never saw
        # silence here and recorded the full 15 s; the adaptive one stops after ~2.5 s of noise.
        mic = FakeMic([0.2] * 10 + [0.02] * 200)
        audio = self.record(mic)
        seconds = len(audio) / 16000
        self.assertLess(seconds, 5.0)
        self.assertGreater(seconds, 3.0)

    def test_quiet_room_unchanged(self):
        mic = FakeMic([0.2] * 10 + [0.001] * 200)
        self.assertLess(len(self.record(mic)) / 16000, 5.0)

    def test_stop_event_ends_recording_early(self):
        stop = threading.Event()
        stop.set()
        audio = self.record(FakeMic([0.2] * 200), stop_event=stop)
        self.assertEqual(len(audio), 0)


class WhisperNoiseTests(unittest.TestCase):

    def transcribe(self, segments):
        fake_model = SimpleNamespace(transcribe=lambda *a, **k: (iter(segments), None))
        with mock.patch.object(main, "_WHISPER_MODEL", fake_model), \
             mock.patch.object(main, "load_whisper_model"), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            return main.transcribe_voice(np.zeros(16000, dtype="float32")), out.getvalue()

    def test_made_up_segments_are_dropped(self):
        seg = lambda text, ns, lp: SimpleNamespace(text=text, no_speech_prob=ns, avg_logprob=lp)
        text, out = self.transcribe([seg(" What's the weather?", 0.05, -0.3), seg(" Thank you.", 0.9, -1.4)])
        self.assertEqual(text, "What's the weather?")
        self.assertIn("Ignored likely noise", out)

    def test_confident_short_reply_is_kept(self):
        text, _ = self.transcribe([SimpleNamespace(text=" Thank you.", no_speech_prob=0.1, avg_logprob=-0.2)])
        self.assertEqual(text, "Thank you.")

    def test_full_length_recording_with_almost_no_words_is_noise(self):
        full = np.zeros(15 * 16000, dtype="float32")
        short = np.zeros(3 * 16000, dtype="float32")
        with mock.patch.object(main, "transcribe_voice", return_value="Okay."), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main._transcribe_recording(full, max_duration=15.0), "")
            self.assertEqual(main._transcribe_recording(short, max_duration=15.0), "Okay.")
        with mock.patch.object(main, "transcribe_voice", return_value="What is the weather in Pune today?"):
            self.assertEqual(main._transcribe_recording(full, max_duration=15.0),
                             "What is the weather in Pune today?")


class RepeatedPhraseTests(unittest.TestCase):
    """Second hand test (2026-11-26): 8.8 s of unclear sound became "I'm sorry." x3."""

    def test_repeated_phrases_are_noise(self):
        for text in ["I'm sorry.  I'm sorry.  I'm sorry.", "Thank you. Thank you. Thank you. Thank you.",
                     "sorry sorry sorry", "Okay, okay, okay."]:
            self.assertTrue(main._is_repeated_phrase(text), text)

    def test_real_sentences_are_kept(self):
        for text in ["Surprise of a MacBook Air M5.", "I'm sorry, I'm sorry, what did you say?",
                     "Sorry.", "No, no.", "What's the weather? What's the time?", ""]:
            self.assertFalse(main._is_repeated_phrase(text), text)

    def test_transcribe_drops_the_repeat(self):
        seg = SimpleNamespace(text=" I'm sorry.  I'm sorry.  I'm sorry.", no_speech_prob=0.2, avg_logprob=-0.4)
        fake_model = SimpleNamespace(transcribe=lambda *a, **k: (iter([seg]), None))
        with mock.patch.object(main, "_WHISPER_MODEL", fake_model), mock.patch.object(main, "load_whisper_model"), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main.transcribe_voice(np.zeros(16000, dtype="float32")), "")
        self.assertIn("one phrase repeated", out.getvalue())


class SearchDontGuessTests(unittest.TestCase):
    """Second hand test: she said "Apple hasn't announced a MacBook Air with an M5" without searching."""

    def test_prompt_requires_search_for_things_that_change(self):
        with mock.patch.object(main, "get_all_facts", return_value=[]):
            prompt = main.build_system_prompt()["content"]
        self.assertIn("For products, prices, releases, news", prompt)
        self.assertIn("call search_web before answering", prompt)
        self.assertIn("Never say something doesn't exist, hasn't been announced", prompt)


class UrgentCommandTests(unittest.TestCase):

    def setUp(self):
        self.addCleanup(main._quit_requested.clear)

    def test_control_commands_skip_the_queue(self):
        q, handled = cq.CommandQueue(), []
        items = [{"kind": "quit", "text": "", "source": "orb"},
                 {"kind": "pause_listening", "text": "", "source": "orb"},
                 {"kind": "text", "text": "hello", "source": "dashboard"}]
        cq.InboxWatcher(q, read_inbox=lambda: items, urgent=handled.append).poll_once()
        self.assertEqual([c.kind for c in handled], ["quit", "pause_listening"])
        self.assertEqual(q.get(timeout=0.1).text, "hello")
        self.assertIsNone(q.get(timeout=0.05))

    def test_handler_actions(self):
        listener = mock.MagicMock()
        with mock.patch.object(main, "_listening_command") as listening, \
             mock.patch.object(main, "_dashboard_action", return_value="opened") as dash, \
             contextlib.redirect_stdout(io.StringIO()):
            main._handle_urgent_command(cq.make_command("pause_listening", source="orb"), listener)
            main._handle_urgent_command(cq.make_command("show_dashboard", source="orb"), listener)
            self.assertFalse(main._quit_requested.is_set())
            main._handle_urgent_command(cq.make_command("quit", source="orb"), listener)
        listening.assert_called_once_with(listener, "pause_listening")
        dash.assert_called_once_with("show")
        self.assertTrue(main._quit_requested.is_set())

    def test_idle_loop_notices_quit_at_once(self):
        monitor = mock.MagicMock()
        with mock.patch.object(main, "set_state"), mock.patch.object(main, "speak_text") as speak, \
             mock.patch.object(main, "_health_monitor", monitor), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            threading.Timer(0.3, main._quit_requested.set).start()
            t0 = time.monotonic()
            main._run_command_loop(mock.MagicMock(), "m", [], cq.CommandQueue(), console=None, idle_exit_s=None)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertIn("Shutting down as requested", out.getvalue())
        self.assertNotIn("[Auto-sleep]", out.getvalue())
        monitor.stop.assert_called_once()
        speak.assert_not_called()


if __name__ == "__main__":
    unittest.main()
