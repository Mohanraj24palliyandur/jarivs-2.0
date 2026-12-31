"""
Speech-to-text built on faster-whisper.

Improvements over the previous version
--------------------------------------
* ``listen_once`` accepts ``should_stop`` so the GUI can cancel a listen cycle
  immediately instead of waiting up to ``max_duration`` seconds.
* Resampling applies a box low-pass filter before interpolation.  Plain
  ``np.interp`` decimation aliases badly at 44.1 kHz and measurably hurts
  Whisper accuracy.
* The audio queue is per-instance and drained defensively, so a stale buffer
  from a previous utterance can never be transcribed twice.
* Device lookup failures degrade gracefully instead of crashing the app.
"""

from __future__ import annotations

import logging
import queue
import time
from typing import Callable, Dict, List, Optional

import numpy as np
import sounddevice as sd

from config.settings import WHISPER_COMPUTE_TYPE, WHISPER_DEVICE, WHISPER_MODEL

logger = logging.getLogger("JARVIS.STT")

TARGET_SAMPLE_RATE = 16000


class JarvisSTT:
    """Robust Speech-to-Text engine powered by faster-whisper."""

    def __init__(
        self,
        model_size: str = WHISPER_MODEL,
        device: str = WHISPER_DEVICE,
        compute_type: str = WHISPER_COMPUTE_TYPE,
        language: Optional[str] = "en",
    ):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self._model = None  # Lazily loaded so the GUI starts instantly.
        self.target_sr = TARGET_SAMPLE_RATE

    # ------------------------------------------------------------------ #
    # Model / devices
    # ------------------------------------------------------------------ #
    @property
    def model(self):
        """Load the Whisper model on first use."""
        if self._model is None:
            from faster_whisper import WhisperModel

            logger.info("Loading Whisper model %r (device=%s, compute=%s)", self.model_size, self.device, self.compute_type)
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )
            logger.info("Whisper model ready.")
        return self._model

    @staticmethod
    def get_input_devices() -> List[Dict]:
        """Return every usable microphone input device."""
        devices: List[Dict] = []
        try:
            for index, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) > 0:
                    devices.append(
                        {
                            "id": index,
                            "name": dev.get("name", f"Device {index}"),
                            "channels": dev.get("max_input_channels", 1),
                            "default_sr": int(dev.get("default_samplerate", 44100) or 44100),
                        }
                    )
        except Exception as exc:  # noqa: BLE001 - PortAudio may be unavailable
            logger.error("Error querying audio devices: %s", exc)
        return devices

    @staticmethod
    def get_default_input_device() -> Optional[int]:
        """Return the index of the system default input device, if any."""
        try:
            info = sd.query_devices(kind="input")
            return sd.default.device[0] if sd.default.device else info.get("index")
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------ #
    # Audio helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _downmix(audio: np.ndarray) -> np.ndarray:
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        return audio.astype(np.float32, copy=False)

    def resample(self, audio: np.ndarray, orig_sr: int) -> np.ndarray:
        """Convert to mono 16 kHz with a simple anti-aliasing pre-filter."""
        audio = self._downmix(audio)

        if orig_sr == self.target_sr or audio.size == 0:
            return audio

        # Box filter over roughly one target sample period suppresses aliasing
        # before interpolation.
        window = max(1, int(round(orig_sr / self.target_sr)))
        if window > 1 and audio.size > window:
            kernel = np.ones(window, dtype=np.float32) / window
            audio = np.convolve(audio, kernel, mode="same").astype(np.float32)

        target_len = int(round(audio.size * (self.target_sr / orig_sr)))
        if target_len < 2:
            return np.zeros(0, dtype=np.float32)

        resampled = np.interp(
            np.linspace(0, audio.size - 1, target_len, dtype=np.float64),
            np.arange(audio.size, dtype=np.float64),
            audio,
        )
        return resampled.astype(np.float32)

    # Kept for backwards compatibility with any external callers.
    def _resample_and_downmix(self, audio: np.ndarray, orig_sr: int) -> np.ndarray:
        return self.resample(audio, orig_sr)

    # ------------------------------------------------------------------ #
    # Recording
    # ------------------------------------------------------------------ #
    def listen_once(
        self,
        device_id: Optional[int] = None,
        silence_timeout: float = 0.85,
        max_duration: float = 8.0,
        energy_threshold: Optional[float] = None,
        on_speech_start: Optional[Callable[[], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> str:
        """Record one utterance and transcribe it. Returns '' when nothing was heard."""
        audio_queue: "queue.Queue[np.ndarray]" = queue.Queue()

        def callback(indata, frames, time_info, status):
            if status:
                logger.debug("Audio status: %s", status)
            audio_queue.put(indata.copy())

        try:
            if device_id is not None:
                dev_info = sd.query_devices(device_id)
            else:
                dev_info = sd.query_devices(kind="input")
            hw_sr = int(dev_info.get("default_samplerate", 44100) or 44100)
            hw_channels = min(2, int(dev_info.get("max_input_channels", 1) or 1))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Falling back to default audio spec: %s", exc)
            hw_sr, hw_channels = 44100, 1

        block_size = max(256, int(hw_sr * 0.05))
        recorded: List[np.ndarray] = []
        speech_started = False
        silence_start: Optional[float] = None

        try:
            with sd.InputStream(
                device=device_id,
                samplerate=hw_sr,
                channels=hw_channels,
                dtype="float32",
                blocksize=block_size,
                callback=callback,
            ):
                # --- Ambient noise calibration ---------------------------------
                calib: List[np.ndarray] = []
                calibrated_by = time.monotonic() + 0.2
                while time.monotonic() < calibrated_by:
                    try:
                        calib.append(audio_queue.get(timeout=0.08))
                    except queue.Empty:
                        pass

                if calib:
                    ambient = float(np.mean([np.sqrt(np.mean(c**2)) for c in calib]))
                    threshold = energy_threshold or max(ambient * 2.0, 0.012)
                else:
                    threshold = energy_threshold or 0.015
                logger.debug("Speech threshold: %.4f", threshold)

                # --- Capture ---------------------------------------------------
                listen_start = time.monotonic()
                while time.monotonic() - listen_start < max_duration:
                    if should_stop and should_stop():
                        logger.debug("Listen cancelled by caller.")
                        break

                    try:
                        chunk = audio_queue.get(timeout=0.08)
                    except queue.Empty:
                        continue

                    energy = float(np.sqrt(np.mean(chunk**2)))
                    if energy > threshold:
                        if not speech_started:
                            speech_started = True
                            if on_speech_start:
                                try:
                                    on_speech_start()
                                except Exception:  # noqa: BLE001
                                    logger.exception("on_speech_start callback failed")
                        silence_start = None
                        recorded.append(chunk)
                    elif speech_started:
                        recorded.append(chunk)
                        if silence_start is None:
                            silence_start = time.monotonic()
                        elif time.monotonic() - silence_start > silence_timeout:
                            break
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            logger.error("Microphone input error: %s", message)
            if "Undefined external error" in message or "-2147467259" in message:
                raise PermissionError(
                    "Windows is blocking microphone access. "
                    "Enable it in Settings > Privacy & security > Microphone."
                ) from exc
            raise

        if not recorded or not speech_started:
            return ""

        audio = self.resample(np.concatenate(recorded, axis=0), hw_sr)
        if audio.size < int(0.2 * self.target_sr):
            logger.debug("Utterance too short to transcribe.")
            return ""

        segments, _info = self.model.transcribe(
            audio,
            beam_size=1,
            language=self.language,
            temperature=0.0,
            vad_filter=True,
            condition_on_previous_text=False,  # prevents hallucination loops
        )
        return " ".join(segment.text for segment in segments).strip()
