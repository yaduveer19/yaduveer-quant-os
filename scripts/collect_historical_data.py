#!/usr/bin/env python
"""Collect real historical market data from Binance USD-M Futures REST API.

Usage:
    python scripts/collect_historical_data.py --days 30 --symbols BTCUSDT ETHUSDT
"""

import argparse
import json
import time
import hashlib
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

import urllib.request
import pandas as pd
import numpy as np

# Binance USD-M Futures base URL
BASE_URL = "https://fapi.binance.com"

# Rate limit: 2400 weight per minute. Klines = 1 weight per request.
# We'll be conservative: 1.5s between requests.
RATE_LIMIT_DELAY = 1.5

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "PAXGUSDT"]

INTERVALS = ["1m", "5m", "1h", "1d"]


def api_request(endpoint, params=None, retries=3):
    """Make a rate-limited API request with retries."""
    url = f"{BASE_URL}{endpoint}"
    if params:
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{url}?{qs}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read())
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
            else:
                raise
    return None


def collect_klines(symbol, interval, start_ms, end_ms):
    """Collect klines with pagination."""
    all_klines = []
    current_start = start_ms
    while current_start < end_ms:
        params = {
            "symbol": symbol,
            "interval": interval,
            "startTime": current_start,
            "endTime": end_ms,
            "limit": 1000,
        }
        data = api_request("/fapi/v1/klines", params)
        if not data:
            break
        all_klines.extend(data)
        # Next page starts after last kline's open time
        last_open = data[-1][0]
        current_start = last_open + 1
        if len(data) < 1000:
            break
        time.sleep(RATE_LIMIT_DELAY)
    return all_klines


def collect_funding_rates(symbol, start_ms, end_ms):
    """Collect funding rates with pagination."""
    all_rates = []
    current_start = start_ms
    while True:
        params = {
            "symbol": symbol,
            "startTime": current_start,
            "endTime": end_ms,
            "limit": 1000,
        }
        data = api_request("/fapi/v1/fundingRate", params)
        if not data:
            break
        all_rates.extend(data)
        last_time = data[-1]["fundingTime"]
        current_start = last_time + 1
        if len(data) < 1000:
            break
        time.sleep(RATE_LIMIT_DELAY)
    return all_rates


def collect_open_interest(symbol):
    """Collect current open interest (historical not available via public API)."""
    try:
        data = api_request("/fapi/v1/openInterest", {"symbol": symbol})
        return data
    except Exception as e:
        return {"error": str(e)}


def collect_agg_trades(symbol, start_ms, end_ms, max_rows=50000):
    """Collect aggregate trades (recent only, limited by API)."""
    all_trades = []
    # aggTrades endpoint only supports recent data (last 1000)
    # For historical, we use klines
    params = {
        "symbol": symbol,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": 1000,
    }
    try:
        data = api_request("/fapi/v1/aggTrades", params)
        if data:
            all_trades.extend(data)
    except Exception as e:
        print(f"  aggTrades error for {symbol}: {e}")
    return all_trades


def store_klines_parquet(symbol, interval, klines, output_dir):
    """Store klines as Parquet."""
    if not klines:
        return None
    df = pd.DataFrame(klines, columns=[
        "open_time", "open", "high", "low", "close", "volume",
        "close_time", "quote_volume", "trades", "taker_buy_base",
        "taker_buy_quote", "ignore"
    ])
    df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df["close_time"] = pd.to_datetime(df["close_time"], unit="ms", utc=True)
    for col in ["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_base", "taker_buy_quote"]:
        df[col] = df[col].astype(float)
    df["trades"] = df["trades"].astype(int)
    df["symbol"] = symbol
    df["interval"] = interval
    df["source"] = "binance_fapi_klines"
    df["collected_at"] = datetime.now(timezone.utc)

    out_dir = Path(output_dir) / "historical" / "klines" / symbol / interval
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"klines_{symbol}_{interval}.parquet"
    df.to_parquet(out_path, index=False)
    return out_path


def store_funding_parquet(symbol, rates, output_dir):
    """Store funding rates as Parquet."""
    if not rates:
        return None
    df = pd.DataFrame(rates)
    df["fundingTime"] = pd.to_datetime(df["fundingTime"], unit="ms", utc=True)
    df["fundingRate"] = df["fundingRate"].astype(float)
    df["markPrice"] = df["markPrice"].astype(float)
    df["symbol"] = symbol
    df["source"] = "binance_fapi_fundingRate"
    df["collected_at"] = datetime.now(timezone.utc)

    out_dir = Path(output_dir) / "historical" / "funding" / symbol
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"funding_{symbol}.parquet"
    df.to_parquet(out_path, index=False)
    return out_path


def compute_checksum(path):
    """Compute SHA256 checksum of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description="Collect historical market data from Binance")
    parser.add_argument("--days", type=int, default=30, help="Number of days to collect")
    parser.add_argument("--symbols", nargs="+", default=SYMBOLS, help="Symbols to collect")
    parser.add_argument("--intervals", nargs="+", default=["1h", "1d"], help="Kline intervals")
    parser.add_argument("--output", default="data/historical", help="Output directory")
    args = parser.parse_args()

    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=args.days)
    start_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)

    print(f"Collecting {args.days} days of historical data")
    print(f"From: {start_dt.isoformat()}")
    print(f"To:   {end_dt.isoformat()}")
    print(f"Symbols: {args.symbols}")
    print(f"Intervals: {args.intervals}")
    print("=" * 60)

    results = []
    for symbol in args.symbols:
        # Check if symbol is supported
        try:
            info = api_request("/fapi/v1/exchangeInfo")
            symbols_list = [s["symbol"] for s in info["symbols"]]
            if symbol not in symbols_list:
                print(f"\n{symbol}: NOT SUPPORTED by exchange, skipping")
                results.append({"symbol": symbol, "status": "NOT_SUPPORTED"})
                continue
        except Exception as e:
            print(f"\n{symbol}: Error checking exchange info: {e}")
            results.append({"symbol": symbol, "status": "ERROR", "error": str(e)})
            continue

        print(f"\n=== {symbol} ===")
        symbol_result = {"symbol": symbol, "status": "OK", "files": []}

        # Collect klines for each interval
        for interval in args.intervals:
            print(f"  Collecting klines {interval}...")
            try:
                klines = collect_klines(symbol, interval, start_ms, end_ms)
                print(f"    {len(klines)} klines collected")
                path = store_klines_parquet(symbol, interval, klines, args.output)
                if path:
                    checksum = compute_checksum(path)
                    print(f"    Stored: {path} (checksum: {checksum[:12]}...)")
                    symbol_result["files"].append({"type": "klines", "interval": interval, "rows": len(klines), "path": str(path), "checksum": checksum})
            except Exception as e:
                print(f"    ERROR: {e}")
                symbol_result["files"].append({"type": "klines", "interval": interval, "error": str(e)})

        # Collect funding rates
        print(f"  Collecting funding rates...")
        try:
            rates = collect_funding_rates(symbol, start_ms, end_ms)
            print(f"    {len(rates)} funding rates collected")
            path = store_funding_parquet(symbol, rates, args.output)
            if path:
                checksum = compute_checksum(path)
                print(f"    Stored: {path} (checksum: {checksum[:12]}...)")
                symbol_result["files"].append({"type": "funding", "rows": len(rates), "path": str(path), "checksum": checksum})
        except Exception as e:
            print(f"    ERROR: {e}")
            symbol_result["files"].append({"type": "funding", "error": str(e)})

        # Collect current open interest
        print(f"  Collecting open interest (current)...")
        try:
            oi = collect_open_interest(symbol)
            print(f"    OI: {oi}")
            symbol_result["open_interest"] = oi
        except Exception as e:
            print(f"    ERROR: {e}")
            symbol_result["open_interest"] = {"error": str(e)}

        # Collect agg trades (recent only)
        print(f"  Collecting aggregate trades (recent)...")
        try:
            trades = collect_agg_trades(symbol, start_ms, end_ms)
            print(f"    {len(trades)} agg trades collected")
            symbol_result["agg_trades_count"] = len(trades)
        except Exception as e:
            print(f"    ERROR: {e}")
            symbol_result["agg_trades_count"] = 0

        results.append(symbol_result)

    # Save collection report
    report_path = Path(args.output) / "collection_report.json"
    report = {
        "collection_time": datetime.now(timezone.utc).isoformat(),
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "days": args.days,
        "symbols_requested": args.symbols,
        "intervals": args.intervals,
        "results": results,
    }
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2, default=str)
    print(f"\nCollection report saved: {report_path}")

    # Print summary
    print("\n" + "=" * 60)
    print("COLLECTION SUMMARY")
    print("=" * 60)
    for r in results:
        status = r.get("status", "UNKNOWN")
        print(f"\n{r['symbol']}: {status}")
        if "files" in r:
            for f in r["files"]:
                if "error" in f:
                    print(f"  {f['type']}: ERROR - {f['error']}")
                else:
                    print(f"  {f['type']}: {f.get('rows', 0)} rows -> {f.get('path', 'N/A')}")
        if "open_interest" in r:
            print(f"  open_interest: {r['open_interest']}")
        if "agg_trades_count" in r:
            print(f"  agg_trades: {r['agg_trades_count']} (recent only)")


if __name__ == "__main__":
    main()
