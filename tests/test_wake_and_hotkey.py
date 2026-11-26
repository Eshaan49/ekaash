"""Tests for stage 6c: the always-on wake-word listener, the Ctrl+Alt+E hotkey, and how the
main loop uses them.

No microphone, openWakeWord model, real hotkey, audio or Groq: all are fakes.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import dataclasses
import io
import os
import sys
import threading
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import command_queue as cq  # noqa: E402
import hotkey  # noqa: E402
import main  # noqa: E402
import wake_listener as wl  # noqa: E402


def wait_until(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class FakeModel:
    def __init__(self, hear_on_frames=()):
        self.frames = 0
        self.hear_on = set(hear_on_frames)
        self.resets = 0

    def predict(self, frame):
        self.frames += 1
        return {"hey_jarvis": 0.9 if self.frames in self.hear_on else 0.01}

    def reset(self):
        self.resets += 1


class Mic:
    """A fake microphone with its own open-stream counter (one per test, never shared)."""

    def __init__(self):
        self.open_now = 0
        self.opened = 0
        self.lock = threading.Lock()

    def __call__(self):
        return FakeStream(self)


class FakeStream:
    def __init__(self, mic):
        self.mic = mic
        with mic.lock:
            mic.opened += 1
            mic.open_now += 1
        self.closed = False

    def read(self, n):
        time.sleep(0.005)
        return np.zeros((n, 1), dtype="int16"), False

    def stop(self):
        pass

    def close(self):
        if not self.closed:
            self.closed = True
            with self.mic.lock:
                self.mic.open_now -= 1


class ListenerTests(unittest.TestCase):

    def setUp(self):
        self.mic = Mic()
        self.q = cq.CommandQueue()
        self.events = []
        self.model = FakeModel(hear_on_frames={5})

    def start(self, model_factory=None, stream_factory=None):
        listener = wl.WakeWordListener(self.q, model_factory or (lambda: (self.model, "hey_jarvis")),
                                       stream_factory or self.mic, emit=lambda k, p: self.events.append((k, p)),
                                       log=lambda *_: None)
        listener.start()
        self.addCleanup(lambda: (listener.stop(), listener.join(2)))   # finished before the next test
        self.assertTrue(listener.ready.wait(2))
        return listener

    def test_hearing_the_wake_word_releases_the_mic_and_queues_wake(self):
        listener = self.start()
        cmd = self.q.get(timeout=3)
        self.assertEqual((cmd.kind, cmd.source), ("wake", "wake_word"))
        self.assertTrue(wait_until(lambda: self.mic.open_now == 0), "mic must be released before the turn")
        self.assertFalse(listener.armed)          # paused ("busy") until the main loop resumes it
        listener.resume("busy")
        self.assertTrue(wait_until(lambda: self.mic.open_now == 1))
        self.assertTrue(listener.armed)
        self.assertGreaterEqual(self.model.resets, 1)

    def test_busy_pause_waits_for_mic_release_and_is_not_announced(self):
        self.model.hear_on = set()
        listener = self.start()
        self.assertTrue(wait_until(lambda: self.mic.open_now == 1))
        self.events.clear()
        self.assertTrue(listener.pause("busy", wait=True))
        self.assertEqual(self.mic.open_now, 0)
        listener.resume("busy")
        self.assertTrue(wait_until(lambda: self.mic.open_now == 1))
        self.assertEqual(self.events, [], "busy pauses must not flicker the dashboard")

    def test_user_pause_is_announced_and_survives_busy_resume(self):
        self.model.hear_on = set()
        listener = self.start()
        self.assertEqual(self.events[0], ("wake_word", {"armed": True, "keyword": "hey_jarvis"}))
        listener.pause("user")
        self.assertTrue(wait_until(lambda: self.mic.open_now == 0))
        listener.resume("busy")                    # end of a turn must not undo the user's pause
        time.sleep(0.3)
        self.assertEqual(self.mic.open_now, 0)
        self.assertTrue(listener.user_paused)
        listener.resume("user")
        self.assertTrue(wait_until(lambda: self.mic.open_now == 1))
        armed = [p["armed"] for k, p in self.events if k == "wake_word"]
        self.assertEqual(armed, [True, False, True])

    def test_model_failure_means_unavailable(self):
        def broken():
            raise RuntimeError("no model files")
        listener = self.start(model_factory=broken)
        self.assertFalse(listener.available)
        self.assertFalse(listener.armed)
        self.assertEqual(self.events, [])

    def test_microphone_errors_are_retried(self):
        self.model.hear_on = set()
        attempts = []

        def flaky():
            attempts.append(1)
            if len(attempts) == 1:
                raise OSError("device busy")
            return self.mic()

        with mock.patch.object(wl, "RETRY_AFTER_ERROR_S", 0.05):
            self.start(stream_factory=flaky)
            self.assertTrue(wait_until(lambda: self.mic.open_now == 1))
        self.assertGreaterEqual(len(attempts), 2)

    def test_stop_releases_mic_and_reports_off(self):
        self.model.hear_on = set()
        listener = self.start()
        self.assertTrue(wait_until(lambda: self.mic.open_now == 1))
        listener.stop()
        listener.join(2)
        self.assertEqual(self.mic.open_now, 0)
        self.assertEqual(self.events[-1][1]["armed"], False)


class FakeUser32:
    def __init__(self, register_ok=True, messages=()):
        self.register_ok = register_ok
        self.messages = list(messages)
        self.registered = []
        self.unregistered = 0

    def RegisterHotKey(self, hwnd, hid, mods, vk):
        self.registered.append((hid, mods, vk))
        return 1 if self.register_ok else 0

    def GetMessageW(self, msg_ptr, hwnd, lo, hi):
        if not self.messages:
            return 0
        message, wparam = self.messages.pop(0)
        msg = msg_ptr._obj
        msg.message, msg.wParam = message, wparam
        return 1

    def UnregisterHotKey(self, hwnd, hid):
        self.unregistered += 1

    def PostThreadMessageW(self, *a):
        return 1


class FakeKernel32:
    def GetCurrentThreadId(self):
        return 1


class HotkeyTests(unittest.TestCase):

    def test_registers_ctrl_alt_e_and_calls_back_on_press(self):
        presses = []
        user32 = FakeUser32(messages=[(hotkey.WM_HOTKEY, 0xE4A), (0x0100, 0), (hotkey.WM_HOTKEY, 999)])
        hk = hotkey.GlobalHotkey(lambda: presses.append(1), user32=user32, kernel32=FakeKernel32())
        hk.start()
        self.assertTrue(hk.wait_ready())
        hk.join(2)
        self.assertEqual(len(presses), 1)          # other messages / other hotkey ids ignored
        hid, mods, vk = user32.registered[0]
        self.assertEqual(vk, ord("E"))
        self.assertEqual(mods, hotkey.MOD_CONTROL | hotkey.MOD_ALT | hotkey.MOD_NOREPEAT)
        self.assertEqual(user32.unregistered, 1)

    def test_taken_hotkey_is_reported(self):
        hk = hotkey.GlobalHotkey(lambda: None, user32=FakeUser32(register_ok=False), kernel32=FakeKernel32())
        hk.start()
        self.assertFalse(hk.wait_ready())

    def test_debounce(self):
        presses, now = [], [100.0]
        hk = hotkey.GlobalHotkey(lambda: presses.append(1), clock=lambda: now[0])
        hk._press()
        now[0] += 0.3
        hk._press()          # too soon: ignored
        now[0] += 1.0
        hk._press()
        self.assertEqual(len(presses), 2)


class MainLoopListenerTests(unittest.TestCase):

    def setUp(self):
        self.mocks = {}
        for name, p in [("pq", mock.patch.object(main, "process_user_query")),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("wake", mock.patch.object(main, "_handle_wake_turn")),
                        ("ptt", mock.patch.object(main, "_handle_push_to_talk_turn")),
                        ("action", mock.patch.object(main, "_dashboard_action", return_value="opened")),
                        ("mon", mock.patch.object(main, "_health_monitor", mock.MagicMock()))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, main, "_terminal_confirmation_allowed", True)
        self.listener = mock.MagicMock()
        self.calls = []
        self.listener.pause.side_effect = lambda reason, **k: self.calls.append(("pause", reason))
        self.listener.resume.side_effect = lambda reason: self.calls.append(("resume", reason))
        for name in ("wake", "ptt", "pq"):
            self.mocks[name].side_effect = (lambda n: (lambda *a, **k: self.calls.append(("turn", n))))(name)

    def run_commands(self, *commands):
        q = cq.CommandQueue()
        for c in commands + (cq.make_command("console_line", "exit"),):
            q.put(dataclasses.replace(c, at=0.0))   # queued before the loop starts: not stale
        with contextlib.redirect_stdout(io.StringIO()):
            main._run_command_loop(mock.MagicMock(), "m", [], q, console=None, listener=self.listener)

    def test_wake_turn_runs_with_the_listener_paused(self):
        self.run_commands(cq.make_command("wake", source="wake_word"))
        self.assertEqual(self.calls[:4], [("resume", "busy"), ("pause", "busy"), ("turn", "wake"), ("resume", "busy")])

    def test_hotkey_push_to_talk(self):
        self.run_commands(cq.make_command("push_to_talk", source="hotkey"))
        self.mocks["ptt"].assert_called_once()
        self.assertEqual(self.mocks["ptt"].call_args.args[3], "hotkey")
        self.assertIn(("pause", "busy"), self.calls)

    def test_dashboard_commands_dont_pause_the_mic(self):
        self.run_commands(cq.make_command("show_dashboard", source="orb"))
        self.assertNotIn(("pause", "busy"), self.calls[:2])

    def test_wake_turn_refuses_tier2(self):
        seen = []
        self.mocks["wake"].side_effect = lambda *a, **k: seen.append(main._terminal_confirmation_allowed)
        self.run_commands(cq.make_command("wake", source="wake_word"))
        self.assertEqual(seen, [False])


class ListeningCommandTests(unittest.TestCase):

    def test_pause_and_resume(self):
        listener = mock.MagicMock(available=True, user_paused=False, keyword="hey_jarvis")
        with mock.patch.object(main, "speak_text") as speak, contextlib.redirect_stdout(io.StringIO()):
            main._listening_command(listener, "pause_listening")
            listener.pause.assert_called_once_with("user", wait=False)
            speak.assert_called_with("Listening paused.")
            listener.user_paused = True
            main._listening_command(listener, "resume_listening")
            listener.resume.assert_called_once_with("user")
            speak.assert_called_with("I'm listening again.")

    def test_unavailable_listener(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main._listening_command(None, "pause_listening")
            main._listening_command(mock.MagicMock(available=False), "resume_listening")
        self.assertEqual(out.getvalue().count("Not available"), 2)


class WakeTurnTests(unittest.TestCase):

    def setUp(self):
        self.mocks = {}
        for name, p in [("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("rec", mock.patch.object(main, "record_audio_until_silence", return_value="audio")),
                        ("stt", mock.patch.object(main, "transcribe_voice", return_value="what's the time")),
                        ("pq", mock.patch.object(main, "process_user_query")),
                        ("timing", mock.patch.object(main, "_print_turn_timing")),
                        ("session", mock.patch.object(main, "_run_conversation_session"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)

    def test_acknowledges_answers_then_keeps_the_session(self):
        seen_active = []
        self.mocks["pq"].side_effect = lambda *a, **k: seen_active.append(main.is_conversation_active())
        with contextlib.redirect_stdout(io.StringIO()):
            main._handle_wake_turn(mock.MagicMock(), "m", [])
        self.mocks["speak"].assert_called_once_with(main.WAKE_ACK)
        self.assertEqual(self.mocks["pq"].call_args.args[3], "what's the time")
        self.mocks["session"].assert_called_once()
        self.assertEqual(seen_active, [True])               # alerts held during the turn
        self.assertFalse(main.is_conversation_active())

    def test_no_speech_skips_the_session(self):
        self.mocks["stt"].return_value = ""
        with contextlib.redirect_stdout(io.StringIO()):
            main._handle_wake_turn(mock.MagicMock(), "m", [])
        self.mocks["pq"].assert_not_called()
        self.mocks["session"].assert_not_called()

    def test_push_to_talk_is_one_turn_without_session(self):
        with contextlib.redirect_stdout(io.StringIO()):
            main._handle_push_to_talk_turn(mock.MagicMock(), "m", [], "hotkey")
        self.mocks["pq"].assert_called_once()
        self.mocks["session"].assert_not_called()
        self.mocks["speak"].assert_not_called()             # no "Yes, I am listening" for push-to-talk


if __name__ == "__main__":
    unittest.main()
