"""
Text-to-speech: edge-tts neural synthesis with a Windows SAPI fallback.

Fixes over the previous implementation
--------------------------------------
* **Sanitised speech.** Model replies often contain markdown, code fences, URLs
  and ``[Error: ...]`` diagnostics.  Those used to be read out loud character by
  character.  ``sanitize_for_speech`` strips them first.
* **Blocking fallback.** The offline PowerShell path was fire-and-forget, so
  ``speak(block=True)`` returned instantly and the microphone opened while
  JARVIS was still talking.  It now waits for playback to finish.
* **Thread safety.** pygame's mixer is a single global device; calls are now
  serialised with a re-entrant lock.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import subprocess
import threading
from pathlib import Path
from typing import Optional

import pygame

from config.settings import CACHE_DIR, DEFAULT_VOICE

logger = logging.getLogger("JARVIS.TTS")

__all__ = ["JarvisTTS", "DEFAULT_VOICE", "sanitize_for_speech", "AUDIO_CACHE_DIR"]

AUDIO_CACHE_DIR = CACHE_DIR
AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)

#: Anything longer than this is cut off before synthesis to bound latency.
MAX_SPEECH_CHARS = 1200

_CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_MD_HEADING = re.compile(r"^#{1,6}\s*", re.MULTILINE)
_MD_EMPHASIS = re.compile(r"(\*\*|__|\*|_)(.*?)\1")
_BULLET = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_SYSTEM_TAG = re.compile(r"\[(Action|Result|Error|Agent Error|Warn)[^\]]*\]", re.IGNORECASE)
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u2B00-\u2BFF]")
_MULTISPACE = re.compile(r"\s{2,}")


def sanitize_for_speech(text: str, max_chars: int = MAX_SPEECH_CHARS) -> str:
    """Turn a markdown/technical reply into something worth hearing.

    Returns an empty string when nothing speakable remains (for example a bare
    error banner), which callers should treat as "stay silent".
    """
    if not text:
        return ""

    cleaned = text
    cleaned = _CODE_FENCE.sub(" I have prepared the code on screen. ", cleaned)
    cleaned = _SYSTEM_TAG.sub(" ", cleaned)
    cleaned = _MD_LINK.sub(r"\1", cleaned)
    cleaned = _URL.sub(" the link on screen ", cleaned)
    cleaned = _INLINE_CODE.sub(r"\1", cleaned)
    cleaned = _MD_HEADING.sub("", cleaned)
    cleaned = _MD_EMPHASIS.sub(r"\2", cleaned)
    cleaned = _BULLET.sub("", cleaned)
    cleaned = _EMOJI.sub("", cleaned)
    cleaned = _MULTISPACE.sub(" ", cleaned).strip()

    # Nothing but punctuation left (e.g. the whole reply was "[Error: ...]").
    if not re.search(r"[A-Za-z0-9]", cleaned):
        return ""

    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0] + "... I have put the rest on screen."

    return cleaned


class JarvisTTS:
    """Neural TTS tailored for Indian and Tamil voices, with offline fallback."""

    def __init__(self, voice: str = DEFAULT_VOICE):
        self.voice = voice
        self.is_speaking = False
        self._lock = threading.RLock()
        self._mixer_ready = False
        self._init_mixer()

    # ------------------------------------------------------------------ #
    # Setup
    # ------------------------------------------------------------------ #
    def _init_mixer(self) -> None:
        if self._mixer_ready:
            return
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=24000, size=-16, channels=2, buffer=1024)
            self._mixer_ready = True
        except Exception as exc:  # noqa: BLE001 - audio device may be exclusive
            logger.error("Failed to initialise pygame mixer: %s", exc)

    def set_voice(self, voice_name: str) -> None:
        self.voice = voice_name
        logger.info("TTS voice switched to %s", voice_name)

    # ------------------------------------------------------------------ #
    # Interruption
    # ------------------------------------------------------------------ #
    def stop(self) -> None:
        """Immediately silence playback (barge-in support)."""
        with self._lock:
            try:
                if pygame.mixer.get_init() and pygame.mixer.music.get_busy():
                    pygame.mixer.music.stop()
            except Exception as exc:  # noqa: BLE001
                logger.error("Error stopping playback: %s", exc)
            finally:
                self.is_speaking = False

    # ------------------------------------------------------------------ #
    # Synthesis
    # ------------------------------------------------------------------ #
    async def _synthesize_edge(self, text: str, output_path: Path) -> bool:
        try:
            import edge_tts

            communicate = edge_tts.Communicate(text, self.voice)
            await communicate.save(str(output_path))
            return output_path.exists() and output_path.stat().st_size > 0
        except Exception as exc:  # noqa: BLE001 - network or voice name issue
            logger.warning("edge-tts synthesis failed: %s", exc)
            output_path.unlink(missing_ok=True)
            return False

    def _offline_fallback_speak(self, text: str) -> None:
        """Blocking fallback to the Windows SAPI voice."""
        safe = text.replace('"', "").replace("'", "").replace("`", "")
        if not safe.strip():
            return
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f'$s.Speak("{safe}");'
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("Offline TTS fallback failed: %s", exc)

    # ------------------------------------------------------------------ #
    # Playback
    # ------------------------------------------------------------------ #
    def speak(self, text: str, block: bool = True) -> bool:
        """Speak ``text``. Returns True when audio was played to completion."""
        spoken = sanitize_for_speech(text)
        if not spoken:
            logger.debug("Nothing to say after sanitising %r", text[:80])
            return False

        text_hash = hashlib.sha256(f"{self.voice}_{spoken}".encode("utf-8")).hexdigest()[:32]
        cache_file = AUDIO_CACHE_DIR / f"{text_hash}.mp3"

        if not cache_file.exists():
            loop = asyncio.new_event_loop()
            try:
                success = loop.run_until_complete(self._synthesize_edge(spoken, cache_file))
            finally:
                loop.close()

            if not success:
                logger.info("Falling back to offline Windows TTS.")
                if block:
                    self._offline_fallback_speak(spoken)
                else:
                    threading.Thread(
                        target=self._offline_fallback_speak, args=(spoken,), daemon=True
                    ).start()
                return True

        return self._play_file(cache_file, block=block)

    def _play_file(self, file_path: Path, block: bool = True) -> bool:
        with self._lock:
            self._init_mixer()
            if not self._mixer_ready:
                return False
            try:
                self.stop()
                pygame.mixer.music.load(str(file_path))
                pygame.mixer.music.play()
                self.is_speaking = True
            except Exception as exc:  # noqa: BLE001
                logger.error("Playback error for %s: %s", file_path, exc)
                self.is_speaking = False
                return False

        if not block:
            return True

        clock = pygame.time.Clock()
        while True:
            with self._lock:
                if not self.is_speaking or not pygame.mixer.music.get_busy():
                    self.is_speaking = False
                    break
            clock.tick(20)
        return True
