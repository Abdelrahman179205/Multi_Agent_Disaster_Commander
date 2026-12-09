@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Project virtual environment not found.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" launch_city_parallel.py
if errorlevel 1 pause
