"""
Terminal voice pipeline: microphone -> Whisper -> agent -> neural TTS.

The loops now cooperate with graceful shutdown (``Ctrl+C`` closes the
microphone immediately) and never speak tool diagnostics or markdown noise.
"""

from __future__ import annotations

import logging
import re
from typing import Callable, Iterable, Optional

from config.settings import DEFAULT_VOICE, WHISPER_MODEL
from core.agent import JarvisAgent
from core.brain import JarvisBrain
from core.voice.stt import JarvisSTT
from core.voice.tts import JarvisTTS, sanitize_for_speech

logger = logging.getLogger("JARVIS.VoicePipeline")

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_EXIT_PHRASES = {"exit", "quit", "stop listening", "go to sleep", "goodbye", "shut down"}


class VoicePipeline:
    """Continuous hands-free conversation loop with full agent capabilities."""

    def __init__(
        self,
        voice: str = DEFAULT_VOICE,
        model_size: str = WHISPER_MODEL,
        brain: Optional[JarvisBrain] = None,
    ):
        self.brain = brain or JarvisBrain()
        self.agent = JarvisAgent(brain=self.brain)
        self.tts = JarvisTTS(voice=voice)
        self.stt = JarvisSTT(model_size=model_size)
        self.running = False

    def set_voice(self, voice_name: str) -> None:
        """Switch between voices (e.g. en-IN-PrabhatNeural, ta-IN-ValluvarNeural)."""
        self.tts.set_voice(voice_name)

    # ------------------------------------------------------------------ #
    # Streaming speech
    # ------------------------------------------------------------------ #
    @staticmethod
    def _is_diagnostic(text: str) -> bool:
        head = text.lstrip()
        return head.startswith("[Action:") or head.startswith("[Result:")

    def speak_stream(self, text_stream: Iterable[str], echo: bool = True) -> str:
        """Print and speak a token stream, sentence by sentence for low latency."""
        buffer = ""
        spoken_all: list[str] = []

        for token in text_stream:
            if not self.running:
                break

            if echo:
                print(token, end="", flush=True)

            if self._is_diagnostic(token):
                continue

            buffer += token
            spoken_all.append(token)

            # Emit complete sentences as soon as they are available.
            sentences = _SENTENCE_END.split(buffer)
            if len(sentences) > 1:
                for sentence in sentences[:-1]:
                    spoken = sanitize_for_speech(sentence)
                    if spoken:
                        self.tts.speak(spoken, block=True)
                buffer = sentences[-1]

        if buffer.strip() and self.running:
            spoken = sanitize_for_speech(buffer)
            if spoken:
                self.tts.speak(spoken, block=True)

        return "".join(spoken_all).strip()

    # ------------------------------------------------------------------ #
    # Main loop
    # ------------------------------------------------------------------ #
    def run_voice_loop(self, on_user_speech: Optional[Callable[[str], None]] = None) -> None:
        """Run the continuous voice conversation until the user exits."""
        self.running = True
        print("\n[+] JARVIS autonomous voice agent is active.")
        print(f"[*] Voice: {self.tts.voice} (Indian / Tamil optimised)")
        print("[*] Speak naturally. Say 'stop' or 'exit' to pause.\n")

        self.tts.speak("Systems operational. Standing by for your instructions, sir.", block=True)

        try:
            while self.running:
                print("\n[Listening...]")
                try:
                    user_text = self.stt.listen_once(
                        on_speech_start=self.tts.stop,
                        should_stop=lambda: not self.running,
                    )
                except PermissionError as exc:
                    print(f"[!] {exc}")
                    break

                if not user_text:
                    continue

                print(f"\nYou: {user_text}")
                if on_user_speech:
                    on_user_speech(user_text)

                if user_text.lower().strip(" .!?") in _EXIT_PHRASES:
                    self.tts.speak(
                        "Going on standby. Call me whenever you need assistance.", block=True
                    )
                    break

                print("JARVIS: ", end="", flush=True)
                self.speak_stream(self.agent.process_turn(user_text))
                print()

        except KeyboardInterrupt:
            print("\n[*] Voice loop stopped by user.")
        except Exception as exc:  # noqa: BLE001
            logger.exception("Voice loop crashed")
            print(f"\n[!] Voice loop error: {exc}")
        finally:
            self.running = False
            self.tts.stop()
            print("[*] Voice agent offline.")
