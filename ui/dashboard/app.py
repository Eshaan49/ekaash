"""
Ekaash dashboard window (pywebview, Edge WebView2 on Windows).

Matches the approved design in ui/design/dashboard_design.html. The page (web/index.html)
asks Python for a "snapshot" of Ekaash's state about twice a second and redraws, and can send
a typed message or a push-to-talk request to Ekaash.

Security: the page shows untrusted text (web search results, transcripts). The bridge exposed
to it (Api) has exactly three methods: get_snapshot (read-only), send_text and push_to_talk.
The two senders only drop a size-limited command into Ekaash's inbox; Ekaash validates it,
treats dashboard text strictly as a message, and refuses Tier 2 tools for it. The page renders
text with textContent only, and a Content-Security-Policy blocks anything not part of the app.

Window control (from Ekaash or the orb, through ui/launch.py):
    temp/dashboard.focus  -> bring this window to the front
    temp/dashboard.close  -> close this window
    EKAASH_PARENT_PID     -> close this window when that Ekaash process exits

Run (normally started by the orb or main.py through ui/launch.py):
    .\\.venv\\Scripts\\python.exe -m ui.dashboard.app
"""

import os
import sys
import threading
import time
from pathlib import Path

if __package__ in (None, ""):  # allow "python ui/dashboard/app.py"
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ui import launch
from ui import branding

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_HTML = WEB_DIR / "index.html"
MAX_MESSAGE = 1000          # same limit Ekaash enforces for dashboard text

SNAPSHOT_KEYS = ("online", "state", "transcript", "sources", "task", "activity", "system", "strip")


def empty_snapshot() -> dict:
    """The snapshot shape the page understands (also the fallback if building one fails)."""
    return {
        "online": False,          # is Ekaash running?
        "state": "idle",          # idle | listening | thinking | speaking
        "transcript": [],         # [{"role": "user"|"assistant", "text": str, "time": "HH:MM"}]
        "sources": [],            # [{"title": str, "domain": str}]
        "task": None,             # {"title": str, "step": int, "total": int, "label": str}
        "activity": [],           # [{"time": "HH:MM", "text": str, "level": "info"|"warn"}]
        "system": {"cpu": None, "ram": None, "disk": None, "battery": None, "charging": None},
        "strip": {"wake_word": None, "mic": None, "stt": None, "llm": None,
                  "last_reply_s": None, "memory_msgs": None},
    }


class Api:
    """Bridge exposed to the page as window.pywebview.api.
    Everything public here can be called by the page: keep it to these three methods.
    (Names starting with "_" are not exposed.)"""

    def __init__(self, builder=None, sender=None):
        self._builder = builder
        self._send = sender or launch.send_command

    def _get_builder(self):
        if self._builder is None:
            from ui.dashboard.data import SnapshotBuilder
            self._builder = SnapshotBuilder()
        return self._builder

    def _ekaash_online(self) -> bool:
        try:
            return bool(self._get_builder().is_ekaash_running())
        except Exception:
            return False

    def get_snapshot(self) -> dict:
        try:
            snap = self._get_builder().build()
        except Exception:
            return empty_snapshot()
        base = empty_snapshot()
        base.update({k: snap[k] for k in SNAPSHOT_KEYS if k in snap})
        return base

    def send_text(self, text) -> dict:
        """Sends a typed message to Ekaash. Returns {"ok": bool, "error": str}."""
        if not isinstance(text, str):
            return {"ok": False, "error": "Not a message."}
        text = " ".join(text.split())
        if not text:
            return {"ok": False, "error": "Type a message first."}
        if len(text) > MAX_MESSAGE:
            return {"ok": False, "error": f"Too long (max {MAX_MESSAGE} characters)."}
        if not self._ekaash_online():
            return {"ok": False, "error": "Ekaash isn't running."}
        if not self._send("text", text, "dashboard"):
            return {"ok": False, "error": "Couldn't reach Ekaash."}
        return {"ok": True, "error": ""}

    def push_to_talk(self) -> dict:
        """Asks Ekaash to record one voice turn. Returns {"ok": bool, "error": str}."""
        if not self._ekaash_online():
            return {"ok": False, "error": "Ekaash isn't running."}
        if not self._send("push_to_talk", "", "dashboard"):
            return {"ok": False, "error": "Couldn't reach Ekaash."}
        return {"ok": True, "error": ""}


# ------------------------------------------------------------------------------
# Window control
# ------------------------------------------------------------------------------

def _consume(path: Path) -> bool:
    """True (and deletes the file) if a control file is present."""
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return path.exists()


def parent_pid_from_env():
    try:
        pid = int(os.environ.get(launch.PARENT_PID_ENV, ""))
    except ValueError:
        return None
    return pid if pid > 0 else None


class WindowController(threading.Thread):
    """Watches the control files and the Ekaash process; acts on the pywebview window."""

    def __init__(self, window, parent_pid=None, interval: float = 0.3):
        super().__init__(daemon=True, name="DashboardController")
        self._window = window
        self._parent_pid = parent_pid
        self._interval = interval
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def check_once(self) -> str:
        """Returns the action taken: "close", "focus" or ""."""
        import psutil
        if _consume(launch.CLOSE_FILE):
            self._window.destroy()
            return "close"
        if self._parent_pid is not None and not psutil.pid_exists(self._parent_pid):
            self._window.destroy()        # Ekaash exited: the dashboard goes with it
            return "close"
        if _consume(launch.FOCUS_FILE):
            bring_to_front(self._window)
            return "focus"
        return ""

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                if self.check_once() == "close":
                    return
            except Exception:
                pass


def bring_to_front(window) -> None:
    """Restores the window and lifts it above other windows (Windows may otherwise refuse
    to let a background process take the foreground)."""
    try:
        window.restore()
        window.show()
        window.on_top = True
        time.sleep(0.15)
        window.on_top = False
    except Exception:
        pass


def _clear_pid():
    try:
        if launch.PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            launch.PID_FILE.unlink()
    except (OSError, ValueError):
        pass


def _write_pid():
    try:
        launch.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        launch.PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def main():
    import webview  # imported here so tests can import this module without starting a GUI

    branding.set_app_id("dashboard")     # own taskbar button/icon instead of python.exe's
    _write_pid()
    for stale in (launch.CLOSE_FILE, launch.FOCUS_FILE):
        _consume(stale)
    window = webview.create_window(
        "Ekaash",
        url=str(INDEX_HTML),
        js_api=Api(),
        width=1440,
        height=900,
        min_size=(1100, 680),
        background_color="#070504",
        maximized=True,
    )
    controller = WindowController(window, parent_pid=parent_pid_from_env())

    def on_shown():
        branding.set_window_icon_from_native(window)
        bring_to_front(window)
        controller.start()

    window.events.shown += on_shown
    window.events.closed += _clear_pid
    try:
        webview.start()
    finally:
        controller.stop()
        _clear_pid()


if __name__ == "__main__":
    main()
