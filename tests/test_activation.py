"""Tests for stage 6d: activation key launcher, background mode, single instance, quitting,
auto-sleep, voice 'pause listening', the honesty rule, and the fixes from the 6c hand test.

No real processes, shortcuts, windows, audio or Groq: everything external is mocked, and
only temporary files are written.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import dataclasses
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import command_queue as cq  # noqa: E402
import ekaash_launcher  # noqa: E402
import main  # noqa: E402
from tools import install_shortcuts  # noqa: E402
from ui import launch  # noqa: E402


def call(name, arguments):
    return [SimpleNamespace(id="c1", type="function", function=SimpleNamespace(name=name, arguments=arguments))]


class CommandTimestampTests(unittest.TestCase):

    def test_commands_record_when_they_were_made_but_compare_without_it(self):
        a = cq.make_command("wake", source="hotkey")
        self.assertGreater(a.at, 0)
        self.assertEqual(a, dataclasses.replace(a, at=a.at + 5))

    def test_launcher_may_summon_through_the_inbox(self):
        self.assertEqual(cq.command_from_inbox({"kind": "wake", "text": "", "source": "launcher"}).kind, "wake")
        self.assertIsNone(cq.command_from_inbox({"kind": "console_line", "text": "exit", "source": "launcher"}))


class HandTestFixes(unittest.TestCase):

    def test_blank_argument_names_are_ignored(self):
        # Seen live: take_screenshot called with {"": ""} was rejected and retried.
        self.assertIsNone(main._invalid_tool_call_reason(call("take_screenshot", '{"": ""}')))
        self.assertIsNone(main._invalid_tool_call_reason(call("search_web", '{"query": "x", " ": 1}')))
        self.assertIn("unexpected", main._invalid_tool_call_reason(call("take_screenshot", '{"path": "x"}')))

    def test_system_prompt_forbids_claiming_actions_no_tool_did(self):
        with mock.patch.object(main, "get_all_facts", return_value=[]):
            prompt = main.build_system_prompt()["content"]
        self.assertIn("[Honesty About Actions]", prompt)
        self.assertIn("Never say you did, are doing, or will do", prompt)


class LocalCommandPhraseTests(unittest.TestCase):

    def matches(self, regex, text):
        return bool(regex.match(main._normalize_command_text(text)))

    def test_quit_phrases(self):
        for text in ["shut down", "Shut down.", "Ekaash, shut down", "shutdown please", "quit Ekaash",
                     "turn off Ekaash", "power off", "Hey Ekaash shut down now", "close yourself"]:
            self.assertTrue(self.matches(main._QUIT_RE, text), text)
        for text in ["quit", "exit", "close chrome", "shut down my computer", "how do I shut down Windows",
                     "turn off the lights", "goodbye"]:
            self.assertFalse(self.matches(main._QUIT_RE, text), text)

    def test_listening_phrases(self):
        for text in ["Pause listening.", "Ekaash, pause listening", "mute the wake word"]:
            self.assertTrue(self.matches(main._PAUSE_LISTENING_RE, text), text)
        for text in ["resume listening", "Start listening please", "unmute wake word"]:
            self.assertTrue(self.matches(main._RESUME_LISTENING_RE, text), text)
        for text in ["pause the music", "stop listening to me", "listening"]:
            self.assertFalse(self.matches(main._PAUSE_LISTENING_RE, text), text)


class LocalCommandTurnTests(unittest.TestCase):

    def setUp(self):
        self.mocks = {}
        for name, p in [("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("emit", mock.patch.object(main.event_bus, "emit"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.addCleanup(main._quit_requested.clear)
        self.client = mock.MagicMock()

    def run_turn(self, text):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main.process_user_query(self.client, "m", [{"role": "system", "content": "x"}], text, input_mode="voice")
        return out.getvalue()

    def test_shut_down_really_shuts_down(self):
        output = self.run_turn("Ekaash, shut down")
        self.client.chat.completions.create.assert_not_called()
        self.assertTrue(main._quit_requested.is_set())
        self.mocks["speak"].assert_called_once_with(main.QUIT_REPLY)
        self.assertIn(main.QUIT_REPLY, output)

    def test_pause_listening_by_voice_really_pauses(self):
        listener = mock.MagicMock(available=True, keyword="hey_jarvis")
        with mock.patch.object(main, "_active_listener", listener):
            self.run_turn("Pause listening.")
            listener.pause.assert_called_once_with("user", wait=False)
            self.run_turn("resume listening")
            listener.resume.assert_called_once_with("user")
        self.client.chat.completions.create.assert_not_called()
        spoken = [c.args[0] for c in self.mocks["speak"].call_args_list]
        self.assertTrue(spoken[0].startswith("Listening paused"))
        self.assertEqual(spoken[1], "I'm listening for hey jarvis again.")

    def test_pause_listening_without_a_listener_says_so(self):
        with mock.patch.object(main, "_active_listener", None):
            self.run_turn("pause listening")
        self.mocks["speak"].assert_called_once_with("The wake word isn't running right now.")


class LoopLifecycleTests(unittest.TestCase):

    def setUp(self):
        self.monitor = mock.MagicMock()
        self.mocks = {}
        for name, p in [("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("wake", mock.patch.object(main, "_handle_wake_turn")),
                        ("mon", mock.patch.object(main, "_health_monitor", self.monitor))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.addCleanup(main._quit_requested.clear)
        self.addCleanup(setattr, main, "_terminal_confirmation_allowed", True)

    def run_loop(self, q, idle_exit_s=None):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main._run_command_loop(mock.MagicMock(), "m", [], q, console=None, idle_exit_s=idle_exit_s)
        return out.getvalue()

    def test_quit_requested_during_a_turn_ends_the_loop(self):
        q = cq.CommandQueue()
        q.put(dataclasses.replace(cq.make_command("wake", source="wake_word"), at=0.0))
        self.mocks["wake"].side_effect = lambda *a: main._quit_requested.set()
        output = self.run_loop(q)
        self.assertIn("Shutting down as requested", output)
        self.monitor.stop.assert_called_once()

    def test_auto_sleep_exits_quietly_after_the_idle_time(self):
        t0 = time.monotonic()
        output = self.run_loop(cq.CommandQueue(), idle_exit_s=0.5)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertIn("[Auto-sleep]", output)
        self.monitor.stop.assert_called_once()
        self.mocks["speak"].assert_not_called()      # nobody is there: no "Goodbye" out loud

    def test_key_presses_from_during_a_conversation_are_dropped(self):
        q = cq.CommandQueue()
        stale = cq.make_command("wake", source="hotkey")       # made before the loop went idle
        time.sleep(0.01)
        q.put(stale)
        q.put(dataclasses.replace(cq.make_command("console_line", "exit"), at=0.0))
        output = self.run_loop(q)
        self.mocks["wake"].assert_not_called()
        self.assertIn("Ignored a key press", output)

    def test_startup_summon_is_never_dropped(self):
        q = cq.CommandQueue()
        q.put(cq.make_command("wake", source="system"))          # --summon, queued before the loop
        time.sleep(0.01)
        q.put(dataclasses.replace(cq.make_command("console_line", "exit"), at=0.0))
        self.run_loop(q)
        self.mocks["wake"].assert_called_once()


class SessionQuitTests(unittest.TestCase):

    def test_session_ends_after_shut_down(self):
        self.addCleanup(main._quit_requested.clear)
        with mock.patch.object(main, "set_state"), \
             mock.patch.object(main, "record_audio_until_silence", return_value="audio"), \
             mock.patch.object(main, "transcribe_voice", return_value="shut down"), \
             mock.patch.object(main, "_print_turn_timing"), \
             mock.patch.object(main, "process_user_query", side_effect=lambda *a, **k: main._quit_requested.set()) as pq, \
             contextlib.redirect_stdout(io.StringIO()):
            main._run_conversation_session(mock.MagicMock(), "m", [])
        self.assertEqual(pq.call_count, 1)


class SingleInstanceTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(launch, "EKAASH_PID_FILE", Path(self._tmp.name) / "ekaash.pid")
        p.start()
        self.addCleanup(p.stop)

    def test_pid_file_roundtrip(self):
        self.assertIsNone(launch.ekaash_pid())
        launch.write_ekaash_pid(4242)
        running = mock.MagicMock()
        running.is_running.return_value = True
        running.cmdline.return_value = [r"C:\venv\pythonw.exe", r"C:\ekaash\main.py", "--background"]
        with mock.patch.object(launch.psutil, "Process", return_value=running):
            self.assertEqual(launch.ekaash_pid(), 4242)
        running.cmdline.return_value = ["notepad.exe"]                    # PID reused by another program
        with mock.patch.object(launch.psutil, "Process", return_value=running):
            self.assertIsNone(launch.ekaash_pid())
        launch.clear_ekaash_pid(9999)                                     # someone else's: kept
        self.assertTrue(launch.EKAASH_PID_FILE.exists())
        launch.clear_ekaash_pid(4242)
        self.assertFalse(launch.EKAASH_PID_FILE.exists())

    def test_second_ekaash_does_not_start(self):
        with mock.patch.object(launch, "ekaash_pid", return_value=1234), \
             mock.patch.object(main, "Groq") as groq, \
             contextlib.redirect_stdout(io.StringIO()) as out:
            main.run_ekaash(background=False)
        groq.assert_not_called()
        self.assertIn("already running", out.getvalue())


class LauncherTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        p = mock.patch.object(ekaash_launcher, "STATUS_JSON", Path(self._tmp.name) / "status.json")
        p.start()
        self.addCleanup(p.stop)

    def test_running_ekaash_is_summoned_not_restarted(self):
        popen = mock.MagicMock()
        with mock.patch.object(launch, "ekaash_pid", return_value=1234), \
             mock.patch.object(launch, "send_command", return_value=True) as send:
            self.assertEqual(ekaash_launcher.main(popen=popen), "summoned")
        send.assert_called_once_with("wake", "", "launcher")
        popen.assert_not_called()

    def test_closed_ekaash_is_started_in_the_background_with_the_orb_at_once(self):
        popen = mock.MagicMock(return_value=mock.MagicMock(pid=777))
        with mock.patch.object(launch, "ekaash_pid", return_value=None), \
             mock.patch.object(launch, "start_orb") as orb, \
             mock.patch.dict(os.environ, {"GROQ_API_KEY": "secret", "PATH": "p"}, clear=True):
            self.assertEqual(ekaash_launcher.main(popen=popen), "started")
        args, kwargs = popen.call_args
        self.assertTrue(args[0][1].endswith("main.py"))
        self.assertEqual(args[0][2:], ["--background", "--summon"])
        self.assertEqual(kwargs["env"].get("EKAASH_NO_ORB"), "1")      # the launcher shows the orb itself
        self.assertNotIn("GROQ_API_KEY", kwargs["env"])                  # main.py reads .env itself
        orb.assert_called_once_with(parent_pid=777)                      # orb exits when Ekaash exits
        state = json.loads(ekaash_launcher.STATUS_JSON.read_text(encoding="utf-8"))["state"]
        self.assertEqual(state, "thinking")                              # orb appears at once, spinning


class BackgroundModeTests(unittest.TestCase):

    def test_log_is_rotated_when_too_big(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ekaash.log")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x" * 100)
            old_out, old_err = sys.stdout, sys.stderr
            try:
                log = main._setup_background_log(path, max_bytes=50)
                print("hello from background")
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            log.close()
            self.assertTrue(os.path.exists(path + ".1"))
            text = open(path, encoding="utf-8").read()
            self.assertIn("(background, pid", text)
            self.assertIn("hello from background", text)

    def test_idle_exit_setting(self):
        for value, expected in [(None, 600), ("30", 1800), ("0", None), ("abc", 600)]:
            env = {} if value is None else {main.IDLE_EXIT_ENV: value}
            with mock.patch.dict(os.environ, env, clear=False):
                if value is None:
                    os.environ.pop(main.IDLE_EXIT_ENV, None)
                self.assertEqual(main._idle_exit_seconds(), expected, value)

    def test_command_line_flags(self):
        args = main._parse_args(["--background", "--summon"])
        self.assertTrue(args.background and args.summon)
        args = main._parse_args([])
        self.assertFalse(args.background or args.summon)


class ShortcutTests(unittest.TestCase):

    def test_specs(self):
        specs = install_shortcuts.shortcut_specs()
        self.assertEqual([s["EK_FOLDER"] for s in specs], ["Programs", "Desktop"])
        self.assertEqual([s["EK_HOTKEY"] for s in specs], ["CTRL+ALT+E", ""])   # one shortcut owns the key
        for s in specs:
            self.assertTrue(s["EK_TARGET"].endswith("pythonw.exe"))          # no terminal window
            self.assertIn("ekaash_launcher.py", s["EK_ARGS"])
            self.assertTrue(s["EK_ICON"].endswith("ekaash.ico,0"))


class OrbMenuTests(unittest.TestCase):

    def test_menu_commands_go_through_the_inbox(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from ui import orb
        with mock.patch.dict(os.environ, {"EKAASH_PARENT_PID": "1234"}), \
             mock.patch.object(orb.launch, "send_command", return_value=True) as send:
            for kind in ("pause_listening", "resume_listening", "quit"):
                self.assertTrue(orb.send_menu_command(kind))
        self.assertEqual([c.args for c in send.call_args_list],
                         [("pause_listening", "", "orb"), ("resume_listening", "", "orb"), ("quit", "", "orb")])

    def test_standalone_orb_just_closes_on_quit(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from ui import orb
        env = {k: v for k, v in os.environ.items() if k != "EKAASH_PARENT_PID"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(orb.launch, "ekaash_pid", return_value=None), \
             mock.patch.object(orb.QApplication, "quit") as quit_app, \
             mock.patch.object(orb.launch, "send_command") as send:
            orb.send_menu_command("quit")
        quit_app.assert_called_once()
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
