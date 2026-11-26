"""
Always-listening wake word, as a background thread.

The listener owns the microphone only while it is *armed*. When it hears the wake word it
releases the mic and puts a "wake" command on Ekaash's command queue; the main loop then
runs the voice turn (and the follow-up session) and resumes the listener afterwards.

Two kinds of pause, tracked separately so one can't undo the other:
    "busy"  set by the main loop around every turn: frees the mic for recording and keeps
            Ekaash from hearing her own voice. Not shown on the dashboard.
    "user"  "pause listening" / "resume listening". Shown on the dashboard (wake_word event).

The model and the audio stream are passed in as factories, so the logic is unit-tested
without a microphone or openWakeWord.
"""

import threading

from command_queue import make_command

THRESHOLD = 0.5            # openWakeWord score that counts as "heard"
CHUNK = 1280               # 80 ms at 16 kHz (what openWakeWord expects)
SAMPLE_RATE = 16000
RETRY_AFTER_ERROR_S = 5.0  # mic unplugged / busy: try again after this long


class WakeWordListener(threading.Thread):

    def __init__(self, commands, model_factory, stream_factory, emit=None, log=print,
                 threshold: float = THRESHOLD, chunk: int = CHUNK):
        super().__init__(daemon=True, name="WakeWordListener")
        self._commands = commands
        self._model_factory = model_factory      # () -> (model, keyword)
        self._stream_factory = stream_factory    # () -> started stream with .read(n) / .stop() / .close()
        self._emit = emit or (lambda *_: None)
        self._log = log
        self._threshold = threshold
        self._chunk = chunk
        self._lock = threading.Lock()
        self._pauses = set()
        self._changed = threading.Event()
        self._released = threading.Event()      # set while the listener does NOT hold the mic
        self._released.set()
        self._stop = threading.Event()
        self._model = None
        self.keyword = None
        self.ready = threading.Event()          # set once the model has loaded (or failed)
        self.available = False                  # True once the model loaded

    # --- control (called from other threads) -----------------------------------

    def pause(self, reason: str = "busy", wait: bool = True, timeout: float = 1.5) -> bool:
        """Pauses listening. With wait=True, returns once the mic has been released."""
        with self._lock:
            was_user_paused = "user" in self._pauses
            self._pauses.add(reason)
        self._changed.set()
        if reason == "user" and not was_user_paused and self.available:
            self._emit("wake_word", {"armed": False, "keyword": self.keyword, "reason": "paused"})
        return self._released.wait(timeout) if wait else True

    def resume(self, reason: str = "busy") -> None:
        with self._lock:
            was_user_paused = "user" in self._pauses
            self._pauses.discard(reason)
        self._changed.set()
        if reason == "user" and was_user_paused and self.available:
            self._emit("wake_word", {"armed": True, "keyword": self.keyword})

    @property
    def user_paused(self) -> bool:
        with self._lock:
            return "user" in self._pauses

    @property
    def armed(self) -> bool:
        """True while listening for the wake word (model loaded, not paused, not stopped)."""
        with self._lock:
            return self.available and not self._pauses and not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()
        self._changed.set()

    # --- the thread ------------------------------------------------------------

    def _is_paused(self) -> bool:
        with self._lock:
            return bool(self._pauses)

    def _heard(self, frame) -> bool:
        prediction = self._model.predict(frame)
        return any(score >= self._threshold for score in prediction.values())

    def run(self) -> None:
        try:
            self._model, self.keyword = self._model_factory()
            self.available = True
        except Exception as e:
            self._log(f"[Wake Word] Not available: {type(e).__name__}: {e}")
            self.ready.set()
            return
        self.ready.set()
        self._emit("wake_word", {"armed": not self.user_paused, "keyword": self.keyword})

        stream = None
        try:
            while not self._stop.is_set():
                if self._is_paused():
                    if stream is not None:
                        _close(stream)
                        stream = None
                        self._model.reset()
                    self._released.set()
                    self._changed.wait(0.2)
                    self._changed.clear()
                    continue

                if stream is None:
                    try:
                        self._released.clear()
                        stream = self._stream_factory()
                    except Exception as e:
                        self._released.set()
                        self._log(f"[Wake Word] Microphone unavailable ({type(e).__name__}); retrying in "
                                  f"{RETRY_AFTER_ERROR_S:.0f}s.")
                        self._changed.wait(RETRY_AFTER_ERROR_S)
                        self._changed.clear()
                        continue

                try:
                    frame, _overflowed = stream.read(self._chunk)
                    heard = self._heard(frame.flatten())
                except Exception as e:
                    self._log(f"[Wake Word] Audio error ({type(e).__name__}); restarting the microphone.")
                    _close(stream)
                    stream = None
                    self._released.set()
                    self._changed.wait(RETRY_AFTER_ERROR_S)
                    self._changed.clear()
                    continue

                if heard and not self._is_paused():
                    # Release the mic *before* telling the main loop, so it can record at once.
                    self.pause("busy", wait=False)
                    _close(stream)
                    stream = None
                    self._model.reset()
                    self._released.set()
                    self._commands.put(make_command("wake", source="wake_word"))
        finally:
            if stream is not None:
                _close(stream)
            self._released.set()
            self._emit("wake_word", {"armed": False, "keyword": self.keyword, "reason": "stopped"})


def _close(stream) -> None:
    for method in ("stop", "close"):
        try:
            getattr(stream, method)()
        except Exception:
            pass
