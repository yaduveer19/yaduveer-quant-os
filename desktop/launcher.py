"""Desktop launcher: starts the local backend and opens the app window.

Order of preference:
  1. pywebview window (Edge WebView2 on Windows)
  2. Microsoft Edge / Chrome app window (--app=URL)
  3. default browser

Flags:
  --port 8765       local port (127.0.0.1 only)
  --headless        run the server only (no window)
  --browser         skip pywebview and open an Edge/Chrome app window or default browser
  --autopilot       auto-start the Harness Auto-Pilot loop (safe SHADOW_DRY_RUN default)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))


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


def wait_health(url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--no-wait", action="store_true", help="with --headless: exit after health check")
    ap.add_argument("--autopilot", action="store_true", help="auto-start the Auto-Pilot harness loop in safe mode")
    args = ap.parse_args()

    port = pick_port(args.port)
    host = "127.0.0.1"
    url = f"http://{host}:{port}"

    import uvicorn

    config = uvicorn.Config("yq.api:app", host=host, port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="yq-api", daemon=True)
    thread.start()

    if not wait_health(url, 40.0):
        print("Backend did not become healthy in time.", file=sys.stderr)
        sys.exit(1)

    if args.autopilot:
        start_autopilot(url)

    if args.headless:
        print(f"YADUVEER QUANT AI backend running at {url} (headless, live locked, paper only).", flush=True)
        if args.no_wait:
            return
        try:
            while thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
        server.should_exit = True
        return

    opened = False
    if not args.browser:
        try:
            import webview  # pywebview
            webview.create_window("YADUVEER QUANT AI - Quant Trading OS (Paper)", url,
                                  width=1500, height=950, min_size=(1120, 720))
            webview.start()
            opened = True
            server.should_exit = True
        except Exception as exc:  # fall back to browser app window
            print(f"pywebview unavailable ({type(exc).__name__}); using browser window.", flush=True)

    if not opened:
        browser = find_app_browser()
        if browser:
            profile = tempfile.mkdtemp(prefix="yq-edge-profile-")
            cmd = browser + [f"--app={url}", "--window-size=1500,950", f"--user-data-dir={profile}",
                             "--no-first-run", "--no-default-browser-check"]
            try:
                proc = subprocess.Popen(cmd)
                proc.wait()
                server.should_exit = True
                shutil.rmtree(profile, ignore_errors=True)
                return
            except Exception as exc:
                print(f"Browser app window failed ({exc}); opening default browser.", flush=True)
        webbrowser.open(url)
        print(f"Opened {url} in the default browser. Press Ctrl+C to stop.", flush=True)
        try:
            while thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
        server.should_exit = True


if __name__ == "__main__":
    main()
