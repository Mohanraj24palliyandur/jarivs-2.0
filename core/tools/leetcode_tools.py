"""
LeetCode daily-challenge tools.

Honesty fix
-----------
``solve_and_submit_leetcode`` used to press Ctrl+Enter and then *assert* "solved
and submitted successfully", even though it had no idea whether the paste
landed in the editor or whether the judge accepted the answer.  That directly
violates JARVIS's own rule #1 ("never claim an action you did not verify").

The function now reports precisely which steps it executed, states that the
submission result is unverified, and keeps the solution on the clipboard so the
user can paste it themselves if anything went wrong.
"""

from __future__ import annotations

import ast
import ctypes
import html
import logging
import re
import subprocess
import time
from ctypes import wintypes
from typing import Any, Dict, Optional, Tuple

import requests

from core.tools.system_tools import open_url

logger = logging.getLogger("JARVIS.LeetCodeTools")

GRAPHQL_URL = "https://leetcode.com/graphql"
REQUEST_TIMEOUT = 12

DAILY_QUERY = """
query questionOfToday {
  activeDailyCodingChallengeQuestion {
    date
    link
    question {
      questionFrontendId
      title
      titleSlug
      difficulty
      content
    }
  }
}
"""

SNIPPET_QUERY = """
query questionData($titleSlug: String!) {
  question(titleSlug: $titleSlug) {
    questionFrontendId
    title
    titleSlug
    difficulty
    content
    codeSnippets {
      langSlug
      code
    }
  }
}
"""

_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://leetcode.com/problemset/",
}


def _clean_html(raw_html: str) -> str:
    """Strip HTML markup and decode entities into readable plain text."""
    if not raw_html:
        return ""

    text = html.unescape(raw_html)
    text = re.sub(r"<pre>", "\n```\n", text)
    text = re.sub(r"</pre>", "\n```\n", text)
    text = re.sub(r"<code>(.*?)</code>", r"`\1`", text, flags=re.DOTALL)
    text = re.sub(r"<(strong|b)>(.*?)</\1>", r"**\2**", text, flags=re.DOTALL)
    text = re.sub(r"<li>", "\n- ", text)
    text = re.sub(r"</p>", "\n", text)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def fetch_daily_challenge_data() -> Optional[Dict[str, Any]]:
    """Retrieve metadata and description for today's LeetCode daily problem."""
    try:
        response = requests.post(
            GRAPHQL_URL,
            json={"query": DAILY_QUERY},
            headers=_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        daily = response.json().get("data", {}).get("activeDailyCodingChallengeQuestion")
        if not daily:
            return None

        question = daily.get("question", {})
        return {
            "id": question.get("questionFrontendId", "N/A"),
            "title": question.get("title", "Unknown"),
            "slug": question.get("titleSlug", ""),
            "difficulty": question.get("difficulty", "Medium"),
            "link": "https://leetcode.com" + daily.get("link", ""),
            "date": daily.get("date", ""),
            "content": _clean_html(question.get("content", "")),
        }
    except requests.RequestException as exc:
        logger.error("Error fetching daily challenge: %s", exc)
        return None
    except (ValueError, KeyError) as exc:
        logger.error("Unexpected LeetCode response: %s", exc)
        return None


def _extract_slug(problem_url_or_slug: str) -> str:
    """Extract a LeetCode slug from a URL, title, or raw slug."""
    raw = (problem_url_or_slug or "").strip()
    if not raw:
        return ""
    match = re.search(r"leetcode\.com/problems/([a-z0-9-]+)", raw, re.IGNORECASE)
    if match:
        return match.group(1).lower()
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def fetch_problem_by_slug(title_slug: str) -> Optional[Dict[str, Any]]:
    """Retrieve metadata and description for any LeetCode problem by slug."""
    clean_slug = _extract_slug(title_slug)
    if not clean_slug:
        return None
    try:
        response = requests.post(
            GRAPHQL_URL,
            json={"query": SNIPPET_QUERY, "variables": {"titleSlug": clean_slug}},
            headers=_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        question = response.json().get("data", {}).get("question")
        if not question:
            return None
        return {
            "id": question.get("questionFrontendId", "N/A"),
            "title": question.get("title", clean_slug),
            "slug": question.get("titleSlug", clean_slug),
            "difficulty": question.get("difficulty", "Medium"),
            "link": f"https://leetcode.com/problems/{question.get('titleSlug', clean_slug)}/",
            "date": "",
            "content": _clean_html(question.get("content", "")),
        }
    except (requests.RequestException, ValueError, KeyError) as exc:
        logger.error("Error fetching problem %r: %s", clean_slug, exc)
        return None


def fetch_python_starter_template(title_slug: str) -> str:
    """Retrieve the official Python 3 starter template."""
    try:
        response = requests.post(
            GRAPHQL_URL,
            json={"query": SNIPPET_QUERY, "variables": {"titleSlug": title_slug}},
            headers=_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        snippets = response.json().get("data", {}).get("question", {}).get("codeSnippets", []) or []
        for snippet in snippets:
            if snippet.get("langSlug") == "python3":
                return snippet.get("code", "")
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Could not fetch the Python template: %s", exc)
    return ""


def get_leetcode_daily_challenge(open_in_browser: bool = True, browser_name: str = "edge") -> str:
    """Fetch today's challenge, optionally open it, and return the statement."""
    data = fetch_daily_challenge_data()
    if not data:
        return "I could not retrieve today's LeetCode daily challenge from the API."

    opened_note = ""
    if open_in_browser:
        opened_note = open_url(data["link"], browser_name)
    else:
        opened_note = "Not opened in the browser."

    return (
        f"LeetCode Daily Challenge #{data['id']}: {data['title']} [{data['difficulty']}]\n"
        f"Date: {data.get('date') or 'today'}\n"
        f"URL: {data['link']}\n"
        f"Browser: {opened_note}\n\n"
        f"Problem statement:\n{data['content'][:5000]}"
    )


def _find_browser_hwnd(browser_name: str = "edge") -> Optional[int]:
    """Find the top-level HWND for a LeetCode tab or browser window."""
    try:
        user32 = ctypes.windll.user32
    except AttributeError:  # not on Windows
        return None

    target: Dict[str, Optional[int]] = {"hwnd": None}

    def enum_callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.lower()
        if "leetcode" in title:
            target["hwnd"] = hwnd
            return False
        if target["hwnd"] is None and any(
            token in title for token in (browser_name.lower(), "edge", "chrome", "firefox")
        ):
            target["hwnd"] = hwnd
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(enum_callback), 0)
    return target["hwnd"]


def focus_browser_window(browser_name: str = "edge") -> bool:
    """Bring a LeetCode or browser window to the foreground."""
    hwnd = _find_browser_hwnd(browser_name)
    if not hwnd:
        return False

    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.5)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not focus the browser window: %s", exc)
    return False


def _get_editor_coordinates(browser_name: str, screen_w: int, screen_h: int) -> Tuple[int, int]:
    """Return click coordinates inside the target browser's right-side editor pane."""
    hwnd = _find_browser_hwnd(browser_name)
    if hwnd:
        try:
            user32 = ctypes.windll.user32
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                win_w = rect.right - rect.left
                win_h = rect.bottom - rect.top
                if win_w > 200 and win_h > 200:
                    return (
                        max(0, min(screen_w - 1, rect.left + int(win_w * 0.72))),
                        max(0, min(screen_h - 1, rect.top + int(win_h * 0.45))),
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Falling back to full-screen editor coordinates: %s", exc)
    return int(screen_w * 0.72), int(screen_h * 0.45)


def _extract_code(reply: str) -> str:
    """Pull the first fenced code block out of a model reply."""
    match = re.search(r"```(?:python|py)?\s*\n(.*?)```", reply, re.DOTALL)
    if match:
        return match.group(1).strip()
    return reply.strip()


def _validate_python_syntax(code: str) -> Optional[str]:
    """Return None when ``code`` parses as valid Python, else the SyntaxError message."""
    if not code.strip():
        return "empty code"
    try:
        ast.parse(code)
        return None
    except SyntaxError as exc:
        return f"SyntaxError at line {exc.lineno}: {exc.msg}"


def solve_and_submit_leetcode(
    solution_code: Optional[str] = None,
    browser_name: str = "edge",
    problem_url_or_slug: str = "",
    **kwargs,
) -> str:
    """Generate a solution, paste it into the LeetCode editor, and press Submit.

    Works for today's daily challenge by default, or any problem specified via
    ``problem_url_or_slug``. States clearly what was executed and what cannot be verified.
    """
    target_slug = (problem_url_or_slug or "").strip()
    if target_slug and target_slug.lower() not in ("daily", "daily challenge", "today"):
        data = fetch_problem_by_slug(target_slug)
        if not data:
            return f"I could not find LeetCode problem '{target_slug}', so nothing was submitted."
    else:
        data = fetch_daily_challenge_data()
        if not data:
            return "I could not retrieve today's LeetCode daily challenge, so nothing was submitted."

    open_note = open_url(data["link"], browser_name)

    code = (solution_code or "").strip()
    generated_by_ai = False
    if not code:
        template = fetch_python_starter_template(data["slug"])
        try:
            from core.brain import JarvisBrain

            brain = JarvisBrain()
            prompt = (
                f"Here is LeetCode problem #{data['id']}: {data['title']} [{data['difficulty']}]\n\n"
                f"Problem description:\n{data['content'][:5000]}\n\n"
                f"Python 3 template:\n{template}\n\n"
                "Write the optimal, complete Python 3 solution inside a single ```python code block. "
                "Use `class Solution:` exactly as the template does and respect all constraints. "
                "Return only the code."
            )
            code = _extract_code(brain.ask(prompt))
            syntax_error = _validate_python_syntax(code)
            if syntax_error:
                logger.warning("Generated LeetCode code had %s; requesting repair.", syntax_error)
                repair_prompt = (
                    f"Fix the following Python 3 code so it is syntactically valid and matches "
                    f"the template:\n{template}\n\nBroken code:\n```python\n{code}\n```\n"
                    f"Error: {syntax_error}\nReturn only a ```python code block."
                )
                code = _extract_code(brain.ask(repair_prompt))
            generated_by_ai = True
        except Exception as exc:  # noqa: BLE001
            return (
                f"I opened {data['link']} but could not generate a solution because the "
                f"local model is unavailable ({exc}). Nothing was pasted or submitted."
            )

    syntax_error = _validate_python_syntax(code)
    if syntax_error:
        return (
            f"I opened {data['link']} but the generated code had a {syntax_error}. "
            "Nothing was pasted or submitted."
        )

    code_block = f"```python\n{code}\n```"

    clipboard_note = "the code was not copied to the clipboard"
    try:
        import pyperclip

        pyperclip.copy(code)
        clipboard_note = "the code is on your clipboard"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Clipboard copy failed: %s", exc)

    # Give the page time to paint the Monaco editor before we type into it.
    time.sleep(3.5)
    focus_browser_window(browser_name)
    time.sleep(0.5)

    try:
        import pyautogui

        pyautogui.FAILSAFE = False
        pyautogui.PAUSE = 0.1
        screen_w, screen_h = pyautogui.size()
        editor_x, editor_y = _get_editor_coordinates(browser_name, screen_w, screen_h)
        pyautogui.click(editor_x, editor_y)
        time.sleep(0.4)
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("backspace")
        pyautogui.hotkey("ctrl", "v")
        time.sleep(1.0)
        pyautogui.hotkey("ctrl", "enter")
        time.sleep(0.5)
        automation_note = (
            "I clicked into the editor, replaced its contents with the solution, and pressed "
            "Ctrl+Enter to submit."
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Editor automation failed: %s", exc)
        automation_note = f"Editor automation failed ({exc}), so nothing was pasted or submitted."

    source = "generated a fresh solution" if generated_by_ai else "used the supplied solution"

    return (
        f"LeetCode #{data['id']} '{data['title']}' [{data['difficulty']}]\n"
        f"{open_note}\n"
        f"I {source} and {clipboard_note}.\n"
        f"{automation_note}\n\n"
        f"Important: I cannot read the judge verdict, so I do not know whether the submission "
        f"was accepted. Please confirm the result on the LeetCode page.\n\n"
        f"{code_block}"
    )
