"""
Ekaash activation launcher: what the Ekaash shortcut (and its Ctrl+Alt+E shortcut key) runs.

Kept tiny on purpose (no AI libraries), so a key press responds at once:
  * Ekaash already running -> tell her "I need you" (a summon through the inbox), then exit.
  * Ekaash not running     -> show the orb immediately in its spinning "thinking" look, start
                              Ekaash in the background (no terminal window) with --summon so she
                              listens as soon as she is ready, then exit.

While Ekaash is closed, nothing of hers runs: Windows itself watches the shortcut key.

Run by the shortcut as:  .venv\\Scripts\\pythonw.exe ekaash_launcher.py
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from ui import launch  # noqa: E402  (light: no Qt / pywebview / AI imports)

STATUS_JSON = ROOT / "status.json"
LOG_DIR = ROOT / "temp"


def _python_no_window() -> str:
    """The venv's pythonw.exe (no console window) next to the current interpreter, if present."""
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def _show_starting_state() -> None:
    """status.json -> "thinking", so the orb appears at once with its spinning rings."""
    try:
        tmp = STATUS_JSON.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"state": "thinking", "starting": True}), encoding="utf-8")
        os.replace(tmp, STATUS_JSON)
    except OSError:
        pass


def start_ekaash(popen=subprocess.Popen) -> int:
    """Starts Ekaash in the background plus the orb; returns Ekaash's process id."""
    _show_starting_state()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    proc = popen(
        [_python_no_window(), str(ROOT / "main.py"), "--background", "--summon"],
        cwd=str(ROOT),
        env=launch.child_env({launch.NO_ORB_ENV: "1"}),   # the launcher shows the orb itself, earlier
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    launch.start_orb(parent_pid=proc.pid)   # the orb exits by itself when Ekaash exits
    return proc.pid


def main(popen=subprocess.Popen) -> str:
    if launch.ekaash_pid() is not None:
        launch.send_command("wake", "", "launcher")
        return "summoned"
    start_ekaash(popen)
    return "started"


if __name__ == "__main__":
    main()
