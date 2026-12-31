"""
Productivity & workflow automation tools for J.A.R.V.I.S.:
- Persistent To-Do tasks (add, list, complete, delete)
- Persistent Timers & Reminders (supports delay_minutes or clock times like '8:30 PM')
- Multi-step Automated Routines / Workflows (Morning Briefing, Coding Mode, Focus Clean, custom routines)
"""

from __future__ import annotations

import datetime
import json
import logging
import re
from typing import Any, Dict, List, Optional

from core.memory.db import Database

logger = logging.getLogger("JARVIS.ProductivityTools")

_db: Optional[Database] = None


def _get_db() -> Database:
    global _db
    if _db is None:
        _db = Database()
    _ensure_default_routines(_db)
    return _db


# --------------------------------------------------------------------------- #
# Tasks / To-Do List
# --------------------------------------------------------------------------- #
def add_task(title: str, priority: str = "normal", due_at: str = "", **kwargs: Any) -> str:
    """Add a task to the persistent To-Do list."""
    clean_title = (title or "").strip()
    if not clean_title:
        return "Provide a task description to add."

    clean_priority = (priority or "normal").strip().lower()
    if clean_priority not in ("low", "normal", "high"):
        clean_priority = "normal"

    with _get_db().connection() as conn:
        cursor = conn.execute(
            "INSERT INTO tasks (title, priority, status, due_at) VALUES (?, ?, 'pending', ?);",
            (clean_title, clean_priority, (due_at or "").strip()),
        )
        task_id = cursor.lastrowid

    due_note = f" (due: {due_at.strip()})" if due_at and due_at.strip() else ""
    return f"Added task #{task_id} [{clean_priority}]: {clean_title}{due_note}"


def list_tasks(status: str = "pending", **kwargs: Any) -> str:
    """List tasks filtered by status ('pending', 'done', or 'all')."""
    clean_status = (status or "pending").strip().lower()
    with _get_db().connection() as conn:
        if clean_status == "all":
            rows = conn.execute(
                "SELECT id, title, priority, status, due_at FROM tasks ORDER BY status ASC, id DESC LIMIT 30;"
            ).fetchall()
        else:
            target = "done" if clean_status in ("done", "completed") else "pending"
            rows = conn.execute(
                "SELECT id, title, priority, status, due_at FROM tasks WHERE status = ? ORDER BY id DESC LIMIT 30;",
                (target,),
            ).fetchall()

    if not rows:
        return f"No {clean_status} tasks found."

    lines = []
    for row in rows:
        marker = "[x]" if row["status"] == "done" else "[ ]"
        due = f" | due: {row['due_at']}" if row["due_at"] else ""
        lines.append(f"{marker} #{row['id']} ({row['priority']}) {row['title']}{due}")
    return "\n".join(lines)


def complete_task(task_id_or_keyword: str, **kwargs: Any) -> str:
    """Mark a task as done by its numeric ID or a matching keyword."""
    needle = str(task_id_or_keyword or "").strip().lstrip("#")
    if not needle:
        return "Provide a task ID or keyword to mark complete."

    with _get_db().connection() as conn:
        if needle.isdigit():
            cursor = conn.execute(
                "UPDATE tasks SET status = 'done', completed_at = CURRENT_TIMESTAMP WHERE id = ? AND status != 'done';",
                (int(needle),),
            )
        else:
            cursor = conn.execute(
                "UPDATE tasks SET status = 'done', completed_at = CURRENT_TIMESTAMP WHERE title LIKE ? AND status != 'done';",
                (f"%{needle}%",),
            )
        updated = cursor.rowcount

    if updated:
        return f"Marked {updated} task(s) matching '{needle}' as completed."
    return f"No pending task matched '{needle}'."


def delete_task(task_id_or_keyword: str, **kwargs: Any) -> str:
    """Delete a task by its numeric ID or keyword."""
    needle = str(task_id_or_keyword or "").strip().lstrip("#")
    if not needle:
        return "Provide a task ID or keyword to delete."

    with _get_db().connection() as conn:
        if needle.isdigit():
            cursor = conn.execute("DELETE FROM tasks WHERE id = ?;", (int(needle),))
        else:
            cursor = conn.execute("DELETE FROM tasks WHERE title LIKE ?;", (f"%{needle}%",))
        removed = cursor.rowcount

    if removed:
        return f"Deleted {removed} task(s) matching '{needle}'."
    return f"No task matched '{needle}'."


# --------------------------------------------------------------------------- #
# Reminders & Timers
# --------------------------------------------------------------------------- #
def _parse_trigger_time(delay_minutes: float = 0, at_time: str = "") -> Optional[datetime.datetime]:
    """Resolve either a relative minute delay or a clock string ('8:30 PM', '20:30') to a datetime."""
    now = datetime.datetime.now()

    if delay_minutes and float(delay_minutes) > 0:
        return now + datetime.timedelta(minutes=float(delay_minutes))

    raw = (at_time or "").strip().lower()
    if not raw:
        return None

    # Handle relative strings passed into at_time, e.g., "in 15 minutes", "10m", "2 hours"
    rel_match = re.search(r"(\d+(?:\.\d+)?)\s*(sec|second|seconds|min|mins|minute|minutes|hr|hrs|hour|hours|m|h)\b", raw)
    if rel_match:
        qty = float(rel_match.group(1))
        unit = rel_match.group(2)
        if unit.startswith(("sec",)):
            return now + datetime.timedelta(seconds=qty)
        if unit.startswith(("hr", "h")):
            return now + datetime.timedelta(hours=qty)
        return now + datetime.timedelta(minutes=qty)

    # Handle clock strings like "20:30", "8:30 pm", "9am"
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            parsed_t = datetime.datetime.strptime(raw.upper(), fmt).time()
            candidate = datetime.datetime.combine(now.date(), parsed_t)
            if candidate <= now:
                candidate += datetime.timedelta(days=1)
            return candidate
        except ValueError:
            continue

    return None


def set_reminder(
    message: str,
    delay_minutes: float = 0,
    at_time: str = "",
    **kwargs: Any,
) -> str:
    """Schedule a reminder after ``delay_minutes`` or at a specific local time (e.g. '8:30 PM')."""
    clean_msg = (message or "").strip()
    if not clean_msg:
        return "Provide a reminder message (e.g. 'Drink water' or 'Join standup')."

    trigger_dt = _parse_trigger_time(delay_minutes=delay_minutes, at_time=at_time)
    if trigger_dt is None:
        return (
            "Provide a valid delay or time (e.g. delay_minutes=15, or at_time='8:30 PM')."
        )

    iso_ts = trigger_dt.isoformat(timespec="seconds")
    with _get_db().connection() as conn:
        cursor = conn.execute(
            "INSERT INTO reminders (message, trigger_at, fired) VALUES (?, ?, 0);",
            (clean_msg, iso_ts),
        )
        rem_id = cursor.lastrowid

    friendly = trigger_dt.strftime("%I:%M %p (%b %d)")
    return f"Reminder #{rem_id} set for {friendly}: '{clean_msg}'"


def list_reminders(**kwargs: Any) -> str:
    """List upcoming active reminders."""
    with _get_db().connection() as conn:
        rows = conn.execute(
            "SELECT id, message, trigger_at FROM reminders WHERE fired = 0 ORDER BY trigger_at ASC LIMIT 25;"
        ).fetchall()

    if not rows:
        return "You have no active reminders."

    lines = []
    for row in rows:
        try:
            dt = datetime.datetime.fromisoformat(row["trigger_at"])
            when = dt.strftime("%I:%M %p on %b %d")
        except ValueError:
            when = row["trigger_at"]
        lines.append(f"- #{row['id']} at {when}: {row['message']}")
    return "Active reminders:\n" + "\n".join(lines)


def cancel_reminder(reminder_id_or_keyword: str, **kwargs: Any) -> str:
    """Cancel an active reminder by ID or keyword."""
    needle = str(reminder_id_or_keyword or "").strip().lstrip("#")
    if not needle:
        return "Provide a reminder ID or keyword to cancel."

    with _get_db().connection() as conn:
        if needle.isdigit():
            cursor = conn.execute(
                "DELETE FROM reminders WHERE id = ? AND fired = 0;", (int(needle),)
            )
        else:
            cursor = conn.execute(
                "DELETE FROM reminders WHERE message LIKE ? AND fired = 0;", (f"%{needle}%",)
            )
        removed = cursor.rowcount

    if removed:
        return f"Cancelled {removed} reminder(s) matching '{needle}'."
    return f"No active reminder matched '{needle}'."


def pop_due_reminders() -> List[Dict[str, Any]]:
    """Return and mark as fired every reminder whose trigger time has arrived."""
    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    with _get_db().connection() as conn:
        rows = conn.execute(
            "SELECT id, message, trigger_at FROM reminders WHERE fired = 0 AND trigger_at <= ? ORDER BY trigger_at ASC;",
            (now_iso,),
        ).fetchall()
        if not rows:
            return []
        ids = [(r["id"],) for r in rows]
        conn.executemany("UPDATE reminders SET fired = 1 WHERE id = ?;", ids)
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Automated Routines / Multi-Step Workflows
# --------------------------------------------------------------------------- #
_DEFAULT_ROUTINES: List[Dict[str, Any]] = [
    {
        "name": "morning briefing",
        "description": "Report live hardware/time status, pending tasks, active reminders, tech news, and today's LeetCode challenge.",
        "steps": [
            {"tool": "get_system_status", "args": {}},
            {"tool": "list_tasks", "args": {"status": "pending"}},
            {"tool": "list_reminders", "args": {}},
            {"tool": "search_news", "args": {"query": "technology and AI"}},
            {"tool": "get_leetcode_daily_challenge", "args": {"open_in_browser": False}},
        ],
    },
    {
        "name": "coding mode",
        "description": "Launch VS Code, open LeetCode, and display pending tasks.",
        "steps": [
            {"tool": "open_application", "args": {"target": "vscode"}},
            {"tool": "open_application", "args": {"target": "https://leetcode.com"}},
            {"tool": "list_tasks", "args": {"status": "pending"}},
        ],
    },
    {
        "name": "focus mode",
        "description": "Close open browser tabs, optimize cache and memory DB, and clean workspace focus.",
        "steps": [
            {"tool": "close_browser_tabs", "args": {"browser_name": "all"}},
            {"tool": "run_full_optimization", "args": {}},
        ],
    },
]


def _ensure_default_routines(db: Database) -> None:
    """Seed built-in automation workflows if the routines table is empty."""
    with db.connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM routines;").fetchone()[0]
        if count == 0:
            for item in _DEFAULT_ROUTINES:
                conn.execute(
                    "INSERT OR IGNORE INTO routines (name, description, steps_json) VALUES (?, ?, ?);",
                    (item["name"], item["description"], json.dumps(item["steps"])),
                )


def _parse_step_string(step: str) -> Dict[str, Any]:
    """Convert a simple text step like 'open vscode' or 'play lo-fi music' into a tool call dict."""
    text = step.strip()
    lower = text.lower()
    if lower.startswith("play "):
        return {"tool": "play_music_or_video", "args": {"query": text[5:].strip()}}
    if lower.startswith("open "):
        return {"tool": "open_application", "args": {"target": text[5:].strip()}}
    if lower.startswith("close tabs") or lower == "close browser":
        return {"tool": "close_browser_tabs", "args": {"browser_name": "all"}}
    if lower.startswith("close "):
        return {"tool": "close_application", "args": {"app_name": text[6:].strip()}}
    if lower.startswith("search "):
        return {"tool": "search_web", "args": {"query": text[7:].strip()}}
    if "leetcode" in lower:
        return {"tool": "get_leetcode_daily_challenge", "args": {"open_in_browser": True}}
    if "optimize" in lower or "clean cache" in lower:
        return {"tool": "run_full_optimization", "args": {}}
    if "status" in lower or "battery" in lower:
        return {"tool": "get_system_status", "args": {}}
    if "screenshot" in lower:
        return {"tool": "take_screenshot", "args": {}}
    if "mute" in lower:
        return {"tool": "control_volume", "args": {"action": "mute"}}
    return {"tool": "open_application", "args": {"target": text}}


def save_routine(name: str, steps: Any, description: str = "", **kwargs: Any) -> str:
    """Create or update a reusable multi-step automation routine."""
    clean_name = (name or "").strip().lower()
    if not clean_name:
        return "Provide a name for the routine (e.g. 'work mode')."

    parsed_steps: List[Dict[str, Any]] = []
    if isinstance(steps, str):
        raw_items = [s.strip() for s in re.split(r"[;\n,]+", steps) if s.strip()]
        parsed_steps = [_parse_step_string(item) for item in raw_items]
    elif isinstance(steps, list):
        for item in steps:
            if isinstance(item, dict) and "tool" in item:
                parsed_steps.append({"tool": str(item["tool"]), "args": dict(item.get("args") or {})})
            elif isinstance(item, str) and item.strip():
                parsed_steps.append(_parse_step_string(item))

    if not parsed_steps:
        return "Provide at least one step (e.g. 'open vscode; open github.com')."

    with _get_db().connection() as conn:
        conn.execute(
            """
            INSERT INTO routines (name, description, steps_json)
            VALUES (?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                description = excluded.description,
                steps_json = excluded.steps_json;
            """,
            (clean_name, (description or f"Custom routine ({len(parsed_steps)} steps)").strip(), json.dumps(parsed_steps)),
        )
    return f"Saved routine '{clean_name}' with {len(parsed_steps)} step(s)."


def list_routines(**kwargs: Any) -> str:
    """List every saved automation routine."""
    with _get_db().connection() as conn:
        rows = conn.execute("SELECT name, description FROM routines ORDER BY id ASC;").fetchall()

    if not rows:
        return "No routines saved yet."
    return "Available routines:\n" + "\n".join(
        f"- {row['name']}: {row['description']}" for row in rows
    )


def run_routine(name: str, **kwargs: Any) -> str:
    """Execute a saved or built-in multi-step workflow routine by name."""
    clean_name = (name or "").strip().lower()
    if not clean_name:
        return "Provide the routine name to run (e.g. 'morning briefing', 'coding mode', 'focus mode')."

    with _get_db().connection() as conn:
        row = conn.execute(
            "SELECT name, steps_json FROM routines WHERE lower(name) = ?;", (clean_name,)
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT name, steps_json FROM routines WHERE lower(name) LIKE ? LIMIT 1;",
                (f"%{clean_name}%",),
            ).fetchone()

    if row is None:
        return f"Routine '{name}' not found.\n" + list_routines()

    try:
        steps = json.loads(row["steps_json"])
    except ValueError as exc:
        return f"Routine '{row['name']}' has corrupted steps: {exc}"

    from core.tools.registry import ToolRegistry

    registry = ToolRegistry()
    outputs: List[str] = [f"=== Routine: {row['name'].title()} ==="]
    for idx, step in enumerate(steps, 1):
        tool_name = step.get("tool", "")
        args = step.get("args") or {}
        if tool_name == "run_routine":
            continue  # guard against recursive self-invocation
        res = registry.execute(tool_name, args)
        outputs.append(f"[{idx}. {tool_name}]\n{res}")

    return "\n\n".join(outputs)


# --------------------------------------------------------------------------- #
# Unified dispatch helpers (keep model tool-schema count compact)
# --------------------------------------------------------------------------- #
def manage_tasks(
    action: str = "list",
    title_or_id: str = "",
    priority: str = "normal",
    due_at: str = "",
    status: str = "pending",
    **kwargs: Any,
) -> str:
    """Unified handler for persistent To-Do tasks: 'add', 'list', 'complete', 'delete'."""
    clean = (action or "list").strip().lower()
    if clean == "add":
        return add_task(title_or_id, priority=priority, due_at=due_at)
    if clean in ("complete", "done", "finish"):
        return complete_task(title_or_id)
    if clean in ("delete", "remove"):
        return delete_task(title_or_id)
    return list_tasks(status=status)


def manage_reminders(
    action: str = "list",
    message_or_id: str = "",
    delay_minutes: float = 0,
    at_time: str = "",
    **kwargs: Any,
) -> str:
    """Unified handler for timers & reminders: 'set', 'list', 'cancel'."""
    clean = (action or "list").strip().lower()
    if clean in ("set", "add", "create"):
        return set_reminder(message_or_id, delay_minutes=delay_minutes, at_time=at_time)
    if clean in ("cancel", "delete", "remove"):
        return cancel_reminder(message_or_id)
    return list_reminders()


def manage_routines(
    action: str = "run",
    name: str = "",
    steps: Any = "",
    description: str = "",
    **kwargs: Any,
) -> str:
    """Unified handler for automated workflows: 'run', 'list', 'save'."""
    clean = (action or "run").strip().lower()
    if clean == "list":
        return list_routines()
    if clean in ("save", "create", "add"):
        return save_routine(name=name, steps=steps, description=description)
    return run_routine(name=name)
