#!/usr/bin/env python
"""Phase 14.6 — v2 multi-timeframe (15m/1h) order-flow edge redesign runner.

Reads the stored Binance Vision archive, resamples 5m order-flow bars into 15m
and 1h bars causally, runs versioned v2 hypotheses on purged walk-forward folds
(first 70%) and a final untouched holdout (30%), for both taker (market) and
maker (limit) execution across the 4-tier cost grid. Offline research only.

Usage:
  PYTHONPATH=python python scripts/phase14_6_edge_redesign.py \
      --symbols BTCUSDT ETHUSDT SOLUSDT XRPUSDT BNBUSDT DOGEUSDT
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths  # noqa: E402
from yq.data.binance_vision import VISION_ROOT  # noqa: E402
from yq.research.vision_redesign import (  # noqa: E402
    render_leaderboard_v2_markdown,
    run_phase14_6_redesign,
)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 14.6 v2 edge redesign runner (offline research).")
    ap.add_argument("--symbols", nargs="+", default=None, help="Symbols (default: config/default.json)")
    ap.add_argument("--timeframes", default="15m,1h", help="Comma-separated timeframes (default: 15m,1h)")
    ap.add_argument("--folds", type=int, default=4)
    ap.add_argument("--purge", type=int, default=6)
    ap.add_argument("--embargo", type=int, default=6)
    ap.add_argument("--holdout-frac", type=float, default=0.30)
    ap.add_argument("--vision-root", default=str(VISION_ROOT))
    ap.add_argument("--out-dir", default=str(paths.REPORTS_ROOT / "phase14_6"))
    args = ap.parse_args()

    symbols = [s.upper() for s in (args.symbols or paths.resolve_symbols())]
    tf_map = {"15m": 15, "1h": 60}
    timeframes = []
    for tok in args.timeframes.split(","):
        key = tok.strip().lower()
        if key not in tf_map:
            raise SystemExit(f"Unsupported timeframe '{tok}' (use 15m,1h)")
        timeframes.append(tf_map[key])

    t0 = time.monotonic()
    result = run_phase14_6_redesign(
        symbols,
        vision_root=Path(args.vision_root),
        timeframes=tuple(timeframes),
        holdout_frac=args.holdout_frac,
        n_folds=args.folds,
        purge_bars=args.purge,
        embargo_bars=args.embargo,
    )
    elapsed = round(time.monotonic() - t0, 2)
    result["elapsed_seconds"] = elapsed

    out_dir = Path(args.out_dir)
    _atomic_write(out_dir / "evidence.json", json.dumps(result, indent=2))
    md = render_leaderboard_v2_markdown(result)
    _atomic_write(out_dir / "STRATEGY_LEADERBOARD_V2.md", md)
    summary = result.get("summary") or {}
    print(f"[phase14_6] done in {elapsed}s -> {out_dir}")
    print(f"[phase14_6] verdict={summary.get('verdict')} wf_trades={summary.get('total_wf_trades')} holdout_trades={summary.get('total_holdout_trades')}")
    print(f"[phase14_6] holdout_passing_edge={json.dumps(summary.get('holdout_passing_edge') or [])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
