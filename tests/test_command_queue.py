"""Tests for stage 6a: the command queue (command_queue.py) and the main loop that consumes it.

No microphone, audio, network or real Groq: turns, recording and speech are mocked.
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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import command_queue as cq  # noqa: E402
import main  # noqa: E402


class CommandValidationTests(unittest.TestCase):

    def test_valid_commands(self):
        self.assertEqual(cq.make_command("console_line", "hello"), cq.Command("console_line", "hello", "console"))
        self.assertEqual(cq.make_command("text", "hi", source="dashboard").source, "dashboard")
        self.assertEqual(cq.make_command("push_to_talk", source="hotkey").kind, "push_to_talk")
        self.assertEqual(cq.make_command("console_line", "").text, "")   # Enter = push-to-talk in the terminal

    def test_rejects_unknown_kind_source_and_bad_text(self):
        with self.assertRaises(ValueError):
            cq.make_command("run_shell", "rm -rf /")
        with self.assertRaises(ValueError):
            cq.make_command("text", "hi", source="internet")
        with self.assertRaises(ValueError):
            cq.make_command("text", 123, source="dashboard")
        with self.assertRaises(ValueError):
            cq.make_command("text", "   ", source="dashboard")

    def test_text_length_limits(self):
        cq.make_command("text", "x" * cq.MAX_TEXT, source="dashboard")
        with self.assertRaises(ValueError):
            cq.make_command("text", "x" * (cq.MAX_TEXT + 1), source="dashboard")
        cq.make_command("console_line", "x" * 5000, source="console")   # the user's own terminal: higher limit

    def test_commands_are_immutable(self):
        c = cq.make_command("quit")
        with self.assertRaises(Exception):
            c.kind = "text"


class CommandQueueTests(unittest.TestCase):

    def test_fifo_timeout_and_bound(self):
        q = cq.CommandQueue(maxsize=2)
        self.assertIsNone(q.get(timeout=0.01))
        self.assertTrue(q.put(cq.make_command("console_line", "a")))
        self.assertTrue(q.put(cq.make_command("console_line", "b")))
        self.assertFalse(q.put(cq.make_command("console_line", "c")))   # full: dropped, no unbounded growth
        self.assertEqual([q.get().text, q.get().text], ["a", "b"])

    def test_only_commands_can_be_queued(self):
        with self.assertRaises(TypeError):
            cq.CommandQueue().put({"kind": "quit"})


class ConsoleReaderTests(unittest.TestCase):

    def test_reads_one_line_per_request_and_quits_on_eof(self):
        lines = iter(["  hello  ", "v"])
        prompts = []

        def fake_input(prompt):
            prompts.append(prompt)
            try:
                return next(lines)
            except StopIteration:
                raise EOFError

        q = cq.CommandQueue()
        reader = cq.ConsoleReader(q, "> ", input_fn=fake_input)
        reader.start()
        time.sleep(0.3)
        self.assertEqual(prompts, [], "must not read before the main loop asks")
        got = []
        for _ in range(3):
            reader.request_line()
            got.append(q.get(timeout=2))
        reader.join(timeout=2)
        self.assertEqual([(c.kind, c.text) for c in got], [("console_line", "hello"), ("console_line", "v"), ("quit", "")])
        self.assertEqual(prompts, ["> ", "> ", "> "])
        self.assertFalse(reader.is_alive())


class MainLoopTests(unittest.TestCase):
    """_run_command_loop must behave exactly like the old input() loop for terminal lines."""

    def setUp(self):
        self.monitor = mock.MagicMock(is_paused=False)
        self.mocks = {}
        for name, p in [("pq", mock.patch.object(main, "process_user_query")),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("listen", mock.patch.object(main, "_listening_command")),
                        ("rec", mock.patch.object(main, "record_audio_buffer", return_value="audio")),
                        ("stt", mock.patch.object(main, "transcribe_voice", return_value="what time is it")),
                        ("timing", mock.patch.object(main, "_print_turn_timing")),
                        ("mon", mock.patch.object(main, "_health_monitor", self.monitor))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.client, self.messages = mock.MagicMock(), [{"role": "system", "content": "x"}]

    def run_lines(self, *items):
        q = cq.CommandQueue()
        for item in items:
            c = item if isinstance(item, cq.Command) else cq.make_command("console_line", item)
            q.put(dataclasses.replace(c, at=0.0))   # queued before the loop starts: not a stale key press
        out = io.StringIO()
        done = threading.Event()

        def target():
            with contextlib.redirect_stdout(out):
                main._run_command_loop(self.client, "m", self.messages, q, console=None)
            done.set()

        t = threading.Thread(target=target, daemon=True)
        t.start()
        self.assertTrue(done.wait(5), "loop did not finish (missing exit?)")
        return out.getvalue()

    def test_text_message_goes_to_a_turn(self):
        self.run_lines("hello there", "exit")
        self.mocks["pq"].assert_called_once_with(self.client, "m", self.messages, "hello there", input_mode="text")

    def test_exit_and_quit_say_goodbye_and_stop_the_monitor(self):
        for last in ["exit", "QUIT", cq.make_command("quit")]:
            self.mocks["speak"].reset_mock()
            output = self.run_lines(last)
            self.assertIn("Goodbye!", output)
            self.mocks["speak"].assert_called_with("Goodbye!")
        self.monitor.stop.assert_called()

    def test_monitoring_commands(self):
        self.run_lines("pause monitoring", "exit")
        self.monitor.pause.assert_called_once()
        self.monitor.is_paused = True
        self.run_lines("resume monitoring", "exit")
        self.monitor.resume.assert_called_once()

    def test_w_now_turns_the_always_on_wake_word_back_on(self):
        self.run_lines("w", "pause listening", "exit")
        kinds = [c.args[1] for c in self.mocks["listen"].call_args_list]
        self.assertEqual(kinds, ["resume_listening", "pause_listening"])
        self.mocks["pq"].assert_not_called()

    def test_enter_and_v_do_push_to_talk(self):
        for line in ["", "v"]:
            self.mocks["pq"].reset_mock()
            self.run_lines(line, "exit")
            args, kwargs = self.mocks["pq"].call_args
            self.assertEqual(args[3], "what time is it")
            self.assertEqual(kwargs["input_mode"], "voice")
            self.assertIn("timing", kwargs)

    def test_empty_transcription_is_skipped(self):
        self.mocks["stt"].return_value = ""
        output = self.run_lines("v", "exit")
        self.mocks["pq"].assert_not_called()
        self.assertIn("No speech detected", output)

    def test_turn_error_does_not_stop_the_loop(self):
        self.mocks["pq"].side_effect = [RuntimeError("boom"), None]
        output = self.run_lines("first", "second", "exit")
        self.assertIn("[Error]: boom", output)
        self.assertEqual(self.mocks["pq"].call_count, 2)

    def test_listening_commands_from_the_orb(self):
        self.run_lines(cq.make_command("pause_listening", source="orb"),
                       cq.make_command("resume_listening", source="orb"), "exit")
        kinds = [c.args[1] for c in self.mocks["listen"].call_args_list]
        self.assertEqual(kinds, ["pause_listening", "resume_listening"])
        self.mocks["pq"].assert_not_called()
        self.mocks["rec"].assert_not_called()

    def test_ctrl_c_says_goodbye(self):
        with mock.patch.object(main, "_next_command", side_effect=KeyboardInterrupt):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main._run_command_loop(self.client, "m", self.messages, cq.CommandQueue(), console=None)
        self.assertIn("Goodbye!", out.getvalue())
        self.monitor.stop.assert_called_once()

    def test_console_is_asked_for_a_line_each_turn(self):
        console = mock.MagicMock()
        q = cq.CommandQueue()
        for line in ["hi", "exit"]:
            q.put(cq.make_command("console_line", line))
        with contextlib.redirect_stdout(io.StringIO()):
            main._run_command_loop(self.client, "m", self.messages, q, console=console)
        self.assertEqual(console.request_line.call_count, 2)


if __name__ == "__main__":
    unittest.main()
