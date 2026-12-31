"""
Desktop automation tools for J.A.R.V.I.S.:
- Volume, brightness, and media playback controls
- Screenshots and window management
- Clipboard read/write
- Recursive file search and smart folder organization
- Lock screen
"""

from __future__ import annotations

import ctypes
import datetime
import fnmatch
import logging
import os
import shutil
import subprocess
from ctypes import wintypes
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from config.settings import BASE_DIR, DATA_DIR
from core.tools.file_tools import PathNotAllowed, _check_readable, _check_writable, _expand

logger = logging.getLogger("JARVIS.DesktopTools")

SCREENSHOTS_DIR = DATA_DIR / "screenshots"

# Win32 virtual key codes for media & volume keys
_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF
_VK_MEDIA_NEXT = 0xB0
_VK_MEDIA_PREV = 0xB1
_VK_MEDIA_STOP = 0xB2
_VK_MEDIA_PLAY_PAUSE = 0xB3
_KEYEVENTF_KEYUP = 0x0002

_SKIP_SEARCH_DIRS = {"__pycache__", ".git", ".venv", "venv", "node_modules", "$recycle.bin", "appdata"}

_CATEGORY_EXTENSIONS: Dict[str, Tuple[str, ...]] = {
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".csv", ".xlsx", ".xls", ".pptx", ".ppt"),
    "Images": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic"),
    "Videos": (".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv"),
    "Audio": (".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"),
    "Code": (".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".yaml", ".yml", ".java", ".cpp", ".c", ".h", ".sql", ".sh", ".ps1"),
    "Installers": (".exe", ".msi", ".msix", ".bat"),
}


def _tap_virtual_key(vk_code: int, repeat: int = 1) -> None:
    """Send a hardware media/volume key event via Win32 user32.keybd_event."""
    user32 = ctypes.windll.user32
    for _ in range(max(1, repeat)):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, _KEYEVENTF_KEYUP, 0)


# --------------------------------------------------------------------------- #
# Hardware & Media Controls
# --------------------------------------------------------------------------- #
def control_volume(action: str = "mute", steps: int = 5, **kwargs) -> str:
    """Adjust Windows system audio volume ('up', 'down', 'mute', 'unmute', 'toggle')."""
    clean_action = (action or "mute").strip().lower()
    count = max(1, min(int(steps or 5), 25))

    try:
        if clean_action in ("up", "increase", "louder", "raise"):
            _tap_virtual_key(_VK_VOLUME_UP, repeat=count)
            return f"Increased system volume ({count} steps)."
        if clean_action in ("down", "decrease", "quieter", "lower"):
            _tap_virtual_key(_VK_VOLUME_DOWN, repeat=count)
            return f"Decreased system volume ({count} steps)."
        if clean_action in ("mute", "unmute", "toggle"):
            _tap_virtual_key(_VK_VOLUME_MUTE, repeat=1)
            return f"Toggled system audio mute ({clean_action})."
        return f"Unsupported volume action '{action}'. Use 'up', 'down', or 'mute'."
    except Exception as exc:  # noqa: BLE001
        logger.error("Volume control failed: %s", exc)
        return f"Could not adjust volume: {exc}"


def set_brightness(level: int, **kwargs) -> str:
    """Set laptop display brightness percentage (0 to 100) via Windows WMI."""
    try:
        pct = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return f"Invalid brightness level '{level}'. Provide a number between 0 and 100."

    script = (
        f"$m = Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods -ErrorAction Stop; "
        f"$m.WmiSetBrightness(1, {pct})"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            return f"Display brightness set to {pct}%."
        detail = (res.stderr or res.stdout or "").strip()
        return f"Brightness adjustment is not supported on this display ({detail[:150]})."
    except Exception as exc:  # noqa: BLE001
        return f"Failed to set brightness: {exc}"


def media_control(action: str = "play_pause", **kwargs) -> str:
    """Control active media playback ('play_pause', 'play', 'pause', 'next', 'previous', 'stop')."""
    clean = (action or "play_pause").strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "play": _VK_MEDIA_PLAY_PAUSE,
        "pause": _VK_MEDIA_PLAY_PAUSE,
        "play_pause": _VK_MEDIA_PLAY_PAUSE,
        "toggle": _VK_MEDIA_PLAY_PAUSE,
        "next": _VK_MEDIA_NEXT,
        "skip": _VK_MEDIA_NEXT,
        "previous": _VK_MEDIA_PREV,
        "prev": _VK_MEDIA_PREV,
        "back": _VK_MEDIA_PREV,
        "stop": _VK_MEDIA_STOP,
    }
    vk = mapping.get(clean)
    if vk is None:
        return f"Unsupported media action '{action}'. Use 'play_pause', 'next', 'previous', or 'stop'."

    try:
        _tap_virtual_key(vk)
        return f"Sent media command: {clean}."
    except Exception as exc:  # noqa: BLE001
        return f"Failed to send media command: {exc}"


# --------------------------------------------------------------------------- #
# Screenshots & Window Management
# --------------------------------------------------------------------------- #
def take_screenshot(filename: Optional[str] = None, open_after: bool = False, **kwargs) -> str:
    """Capture a full-screen screenshot into the JARVIS screenshots folder."""
    try:
        from PIL import ImageGrab
    except ImportError as exc:
        return f"Screenshot unavailable (Pillow not installed: {exc})."

    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    raw_name = (filename or f"screenshot_{stamp}").strip()
    safe_name = re_safe_filename(raw_name)
    if not safe_name.lower().endswith(".png"):
        safe_name += ".png"

    dest = SCREENSHOTS_DIR / safe_name
    try:
        image = ImageGrab.grab()
        image.save(str(dest), format="PNG")
        width, height = image.size
        if open_after:
            try:
                os.startfile(str(dest))  # noqa: S606
            except OSError:
                pass
        return f"Saved screenshot ({width}x{height}) to: {dest}"
    except Exception as exc:  # noqa: BLE001
        logger.error("Screenshot capture failed: %s", exc)
        return f"Could not capture screenshot: {exc}"


def re_safe_filename(name: str) -> str:
    """Sanitize a filename without directory traversal."""
    base = Path(name).name
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in base)
    return cleaned.strip("._") or "screenshot"


def _enumerate_windows() -> List[Tuple[int, str]]:
    """Return a list of (hwnd, title) for visible top-level windows."""
    try:
        user32 = ctypes.windll.user32
    except AttributeError:
        return []

    windows: List[Tuple[int, str]] = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title and title not in ("Program Manager", "Settings"):
            windows.append((hwnd, title))
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return windows


def manage_window(action: str = "list", window_title: str = "", **kwargs) -> str:
    """List open desktop windows or focus/maximize/minimize/restore a window by title."""
    clean_action = (action or "list").strip().lower()
    windows = _enumerate_windows()

    if clean_action == "list":
        if not windows:
            return "No visible application windows detected."
        lines = [f"- {title}" for _hwnd, title in windows[:25]]
        return "Open windows:\n" + "\n".join(lines)

    needle = (window_title or "").strip().lower()
    if not needle:
        return "Provide part of the window title to target (e.g. 'vscode', 'edge', 'spotify')."

    matches = [(hwnd, title) for hwnd, title in windows if needle in title.lower()]
    if not matches:
        return f"No open window matched '{window_title}'."

    hwnd, title = matches[0]
    user32 = ctypes.windll.user32
    try:
        if clean_action == "focus":
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return f"Focused window: {title}"
        if clean_action == "maximize":
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
            user32.SetForegroundWindow(hwnd)
            return f"Maximized window: {title}"
        if clean_action == "minimize":
            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            return f"Minimized window: {title}"
        if clean_action == "restore":
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            return f"Restored window: {title}"
        return f"Unsupported window action '{action}'. Use 'list', 'focus', 'maximize', 'minimize', or 'restore'."
    except Exception as exc:  # noqa: BLE001
        return f"Window control failed for '{title}': {exc}"


def lock_screen(**kwargs) -> str:
    """Lock the Windows workstation immediately."""
    try:
        ok = ctypes.windll.user32.LockWorkStation()
        return "Workstation locked." if ok else "Could not lock workstation."
    except Exception as exc:  # noqa: BLE001
        return f"Lock screen failed: {exc}"


# --------------------------------------------------------------------------- #
# Clipboard Automation
# --------------------------------------------------------------------------- #
def get_clipboard(max_chars: int = 4000, **kwargs) -> str:
    """Read the current text contents of the Windows clipboard."""
    try:
        import pyperclip

        content = pyperclip.paste() or ""
    except Exception as exc:  # noqa: BLE001
        return f"Could not read clipboard: {exc}"

    if not content.strip():
        return "Clipboard is currently empty."
    if len(content) > max_chars:
        return content[:max_chars] + f"\n... [Truncated: {len(content) - max_chars} more chars]"
    return content


def set_clipboard(text: str, **kwargs) -> str:
    """Copy text to the Windows clipboard."""
    try:
        import pyperclip

        pyperclip.copy(text or "")
        return f"Copied {len(text or '')} characters to clipboard."
    except Exception as exc:  # noqa: BLE001
        return f"Could not write to clipboard: {exc}"


def manage_clipboard(action: str = "read", text: str = "", **kwargs) -> str:
    """Read or write the Windows clipboard ('read' or 'write')."""
    clean = (action or "read").strip().lower()
    if clean in ("write", "copy", "set"):
        return set_clipboard(text)
    return get_clipboard()


# --------------------------------------------------------------------------- #
# Smart File Search & Folder Organization
# --------------------------------------------------------------------------- #
def find_files(pattern: str, folder: Optional[str] = None, max_results: int = 20, **kwargs) -> str:
    """Search for files matching a name/glob across Desktop, Documents, Downloads, or a folder."""
    needle = (pattern or "").strip()
    if not needle:
        return "Provide a file name or pattern to search for (e.g. 'resume', '*.py')."

    has_wildcards = any(ch in needle for ch in ("*", "?"))
    glob_pattern = needle.lower() if has_wildcards else f"*{needle.lower()}*"
    limit = max(1, min(int(max_results or 20), 50))

    roots: List[Path] = []
    if folder and folder.strip():
        try:
            target = _expand(folder).resolve()
            _check_readable(target)
            if not target.exists():
                return f"Search folder does not exist: {folder}"
            roots.append(target)
        except PathNotAllowed as exc:
            return str(exc)
        except (OSError, ValueError) as exc:
            return f"Invalid folder '{folder}': {exc}"
    else:
        home = Path.home()
        for candidate in (home / "Desktop", home / "Documents", home / "Downloads", BASE_DIR):
            if candidate.exists():
                try:
                    _check_readable(candidate.resolve())
                    roots.append(candidate.resolve())
                except PathNotAllowed:
                    continue

    hits: List[str] = []
    seen: set[Path] = set()

    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_SEARCH_DIRS]
            for name in filenames:
                if fnmatch.fnmatch(name.lower(), glob_pattern):
                    full = Path(dirpath) / name
                    if full in seen:
                        continue
                    seen.add(full)
                    try:
                        size_kb = full.stat().st_size / 1024
                        hits.append(f"- {full} ({size_kb:.1f} KB)")
                    except OSError:
                        hits.append(f"- {full}")
                    if len(hits) >= limit:
                        return f"Found {len(hits)}+ matches (showing first {limit}):\n" + "\n".join(hits)

    if not hits:
        return f"No files matching '{pattern}' were found."
    return f"Found {len(hits)} file(s):\n" + "\n".join(hits)


def _categorize_extension(ext: str) -> str:
    lowered = ext.lower()
    for category, extensions in _CATEGORY_EXTENSIONS.items():
        if lowered in extensions:
            return category
    return "Other"


def _unique_destination(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suffix, parent = dest.stem, dest.suffix, dest.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def organize_folder(folder_path: str = "~/Downloads", dry_run: bool = False, **kwargs) -> str:
    """Sort top-level files in a folder into categorized subfolders (Documents, Images, Code, etc.)."""
    try:
        target = _expand(folder_path or "~/Downloads").resolve()
        _check_writable(target)
    except PathNotAllowed as exc:
        return str(exc)
    except (OSError, ValueError) as exc:
        return f"Invalid folder '{folder_path}': {exc}"

    if not target.exists() or not target.is_dir():
        return f"Folder does not exist: {folder_path}"

    counts: Dict[str, int] = {}
    moved = 0

    for item in sorted(target.iterdir()):
        if not item.is_file():
            continue
        # Leave hidden files and Windows desktop shortcuts untouched
        if item.name.startswith(".") or item.suffix.lower() in (".lnk", ".ini"):
            continue

        category = _categorize_extension(item.suffix)
        counts[category] = counts.get(category, 0) + 1
        if not dry_run:
            dest_dir = target / category
            dest_dir.mkdir(exist_ok=True)
            dest = _unique_destination(dest_dir / item.name)
            try:
                shutil.move(str(item), str(dest))
                moved += 1
            except OSError as exc:
                logger.warning("Could not move %s: %s", item.name, exc)

    if not counts:
        return f"No loose files needed organizing in {target}."

    breakdown = ", ".join(f"{cat}: {cnt}" for cat, cnt in sorted(counts.items()))
    if dry_run:
        return f"[Dry Run] Would organize {sum(counts.values())} file(s) in {target} -> {breakdown}"
    return f"Organized {moved} file(s) in {target} -> {breakdown}"
