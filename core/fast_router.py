"""
Deterministic fast-path router for common J.A.R.V.I.S. desktop commands.

Why this exists
---------------
Running a 3B local LLM with 30 JSON tool schemas on CPU takes ~3-80 seconds per
turn.  Clear imperative commands ("open calculator", "mute volume", "take a
screenshot", "run coding mode", "what time is it") do not need an LLM round-trip
at all — dispatching them directly drops latency from tens of seconds to <50 ms.
Ambiguous, conversational, or analytical prompts still fall through to the LLM.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class FastMatch:
    """Represents a deterministic tool execution or instant local reply."""

    tool_name: Optional[str] = None
    arguments: Optional[Dict[str, Any]] = None
    direct_reply: Optional[str] = None
    summary_template: str = "{result}"


def _clean(text: str) -> str:
    stripped = (text or "").strip()
    # Strip conversational wrappers iteratively so "And what time is it?" or
    # "Hey Jarvis, can you open calculator please" match deterministically.
    for _ in range(3):
        prev = stripped
        stripped = re.sub(
            r"^(?:hey\s+jarvis|jarvis|and|also|then|please|kindly|can\s+you|could\s+you|would\s+you|tell\s+me)[,\s]+",
            "",
            stripped,
            flags=re.IGNORECASE,
        )
        stripped = re.sub(r"\s+(?:please|now|for\s+me)$", "", stripped, flags=re.IGNORECASE)
        stripped = stripped.strip()
        if stripped == prev:
            break
    return stripped


def match_fast_command(user_text: str) -> Optional[FastMatch]:
    """Return a FastMatch when ``user_text`` is an unambiguous local command, else None."""
    text = _clean(user_text)
    if not text:
        return None
    lower = text.lower().rstrip(".!")

    # 1. Exact time / date queries (<1ms, zero hallucination)
    if re.fullmatch(
        r"(?:what\s+(?:time|date)\s+is\s+it(?:\s+right\s+now)?|what(?:'s| is)\s+(?:the\s+)?(?:current\s+)?(?:time|date)(?:\s+right\s+now)?|current\s+time|time\s+now|today'?s\s+date)\??",
        lower,
    ):
        now = datetime.datetime.now()
        return FastMatch(
            direct_reply=now.strftime("The current local time is %I:%M %p on %A, %B %d, %Y, sir.")
        )

    # 2. Routines (check before generic 'open' / 'run')
    routine_match = re.fullmatch(
        r"(?:run|start|activate|execute)\s+(?:my\s+)?(morning briefing|coding mode|focus mode)(?:\s+routine)?",
        lower,
    )
    if routine_match:
        return FastMatch(
            tool_name="manage_routines",
            arguments={"action": "run", "name": routine_match.group(1)},
        )

    if lower in ("list routines", "show routines", "what are my routines"):
        return FastMatch(tool_name="manage_routines", arguments={"action": "list"})

    # 3. LeetCode solve & submit vs view daily challenge
    if re.fullmatch(
        r"(?:solve(?:\s+and\s+submit)?\s+(?:the\s+)?(?:today'?s\s+)?(?:leetcode\s+)?(?:daily\s+)?(?:challenge|problem).*|.*solve\s+(?:and\s+submit\s+)?leetcode.*)",
        lower,
    ):
        return FastMatch(tool_name="solve_and_submit_leetcode", arguments={"browser_name": "edge"})

    if re.fullmatch(
        r"(?:get|show|fetch|view|what(?:'s| is)\s+today'?s)\s+(?:the\s+)?leetcode(?:\s+daily)?(?:\s+challenge|\s+problem)?\??",
        lower,
    ):
        return FastMatch(tool_name="get_leetcode_daily_challenge", arguments={"open_in_browser": True})

    # 4. System telemetry
    if re.fullmatch(
        r"(?:what(?:'s| is)\s+(?:my\s+)?)?(?:laptop\s+)?(?:battery|system|hardware|ram|cpu|memory)(?:\s+status|\s+level|\s+usage|\s+and\s+time|,|\s+ram\s+usage|\s+and\s+ram)*\??",
        lower,
    ):
        return FastMatch(tool_name="get_system_status", arguments={})

    # 5. Optimization / cleanup
    if lower in ("run full system optimization", "optimize memory", "clean cache", "optimize system"):
        return FastMatch(tool_name="run_full_optimization", arguments={})

    # 6. Screenshot / lock screen
    if re.fullmatch(r"(?:take\s+(?:a\s+)?)?screenshot", lower):
        return FastMatch(tool_name="take_screenshot", arguments={"open_after": False})

    if re.fullmatch(r"lock\s+(?:the\s+|my\s+)?(?:screen|laptop|pc|computer|workstation)", lower):
        return FastMatch(tool_name="lock_screen", arguments={})

    # 7. Volume controls
    if lower in ("mute", "unmute", "mute audio", "mute volume", "mute my laptop", "mute my laptop volume", "unmute audio", "unmute volume"):
        return FastMatch(
            tool_name="control_volume",
            arguments={"action": "unmute" if "unmute" in lower else "mute"},
        )

    vol_match = re.fullmatch(
        r"(?:(?:turn|volume)\s+(up|down)|(?:increase|raise|decrease|lower)\s+(?:the\s+|my\s+)?volume)",
        lower,
    )
    if vol_match:
        direction = vol_match.group(1) or ("up" if any(w in lower for w in ("increase", "raise")) else "down")
        return FastMatch(tool_name="control_volume", arguments={"action": direction, "steps": 5})

    # 8. Brightness
    bright_match = re.fullmatch(r"(?:set\s+)?(?:screen\s+)?brightness\s+(?:to\s+)?(\d{1,3})%?", lower)
    if bright_match:
        return FastMatch(tool_name="set_brightness", arguments={"level": int(bright_match.group(1))})

    # 9. Media playback controls
    if lower in ("pause music", "pause video", "pause media", "resume music", "pause", "play pause"):
        return FastMatch(tool_name="media_control", arguments={"action": "play_pause"})
    if lower in ("next song", "next track", "skip song", "skip track"):
        return FastMatch(tool_name="media_control", arguments={"action": "next"})
    if lower in ("previous song", "previous track", "prev song", "prev track"):
        return FastMatch(tool_name="media_control", arguments={"action": "previous"})

    # 10. Tasks
    if re.fullmatch(r"(?:list|show|check)\s+(?:my\s+)?(?:pending\s+)?tasks", lower):
        return FastMatch(tool_name="manage_tasks", arguments={"action": "list", "status": "pending"})

    add_task_match = re.match(r"add\s+(?:a\s+)?(?:high\s+priority\s+)?task[:\s]+(.+)$", text, flags=re.IGNORECASE)
    if add_task_match:
        prio = "high" if "high priority" in lower else "normal"
        return FastMatch(
            tool_name="manage_tasks",
            arguments={"action": "add", "title_or_id": add_task_match.group(1).strip(), "priority": prio},
        )

    done_task_match = re.match(r"(?:complete|finish|mark\s+done)\s+task\s+(.+)$", text, flags=re.IGNORECASE)
    if done_task_match:
        return FastMatch(
            tool_name="manage_tasks",
            arguments={"action": "complete", "title_or_id": done_task_match.group(1).strip()},
        )

    # 11. Reminders
    if re.fullmatch(r"(?:list|show|check)\s+(?:my\s+)?(?:active\s+)?reminders", lower):
        return FastMatch(tool_name="manage_reminders", arguments={"action": "list"})

    rem_match = re.match(
        r"(?:set\s+(?:a\s+)?reminder|remind\s+me)\s+in\s+(\d+(?:\.\d+)?)\s*(?:min|mins|minute|minutes)\s+(?:to\s+)?(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if rem_match:
        return FastMatch(
            tool_name="manage_reminders",
            arguments={
                "action": "set",
                "delay_minutes": float(rem_match.group(1)),
                "message_or_id": rem_match.group(2).strip(),
            },
        )

    # 12. Organize Downloads
    org_match = re.fullmatch(
        r"(preview\s+organizing|organize)\s+(?:my\s+)?downloads(?:\s+folder)?(?:\s*\(dry\s*run\))?",
        lower,
    )
    if org_match:
        dry = "preview" in org_match.group(1) or "dry run" in lower
        return FastMatch(
            tool_name="organize_folder",
            arguments={"folder_path": "~/Downloads", "dry_run": dry},
        )

    # 12b. Web / News search (skips slow LLM tool-decision pass)
    news_match = re.match(
        r"(?:search\s+(?:the\s+(?:web|internet)\s+for\s+)?(?:the\s+)?(?:latest|recent|today'?s)\s+(?:(.*?)\s+)?news|(?:latest|recent|today'?s)\s+news(?:\s+(?:on|about|for)\s+(.+))?|(?:search|get|show)\s+news(?:\s+(?:on|about|for)\s+(.+))?)$",
        lower,
    )
    if news_match:
        topic = next((g for g in news_match.groups() if g and g.strip()), "technology and AI")
        return FastMatch(tool_name="search_news", arguments={"query": topic.strip()})

    web_match = re.match(
        r"^(?:search(?:\s+(?:the\s+)?(?:web|internet|online|google))?\s+(?:for|about)?\s*|google\s+|look\s+up\s+)(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if web_match and " and " not in lower:
        return FastMatch(tool_name="search_web", arguments={"query": web_match.group(1).strip()})

    # 13. Close browser tabs / apps
    close_tabs_match = re.fullmatch(
        r"close\s+(?:all\s+(?:open\s+)?(?:browser\s+)?tabs(?:\s+in\s+my\s+lap(?:top)?)?|the\s+browser|all\s+browsers|chrome|edge|firefox|brave)",
        lower,
    )
    if close_tabs_match:
        target = "all"
        for b in ("chrome", "edge", "firefox", "brave"):
            if b in lower:
                target = b
                break
        return FastMatch(tool_name="close_browser_tabs", arguments={"browser_name": target})

    close_app_match = re.fullmatch(r"close\s+([a-z0-9 ._ -]{2,30})", lower)
    if close_app_match and not any(w in lower for w in ("window", "tab", "file")):
        return FastMatch(tool_name="close_application", arguments={"app_name": close_app_match.group(1).strip()})

    # 14. Play music on YouTube
    play_match = re.match(r"play\s+(.+)$", text, flags=re.IGNORECASE)
    if play_match:
        return FastMatch(tool_name="play_music_or_video", arguments={"query": play_match.group(1).strip()})

    # 15. Open application / website (keep strictly for clear single-target opens)
    open_match = re.match(r"(?:open|launch|start)\s+(.+)$", text, flags=re.IGNORECASE)
    if open_match:
        target = open_match.group(1).strip()
        if " and " not in target.lower():
            return FastMatch(tool_name="open_application", arguments={"target": target})

    # 16. Window list / focus / maximize / minimize
    if lower in ("list open windows", "list windows", "show open windows"):
        return FastMatch(tool_name="manage_window", arguments={"action": "list"})

    win_match = re.match(r"(focus|maximize|minimize|restore)\s+(?:window\s+)?(.+)$", lower)
    if win_match:
        return FastMatch(
            tool_name="manage_window",
            arguments={"action": win_match.group(1), "window_title": win_match.group(2).strip()},
        )

    return None
