@echo off
chcp 65001 >nul
set "SILENT_FLAG="
if /I "%~1"=="--silent" set "SILENT_FLAG=-Silent"
if not defined SILENT_FLAG title Maze Battle - Check for Updates
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" %SILENT_FLAG%

if not defined SILENT_FLAG (
    echo.
    pause
)
exit /b 0
