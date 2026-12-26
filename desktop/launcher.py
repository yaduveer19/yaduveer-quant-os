"""Desktop launcher: starts the local backend and opens the native app window.

Order of preference (Phase 23):
  1. pywebview native window (Edge WebView2 on Windows) - true standalone app
  2. Microsoft Edge / Chrome standalone app window (--app=URL, persistent profile)
  3. no browser tab fallback unless --browser is explicitly passed

Flags:
  --port 8765       local port (127.0.0.1 only)
  --headless        run the server only (no window)
  --no-wait         with --headless: exit cleanly after the health check
  --browser         explicitly open the default browser instead of the app window
  --autopilot       auto-start the Harness Auto-Pilot loop (safe SHADOW_DRY_RUN default)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

APP_TITLE = "YADUVEER QUANT OS"
APP_USER_MODEL_ID = "Yaduveer.QuantOS.Desktop.1"
ICON_PATH = ROOT / "desktop" / "assets" / "yaduveer_logo.ico"
LOG_PATH = ROOT / "data" / "logs" / "desktop_launcher.log"


def setup_logging() -> Path:
    """Redirect stdout/stderr to a log file under pythonw.exe (where they are None)."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        return LOG_PATH
    if sys.stdout is None or sys.stderr is None:
        try:
            stream = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
            if sys.stdout is None:
                sys.stdout = stream
            if sys.stderr is None:
                sys.stderr = stream
            print(f"--- launcher start {time.strftime('%Y-%m-%d %H:%M:%S')} ---", flush=True)
        except Exception:
            pass
    return LOG_PATH


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Set the Windows AppUserModelID so the taskbar shows the YADUVEER icon."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
        return True
    except Exception:
        return False


def pywebview_available() -> bool:
    """Return True when the optional pywebview package can be imported."""
    try:
        return importlib.util.find_spec("webview") is not None
    except Exception:
        return False


def native_window_options() -> dict:
    """Window settings for the native pywebview app window."""
    return {
        "title": APP_TITLE,
        "width": 1500,
        "height": 950,
        "min_size": (1120, 720),
        "background_color": "#0b0f17",
        "gui": "edgechromium" if sys.platform == "win32" else None,
    }


def get_hwnd(window) -> int:
    """Extract the native Win32 window handle from a pywebview Window."""
    native = getattr(window, "native", None)
    if native is None:
        return 0
    handle = getattr(native, "Handle", None)
    if handle is None:
        form = getattr(native, "window", None)
        handle = getattr(form, "Handle", None) if form is not None else None
    if handle is None:
        return 0
    try:
        return int(handle.ToInt32())
    except Exception:
        try:
            return int(handle)
        except Exception:
            return 0


def apply_window_icon(window, icon_path: Path | str | None = None) -> bool:
    """Apply yaduveer_logo.ico to the native window handle (title bar + taskbar)."""
    if sys.platform != "win32":
        return False
    path = Path(icon_path) if icon_path else ICON_PATH
    if not path.exists():
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        ICON_SMALL, ICON_BIG = 0, 1
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                      ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SendMessageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]
        hwnd = get_hwnd(window)
        if not hwnd:
            return False
        cx_small, cy_small = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)
        cx_big, cy_big = user32.GetSystemMetrics(11), user32.GetSystemMetrics(12)
        small = user32.LoadImageW(None, str(path), IMAGE_ICON, cx_small, cy_small, LR_LOADFROMFILE)
        big = user32.LoadImageW(None, str(path), IMAGE_ICON, cx_big, cy_big, LR_LOADFROMFILE)
        if small:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
        if big:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
        return bool(small or big)
    except Exception:
        return False


def app_profile_dir() -> Path:
    """Persistent browser profile directory for the Edge/Chrome app-window fallback."""
    profile = ROOT / "data" / "app_profile"
    profile.mkdir(parents=True, exist_ok=True)
    return profile


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        if port_free(port):
            return port
    raise SystemExit("No free local port found.")


def wait_health(url: str, timeout: float = 30.0, server=None, thread=None) -> bool:
    """Wait until THIS launcher's uvicorn server is bound and /api/health returns 200."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if thread is not None and not thread.is_alive():
            return False
        if server is not None and not getattr(server, "started", False):
            time.sleep(0.15)
            continue
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def find_app_browser() -> list[str] | None:
    """Return a command prefix for an Edge/Chrome app window."""
    candidates = []
    for name in ("msedge", "chrome"):
        p = shutil.which(name)
        if p:
            candidates.append(p)
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
        if not base:
            continue
        candidates += [
            os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
        ]
    for c in candidates:
        if c and os.path.exists(c):
            return [c]
    return None


def start_autopilot(url: str, interval_seconds: int = 60, min_confidence: float = 0.65) -> dict | None:
    """Auto-start the Auto-Pilot loop through the local API.

    The engine reads exchange settings from config/local_secrets.json, so it
    starts in the safe SHADOW_DRY_RUN default unless the user armed LIVE_ARMED.
    """
    body = json.dumps({"interval_seconds": int(interval_seconds), "min_confidence": float(min_confidence)}).encode("utf-8")
    req = urllib.request.Request(url + "/api/autopilot/start", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8") or "{}")
            print(f"Auto-Pilot started: {data}", flush=True)
            return data
    except Exception as exc:
        print(f"Auto-Pilot auto-start skipped ({type(exc).__name__}: {exc}).", flush=True)
        return None


def stop_autopilot(url: str, timeout: float = 5.0) -> bool:
    """Stop the Auto-Pilot loop cleanly (API first, then direct singleton stop)."""
    try:
        req = urllib.request.Request(url + "/api/autopilot/stop", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return True
    except Exception:
        pass
    try:
        from yq.harness.autopilot_loop import get_autopilot
        get_autopilot().stop()
        return True
    except Exception:
        return False


def _flush_std_streams() -> None:
    """Safely flush stdout/stderr before interpreter shutdown."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.flush()
        except Exception:
            pass


def _stop_service_scan_loop(timeout: float = 5.0) -> None:
    """Ask QuantOS's background scan thread to stop and wait briefly for it."""
    try:
        from yq import api as yq_api
        os_inst = getattr(yq_api, "_os_instance", None)
    except Exception:
        return
    if os_inst is None:
        return
    try:
        stop_ev = getattr(os_inst, "_stop", None)
        if stop_ev is not None:
            stop_ev.set()
    except Exception:
        pass
    loop_thread = getattr(os_inst, "_loop_thread", None)
    if loop_thread is not None and loop_thread.is_alive():
        try:
            loop_thread.join(timeout=timeout)
        except Exception:
            pass


def _has_live_daemon_threads() -> bool:
    """Return True if any daemon thread is still running after shutdown."""
    for th in threading.enumerate():
        if th is threading.current_thread():
            continue
        if th.daemon and th.is_alive():
            return True
    return False


def shutdown_backend(url: str, server, thread, stop_auto: bool = True, join_timeout: float = 5.0) -> None:
    """Stop the Auto-Pilot loop, uvicorn server, and scan loop cleanly before exit.

    Waiting for both the uvicorn thread and QuantOS's ``yq-scan-loop`` prevents
    Python 3.14 interpreter-shutdown stdout/stderr buffer-lock races caused by
    daemon threads still logging.
    """
    if stop_auto:
        try:
            stop_autopilot(url)
        except Exception:
            pass
    try:
        if server is not None:
            server.should_exit = True
    except Exception:
        pass
    if thread is not None and thread.is_alive():
        thread.join(timeout=join_timeout)
        if thread.is_alive():
            try:
                if server is not None:
                    server.force_exit = True
            except Exception:
                pass
            thread.join(timeout=2.0)
    _stop_service_scan_loop(timeout=join_timeout)
    _flush_std_streams()


def run_native_window(url: str) -> bool:
    """Open the standalone pywebview (Edge WebView2) window. Blocks until closed."""
    if not pywebview_available():
        print("pywebview is not installed; using the app-window fallback.", flush=True)
        return False
    try:
        import webview  # pywebview
    except Exception as exc:
        print(f"pywebview import failed ({type(exc).__name__}); using app-window fallback.", flush=True)
        return False
    opts = native_window_options()
    try:
        window = webview.create_window(
            opts["title"], url,
            width=opts["width"], height=opts["height"],
            min_size=opts["min_size"],
            background_color=opts["background_color"],
        )
        if window is None:
            return False
        start_kwargs: dict = {
            "private_mode": False,
            "storage_path": str(app_profile_dir()),
        }
        if opts["gui"]:
            start_kwargs["gui"] = opts["gui"]
        if ICON_PATH.exists():
            start_kwargs["icon"] = str(ICON_PATH)

        def _on_shown() -> None:
            apply_window_icon(window)

        webview.start(_on_shown, **start_kwargs)
        return True
    except Exception as exc:
        print(f"pywebview window failed ({type(exc).__name__}: {exc}); using app-window fallback.", flush=True)
        return False


def open_app_window(url: str) -> bool:
    """Standalone frameless Edge/Chrome --app window with a persistent profile."""
    browser = find_app_browser()
    if not browser:
        return False
    cmd = browser + [
        f"--app={url}",
        "--window-size=1500,950",
        f"--user-data-dir={app_profile_dir()}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    try:
        proc = subprocess.Popen(cmd)
        proc.wait()
        return True
    except Exception as exc:
        print(f"App window failed ({type(exc).__name__}: {exc}).", flush=True)
        return False


def main() -> None:
    setup_logging()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--no-wait", action="store_true", help="with --headless: exit after health check")
    ap.add_argument("--autopilot", action="store_true", help="auto-start the Auto-Pilot harness loop in safe mode")
    args = ap.parse_args()

    set_app_user_model_id()

    port = pick_port(args.port)
    host = "127.0.0.1"
    url = f"http://{host}:{port}"

    import uvicorn

    config = uvicorn.Config("yq.api:app", host=host, port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="yq-api", daemon=True)
    thread.start()

    if not wait_health(url, 40.0, server=server, thread=thread):
        print("Backend did not become healthy in time.", file=sys.stderr)
        shutdown_backend(url, server, thread, stop_auto=False)
        _flush_std_streams()
        if _has_live_daemon_threads():
            os._exit(1)
        sys.exit(1)

    if args.autopilot:
        start_autopilot(url)

    if args.headless:
        print(f"YADUVEER QUANT OS backend running at {url} (headless).", flush=True)
        if args.no_wait:
            shutdown_backend(url, server, thread, join_timeout=5.0)
            _flush_std_streams()
            if _has_live_daemon_threads():
                os._exit(0)
            return
        try:
            while thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
        shutdown_backend(url, server, thread, join_timeout=5.0)
        if _has_live_daemon_threads():
            os._exit(0)
        return

    if args.browser:
        webbrowser.open(url)
        print(f"Opened {url} in the default browser. Close the window or press Ctrl+C to stop.", flush=True)
        try:
            while thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
        shutdown_backend(url, server, thread, join_timeout=5.0)
        if _has_live_daemon_threads():
            os._exit(0)
        return

    opened = False
    try:
        opened = run_native_window(url)
    except KeyboardInterrupt:
        opened = True
    if not opened:
        try:
            opened = open_app_window(url)
        except KeyboardInterrupt:
            opened = True
    if not opened:
        print(f"No native window is available. Start the launcher with --browser to use the default browser ({url}).", flush=True)
    shutdown_backend(url, server, thread, join_timeout=5.0)
    if _has_live_daemon_threads():
        os._exit(0)


if __name__ == "__main__":
    main()
