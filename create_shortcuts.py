"""
Create Desktop and Start Menu shortcuts for JARVIS.

Paths are resolved from this file's location, so the project can live anywhere.
Run:  python create_shortcuts.py
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TARGET_BAT = BASE_DIR / "start_jarvis_gui.bat"

PS_SCRIPT = """
$shell = New-Object -ComObject WScript.Shell

$target = '{target}'
$workdir = '{workdir}'

$desktop = [Environment]::GetFolderPath('Desktop')
$programs = [Environment]::GetFolderPath('Programs')

foreach ($dir in @($desktop, $programs)) {{
    $link = $shell.CreateShortcut((Join-Path $dir 'JARVIS.lnk'))
    $link.TargetPath = $target
    $link.WorkingDirectory = $workdir
    $link.Description = 'J.A.R.V.I.S. Desktop Command Center'
    $link.WindowStyle = 1
    $link.Save()
}}

Write-Output 'Shortcuts created on the Desktop and Start Menu.'
"""


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if not TARGET_BAT.exists():
        print(f"ERROR: launcher not found: {TARGET_BAT}", file=sys.stderr)
        return 1

    script = PS_SCRIPT.format(target=TARGET_BAT, workdir=BASE_DIR)
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
    )

    if result.stdout.strip():
        print(result.stdout.strip())
    if result.returncode != 0:
        print(f"ERROR: {result.stderr.strip()}", file=sys.stderr)
        return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
