# Ekaash - Personal AI Assistant

**Ekaash** is a personal AI assistant built with Python, the **Groq API** (`groq` SDK), **SQLite Persistent Memory**, **openWakeWord Wake-Word Detection**, **OpenAI Whisper Speech-to-Text**, **ElevenLabs Natural Voice Output** (with automatic offline `pyttsx3` fallback), **Tavily Web Search** for real-time internet access, and **Proactive System Health Monitoring**.

---

## 🎙️ Interaction Modes

Ekaash supports three interaction modes:

1. 💬 **Typed Text**: Type your command directly into the terminal.
2. 🎤 **Push-to-Talk Voice (`v`)**: Press Enter or type `v` to record 5 seconds of audio via microphone.
3. 👂 **Always-Listening Wake-Word Mode (`w`)**: Type `w` to enter background listening mode using **openWakeWord** (100% local, no API keys or accounts required). Listens continuously for `"Hey Ekaash"` when `hey_ekaash.onnx` is placed in the project folder (or falls back to default pre-trained openWakeWord models).

---

## 🩺 Proactive System Health Monitor

Ekaash includes a JARVIS-style **proactive system health monitor** that runs as a background daemon thread — she notices things and cares about your system health **without being asked**.

### How It Works

A background thread checks your system vitals every **30 seconds** and speaks up with natural, conversational warnings when thresholds are breached:

| Metric | Threshold | Example Alert |
|---|---|---|
| 🔋 Battery | < 20% (on battery) | *"Heads up, your battery's running low at 18%. You might want to plug in soon."* |
| 🖥️ CPU Usage | > 80% | *"Your CPU usage is spiking at 92%. Something might be hogging resources — want me to check what's running?"* |
| 🧠 RAM Usage | > 85% | *"RAM usage is at 91% — 14.6GB out of 16.0GB. You might want to close some apps."* |
| 💾 Disk Space | < 10% free | *"Disk space is getting tight — only 23.4GB free (8% remaining). Consider clearing some files."* |

### Smart Behavior

- **No spam**: Each alert type has a **5-minute cooldown** — Ekaash won't repeat the same warning within that window.
- **Alert logging**: All alerts are saved to a dedicated `alerts` table in `memory.db`, so Ekaash remembers what she warned you about.
- **Non-blocking**: The monitor runs as a daemon thread and never blocks user input, voice recording, or the main conversation loop.
- **Speaks up**: When a threshold is breached, Ekaash prints the alert to the terminal **and** speaks it aloud using ElevenLabs TTS (or pyttsx3 fallback).

### Pause / Resume Monitoring

You can control the monitor at any time by typing:

```text
You > pause monitoring     # Pauses health checks
You > resume monitoring    # Resumes health checks
```

Also accepts: `pause monitor`, `stop monitoring`, `resume monitor`, `start monitoring`.

---

## 🧠 Persistent Memory System (`memory.db`)

Ekaash includes a cross-session **SQLite memory system** (`memory.db`):

- **Automatic Cross-Session Context**: Every user interaction and AI response is stored with a timestamp. When starting up, Ekaash automatically loads the last 10–15 conversation exchanges into context.
- **"Remember This" Persistent Facts**: Tell Ekaash phrases like:
  - *"Remember that my name is Eshaan"*
  - *"Remember my favorite programming language is Python"*
  - *"Remember to keep your explanations concise"*
  Ekaash saves these facts into a dedicated persistent facts table and automatically includes them in every session's system prompt.
- **`recall_memory(query)` Tool**: Ekaash can autonomously search its entire past conversation history and saved facts when asked questions like *"What did I tell you about my project?"* or *"Recall what you remember about me"*.

---

## 🔊 Text-to-Speech & Credit Optimization

Ekaash uses the **ElevenLabs Python SDK** and **Pygame** to generate and stream realistic, human-like voice responses.

- **Primary Engine**: ElevenLabs API (defaults to ultra low-latency & low-credit model `"eleven_flash_v2_5"` and voice `"Jessica"`, configurable in `.env`).
- **Credit Conservation**: Speech text is automatically capped to ~200 characters (truncated cleanly at sentence/word boundaries), preserving your ElevenLabs quota while printing the complete response in the terminal.
- **Offline Fallback**: If `ELEVENLABS_API_KEY` is not set or if the API is unreachable, Ekaash automatically falls back to local `pyttsx3` TTS (Windows SAPI5).

### Voice & Model Customization

You can choose any pre-made voice (e.g. `Jessica`, `Sarah`, `Alice`, `Lily`, `Laura`, `Adam`, `Brian`, `George`, etc.) or pass any custom ElevenLabs Voice ID and Model ID via `.env`:

```env
ELEVENLABS_VOICE=Jessica
ELEVENLABS_MODEL_ID=eleven_flash_v2_5
```

---

## ⚙️ Prerequisites & Setup

### 1. Requirements
- Python 3.8+
- Microphone & Speakers
- A free Groq API key ([Get a Groq API key](https://console.groq.com/))
- *(Optional but Recommended)* A free Tavily API key ([Get a Tavily API key](https://tavily.com/)) for web search — free tier includes 1,000 searches/month, no payment required.
- *(Optional but Recommended)* An ElevenLabs API key ([Get an ElevenLabs API key](https://elevenlabs.io/)) for high-quality, realistic natural voice output.

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

---

## 👂 Setting up "Hey Ekaash" Custom Wake Word

To make Ekaash respond directly to her name **"Hey Ekaash"** or **"Ekaash"**:

1. Place your openWakeWord custom ONNX model file named `hey_ekaash.onnx` or `ekaash.onnx` directly in the project root directory (`ekaash/`).
2. Alternatively, set the path in your `.env` file:
   ```env
   OPENWAKEWORD_MODEL_PATH=C:\path\to\hey_ekaash.onnx
   ```
3. Ekaash will automatically detect and activate `hey_ekaash.onnx` on launch when entering Wake-Word Mode (`w`).

---

## 🔑 Environment Variables & Configuration

Ekaash uses `python-dotenv` to automatically load environment variables from a `.env` file located in the project root directory.

### `.env` File Example

Create a `.env` file in the root `ekaash/` directory:

```env
# Required for AI completions & function calling
GROQ_API_KEY=your_actual_groq_api_key_here

# Recommended for web search (free tier — 1,000 searches/month, no payment needed)
TAVILY_API_KEY=your_tavily_api_key_here

# Recommended for natural voice responses (ElevenLabs TTS)
ELEVENLABS_API_KEY=your_elevenlabs_api_key_here

# Optional: ElevenLabs voice selection (e.g. Jessica, Sarah, Alice, Adam, or custom Voice ID)
ELEVENLABS_VOICE=Jessica

# Optional: Path to custom "Hey Ekaash" openWakeWord .onnx model file
OPENWAKEWORD_MODEL_PATH=hey_ekaash.onnx
```

### Getting a Free Tavily API Key

1. Go to [tavily.com](https://tavily.com/) and sign up for a free account.
2. Navigate to your dashboard and copy your API key.
3. Paste the key into your `.env` file as `TAVILY_API_KEY=tvly-...`
4. The free tier gives you **1,000 searches/month** — no credit card required.

---

## 🔮 UI Status Overlay

Ekaash includes a **minimalist desktop status orb** — a small, always-on-top, glowing circle that visualizes her current state in real time. Think Apple HomePod LED or Amazon Alexa ring.

### Launching the Overlay

Run `ui_overlay.py` in a **separate terminal** alongside `main.py`:

```bash
# Terminal 1 — Ekaash assistant
python main.py

# Terminal 2 — Status orb overlay
python ui_overlay.py
```

The orb appears in the **top-right corner** of your screen. Drag it anywhere by clicking and dragging; right-click for an Exit option.

### State Visuals

| State | Color | Animation | When |
|---|---|---|---|
| 💙 **idle** | Soft blue | Slow breathing pulse (2s cycle) | Waiting for input |
| 💚 **listening** | Bright green | Faster pulse (1s cycle) | Recording voice audio |
| 🩶 **thinking** | Silver/gray | Spinning arcs around orb | Processing with Groq API |
| 💛 **speaking** | Golden amber | Radiating sound-wave rings | Playing TTS response |

The overlay polls `status.json` every 200ms — a lightweight file that `main.py` writes at each state transition.

---

## 🚀 Running Ekaash

Start the assistant:

```bash
python main.py
```

Optionally, start the UI overlay in a second terminal:

```bash
python ui_overlay.py
```

### Example Interaction with Persistent Memory

```text
You > Remember that I am building an AI operating system assistant called Ekaash.
[Memory Engine] 💾 Remembered new fact: "User is building an AI operating system assistant called Ekaash."

Ekaash: Got it! I've saved that to my memory and will remember that you're building an AI operating system assistant called Ekaash across all our sessions.
```

### Example Proactive Alert

```text
[🚨 Proactive Alert] Heads up, your battery's running low at 17%. You might want to plug in soon.
```

---

## 🛠️ Project Structure

```text
ekaash/
├── main.py            # CLI loop, SQLite Memory Engine, Proactive Health Monitor, STT/TTS, Groq API, Tavily Web Search, 10 system tools
├── ui_overlay.py      # PyQt5 desktop status orb overlay (reads status.json)
├── requirements.txt   # Dependencies (groq, elevenlabs, pygame, openai-whisper, pyttsx3, sounddevice, python-dotenv, tavily-python, PyQt5, etc.)
├── status.json        # Runtime state file written by main.py, read by ui_overlay.py (ignored by git)
├── memory.db          # SQLite persistent memory database — conversations, facts, and alerts (ignored by git)
├── hey_ekaash.onnx    # Custom openWakeWord ONNX model file for "Hey Ekaash" (optional)
├── .env               # Environment variables configuration (ignored by git)
├── .gitignore         # Git ignore rule definitions
└── README.md          # Setup & documentation
```


