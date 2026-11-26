"""
Ekaash orb: a small always-on-top PyQt5 window that pops up when Ekaash is active.

Matches the approved design in ui/design/orb_design.html (amber, 120 px orb):
    idle      dim, small core inside a faint dotted ring (static)
    listening glowing core that breathes, two counter-rotating rings
    thinking  smaller core, two arcs spinning fast
    speaking  large core with five moving bars, slow dotted ring

Behaviour:
    * Hidden at startup. Fades in as soon as Ekaash is listening, thinking or speaking.
    * Back to idle: shows the dim idle look, then fades out after IDLE_HIDE_AFTER_S.
    * Left-click opens the dashboard; drag to move; right-click for a menu.
    * Animates only while visible and not idle, at ~30 fps, to keep CPU use low.

Reads the state from status.json (written by main.py). Run:
    .\\.venv\\Scripts\\python.exe -m ui.orb
"""

import json
import math
import os
import sys
import time
from pathlib import Path

import psutil

if __package__ in (None, ""):  # allow "python ui/orb.py"
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt5.QtCore import QPointF, QPropertyAnimation, QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import QApplication, QMenu, QWidget

from ui import branding, launch

ROOT = Path(__file__).resolve().parent.parent
STATUS_JSON_PATH = ROOT / "status.json"

STATES = ("idle", "listening", "thinking", "speaking")
ACTIVE_STATES = ("listening", "thinking", "speaking")

ORB = 120                     # design size of the orb box (px)
MARGIN = 30                   # room for the glow around it
WINDOW = ORB + 2 * MARGIN
FRAME_MS = 33                 # ~30 fps
POLL_MS = 150                 # status.json polling interval
IDLE_HIDE_AFTER_S = 10.0
FADE_MS = 220
CLICK_SLOP_PX = 4             # movement below this counts as a click, not a drag

AMBER = (245, 165, 36)        # --a in the design


# ==============================================================================
# Pure logic (unit-tested without a window)
# ==============================================================================

def read_status_state(path=STATUS_JSON_PATH):
    """Returns the state in status.json, or None if missing, unreadable or unknown."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            state = json.load(fh).get("state")
    except (OSError, ValueError, AttributeError):
        return None
    return state if state in STATES else None


def parent_pid_from_env():
    """PID of the Ekaash process that started the orb (EKAASH_PARENT_PID), or None."""
    try:
        pid = int(os.environ.get(launch.PARENT_PID_ENV, ""))
    except ValueError:
        return None
    return pid if pid > 0 else None


def parent_alive(pid) -> bool:
    """True if there is no parent to watch, or the parent process still exists."""
    if pid is None:
        return True
    try:
        return psutil.pid_exists(pid)
    except psutil.Error:
        return True


class OrbVisibility:
    """Hidden at startup; visible while active; hidden again after idling for hide_after seconds."""

    def __init__(self, hide_after: float = IDLE_HIDE_AFTER_S):
        self.hide_after = hide_after
        self.visible = False
        self._idle_since = None

    def update(self, state, now: float) -> bool:
        if state in ACTIVE_STATES:
            self.visible = True
            self._idle_since = None
        elif self.visible:
            if self._idle_since is None:
                self._idle_since = now
            elif now - self._idle_since >= self.hide_after:
                self.visible = False
                self._idle_since = None
        return self.visible


# ==============================================================================
# Painting (pure functions of state and time, so they can be rendered off-screen)
# ==============================================================================

def _rgba(rgb, alpha: float) -> QColor:
    return QColor(rgb[0], rgb[1], rgb[2], max(0, min(255, int(alpha * 255))))


def _hex(code: str, alpha: float = 1.0) -> QColor:
    c = QColor(code)
    c.setAlphaF(alpha)
    return c


def _ease(t: float, period: float, delay: float = 0.0) -> float:
    """0 -> 1 -> 0 over one period, eased like CSS ease-in-out keyframes at 0%, 50%, 100%."""
    phase = ((t - delay) % period) / period
    return 0.5 - 0.5 * math.cos(2 * math.pi * phase)


def _dashed_circle(p, cx, cy, r, width, pattern, color, rotation_deg=0.0, cap=Qt.FlatCap):
    """Draws an SVG-style dashed circle: dashes start at 3 o'clock and run clockwise,
    like <circle stroke-dasharray=...>, rotated clockwise by rotation_deg."""
    circumference = 2 * math.pi * r
    rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
    p.setPen(QPen(color, width, Qt.SolidLine, cap))
    p.setBrush(Qt.NoBrush)
    pos, i = 0.0, 0
    while pos < circumference - 1e-6:
        length = pattern[i % len(pattern)]
        end = min(pos + length, circumference)
        if i % 2 == 0 and end > pos:  # even entries are dashes, odd are gaps
            start_deg = rotation_deg + math.degrees(pos / r)
            span_deg = math.degrees((end - pos) / r)
            # Qt angles run counter-clockwise in 1/16 degree; negate for clockwise.
            p.drawArc(rect, int(round(-start_deg * 16)), int(round(-max(span_deg, 0.3) * 16)))
        pos = end
        i += 1


# CSS box-shadow blurs the shadow with a Gaussian (sigma = blur / 2): at the shadow's
# edge it is at half strength and it has almost vanished one blur-length further out.
# (fraction of blur beyond the edge, fraction of alpha) = 0.5 * erfc(d / (sigma * sqrt 2))
_SHADOW_FALLOFF = [(0.0, 0.50), (0.25, 0.31), (0.5, 0.16), (0.75, 0.067), (1.0, 0.023), (1.25, 0.0)]


def _glow(p, cx, cy, r, blur, spread, alpha):
    """Approximates CSS box-shadow: 0 0 <blur> <spread> rgba(amber, alpha)."""
    edge = r + spread
    outer = edge + 1.25 * blur
    g = QRadialGradient(QPointF(cx, cy), outer)
    g.setColorAt(0.0, _rgba(AMBER, alpha * 0.85))
    if spread > 0:
        g.setColorAt(r / outer, _rgba(AMBER, alpha * 0.85))
    for d, frac in _SHADOW_FALLOFF:
        g.setColorAt(min(1.0, (edge + d * blur) / outer), _rgba(AMBER, alpha * frac))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(QPointF(cx, cy), outer, outer)


def _core(p, cx, cy, r, at_x, at_y, stops):
    """CSS radial-gradient(circle at at_x at_y, stops...) on a circle of radius r.
    The gradient is centred at (at_x, at_y) of the box and reaches the farthest corner."""
    d = 2 * r
    gx, gy = cx - r + at_x * d, cy - r + at_y * d
    reach = math.hypot(max(at_x, 1 - at_x) * d, max(at_y, 1 - at_y) * d)
    g = QRadialGradient(QPointF(gx, gy), reach)
    for pos, color in stops:
        g.setColorAt(pos, color)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(QPointF(cx, cy), r, r)


_BRIGHT_STOPS = [(0.0, _hex("#fff6e0")), (0.25, _hex("#ffd27a")), (0.58, _hex("#f5a524")), (1.0, _hex("#7a3f06"))]


def paint_orb(p: QPainter, state: str, t: float, cx: float, cy: float):
    """Draws the orb for *state* at animation time *t* (seconds), centred on (cx, cy)."""
    p.setRenderHint(QPainter.Antialiasing)

    if state == "listening":
        _dashed_circle(p, cx, cy, 56, 5, [1, 5], _rgba(AMBER, 0.6), rotation_deg=360 * t / 20)
        _dashed_circle(p, cx, cy, 46, 1.5, [60, 20, 20, 20], _rgba(AMBER, 1.0), rotation_deg=-360 * t / 12)
        scale = 1 + 0.09 * _ease(t, 1.8)
        r = 31 * scale
        _glow(p, cx, cy, r, blur=40 * scale, spread=8 * scale, alpha=0.5)
        _core(p, cx, cy, r, 0.42, 0.36, _BRIGHT_STOPS)

    elif state == "thinking":
        _dashed_circle(p, cx, cy, 52, 4, [60, 270], _rgba(AMBER, 1.0),
                       rotation_deg=360 * t / 1.3, cap=Qt.RoundCap)
        _dashed_circle(p, cx, cy, 40, 2, [30, 90], _hex("#ffd27a"),
                       rotation_deg=-360 * t / 3, cap=Qt.RoundCap)
        _glow(p, cx, cy, 24, blur=24, spread=0, alpha=0.35)
        _core(p, cx, cy, 24, 0.40, 0.35,
              [(0.0, _hex("#ffd9a0")), (0.55, _hex("#c9761a")), (1.0, _hex("#5a2d05"))])

    elif state == "speaking":
        _dashed_circle(p, cx, cy, 56, 5, [1, 5], _rgba(AMBER, 0.6), rotation_deg=360 * t / 20)
        _glow(p, cx, cy, 36, blur=44, spread=10, alpha=0.55)
        _core(p, cx, cy, 36, 0.42, 0.36, _BRIGHT_STOPS)
        # Five bars, 4 px wide, 4 px apart, 34 px tall, scaled 0.3 -> 1 -> 0.3 over 0.9 s.
        p.setPen(Qt.NoPen)
        p.setBrush(_hex("#2a1604"))
        for i in range(5):
            h = 34 * (0.3 + 0.7 * _ease(t, 0.9, delay=0.15 * i))
            x = cx - 18 + i * 8
            p.drawRect(QRectF(x, cy - h / 2, 4, h))

    else:  # idle
        _dashed_circle(p, cx, cy, 54, 2, [2, 6], _rgba(AMBER, 0.25))
        _glow(p, cx, cy, 26, blur=16, spread=0, alpha=0.2)
        _core(p, cx, cy, 26, 0.40, 0.35, [(0.0, _hex("#8a5f26")), (1.0, _hex("#2a1a08"))])


# ==============================================================================
# Window
# ==============================================================================

class EkaashOrb(QWidget):
    """Borderless, translucent, always-on-top orb that mirrors Ekaash's state."""

    def __init__(self, status_path=STATUS_JSON_PATH):
        super().__init__()
        self._status_path = status_path
        self.setFixedSize(WINDOW, WINDOW)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Ekaash")
        self.setToolTip("Ekaash · click to open the dashboard")

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - WINDOW - 16, screen.top() + 16)

        self._state = "idle"
        self._t0 = time.monotonic()
        self._parent_pid = parent_pid_from_env()    # started by main.py: exit when it exits
        self._parent_checked_at = 0.0
        self._visibility = OrbVisibility()
        self._press_global = None
        self._drag_offset = None
        self._dragging = False

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(FADE_MS)
        self._fade.finished.connect(self._on_fade_finished)

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self.update)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_status)
        self._poll_timer.start(POLL_MS)
        self._poll_status()

    # --- state ---------------------------------------------------------------

    def _poll_status(self):
        now = time.monotonic()
        if now - self._parent_checked_at >= 2.0:
            self._parent_checked_at = now
            if not parent_alive(self._parent_pid):
                QApplication.quit()   # Ekaash exited (or crashed): don't leave the orb behind
                return
        state = read_status_state(self._status_path)
        if state is not None and state != self._state:
            self._state = state
            self.update()
        want_visible = self._visibility.update(self._state, time.monotonic())
        if want_visible and (not self.isVisible() or self._fade_target() == 0.0):
            self._fade_to(1.0)
        elif not want_visible and self.isVisible() and self._fade_target() != 0.0:
            self._fade_to(0.0)
        self._sync_animation()

    def _sync_animation(self):
        animate = self.isVisible() and self._state in ACTIVE_STATES
        if animate and not self._anim_timer.isActive():
            self._anim_timer.start(FRAME_MS)
        elif not animate and self._anim_timer.isActive():
            self._anim_timer.stop()

    # --- fading --------------------------------------------------------------

    def _fade_target(self):
        return self._fade.endValue() if self._fade.state() == QPropertyAnimation.Running else self.windowOpacity()

    def _fade_to(self, target: float):
        self._fade.stop()
        if target > 0 and not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(target)
        self._fade.start()

    def _on_fade_finished(self):
        if self._fade.endValue() == 0.0:
            self.hide()
        self._sync_animation()

    # --- painting ------------------------------------------------------------

    def paintEvent(self, _event):
        p = QPainter(self)
        paint_orb(p, self._state, time.monotonic() - self._t0, WINDOW / 2, WINDOW / 2)
        p.end()

    # --- mouse: click opens the dashboard, drag moves the orb -----------------

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_global = event.globalPos()
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            self._dragging = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self._press_global is not None and event.buttons() & Qt.LeftButton:
            if (event.globalPos() - self._press_global).manhattanLength() > CLICK_SLOP_PX:
                self._dragging = True
            if self._dragging:
                self.move(event.globalPos() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press_global is not None and not self._dragging:
            launch.open_dashboard()
        self._press_global = None
        self._dragging = False

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #120b05; color: #f3e6cf; border: 1px solid rgba(245,165,36,90); }"
            "QMenu::item { padding: 6px 18px; }"
            "QMenu::item:selected { background: rgba(245,165,36,60); }"
        )
        open_action = menu.addAction("Open dashboard")
        menu.addSeparator()
        pause_action = menu.addAction("Pause listening")
        resume_action = menu.addAction("Resume listening")
        menu.addSeparator()
        quit_action = menu.addAction("Quit Ekaash")
        action = menu.exec_(event.globalPos())
        if action == open_action:
            launch.open_dashboard()   # the orb's EKAASH_PARENT_PID is passed on to the dashboard
        elif action in (pause_action, resume_action, quit_action):
            send_menu_command({pause_action: "pause_listening", resume_action: "resume_listening",
                               quit_action: "quit"}[action])


def send_menu_command(kind: str) -> bool:
    """Orb menu -> Ekaash, through the same validated inbox as the dashboard. Quitting Ekaash
    also closes the orb and the dashboard (they exit when Ekaash's process ends).
    A standalone orb (no Ekaash running) just closes itself on "quit"."""
    if kind == "quit" and parent_pid_from_env() is None and launch.ekaash_pid() is None:
        QApplication.quit()
        return True
    return launch.send_command(kind, "", "orb")


def main():
    # Follow Windows display scaling (e.g. 125%) so the orb has its design size on screen.
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    # Qt 5 rounds 1.25 down to 1 by default; use the exact factor (the orb is vector-drawn).
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    branding.set_app_id("orb")
    app = QApplication(sys.argv)
    app.setApplicationName("Ekaash")
    if branding.ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(branding.ICON_PATH)))
    app.setQuitOnLastWindowClosed(False)  # the orb hides itself; that must not quit the app
    orb = EkaashOrb()  # noqa: F841  (kept alive by this frame while the app runs)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
