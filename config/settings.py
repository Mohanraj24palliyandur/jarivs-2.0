"""
Central configuration for J.A.R.V.I.S.

Every path is derived from ``BASE_DIR`` so the project can be moved, cloned, or
installed anywhere instead of being pinned to one fixed drive.  Each value can
be overridden through an environment variable (or a ``.env`` file) without
editing this module, which keeps machine-specific tweaks out of version control.

Precedence: environment variable -> default in this file.
"""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------- #
# Core paths
# --------------------------------------------------------------------------- #

#: Project root. Override with ``JARVIS_HOME`` when running from elsewhere.
BASE_DIR: Path = Path(os.getenv("JARVIS_HOME", Path(__file__).resolve().parent.parent)).resolve()

# Load .env *after* BASE_DIR is known but before any other setting is read, so a
# .env file can supply everything except JARVIS_HOME itself.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:  # python-dotenv is optional
    pass

DATA_DIR: Path = Path(os.getenv("JARVIS_DATA_DIR", BASE_DIR / "data")).resolve()
CACHE_DIR: Path = DATA_DIR / "audio_cache"
LOG_DIR: Path = DATA_DIR / "logs"
DB_PATH: Path = Path(os.getenv("JARVIS_DB_PATH", DATA_DIR / "jarvis_memory.db")).resolve()

#: Bundled Ollama binary (used to auto-start the daemon when it is not running).
OLLAMA_EXE: Path = Path(os.getenv("JARVIS_OLLAMA_EXE", BASE_DIR / "bin" / "ollama" / "ollama.exe")).resolve()

# Create the runtime directories eagerly, but never let an unwritable location
# prevent the assistant from starting — `--doctor` reports it instead.
for _directory in (DATA_DIR, CACHE_DIR, LOG_DIR, DB_PATH.parent):
    try:
        _directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #

LOG_LEVEL: str = os.getenv("JARVIS_LOG_LEVEL", "INFO").upper()
LOG_FILE: Path = LOG_DIR / "jarvis.log"
LOG_MAX_BYTES: int = int(os.getenv("JARVIS_LOG_MAX_BYTES", str(2 * 1024 * 1024)))
LOG_BACKUP_COUNT: int = int(os.getenv("JARVIS_LOG_BACKUPS", "3"))


# --------------------------------------------------------------------------- #
# Ollama / Brain
# --------------------------------------------------------------------------- #

OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL: str = os.getenv("JARVIS_MODEL", "qwen2.5:3b")
EMBEDDING_MODEL: str = os.getenv("JARVIS_EMBED_MODEL", "nomic-embed-text")

#: How long Ollama keeps the model resident between requests (frees VRAM/RAM).
MODEL_KEEP_ALIVE: str = os.getenv("JARVIS_KEEP_ALIVE", "30m")
TEMPERATURE: float = float(os.getenv("JARVIS_TEMPERATURE", "0.7"))
OLLAMA_NUM_CTX: int = int(os.getenv("JARVIS_NUM_CTX", "2048"))
BRAIN_CONNECT_TIMEOUT: float = float(os.getenv("JARVIS_CONNECT_TIMEOUT", "5"))
BRAIN_READ_TIMEOUT: float = float(os.getenv("JARVIS_READ_TIMEOUT", "120"))


# --------------------------------------------------------------------------- #
# Agent
# --------------------------------------------------------------------------- #

#: Maximum tool-call rounds per user turn before JARVIS is forced to answer.
AGENT_MAX_ITERATIONS: int = int(os.getenv("JARVIS_MAX_ITERATIONS", "4"))

#: Tool output is truncated to this many characters before being fed back in.
MAX_TOOL_RESULT_CHARS: int = int(os.getenv("JARVIS_MAX_TOOL_RESULT", "4000"))


# --------------------------------------------------------------------------- #
# Voice
# --------------------------------------------------------------------------- #

DEFAULT_VOICE: str = os.getenv("JARVIS_VOICE", "en-IN-PrabhatNeural")
WHISPER_MODEL: str = os.getenv("JARVIS_WHISPER_MODEL", "base")
WHISPER_DEVICE: str = os.getenv("JARVIS_WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE: str = os.getenv("JARVIS_WHISPER_COMPUTE", "int8")
STT_LANGUAGE: str = os.getenv("JARVIS_STT_LANGUAGE", "en")

TTS_CACHE_MAX_MB: int = int(os.getenv("JARVIS_TTS_CACHE_MB", "100"))
TTS_CACHE_MAX_AGE_DAYS: int = int(os.getenv("JARVIS_TTS_CACHE_DAYS", "7"))


# --------------------------------------------------------------------------- #
# Safety
# --------------------------------------------------------------------------- #

#: Filesystem roots the file tools may touch. An empty tuple means "no limit".
#: Set ``JARVIS_ALLOWED_ROOTS="D:/projects/jarvis;D:/Documents"`` to restrict JARVIS.
_raw_file_roots = os.getenv("JARVIS_ALLOWED_ROOTS", "*").strip()
ALLOWED_FILE_ROOTS: tuple[Path, ...] = (
    ()
    if _raw_file_roots in ("", "*")
    else tuple(
        Path(part).expanduser().resolve()
        for part in _raw_file_roots.split(os.pathsep)
        if part.strip()
    )
)

#: Directories JARVIS will never write into, even with unrestricted roots.
PROTECTED_WRITE_PREFIXES: tuple[str, ...] = tuple(
    prefix.strip().lower()
    for prefix in os.getenv(
        "JARVIS_PROTECTED_PATHS",
        r"C:\Windows;C:\Program Files;C:\Program Files (x86);C:\ProgramData",
    ).split(";")
    if prefix.strip()
)

#: Commands that may never be launched through the system tools.
BLOCKED_EXECUTABLES: frozenset[str] = frozenset(
    name.strip().lower()
    for name in os.getenv(
        "JARVIS_BLOCKED_EXES",
        "format.com,diskpart.exe,regedit.exe,shutdown.exe,bcdedit.exe",
    ).split(",")
    if name.strip()
)

#: Ask for confirmation before destructive actions (close app / close tabs).
CONFIRM_DESTRUCTIVE_ACTIONS: bool = os.getenv("JARVIS_CONFIRM_DESTRUCTIVE", "0") == "1"

BROWSER_DEFAULT: str = os.getenv("JARVIS_BROWSER", "edge")


# --------------------------------------------------------------------------- #
# Persona & System Prompt
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT = """You are JARVIS, Mohan's personal desktop AI assistant: calm, concise (1-3 sentences), courteous, and English-only.

RULES:
1. NEVER claim or pretend you opened, closed, saved, ran, or modified anything unless a tool returned success in this turn.
2. Call the exact tool for actions: `open_application`, `play_music_or_video`, `close_browser_tabs`, `close_application`, `get_system_status`, `solve_and_submit_leetcode`, `get_leetcode_daily_challenge`, `run_python_code`, `search_web`, `search_news`, `remember_fact`, `recall_memory`, `forget_fact`, `list_memories`, `control_volume`, `set_brightness`, `media_control`, `take_screenshot`, `manage_window`, `manage_clipboard`, `find_files`, `organize_folder`, `lock_screen`, `manage_tasks`, `manage_reminders`, `manage_routines`, `run_full_optimization`.
3. NEVER invent live time, date, battery, CPU/RAM, news, or recalled memories. If a tool fails or is missing, state honestly what happened."""
