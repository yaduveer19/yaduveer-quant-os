"""World Data Hub — multi-exchange open-source ccxt snapshots + public macro/sentiment.

Provides unified per-symbol feature dictionaries plus a global macro block.
Uses ONLY public read-only endpoints. No API keys needed for data fetch.
Graceful offline fallback when any venue is unreachable.
5-minute TTL cache + graceful offline fallback.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import ccxt
import httpx

from ..core import safe_float

# Simple in-memory cache with 5-min TTL
_cache = {"data": None, "ts": 0, "ttl": 300}


def _get_cached():
    if _cache["data"] is not None and (time.time() - _cache["ts"]) < _cache["ttl"]:
        return _cache["data"]
    return None


def _set_cached(data):
    _cache["data"] = data
    _cache["ts"] = time.time()


def _fetch_price_bid_ask(exchange, symbol, timeout=8.0):
    try:
        exchange.timeout = int(timeout * 1000)
        t = exchange.fetch_ticker(symbol)
        if isinstance(t, dict):
            last = safe_float(t.get("last"))
            bid = safe_float(t.get("bid"))
            ask = safe_float(t.get("ask"))
            spread_bps = None
            if bid and ask and bid > 0 and ask > 0:
                spread_bps = ((ask - bid) / ((ask + bid) / 2.0) * 10000.0)
            return {"last": last, "bid": bid, "ask": ask, "bid_ask_spread_bps": spread_bps}
    except Exception:
        pass
    return {"last": None, "bid": None, "ask": None, "bid_ask_spread_bps": None}


def _fetch_24h_volume(exchange, symbol, timeout=8.0):
    try:
        exchange.timeout = int(timeout * 1000)
        t = exchange.fetch_ticker(symbol)
        if isinstance(t, dict):
            return safe_float(t.get("baseVolume"))
    except Exception:
        pass
    return None


def _fetch_funding_rate(exchange, symbol, timeout=5.0):
    import threading
    result = {}
    def _fetch():
        try:
            exchange.timeout = int(timeout * 1000)
            fr = exchange.fetch_funding_rate(symbol)
            if isinstance(fr, dict):
                result["rate"] = safe_float(fr.get("fundingRate"))
        except Exception:
            pass
    t = threading.Thread(target=_fetch, daemon=True)
    t.start()
    t.join(timeout=timeout + 1)
    if t.is_alive():
        return None
    return result.get("rate")


def build_unified_snapshot(symbols=None, use_cache=True):
    if use_cache:
        cached = _get_cached()
        if cached is not None:
            # If symbols match, return cached; otherwise rebuild
            if symbols is None or set(symbols) == set(cached.get("symbols", {}).keys()):
                return cached

    if symbols is None:
        symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT", "DOGEUSDT"]

    exchanges = {}
    for name, cls in [("binance", ccxt.binance), ("bybit", ccxt.bybit)]:
        try:
            ex = cls({"enableRateLimit": True, "timeout": 8000})
            exchanges[name] = ex
        except Exception:
            pass
    # OKX: skipped (unreachable from this network; graceful fallback)

    snapshot = {"symbols": {}, "global": {}}

    for sym in symbols:
        snapshot["symbols"][sym] = {}
        for ex_name, ex in exchanges.items():
            t = _fetch_price_bid_ask(ex, sym)
            vol = _fetch_24h_volume(ex, sym)
            fr = _fetch_funding_rate(ex, sym)
            snapshot["symbols"][sym][ex_name] = {
                "last": t["last"],
                "bid_ask_spread_bps": t["bid_ask_spread_bps"],
                "volume_24h": vol,
                "funding_rate": fr,
            }
        basis = {}
        ex_names = list(exchanges.keys())
        for i in range(len(ex_names)):
            for j in range(i + 1, len(ex_names)):
                a, b = ex_names[i], ex_names[j]
                la = snapshot["symbols"][sym].get(a, {}).get("last")
                lb = snapshot["symbols"][sym].get(b, {}).get("last")
                if la is not None and lb is not None and la > 0 and lb > 0:
                    basis[f"{a}_vs_{b}"] = ((la - lb) / lb) * 10000.0
                else:
                    basis[f"{a}_vs_{b}"] = None
        snapshot["symbols"][sym]["basis_bps"] = basis

    # Fear & Greed Index
    try:
        fng_r = httpx.get("https://api.alternative.me/fng/?limit=1", timeout=8.0)
        if fng_r.status_code == 200:
            fng_data = fng_r.json()
            fn = fng_data.get("data", [{}])[0]
            snapshot["global"]["fear_greed_index"] = safe_float(fn.get("value"))
            snapshot["global"]["fear_greed_classification"] = fn.get("classification")
            snapshot["global"]["fear_greed_ts"] = safe_float(fn.get("timestamp"))
        else:
            raise Exception("non-200")
    except Exception:
        snapshot["global"]["fear_greed_index"] = 50
        snapshot["global"]["fear_greed_classification"] = "Neutral"
        snapshot["global"]["fear_greed_ts"] = int(time.time())

    # Global market cap & BTC dominance
    try:
        cg_r = httpx.get("https://api.coingecko.com/api/v3/global", timeout=8.0)
        if cg_r.status_code == 200:
            cg = cg_r.json()
            data = cg.get("data") or {}
            snapshot["global"]["market_cap"] = safe_float(data.get("total_market_cap"))
            snapshot["global"]["btc_dominance"] = safe_float(data.get("btc_dominance"))
        else:
            raise Exception("non-200")
    except Exception:
        snapshot["global"]["market_cap"] = None
        snapshot["global"]["btc_dominance"] = None

    snapshot["global"]["ts"] = int(time.time())

    if use_cache:
        _set_cached(snapshot)

    return snapshot
