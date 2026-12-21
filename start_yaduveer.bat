@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
  echo [YADUVEER QUANT AI] Creating Python virtual environment...
  python -m venv --system-site-packages .venv
  ".venv\Scripts\python.exe" -m pip install --quiet pywebview
)

if not exist ".venv\Scripts\pythonw.exe" (
  echo [YADUVEER QUANT AI] .venv is missing pythonw.exe. Run: python -m venv --system-site-packages .venv
  pause
  exit /b 1
)

if /I "%1"=="--headless" (
  ".venv\Scripts\python.exe" "desktop\launcher.py" --headless
) else (
  start "" ".venv\Scripts\pythonw.exe" "desktop\launcher.py" %*
)
endlocal
