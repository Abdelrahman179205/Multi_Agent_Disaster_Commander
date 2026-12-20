@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Start_Demo.bat once first. It installs everything.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pytest -q
pause
