"""
Creates (or removes) the Ekaash shortcuts for this user:

    Start menu  "Ekaash"  with the shortcut key Ctrl+Alt+E  (Windows watches the key; nothing of
                          Ekaash runs until you press it)
    Desktop     "Ekaash"  (no shortcut key: Windows allows one shortcut per key)

Both run ekaash_launcher.py with the venv's pythonw.exe, so no terminal window appears.
Nothing is installed system-wide; only these two .lnk files are written.

    .\\.venv\\Scripts\\python.exe tools\\install_shortcuts.py              # create / update
    .\\.venv\\Scripts\\python.exe tools\\install_shortcuts.py --uninstall  # remove
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHORTCUT_NAME = "Ekaash.lnk"
HOTKEY = "CTRL+ALT+E"
MINIMIZED = 7   # WScript.Shell WindowStyle (pythonw shows no window anyway)

# Values are passed through environment variables, never pasted into the script text,
# so paths with spaces or quotes can't break (or inject into) the PowerShell command.
_PS_CREATE = r"""
$ws = New-Object -ComObject WScript.Shell
$dir = [Environment]::GetFolderPath($env:EK_FOLDER)
$path = Join-Path $dir $env:EK_NAME
$s = $ws.CreateShortcut($path)
$s.TargetPath = $env:EK_TARGET
$s.Arguments = $env:EK_ARGS
$s.WorkingDirectory = $env:EK_WORKDIR
$s.IconLocation = $env:EK_ICON
$s.Description = $env:EK_DESC
$s.Hotkey = $env:EK_HOTKEY
$s.WindowStyle = [int]$env:EK_STYLE
$s.Save()
Write-Output $path
"""
_PS_REMOVE = r"""
$path = Join-Path ([Environment]::GetFolderPath($env:EK_FOLDER)) $env:EK_NAME
if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force; Write-Output "removed $path" }
else { Write-Output "not found $path" }
"""


def shortcut_specs() -> list:
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    common = {
        "EK_NAME": SHORTCUT_NAME,
        "EK_TARGET": str(pythonw),
        "EK_ARGS": f'"{ROOT / "ekaash_launcher.py"}"',
        "EK_WORKDIR": str(ROOT),
        "EK_ICON": f"{ROOT / 'ui' / 'assets' / 'ekaash.ico'},0",
        "EK_DESC": "Ekaash, personal AI assistant (Ctrl+Alt+E)",
        "EK_STYLE": str(MINIMIZED),
    }
    return [
        dict(common, EK_FOLDER="Programs", EK_HOTKEY=HOTKEY),   # Start menu: owns the key
        dict(common, EK_FOLDER="Desktop", EK_HOTKEY=""),
    ]


def _run_powershell(script: str, values: dict) -> str:
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET"))}
    env.update(values)
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env, capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"powershell exit {result.returncode}")
    return result.stdout.strip()


def install() -> list:
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.exists():
        raise FileNotFoundError(f"{pythonw} not found: create the venv first")
    return [_run_powershell(_PS_CREATE, spec) for spec in shortcut_specs()]


def uninstall() -> list:
    return [_run_powershell(_PS_REMOVE, {"EK_FOLDER": spec["EK_FOLDER"], "EK_NAME": SHORTCUT_NAME})
            for spec in shortcut_specs()]


if __name__ == "__main__":
    if os.name != "nt":
        sys.exit("Windows only.")
    for line in (uninstall() if "--uninstall" in sys.argv[1:] else install()):
        print(line)
