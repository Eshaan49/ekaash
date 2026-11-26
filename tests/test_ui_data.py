"""Tests for Milestone 5 stage 4: the dashboard snapshot builder (ui/dashboard/data.py).

Uses temporary status.json / events.jsonl / memory.db files only: the real ones are never read.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui.dashboard import data  # noqa: E402


def ev(kind, ts="2026-11-25T18:41:05.000001", **payload):
    return {"id": "x", "type": kind, "timestamp": ts, "payload": payload}


def write_events(path, events, newline_at_end=True):
    text = "\n".join(json.dumps(e) for e in events)
    path.write_text(text + ("\n" if newline_at_end else ""), encoding="utf-8")


class EventTailTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "events.jsonl"

    def test_reads_new_lines_incrementally_and_skips_bad_ones(self):
        write_events(self.path, [ev("user_message", content="a")])
        tail = data.EventTail(self.path)
        tail.poll()
        self.assertEqual([e["payload"]["content"] for e in tail.events], ["a"])
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write("{not json\n")
            fh.write(json.dumps(ev("user_message", content="b")) + "\n")
        tail.poll()
        self.assertEqual([e["payload"]["content"] for e in tail.events], ["a", "b"])

    def test_partial_line_waits_for_its_newline(self):
        self.path.write_text("", encoding="utf-8")
        tail = data.EventTail(self.path)
        tail.poll()
        line = json.dumps(ev("user_message", content="half"))
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line[:20])
        tail.poll()
        self.assertEqual(len(tail.events), 0)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line[20:] + "\n")
        tail.poll()
        self.assertEqual(tail.events[0]["payload"]["content"], "half")

    def test_rotation_restarts_from_the_new_file(self):
        write_events(self.path, [ev("user_message", content=f"old {i}") for i in range(5)])
        tail = data.EventTail(self.path)
        tail.poll()
        write_events(self.path, [ev("user_message", content="new")])   # smaller file = rotated
        tail.poll()
        self.assertEqual([e["payload"]["content"] for e in tail.events], ["new"])

    def test_first_read_only_takes_the_tail_of_a_big_file(self):
        events = [ev("user_message", content="x" * 200) for _ in range(3000)]   # ~700 KB
        write_events(self.path, events)
        tail = data.EventTail(self.path, max_events=10_000)
        tail.poll()
        self.assertLess(len(tail.events), 3000)
        self.assertGreater(len(tail.events), 500)
        for e in tail.events:                                   # no half-parsed first line
            self.assertEqual(e["type"], "user_message")

    def test_missing_file_is_fine(self):
        tail = data.EventTail(self.path)
        tail.poll()
        self.assertEqual(len(tail.events), 0)


class PanelTests(unittest.TestCase):
    B = data.SnapshotBuilder

    def test_transcript_keeps_order_roles_and_time(self):
        events = [ev("user_message", ts="2026-11-25T09:05:00", content="What's new?"),
                  ev("agent_state", state="thinking"),
                  ev("assistant_message", ts="2026-11-25T09:05:03", content="Nvidia   shipped\nchips.")]
        self.assertEqual(self.B.transcript(events), [
            {"role": "user", "text": "What's new?", "time": "09:05"},
            {"role": "assistant", "text": "Nvidia shipped chips.", "time": "09:05"},
        ])

    def test_transcript_is_capped(self):
        events = [ev("user_message", content=f"q{i}") for i in range(40)]
        out = self.B.transcript(events)
        self.assertEqual(len(out), data.MAX_TRANSCRIPT)
        self.assertEqual(out[-1]["text"], "q39")

    def test_sources_belong_to_the_latest_question_only(self):
        items = [{"title": "Nvidia news", "url": "https://www.nvidianews.nvidia.com/a"},
                 {"title": "Market", "url": "https://wsj.com/x"}]
        with_sources = [ev("user_message", content="nvidia?"), ev("sources", items=items),
                        ev("assistant_message", content="...")]
        self.assertEqual(self.B.sources(with_sources), [
            {"title": "Nvidia news", "domain": "nvidianews.nvidia.com"},
            {"title": "Market", "domain": "wsj.com"},
        ])
        follow_up = with_sources + [ev("user_message", content="thanks"), ev("assistant_message", content="ok")]
        self.assertEqual(self.B.sources(follow_up), [])

    def test_sources_ignore_malformed_items(self):
        events = [ev("user_message", content="q"), ev("sources", items=["junk", {"title": "", "url": ""},
                                                                          {"title": "Ok", "url": "notaurl"}])]
        self.assertEqual(self.B.sources(events), [{"title": "Ok", "domain": ""}])

    def test_task_steps(self):
        q = [ev("user_message", content="q")]
        self.assertIsNone(self.B.task(q, "thinking", online=False))
        self.assertIsNone(self.B.task(q, "idle", online=True))
        self.assertEqual(self.B.task(q, "thinking", True)["label"], "Understanding")
        self.assertEqual(self.B.task(q, "speaking", True), {"title": "Answering", "step": 2, "total": 2, "label": "Replying"})
        running = q + [ev("tool_started", tool_name="search_web", tool_call_id="c1")]
        self.assertEqual(self.B.task(running, "thinking", True),
                         {"title": "Searching the web", "step": 2, "total": 3, "label": "Working"})
        done = running + [ev("tool_completed", tool_name="search_web", tool_call_id="c1")]
        self.assertEqual(self.B.task(done, "thinking", True)["label"], "Summarising")
        self.assertEqual(self.B.task(done, "speaking", True)["label"], "Replying")

    def test_activity_labels_levels_and_newest_first(self):
        events = [
            ev("tool_completed", ts="2026-11-25T18:20:00", tool_name="open_app", args={"app_name": "chrome"}),
            ev("system_alert", ts="2026-11-25T18:30:00", alert_type="ram_high", metric_value=88.2, message="..."),
            ev("tool_failed", ts="2026-11-25T18:35:00", tool_name="delete_file", reason="user_denied"),
            ev("memory_saved", ts="2026-11-25T18:40:00", fact="likes tea"),
            ev("tool_completed", ts="2026-11-25T18:41:00", tool_name="search_web", args={"query": "x"}),
            ev("agent_state", ts="2026-11-25T18:42:00", state="idle"),
        ]
        self.assertEqual(self.B.activity(events), [
            {"time": "18:41", "text": "Searched the web", "level": "info"},
            {"time": "18:40", "text": "Remembered a fact", "level": "info"},
            {"time": "18:35", "text": "Cancelled: deleting a file", "level": "warn"},
            {"time": "18:30", "text": "RAM alert at 88%", "level": "warn"},
            {"time": "18:20", "text": "Opened chrome", "level": "info"},
        ])

    def test_activity_never_shows_secret_looking_args_beyond_template(self):
        events = [ev("tool_completed", tool_name="search_web", args={"query": "my password is hunter2"})]
        self.assertEqual(self.B.activity(events)[0]["text"], "Searched the web")

    def test_strip_info(self):
        events = [ev("session_info", stt="whisper small", llm="groq gpt-oss-120b"),
                  ev("wake_word", armed=True), ev("turn_timing", total_s=2.234), ev("wake_word", armed=False)]
        self.assertEqual(self.B.strip_info(events), {"wake_word": False, "stt": "whisper small",
                                                     "llm": "groq gpt-oss-120b", "last_reply_s": 2.2})

    def test_every_tool_in_main_has_labels(self):
        import main
        names = {t["function"]["name"] for t in main.TOOLS}
        self.assertEqual(sorted(names - set(data.TOOL_LABELS)), [])


class BuildTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.status, self.events, self.db = d / "status.json", d / "events.jsonl", d / "memory.db"
        self.builder = data.SnapshotBuilder(self.status, self.events, self.db, main_script=d / "main.py")
        for p in [mock.patch.object(self.builder, "mic_ok", return_value=True),
                  mock.patch.object(self.builder, "system", return_value={"cpu": 10, "ram": 88, "disk": 61,
                                                                           "battery": 76, "charging": True})]:
            p.start()
            self.addCleanup(p.stop)

    def test_online_snapshot(self):
        self.status.write_text(json.dumps({"state": "thinking"}), encoding="utf-8")
        write_events(self.events, [
            ev("user_message", content="from an earlier run"),
            ev("session_info", stt="whisper small", llm="gpt-oss-120b"),
            ev("wake_word", armed=True),
            ev("user_message", content="latest news?"),
            ev("tool_started", tool_name="search_web", tool_call_id="c1"),
        ])
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY, timestamp TEXT, role TEXT, content TEXT)")
        conn.executemany("INSERT INTO conversations (timestamp, role, content) VALUES ('t', 'user', ?)", [("a",), ("b",)])
        conn.commit()
        conn.close()
        with mock.patch.object(self.builder, "is_ekaash_running", return_value=True):
            snap = self.builder.build()
        json.dumps(snap)
        self.assertTrue(snap["online"])
        self.assertEqual(snap["state"], "thinking")
        self.assertEqual([m["text"] for m in snap["transcript"]], ["latest news?"])   # this session only
        self.assertEqual(snap["task"]["title"], "Searching the web")
        self.assertEqual(snap["strip"], {"wake_word": True, "stt": "whisper small", "llm": "gpt-oss-120b",
                                         "last_reply_s": None, "mic": True, "memory_msgs": 2})
        self.assertEqual(snap["system"]["ram"], 88)

    def test_offline_shows_idle_and_no_task_or_wake_word(self):
        self.status.write_text(json.dumps({"state": "speaking"}), encoding="utf-8")   # stale file
        write_events(self.events, [ev("wake_word", armed=True), ev("user_message", content="q"),
                                   ev("tool_started", tool_name="search_web", tool_call_id="c1")])
        with mock.patch.object(self.builder, "is_ekaash_running", return_value=False):
            snap = self.builder.build()
        self.assertFalse(snap["online"])
        self.assertEqual(snap["state"], "idle")
        self.assertIsNone(snap["task"])
        self.assertIsNone(snap["strip"]["wake_word"])
        self.assertEqual(len(snap["transcript"]), 1)     # history is still shown

    def test_missing_files_give_a_valid_snapshot_and_db_is_not_created(self):
        with mock.patch.object(self.builder, "is_ekaash_running", return_value=False):
            snap = self.builder.build()
        self.assertEqual(snap["transcript"], [])
        self.assertIsNone(snap["strip"]["memory_msgs"])
        self.assertFalse(self.db.exists(), "a read-only reader must never create memory.db")

    def test_memory_db_is_opened_read_only(self):
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY, role TEXT)")
        conn.commit()
        conn.close()
        before = self.db.stat().st_mtime_ns
        self.assertEqual(self.builder.memory_msgs(), 0)
        self.assertEqual(self.db.stat().st_mtime_ns, before)


class CpuReadingTests(unittest.TestCase):

    @staticmethod
    def _times(busy, idle):
        from collections import namedtuple
        T = namedtuple("T", "user system idle")
        return T(busy * 0.7, busy * 0.3, idle)

    def test_cpu_is_unknown_until_a_real_interval_then_correct(self):
        now = [100.0]
        with mock.patch.object(data.psutil, "cpu_times", return_value=self._times(10.0, 90.0)):
            builder = data.SnapshotBuilder(clock=lambda: now[0])
            self.assertIsNone(builder.system()["cpu"])          # too soon after the first sample
        builder._cache.clear()
        now[0] += 2.0
        # +3 s busy, +7 s idle since the first sample -> 30 %
        with mock.patch.object(data.psutil, "cpu_times", return_value=self._times(13.0, 97.0)):
            self.assertEqual(builder.system()["cpu"], 30)

    def test_cpu_reading_works_from_a_new_thread_each_call(self):
        # pywebview calls get_snapshot() from a fresh thread every time (psutil.cpu_percent(None)
        # keeps per-thread state and read 0 there). Our own sample must not depend on the thread.
        import threading
        now = [100.0]
        samples = iter([self._times(10.0, 90.0), self._times(15.0, 95.0), self._times(21.0, 99.0)])
        with mock.patch.object(data.psutil, "cpu_times", side_effect=lambda: next(samples)):
            builder = data.SnapshotBuilder(clock=lambda: now[0])
            results = []
            for _ in range(2):
                now[0] += 2.0
                builder._cache.clear()
                t = threading.Thread(target=lambda: results.append(builder.system()["cpu"]))
                t.start()
                t.join()
        self.assertEqual(results, [50, 60])   # 5/10 busy, then 6/10 busy


class OnlineDetectionTests(unittest.TestCase):

    def test_matches_only_this_projects_main_py(self):
        root = Path(tempfile.gettempdir()) / "ekaash_fake_root"
        builder = data.SnapshotBuilder(main_script=root / "main.py")

        def proc(cmdline, cwd):
            p = mock.MagicMock()
            p.info = {"cmdline": cmdline}
            p.cwd.return_value = str(cwd)
            return p

        others = [proc(["python.exe", "main.py"], Path(tempfile.gettempdir()) / "other_project"),
                  proc(["notepad.exe"], root)]
        with mock.patch.object(data.psutil, "process_iter", return_value=others):
            self.assertFalse(builder.is_ekaash_running())
        builder._cache.clear()
        mine = others + [proc([r"C:\venv\python.exe", "main.py"], root)]
        with mock.patch.object(data.psutil, "process_iter", return_value=mine):
            self.assertTrue(builder.is_ekaash_running())


if __name__ == "__main__":
    unittest.main()
