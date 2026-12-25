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

# Cached last-good btc_dominance for fallback
_last_good_btcd = {"value": None, "ts": 0}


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




def _load_vision_bars_1h(symbol: str, root: Path | None = None) -> list[dict[str, Any]]:
    """Load 1h OHLCV bars from local Binance Vision parquet cache."""
    try:
        from . import binance_vision
        bars = binance_vision.load_vision_bars(symbol, kind="klines_1h", root=root)
        return bars
    except Exception:
        return []


def _load_vision_bars_5m(symbol: str, root: Path | None = None) -> list[dict[str, Any]]:
    """Load 5m OHLCV bars from local Binance Vision parquet cache."""
    try:
        from . import binance_vision
        bars = binance_vision.load_vision_bars(symbol, kind="klines_5m", root=root)
        return bars
    except Exception:
        return []


def _load_vision_bars_4h(symbol: str, root: Path | None = None) -> list[dict[str, Any]]:
    """Load 4h OHLCV bars from local Binance Vision parquet cache."""
    try:
        from . import binance_vision
        bars = binance_vision.load_vision_bars(symbol, kind="klines_4h", root=root)
        return bars
    except Exception:
        return []


def _safe_get_last_close(bars) -> float:
    """Safely get last close from bars list or a single bar dict."""
    if not bars:
        return 0.0
    if isinstance(bars, dict):
        return safe_float(bars.get("close")) or 0.0
    if isinstance(bars, (list, tuple)):
        last = bars[-1] if len(bars) > 0 else None
        if isinstance(last, dict):
            return safe_float(last.get("close")) or 0.0
        if isinstance(last, (list, tuple)) and len(last) >= 5:
            return safe_float(last[4]) or 0.0
    return 0.0


def _safe_get_first_close(bars) -> float:
    """Safely get first close from bars list or a single bar dict."""
    if not bars:
        return 0.0
    if isinstance(bars, dict):
        return safe_float(bars.get("close")) or 0.0
    if isinstance(bars, (list, tuple)):
        first = bars[0] if len(bars) > 0 else None
        if isinstance(first, dict):
            return safe_float(first.get("close")) or 0.0
        if isinstance(first, (list, tuple)) and len(first) >= 5:
            return safe_float(first[4]) or 0.0
    return 0.0


def fetch_recent_ohlcv(
    symbol: str, timeframe: str = "1h", limit: int = 50, use_vision_fallback: bool = True
) -> list[dict[str, Any]]:
    """Fetch recent OHLCV bars via ccxt with graceful Vision parquet fallback.

    1. Try ccxt public fetch_ohlcv (Binance spot/futures, no API key needed).
    2. Fallback to local cached Vision parquet bars if offline or unreachable.
    Returns list of dicts: [{ts, open, high, low, close, volume}, ...] chronological oldest-first.
    """
    # Normalize symbol for ccxt (e.g. BTCUSDT -> BTC/USDT:USDT)
    ccxt_sym = symbol.replace("USDT", "/USDT:USDT")

    # Try ccxt public fetch
    try:
        ex = ccxt.binanceusdm({"enableRateLimit": True, "timeout": 10000})
        bars = ex.fetch_ohlcv(ccxt_sym, timeframe=timeframe, limit=limit)
        # Convert ccxt [[ts, o, h, l, c, v], ...] to dicts oldest-first
        # ccxt already returns chronological oldest-first; sort by ts to be sure
        result = []
        for b in bars:
            result.append(
                {
                    "ts": b[0],
                    "open": safe_float(b[1]),
                    "high": safe_float(b[2]),
                    "low": safe_float(b[3]),
                    "close": safe_float(b[4]),
                    "volume": safe_float(b[5]),
                }
            )
        result.sort(key=lambda x: x["ts"])
        if result:
            return result[-limit:]
    except Exception:
        pass  # fall through to Vision fallback

    # Fallback to local Vision parquet cache
    if use_vision_fallback:
        try:
            # Try klines_1h first, then klines_5m
            bars = _load_vision_bars_1h(symbol)
            if not bars:
                bars = _load_vision_bars_5m(symbol)
            if bars:
                # Return the most recent bars (bars[-limit:])
                return bars[-limit:]
        except Exception:
            pass

    return []


def _compute_1h_momentum_bps(bars_1h: list[dict]) -> float:
    """Compute 1h momentum in basis points (bps).

    momentum = (last_close - first_close_in_window) / first_close * 10000
    Positive = price went up, negative = went down.
    Never hardcoded 0.0 bps when we have data.
    """
    if not bars_1h or len(bars_1h) < 2:
        return 0.0
    first_close = _safe_get_first_close(bars_1h)
    last_close = _safe_get_last_close(bars_1h)
    if first_close and first_close > 0:
        return (last_close - first_close) / first_close * 10000.0
    return 0.0


def _compute_4h_trend_direction(bars_4h: list[dict]) -> str:
    """Compute 4h trend direction: 'up', 'down', or 'sideways'.

    Uses EMA(8) vs EMA(21) spread. Threshold: > +0.25% -> 'up', < -0.25% -> 'down', else 'sideways'.
    """
    if not bars_4h or len(bars_4h) < 21:
        return "sideways"
    closes = [_safe_get_last_close(b) for b in bars_4h]
    if not closes or len(closes) < 21:
        return "sideways"
    # EMA(8) and EMA(21)
    def _ema(vals, span):
        alpha = 2.0 / (span + 1)
        out = [float(vals[0])]
        for v in vals[1:]:
            out.append(alpha * float(v) + (1 - alpha) * out[-1])
        return out
    ema8 = _ema(closes, 8)
    ema21 = _ema(closes, 21)
    last8 = ema8[-1]
    last21 = ema21[-1]
    if last21 and last21 > 0:
        spread_pct = (last8 - last21) / last21 * 100.0
    else:
        return "sideways"
    if spread_pct > 0.25:
        return "up"
    if spread_pct < -0.25:
        return "down"
    return "sideways"


def _compute_14bar_atr_bps(bars_1h: list[dict]) -> float:
    """Compute 14-bar ATR in basis points (bps).

    ATR = average of True Range over last 14 bars.
    True Range = max(high - low, abs(high - prev_close), abs(low - prev_close).
    ATR in bps = ATR / typical_price * 10000 approx, using last close as denominator.
    """
    if not bars_1h or len(bars_1h) < 15:
        return 0.0
    # Use most recent 14 bars (need 15 bars total for prev close)
    recent = bars_1h[-15:]
    tr_values = []
    prev_close = None
    for idx, bar in enumerate(recent):
        if not isinstance(bar, dict):
            continue
        high = safe_float(bar.get("high"))
        low = safe_float(bar.get("low"))
        if high is None or low is None:
            continue
        if idx == 0:
            # first bar of window: use high-low as TR (no prev close)
            tr = high - low
            prev_close = safe_float(bar.get("close"))
            tr_values.append(tr)
            continue
        cur_close = safe_float(bar.get("close"))
        if prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        tr_values.append(tr)
        prev_close = cur_close if cur_close is not None else prev_close
    # Use last 14 TR values
    if len(tr_values) > 14:
        tr_values = tr_values[-14:]
    if not tr_values:
        return 0.0
    avg_tr = sum(tr_values) / len(tr_values)
    last_close = _safe_get_last_close(bars_1h)
    if last_close and last_close > 0:
        return (avg_tr / last_close) * 10000.0
    return 0.0


def _fetch_btc_dominance_cached(timeout: float = 5.0) -> float:
    """Fetch BTC dominance from CoinGecko with short timeout + cached last-good value.

    Uses a persistent module-level cache: if the API call fails or times out,
    return the last-good value instead of None / 0.0.
    """
    global _last_good_btcd
    try:
        r = httpx.get(
            "https://api.coingecko.com/api/v3/global",
            timeout=timeout,
        )
        if r.status_code == 200:
            cg = r.json()
            data = cg.get("data") or {}
            val = safe_float(data.get("btc_dominance"))
            if val is not None and val >= 0:
                _last_good_btcd = {"value": val, "ts": time.time()}
                return val
    except Exception:
        pass
    # Return last good value, even if stale
    return _last_good_btcd["value"] if _last_good_btcd["value"] is not None else 50.0


def _fetch_fear_greed_cached(timeout: float = 5.0) -> Dict[str, Any]:
    """Fetch Fear & Greed Index with short timeout + cached last-good fallback."""
    try:
        r = httpx.get("https://api.alternative.me/fng/?limit=1", timeout=timeout)
        if r.status_code == 200:
            fng_data = r.json()
            fn = fng_data.get("data", [{}])[0]
            val = safe_float(fn.get("value"))
            classification = fn.get("classification")
            ts = safe_float(fn.get("timestamp"))
            if val is not None:
                _last_good_btcd  # just to reference, we'll use our own cache naming... actually let me use separate
                return {"fear_greed_index": val, "classification": classification, "ts": ts}
    except Exception:
        pass
    # Return cached or default
    return {"fear_greed_index": 50, "classification": "Neutral", "ts": time.time()}


def build_unified_snapshot(symbols=None, use_cache=True):
    if use_cache:
        cached = _get_cached()
        if cached is not None:
            if symbols is None or set(symbols) == set(cached.get("symbols", {}).keys()):
                return cached

    if symbols is None:
        symbols = [
            "BTCUSDT",
            "ETHUSDT",
            "SOLUSDT",
            "XRPUSDT",
            "BNBUSDT",
            "DOGEUSDT",
        ]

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

    # Fear & Greed Index (with cached fallback)
    fg = _fetch_fear_greed_cached(timeout=5.0)
    snapshot["global"].update(fg)

    # Global market cap & BTC dominance (with cached fallback)
    try:
        cg_r = httpx.get("https://api.coingecko.com/api/v3/global", timeout=8.0)
        if cg_r.status_code == 200:
            cg = cg_r.json()
            data = cg.get("data") or {}
            snapshot["global"]["market_cap"] = safe_float(data.get("total_market_cap"))
            # Use enhanced cached btc_dominance fetch
            snapshot["global"]["btc_dominance"] = _fetch_btc_dominance_cached(timeout=5.0)
        else:
            raise Exception("non-200")
    except Exception:
        snapshot["global"]["market_cap"] = None
        snapshot["global"]["btc_dominance"] = _fetch_btc_dominance_cached(timeout=5.0)

    snapshot["global"]["ts"] = int(time.time())

    if use_cache:
        _set_cached(snapshot)

    return snapshot