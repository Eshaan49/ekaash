"""
event_bus.py -- Ekaash UI Event Layer (Phase 1)

A lightweight, zero-dependency event emitter that writes structured,
timestamped JSON-Lines events to events.jsonl at the project root.

Design principles:
  * Standard library only -- no new pip dependencies.
  * Thread-safe -- a single module-level lock protects all file writes.
  * Silent -- every public function swallows exceptions so event emission
    can NEVER crash or stall the main agent.
  * Atomic lines -- each event is serialised and written as one complete
    JSON line; readers will never see a partial record.
  * Auto-rotation -- when events.jsonl exceeds MAX_BYTES it is renamed to
    events.jsonl.bak and a fresh log starts. Default limit: 2 MB.

Usage (from main.py):

    import event_bus

    event_bus.emit("agent_state",       {"state": "thinking", "previous_state": "idle"})
    event_bus.emit("tool_started",      {"tool_name": "search_web", "args": {}})
    event_bus.emit("user_message",      {"content": "...", "input_mode": "text"})
    event_bus.emit("assistant_message", {"content": "...", "is_follow_up": False})
    event_bus.emit("tool_completed",    {"tool_name": "...", "result_preview": "..."})
    event_bus.emit("tool_failed",       {"tool_name": "...", "reason": "user_denied"})
    event_bus.emit("memory_saved",      {"fact": "...", "source": "user_statement"})
    event_bus.emit("system_alert",      {"alert_type": "battery_low", "message": "..."})

Event schema (every event):

    {
        "id":        "<uuid4>",
        "type":      "<event_type>",
        "timestamp": "<ISO-8601 local datetime>",
        "payload":   { ... }
    }
"""

import json
import os
import threading
import uuid
from datetime import datetime

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_HERE = os.path.dirname(os.path.abspath(__file__))

# Path to the rolling JSON-Lines event log (project root, next to status.json)
EVENTS_PATH: str = os.path.join(_HERE, "events.jsonl")

# Rotate the log when it exceeds this size (bytes). Default: 2 MB.
MAX_BYTES: int = 2 * 1024 * 1024

# ---------------------------------------------------------------------------
# Internal state
# ---------------------------------------------------------------------------

_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def emit(event_type: str, payload: dict) -> None:
    """Emit a single structured event to events.jsonl.

    Parameters
    ----------
    event_type:
        One of: agent_state, user_message, assistant_message,
        tool_started, tool_completed, tool_failed,
        memory_saved, system_alert.
    payload:
        A dictionary of event-specific fields (see module docstring).

    This function is guaranteed never to raise. Any internal error is
    silently discarded so the caller (the agent loop) is never disrupted.
    """
    try:
        event = {
            "id":        str(uuid.uuid4()),
            "type":      event_type,
            "timestamp": datetime.now().isoformat(),
            "payload":   payload if isinstance(payload, dict) else {},
        }
        line = json.dumps(event, ensure_ascii=False)
        _write_line(line)
    except Exception:
        pass  # Event emission must NEVER crash the agent


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _write_line(line: str) -> None:
    """Append one JSON line to events.jsonl, rotating if necessary."""
    with _lock:
        try:
            _maybe_rotate()
            with open(EVENTS_PATH, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass


def _maybe_rotate() -> None:
    """If events.jsonl exceeds MAX_BYTES, rename it to .bak."""
    try:
        if os.path.exists(EVENTS_PATH) and os.path.getsize(EVENTS_PATH) >= MAX_BYTES:
            bak_path = EVENTS_PATH + ".bak"
            os.replace(EVENTS_PATH, bak_path)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Convenience helpers (used by integration points in main.py)
# ---------------------------------------------------------------------------

def _preview(text: str, max_chars: int = 300) -> str:
    """Truncate text to max_chars for compact log previews."""
    if not text:
        return ""
    return text[:max_chars] + ("..." if len(text) > max_chars else "")


# ---------------------------------------------------------------------------
# Module initialisation — create events.jsonl on disk immediately so it
# exists as soon as event_bus is imported (before the first emit() call).
# ---------------------------------------------------------------------------

def _init_log() -> None:
    """Touch events.jsonl so it exists before the first event is emitted."""
    try:
        if not os.path.exists(EVENTS_PATH):
            with open(EVENTS_PATH, "a", encoding="utf-8"):
                pass  # creates the file with no content
    except Exception:
        pass


_init_log()  # runs once at import time
