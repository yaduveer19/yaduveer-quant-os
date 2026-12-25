# Phase 23 — True Native Windows Desktop App Window

Date: 2026-12-25
Base: `2adb7106a496c9b9845432cb4e16bbd288298f8e` (Phase 22)

## Goal

Double-clicking **YADUVEER QUANT OS** (Desktop or Start Menu) must open a true
standalone native Windows Desktop App window (pywebview / Edge WebView2):
no browser tab, no URL bar, no CMD console, custom `yaduveer_logo.ico` on the
window and taskbar, and clean backend shutdown when the window closes.

## Changes

### Part A — Native window in `desktop/launcher.py`

- `APP_TITLE = "YADUVEER QUANT OS"` (removed the `(Paper)` suffix).
- `set_app_user_model_id()` calls
  `ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Yaduveer.QuantOS.Desktop.1")`
  before any window is created, so the taskbar shows the YADUVEER icon.
- `native_window_options()`: `width=1500, height=950, min_size=(1120, 720)`,
  `background_color="#0b0f17"`, `gui="edgechromium"` on Windows.
- `run_native_window()` opens pywebview with a persistent profile under
  `data/app_profile` and passes `icon=desktop/assets/yaduveer_logo.ico`.
- `apply_window_icon()` sets `WM_SETICON` (small + big) on the native window
  handle once the window is shown.
- Fallback order: pywebview → standalone Edge/Chrome `--app=<url>` window with
  persistent profile `data/app_profile` → message only. A default browser tab is
  opened ONLY when `--browser` is passed explicitly.
- `shutdown_backend()` stops `HarnessAutopilotLoop` (`POST /api/autopilot/stop`,
  direct singleton fallback) and sets `server.should_exit = True`, then joins
  the uvicorn thread, so no zombie `python.exe` stays behind.
- `setup_logging()` redirects `sys.stdout`/`sys.stderr` to
  `data/logs/desktop_launcher.log` under `pythonw.exe` (where they are `None`).
- `--headless --no-wait` now performs a clean shutdown before exit.

### Part B — Silent Windows launcher + shortcuts

- `LAUNCH_YADUVEER_OS.bat`: starts `pythonw.exe` (or `python.exe` if missing)
  with `desktop\launcher.py --autopilot`. It no longer passes `--headless` and
  no longer opens `http://127.0.0.1:8765` in a browser.
- `desktop/launch_native.pyw`: silent GUI entry point that invokes
  `desktop/launcher.py --autopilot` in-process through `runpy` (zero console).
- `scripts/install_windows_shortcut.ps1`: Desktop and Start Menu shortcuts now
  target `pythonw.exe` directly:
  - Target: `C:\Users\nishant yadav\yaduveer-quant-ai\.venv\Scripts\pythonw.exe`
  - Arguments: `"C:\Users\nishant yadav\yaduveer-quant-ai\desktop\launcher.py" --autopilot`
  - WorkingDirectory: repo root
  - Icon: `desktop\assets\yaduveer_logo.ico`

## Verification

| Check | Result |
|---|---|
| `pywebview` installed | yes, version 6.2.1 (system Python and `.venv`) |
| Desktop shortcut | `C:\Users\nishant yadav\OneDrive\Desktop\YADUVEER QUANT OS.lnk` -> `.venv\Scripts\pythonw.exe` |
| Start Menu shortcut | `C:\Users\nishant yadav\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\YADUVEER QUANT OS.lnk` -> `.venv\Scripts\pythonw.exe` |
| `python desktop/launcher.py --headless --no-wait --autopilot` | exit code 0, auto-pilot started and stopped cleanly |
| `python -m pytest tests/test_phase23_native_desktop.py` | 10 passed, 0 failed |
| Full `pytest` | **993 passed, 1 skipped, 0 failed** (exit 0) |

## Notes

- The native window itself was not visually inspected in this session. The
  window/frame, taskbar icon, and close-to-shutdown path must be confirmed by
  double-clicking the Desktop shortcut on the Windows desktop.
- Tests use mocks/fakes only and place no real orders. Default mode remains
  `SHADOW_DRY_RUN`.
- `config/local_secrets.json` is untouched and not tracked.
