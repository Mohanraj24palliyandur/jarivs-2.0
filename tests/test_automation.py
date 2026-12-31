"""Tests for desktop automation and productivity tools (tasks, reminders, routines)."""

from __future__ import annotations

import datetime
from pathlib import Path

from core.memory.db import Database


def test_desktop_find_files_and_organize_folder(tmp_path: Path) -> None:
    from core.tools import desktop_tools

    messy = tmp_path / "Downloads"
    messy.mkdir()
    (messy / "resume.pdf").write_text("pdf", encoding="utf-8")
    (messy / "photo.png").write_text("png", encoding="utf-8")
    (messy / "script.py").write_text("print(1)", encoding="utf-8")
    (messy / "shortcut.lnk").write_text("lnk", encoding="utf-8")

    found = desktop_tools.find_files("*.py", folder=str(messy))
    assert "script.py" in found

    dry = desktop_tools.organize_folder(str(messy), dry_run=True)
    assert "[Dry Run]" in dry
    assert (messy / "resume.pdf").exists()

    done = desktop_tools.organize_folder(str(messy), dry_run=False)
    assert "Organized 3 file(s)" in done
    assert (messy / "Documents" / "resume.pdf").exists()
    assert (messy / "Images" / "photo.png").exists()
    assert (messy / "Code" / "script.py").exists()
    assert (messy / "shortcut.lnk").exists()


def test_desktop_organize_handles_name_collisions(tmp_path: Path) -> None:
    from core.tools import desktop_tools

    folder = tmp_path / "SortMe"
    docs = folder / "Documents"
    docs.mkdir(parents=True)
    (docs / "notes.txt").write_text("old", encoding="utf-8")
    (folder / "notes.txt").write_text("new", encoding="utf-8")

    desktop_tools.organize_folder(str(folder), dry_run=False)
    assert (docs / "notes.txt").read_text(encoding="utf-8") == "old"
    assert (docs / "notes (1).txt").read_text(encoding="utf-8") == "new"


def test_desktop_validation_errors(monkeypatch, tmp_path: Path) -> None:
    from core.tools import desktop_tools

    assert "Unsupported volume action" in desktop_tools.control_volume("explode")
    assert "Unsupported media action" in desktop_tools.media_control("rewind_fast")
    assert "Invalid brightness" in desktop_tools.set_brightness("bright")
    assert "safe_name" != desktop_tools.re_safe_filename("../../evil.png")
    assert desktop_tools.re_safe_filename("../../evil.png") == "evil.png"


def test_desktop_take_screenshot(monkeypatch, tmp_path: Path) -> None:
    from core.tools import desktop_tools

    monkeypatch.setattr(desktop_tools, "SCREENSHOTS_DIR", tmp_path / "shots")
    result = desktop_tools.take_screenshot(filename="probe_shot", open_after=False)
    assert "Saved screenshot" in result
    assert (tmp_path / "shots" / "probe_shot.png").exists()


def test_tasks_lifecycle(monkeypatch, tmp_path: Path) -> None:
    from core.tools import productivity_tools

    monkeypatch.setattr(productivity_tools, "_db", Database(tmp_path / "prod.db"))

    out = productivity_tools.manage_tasks("add", "Finish JARVIS automation", priority="high", due_at="tonight")
    assert "Added task #1" in out
    assert "[high]" in out

    pending = productivity_tools.manage_tasks("list", status="pending")
    assert "Finish JARVIS automation" in pending

    assert "Marked 1 task(s)" in productivity_tools.manage_tasks("complete", "1")
    assert "No pending tasks found" in productivity_tools.manage_tasks("list", status="pending")
    assert "Finish JARVIS automation" in productivity_tools.manage_tasks("list", status="done")

    assert "Deleted 1 task(s)" in productivity_tools.manage_tasks("delete", "JARVIS")
    assert "No all tasks found" in productivity_tools.manage_tasks("list", status="all")


def test_reminders_and_due_polling(monkeypatch, tmp_path: Path) -> None:
    from core.tools import productivity_tools

    db = Database(tmp_path / "rem.db")
    monkeypatch.setattr(productivity_tools, "_db", db)

    res = productivity_tools.manage_reminders("set", "Standup meeting", delay_minutes=30)
    assert "Reminder #1 set" in res
    assert "Standup meeting" in productivity_tools.manage_reminders("list")

    # Insert an already-due reminder and confirm pop_due_reminders triggers once.
    past = (datetime.datetime.now() - datetime.timedelta(minutes=2)).isoformat(timespec="seconds")
    with db.connection() as conn:
        conn.execute(
            "INSERT INTO reminders (message, trigger_at, fired) VALUES (?, ?, 0);",
            ("Drink water", past),
        )

    due = productivity_tools.pop_due_reminders()
    assert [d["message"] for d in due] == ["Drink water"]
    assert productivity_tools.pop_due_reminders() == []

    assert "Cancelled 1 reminder(s)" in productivity_tools.manage_reminders("cancel", "Standup")
    assert "no active reminders" in productivity_tools.manage_reminders("list").lower()


def test_routines_seed_save_and_run(monkeypatch, tmp_path: Path) -> None:
    from core.tools import productivity_tools

    monkeypatch.setattr(productivity_tools, "_db", Database(tmp_path / "routines.db"))

    listing = productivity_tools.manage_routines("list")
    assert "morning briefing" in listing
    assert "coding mode" in listing
    assert "focus mode" in listing

    saved = productivity_tools.manage_routines(
        "save",
        name="checkup",
        steps="status; optimize",
        description="Quick health check",
    )
    assert "Saved routine 'checkup' with 2 step(s)" in saved

    ran = productivity_tools.manage_routines("run", name="checkup")
    assert "Routine: Checkup" in ran
    assert "get_system_status" in ran
    assert "run_full_optimization" in ran


def test_leetcode_extract_slug_and_ui_markdown_escape() -> None:
    from core.tools import leetcode_tools
    from ui.app import format_bubble_html

    assert leetcode_tools._extract_slug("https://leetcode.com/problems/two-sum/description/") == "two-sum"
    assert leetcode_tools._extract_slug("Valid Parentheses") == "valid-parentheses"

    rendered = format_bubble_html("Use **Python** & `<tag>`:\n```python\nx = 1 < 2\n```")
    assert "<b>Python</b>" in rendered
    assert "&lt;tag&gt;" in rendered
    assert "<pre " in rendered and "x = 1 &lt; 2" in rendered


def test_fast_router_and_scoped_tool_selection() -> None:
    from core.fast_router import match_fast_command
    from core.tools.registry import ToolRegistry

    m_time = match_fast_command("what time is it right now?")
    assert m_time is not None and m_time.direct_reply and "current local time" in m_time.direct_reply

    m_followup_time = match_fast_command("And what time is it right now?")
    assert m_followup_time is not None and m_followup_time.direct_reply

    m_open = match_fast_command("Hey Jarvis, can you please open vscode now")
    assert m_open is not None and m_open.tool_name == "open_application"
    assert m_open.arguments == {"target": "vscode"}

    m_search = match_fast_command("Search the web for Python 3.13 release date")
    assert m_search is not None and m_search.tool_name == "search_web"

    m_news = match_fast_command("Search the latest technology news")
    assert m_news is not None and m_news.tool_name == "search_news"

    m_vol = match_fast_command("Mute my laptop volume")
    assert m_vol is not None and m_vol.tool_name == "control_volume"

    m_rem = match_fast_command("Remind me in 15 minutes to drink water")
    assert m_rem is not None and m_rem.tool_name == "manage_reminders"
    assert m_rem.arguments["delay_minutes"] == 15.0

    # Conversational prompts must NOT hijack fast commands.
    assert match_fast_command("explain how binary search works") is None

    registry = ToolRegistry()
    scoped_news = registry.select_schemas_for_query("search the latest technology news")
    names = [s["function"]["name"] for s in scoped_news]
    assert 1 <= len(names) <= 2
    assert "search_news" in names or "search_web" in names

    # Pure chat query gets 0 schemas so Ollama replies in <1s.
    assert registry.select_schemas_for_query("tell me a short joke") == []
