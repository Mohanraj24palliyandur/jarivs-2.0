"""
Windows "start on boot" support via a shortcut in the Startup folder.

The launcher path is derived from the project location, so moving the folder no
longer silently breaks auto-start.
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from config.settings import BASE_DIR

logger = logging.getLogger("JARVIS.Autostart")

STARTUP_FOLDER = (
    Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
)
SHORTCUT_PATH = STARTUP_FOLDER / "JARVIS.lnk"
TARGET_BAT = (BASE_DIR / "start_jarvis_gui.bat").resolve()


def is_autostart_enabled() -> bool:
    """True when the JARVIS shortcut exists in the Startup folder."""
    return SHORTCUT_PATH.exists()


def enable_autostart() -> bool:
    """Create the Startup-folder shortcut."""
    try:
        STARTUP_FOLDER.mkdir(parents=True, exist_ok=True)
        script = (
            "$shell = New-Object -ComObject WScript.Shell;"
            f"$sc = $shell.CreateShortcut('{SHORTCUT_PATH}');"
            f"$sc.TargetPath = '{TARGET_BAT}';"
            f"$sc.WorkingDirectory = '{TARGET_BAT.parent}';"
            "$sc.WindowStyle = 7;"
            "$sc.Description = 'J.A.R.V.I.S. Personal AI Desktop Agent';"
            "$sc.Save();"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            check=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        logger.info("Auto-start enabled.")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to enable auto-start: %s", exc)
        return False


def disable_autostart() -> bool:
    """Remove the Startup-folder shortcut."""
    try:
        SHORTCUT_PATH.unlink(missing_ok=True)
        logger.info("Auto-start disabled.")
        return True
    except OSError as exc:
        logger.error("Failed to disable auto-start: %s", exc)
        return False
