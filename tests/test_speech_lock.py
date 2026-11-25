"""Tests for Milestone 2B item 4: overlapping speech is serialized.

Uses a fake pyttsx3 engine that behaves like the real shared engine: if a second
runAndWait() starts while one is running, it raises "run loop already started".
No real audio is played.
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
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


class FakeEngine:
    """Shared engine, like pyttsx3.init() returns. Detects overlapping run loops."""

    def __init__(self):
        self._guard = threading.Lock()
        self._running = False
        self.spoken = []
        self.errors = []

    # Calls made by speak_text_pyttsx3 before runAndWait
    def setProperty(self, *_args):
        pass

    def getProperty(self, _name):
        return []

    def say(self, text):
        self.spoken.append(text)

    def runAndWait(self):
        with self._guard:
            if self._running:
                self.errors.append("run loop already started")
                raise RuntimeError("run loop already started")
            self._running = True
        time.sleep(0.15)  # "speaking"
        with self._guard:
            self._running = False


class SpeechLockTests(unittest.TestCase):

    def setUp(self):
        self.engine = FakeEngine()
        fake_pyttsx3 = mock.MagicMock()
        fake_pyttsx3.init.return_value = self.engine
        env_without_elevenlabs = {k: v for k, v in os.environ.items() if k != "ELEVENLABS_API_KEY"}
        for p in [mock.patch.object(main, "pyttsx3", fake_pyttsx3),
                  mock.patch.object(main, "set_state"),
                  mock.patch.dict(os.environ, env_without_elevenlabs, clear=True)]:
            p.start()
            self.addCleanup(p.stop)

    def _speak_in_two_threads(self, speak_fn):
        start = threading.Barrier(2)

        def worker(text):
            start.wait()
            speak_fn(text)

        threads = [threading.Thread(target=worker, args=(t,)) for t in
                   ("Your RAM usage is high.", "Here is your answer.")]
        with contextlib.redirect_stdout(io.StringIO()):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)

    def test_fake_engine_reproduces_the_bug_without_the_lock(self):
        # Control: calling the pyttsx3 path directly (no lock) from two threads overlaps.
        self._speak_in_two_threads(main.speak_text_pyttsx3)
        self.assertIn("run loop already started", self.engine.errors)

    def test_speak_text_serializes_overlapping_speech(self):
        self._speak_in_two_threads(main.speak_text)
        self.assertEqual(self.engine.errors, [])
        self.assertCountEqual(self.engine.spoken, ["Your RAM usage is high.", "Here is your answer."])

    def test_lock_is_released_after_an_error(self):
        # If speaking raises, the next utterance must still be able to speak.
        with mock.patch.object(main, "speak_text_pyttsx3", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                main.speak_text("first")
        self.assertFalse(main._speech_lock.locked())
        main.speak_text("second")
        self.assertEqual(self.engine.spoken, ["second"])

    def test_markup_only_text_is_not_spoken(self):
        main.speak_text("https://example.com")
        self.assertEqual(self.engine.spoken, [])


if __name__ == "__main__":
    unittest.main()
