"""Starts and controls the UI processes: the dashboard window (single instance) and the orb,
and carries commands from the UI to Ekaash.

Used by the orb (click), the dashboard (text box, mic) and main.py ("show/hide dashboard",
orb at startup). No Qt or pywebview imports here, so any process can call it cheaply.

Child processes get a copy of the environment *without* secrets: main.py loads .env
into its environment, and the UI processes have no need for API keys.

UI -> Ekaash commands go through a local inbox folder (temp/inbox): each command is one
small JSON file, written atomically, read and deleted by Ekaash's InboxWatcher thread.
No network port is opened. Ekaash validates every command (see command_queue.py).
"""

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_APP = ROOT / "ui" / "dashboard" / "app.py"
DASHBOARD_MODULE = "ui.dashboard.app"
ORB_MODULE = "ui.orb"
PID_FILE = ROOT / "temp" / "dashboard.pid"   # temp/ is git-ignored
EKAASH_PID_FILE = ROOT / "temp" / "ekaash.pid"   # the running Ekaash (main.py), one at a time
MAIN_SCRIPT = ROOT / "main.py"
FOCUS_FILE = ROOT / "temp" / "dashboard.focus"   # "bring the open dashboard to the front"
CLOSE_FILE = ROOT / "temp" / "dashboard.close"   # "close the dashboard"
INBOX_DIR = ROOT / "temp" / "inbox"              # UI -> Ekaash commands
MAX_INBOX_FILE_BYTES = 4096
PARENT_PID_ENV = "EKAASH_PARENT_PID"         # the orb and dashboard exit when this process is gone
NO_ORB_ENV = "EKAASH_NO_ORB"                 # set to 1 to not start the orb
_SECRET_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD")

# Start without a console window on Windows.
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def child_env(extra=None) -> dict:
    """The current environment minus secrets (e.g. GROQ_API_KEY), plus *extra*."""
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith(_SECRET_SUFFIXES)}
    env.update(extra or {})
    return env


def _spawn(module: str, extra_env=None):
    return subprocess.Popen(
        [sys.executable, "-m", module],
        cwd=str(ROOT),
        env=child_env(extra_env),
        creationflags=_CREATE_NO_WINDOW,
    )


def start_orb(parent_pid=None):
    """Starts the orb process (unless EKAASH_NO_ORB=1). Returns the Popen, or None."""
    if os.environ.get(NO_ORB_ENV) == "1":
        return None
    extra = {PARENT_PID_ENV: str(parent_pid)} if parent_pid else None
    return _spawn(ORB_MODULE, extra)


def stop_orb(proc) -> None:
    """Stops the orb process and its children (a venv python.exe starts a child interpreter)."""
    if proc is None:
        return
    _terminate_tree(proc.pid)


def _terminate_tree(pid) -> None:
    """Terminates a process and its children, killing any that don't exit within 3 s."""
    try:
        parent = psutil.Process(pid)
        procs = parent.children(recursive=True) + [parent]
    except psutil.Error:
        return
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(procs, timeout=3)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass


def ekaash_pid():
    """PID of the running Ekaash (main.py of this project), or None."""
    try:
        pid = int(EKAASH_PID_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    try:
        proc = psutil.Process(pid)
        if proc.is_running() and any(arg.lower().endswith("main.py") for arg in proc.cmdline()):
            return pid
    except psutil.Error:
        pass
    return None


def write_ekaash_pid(pid=None) -> None:
    try:
        EKAASH_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        EKAASH_PID_FILE.write_text(str(pid or os.getpid()), encoding="utf-8")
    except OSError:
        pass


def clear_ekaash_pid(pid=None) -> None:
    """Removes the PID file if it still names this process (or *pid*)."""
    try:
        if EKAASH_PID_FILE.read_text(encoding="utf-8").strip() == str(pid or os.getpid()):
            EKAASH_PID_FILE.unlink()
    except (OSError, ValueError):
        pass


def dashboard_pid():
    """Returns the PID of the running dashboard process, or None."""
    try:
        pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    try:
        proc = psutil.Process(pid)
        if proc.is_running() and any(DASHBOARD_MODULE in arg for arg in proc.cmdline()):
            return pid
    except psutil.Error:
        pass
    return None


def _touch(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def open_dashboard(parent_pid=None) -> str:
    """Opens the dashboard, or brings it to the front if it is already open.

    *parent_pid*: the Ekaash process; the dashboard closes itself when it exits.
    (Started from the orb, the orb's own EKAASH_PARENT_PID is passed on through the environment.)
    Returns "opened", "already_open", or "missing" (dashboard not built).
    """
    if not DASHBOARD_APP.exists():
        return "missing"
    if dashboard_pid() is not None:
        _touch(FOCUS_FILE)
        return "already_open"
    for stale in (FOCUS_FILE, CLOSE_FILE):
        try:
            stale.unlink()
        except OSError:
            pass
    extra = {PARENT_PID_ENV: str(parent_pid)} if parent_pid else None
    proc = _spawn(DASHBOARD_MODULE, extra)
    try:
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    except OSError:
        pass
    return "opened"


def close_dashboard(timeout: float = 2.0) -> str:
    """Asks the open dashboard to close; terminates it if it doesn't within *timeout*.
    Returns "closed" or "not_open"."""
    pid = dashboard_pid()
    if pid is None:
        return "not_open"
    _touch(CLOSE_FILE)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if dashboard_pid() is None:
            return "closed"
        time.sleep(0.1)
    _terminate_tree(pid)
    return "closed"


# ------------------------------------------------------------------------------
# UI -> Ekaash commands (the inbox)
# ------------------------------------------------------------------------------

def send_command(kind: str, text: str = "", source: str = "dashboard") -> bool:
    """Drops one command into Ekaash's inbox. Written to a temp name and renamed, so Ekaash
    never reads a half-written file. Ekaash validates it; this only limits the size."""
    payload = json.dumps({"kind": str(kind), "text": str(text), "source": str(source)}, ensure_ascii=False)
    if len(payload.encode("utf-8")) > MAX_INBOX_FILE_BYTES:
        return False
    try:
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{time.time_ns()}-{uuid.uuid4().hex[:8]}"
        tmp = INBOX_DIR / f"{name}.tmp"
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, INBOX_DIR / f"{name}.json")
        return True
    except OSError:
        return False


def read_inbox(max_items: int = 20) -> list:
    """Reads and deletes up to *max_items* inbox commands, oldest first, as raw dicts.
    Oversized, unreadable or non-object files are deleted and skipped."""
    try:
        files = sorted(INBOX_DIR.glob("*.json"))[:max_items]
    except OSError:
        return []
    items = []
    for path in files:
        try:
            if path.stat().st_size <= MAX_INBOX_FILE_BYTES:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    items.append(data)
        except (OSError, ValueError):
            pass
        finally:
            try:
                path.unlink()
            except OSError:
                pass
    return items


def clear_inbox() -> None:
    """Drops commands left over from an earlier run (Ekaash calls this at startup)."""
    try:
        for path in INBOX_DIR.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass
    except OSError:
        pass


if __name__ == "__main__":
    print(open_dashboard())
    sys.exit(0)
