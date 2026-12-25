"""Opt-in live public read-only probe for Phase 24 Top 15 L1/L2 venues.

Zero API keys required. Makes NO network calls unless ``--live`` is passed.
Labels every venue honestly as L1 or L2_AGGREGATED (never L3).

Usage:
    .venv\\Scripts\\python.exe scripts/phase24_data_probe.py
    .venv\\Scripts\\python.exe scripts/phase24_data_probe.py --live --symbols BTCUSDT,ETHUSDT
    .venv\\Scripts\\python.exe scripts/phase24_data_probe.py --live --top15 --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from yq.data.world_data_hub import (  # noqa: E402
    VENUE_DATA_LEVELS,
    build_top15_reference_snapshot,
    fetch_reference_venues_data,
    load_top15_universe,
)


def parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Opt-in live public read-only probe for Top 15 crypto L1/L2 venues."
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Actually query public read-only exchange endpoints (no auth/keys used).",
    )
    parser.add_argument(
        "--top15",
        action="store_true",
        help="Probe all 15 symbols from config/top15_universe.json (default: 6 default_enabled).",
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default="",
        help="Comma-separated canonical symbols to probe (e.g. BTCUSDT,ETHUSDT).",
    )
    parser.add_argument(
        "--refs-only",
        action="store_true",
        help="Probe only Coinbase, Deribit, and Kraken Futures L2_AGGREGATED reference feeds.",
    )
    parser.add_argument("--timeout", type=float, default=3.0, help="Per-request timeout in seconds.")
    parser.add_argument("--depth", type=int, default=5, help="Order-book depth to parse.")
    parser.add_argument("--json", action="store_true", help="Print full JSON payload.")
    return parser.parse_args(argv)


def _select_symbols(args: argparse.Namespace, uni: Dict[str, Any]) -> List[str]:
    if args.symbols.strip():
        return [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if args.top15:
        return list(uni.get("symbols") or [])
    return list(uni.get("default_symbols") or [])


def _print_table(symbols: List[str], venues_by_sym: Dict[str, Dict[str, Any]], venue_order: List[str]) -> None:
    header = f"{'SYMBOL':<10} {'VENUE':<16} {'LEVEL':<14} {'OK':<4} {'BID':>12} {'ASK':>12} {'SPRD_BPS':>9}  NOTE"
    print(header)
    print("-" * len(header))
    for sym in symbols:
        row = venues_by_sym.get(sym) or {}
        for v in venue_order:
            d = row.get(v) or {}
            lvl = d.get("data_level") or VENUE_DATA_LEVELS.get(v, "L1")
            ok = bool(d.get("available")) if "available" in d else (d.get("last") is not None)
            bid = d.get("bid")
            ask = d.get("ask")
            sprd = d.get("bid_ask_spread_bps")
            note = d.get("error") or d.get("instrument") or d.get("source") or ""
            bid_s = f"{bid:,.4f}" if isinstance(bid, (int, float)) else "-"
            ask_s = f"{ask:,.4f}" if isinstance(ask, (int, float)) else "-"
            sprd_s = f"{sprd:.2f}" if isinstance(sprd, (int, float)) else "-"
            print(f"{sym:<10} {v:<16} {lvl:<14} {('YES' if ok else 'NO'):<4} {bid_s:>12} {ask_s:>12} {sprd_s:>9}  {note}")


def main(argv: List[str] | None = None) -> int:
    args = parse_args(argv)
    uni = load_top15_universe()
    symbols = _select_symbols(args, uni)

    if not args.live:
        summary = {
            "mode": "dry_run",
            "message": "Pass --live to query public read-only endpoints (no API keys used).",
            "source": uni.get("source"),
            "fallback": uni.get("fallback"),
            "l3_available": False,
            "selected_symbols": symbols,
            "venue_data_levels": uni.get("venue_data_levels"),
        }
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print("Phase 24 Data Probe (DRY-RUN — no network calls made)")
            print(f"  Universe source : {summary['source']} (fallback={summary['fallback']})")
            print(f"  L3 available    : {summary['l3_available']} (honest L1/L2_AGGREGATED only)")
            print(f"  Symbols ({len(symbols):>2})    : {', '.join(symbols)}")
            print("  Venues          : " + ", ".join(f"{k}={v}" for k, v in VENUE_DATA_LEVELS.items()))
            print("  Run with --live to probe public endpoints.")
        return 0

    if args.refs_only:
        refs = fetch_reference_venues_data(symbols, timeout=args.timeout, depth=args.depth, universe=uni)
        venue_order = ["coinbase", "deribit", "kraken_futures"]
        by_sym: Dict[str, Dict[str, Any]] = {
            sym: {v: (refs.get(v) or {}).get(sym, {}) for v in venue_order}
            for sym in symbols
        }
        payload: Dict[str, Any] = {
            "mode": "live_refs_only",
            "l3_available": False,
            "venue_data_levels": {v: VENUE_DATA_LEVELS[v] for v in venue_order},
            "symbols": by_sym,
        }
    else:
        snap = build_top15_reference_snapshot(
            symbols=symbols,
            include_core_venues=True,
            timeout=args.timeout,
            depth=args.depth,
            use_cache=False,
        )
        venue_order = ["binance", "bybit", "delta_india", "hyperliquid", "coinbase", "deribit", "kraken_futures"]
        by_sym = snap.get("symbols") or {}
        payload = {"mode": "live_full", **snap}

    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        _print_table(symbols, by_sym, venue_order)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
