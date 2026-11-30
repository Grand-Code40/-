@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "APP=D:\DrawingAI_runs\transcriber-app-2026-11-01\app\Транскрипция.exe"
if not exist "%APP%" (
    echo Please run Setup.cmd first.
    pause
    exit /b 1
)
start "" "%APP%" %*
