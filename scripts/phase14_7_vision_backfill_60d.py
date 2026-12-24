#!/usr/bin/env python
"""Phase 14.7 fast 60-day Vision backfill (klines-derived order flow)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths  # noqa: E402
from yq.data.binance_vision import (  # noqa: E402
    VISION_ROOT,
    BinanceVisionBackfiller,
    load_vision_bars,
)


def _dates(days: int, end: str) -> list[str]:
    end_day = date.fromisoformat(end)
    return [(end_day - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]


def _rss_mb() -> float:
    try:
        import psutil

        return float(psutil.Process().memory_info().rss) / (1024.0 * 1024.0)
    except Exception:
        return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--end-date", default="2026-12-22")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--vision-root", default=str(VISION_ROOT))
    ap.add_argument("--out", default=str(paths.REPORTS_ROOT / "phase14_7" / "BACKFILL_60D_STATUS.json"))
    args = ap.parse_args()

    dates = _dates(args.days, args.end_date)
    assert len(dates) == args.days
    symbols = paths.resolve_symbols()
    root = Path(args.vision_root)
    backfiller = BinanceVisionBackfiller(root=root)

    t0 = time.monotonic()
    rss_peak = _rss_mb()
    results = {}
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, len(symbols)))) as ex:
        futures = {
            ex.submit(
                backfiller.backfill_symbol,
                sym,
                dates,
                include_aggtrades=False,
                include_klines=True,
                include_metrics=True,
                include_premium_index=True,
                include_funding=True,
            ): sym
            for sym in symbols
        }
        for fut in as_completed(futures):
            sym = futures[fut]
            res = fut.result()
            results[sym] = res
            rss_peak = max(rss_peak, _rss_mb())

    elapsed = round(time.monotonic() - t0, 2)
    rss_peak = max(rss_peak, _rss_mb())

    bar_counts = {}
    for sym in symbols:
        bar_counts[sym] = {
            "klines_5m": len(load_vision_bars(sym, "klines_5m", root=root)),
            "premium_index_5m": len(load_vision_bars(sym, "premium_index_5m", root=root)),
            "metrics_5m": len(load_vision_bars(sym, "metrics_5m", root=root)),
        }

    status = {
        "phase": "phase14_7",
        "date_start": dates[0],
        "date_end": dates[-1],
        "days_requested": args.days,
        "days_covered": len(dates),
        "dates": dates,
        "symbols": symbols,
        "include_aggtrades": False,
        "include_klines": True,
        "include_metrics": True,
        "include_premium_index": True,
        "include_funding": True,
        "workers": args.workers,
        "elapsed_seconds": elapsed,
        "peak_rss_mb": round(rss_peak, 2),
        "bar_counts": bar_counts,
        "backfill_results": results,
        "live_authorized": "UNREACHABLE",
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=out.name + ".", suffix=".tmp", dir=str(out.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(status, f, indent=2, sort_keys=True, default=str)
        os.replace(tmp, out)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

    print(f"[phase14_7_backfill] done in {elapsed}s peak_rss={rss_peak:.2f}MB -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())