"""
Builds the dashboard "snapshot" from what the running Ekaash already writes:

    status.json   current state (idle / listening / thinking / speaking)
    events.jsonl  messages, tool calls, alerts, memory saves (+ sources, session_info,
                  wake_word, turn_timing once main.py emits them in stage 5)
    memory.db     message count (opened read-only)
    psutil        CPU / RAM / disk / battery, read here directly
    sounddevice   whether an input device (microphone) exists

Everything is read-only. Nothing here can change Ekaash's state.
The page asks for a snapshot about twice a second, so slow sources are cached.
"""

import json
import os
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import psutil

ROOT = Path(__file__).resolve().parents[2]
STATUS_PATH = ROOT / "status.json"
EVENTS_PATH = ROOT / "events.jsonl"
MEMORY_DB_PATH = ROOT / "memory.db"
MAIN_SCRIPT = ROOT / "main.py"

STATES = ("idle", "listening", "thinking", "speaking")
MAX_EVENTS = 600            # events kept in memory
FIRST_READ_BYTES = 256 * 1024   # on start, read only the tail of events.jsonl
MAX_TRANSCRIPT = 14
MAX_ACTIVITY = 10
MAX_SOURCES = 5
CPU_MIN_SAMPLE_S = 0.5

# Friendly names for the active-task panel (present tense) and activity log (past tense).
TOOL_LABELS = {
    "open_app":        ("Opening an app",          "Opened {app_name}"),
    "take_screenshot": ("Taking a screenshot",     "Took a screenshot"),
    "list_files":      ("Listing files",           "Listed files"),
    "search_files":    ("Searching files",         "Searched files"),
    "read_file":       ("Reading a file",          "Read a file"),
    "get_system_info": ("Checking the system",     "Checked the system"),
    "recall_memory":   ("Searching memory",        "Searched memory"),
    "search_web":      ("Searching the web",       "Searched the web"),
    "close_app":       ("Closing an app",          "Closed {app_name}"),
    "move_file":       ("Moving a file",           "Moved a file"),
    "delete_file":     ("Deleting a file",         "Deleted a file"),
}
ALERT_LABELS = {
    "battery_low": "Battery low at {v:.0f}%",
    "cpu_high":    "CPU high at {v:.0f}%",
    "ram_high":    "RAM alert at {v:.0f}%",
    "disk_low":    "Disk space low ({v:.0f}% free)",
}


def _hhmm(timestamp: str) -> str:
    try:
        return datetime.fromisoformat(timestamp).strftime("%H:%M")
    except (TypeError, ValueError):
        return "--:--"


def _domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _short(text, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class EventTail:
    """Incrementally reads new lines from events.jsonl, coping with rotation and partial lines."""

    def __init__(self, path: Path, max_events: int = MAX_EVENTS):
        self.path = Path(path)
        self.events = deque(maxlen=max_events)
        self._offset = None   # None = not opened yet
        self._partial = b""

    def poll(self) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if self._offset is None:
            self._offset = max(0, size - FIRST_READ_BYTES)
            skip_first_line = self._offset > 0   # we probably landed mid-line
        else:
            skip_first_line = False
        if size < self._offset:                  # file was rotated (renamed to .bak) and restarted
            self._offset, self._partial = 0, b""
            self.events.clear()
        if size == self._offset:
            return
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self._offset)
                data = fh.read(size - self._offset)
        except OSError:
            return
        self._offset += len(data)
        data = self._partial + data
        lines = data.split(b"\n")
        self._partial = lines.pop()              # incomplete last line (no newline yet)
        if skip_first_line and lines:
            lines = lines[1:]
        for raw in lines:
            try:
                event = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if isinstance(event, dict) and isinstance(event.get("payload", {}), dict):
                self.events.append(event)


class SnapshotBuilder:
    """Turns Ekaash's files into the snapshot dict the dashboard page renders."""

    def __init__(self, status_path=STATUS_PATH, events_path=EVENTS_PATH,
                 memory_db_path=MEMORY_DB_PATH, main_script=MAIN_SCRIPT, clock=time.monotonic):
        self.status_path = Path(status_path)
        self.memory_db_path = Path(memory_db_path)
        self.main_script = Path(main_script).resolve()
        self.tail = EventTail(events_path)
        self._clock = clock
        self._cache = {}
        self._lock = threading.Lock()
        # CPU % is the busy share of CPU time between two samples. We keep our own previous
        # sample: psutil.cpu_percent(None) remembers it per *thread* (psutil 7), and pywebview
        # calls get_snapshot() from a new thread each time, which made it always read 0.
        self._cpu_prev = self._cpu_sample()
        self._cpu_prev_at = self._clock()

    # --- caching helper ------------------------------------------------------

    def _cached(self, key, max_age, fn):
        now = self._clock()
        hit = self._cache.get(key)
        if hit is not None and now - hit[0] < max_age:
            return hit[1]
        value = fn()
        self._cache[key] = (now, value)
        return value

    # --- sources -------------------------------------------------------------

    def read_state(self):
        try:
            with open(self.status_path, "r", encoding="utf-8") as fh:
                state = json.load(fh).get("state")
        except (OSError, ValueError, AttributeError):
            return "idle"
        return state if state in STATES else "idle"

    def is_ekaash_running(self) -> bool:
        """True if a Python process is running this project's main.py."""
        def scan():
            for proc in psutil.process_iter(["cmdline"]):
                try:
                    for arg in proc.info.get("cmdline") or []:
                        if not arg.lower().endswith("main.py"):
                            continue
                        path = Path(arg)
                        if not path.is_absolute():
                            path = Path(proc.cwd()) / path
                        if path.resolve() == self.main_script:
                            return True
                except (psutil.Error, OSError, ValueError):
                    continue
            return False
        return self._cached("online", 3.0, scan)

    def system(self) -> dict:
        def read():
            out = {"cpu": None, "ram": None, "disk": None, "battery": None, "charging": None}
            try:
                out["cpu"] = self._cpu_percent()
                out["ram"] = round(psutil.virtual_memory().percent)
                out["disk"] = round(psutil.disk_usage(os.path.splitdrive(str(ROOT))[0] + "\\" if os.name == "nt" else "/").percent)
                battery = psutil.sensors_battery()
                if battery is not None:
                    out["battery"] = round(battery.percent)
                    out["charging"] = bool(battery.power_plugged)
            except (psutil.Error, OSError):
                pass
            return out
        return self._cached("system", 2.0, read)

    @staticmethod
    def _cpu_sample():
        """(busy, total) CPU seconds across all cores, or None if unavailable."""
        try:
            times = psutil.cpu_times()
        except (psutil.Error, OSError):
            return None
        total = sum(times)
        idle = times.idle + getattr(times, "iowait", 0.0)
        return total - idle, total

    def _cpu_percent(self):
        """Whole-machine CPU % since the previous sample; None until a real interval exists."""
        now, sample = self._clock(), self._cpu_sample()
        prev, prev_at = self._cpu_prev, self._cpu_prev_at
        if sample is None or prev is None or now - prev_at < CPU_MIN_SAMPLE_S:
            if prev is None:
                self._cpu_prev, self._cpu_prev_at = sample, now
            return None
        self._cpu_prev, self._cpu_prev_at = sample, now
        busy, total = sample[0] - prev[0], sample[1] - prev[1]
        if total <= 0:
            return None
        return max(0, min(100, round(100.0 * busy / total)))

    def memory_msgs(self):
        def count():
            if not self.memory_db_path.exists():
                return None
            try:
                uri = self.memory_db_path.resolve().as_uri() + "?mode=ro"
                conn = sqlite3.connect(uri, uri=True, timeout=0.5)
                try:
                    return conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
                finally:
                    conn.close()
            except sqlite3.Error:
                return None
        return self._cached("memory", 10.0, count)

    def mic_ok(self):
        def check():
            try:
                import sounddevice as sd
                sd.query_devices(kind="input")
                return True
            except ImportError:
                return None
            except Exception:  # PortAudioError / ValueError: no input device
                return False
        return self._cached("mic", 30.0, check)

    # --- derived panels ------------------------------------------------------

    def _session_events(self):
        """Events since the latest session_info (Ekaash start), or all if there is none."""
        events = list(self.tail.events)
        for i in range(len(events) - 1, -1, -1):
            if events[i].get("type") == "session_info":
                return events[i:]
        return events

    @staticmethod
    def transcript(events):
        items = []
        for e in events:
            kind, payload = e.get("type"), e.get("payload", {})
            if kind in ("user_message", "assistant_message") and payload.get("content"):
                items.append({
                    "role": "user" if kind == "user_message" else "assistant",
                    "text": _short(payload["content"], 600),
                    "time": _hhmm(e.get("timestamp")),
                })
        return items[-MAX_TRANSCRIPT:]

    @staticmethod
    def _since_last_user_message(events):
        for i in range(len(events) - 1, -1, -1):
            if events[i].get("type") == "user_message":
                return events[i:]
        return []

    @classmethod
    def sources(cls, events):
        """Sources of the latest answer only: a 'sources' event after the latest question."""
        latest = None
        for e in cls._since_last_user_message(events):
            if e.get("type") == "sources":
                latest = e
        if latest is None:
            return []
        out = []
        for item in latest.get("payload", {}).get("items", [])[:MAX_SOURCES]:
            if not isinstance(item, dict):
                continue
            title, url = _short(item.get("title"), 90), str(item.get("url") or "")
            if title or url:
                out.append({"title": title or _domain(url), "domain": _domain(url)})
        return out

    @classmethod
    def task(cls, events, state, online):
        """Active task while Ekaash works on a question: understand -> (run tool) -> reply."""
        if not online or state not in ("thinking", "speaking"):
            return None
        turn = cls._since_last_user_message(events)
        if not turn:
            return None
        started = [e for e in turn if e.get("type") == "tool_started"]
        finished_ids = {e.get("payload", {}).get("tool_call_id") for e in turn
                        if e.get("type") in ("tool_completed", "tool_failed")}
        if not started:
            if state == "speaking":
                return {"title": "Answering", "step": 2, "total": 2, "label": "Replying"}
            return {"title": "Thinking", "step": 1, "total": 2, "label": "Understanding"}
        tool = started[-1].get("payload", {}).get("tool_name", "")
        title = TOOL_LABELS.get(tool, (f"Running {tool}", ""))[0]
        running = any(e.get("payload", {}).get("tool_call_id") not in finished_ids for e in started)
        if state == "speaking":
            return {"title": title, "step": 3, "total": 3, "label": "Replying"}
        if running:
            return {"title": title, "step": 2, "total": 3, "label": "Working"}
        return {"title": title, "step": 3, "total": 3, "label": "Summarising"}

    @staticmethod
    def activity(events):
        items = []
        for e in events:
            kind, p = e.get("type"), e.get("payload", {})
            text, level = None, "info"
            if kind == "tool_completed":
                name = p.get("tool_name", "")
                template = TOOL_LABELS.get(name, ("", f"Ran {name}"))[1]
                args = p.get("args") if isinstance(p.get("args"), dict) else {}
                try:
                    text = template.format(**{k: _short(v, 30) for k, v in args.items()})
                except (KeyError, IndexError, ValueError):
                    text = template.split(" {")[0]
            elif kind == "tool_failed":
                name = TOOL_LABELS.get(p.get("tool_name", ""), (p.get("tool_name", "a tool"),))[0].lower()
                reason = p.get("reason")
                if reason == "user_denied":
                    text = f"Cancelled: {name}"
                elif reason == "needs_terminal":
                    text = f"Needs the terminal: {name}"
                else:
                    text = f"Failed: {name}"
                level = "warn"
            elif kind == "system_alert":
                value = p.get("metric_value")
                label = ALERT_LABELS.get(p.get("alert_type"))
                text = label.format(v=value) if label and isinstance(value, (int, float)) else _short(p.get("message"), 60)
                level = "warn"
            elif kind == "memory_saved":
                text = "Remembered a fact"
            if text:
                items.append({"time": _hhmm(e.get("timestamp")), "text": text, "level": level})
        return list(reversed(items[-MAX_ACTIVITY:]))   # newest first, like the design

    @staticmethod
    def strip_info(events):
        info = {"wake_word": None, "stt": None, "llm": None, "last_reply_s": None}
        for e in events:
            kind, p = e.get("type"), e.get("payload", {})
            if kind == "session_info":
                info["stt"] = p.get("stt") or info["stt"]
                info["llm"] = p.get("llm") or info["llm"]
            elif kind == "wake_word":
                info["wake_word"] = bool(p.get("armed"))
            elif kind == "turn_timing" and isinstance(p.get("total_s"), (int, float)):
                info["last_reply_s"] = round(float(p["total_s"]), 1)
        return info

    # --- the snapshot ----------------------------------------------------------

    def build(self) -> dict:
        with self._lock:
            self.tail.poll()
            online = self.is_ekaash_running()
            state = self.read_state() if online else "idle"
            events = self._session_events()
            strip = self.strip_info(events)
            if not online:
                strip["wake_word"] = None
            strip["mic"] = self.mic_ok()
            strip["memory_msgs"] = self.memory_msgs()
            return {
                "online": online,
                "state": state,
                "transcript": self.transcript(events),
                "sources": self.sources(events),
                "task": self.task(events, state, online),
                "activity": self.activity(events),
                "system": self.system(),
                "strip": strip,
            }
