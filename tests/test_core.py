"""Tool registry, system tools, and configuration sanity."""

from __future__ import annotations

from pathlib import Path

import pytest

from config import settings


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def test_paths_are_derived_from_base_dir() -> None:
    assert settings.BASE_DIR.is_absolute()
    assert settings.DATA_DIR == Path(settings.DATA_DIR)
    assert settings.DB_PATH.parent == settings.DATA_DIR
    assert settings.CACHE_DIR.parent == settings.DATA_DIR
    assert settings.LOG_DIR.parent == settings.DATA_DIR


def test_literal_d_drive_is_not_hardcoded() -> None:
    """The project must be relocatable; no shipped module may pin a drive path.

    Comments are ignored so explanatory prose can still mention the old layout.
    """
    root = Path(__file__).resolve().parent.parent
    skip = {"bin", "legacy", "tests", ".venv", "venv", "build", "dist", "__pycache__"}

    offenders = []
    for path in root.rglob("*.py"):
        if any(part in skip for part in path.relative_to(root).parts):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "D:/jarvis" in stripped or "D:\\jarvis" in stripped:
                offenders.append(f"{path.relative_to(root)}:{number}")
    assert not offenders, f"hardcoded project paths found at: {offenders}"


def test_system_prompt_contains_integrity_rules() -> None:
    assert "NEVER claim" in settings.SYSTEM_PROMPT
    assert "solve_and_submit_leetcode" in settings.SYSTEM_PROMPT


def test_log_level_is_valid() -> None:
    assert settings.LOG_LEVEL in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
def test_all_schemas_are_well_formed() -> None:
    from core.tools.registry import ToolRegistry

    registry = ToolRegistry()
    assert len(registry.tools) >= 13

    for schema in registry.get_schemas():
        assert schema["type"] == "function"
        function = schema["function"]
        assert function["name"] in registry.tools
        assert function["description"]
        assert function["parameters"]["type"] == "object"


def test_no_duplicate_tool_names() -> None:
    from core.tools.registry import ToolRegistry

    names = [s["function"]["name"] for s in ToolRegistry().get_schemas()]
    assert len(names) == len(set(names))


def test_execute_unknown_tool_reports_available() -> None:
    from core.tools.registry import ToolRegistry

    result = ToolRegistry().execute("does_not_exist", {})
    assert "not found" in result
    assert "open_application" in result


def test_execute_accepts_json_string_arguments() -> None:
    from core.tools.registry import ToolRegistry

    registry = ToolRegistry()
    result = registry.execute("get_system_status", "{}")
    assert "CPU Usage" in result or "RAM" in result


def test_execute_reports_bad_arguments_clearly() -> None:
    from core.tools.registry import ToolRegistry

    result = ToolRegistry().execute("read_file", {"wrong_key": "x"})
    assert "invalid arguments" in result.lower()


def test_registry_replaces_duplicate_registration() -> None:
    from core.tools.registry import ToolRegistry

    registry = ToolRegistry()
    before = len(registry.get_schemas())
    schema = registry.get_schemas()[0]
    registry.register(schema["function"]["name"], lambda **_: "x", schema)
    assert len(registry.get_schemas()) == before


# --------------------------------------------------------------------------- #
# System tools
# --------------------------------------------------------------------------- #
def test_system_status_report() -> None:
    from core.tools import system_tools

    report = system_tools.get_system_status()
    assert "CPU Usage" in report
    assert "RAM" in report
    assert "Battery" in report


def test_blocked_executable_is_refused() -> None:
    from core.tools import system_tools

    assert system_tools._is_blocked("regedit.exe")
    assert not system_tools._launch_app("regedit.exe")


def test_taskkill_rejects_unsafe_names() -> None:
    from core.tools import system_tools

    assert system_tools._taskkill("notepad.exe && calc.exe") is False
    assert system_tools._taskkill("regedit.exe") is False


def test_close_unknown_application_is_honest() -> None:
    from core.tools import system_tools

    result = system_tools.close_application("definitely_not_running_xyz")
    assert "does not appear" in result or "permitted" in result


def test_open_application_requires_a_target() -> None:
    from core.tools import system_tools

    assert "need an application" in system_tools.open_application("  ")


def test_run_python_code_executes() -> None:
    from core.tools import system_tools

    assert system_tools.run_python_code("print(6*7)").strip() == "42"


def test_run_python_code_strips_fences() -> None:
    from core.tools import system_tools

    assert "42" in system_tools.run_python_code("```python\nprint(42)\n```")


def test_run_python_code_reports_errors() -> None:
    from core.tools import system_tools

    assert "Errors" in system_tools.run_python_code("raise ValueError('boom')")


def test_run_python_code_times_out() -> None:
    from core.tools import system_tools

    assert "timed out" in system_tools.run_python_code("while True: pass", timeout=1).lower()


def test_browser_cmd_map_is_still_exported() -> None:
    """leetcode_tools and older callers import this name."""
    from core.tools.system_tools import BROWSER_CMD_MAP

    assert BROWSER_CMD_MAP["edge"] == "msedge"


# --------------------------------------------------------------------------- #
# Memory tools
# --------------------------------------------------------------------------- #
def test_memory_tools_roundtrip(monkeypatch, tmp_path: Path) -> None:
    from core.memory.db import Database
    from core.memory.memory_manager import MemoryManager
    from core.tools import memory_tools

    manager = MemoryManager(db=Database(tmp_path / "memtools.db"))
    monkeypatch.setattr(memory_tools, "_manager", manager)

    assert "Remembered" in memory_tools.remember_fact("Mohan studies at Anna University", "identity")
    assert "Anna University" in memory_tools.recall_memory("university")
    assert "Anna University" in memory_tools.list_memories()
    assert "Removed" in memory_tools.forget_fact("Anna University")
    assert "nothing stored" in memory_tools.recall_memory("university").lower()


def test_memory_tools_reject_empty_input(monkeypatch, tmp_path: Path) -> None:
    from core.memory.db import Database
    from core.memory.memory_manager import MemoryManager
    from core.tools import memory_tools

    monkeypatch.setattr(memory_tools, "_manager", MemoryManager(db=Database(tmp_path / "m2.db")))
    assert "need a fact" in memory_tools.remember_fact("   ")
    assert "need something" in memory_tools.recall_memory("")
    assert "need a memory ID" in memory_tools.forget_fact("")


# --------------------------------------------------------------------------- #
# Conversation
# --------------------------------------------------------------------------- #
def test_conversation_reset_uses_a_fresh_session() -> None:
    from core.conversation import ConversationManager
    from core.memory.memory_manager import MemoryManager

    class StubBrain:
        base_url = "http://stub"
        default_model = "stub"

        def stream_chat(self, *a, **k):
            yield "ok"

        def ask(self, *a, **k):
            return "ok"

    manager = ConversationManager(brain=StubBrain(), memory_manager=MemoryManager())
    first = manager.memory.current_session_id
    manager.reset()
    second = manager.memory.current_session_id

    assert first != second
    assert "_new" not in second  # regression: ids used to grow as "abc_new_new"


def test_capture_explicit_memory_variants() -> None:
    from core.conversation import ConversationManager
    from core.memory.memory_manager import MemoryManager

    class StubBrain:
        base_url = "http://stub"
        default_model = "stub"

        def stream_chat(self, *a, **k):
            yield ""

    memory = MemoryManager()
    manager = ConversationManager(brain=StubBrain(), memory_manager=memory)

    assert manager.capture_explicit_memory("remember that I prefer tea over coffee")
    assert manager.capture_explicit_memory("keep in mind that I wake at 6 AM")
    assert not manager.capture_explicit_memory("what is the weather")

    facts = " ".join(row["fact"] for row in memory.get_all_memories())
    assert "tea over coffee" in facts
    assert "wake at 6 AM" in facts


def test_get_messages_shape() -> None:
    from core.conversation import ConversationManager
    from core.memory.memory_manager import MemoryManager

    class StubBrain:
        base_url = "http://stub"
        default_model = "stub"

    manager = ConversationManager(brain=StubBrain(), memory_manager=MemoryManager())
    messages = manager.get_messages("hello")

    assert messages[0]["role"] == "system"
    assert messages[-1] == {"role": "user", "content": "hello"}


# --------------------------------------------------------------------------- #
# LeetCode & Brain helpers
# --------------------------------------------------------------------------- #
def test_leetcode_clean_html_and_extract_code() -> None:
    from core.tools import leetcode_tools

    cleaned = leetcode_tools._clean_html("<p>Hello <code>x &lt; 10</code></p><pre>a = &quot;b&quot;</pre>")
    assert "`x < 10`" in cleaned
    assert 'a = "b"' in cleaned

    reply = "Here is the code:\n```python\nclass Solution:\n    pass\n```\nDone."
    assert leetcode_tools._extract_code(reply) == "class Solution:\n    pass"


def test_leetcode_validate_python_syntax() -> None:
    from core.tools import leetcode_tools

    assert leetcode_tools._validate_python_syntax("class Solution:\n    def f(self):\n        return 1\n") is None
    assert leetcode_tools._validate_python_syntax("") is not None
    err = leetcode_tools._validate_python_syntax("def broken(:\n    pass")
    assert err is not None and "SyntaxError" in err


def test_leetcode_editor_coordinates_fallback(monkeypatch) -> None:
    from core.tools import leetcode_tools

    monkeypatch.setattr(leetcode_tools, "_find_browser_hwnd", lambda _b: None)
    assert leetcode_tools._get_editor_coordinates("edge", 1000, 1000) == (720, 450)


def test_brain_ensure_service_running_honours_should_stop(monkeypatch, tmp_path: Path) -> None:
    from core import brain as brain_mod

    fake_exe = tmp_path / "ollama.exe"
    fake_exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(brain_mod, "OLLAMA_EXE", fake_exe)
    monkeypatch.setattr(brain_mod.subprocess, "Popen", lambda *a, **kw: None)

    brain = brain_mod.JarvisBrain(base_url="http://127.0.0.1:59999", autostart=False)
    monkeypatch.setattr(brain, "is_healthy", lambda force=False: False)
    assert brain.ensure_service_running(wait_seconds=5.0, should_stop=lambda: True) is False
