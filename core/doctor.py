"""
Environment self-check (`python main.py --doctor`).

Reports, in one screen, everything that commonly breaks a fresh install:
missing packages, an offline Ollama daemon, a missing model, no microphone, no
audio output device, and an unwritable data directory.
"""

from __future__ import annotations

import importlib
import os
import platform
import shutil
import sys
from typing import Callable, List, Tuple

from config.settings import (
    BASE_DIR,
    CACHE_DIR,
    DATA_DIR,
    DB_PATH,
    DEFAULT_MODEL,
    DEFAULT_VOICE,
    OLLAMA_BASE_URL,
    OLLAMA_EXE,
    WHISPER_MODEL,
)

OK = "OK"
WARN = "WARN"
FAIL = "FAIL"

#: package name -> pip requirement
REQUIRED_PACKAGES = {
    "requests": "requests",
    "psutil": "psutil",
    "numpy": "numpy",
    "sounddevice": "sounddevice",
    "faster_whisper": "faster-whisper",
    "edge_tts": "edge-tts",
    "pygame": "pygame",
    "PySide6": "PySide6",
    "ddgs": "ddgs",
}

OPTIONAL_PACKAGES = {
    "pyautogui": "pyautogui",
    "pyperclip": "pyperclip",
}


def _result(status: str, label: str, detail: str = "") -> Tuple[str, str, str]:
    return status, label, detail


def _check_python() -> Tuple[str, str, str]:
    version = ".".join(str(part) for part in sys.version_info[:3])
    status = OK if sys.version_info >= (3, 9) else FAIL
    return _result(status, "Python version", f"{version} ({platform.machine()})")


def _check_packages() -> List[Tuple[str, str, str]]:
    report = []
    for module, requirement in REQUIRED_PACKAGES.items():
        try:
            importlib.import_module(module)
            report.append(_result(OK, f"package: {requirement}", "installed"))
        except Exception as exc:  # noqa: BLE001
            report.append(_result(FAIL, f"package: {requirement}", f"missing ({exc})"))

    for module, requirement in OPTIONAL_PACKAGES.items():
        try:
            importlib.import_module(module)
            report.append(_result(OK, f"package: {requirement} (optional)", "installed"))
        except Exception:  # noqa: BLE001
            report.append(_result(WARN, f"package: {requirement} (optional)", "not installed"))

    return report


def _check_paths() -> List[Tuple[str, str, str]]:
    report = [_result(OK, "Project root", str(BASE_DIR))]

    for label, path in (("Data directory", DATA_DIR), ("Audio cache", CACHE_DIR)):
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            report.append(_result(OK, label, str(path)))
        except OSError as exc:
            report.append(_result(FAIL, label, f"{path} not writable ({exc})"))

    if DB_PATH.exists():
        size_kb = DB_PATH.stat().st_size / 1024
        report.append(_result(OK, "Memory database", f"{DB_PATH} ({size_kb:.0f} KB)"))
    else:
        report.append(_result(WARN, "Memory database", f"{DB_PATH} will be created on first use"))

    return report


def _check_ollama() -> List[Tuple[str, str, str]]:
    report = []
    try:
        from core.brain import JarvisBrain

        brain = JarvisBrain(autostart=False)
        healthy = brain.is_healthy(force=True)
        if healthy:
            report.append(_result(OK, "Ollama daemon", OLLAMA_BASE_URL))
            models = brain.get_installed_models()
            if models:
                report.append(_result(OK, "Installed models", ", ".join(models[:6])))
                chosen = brain.resolve_model()
                status = OK if chosen == DEFAULT_MODEL else WARN
                report.append(_result(status, f"Configured model '{DEFAULT_MODEL}'", f"using '{chosen}'"))
            else:
                report.append(
                    _result(FAIL, "Installed models", "none – run: ollama pull " + DEFAULT_MODEL)
                )
        else:
            hint = f"binary present at {OLLAMA_EXE}" if OLLAMA_EXE.exists() else "no bundled binary"
            report.append(_result(FAIL, "Ollama daemon", f"unreachable at {OLLAMA_BASE_URL} ({hint})"))
    except Exception as exc:  # noqa: BLE001
        report.append(_result(FAIL, "Ollama daemon", f"check failed: {exc}"))
    return report


def _check_audio() -> List[Tuple[str, str, str]]:
    report = []
    try:
        from core.voice.stt import JarvisSTT

        devices = JarvisSTT.get_input_devices()
        if devices:
            report.append(_result(OK, "Microphones", f"{len(devices)} input device(s) found"))
        else:
            report.append(_result(FAIL, "Microphones", "no input device detected"))
    except Exception as exc:  # noqa: BLE001
        report.append(_result(FAIL, "Microphones", f"PortAudio error: {exc}"))

    try:
        import pygame

        pygame.mixer.init(frequency=24000, size=-16, channels=2, buffer=1024)
        pygame.mixer.quit()
        report.append(_result(OK, "Audio output", "pygame mixer initialised"))
    except Exception as exc:  # noqa: BLE001
        report.append(_result(FAIL, "Audio output", f"mixer failed: {exc}"))

    report.append(_result(OK, "TTS voice", DEFAULT_VOICE))
    report.append(_result(OK, "Whisper model", WHISPER_MODEL))
    return report


def _check_tools() -> List[Tuple[str, str, str]]:
    report = []
    try:
        from core.tools.registry import ToolRegistry

        registry = ToolRegistry()
        names = sorted(registry.tools)
        report.append(_result(OK, "Registered tools", f"{len(names)}: {', '.join(names)}"))
        if len(names) != len(registry.get_schemas()):
            report.append(
                _result(WARN, "Tool schemas", "schema count does not match tool count")
            )
    except Exception as exc:  # noqa: BLE001
        report.append(_result(FAIL, "Tool registry", f"could not initialise: {exc}"))

    for exe in ("taskkill", "powershell"):
        path = shutil.which(exe)
        report.append(_result(OK if path else WARN, f"system binary: {exe}", path or "not found"))

    return report


def _check_config() -> List[Tuple[str, str, str]]:
    report = []
    configured_keys = [
        key for key in os.environ if key.startswith(("JARVIS_", "OLLAMA_"))
    ]
    if configured_keys:
        report.append(_result(OK, "Environment overrides", ", ".join(sorted(configured_keys))))
    else:
        report.append(_result(OK, "Environment overrides", "none (using defaults)"))
    return report


def run_doctor(verbose: bool = True) -> int:
    """Print a diagnostics report. Returns a process exit code."""
    sections: List[Tuple[str, Callable[[], object]]] = [
        ("Runtime", _check_python),
        ("Paths", _check_paths),
        ("Configuration", _check_config),
        ("Dependencies", _check_packages),
        ("Local brain", _check_ollama),
        ("Audio", _check_audio),
        ("Tools", _check_tools),
    ]

    rows: List[Tuple[str, str, str]] = []
    for title, check in sections:
        outcome = check()
        if verbose:
            print(f"\n{title}")
            print("-" * len(title))
        items = outcome if isinstance(outcome, list) else [outcome]
        for status, label, detail in items:  # type: ignore[misc]
            rows.append((status, label, detail))
            if verbose:
                print(f"  [{status:<4}] {label}: {detail}")

    failures = sum(1 for status, _, _ in rows if status == FAIL)
    warnings = sum(1 for status, _, _ in rows if status == WARN)

    if verbose:
        print("\n" + "=" * 60)
        if failures:
            print(f"RESULT: {failures} problem(s), {warnings} warning(s). See FAIL rows above.")
        elif warnings:
            print(f"RESULT: healthy, with {warnings} warning(s).")
        else:
            print("RESULT: everything JARVIS needs is available.")
        print("=" * 60)

    return 1 if failures else 0
