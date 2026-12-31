@echo off
chcp 65001 >nul
title Maze Battle
cd /d "%~dp0"

if exist "%~dp0tools" set "PATH=%~dp0tools;%PATH%"
if exist "%~dp0..\tools\cloudflared" set "PATH=%~dp0..\tools\cloudflared;%PATH%"

REM 1. Check if shared workspace env or local .venv exists and has required packages
REM    (main.py performs the safe startup GitHub update check + subprocess relaunch without self-overwriting a running .bat)
set "PY_EXE="
if exist "..\shared_env\Scripts\python.exe" set "PY_EXE=..\shared_env\Scripts\python.exe"
if not defined PY_EXE if exist ".venv\Scripts\python.exe" set "PY_EXE=.venv\Scripts\python.exe"

if defined PY_EXE (
    "%PY_EXE%" -c "import pygame, websockets" >nul 2>nul
    if not errorlevel 1 goto :run_app
)

REM 2. If environment is missing or broken (e.g. fresh PC from a zip), sync latest files in a single pre-parsed block then run setup!
(
    if exist "%~dp0update.ps1" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" -Silent
    echo ============================================================
    echo   [!] First-time setup detected or environment needs building.
    echo   Starting 1-Click Auto-Installer...
    echo ============================================================
    echo.
    powershell -ExecutionPolicy Bypass -File "setup.ps1"
    if errorlevel 1 (
        echo.
        echo [!] Setup encountered an error.
        pause
    )
    exit /b 0
)

:run_app
"%PY_EXE%" main.py
set "APP_EXIT=%ERRORLEVEL%"
if not "%APP_EXIT%"=="0" (
    echo.
    echo ============================================================
    echo   [!] Maze Battle exited unexpectedly ^(code %APP_EXIT%^).
    echo   Crash details were written to: "%~dp0crash.log"
    echo ============================================================
    pause
    exit /b %APP_EXIT%
)
exit /b 0
