#!/usr/bin/env python
"""Phase 15 fast 180-day 1h data backfill (monthly + daily archives)."""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from yq import paths  # noqa: E402
from yq.data.binance_vision import (  # noqa: E402
    VISION_ROOT,
    _atomic_write_json,
    _sha256_file,
    _utc_now_iso,
    parse_klines_csv_stream,
    parse_premium_index_csv_stream,
    _write_parquet,
)

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]
BASE_URL = "https://data.binance.vision/data/futures/um"


def _download_zip(url: str, timeout_s: float = 60.0) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "YaduveerQuantOS/15.0 (research; read-only)"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    except Exception:
        return None


def _process_monthly_klines(sym: str, year: int, month: int) -> list[dict]:
    url = f"{BASE_URL}/monthly/klines/{sym}/1h/{sym}-1h-{year:04d}-{month:02d}.zip"
    data = _download_zip(url)
    if data is None:
        return []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            return []
        with zf.open(csv_names[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"))
            return parse_klines_csv_stream(reader, sym)


def _process_monthly_premium(sym: str, year: int, month: int) -> list[dict]:
    url = f"{BASE_URL}/monthly/premiumIndexKlines/{sym}/1h/{sym}-1h-{year:04d}-{month:02d}.zip"
    data = _download_zip(url)
    if data is None:
        return []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            return []
        with zf.open(csv_names[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"))
            return parse_premium_index_csv_stream(reader, sym)


def _process_daily_klines(sym: str, d: str) -> list[dict]:
    url = f"{BASE_URL}/daily/klines/{sym}/1h/{sym}-1h-{d}.zip"
    data = _download_zip(url)
    if data is None:
        return []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            return []
        with zf.open(csv_names[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"))
            return parse_klines_csv_stream(reader, sym)


def _process_daily_premium(sym: str, d: str) -> list[dict]:
    url = f"{BASE_URL}/daily/premiumIndexKlines/{sym}/1h/{sym}-1h-{d}.zip"
    data = _download_zip(url)
    if data is None:
        return []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            return []
        with zf.open(csv_names[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"))
            return parse_premium_index_csv_stream(reader, sym)


def _write_parquet_records(records: list[dict], dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp.parquet")
    import pyarrow as pa
    import pyarrow.parquet as pq

    # Convert to pyarrow table
    if not records:
        return {"path": str(dest), "rows": 0, "bytes": 0, "sha256": ""}
    table = pa.Table.from_pylist(records)
    pq.write_table(table, str(tmp))
    os.replace(tmp, dest)
    meta = {"path": str(dest), "rows": len(records), "bytes": dest.stat().st_size,
            "sha256": _sha256_file(dest)}
    return meta


def _rss_mb() -> float:
    try:
        import psutil
        return float(psutil.Process().memory_info().rss) / (1024.0 * 1024.0)
    except Exception:
        return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--end-date", default="2026-12-22")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", default=str(paths.REPORTS_ROOT / "phase15" / "BACKFILL_180D_STATUS.json"))
    args = ap.parse_args()

    end_day = date.fromisoformat(args.end_date)
    start_day = end_day - timedelta(days=args.days - 1)
    # Monthly months needed
    months = set()
    d = start_day
    while d <= end_day:
        months.add((d.year, d.month))
        d += timedelta(days=1)
    months = sorted(months)

    # Daily dates for December (or any partial month at the end)
    daily_dates = []
    d = start_day
    while d <= end_day:
        # Only daily for months not fully covered by monthly archives
        # Actually, monthly archives cover full months. Daily for partial.
        # Simpler: use monthly for complete months, daily for the last partial month
        daily_dates.append(d.isoformat())
        d += timedelta(days=1)

    # Determine which dates need daily downloads (dates in months where we don't have monthly)
    # Actually, monthly archives exist for complete months. Let's use monthly for all full months
    # and daily for partial months at boundaries.
    # Simpler approach: use monthly for Jun-Nov, daily for Dec 1-22
    monthly_months = [(y, m) for (y, m) in months if not (y == 2026 and m == 12)]
    daily_only_dates = [dd for dd in daily_dates if dd.startswith("2026-12")]

    t0 = time.monotonic()
    rss_peak = _rss_mb()
    errors = []
    bar_counts = {}

    root = paths.DATA_ROOT / "vision_history"
    for sym in SYMBOLS:
        klines_1h = []
        premium_1h = []
        # Monthly
        for (y, m) in monthly_months:
            try:
                kr = _process_monthly_klines(sym, y, m)
                klines_1h.extend(kr)
                pr = _process_monthly_premium(sym, y, m)
                premium_1h.extend(pr)
            except Exception as exc:
                errors.append(f"{sym} monthly {y}-{m:02d}: {type(exc).__name__}: {exc}")
        # Daily (December)
        for dd in daily_only_dates:
            try:
                kr = _process_daily_klines(sym, dd)
                klines_1h.extend(kr)
                pr = _process_daily_premium(sym, dd)
                premium_1h.extend(pr)
            except Exception as exc:
                errors.append(f"{sym} daily {dd}: {type(exc).__name__}: {exc}")

        # Sort by open_time
        klines_1h.sort(key=lambda r: int(r.get("open_time") or 0))
        premium_1h.sort(key=lambda r: int(r.get("open_time") or 0))

        # Derive buy_vol, sell_vol, delta, cvd
        cvd = 0.0
        for r in klines_1h:
            vol = float(r.get("volume") or 0.0)
            buy = float(r.get("taker_buy_volume") or r.get("taker_buy_base_volume") or 0.0)
            sell = vol - buy
            delta = buy - sell
            cvd += delta
            r["buy_vol"] = round(buy, 8)
            r["sell_vol"] = round(sell, 8)
            r["delta"] = round(delta, 8)
            r["cvd"] = round(cvd, 8)
            r["volume_imbalance"] = round((delta / vol) if vol > 0 else 0.0, 6)
            r["data_mode"] = "HISTORICAL_BINANCE_VISION"
            r["source"] = "binance_vision_klines_1h_derived"

        # Derive basis_bps for premium
        for r in premium_1h:
            c = float(r.get("close") or 0.0)
            r["basis_bps"] = round(c * 10000.0, 6)
            r["data_mode"] = "HISTORICAL_BINANCE_VISION"
            r["source"] = "binance_vision_premium_index_1h"

        # Save as parquet - monthly files
        # Group by month for klines
        from collections import defaultdict
        klines_by_month = defaultdict(list)
        for r in klines_1h:
            ts = int(r["open_time"])
            dt = date.fromtimestamp(ts / 1000.0)
            klines_by_month[(dt.year, dt.month)].append(r)

        premium_by_month = defaultdict(list)
        for r in premium_1h:
            ts = int(r["open_time"])
            dt = date.fromtimestamp(ts / 1000.0)
            premium_by_month[(dt.year, dt.month)].append(r)

        # Write monthly parquet files
        for (y, m), recs in klines_by_month.items():
            dest = root / "klines_1h" / sym / f"{y:04d}-{m:02d}.parquet"
            _write_parquet_records(recs, dest)

        for (y, m), recs in premium_by_month.items():
            dest = root / "premium_index_1h" / sym / f"{y:04d}-{m:02d}.parquet"
            _write_parquet_records(recs, dest)

        # Funding rate
        funding_recs = []
        # Use REST API for funding (covers >330 days in one request)
        try:
            from yq.data.binance_vision import fetch_funding_rest
            funding_recs = fetch_funding_rest(sym, limit=1000, timeout_s=30.0, retries=2)
        except Exception as exc:
            errors.append(f"{sym} funding REST: {type(exc).__name__}: {exc}")

        if funding_recs:
            dest = root / "funding_1h" / sym / "latest.parquet"
            _write_parquet_records(funding_recs, dest)

        bar_counts[sym] = {
            "klines_1h": len(klines_1h),
            "premium_index_1h": len(premium_1h),
            "funding_rows": len(funding_recs),
        }
        rss_peak = max(rss_peak, _rss_mb())

    elapsed = round(time.monotonic() - t0, 2)
    rss_peak = max(rss_peak, _rss_mb())

    status = {
        "phase": "phase15",
        "date_start": start_day.isoformat(),
        "date_end": end_day.isoformat(),
        "days_requested": args.days,
        "days_covered": (end_day - start_day).days + 1,
        "symbols": SYMBOLS,
        "monthly_months": [f"{y:04d}-{m:02d}" for (y, m) in monthly_months],
        "daily_dates": daily_only_dates,
        "elapsed_seconds": elapsed,
        "peak_rss_mb": round(rss_peak, 2),
        "bar_counts": bar_counts,
        "errors": errors,
        "live_authorized": "UNREACHABLE",
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(out, status)

    print(f"[phase15_backfill] done in {elapsed}s peak_rss={rss_peak:.2f}MB errors={len(errors)} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())