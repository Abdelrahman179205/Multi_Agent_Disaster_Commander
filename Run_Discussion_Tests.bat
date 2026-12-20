@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
 echo Install the project environment first. See README.md.
 pause
 exit /b 1
)
echo Running the real Ollama evaluation. Leave Ollama running.
".venv\Scripts\python.exe" -m evaluation.ollama_review %*
if errorlevel 1 (
 echo Evaluation did not finish. Check the message above.
 pause
 exit /b 1
)
for /f "delims=" %%D in ('dir /b /ad /o-n discussion_runs') do if exist "discussion_runs\%%D\index.html" (
 start "" "discussion_runs\%%D\index.html"
 goto done
)
:done
pause
