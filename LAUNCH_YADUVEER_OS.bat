@echo off
REM One-click launcher for YADUVEER QUANT OS Desktop App (Phase 23)
REM Starts the FastAPI backend + opens the TRUE native Windows app window
REM (pywebview / Edge WebView2). Never opens a browser tab.
REM No API keys are stored in this file. Set them via environment variables if needed.

setlocal
cd /d "%~dp0"

REM Prefer the project's virtual environment pythonw.exe if available
if exist ".venv\Scripts\pythonw.exe" (
    set "PYW=.venv\Scripts\pythonw.exe"
) else if exist "python\.venv\Scripts\pythonw.exe" (
    set "PYW=python\.venv\Scripts\pythonw.exe"
) else (
    set "PYW=pythonw.exe"
)

REM Fall back to python.exe only if pythonw.exe cannot be found
where pythonw.exe >nul 2>nul
if errorlevel 1 set "PYW=python.exe"

REM Launch the native Desktop App window silently (no console, no browser tab).
REM Phase 22: --autopilot auto-starts the Auto-Pilot loop in safe SHADOW_DRY_RUN mode.
start "" "%PYW%" "desktop\launcher.py" --autopilot
endlocal
