@echo off
title J.A.R.V.I.S. Terminal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found on PATH. Install Python 3.9+ and try again.
    pause
    exit /b 1
)

python main.py %*
pause
