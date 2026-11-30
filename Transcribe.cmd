@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "RUNS=%TRANSCRIBE_RUNS_ROOT%"
if not defined RUNS (
    set "RUNS=%LOCALAPPDATA%\Transcription"
    if exist "D:\DrawingAI_runs\." set "RUNS=D:\DrawingAI_runs"
)
set "APP=%RUNS%\transcriber-app-2026-11-01\app\Транскрипция.exe"
if not exist "%APP%" (
    echo Please run Setup.cmd first.
    pause
    exit /b 1
)
start "" "%APP%" %*
