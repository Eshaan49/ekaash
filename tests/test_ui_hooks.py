"""Tests for Milestone 5 stage 5: main.py <-> UI hooks.

No microphone, audio, network, real Groq or real windows: launch functions, speak_text,
set_state and event_bus.emit are mocked.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402
from ui import launch, orb  # noqa: E402


class ShowDashboardPhraseTests(unittest.TestCase):

    def test_matches_short_requests(self):
        for text in ["show dashboard", "Show dashboard.", "Open the dashboard", "show me the dashboard!",
                     "Ekaash, show me my dashboard please", "Hey Ekaash open dashboard",
                     "can you pull up the dashboard?", "  BRING UP THE DASHBOARD  "]:
            self.assertTrue(main._is_show_dashboard_command(text), text)

    def test_ignores_other_sentences(self):
        for text in ["what is a dashboard", "how do I open the dashboard in Grafana",
                     "show me the weather", "dashboard", "close the dashboard", "",
                     "open the dashboard and search for nvidia news"]:
            self.assertFalse(main._is_show_dashboard_command(text), text)


class ShowDashboardTurnTests(unittest.TestCase):

    def setUp(self):
        self.mocks = {}
        for name, p in [("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("emit", mock.patch.object(main.event_bus, "emit")),
                        ("save", mock.patch.object(main, "save_message")),
                        ("open", mock.patch.object(launch, "open_dashboard", return_value="opened"))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.client = mock.MagicMock()
        self.messages = [{"role": "system", "content": "x"}]

    def _run(self, text="Show the dashboard.", timing=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main.process_user_query(self.client, "m", self.messages, text, input_mode="voice", timing=timing)
        return out.getvalue()

    def test_opens_without_llm_memory_or_context(self):
        output = self._run()
        self.mocks["open"].assert_called_once()
        self.client.chat.completions.create.assert_not_called()   # no LLM call
        self.mocks["save"].assert_not_called()                    # not saved to memory.db
        self.assertEqual(self.messages, [{"role": "system", "content": "x"}])   # context untouched
        self.assertIn("Ekaash: Opening the dashboard.", output)
        self.mocks["speak"].assert_called_once_with("Opening the dashboard.")
        kinds = [c.args[0] for c in self.mocks["emit"].call_args_list]
        self.assertEqual(kinds, ["user_message", "assistant_message"])  # shown in the transcript
        self.assertFalse(main.is_conversation_active())

    def test_reply_per_launch_result(self):
        for result, reply in [("already_open", "Here's the dashboard."),
                              ("missing", main.DASHBOARD_UNAVAILABLE_REPLY)]:
            self.mocks["open"].return_value = result
            self.assertIn(f"Ekaash: {reply}", self._run())
        self.mocks["open"].side_effect = OSError("cannot start")
        self.assertIn(f"Ekaash: {main.DASHBOARD_UNAVAILABLE_REPLY}", self._run())

    def test_timing_is_filled_for_voice_turns(self):
        timing = {}
        self._run(timing=timing)
        self.assertEqual(timing["llm"], 0.0)
        self.assertIn("reply_ready", timing)

    def test_other_questions_still_go_to_the_llm(self):
        self.client.chat.completions.create.side_effect = RuntimeError("stop here")
        with mock.patch.object(main, "_fallback_reply"):
            self._run("what's the weather")
        self.mocks["open"].assert_not_called()
        self.client.chat.completions.create.assert_called_once()


class EventHookTests(unittest.TestCase):

    def test_search_web_emits_titles_and_urls_only(self):
        fake = mock.MagicMock()
        fake.search.return_value = {"answer": "A", "results": [
            {"title": f"T{i}", "url": f"https://site{i}.com/a", "content": "secret snippet " * 50} for i in range(7)
        ]}
        with mock.patch.object(main, "TavilyClient", return_value=fake), \
             mock.patch.dict(os.environ, {"TAVILY_API_KEY": "test-key-not-real"}), \
             mock.patch.object(main.event_bus, "emit") as emit:
            main.search_web("x")
        calls = [c.args for c in emit.call_args_list if c.args[0] == "sources"]
        self.assertEqual(len(calls), 1)
        items = calls[0][1]["items"]
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0], {"title": "T0", "url": "https://site0.com/a"})
        self.assertNotIn("secret snippet", str(calls))

    def test_turn_timing_event(self):
        with mock.patch.object(main.event_bus, "emit") as emit, contextlib.redirect_stdout(io.StringIO()):
            main._print_turn_timing(10.0, 1.5, {"llm": 0.8, "reply_ready": 11.0, "audio_start": 12.25})
            main._print_turn_timing(10.0, 1.5, {"llm": 0.8})   # nothing spoken: no event
        self.assertEqual(emit.call_count, 1)
        kind, payload = emit.call_args.args
        self.assertEqual(kind, "turn_timing")
        self.assertEqual(payload["total_s"], 2.25)

    def test_dashboard_reads_the_new_events(self):
        from ui.dashboard.data import SnapshotBuilder
        events = [
            {"type": "session_info", "timestamp": "2026-11-25T10:00:00", "payload": {"stt": "whisper small", "llm": "openai/gpt-oss-120b"}},
            {"type": "wake_word", "timestamp": "2026-11-25T10:00:01", "payload": {"armed": True, "keyword": "hey_jarvis"}},
            {"type": "turn_timing", "timestamp": "2026-11-25T10:00:05", "payload": {"total_s": 2.25}},
        ]
        info = SnapshotBuilder.strip_info(events)
        self.assertEqual((info["wake_word"], info["llm"], info["last_reply_s"]), (True, "openai/gpt-oss-120b", 2.2))


class LaunchHelpersTests(unittest.TestCase):

    def test_child_env_strips_secrets(self):
        fake_env = {"GROQ_API_KEY": "k1", "TAVILY_API_KEY": "k2", "ELEVENLABS_API_KEY": "k3",
                    "GITHUB_TOKEN": "t", "MY_SECRET": "s", "DB_PASSWORD": "p",
                    "PATH": r"C:\Windows", "GROQ_MODEL": "openai/gpt-oss-120b"}
        with mock.patch.dict(os.environ, fake_env, clear=True):
            env = launch.child_env({"EKAASH_PARENT_PID": "42"})
        self.assertEqual(env, {"PATH": r"C:\Windows", "GROQ_MODEL": "openai/gpt-oss-120b", "EKAASH_PARENT_PID": "42"})

    def test_start_orb_passes_parent_pid_without_secrets(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "k", "PATH": "p"}, clear=True), \
             mock.patch.object(launch.subprocess, "Popen") as popen:
            launch.start_orb(parent_pid=1234)
        args, kwargs = popen.call_args
        self.assertEqual(args[0][1:], ["-m", "ui.orb"])
        self.assertEqual(kwargs["env"], {"PATH": "p", "EKAASH_PARENT_PID": "1234"})

    def test_no_orb_env_disables_it(self):
        with mock.patch.dict(os.environ, {"EKAASH_NO_ORB": "1"}), \
             mock.patch.object(launch.subprocess, "Popen") as popen:
            self.assertIsNone(launch.start_orb(parent_pid=1))
        popen.assert_not_called()

    def test_dashboard_is_also_started_without_secrets(self):
        with mock.patch.object(launch, "DASHBOARD_APP", mock.MagicMock(exists=lambda: True)), \
             mock.patch.object(launch, "dashboard_pid", return_value=None), \
             mock.patch.object(launch, "PID_FILE", mock.MagicMock()), \
             mock.patch.object(launch, "FOCUS_FILE", mock.MagicMock()), \
             mock.patch.object(launch, "CLOSE_FILE", mock.MagicMock()), \
             mock.patch.dict(os.environ, {"GROQ_API_KEY": "k", "PATH": "p"}, clear=True), \
             mock.patch.object(launch.subprocess, "Popen") as popen:
            self.assertEqual(launch.open_dashboard(), "opened")
        self.assertNotIn("GROQ_API_KEY", popen.call_args.kwargs["env"])

    def test_stop_orb_stops_children_too(self):
        child, parent = mock.MagicMock(), mock.MagicMock()
        parent.children.return_value = [child]
        with mock.patch.object(launch.psutil, "Process", return_value=parent), \
             mock.patch.object(launch.psutil, "wait_procs", return_value=([], [])):
            launch.stop_orb(mock.MagicMock(pid=5))
        child.terminate.assert_called_once()
        parent.terminate.assert_called_once()
        launch.stop_orb(None)   # no orb: nothing to do


class OrbParentWatchTests(unittest.TestCase):

    def test_parent_pid_from_env(self):
        with mock.patch.dict(os.environ, {"EKAASH_PARENT_PID": "4321"}):
            self.assertEqual(orb.parent_pid_from_env(), 4321)
        for bad in ["", "abc", "-5", "0"]:
            with mock.patch.dict(os.environ, {"EKAASH_PARENT_PID": bad}):
                self.assertIsNone(orb.parent_pid_from_env())

    def test_parent_alive(self):
        self.assertTrue(orb.parent_alive(None))                      # standalone orb: never quits
        self.assertTrue(orb.parent_alive(os.getpid()))
        with mock.patch.object(orb.psutil, "pid_exists", return_value=False):
            self.assertFalse(orb.parent_alive(999999))


if __name__ == "__main__":
    unittest.main()
