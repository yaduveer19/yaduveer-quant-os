"""Phase 14.5 CLI — Run Chronological Purged Walk-Forward Validation on Binance Vision Data."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths
from yq.data.binance_vision import VISION_ROOT
from yq.research.vision_walkforward import render_leaderboard_markdown, run_vision_walk_forward


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Phase 14.5 Vision Walk-Forward Validation.")
    ap.add_argument("--symbols", type=str, default="", help="Comma-separated symbols (default: config/default.json)")
    ap.add_argument("--folds", type=int, default=4, help="Number of chronological walk-forward folds")
    ap.add_argument("--out-dir", type=str, default=str(paths.REPORTS_ROOT / "phase14_5"))
    args = ap.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] if args.symbols else paths.resolve_symbols()
    res = run_vision_walk_forward(symbols, vision_root=VISION_ROOT, n_folds=args.folds)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evidence.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    md = render_leaderboard_markdown(res)
    (out_dir / "STRATEGY_LEADERBOARD.md").write_text(md, encoding="utf-8")
    print(md, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
