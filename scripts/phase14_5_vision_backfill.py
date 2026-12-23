"""Phase 14.5 CLI — Fast Historical Order-Flow Backfill via Binance Data Vision."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths
from yq.data.binance_vision import (
    VISION_ROOT,
    BinanceVisionBackfiller,
    recent_archive_dates,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="Backfill Binance Data Vision 5m order-flow archives.")
    ap.add_argument("--days", type=int, default=7, help="Number of recent daily archives per symbol")
    ap.add_argument("--symbols", type=str, default="", help="Comma-separated symbols (default: config/default.json)")
    ap.add_argument("--skip-aggtrades", action="store_true", help="Skip aggTrades (klines+metrics only)")
    ap.add_argument("--output", type=str, default=str(paths.REPORTS_ROOT / "phase14_5" / "vision_backfill.json"))
    args = ap.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] if args.symbols else paths.resolve_symbols()
    dates = recent_archive_dates(args.days)
    t0 = time.monotonic()

    bf = BinanceVisionBackfiller(VISION_ROOT)
    results = {}
    for sym in symbols:
        print(f"[vision] backfilling {sym} ({len(dates)} days: {dates[0]}..{dates[-1]})...", flush=True)
        res = bf.backfill_symbol(
            sym,
            dates,
            include_aggtrades=not args.skip_aggtrades,
            include_klines=True,
            include_metrics=True,
            include_funding=True,
        )
        results[sym] = res
        print(
            f"[vision] {sym}: aggtrades_days={res['aggtrades_days']} klines_days={res['klines_days']} "
            f"metrics_days={res['metrics_days']} funding_rows={res['funding_rows']} errors={len(res['errors'])}",
            flush=True,
        )

    summary = {
        "phase": "phase14_5",
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "symbols": symbols,
        "dates": dates,
        "vision_root": str(VISION_ROOT),
        "per_symbol": results,
    }
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[vision] done in {summary['elapsed_seconds']}s -> {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
