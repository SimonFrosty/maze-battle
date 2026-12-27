@echo off
chcp 65001 >nul
title Maze Battle - 1-Click Installer
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -File "setup.ps1"
if errorlevel 1 (
    echo.
    echo [!] Setup encountered an error.
    pause
)
