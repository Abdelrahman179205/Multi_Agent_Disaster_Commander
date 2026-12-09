@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Project virtual environment missing. Create it and install requirements first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" launch_command_center.py
if errorlevel 1 pause
