# jarivs-2.0

## J.A.R.V.I.S. — Personal AI Desktop Agent

> A private, offline-first AI assistant for Windows.
> Local model, local memory, no API keys, no cloud bills.

Built for **Mohan** and running on Windows with local Ollama inference.

---

## What it does

| Capability | How |
|---|---|
| **Local brain** | `qwen2.5:3b` via Ollama, background pre-warming, scoped tool selection, streaming replies |
| **Fast-path router** | Deterministic `<50ms` execution for direct desktop commands, routines, tasks, and hardware controls |
| **Voice input** | `faster-whisper` (base, int8) with ambient-noise calibration and VAD |
| **Voice output** | `edge-tts` neural voices (`en-IN-PrabhatNeural`, `ta-IN-ValluvarNeural`) with an offline SAPI fallback |
| **Memory** | SQLite + FTS5 full-text search — facts, tasks, reminders, and routines survive restarts |
| **Tool use** | 30 tools: apps, browsers, YouTube, volume/brightness/media, screenshots, windows, clipboard, file search & organization, tasks, timed reminders, workflow routines, LeetCode auto-solver, Python sandbox, memory |
| **Interface** | PySide6 dark command center with system tray, due-reminder alerts, plus terminal voice and text modes |

The agent runs a **ReAct loop**: it reasons, calls a tool, reads the result, then
answers — and it is instructed never to claim an action it did not verify.

---

## Quick start

```powershell
cd D:\jarvis
pip install -r requirements.txt
python main.py --doctor      # verify the environment
python main.py --gui         # launch the desktop app
```

Other entry points:

```powershell
python main.py               # numbered launcher menu
python main.py --voice       # hands-free terminal loop
python main.py --text        # fast terminal chat
python main.py --doctor      # environment self-check
python main.py --version
```

Or double-click `start_jarvis_gui.bat` / `start_jarvis_terminal.bat`.

### Requirements

* Windows 10/11
* Python 3.9+ (developed on 3.13)
* ~4 GB free disk for the model and Whisper weights
* A working microphone (optional — text mode needs none)

`--doctor` reports anything missing: packages, Ollama, models, microphones,
audio output, and whether the data directory is writable.

---

## Project layout

```text
D:\jarvis\
├── main.py                  # CLI entry point (gui / voice / text / doctor)
├── config/
│   └── settings.py          # all paths + tunables, env-overridable
├── core/
│   ├── brain.py             # Ollama client: streaming, tool calls, warmup, auto-start
│   ├── agent.py             # Hybrid fast-router + multi-step ReAct loop
│   ├── fast_router.py       # <50ms deterministic command dispatcher
│   ├── conversation.py      # sliding window, memory recall, persistence
│   ├── doctor.py            # environment self-check
│   ├── logging_setup.py     # rotating file + console logging
│   ├── optimizer.py         # cache pruning, SQLite VACUUM
│   ├── autostart.py         # Start-on-boot shortcut
│   ├── memory/
│   │   ├── db.py            # schema (history, FTS5 memories, tasks, reminders, routines)
│   │   └── memory_manager.py# facts, history, FTS5 search
│   ├── tools/
│   │   ├── registry.py          # 30 tool schemas + scoped query selector
│   │   ├── system_tools.py      # apps, URLs, processes, telemetry, Python
│   │   ├── desktop_tools.py     # volume, brightness, media, windows, clipboard, files
│   │   ├── productivity_tools.py# tasks, timed reminders, multi-step routines
│   │   ├── web_tools.py         # DuckDuckGo search + news
│   │   ├── file_tools.py        # read/write/list with a path guard
│   │   ├── memory_tools.py      # remember / recall / forget / list
│   │   └── leetcode_tools.py    # daily challenge + editor automation
│   └── voice/
│       ├── stt.py           # Whisper capture with cancellation
│       ├── tts.py           # neural TTS + speech sanitiser
│       └── pipeline.py      # terminal voice loop
├── ui/
│   └── app.py               # PySide6 command center
├── tests/                   # pytest suite + dependency-free runner
├── legacy/                  # superseded prototype (not imported)
├── docs/
│   └── CODE_REVIEW.md       # audit findings and recommendations
└── data/                    # database, audio cache, logs (git-ignored)
```

---

## Configuration

Every setting has a sensible default and can be overridden by an environment
variable or a `.env` file in the project root — no code edits required.

```ini
# .env  (optional)
JARVIS_MODEL=qwen2.5:3b
JARVIS_VOICE=en-IN-PrabhatNeural
JARVIS_WHISPER_MODEL=base
JARVIS_BROWSER=edge
JARVIS_LOG_LEVEL=INFO
JARVIS_MAX_ITERATIONS=4

# Restrict what the file tools may touch (empty or * = no limit)
JARVIS_ALLOWED_ROOTS=D:\jarvis;D:\Documents

# Move data elsewhere (database, audio cache, logs)
JARVIS_DATA_DIR=D:\jarvis-data
```

`JARVIS_HOME` relocates the whole project; the app no longer assumes `D:\jarvis`.

### Safety switches

| Variable | Default | Effect |
|---|---|---|
| `JARVIS_ALLOWED_ROOTS` | `*` | Filesystem roots the file tools may read or write |
| `JARVIS_PROTECTED_PATHS` | `C:\Windows;C:\Program Files;...` | Never written to |
| `JARVIS_BLOCKED_EXES` | `regedit.exe,diskpart.exe,...` | Never launched or killed |
| `JARVIS_CONFIRM_DESTRUCTIVE` | `0` | Reserved for confirmation prompts |

---

## Voice

* **Microphone picker** in the header — laptop array, Bluetooth earbuds, etc.
* **Barge-in** — start speaking and JARVIS stops talking.
* **Stop button** cancels the current turn and silences speech.
* If Windows blocks the microphone, a banner links straight to the privacy page.

---

## Memory

Three layers:

1. **Session window** — the last 8 turns, in memory.
2. **Conversation history** — every turn in SQLite, searchable.
3. **Long-term facts** — stored by `remember_fact` or by saying
   *"remember that …"*. Recalled automatically and injected into the prompt.

```text
You: remember that my exam is on Friday
You: what do you know about my schedule?
```

---

## Testing

```powershell
python tests\run_tests.py        # works without pytest installed
python -m pytest tests           # if pytest is available
```

The suite covers the agent loop (tool calls, malformed arguments, truncation),
memory (FTS safety, session isolation, connection-leak regression), the file
path guard, speech sanitisation, and every tool schema.

Manual smoke tests (need a running model / a display):

```powershell
python tests\_e2e_smoke.py       # real model + real tool call
python tests\_gui_smoke.py       # builds the window offscreen
```

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Cannot connect to Ollama" | `python main.py --doctor`; the bundled `bin\ollama\ollama.exe` is auto-started |
| "model not installed" | `ollama pull qwen2.5:3b` |
| No reply at all | `JARVIS_LOG_LEVEL=DEBUG` then check `data\logs\jarvis.log` |
| Microphone silent | Windows Settings → Privacy → Microphone; pick the right device in the header |
| Robot voice | edge-tts could not reach the network, so the offline SAPI voice was used |
| GUI will not start | `pip install PySide6`; check `data\logs\jarvis.log` |

---

## Notes

* `legacy/` holds the original Tkinter + Vosk prototype. **Nothing imports it.**
* `data/` (database, audio cache, logs) and `bin/ollama/` are git-ignored.
* See [`docs/CODE_REVIEW.md`](docs/CODE_REVIEW.md) for the audit that produced
  this version.
