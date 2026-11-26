"""Ekaash's icon and Windows identity for its windows (instead of Python's).

* set_app_id(): gives the process its own Windows "AppUserModelID", so its windows get their
  own taskbar button and icon rather than being grouped under python.exe.
* set_window_icon(hwnd): puts ui/assets/ekaash.ico on a window (title bar, Alt+Tab, taskbar).

The icon is generated from the orb design by ui/make_icon.py.
Everything here is a no-op off Windows and never raises.
"""

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
ICON_PATH = ASSETS / "ekaash.ico"
PNG_PATH = ASSETS / "ekaash.png"
APP_ID_PREFIX = "Eshaan.Ekaash"

_WM_SETICON, _ICON_SMALL, _ICON_BIG = 0x0080, 0, 1
_IMAGE_ICON, _LR_LOADFROMFILE = 1, 0x0010
_SM_CXICON, _SM_CXSMICON = 11, 49


def app_id(part: str) -> str:
    return f"{APP_ID_PREFIX}.{part}"


def set_app_id(part: str) -> bool:
    """Call before creating any window. Returns True on success."""
    if os.name != "nt":
        return False
    try:
        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id(part)) == 0
    except (AttributeError, OSError):
        return False


def _user32():
    user32 = ctypes.windll.user32
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    return user32


def set_window_icon(hwnd) -> bool:
    """Sets the Ekaash icon (big + small) on a native window handle."""
    if os.name != "nt" or not hwnd or not ICON_PATH.exists():
        return False
    try:
        user32 = _user32()
        ok = False
        for which, metric in ((_ICON_BIG, _SM_CXICON), (_ICON_SMALL, _SM_CXSMICON)):
            size = user32.GetSystemMetrics(metric)
            hicon = user32.LoadImageW(None, str(ICON_PATH), _IMAGE_ICON, size, size, _LR_LOADFROMFILE)
            if hicon:
                user32.SendMessageW(hwnd, _WM_SETICON, which, hicon)
                ok = True
        return ok
    except (AttributeError, OSError, ctypes.ArgumentError):
        return False


def set_window_icon_from_native(window) -> bool:
    """pywebview (WinForms) window -> its native handle -> set_window_icon."""
    try:
        handle = window.native.Handle
        hwnd = handle.ToInt64() if hasattr(handle, "ToInt64") else int(handle)
    except Exception:
        return False
    return set_window_icon(hwnd)
