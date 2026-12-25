"""Silent Windows GUI entry point for YADUVEER QUANT OS (Phase 23).

Run with pythonw.exe for zero console window. It invokes desktop/launcher.py --autopilot
in the same process (no child CMD window).
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "desktop" / "launcher.py"


def main() -> None:
    sys.argv = [str(LAUNCHER), "--autopilot"] + sys.argv[1:]
    runpy.run_path(str(LAUNCHER), run_name="__main__")


if __name__ == "__main__":
    main()
