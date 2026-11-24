# Ekaash: project instructions

## What Ekaash is
Ekaash is Eshaan's personalized AI agent, in the spirit of JARVIS/FRIDAY from Iron Man. It is the flagship portfolio project of a final-year cybersecurity student, so quality, reliability and a clean public GitHub repo matter. The product definition:
- A real, human-sounding voice
- Short, spoken-style answers that make sense (no walls of text, no markdown read aloud)
- Wake words: "Hey Ekaash" and "Ekaash"
- Getting tasks done on the user's Windows PC is the primary goal
- A small orb appears when she is called
- A dedicated dashboard window with all relevant panels
- Prefer self-built capabilities over third-party services where realistic; the free tiers and hardware limits below are real constraints

## How to run (important)
- Always use the project venv: .\.venv\Scripts\python.exe main.py
- Install packages ONLY with: .\.venv\Scripts\python.exe -m pip install <pkg>, and add them to requirements.txt
- Never use the global Python. A package installed there once caused "not installed" bugs.
- Python 3.13.6, Windows 11, 7.8GB RAM (usually 85-95% in use), CPU only, no GPU. Every new model or process must be justified against this.
- Claude cannot use the microphone. The user tests voice features by hand and pastes the terminal output back.

## Architecture (files)
- main.py: the whole assistant (CLI loop, Groq LLM calls, tools, SQLite memory, health monitor, STT/TTS, wake-word, conversation session). To be split into modules in the architecture phase.
- event_bus.py: thread-safe JSON-Lines event log (events.jsonl); event types include agent_state, user_message, assistant_message, tool_started, tool_completed, tool_failed, memory_saved, system_alert.
- ui_overlay.py: PyQt5 orb that reads status.json (states: idle, listening, thinking, speaking).
- memory.db: SQLite (conversations, facts, alerts).
- Stack: Groq (model openai/gpt-oss-120b), faster-whisper "small" int8 CPU for STT, openWakeWord (ONNX) for wake word, ElevenLabs (Jessica voice, eleven_flash_v2_5, 200-char cap) with pyttsx3 as fallback, Tavily for web search, psutil, pygame, PyQt5.
- Tools: 8 autonomous (open_app, take_screenshot, list_files, search_files, read_file, get_system_info, recall_memory, search_web) and 3 that require y/n confirmation (close_app, move_file, delete_file). Keep this safety tiering. Never add raw shell execution as an autonomous tool.
- Secrets live in .env (GROQ_API_KEY, ELEVENLABS_API_KEY, TAVILY_API_KEY). Never read, print, log or commit .env. Never hardcode keys.

## Working rules
1. One milestone at a time, each on its own branch (milestone-N-name). Never work directly on master.
2. Plan first: show a short plan listing the exact functions you will change, and wait for approval before editing.
3. Stay in scope. Do not refactor, rename or "improve" anything outside the current milestone's list.
4. Never commit or push unless the user explicitly asks. Leave changes uncommitted for review.
5. After edits: run .\.venv\Scripts\python.exe -m py_compile on changed files, then git diff --stat.
6. Explain the reasoning behind non-obvious decisions in plain language. The user is learning and wants one step at a time with a clear checkpoint between steps, not many complex steps at once.
7. Be honest about limits, unknowns and trade-offs. Do not claim something works unless it was actually run or measured.

## Ekaash response style (system prompt requirements)
- Answers are short and conversational, written to be spoken aloud: usually 1-3 sentences; offer to go deeper instead of dumping detail.
- No markdown, tables, bullet lists or emojis in spoken replies. Long content goes to the screen or dashboard, with only a short summary spoken.
- Always know today's date and use it in searches and answers. Never present old information as current.
- After a tool call, always give a spoken answer. Never end a turn silently.
- Cite sources by name when using web results; never invent URLs.

## Current state (2026-11-24)
- Baseline commit 6b307a0 on master. Milestone 1 (branch milestone-1-speed: model loads at startup, beam_size=1 + vad_filter, per-turn [Timing] lines) tested and committed, merged into master.
- Wake word and conversation session verified working after the timing change.
- Watch item: a longer question with a mid-sentence pause was transcribed as just "Capital of Japan." (possible vad_filter clipping). Re-check later.
- Measured: STT about 1.7-2.1s, LLM about 0.6-1.1s, plain-reply total about 2.5-3.0s (before the 2.5s end-of-speech silence wait).
- Wake-word works (hey_jarvis fallback) and conversation-session mode (no repeated wake word, ends on goodbye phrases or about 20s idle) was built earlier; the custom hey_ekaash.onnx model has NOT been trained yet.
- ElevenLabs is disabled in .env to save credits (voice falls back to robotic pyttsx3). A human voice is a v1 requirement.

## Known bugs (fix in this order)
1. hey_jarvis ONNX model files are missing from the venv (openwakeword.utils.download_models() must be run with the venv interpreter).
2. Silent turn: after a tool call, the follow-up Groq call in process_user_query() has no error handling; empty content or a second tool call ends the turn with no reply, and the unanswered question is saved to memory.db.
3. Stale searches: the system prompt has no date, and unanswered questions from failed turns are reloaded into context at startup and by the 4-message window, so the model searches for old topics.
4. Whisper mishears names (e.g. "Jensen Huang" heard as "Jensen Wong"); consider a vocabulary/initial_prompt list.
5. Occasional malformed tool call (search_web without "query") returns a 400 from Groq; add validation and retry.
6. pyttsx3 sometimes errors with "run loop already started" when alerts and replies overlap.
7. Proactive RAM alerts can interrupt a conversation; hold or queue alerts while the user is mid-session.
8. Context is trimmed to 4 messages to fit the Groq free tier; revisit once the budget is known.

## v1 scope
Voice conversation, PC control and automation, research with citations, productivity (notes, reminders, calendar stored locally in SQLite; Google Calendar sync is optional later), and the orb plus dashboard UI. Out of v1: offline LLM, email/messaging integrations, multi-agent features.

## Milestone roadmap (proposed, adjustable)
1. Speed baseline and timing (in progress)
2. Reliability fixes: bugs 1, 2, 3, 5, 6, 7
3. Human voice (ElevenLabs credit strategy vs local neural voice, with measurements)
4. Concise human conversation style and the custom "Hey Ekaash"/"Ekaash" wake word
5. Orb (appears on wake) and the dashboard
6. Productivity tools
7. PC control expansion
8. Test suite, README, packaging, demo, GitHub release
