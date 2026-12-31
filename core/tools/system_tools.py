"""
Windows desktop/system tools: launch apps and URLs, close processes, telemetry.

Security note
-------------
Every previous launcher shelled out with f-strings such as
``subprocess.Popen(f"start {browser} \\"{url}\\"", shell=True)``.  Because the
URL was derived from model output (and therefore indirectly from the user or a
web page), a quote or ``&&`` inside it was a command-injection vector.  All
launches now go through argument lists or ``os.startfile`` so nothing is ever
parsed by ``cmd.exe``.
"""

from __future__ import annotations

import datetime
import logging
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
from typing import Optional

import psutil

from config.settings import BLOCKED_EXECUTABLES

logger = logging.getLogger("JARVIS.SystemTools")

#: Windows application aliases -> plain executable names (never shell strings).
APP_ALIASES = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "explorer": "explorer.exe",
    "file manager": "explorer.exe",
    "files": "explorer.exe",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "spotify": "spotify.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "control panel": "control.exe",
    "snipping tool": "snippingtool.exe",
}

WEB_ALIASES = {
    "youtube": "https://youtube.com",
    "youtube.com": "https://youtube.com",
    "google": "https://google.com",
    "google.com": "https://google.com",
    "github": "https://github.com",
    "github.com": "https://github.com",
    "leetcode": "https://leetcode.com",
    "leetcode.com": "https://leetcode.com",
    "chatgpt": "https://chatgpt.com",
    "reddit": "https://reddit.com",
    "gmail": "https://mail.google.com",
    "linkedin": "https://linkedin.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
}

#: Human name -> executable, for browsers JARVIS is allowed to drive.
BROWSER_EXES = {
    "edge": "msedge.exe",
    "msedge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "firefox": "firefox.exe",
    "brave": "brave.exe",
    "opera": "opera.exe",
}

#: Legacy mapping kept so other modules (leetcode_tools) keep importing it.
BROWSER_CMD_MAP = {key: exe.replace(".exe", "") for key, exe in BROWSER_EXES.items()}

BROWSER_PROCESSES = {
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "brave": ["brave.exe"],
    "opera": ["opera.exe"],
}

ALL_BROWSER_EXES = ["chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"]

#: Where Edge/Chrome usually live; used when the exe is not on PATH.
_BROWSER_PATH_HINTS = {
    "msedge.exe": [
        r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
        r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    ],
    "chrome.exe": [
        r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
        r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
        r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    ],
    "firefox.exe": [
        r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
        r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe",
    ],
    "brave.exe": [
        r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
    ],
}

_SAFE_EXE = re.compile(r"^[A-Za-z0-9_.\- ]+\.exe$")


# --------------------------------------------------------------------------- #
# Low-level launching
# --------------------------------------------------------------------------- #
def _resolve_executable(exe_name: str) -> Optional[str]:
    """Return a full path for an executable, checking PATH and known folders."""
    found = shutil.which(exe_name)
    if found:
        return found

    for hint in _BROWSER_PATH_HINTS.get(exe_name.lower(), []):
        candidate = os.path.expandvars(hint)
        if os.path.isfile(candidate):
            return candidate
    return None


def _is_blocked(exe_name: str) -> bool:
    return exe_name.strip().lower() in BLOCKED_EXECUTABLES


def _open_url(url: str, browser_name: Optional[str] = None) -> str:
    """Open ``url`` in the requested browser, falling back to the default one."""
    if browser_name:
        exe = BROWSER_EXES.get(browser_name.strip().lower())
        if exe:
            path = _resolve_executable(exe)
            if path:
                try:
                    subprocess.Popen([path, url], close_fds=True)
                    return f"Opened {url} in {exe.replace('.exe', '')}."
                except OSError as exc:
                    logger.warning("Could not launch %s: %s", path, exc)
            else:
                logger.info("%s not found; using the default browser instead.", exe)

    try:
        os.startfile(url)  # noqa: S606 - intentional, shell-free on Windows
        return f"Opened {url} in your default browser."
    except OSError as exc:
        return f"Could not open {url}: {exc}"


def _launch_app(exe_or_alias: str) -> bool:
    """Launch a desktop app. Returns True when the process was started."""
    if _is_blocked(exe_or_alias):
        logger.warning("Refusing to launch blocked executable %r", exe_or_alias)
        return False

    path = _resolve_executable(exe_or_alias)
    try:
        if path:
            subprocess.Popen([path], close_fds=True)
            return True
        os.startfile(exe_or_alias)  # noqa: S606 - resolves App Paths / URIs
        return True
    except OSError as exc:
        logger.warning("Could not launch %r: %s", exe_or_alias, exc)
        return False


#: Public alias – other modules should not import a private helper.
def open_url(url: str, browser_name: Optional[str] = None) -> str:
    """Open a URL in the requested (or default) browser."""
    return _open_url(url, browser_name)



def _taskkill(exe_name: str) -> bool:
    """Terminate every process with the given image name. Returns True if any died."""
    if not _SAFE_EXE.match(exe_name) or _is_blocked(exe_name):
        logger.warning("Refusing to taskkill %r", exe_name)
        return False

    try:
        result = subprocess.run(
            ["taskkill", "/F", "/IM", exe_name, "/T"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("taskkill failed for %s: %s", exe_name, exc)
        return False


# --------------------------------------------------------------------------- #
# YouTube
# --------------------------------------------------------------------------- #
def get_first_youtube_video_url(search_term: str) -> Optional[str]:
    """Resolve the direct watch URL for the top YouTube search result."""
    try:
        query = urllib.parse.quote_plus(search_term)
        request = urllib.request.Request(
            f"https://www.youtube.com/results?search_query={query}",
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
                )
            },
        )
        with urllib.request.urlopen(request, timeout=6) as response:
            html = response.read().decode("utf-8", errors="ignore")
        match = re.search(r"watch\?v=([a-zA-Z0-9_-]{11})", html)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
    except Exception as exc:
        logger.warning("Could not resolve a direct YouTube video: %s", exc)
    return None


def play_music_or_video(query: str, browser_name: str = "edge", **kwargs) -> str:
    """Search and immediately play a song, music track, or video on YouTube."""
    clean_query = (query or "").strip()
    if not clean_query:
        return "I need a song, artist, or video name to play."

    search_term = re.sub(
        r"\b(play|song|music|video|on youtube|in edge|in chrome|on|in)\b",
        "",
        clean_query,
        flags=re.IGNORECASE,
    ).strip()
    search_term = search_term or clean_query

    direct_url = get_first_youtube_video_url(search_term)
    if direct_url:
        status = _open_url(f"{direct_url}&autoplay=1", browser_name)
        return f"Playing '{search_term}' on YouTube. {status}"

    fallback = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(search_term)}"
    status = _open_url(fallback, browser_name)
    return f"I could not resolve a direct video, so I opened the YouTube search for '{search_term}'. {status}"


# --------------------------------------------------------------------------- #
# Open / close
# --------------------------------------------------------------------------- #
def open_application(target: str, browser_name: Optional[str] = None, **kwargs) -> str:
    """Open a desktop app, website, video, or fall back to a web search."""
    clean_target = (target or "").strip()
    if not clean_target:
        return "I need an application name or a website to open."

    lower_target = clean_target.lower()
    chosen_browser = (browser_name or "").strip().lower() or None

    # Anything that mentions YouTube plus a subject is a playback request.
    if "youtube" in lower_target and len(clean_target.split()) > 1:
        return play_music_or_video(clean_target, browser_name=chosen_browser or "edge")

    # Browsers by themselves.
    if lower_target in BROWSER_EXES:
        exe = BROWSER_EXES[lower_target]
        if _launch_app(exe):
            return f"Opened {exe.replace('.exe', '').title()}."
        return f"I could not find {exe} on this machine."

    # Known sites.
    if lower_target in WEB_ALIASES:
        return _open_url(WEB_ALIASES[lower_target], chosen_browser)

    if "leetcode" in lower_target:
        return _open_url("https://leetcode.com", chosen_browser)

    # Explicit URLs and domains.
    looks_like_url = lower_target.startswith(("http://", "https://", "www.")) or re.search(
        r"\.(com|org|in|net|io|edu|dev|ai|co)(/|$|\s)", lower_target
    )
    if looks_like_url:
        url = clean_target if clean_target.startswith("http") else f"https://{clean_target}"
        return _open_url(url, chosen_browser)

    # Desktop applications.
    exe = APP_ALIASES.get(lower_target)
    if exe:
        if _launch_app(exe):
            return f"Opened {clean_target} successfully."
        return f"I tried to open {clean_target}, but the executable could not be launched."

    # Last resort: a web search for whatever was asked for.
    search_url = f"https://www.google.com/search?q={urllib.parse.quote_plus(clean_target)}"
    return _open_url(search_url, chosen_browser)


def close_browser_tabs(browser_name: str = "all", **kwargs) -> str:
    """Close browser windows/tabs. ``browser_name`` may be 'all' or one browser."""
    target = (browser_name or "all").strip().lower()

    if target in ("all", "tabs", "browser", "browsers", "all tabs", "all browser tabs", ""):
        exes = ALL_BROWSER_EXES
    else:
        exes = BROWSER_PROCESSES.get(target, [f"{target}.exe"])

    closed = [exe.replace(".exe", "").capitalize() for exe in exes if _taskkill(exe)]

    if closed:
        return f"Closed all windows and tabs for: {', '.join(closed)}."
    return f"No running browser windows were found for: {browser_name}."


def close_application(app_name: str, **kwargs) -> str:
    """Close an active desktop application by name."""
    clean_name = (app_name or "").strip().lower()
    if not clean_name:
        return "I need the name of an application to close."

    if clean_name in ("browser", "tabs", "all tabs", "chrome", "edge", "firefox", "brave"):
        return close_browser_tabs(clean_name)

    exe_name = APP_ALIASES.get(clean_name, clean_name if clean_name.endswith(".exe") else f"{clean_name}.exe")

    if _is_blocked(exe_name):
        return f"I am not permitted to close {app_name}."

    if _taskkill(exe_name):
        return f"Closed {app_name} successfully."
    return f"Application '{app_name}' does not appear to be running."


# --------------------------------------------------------------------------- #
# Telemetry
# --------------------------------------------------------------------------- #
def get_system_status(**kwargs) -> str:
    """Report battery, charging state, CPU, RAM, disk, and local time."""
    now = datetime.datetime.now()
    time_str = now.strftime("%I:%M %p on %A, %B %d, %Y")

    cpu_pct = psutil.cpu_percent(interval=0.1)
    ram = psutil.virtual_memory()
    ram_used_gb = (ram.total - ram.available) / (1024**3)
    ram_total_gb = ram.total / (1024**3)

    battery = psutil.sensors_battery()
    if battery:
        plugged = "Plugged in (Charging)" if battery.power_plugged else "Running on Battery"
        battery_info = f"{battery.percent}% ({plugged})"
        # Windows frequently reports a sentinel or nonsense value here (e.g.
        # "1193046h remaining"), so only show a plausible estimate.
        seconds_left = battery.secsleft
        if (
            not battery.power_plugged
            and isinstance(seconds_left, int)
            and 0 < seconds_left < 24 * 3600
        ):
            battery_info += f", about {seconds_left // 3600}h {(seconds_left % 3600) // 60}m remaining"
    else:
        battery_info = "Desktop (no battery sensor)"

    try:
        disk = psutil.disk_usage(os.path.abspath(os.sep))
        disk_info = f"{disk.free / (1024**3):.1f} GB free of {disk.total / (1024**3):.1f} GB ({disk.percent}% used)"
    except OSError:
        disk_info = "Unavailable"

    return (
        f"Local Time: {time_str} (IST)\n"
        f"Battery: {battery_info}\n"
        f"CPU Usage: {cpu_pct}%\n"
        f"RAM: {ram_used_gb:.1f} GB used / {ram_total_gb:.1f} GB total ({ram.percent}% used)\n"
        f"Disk (C:): {disk_info}"
    )


# --------------------------------------------------------------------------- #
# Code execution
# --------------------------------------------------------------------------- #
def run_python_code(code: str, timeout: int = 8, **kwargs) -> str:
    """Run a Python snippet in a subprocess and return its output.

    This is a *convenience* sandbox for verifying algorithms, not a security
    boundary – the snippet runs with the same privileges as JARVIS.
    """
    clean_code = (code or "").strip()
    for fence in ("```python", "```py", "```"):
        if clean_code.startswith(fence):
            clean_code = clean_code[len(fence):]
            break
    if clean_code.endswith("```"):
        clean_code = clean_code[:-3]
    clean_code = clean_code.strip()

    if not clean_code:
        return "No code was provided."

    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", clean_code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1, int(timeout)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = result.stdout or ""
        if result.stderr:
            output += f"\n[Errors]:\n{result.stderr}"
        return output.strip() or "Code executed successfully (no stdout)."
    except subprocess.TimeoutExpired:
        return f"Execution timed out (exceeded {timeout}-second limit, possible infinite loop)."
    except Exception as exc:
        return f"Code execution failed: {exc}"
