@echo off
REM One-click launcher for YADUVEER QUANT OS Desktop (Phase 18)
REM Starts the FastAPI backend + opens the Desktop UI in the default browser.
REM No API keys are stored in this file. Set them via environment variables if needed.

title YADUVEER QUANT OS
echo.
echo =========================================================
echo   YADUVEER QUANT OS - Desktop Launcher
echo =========================================================
echo.
echo Starting backend server on http://127.0.0.1:8765 ...
echo.

cd /d "%~dp0"

REM Prefer the project's virtual environment Python if available
if exist ".venv\Scripts\python.exe" (
    set "PYTHON=.venv\Scripts\python.exe"
) else if exist "python\.venv\Scripts\python.exe" (
    set "PYTHON=python\.venv\Scripts\python.exe"
) else (
    set "PYTHON=python"
)

REM Start the backend server (headless = no browser auto-open from launcher.py)
REM Phase 22: --autopilot auto-starts the Auto-Pilot loop in safe SHADOW_DRY_RUN mode.
start "YQ Backend" /min "%PYTHON%" "desktop\launcher.py" --headless --autopilot

REM Wait briefly for the server to bind
timeout /t 3 /nobreak >nul

REM Open the Desktop UI in the default browser
start "" "http://127.0.0.1:8765"

echo Backend running at http://127.0.0.1:8765
echo Desktop UI opened in default browser.
echo.
echo To stop the server, close the "YQ Backend" window or run:
echo   taskkill /F /IM python.exe
echo.
pause