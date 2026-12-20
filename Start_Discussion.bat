@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Project virtual environment missing. Create it and install requirements first.
    pause
    exit /b 1
)
echo Starting the discussion demo. Three windows will open; keep them open.
echo   Dashboard:  http://127.0.0.1:8501
echo   City map:   http://127.0.0.1:8012/
start "Commander API (port 8000)" ".venv\Scripts\python.exe" -m uvicorn api.demo:create_demo_app --factory --host 127.0.0.1 --port 8000
start "City map (port 8012)" ".venv\Scripts\python.exe" -m uvicorn api.parallel_city:create_parallel_city_app --factory --host 127.0.0.1 --port 8012
start "Dashboard (port 8501)" ".venv\Scripts\python.exe" -m streamlit run dashboard/app.py --server.port 8501 --server.headless true
timeout /t 8 /nobreak >nul
start "" "http://127.0.0.1:8012/"
start "" "http://127.0.0.1:8501"
echo.
echo Ready. To stop everything, close the three server windows.
pause
