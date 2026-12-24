@echo off
setlocal
title Rando Launcher - Windows Setup
echo ============================================
echo   Rando Launcher - First-Time Windows Setup
echo ============================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found on PATH.
    echo Please install Python 3.12 from https://www.python.org/downloads/
    echo and check "Add python.exe to PATH" during installation.
    echo.
    pause
    exit /b 1
)

echo Installing required Python packages (PySide6, pyz3r, websockets, Pillow)...
if exist "%~dp0requirements.txt" (
    python -m pip install --upgrade pip
    python -m pip install -r "%~dp0requirements.txt"
) else if exist "%~dp0randolauncher\requirements.txt" (
    python -m pip install --upgrade pip
    python -m pip install -r "%~dp0randolauncher\requirements.txt"
) else (
    python -m pip install --upgrade pip PySide6 pyz3r websockets Pillow
)
if errorlevel 1 (
    echo.
    echo [ERROR] Package installation failed. Check your internet connection and try again.
    pause
    exit /b 1
)

echo.
echo Setup complete! Launching Rando Launcher...
if exist "%~dp0Rando Launcher.exe" (
    start "" "%~dp0Rando Launcher.exe"
) else if exist "%~dp0rando_launcher.py" (
    start "" pythonw.exe "%~dp0rando_launcher.py"
) else (
    start "" pythonw.exe "%~dp0randolauncher\rando_launcher.py"
)
exit /b 0
