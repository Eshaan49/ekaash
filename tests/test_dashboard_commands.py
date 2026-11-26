"""Tests for stage 6b: dashboard -> Ekaash commands, Tier 2 safety, show/hide/close-with-Ekaash,
and the Ekaash icon/identity.

Only temporary folders are used for the inbox and control files; no real window, audio,
network or Groq.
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
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import command_queue as cq  # noqa: E402
import main  # noqa: E402
from ui import branding, launch  # noqa: E402
from ui.dashboard import app as dash  # noqa: E402


class TempPathsMixin:
    """Points every launch.* file/folder at a temporary directory."""

    def use_temp_paths(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        for name, value in [("INBOX_DIR", tmp / "inbox"), ("FOCUS_FILE", tmp / "dashboard.focus"),
                            ("CLOSE_FILE", tmp / "dashboard.close"), ("PID_FILE", tmp / "dashboard.pid")]:
            p = mock.patch.object(launch, name, value)
            p.start()
            self.addCleanup(p.stop)
        return tmp


class InboxTests(TempPathsMixin, unittest.TestCase):

    def setUp(self):
        self.use_temp_paths()

    def test_send_and_read_roundtrip_oldest_first_and_files_deleted(self):
        self.assertTrue(launch.send_command("text", "first", "dashboard"))
        self.assertTrue(launch.send_command("push_to_talk", "", "dashboard"))
        items = launch.read_inbox()
        self.assertEqual([(i["kind"], i["text"]) for i in items], [("text", "first"), ("push_to_talk", "")])
        self.assertEqual(list(launch.INBOX_DIR.iterdir()), [])
        self.assertEqual(launch.read_inbox(), [])

    def test_oversized_and_junk_files_are_dropped(self):
        self.assertFalse(launch.send_command("text", "x" * 5000, "dashboard"))   # over 4 KB: not written
        launch.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        (launch.INBOX_DIR / "1-a.json").write_text("{not json", encoding="utf-8")
        (launch.INBOX_DIR / "2-b.json").write_text('["a list"]', encoding="utf-8")
        (launch.INBOX_DIR / "3-c.json").write_text("x" * 5000, encoding="utf-8")
        self.assertEqual(launch.read_inbox(), [])
        self.assertEqual(list(launch.INBOX_DIR.glob("*.json")), [])

    def test_half_written_files_are_not_read(self):
        launch.INBOX_DIR.mkdir(parents=True, exist_ok=True)
        (launch.INBOX_DIR / "9-z.tmp").write_text('{"kind": "quit", "source": "orb"}', encoding="utf-8")
        self.assertEqual(launch.read_inbox(), [])

    def test_clear_inbox(self):
        launch.send_command("text", "old", "dashboard")
        launch.clear_inbox()
        self.assertEqual(launch.read_inbox(), [])


class InboxValidationTests(unittest.TestCase):

    def test_only_allowed_kinds_and_sources_pass(self):
        ok = cq.command_from_inbox({"kind": "text", "text": "hi", "source": "dashboard"})
        self.assertEqual(ok, cq.Command("text", "hi", "dashboard"))
        for bad in [
            {"kind": "console_line", "text": "exit", "source": "dashboard"},   # terminal words can't be faked
            {"kind": "text", "text": "hi", "source": "console"},                # nor the terminal as source
            {"kind": "run_shell", "text": "del *", "source": "dashboard"},
            {"kind": "text", "text": "x" * (cq.MAX_TEXT + 1), "source": "dashboard"},
            {"kind": "text", "text": 42, "source": "dashboard"},
            {"kind": "text", "text": "  ", "source": "dashboard"},
            "not a dict", None,
        ]:
            self.assertIsNone(cq.command_from_inbox(bad), bad)

    def test_watcher_queues_valid_and_counts_rejected(self):
        q = cq.CommandQueue()
        items = [{"kind": "text", "text": "hello", "source": "dashboard"},
                 {"kind": "console_line", "text": "exit", "source": "dashboard"}]
        watcher = cq.InboxWatcher(q, read_inbox=lambda: items)
        self.assertEqual(watcher.poll_once(), 1)
        self.assertEqual(watcher.rejected, 1)
        self.assertEqual(q.get(timeout=0.1).text, "hello")


class MainLoopDashboardTests(unittest.TestCase):

    def setUp(self):
        self.mocks = {}
        for name, p in [("pq", mock.patch.object(main, "process_user_query")),
                        ("speak", mock.patch.object(main, "speak_text")),
                        ("state", mock.patch.object(main, "set_state")),
                        ("rec", mock.patch.object(main, "record_audio_until_silence", return_value="audio")),
                        ("stt", mock.patch.object(main, "transcribe_voice", return_value="hello there")),
                        ("timing", mock.patch.object(main, "_print_turn_timing")),
                        ("action", mock.patch.object(main, "_dashboard_action", return_value="closed")),
                        ("mon", mock.patch.object(main, "_health_monitor", mock.MagicMock()))]:
            self.mocks[name] = p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, main, "_terminal_confirmation_allowed", True)
        self.seen_flags = []
        self.mocks["pq"].side_effect = lambda *a, **k: self.seen_flags.append(main._terminal_confirmation_allowed)

    def run_commands(self, *commands):
        q = cq.CommandQueue()
        for c in commands + (cq.make_command("console_line", "exit"),):
            q.put(dataclasses.replace(c, at=0.0))   # queued before the loop starts: not stale
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main._run_command_loop(mock.MagicMock(), "m", [], q, console=None)
        return out.getvalue()

    def test_dashboard_text_is_always_a_message(self):
        self.run_commands(cq.make_command("text", "exit", source="dashboard"),
                          cq.make_command("text", "w", source="dashboard"))
        texts = [c.args[3] for c in self.mocks["pq"].call_args_list]
        self.assertEqual(texts, ["exit", "w"])      # sent to the LLM as text, not run as terminal commands
        self.assertEqual(self.mocks["pq"].call_args.kwargs["input_mode"], "text")

    def test_tier2_confirmation_only_for_terminal_turns(self):
        self.run_commands(cq.make_command("text", "delete x.txt", source="dashboard"),
                          cq.make_command("console_line", "delete y.txt"))
        self.assertEqual(self.seen_flags, [False, True])

    def test_dashboard_push_to_talk_records_one_voice_turn(self):
        self.run_commands(cq.make_command("push_to_talk", source="dashboard"))
        self.mocks["rec"].assert_called_once()
        args, kwargs = self.mocks["pq"].call_args
        self.assertEqual((args[3], kwargs["input_mode"]), ("hello there", "voice"))
        self.assertEqual(self.seen_flags, [False])

    def test_show_and_hide_dashboard_commands(self):
        self.run_commands(cq.make_command("show_dashboard", source="orb"), cq.make_command("hide_dashboard", source="orb"))
        self.assertEqual([c.args[0] for c in self.mocks["action"].call_args_list], ["show", "hide"])
        self.mocks["pq"].assert_not_called()


class Tier2RefusalTests(unittest.TestCase):
    """A Tier 2 tool requested in a non-terminal turn must be refused without input()."""

    def test_delete_file_is_refused_without_asking(self):
        call = SimpleNamespace(id="c1", type="function",
                               function=SimpleNamespace(name="delete_file", arguments='{"path": "x.txt"}'))
        first = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(role="assistant", content=None, tool_calls=[call]), finish_reason="tool_calls")])
        follow = SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(role="assistant", content="I can only do that from the terminal.", tool_calls=None),
            finish_reason="stop")])
        client = mock.MagicMock()
        client.chat.completions.create.side_effect = [first, follow]
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(main, "MEMORY_DB_PATH", os.path.join(d, "m.db")), \
             mock.patch.object(main, "_terminal_confirmation_allowed", False), \
             mock.patch.object(main, "speak_text"), mock.patch.object(main, "set_state"), \
             mock.patch.object(main, "execute_tool") as execute, \
             mock.patch.object(main.event_bus, "emit") as emit, \
             mock.patch("builtins.input", side_effect=AssertionError("must not ask")), \
             contextlib.redirect_stdout(io.StringIO()):
            main.init_memory_db()
            main.process_user_query(client, "m", [{"role": "system", "content": "x"}], "delete x.txt")
        execute.assert_not_called()
        failed = [c.args[1] for c in emit.call_args_list if c.args[0] == "tool_failed"]
        self.assertEqual(failed[0]["reason"], "needs_terminal")
        follow_up_text = client.chat.completions.create.call_args_list[1].kwargs["messages"][-1]["content"]
        self.assertIn("needs a y/n confirmation typed in the terminal", follow_up_text)

    def test_dashboard_activity_label(self):
        from ui.dashboard.data import SnapshotBuilder
        events = [{"type": "tool_failed", "timestamp": "2026-11-25T10:00:00",
                   "payload": {"tool_name": "delete_file", "reason": "needs_terminal"}}]
        self.assertEqual(SnapshotBuilder.activity(events)[0]["text"], "Needs the terminal: deleting a file")


class HideDashboardPhraseTests(unittest.TestCase):

    def test_phrases(self):
        for text in ["hide dashboard", "Close the dashboard.", "Ekaash, hide my dashboard please", "can you close dashboard"]:
            self.assertTrue(main._is_hide_dashboard_command(text), text)
        for text in ["show dashboard", "close chrome", "how do I close the dashboard in Grafana"]:
            self.assertFalse(main._is_hide_dashboard_command(text), text)


class ApiSendTests(unittest.TestCase):

    def make_api(self, online=True):
        builder = mock.MagicMock()
        builder.is_ekaash_running.return_value = online
        self.sent = []
        return dash.Api(builder=builder, sender=lambda *a: self.sent.append(a) or True)

    def test_send_text_validation(self):
        api = self.make_api()
        self.assertFalse(api.send_text(None)["ok"])
        self.assertFalse(api.send_text("   ")["ok"])
        self.assertIn("Too long", api.send_text("x" * 1001)["error"])
        self.assertEqual(self.sent, [])
        self.assertEqual(api.send_text("  what's   new?  "), {"ok": True, "error": ""})
        self.assertEqual(self.sent, [("text", "what's new?", "dashboard")])

    def test_nothing_is_sent_while_ekaash_is_offline(self):
        api = self.make_api(online=False)
        self.assertEqual(api.send_text("hi")["error"], "Ekaash isn't running.")
        self.assertEqual(api.push_to_talk()["error"], "Ekaash isn't running.")
        self.assertEqual(self.sent, [])

    def test_push_to_talk(self):
        api = self.make_api()
        self.assertTrue(api.push_to_talk()["ok"])
        self.assertEqual(self.sent, [("push_to_talk", "", "dashboard")])


class WindowControlTests(TempPathsMixin, unittest.TestCase):

    def setUp(self):
        self.use_temp_paths()
        self.window = mock.MagicMock()

    def test_close_file_closes_the_window(self):
        launch._touch(launch.CLOSE_FILE)
        self.assertEqual(dash.WindowController(self.window).check_once(), "close")
        self.window.destroy.assert_called_once()
        self.assertFalse(launch.CLOSE_FILE.exists())

    def test_focus_file_brings_it_to_front(self):
        launch._touch(launch.FOCUS_FILE)
        with mock.patch.object(dash, "bring_to_front") as front:
            self.assertEqual(dash.WindowController(self.window).check_once(), "focus")
        front.assert_called_once_with(self.window)
        self.window.destroy.assert_not_called()

    def test_closes_when_ekaash_exits(self):
        controller = dash.WindowController(self.window, parent_pid=999999)
        with mock.patch("psutil.pid_exists", return_value=False):
            self.assertEqual(controller.check_once(), "close")
        self.window.destroy.assert_called_once()

    def test_nothing_to_do(self):
        controller = dash.WindowController(self.window, parent_pid=os.getpid())
        self.assertEqual(controller.check_once(), "")
        self.window.destroy.assert_not_called()

    def test_open_brings_existing_window_forward_and_close_dashboard(self):
        with mock.patch.object(launch, "dashboard_pid", return_value=1234), \
             mock.patch.object(launch, "DASHBOARD_APP", mock.MagicMock(exists=lambda: True)):
            self.assertEqual(launch.open_dashboard(), "already_open")
        self.assertTrue(launch.FOCUS_FILE.exists())
        self.assertEqual(launch.close_dashboard(), "not_open")
        # Running dashboard that closes itself after the request:
        pids = iter([1234, 1234, None])
        with mock.patch.object(launch, "dashboard_pid", side_effect=lambda: next(pids)), \
             mock.patch.object(launch, "_terminate_tree") as kill:
            self.assertEqual(launch.close_dashboard(timeout=1.0), "closed")
        kill.assert_not_called()
        # One that doesn't respond is terminated:
        with mock.patch.object(launch, "dashboard_pid", return_value=1234), \
             mock.patch.object(launch, "_terminate_tree") as kill:
            self.assertEqual(launch.close_dashboard(timeout=0.2), "closed")
        kill.assert_called_once_with(1234)

    def test_new_dashboard_gets_ekaash_pid(self):
        with mock.patch.object(launch, "dashboard_pid", return_value=None), \
             mock.patch.object(launch, "DASHBOARD_APP", mock.MagicMock(exists=lambda: True)), \
             mock.patch.object(launch.subprocess, "Popen", return_value=mock.MagicMock(pid=7)) as popen:
            self.assertEqual(launch.open_dashboard(parent_pid=4321), "opened")
        self.assertEqual(popen.call_args.kwargs["env"]["EKAASH_PARENT_PID"], "4321")


class BrandingTests(unittest.TestCase):

    def test_icon_exists_with_small_and_large_sizes(self):
        from PIL import Image
        self.assertTrue(branding.ICON_PATH.exists(), "run: python -m ui.make_icon")
        with Image.open(branding.ICON_PATH) as ico:
            sizes = set(ico.info.get("sizes", []))
        self.assertTrue({(16, 16), (32, 32), (256, 256)} <= sizes, sizes)

    def test_app_ids(self):
        self.assertEqual(branding.app_id("dashboard"), "Eshaan.Ekaash.dashboard")
        self.assertIsInstance(branding.set_app_id("tests"), bool)   # must never raise

    def test_window_icon_helpers_never_raise(self):
        self.assertFalse(branding.set_window_icon(0))
        self.assertFalse(branding.set_window_icon_from_native(object()))


if __name__ == "__main__":
    unittest.main()
