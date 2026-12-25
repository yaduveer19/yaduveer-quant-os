"""Phase 23 tests: true native Windows Desktop App window (no browser tab, no console)."""
from __future__ import annotations

import importlib.util
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER_PATH = ROOT / "desktop" / "launcher.py"
NATIVE_PYW = ROOT / "desktop" / "launch_native.pyw"
BAT_PATH = ROOT / "LAUNCH_YADUVEER_OS.bat"
SHORTCUT_PS1 = ROOT / "scripts" / "install_windows_shortcut.ps1"
ICON_PATH = ROOT / "desktop" / "assets" / "yaduveer_logo.ico"


def _load_launcher():
    spec = importlib.util.spec_from_file_location("yq_desktop_launcher_p23", LAUNCHER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_launcher_imports_with_native_constants():
    mod = _load_launcher()
    assert mod.APP_TITLE == "YADUVEER QUANT OS"
    assert "Paper" not in mod.APP_TITLE
    assert callable(mod.set_app_user_model_id)
    assert callable(mod.apply_window_icon)
    assert callable(mod.run_native_window)
    assert callable(mod.stop_autopilot)
    assert callable(mod.shutdown_backend)
    assert callable(mod.pywebview_available)
    assert mod.APP_USER_MODEL_ID == "Yaduveer.QuantOS.Desktop.1"


def test_pywebview_is_available():
    mod = _load_launcher()
    assert mod.pywebview_available() is True


def test_app_user_model_id_helper_runs_on_windows():
    mod = _load_launcher()
    if sys.platform == "win32":
        assert mod.set_app_user_model_id() is True


def test_native_window_options_match_phase23_spec():
    mod = _load_launcher()
    opts = mod.native_window_options()
    assert opts["title"] == "YADUVEER QUANT OS"
    assert (opts["width"], opts["height"]) == (1500, 950)
    assert tuple(opts["min_size"]) == (1120, 720)
    assert opts["background_color"] == "#0b0f17"
    if sys.platform == "win32":
        assert opts["gui"] == "edgechromium"


def test_icon_asset_exists_and_is_ico():
    assert ICON_PATH.exists()
    data = ICON_PATH.read_bytes()
    assert len(data) > 1000
    assert data[:4] == b"\x00\x00\x01\x00"


def test_bat_launches_silent_native_app_not_browser():
    text = BAT_PATH.read_text(encoding="utf-8")
    lowered = text.lower()
    assert "pythonw" in lowered
    assert "desktop\\launcher.py" in lowered.replace("/", "\\").lower()
    assert "--autopilot" in lowered
    # Must NOT run headless or open a browser tab
    code_lines = [ln for ln in lowered.splitlines() if not ln.strip().startswith("rem")]
    code = "\n".join(code_lines)
    assert "--headless" not in code
    assert "http://127.0.0.1" not in code
    assert "http://localhost" not in code


def test_launch_native_pyw_exists_and_invokes_launcher_autopilot():
    assert NATIVE_PYW.exists()
    text = NATIVE_PYW.read_text(encoding="utf-8")
    assert "launcher.py" in text
    assert "--autopilot" in text
    assert "runpy" in text


def test_shortcut_script_targets_pythonw_with_autopilot_and_icon():
    text = SHORTCUT_PS1.read_text(encoding="utf-8")
    assert "pythonw.exe" in text
    assert "--autopilot" in text
    assert "yaduveer_logo.ico" in text
    assert "YADUVEER QUANT OS.lnk" in text
    assert "TargetPath = $PythonW" in text


def test_app_profile_dir_is_persistent_data_folder():
    mod = _load_launcher()
    profile = mod.app_profile_dir()
    assert profile.exists()
    assert profile == ROOT / "data" / "app_profile"


def test_launcher_headless_boot_and_clean_exit():
    port = _free_port()
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER_PATH), "--headless", "--no-wait", "--port", str(port)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr[-800:]}"
    assert "headless" in (proc.stdout + proc.stderr).lower()
