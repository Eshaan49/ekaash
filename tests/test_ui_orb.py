"""Tests for Milestone 5 stage 2: the orb (ui/orb.py) and the dashboard launcher (ui/launch.py).

Rendering runs off-screen (QT_QPA_PLATFORM=offscreen): no window appears.
Run with the project venv:
    .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtGui import QColor, QImage, QPainter  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

from ui import launch, orb  # noqa: E402

_APP = QApplication.instance() or QApplication([])


def render(state, t=0.45):
    img = QImage(orb.WINDOW, orb.WINDOW, QImage.Format_ARGB32)
    img.fill(0)  # fully transparent
    p = QPainter(img)
    orb.paint_orb(p, state, t, orb.WINDOW / 2, orb.WINDOW / 2)
    p.end()
    return img


def pixel(img, dx, dy):
    c = QColor(img.pixel(int(orb.WINDOW / 2 + dx), int(orb.WINDOW / 2 + dy)))
    c.setAlpha(QColor.fromRgba(img.pixel(int(orb.WINDOW / 2 + dx), int(orb.WINDOW / 2 + dy))).alpha())
    return c


class OrbVisibilityTests(unittest.TestCase):

    def test_hidden_at_startup_even_when_idle(self):
        v = orb.OrbVisibility(hide_after=10)
        self.assertFalse(v.update("idle", 0))
        self.assertFalse(v.update(None, 1))

    def test_shows_when_active_then_hides_after_idle_timeout(self):
        v = orb.OrbVisibility(hide_after=10)
        self.assertTrue(v.update("listening", 0))
        self.assertTrue(v.update("thinking", 1))
        self.assertTrue(v.update("idle", 2))       # dim idle look, still visible
        self.assertTrue(v.update("idle", 11.9))    # 9.9 s idle
        self.assertFalse(v.update("idle", 12.0))   # 10 s idle -> hidden

    def test_activity_resets_the_idle_timer(self):
        v = orb.OrbVisibility(hide_after=10)
        v.update("speaking", 0)
        v.update("idle", 1)
        v.update("listening", 9)                  # active again before timeout
        self.assertTrue(v.update("idle", 12))     # new idle period starts at 12
        self.assertTrue(v.update("idle", 21.9))
        self.assertFalse(v.update("idle", 22))


class ReadStatusTests(unittest.TestCase):

    def test_reads_valid_and_rejects_bad_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "status.json"
            self.assertIsNone(orb.read_status_state(path))              # missing
            path.write_text("{not json", encoding="utf-8")
            self.assertIsNone(orb.read_status_state(path))              # broken
            path.write_text(json.dumps({"state": "dancing"}), encoding="utf-8")
            self.assertIsNone(orb.read_status_state(path))              # unknown state
            path.write_text(json.dumps(["speaking"]), encoding="utf-8")
            self.assertIsNone(orb.read_status_state(path))              # not an object
            for state in orb.STATES:
                path.write_text(json.dumps({"state": state, "timestamp": "x"}), encoding="utf-8")
                self.assertEqual(orb.read_status_state(path), state)


class PaintTests(unittest.TestCase):

    def test_corners_are_transparent_in_every_state(self):
        for state in orb.STATES:
            img = render(state)
            for x, y in [(0, 0), (orb.WINDOW - 1, 0), (0, orb.WINDOW - 1), (orb.WINDOW - 1, orb.WINDOW - 1)]:
                self.assertEqual(QColor.fromRgba(img.pixel(x, y)).alpha(), 0, f"{state} corner not transparent")

    def test_listening_core_is_bright_and_idle_core_is_dim(self):
        listening, idle = pixel(render("listening"), -6, -6), pixel(render("idle"), -6, -6)
        self.assertGreater(listening.red(), 230)
        self.assertGreater(listening.green(), 170)
        self.assertLess(idle.red(), 150)
        self.assertGreater(listening.lightness(), idle.lightness() + 60)

    def test_core_size_matches_design_per_state(self):
        # Core diameters in the design: idle 52, listening 62 (pulsing), thinking 48, speaking 72.
        def core_edge(state, t=0.0):
            img = render(state, t)
            for dx in range(0, 60):  # walk right from the centre until the opaque core ends
                if QColor.fromRgba(img.pixel(int(orb.WINDOW / 2 + dx), int(orb.WINDOW / 2 - 12))).alpha() < 250:
                    return dx
            return 60
        self.assertLess(core_edge("thinking"), core_edge("idle"))
        self.assertLess(core_edge("idle"), core_edge("listening"))
        self.assertLess(core_edge("listening"), core_edge("speaking"))

    def test_speaking_has_dark_bars_on_bright_core(self):
        img = render("speaking", t=0.0)
        centre_bar = pixel(img, 1, 0)      # middle bar spans x = -2 .. +2
        gap = pixel(img, 4, 0)             # gap between bars 3 and 4
        self.assertLess(centre_bar.lightness(), 40)
        self.assertGreater(gap.lightness(), 120)

    def test_thinking_arc_rotates_over_time(self):
        a, b = render("thinking", 0.0), render("thinking", 0.3)
        self.assertNotEqual(a, b)
        self.assertEqual(render("idle", 0.0), render("idle", 5.0))  # idle is static


class LaunchTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.app_file = tmp / "app.py"
        for p in [mock.patch.object(launch, "DASHBOARD_APP", self.app_file),
                  mock.patch.object(launch, "PID_FILE", tmp / "temp" / "dashboard.pid"),
                  mock.patch.object(launch, "FOCUS_FILE", tmp / "temp" / "dashboard.focus"),
                  mock.patch.object(launch, "CLOSE_FILE", tmp / "temp" / "dashboard.close")]:
            p.start()
            self.addCleanup(p.stop)

    def test_missing_when_dashboard_not_built(self):
        with mock.patch.object(launch.subprocess, "Popen") as popen:
            self.assertEqual(launch.open_dashboard(), "missing")
            popen.assert_not_called()

    def test_opens_once_then_reports_already_open(self):
        self.app_file.write_text("# stub", encoding="utf-8")
        fake_proc = mock.MagicMock(pid=4242)
        with mock.patch.object(launch.subprocess, "Popen", return_value=fake_proc) as popen:
            self.assertEqual(launch.open_dashboard(), "opened")
            args = popen.call_args.args[0]
            self.assertEqual(args[1:], ["-m", "ui.dashboard.app"])
            self.assertEqual(launch.PID_FILE.read_text(encoding="utf-8"), "4242")

            running = mock.MagicMock()
            running.is_running.return_value = True
            running.cmdline.return_value = ["python.exe", "-m", "ui.dashboard.app"]
            with mock.patch.object(launch.psutil, "Process", return_value=running):
                self.assertEqual(launch.open_dashboard(), "already_open")
            self.assertEqual(popen.call_count, 1)

    def test_stale_pid_of_another_program_is_ignored(self):
        self.app_file.write_text("# stub", encoding="utf-8")
        launch.PID_FILE.parent.mkdir(parents=True)
        launch.PID_FILE.write_text("4242", encoding="utf-8")
        other = mock.MagicMock()
        other.is_running.return_value = True
        other.cmdline.return_value = ["notepad.exe"]   # PID reused by something else
        with mock.patch.object(launch.psutil, "Process", return_value=other), \
             mock.patch.object(launch.subprocess, "Popen", return_value=mock.MagicMock(pid=5)) as popen:
            self.assertEqual(launch.open_dashboard(), "opened")
            popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
