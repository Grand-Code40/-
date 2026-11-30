@echo off
setlocal
if "%~1"=="" exit /b 1
call "%~dp0Transcribe.cmd" --preview --start 0 --file "%~f1" --autorun
