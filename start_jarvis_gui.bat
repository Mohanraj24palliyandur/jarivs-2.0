@echo off
title J.A.R.V.I.S.
rem Launch the desktop command center from this script's own folder so the
rem project can be moved anywhere (no hardcoded D:\jarvis).
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 (
    echo Python was not found on PATH. Install Python 3.9+ and try again.
    pause
    exit /b 1
)

if not exist "ui\app.py" (
    echo Could not find ui\app.py next to this launcher.
    pause
    exit /b 1
)

start "" pythonw "ui\app.py"
exit
