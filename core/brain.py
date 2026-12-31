"""
Local LLM client for the Ollama daemon.

Responsibilities
----------------
* Auto-start the bundled ``ollama.exe`` when the daemon is not listening.
* Stream chat completions for plain conversation.
* Issue a single non-streaming chat request that may return tool calls, which is
  what the ReAct agent needs.
* Translate transport failures into messages a human can act on.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from typing import Any, Dict, Generator, List, Optional

import requests

from config.settings import (
    BRAIN_CONNECT_TIMEOUT,
    BRAIN_READ_TIMEOUT,
    DEFAULT_MODEL,
    MODEL_KEEP_ALIVE,
    OLLAMA_BASE_URL,
    OLLAMA_EXE,
    OLLAMA_NUM_CTX,
    SYSTEM_PROMPT,
    TEMPERATURE,
)

logger = logging.getLogger("JARVIS.Brain")

#: Cache a successful health probe for this many seconds to avoid a round-trip
#: before every single request.
_HEALTH_TTL = 5.0

_START_SCRIPT = (
    "Set-Location -LiteralPath '{exe_dir}'; Start-Process -FilePath '{exe}' "
    "-ArgumentList 'serve' -WindowStyle Hidden"
)


class BrainError(RuntimeError):
    """Raised when the local model cannot be reached or returns garbage."""


class JarvisBrain:
    """Manages local LLM inference through Ollama with auto-start and streaming."""

    def __init__(
        self,
        base_url: str = OLLAMA_BASE_URL,
        default_model: str = DEFAULT_MODEL,
        autostart: bool = True,
    ):
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.system_prompt = SYSTEM_PROMPT
        self.autostart = autostart
        self._healthy_until = 0.0
        self._start_lock = threading.Lock()

        if autostart:
            self.ensure_service_running()

    # ------------------------------------------------------------------ #
    # Health / lifecycle
    # ------------------------------------------------------------------ #
    def is_healthy(self, force: bool = False, timeout: float = 0.5) -> bool:
        """Check whether the Ollama daemon answers on its HTTP API."""
        now = time.monotonic()
        if not force and now < self._healthy_until:
            return True

        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=timeout)
            ok = response.status_code == 200
        except requests.RequestException:
            ok = False

        self._healthy_until = now + _HEALTH_TTL if ok else 0.0
        return ok

    def ensure_service_running(
        self,
        wait_seconds: float = 30.0,
        should_stop: Optional[Any] = None,
    ) -> bool:
        """Start the bundled Ollama daemon if it is not already listening.

        A cold start loads model metadata and can take well over ten seconds on
        a laptop, so the default budget is generous.
        """
        if self.is_healthy(force=True):
            return True

        if not OLLAMA_EXE.exists():
            logger.warning("Ollama is offline and no bundled binary exists at %s", OLLAMA_EXE)
            return False

        with self._start_lock:
            # Another thread may have started it while we waited for the lock.
            if self.is_healthy(force=True):
                return True

            logger.info("Ollama offline – launching %s", OLLAMA_EXE)
            try:
                subprocess.Popen(
                    [str(OLLAMA_EXE), "serve"],
                    cwd=str(OLLAMA_EXE.parent),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as exc:
                logger.error("Could not launch Ollama: %s", exc)
                return False

            deadline = time.monotonic() + wait_seconds
            while time.monotonic() < deadline:
                if should_stop and should_stop():
                    return False
                time.sleep(0.25)
                if should_stop and should_stop():
                    return False
                if self.is_healthy(force=True, timeout=0.5):
                    logger.info("Ollama daemon is ready.")
                    return True

        logger.error("Ollama did not become ready within %.0fs.", wait_seconds)
        return False

    def warmup_model(self) -> bool:
        """Ask Ollama to load the active model into memory so the first turn is fast."""
        if not self.is_healthy(force=False, timeout=0.5):
            return False
        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.resolve_model(),
                    "prompt": "",
                    "stream": False,
                    "keep_alive": MODEL_KEEP_ALIVE,
                },
                timeout=(BRAIN_CONNECT_TIMEOUT, 30),
            )
            return response.status_code == 200
        except requests.RequestException:
            return False

    # ------------------------------------------------------------------ #
    # Discovery
    # ------------------------------------------------------------------ #
    def get_installed_models(self) -> List[str]:
        """Return the names of locally downloaded models."""
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=5)
            response.raise_for_status()
            payload = response.json()
            return [m.get("name", "") for m in payload.get("models", []) if m.get("name")]
        except (requests.RequestException, ValueError) as exc:
            logger.error("Error fetching models: %s", exc)
            return []

    def resolve_model(self, requested: Optional[str] = None) -> str:
        """Pick a usable model, falling back to whatever is actually installed."""
        if requested:
            return requested

        installed = self.get_installed_models()
        if not installed:
            return self.default_model

        if self.default_model in installed:
            return self.default_model

        # Tolerate tag drift, e.g. configured "qwen2.5:3b" vs installed "qwen2.5:3b-instruct".
        base = self.default_model.split(":")[0]
        for name in installed:
            if name == base or name.startswith(base):
                logger.warning(
                    "Configured model %r not installed; using %r instead.",
                    self.default_model,
                    name,
                )
                return name

        logger.warning(
            "Configured model %r not installed; falling back to %r.",
            self.default_model,
            installed[0],
        )
        return installed[0]

    # ------------------------------------------------------------------ #
    # Chat
    # ------------------------------------------------------------------ #
    def _payload(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str],
        stream: bool,
        temperature: float,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": model or self.resolve_model(),
            "messages": messages,
            "stream": stream,
            "keep_alive": MODEL_KEEP_ALIVE,
            "options": {"temperature": temperature, "num_ctx": OLLAMA_NUM_CTX},
        }
        if tools:
            payload["tools"] = tools
        return payload

    def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = TEMPERATURE,
    ) -> Dict[str, Any]:
        """One non-streaming chat round-trip; may contain ``tool_calls``."""
        if not self.is_healthy():
            self.ensure_service_running()

        payload = self._payload(messages, model, stream=False, temperature=temperature, tools=tools)

        try:
            response = requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=(BRAIN_CONNECT_TIMEOUT, BRAIN_READ_TIMEOUT),
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.ConnectionError as exc:
            raise BrainError(
                "Cannot connect to Ollama. Ensure the service is running (`ollama serve`)."
            ) from exc
        except requests.exceptions.Timeout as exc:
            raise BrainError("Ollama timed out while generating a response.") from exc
        except requests.exceptions.HTTPError as exc:
            detail = ""
            try:
                detail = response.json().get("error", "")
            except ValueError:
                detail = response.text[:200]
            raise BrainError(f"Ollama rejected the request: {detail or exc}") from exc
        except ValueError as exc:
            raise BrainError(f"Ollama returned malformed JSON: {exc}") from exc

    def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        temperature: float = TEMPERATURE,
    ) -> Generator[str, None, None]:
        """Stream response tokens from Ollama, yielding chunks as they arrive."""
        if not self.is_healthy():
            self.ensure_service_running()

        payload = self._payload(messages, model, stream=True, temperature=temperature)

        try:
            with requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                stream=True,
                timeout=(BRAIN_CONNECT_TIMEOUT, BRAIN_READ_TIMEOUT),
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except ValueError:
                        logger.warning("Skipping malformed stream line: %r", line[:120])
                        continue

                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        yield content
                    if chunk.get("done", False):
                        break
        except requests.exceptions.ConnectionError:
            yield "\n[Error: Cannot connect to Ollama. Please ensure the Ollama service is running.]"
        except requests.exceptions.Timeout:
            yield "\n[Error: Ollama took too long to respond.]"
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Streaming error: %s", exc)
            yield f"\n[Error communicating with brain: {exc}]"

    def ask(self, prompt: str, history: Optional[List[Dict[str, Any]]] = None) -> str:
        """Convenience wrapper for a single synchronous answer."""
        messages: List[Dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": prompt})

        return "".join(self.stream_chat(messages)).strip()
