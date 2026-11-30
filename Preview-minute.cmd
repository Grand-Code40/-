@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
"C:\Users\pavel_f8y7ysk\AppData\Local\Programs\Python\Python311\pythonw.exe" -B "%~dp0app.py" --preview --start 0 --file "%~1" --autorun
