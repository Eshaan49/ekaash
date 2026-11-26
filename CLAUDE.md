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
- Everyday use: press Ctrl+Alt+E (or open the "Ekaash" Start-menu/Desktop shortcut). If Ekaash is closed, the orb appears at once and she starts in the background (no terminal, ~9-12 s), then listens; if she is running, the same key summons her. Nothing of Ekaash runs while she is closed: Windows watches the shortcut key.
- Closing: say "shut down" / "quit Ekaash", right-click the orb -> Quit Ekaash, or she auto-sleeps after 10 min with no activity (EKAASH_IDLE_EXIT_MIN, 0 = never). Ekaash, the orb and the dashboard all exit together. Background output goes to temp/ekaash.log.
- Shortcuts are created by: .\.venv\Scripts\python.exe tools\install_shortcuts.py (--uninstall removes them). They run ekaash_launcher.py with pythonw.exe.
- Development (terminal): .\.venv\Scripts\python.exe main.py (only one Ekaash can run at a time; temp/ekaash.pid).
- Install packages ONLY with: .\.venv\Scripts\python.exe -m pip install <pkg>, and add them to requirements.txt
- Never use the global Python. A package installed there once caused "not installed" bugs.
- Python 3.13.6, Windows 11, 7.8GB RAM (usually 85-95% in use), CPU only, no GPU. Every new model or process must be justified against this.
- Claude cannot use the microphone. The user tests voice features by hand and pastes the terminal output back.
- Wake-word model files: openWakeWord's built-in models (incl. hey_jarvis_v0.1.onnx) are already present in the venv (checked 2026-11-26). On a fresh install, download them with: .\.venv\Scripts\python.exe -c "import openwakeword.utils; openwakeword.utils.download_models()".
- Switches: EKAASH_NO_WAKE=1 starts without the always-on wake word; EKAASH_NO_ORB=1 starts without the orb.

## Architecture (files)
- main.py: the assistant (main loop, Groq LLM calls, tools, SQLite memory, health monitor, STT/TTS, wake/push-to-talk turns, conversation session). To be split into modules in the architecture phase.
- command_queue.py: one queue for every input (terminal, dashboard inbox, wake word, hotkey, orb); the main loop runs one turn at a time. Inbox commands are strictly validated (allowed kinds/sources, text <= 1000 chars).
- wake_listener.py: always-on wake word on a background thread; holds the mic only while listening, paused ("busy") during every turn and by "pause listening" ("user").
- hotkey.py: global Ctrl+Alt+E push-to-talk via the Windows RegisterHotKey API.
- event_bus.py: thread-safe JSON-Lines event log (events.jsonl); event types include agent_state, user_message, assistant_message, tool_started, tool_completed, tool_failed, memory_saved, system_alert, plus session_info, wake_word, sources, turn_timing for the dashboard.
- ui/: orb.py (PyQt5 orb, matches ui/design/orb_design.html), dashboard/ (pywebview window matching ui/design/dashboard_design.html: app.py window + bridge, data.py snapshot builder, web/ page with a strict CSP), launch.py (starts/stops UI processes without secrets in their environment, dashboard focus/close, UI->Ekaash inbox in temp/inbox), branding.py + assets/ (Ekaash icon and Windows app identity). ui_overlay.py is now a small launcher for ui/orb.py.
- Tier 2 tools need a y/n typed in the terminal, so they refuse for turns that came from the dashboard, wake word or hotkey.
- memory.db: SQLite (conversations, facts, alerts).
- Stack: Groq (model openai/gpt-oss-120b), faster-whisper "small" int8 CPU for STT, openWakeWord (ONNX) for wake word, ElevenLabs (Jessica voice, eleven_flash_v2_5, 200-char cap) with pyttsx3 as fallback, Tavily for web search, psutil, pygame, PyQt5.
- Tools: 8 autonomous (open_app, take_screenshot, list_files, search_files, read_file, get_system_info, recall_memory, search_web) and 3 that require y/n confirmation (close_app, move_file, delete_file). Keep this safety tiering. Never add raw shell execution as an autonomous tool.
- Secrets live in .env (GROQ_API_KEY, ELEVENLABS_API_KEY, TAVILY_API_KEY). Never read, print, log or commit .env. Never hardcode keys.
- Design note (from 2A): the follow-up after a tool call is "flattened": tool results go back as one plain user message inside a single pair of <tool_results> tags (marked untrusted), with no tools, and tool rounds are never stored in history. Reason, measured against Groq: replaying the real tool-call message made gpt-oss call search_web again (400 tool_use_failed, 5/5); flattened answered 4/4. Do not reintroduce tool-call replay.
- Tests: .\.venv\Scripts\python.exe -m unittest discover -s tests -v (no microphone, network or real Groq needed).

## Working rules
1. One milestone at a time, each on its own branch (milestone-N-name). Never work directly on master.
2. Plan first: show a short plan listing the exact functions you will change, and wait for approval before editing.
3. Stay in scope. Do not refactor, rename or "improve" anything outside the current milestone's list.
4. Never commit unless the user explicitly asks; leave changes uncommitted for review. When the user approves a commit, also push that branch to GitHub (origin = github.com/Eshaan49/ekaash, private until the release milestone). Never force-push, never push .env or other secrets (scan before pushing), and never merge without the user's OK.
5. After edits: run .\.venv\Scripts\python.exe -m py_compile on changed files, then git diff --stat.
6. Explain the reasoning behind non-obvious decisions in plain language. The user is learning and wants one step at a time with a clear checkpoint between steps, not many complex steps at once.
7. Be honest about limits, unknowns and trade-offs. Do not claim something works unless it was actually run or measured.

## Ekaash response style (system prompt requirements)
- Answers are short and conversational, written to be spoken aloud: usually 1-3 sentences; offer to go deeper instead of dumping detail.
- No markdown, tables, bullet lists or emojis in spoken replies. Long content goes to the screen or dashboard, with only a short summary spoken.
- Always know today's date and use it in searches and answers. Never present old information as current.
- After a tool call, always give a spoken answer. Never end a turn silently.
- Voice answers do not name sources; sources belong on the dashboard (this overrides the earlier "cite sources by name" line for spoken replies). Never invent URLs.

## Current state (2026-11-25)
- Baseline commit 6b307a0 on master. Milestone 1 (branch milestone-1-speed: model loads at startup, beam_size=1 + vad_filter, per-turn [Timing] lines) tested and committed, merged into master.
- Milestone 2A verified live and merged into master: three search turns answered with no fallback, plain questions answered directly (no search), spoken-style follow-up working. 12 unit tests in tests/test_followup.py, all passing.
- Milestone 2B done, approved and merged into master (fast-forward to abdef59): markdown/URL stripping before TTS, strict 1-3 sentence voice-answer rules with no lists and no spoken sources, a speech lock so alerts and replies can't overlap, health alerts held while a conversation is active, and tool-call argument validation with one retry. 47 unit tests across tests/, all passing. The speech-overlap and alert-hold behaviour has unit tests with fakes; the by-hand voice check of those two was not reported to Claude.
- Next: UI design work (orb and dashboard).
- Wake word and conversation session verified working after the timing change.
- Watch item: a longer question with a mid-sentence pause was transcribed as just "Capital of Japan." (possible vad_filter clipping). Re-check later.
- Measured: STT about 1.7-2.1s, LLM about 0.6-1.1s, plain-reply total about 2.5-3.0s (before the 2.5s end-of-speech silence wait).
- Wake-word works (hey_jarvis fallback) and conversation-session mode (no repeated wake word, ends on goodbye phrases or about 20s idle) was built earlier; the custom hey_ekaash.onnx model has NOT been trained yet.
- ElevenLabs is disabled in .env to save credits (voice falls back to robotic pyttsx3). A human voice is a v1 requirement.

## Known bugs (fix in this order)
1. Whisper mishears names (e.g. "Jensen Huang" heard as "Jensen Wong"); consider a vocabulary/initial_prompt list.
2. Context is trimmed to 4 messages to fit the Groq free tier; revisit once the budget is known.
- Watch: one search turn had LLM 13.2s (others about 1-1.6s); cause unknown (possibly Groq free-tier throttling).
- Watch: "Price of a MacBook Air M5" was transcribed as "Surprise of a MacBook Air M5" (Whisper small, beam_size=1 chosen for speed in Milestone 1). Measure beam_size 1 vs 3-5 (accuracy vs ~30-50% slower STT) in the human-voice milestone before changing it.
- Watch: noise filters added 2026-11-26 (adaptive silence, Whisper no_speech score, 15 s/<=3 words, repeated-phrase). Check temp/ekaash.log for "[STT] Ignored likely noise" lines that dropped real speech.

## v1 scope
Voice conversation, PC control and automation, research with citations, productivity (notes, reminders, calendar stored locally in SQLite; Google Calendar sync is optional later), and the orb plus dashboard UI. Out of v1: offline LLM, email/messaging integrations, multi-agent features.

## Milestone roadmap (proposed, adjustable)
1. Speed baseline and timing (done, merged)
2. Reliability fixes, split into 2A and 2B
   - 2A (done, verified live, merged): bugs 2 and 3, silent turns and stale searches
   - 2B (done, approved, merged): markdown stripping before TTS, strict voice-answer rules, speech lock, alerts held during conversations, tool-argument validation with one retry
3. Human voice (ElevenLabs credit strategy vs local neural voice, with measurements)
4. Concise human conversation style and the custom "Hey Ekaash"/"Ekaash" wake word
5. Orb (appears on wake) and the dashboard
6. Productivity tools
7. PC control expansion
8. Test suite, README, packaging, demo, GitHub release
9. Agent loop with multi-step tool chaining (needs a design that avoids replaying tool-call history; revisit in the architecture phase)
