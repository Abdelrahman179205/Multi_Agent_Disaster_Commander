@echo off
setlocal
cd /d "%~dp0"
title Disaster Commander - Team 3
echo ============================================================
echo   Multi-Agent Disaster Commander - Team 3 (SWE412)
echo   LLM planning with real agents, simulated minutes, live events
echo ============================================================
echo.
if not exist ".venv\Scripts\python.exe" (
    echo First start: creating the Python environment. This takes a few minutes.
    python -m venv .venv
    if errorlevel 1 (
        echo Python 3.12 or newer was not found. Install it from python.org and try again.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt --prefer-binary
    if errorlevel 1 (
        echo Installing the packages failed. Check the internet connection and try again.
        pause
        exit /b 1
    )
)
where ollama >nul 2>&1
if errorlevel 1 (
    echo Ollama is not installed. The Commander will use its backup rules.
    echo Install it from https://ollama.com and run:  ollama pull qwen2.5:1.5b
) else (
    ollama list
    echo.
    echo The Commander uses the largest installed qwen2.5 model.
    echo To choose one yourself:  set DISASTER_MODEL=qwen2.5:3b
)
echo.
echo Opening http://127.0.0.1:8012/dispatch/
echo Keep this window open while presenting. Press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" launch_city_parallel.py
if errorlevel 1 pause
