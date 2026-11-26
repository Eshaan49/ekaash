"""
Global push-to-talk hotkey (default Ctrl+Alt+E), using the Windows RegisterHotKey API directly,
so no extra package is needed.

The hotkey works from any app. Windows refuses the registration if another program already
owns that key combination; that is reported (registered == False) instead of failing silently.
"""

import ctypes
import os
import threading
import time
from ctypes import wintypes

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
DEFAULT_MODIFIERS = MOD_CONTROL | MOD_ALT
DEFAULT_KEY = "E"
DEFAULT_LABEL = "Ctrl+Alt+E"
DEBOUNCE_S = 1.0       # ignore repeat presses closer together than this


class GlobalHotkey(threading.Thread):

    def __init__(self, on_press, modifiers: int = DEFAULT_MODIFIERS, key: str = DEFAULT_KEY,
                 label: str = DEFAULT_LABEL, hotkey_id: int = 0xE4A, user32=None, kernel32=None,
                 clock=time.monotonic):
        super().__init__(daemon=True, name="GlobalHotkey")
        self._on_press = on_press
        self._modifiers = modifiers | MOD_NOREPEAT     # holding the keys doesn't repeat
        self._vk = ord(key.upper())
        self.label = label
        self._id = hotkey_id
        self._user32 = user32
        self._kernel32 = kernel32
        self._clock = clock
        self._thread_id = None
        self._last_press = None
        self.registered = False
        self._ready = threading.Event()

    def wait_ready(self, timeout: float = 2.0) -> bool:
        """Waits for the registration attempt; returns whether the hotkey is active."""
        self._ready.wait(timeout)
        return self.registered

    def _press(self) -> None:
        now = self._clock()
        if self._last_press is not None and now - self._last_press < DEBOUNCE_S:
            return
        self._last_press = now
        try:
            self._on_press()
        except Exception:
            pass

    def run(self) -> None:
        if os.name != "nt" and self._user32 is None:
            self._ready.set()
            return
        user32 = self._user32 or ctypes.windll.user32
        kernel32 = self._kernel32 or ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        self.registered = bool(user32.RegisterHotKey(None, self._id, self._modifiers, self._vk))
        self._ready.set()
        if not self.registered:
            return
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self._id:
                    self._press()
        finally:
            user32.UnregisterHotKey(None, self._id)

    def stop(self) -> None:
        if self._thread_id is not None and self.registered:
            user32 = self._user32 or ctypes.windll.user32
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
