"""Every module must import cleanly and compile on this interpreter."""

from __future__ import annotations

from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: Directories that are not part of the shipped package.
SKIP_DIRS = {"__pycache__", "bin", "legacy", "tests", "build", "dist", ".venv", "venv"}

MODULES = [
    "config.settings",
    "core.brain",
    "core.agent",
    "core.conversation",
    "core.fast_router",
    "core.logging_setup",
    "core.optimizer",
    "core.autostart",
    "core.doctor",
    "core.memory.db",
    "core.memory.memory_manager",
    "core.tools.registry",
    "core.tools.system_tools",
    "core.tools.file_tools",
    "core.tools.web_tools",
    "core.tools.leetcode_tools",
    "core.tools.desktop_tools",
    "core.tools.productivity_tools",
    "core.tools.memory_tools",
    "core.voice.tts",
    "core.voice.stt",
    "core.voice.pipeline",
]


def _python_sources():
    for path in PROJECT_ROOT.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.relative_to(PROJECT_ROOT).parts):
            continue
        yield path


def test_every_source_file_parses() -> None:
    """Compile in memory so the check works on a read-only checkout."""
    failures = []
    for path in _python_sources():
        source = path.read_text(encoding="utf-8", errors="replace")
        try:
            compile(source, str(path), "exec")
        except SyntaxError as exc:
            failures.append(f"{path.relative_to(PROJECT_ROOT)}:{exc.lineno}: {exc.msg}")
    assert not failures, "syntax errors:\n" + "\n".join(failures)


@pytest.mark.parametrize("module", MODULES)
def test_module_imports(module: str) -> None:
    __import__(module)


def test_main_entrypoint_imports() -> None:
    import main

    assert callable(main.main)
    # --version is an argparse action that raises SystemExit; catch it so the
    # test runner is not terminated along with it.
    try:
        main.main(["--version"])
    except SystemExit as exc:
        assert exc.code in (0, None)


def test_doctor_returns_exit_code() -> None:
    from core.doctor import run_doctor

    code = run_doctor(verbose=False)
    # Ollama may legitimately be offline on a dev machine; either is acceptable.
    assert code in (0, 1)


def test_logging_setup_is_idempotent() -> None:
    from core.logging_setup import configure_logging, get_logger

    configure_logging()
    configure_logging()
    logger = get_logger("TestProbe")
    assert logger.name.startswith("JARVIS")
