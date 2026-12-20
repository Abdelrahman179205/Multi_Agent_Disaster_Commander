@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run Start_Demo.bat once first. It installs everything.
    pause
    exit /b 1
)
echo Part 1: all policies on the same unseen seeds, with the rule planner (about 10 minutes).
".venv\Scripts\python.exe" -m evaluation.dispatch_benchmark
echo.
echo Part 2 (optional): the LLM against the rules on 6 incidents. Needs Ollama.
choice /m "Run part 2 now"
if errorlevel 2 goto done
".venv\Scripts\python.exe" -m evaluation.dispatch_benchmark --llm 6
:done
echo Results: evaluation\results\dispatch\RESULTS.md
pause
