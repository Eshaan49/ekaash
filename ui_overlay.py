"""
Ekaash UI Overlay — Minimalist desktop status orb.

A lightweight, always-on-top PyQt5 widget that reads status.json
and visualizes Ekaash's current state as an animated glowing orb.

States:
    idle      — soft blue, slow breathing pulse (2s cycle)
    listening — bright green, faster pulse (1s cycle)
    thinking  — silver orb with spinning arcs
    speaking  — golden orb with radiating sound-wave rings

Run alongside main.py in a separate terminal:
    python ui_overlay.py
"""

import sys
import os
import json
import math

from PyQt5.QtWidgets import QApplication, QWidget, QMenu
from PyQt5.QtCore import Qt, QTimer, QRectF
from PyQt5.QtGui import QPainter, QColor, QRadialGradient, QPen, QBrush

STATUS_JSON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status.json")

WINDOW_SIZE = 150
ORB_RADIUS = 30
FRAME_MS = 16          # ~60 FPS
POLL_MS = 200          # status.json polling interval


class EkaashOverlay(QWidget):
    """Borderless, translucent, always-on-top orb that reflects Ekaash's state."""

    def __init__(self):
        super().__init__()

        # ── Window chrome ────────────────────────────────────────────
        self.setFixedSize(WINDOW_SIZE, WINDOW_SIZE)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool                  # hide from taskbar
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Ekaash")

        # Position: top-right corner with comfortable padding
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.width() - WINDOW_SIZE - 20, 20)

        # ── State ────────────────────────────────────────────────────
        self._state = "idle"
        self._elapsed = 0.0           # seconds (animation clock)
        self._drag_pos = None

        # ── Timers ───────────────────────────────────────────────────
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_tick)
        self._anim_timer.start(FRAME_MS)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_status)
        self._poll_timer.start(POLL_MS)

    # ==================================================================
    # Timer callbacks
    # ==================================================================

    def _on_tick(self):
        self._elapsed += FRAME_MS / 1000.0
        self.update()

    def _poll_status(self):
        try:
            with open(STATUS_JSON_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            new_state = data.get("state", "idle")
            if new_state in ("idle", "listening", "thinking", "speaking"):
                self._state = new_state
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass  # keep current state; default is "idle"

    # ==================================================================
    # Painting
    # ==================================================================

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        cx = WINDOW_SIZE / 2.0
        cy = WINDOW_SIZE / 2.0

        {
            "idle":      self._paint_idle,
            "listening": self._paint_listening,
            "thinking":  self._paint_thinking,
            "speaking":  self._paint_speaking,
        }.get(self._state, self._paint_idle)(p, cx, cy)

        p.end()

    # ─── idle: soft blue, slow breathing (2 s cycle) ─────────────────

    def _paint_idle(self, p, cx, cy):
        t = self._elapsed
        breath = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / 2.0)

        base_r, base_g, base_b = 80, 160, 255

        # Outer bloom layers
        p.setPen(Qt.NoPen)
        for i in range(3):
            r = ORB_RADIUS + 20 + i * 10 + breath * 8
            alpha = int((40 - i * 12) * (0.5 + 0.5 * breath))
            grad = QRadialGradient(cx, cy, r)
            grad.setColorAt(0.0, QColor(base_r, base_g, base_b, max(alpha, 0)))
            grad.setColorAt(1.0, QColor(base_r, base_g, base_b, 0))
            p.setBrush(QBrush(grad))
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # Core orb
        r = ORB_RADIUS + breath * 3
        core = QRadialGradient(cx - r * 0.25, cy - r * 0.25, r * 1.1)
        core.setColorAt(0.00, QColor(180, 215, 255, 255))
        core.setColorAt(0.45, QColor(80, 160, 255, 240))
        core.setColorAt(1.00, QColor(30, 90, 200, 210))
        p.setBrush(QBrush(core))
        p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

    # ─── listening: bright green, fast breathing (1 s cycle) ─────────

    def _paint_listening(self, p, cx, cy):
        t = self._elapsed
        breath = 0.5 + 0.5 * math.sin(2.0 * math.pi * t / 1.0)

        base_r, base_g, base_b = 0, 220, 110

        p.setPen(Qt.NoPen)
        for i in range(3):
            r = ORB_RADIUS + 18 + i * 10 + breath * 12
            alpha = int((50 - i * 14) * (0.4 + 0.6 * breath))
            grad = QRadialGradient(cx, cy, r)
            grad.setColorAt(0.0, QColor(base_r, base_g, base_b, max(alpha, 0)))
            grad.setColorAt(1.0, QColor(base_r, base_g, base_b, 0))
            p.setBrush(QBrush(grad))
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        r = ORB_RADIUS + breath * 4
        core = QRadialGradient(cx - r * 0.25, cy - r * 0.25, r * 1.1)
        core.setColorAt(0.00, QColor(160, 255, 210, 255))
        core.setColorAt(0.45, QColor(0, 220, 110, 240))
        core.setColorAt(1.00, QColor(0, 140, 70, 210))
        p.setBrush(QBrush(core))
        p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

    # ─── thinking: silver orb + spinning arcs ────────────────────────

    def _paint_thinking(self, p, cx, cy):
        t = self._elapsed

        # Subtle background glow
        p.setPen(Qt.NoPen)
        glow_r = ORB_RADIUS + 22
        glow = QRadialGradient(cx, cy, glow_r)
        glow.setColorAt(0.0, QColor(140, 160, 210, 30))
        glow.setColorAt(1.0, QColor(140, 160, 210, 0))
        p.setBrush(QBrush(glow))
        p.drawEllipse(QRectF(cx - glow_r, cy - glow_r, glow_r * 2, glow_r * 2))

        # Silver/blue core orb
        r = ORB_RADIUS - 2
        core = QRadialGradient(cx - r * 0.2, cy - r * 0.2, r * 1.1)
        core.setColorAt(0.00, QColor(210, 220, 240, 220))
        core.setColorAt(0.50, QColor(160, 175, 210, 200))
        core.setColorAt(1.00, QColor(110, 125, 170, 180))
        p.setBrush(QBrush(core))
        p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # Spinning arc 1 — fast, inner ring
        ring_r = ORB_RADIUS + 10
        rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2)
        angle1 = (t * 200.0) % 360.0
        p.setPen(QPen(QColor(130, 160, 220, 200), 3.5, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(rect, int(angle1 * 16), int(80 * 16))

        # Spinning arc 2 — counter-rotate, inner ring
        angle2 = (-t * 150.0 + 180.0) % 360.0
        p.setPen(QPen(QColor(160, 180, 240, 150), 2.5, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect, int(angle2 * 16), int(60 * 16))

        # Spinning arc 3 — slow, outer ring
        ring_r2 = ORB_RADIUS + 18
        rect2 = QRectF(cx - ring_r2, cy - ring_r2, ring_r2 * 2, ring_r2 * 2)
        angle3 = (t * 100.0 + 90.0) % 360.0
        p.setPen(QPen(QColor(100, 140, 210, 100), 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(rect2, int(angle3 * 16), int(50 * 16))

    # ─── speaking: golden orb + radiating sound-wave rings ───────────

    def _paint_speaking(self, p, cx, cy):
        t = self._elapsed

        # Radiating concentric wave rings (3 rings, staggered)
        p.setBrush(Qt.NoBrush)
        for i in range(3):
            phase = (t * 1.5 + i * 0.333) % 1.0        # 0→1 cycle, offset
            wave_r = ORB_RADIUS + 5.0 + phase * 30.0
            alpha = int(130 * (1.0 - phase))
            width = 2.5 * (1.0 - phase * 0.6)
            p.setPen(QPen(QColor(255, 190, 70, alpha), width, Qt.SolidLine))
            p.drawEllipse(QRectF(cx - wave_r, cy - wave_r, wave_r * 2, wave_r * 2))

        # Warm glow behind the orb
        bounce = 0.5 + 0.5 * math.sin(2.0 * math.pi * t * 2.5)
        r = ORB_RADIUS + bounce * 4

        p.setPen(Qt.NoPen)
        glow_r = r + 12
        glow = QRadialGradient(cx, cy, glow_r)
        glow.setColorAt(0.0, QColor(255, 200, 80, int(60 + bounce * 30)))
        glow.setColorAt(1.0, QColor(255, 160, 40, 0))
        p.setBrush(QBrush(glow))
        p.drawEllipse(QRectF(cx - glow_r, cy - glow_r, glow_r * 2, glow_r * 2))

        # Core orb
        core = QRadialGradient(cx - r * 0.2, cy - r * 0.2, r * 1.1)
        core.setColorAt(0.00, QColor(255, 235, 170, 255))
        core.setColorAt(0.45, QColor(255, 180, 60, 245))
        core.setColorAt(1.00, QColor(200, 120, 20, 220))
        p.setBrush(QBrush(core))
        p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

    # ==================================================================
    # Dragging
    # ==================================================================

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, _event):
        self._drag_pos = None

    # ==================================================================
    # Context menu (right-click)
    # ==================================================================

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #1e1e2e; color: #cdd6f4; border: 1px solid #45475a; }"
            "QMenu::item:selected { background: #45475a; }"
        )
        exit_action = menu.addAction("Exit")
        action = menu.exec_(event.globalPos())
        if action == exit_action:
            QApplication.quit()


def main():
    app = QApplication(sys.argv)
    overlay = EkaashOverlay()
    overlay.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
