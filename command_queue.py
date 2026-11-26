"""
One input queue for Ekaash.

Every way of talking to Ekaash puts a Command on this queue; the main loop in main.py
takes them one at a time and runs one turn at a time:

    terminal (ConsoleReader thread)   -> console_line
    dashboard text box / mic button    -> text / push_to_talk          (stage 6b)
    Ctrl+Alt+E hotkey, wake word       -> push_to_talk / wake          (stage 6c)
    orb menu                           -> show_dashboard / pause / quit (stage 6d)

Commands are validated when created: unknown kinds and oversized text are rejected,
because some producers (dashboard, orb) are other processes.
"""

import queue
import threading
import time
from dataclasses import dataclass, field

KINDS = (
    "console_line",      # a line typed in the terminal (keeps today's terminal commands: v, w, exit, ...)
    "text",              # a message typed somewhere else (dashboard)
    "push_to_talk",      # record one voice turn now
    "wake",              # the wake word was heard
    "pause_listening",
    "resume_listening",
    "show_dashboard",
    "hide_dashboard",
    "quit",
)
SOURCES = ("console", "dashboard", "hotkey", "wake_word", "orb", "launcher", "system")
MAX_TEXT = 1000            # from other processes (dashboard)
MAX_CONSOLE_TEXT = 20000   # typed in the terminal by the user
QUEUE_SIZE = 100


@dataclass(frozen=True)
class Command:
    kind: str
    text: str = ""
    source: str = "console"
    # When it was made (time.monotonic): lets the main loop drop key presses that piled up
    # during a conversation. Not part of equality.
    at: float = field(default=0.0, compare=False)


def make_command(kind: str, text: str = "", source: str = "console") -> Command:
    """Builds a validated Command; raises ValueError for anything unexpected."""
    if kind not in KINDS:
        raise ValueError(f"unknown command kind: {kind!r}")
    if source not in SOURCES:
        raise ValueError(f"unknown command source: {source!r}")
    if not isinstance(text, str):
        raise ValueError("command text must be a string")
    limit = MAX_CONSOLE_TEXT if source == "console" else MAX_TEXT
    if len(text) > limit:
        raise ValueError(f"command text too long ({len(text)} > {limit})")
    if kind in ("text",) and not text.strip():
        raise ValueError("text command is empty")
    return Command(kind=kind, text=text, source=source, at=time.monotonic())


class CommandQueue:
    """Thread-safe, bounded queue of Commands (a flood can't use unbounded memory)."""

    def __init__(self, maxsize: int = QUEUE_SIZE):
        self._q = queue.Queue(maxsize=maxsize)

    def put(self, command: Command) -> bool:
        if not isinstance(command, Command):
            raise TypeError("only Command objects can be queued")
        try:
            self._q.put_nowait(command)
            return True
        except queue.Full:
            return False

    def get(self, timeout: float = 0.2):
        """Returns the next Command, or None after *timeout* seconds.
        (A short timeout keeps Ctrl+C working: a blocking get() can't be interrupted on Windows.)"""
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None


# What other processes (dashboard, orb) may ask for through the inbox. Never "console_line"
# (terminal-only words like "exit" or "w") and never a "console" source: those can't be faked.
INBOX_KINDS = ("text", "push_to_talk", "wake", "show_dashboard", "hide_dashboard",
               "pause_listening", "resume_listening", "quit")
INBOX_SOURCES = ("dashboard", "orb", "launcher")


def command_from_inbox(item):
    """Validates one raw inbox dict into a Command, or returns None if it isn't allowed."""
    if not isinstance(item, dict):
        return None
    kind, source, text = item.get("kind"), item.get("source"), item.get("text", "")
    if kind not in INBOX_KINDS or source not in INBOX_SOURCES:
        return None
    try:
        return make_command(kind, text, source=source)
    except ValueError:
        return None


# Control commands that must not wait behind a running conversation (seen live: orb "Quit"
# and "Pause listening" waited forever behind a session that never ended). They are handed to
# the *urgent* handler on the watcher's thread the moment they arrive.
URGENT_KINDS = ("quit", "pause_listening", "resume_listening", "show_dashboard", "hide_dashboard")


class InboxWatcher(threading.Thread):
    """Moves validated commands from the UI inbox (see ui/launch.py) onto the queue;
    control commands (URGENT_KINDS) go straight to *urgent* instead, if given."""

    def __init__(self, commands: CommandQueue, read_inbox, interval: float = 0.2, urgent=None):
        super().__init__(daemon=True, name="InboxWatcher")
        self._commands = commands
        self._read_inbox = read_inbox
        self._interval = interval
        self._urgent = urgent
        self._stop = threading.Event()
        self.rejected = 0

    def stop(self) -> None:
        self._stop.set()

    def poll_once(self) -> int:
        added = 0
        for item in self._read_inbox():
            command = command_from_inbox(item)
            if command is None:
                self.rejected += 1
                continue
            if self._urgent is not None and command.kind in URGENT_KINDS:
                self._urgent(command)
                added += 1
            elif self._commands.put(command):
                added += 1
        return added

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.poll_once()
            except Exception:
                pass  # a bad file must never kill the watcher


class ConsoleReader(threading.Thread):
    """Reads terminal lines into the queue, one line each time the main loop asks for input.

    Asking (request_line) instead of reading continuously keeps the terminal exactly as before:
    the prompt appears only when Ekaash is ready, and the main thread can still use input()
    during a turn (e.g. the y/n confirmation for Tier 2 tools) without two readers competing.
    """

    def __init__(self, commands: CommandQueue, prompt: str, input_fn=input):
        super().__init__(daemon=True, name="ConsoleReader")
        self._commands = commands
        self._prompt = prompt
        self._input = input_fn
        self._wanted = threading.Event()
        self._stop = threading.Event()

    def request_line(self) -> None:
        self._wanted.set()

    def stop(self) -> None:
        self._stop.set()
        self._wanted.set()

    def run(self) -> None:
        while not self._stop.is_set():
            if not self._wanted.wait(timeout=0.2):
                continue
            self._wanted.clear()
            if self._stop.is_set():
                return
            try:
                line = self._input(self._prompt)
            except (EOFError, KeyboardInterrupt):
                # Terminal closed or Ctrl+C while typing: ask the main loop to say goodbye.
                self._commands.put(make_command("quit", source="console"))
                return
            line = line.strip()[:MAX_CONSOLE_TEXT]
            self._commands.put(make_command("console_line", line, source="console"))
