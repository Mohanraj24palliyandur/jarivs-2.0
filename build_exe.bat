@echo off
title Building J.A.R.V.I.S. Standalone Executable
cd /d "%~dp0"

echo ===================================================
echo     Compiling J.A.R.V.I.S. Standalone Windows App
echo ===================================================

where pyinstaller >nul 2>nul
if errorlevel 1 (
    echo PyInstaller was not found. Install it first:
    echo     pip install pyinstaller
    pause
    exit /b 1
)

pyinstaller --noconfirm --onedir --windowed ^
    --name "JARVIS" ^
    --add-data "config;config" ^
    --hidden-import "PySide6" ^
    --hidden-import "faster_whisper" ^
    --hidden-import "edge_tts" ^
    --hidden-import "pygame" ^
    --hidden-import "psutil" ^
    --hidden-import "sounddevice" ^
    --hidden-import "ddgs" ^
    --hidden-import "duckduckgo_search" ^
    --collect-submodules "faster_whisper" ^
    --collect-submodules "edge_tts" ^
    --collect-data "faster_whisper" ^
    ui\app.py

echo.
if errorlevel 1 (
    echo Build FAILED. Review the PyInstaller output above.
) else (
    echo Build complete. Output: dist\JARVIS\
)
echo.
pause
