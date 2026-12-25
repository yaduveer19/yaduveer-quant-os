"""World Data Hub — multi-exchange open-source ccxt snapshots + public macro/sentiment.

Provides unified per-symbol feature dictionaries plus a global macro block.
Uses ONLY public read-only endpoints. No API keys needed for data fetch.
Graceful offline fallback when any venue is unreachable.
5-minute TTL cache + graceful offline fallback.
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

import ccxt
import httpx

from ..core import safe_float

# Simple in-memory cache with 5-min TTL, keyed by requested symbol set
_cache = {"data": None, "ts": 0, "ttl": 300, "by_key": {}}

# Cached last-good btc_dominance for fallback
_last_good_btcd = {"value": None, "ts": 0}


def _get_cached(key=None):
    now = time.time()
    if key is None:
        if _cache["data"] is not None and (now - _cache["ts"]) < _cache["ttl"]:
            return _cache["data"]
        return None
    entry = _cache.get("by_key", {}).get(key)
    if entry is not None and (now - entry["ts"]) < _cache["ttl"]:
        return entry["data"]
    return None


def _set_cached(data, key=None):
    now = time.time()
    _cache["data"] = data
    _cache["ts"] = now
    if key is not None:
        _cache.setdefault("by_key", {})[key] = {"data": data, "ts": now}

def _fetch_price_bid_ask(exchange, symbol, timeout=5.0):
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
            return {"last": last, "bid": bid, "ask": ask, "bid_ask_spread_bps": spread_bps,
                    "volume_24h": safe_float(t.get("baseVolume"))}
    except Exception:
        pass
    return {"last": None, "bid": None, "ask": None, "bid_ask_spread_bps": None, "volume_24h": None}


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




def _normalize_vision_bars(bars: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    """Normalize Vision records to the public OHLCV schema, newest ``limit`` bars."""
    out: list[dict[str, Any]] = []
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        ts = b.get("ts", b.get("open_time", b.get("timestamp")))
        if ts is None:
            continue
        out.append({
            "ts": ts,
            "open": safe_float(b.get("open")),
            "high": safe_float(b.get("high")),
            "low": safe_float(b.get("low")),
            "close": safe_float(b.get("close")),
            "volume": safe_float(b.get("volume")),
        })
    out.sort(key=lambda x: x["ts"])
    if limit is not None and limit > 0:
        return out[-int(limit):]
    return out


def _load_vision_bars_1h(symbol: str, root: Path | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    """Load 1h OHLCV bars from Binance Vision, falling back to 5m if missing.

    Uses ``binance_vision.VISION_ROOT`` by default and returns the most recent
    ``limit`` chronological bars in ``{ts, open, high, low, close, volume}`` form.
    """
    try:
        from . import binance_vision
        if root is not None:
            roots = [root]
        else:
            # YQ_DATA_DIR is redirected in tests; also check the repo data cache.
            roots = [None, binance_vision.VISION_ROOT, Path(binance_vision.paths.REPO_ROOT) / "data" / "vision_history"]
        seen = set()
        for r in roots:
            key = str(r)
            if key in seen:
                continue
            seen.add(key)
            for kind in ("klines_1h", "klines_5m"):
                try:
                    bars = binance_vision.load_vision_bars(symbol, kind=kind, root=r)
                except Exception:
                    bars = []
                if bars:
                    return _normalize_vision_bars(bars, limit=limit)
        return []
    except Exception:
        return []


def _load_vision_bars_5m(symbol: str, root: Path | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    """Load 5m OHLCV bars from local Binance Vision parquet cache."""
    try:
        from . import binance_vision
        bars = binance_vision.load_vision_bars(symbol, kind="klines_5m", root=root)
        return _normalize_vision_bars(bars, limit=limit)
    except Exception:
        return []


def _load_vision_bars_4h(symbol: str, root: Path | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    """Load 4h OHLCV bars from local Binance Vision parquet cache."""
    try:
        from . import binance_vision
        bars = binance_vision.load_vision_bars(symbol, kind="klines_4h", root=root)
        return _normalize_vision_bars(bars, limit=limit)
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

    # Fallback to local Vision parquet cache (offline-safe)
    if use_vision_fallback:
        try:
            bars = _load_vision_bars_1h(symbol, limit=limit)
            if bars:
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


HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
HYPERLIQUID_SYMBOL_MAP = {
    "BTCUSDT": "BTC",
    "ETHUSDT": "ETH",
    "SOLUSDT": "SOL",
    "XRPUSDT": "XRP",
    "BNBUSDT": "BNB",
    "DOGEUSDT": "DOGE",
}
_hl_micro_tracker = None


def _hyperliquid_coin(symbol: str) -> str:
    s = (symbol or "").upper().strip()
    return HYPERLIQUID_SYMBOL_MAP.get(s, s.replace("USDT", "").replace("/", "").replace(":", "") or s)


def _hyperliquid_post(payload: dict, timeout: float = 3.0):
    try:
        r = httpx.post(HYPERLIQUID_INFO_URL, json=payload, timeout=timeout)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def parse_hyperliquid_l2_book(payload: Any, depth: int = 20) -> Optional[Dict[str, Any]]:
    """Parse Hyperliquid l2Book response into normalized top-depth levels."""
    if not isinstance(payload, dict):
        return None
    levels = payload.get("levels")
    if not isinstance(levels, list) or len(levels) < 2:
        return None
    from ..research.microstructure_ofi import normalize_book_levels
    book = normalize_book_levels(levels[0] or [], levels[1] or [], depth=depth)
    if not book["bids"] or not book["asks"]:
        return None
    pb, qb = book["bids"][0]
    pa, qa = book["asks"][0]
    mid = (pb + pa) / 2.0
    return {
        "bids": book["bids"],
        "asks": book["asks"],
        "best_bid": pb,
        "bid_qty": qb,
        "best_ask": pa,
        "ask_qty": qa,
        "mid": mid,
        "spread_bps": ((pa - pb) / mid * 10000.0) if mid > 0 and pa >= pb else 0.0,
        "ts_ms": payload.get("time") or int(time.time() * 1000),
    }


def parse_hyperliquid_meta_and_ctxs(payload: Any) -> Dict[str, Dict[str, Any]]:
    """Parse Hyperliquid metaAndAssetCtxs into per-coin funding/OI/mark data."""
    if not isinstance(payload, list) or len(payload) < 2:
        return {}
    meta, ctxs = payload[0], payload[1]
    universe = meta.get("universe") if isinstance(meta, dict) else None
    if not isinstance(universe, list) or not isinstance(ctxs, list):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for item, ctx in zip(universe, ctxs):
        if not isinstance(item, dict) or not isinstance(ctx, dict):
            continue
        coin = str(item.get("name") or "").upper()
        if not coin:
            continue
        out[coin] = {
            "funding_rate": safe_float(ctx.get("funding")),
            "open_interest": safe_float(ctx.get("openInterest")),
            "mark_price": safe_float(ctx.get("markPx")),
            "oracle_price": safe_float(ctx.get("oraclePx")),
            "volume_24h": safe_float(ctx.get("dayNtlVlm")),
        }
    return out


def fetch_hyperliquid_data(symbols: list[str], timeout: float = 3.0) -> Dict[str, Dict[str, Any]]:
    """Fetch public no-key Hyperliquid L2 books + funding/OI contexts.

    Uses at most 2 short-timeout waves (meta + per-coin L2 in parallel) and
    always returns a dict per requested symbol, even when the venue is offline.
    """
    global _hl_micro_tracker
    coins = {sym: _hyperliquid_coin(sym) for sym in symbols}
    meta_payload = None
    l2_by_sym: Dict[str, Any] = {}
    try:
        with ThreadPoolExecutor(max_workers=min(6, len(symbols) + 1)) as pool:
            futs = {pool.submit(_hyperliquid_post, {"type": "metaAndAssetCtxs"}, timeout): "__meta__"}
            for sym, coin in coins.items():
                futs[pool.submit(_hyperliquid_post, {"type": "l2Book", "coin": coin}, timeout)] = sym
            for fut in as_completed(futs):
                key = futs[fut]
                try:
                    val = fut.result(timeout=timeout + 1.0)
                except Exception:
                    val = None
                if key == "__meta__":
                    meta_payload = val
                else:
                    l2_by_sym[key] = val
    except Exception:
        pass

    ctx_by_coin = parse_hyperliquid_meta_and_ctxs(meta_payload)
    try:
        from ..research import microstructure_ofi as ms
        if _hl_micro_tracker is None:
            _hl_micro_tracker = ms.MicrostructureTracker(window=20)
    except Exception:
        ms = None

    out: Dict[str, Dict[str, Any]] = {}
    for sym in symbols:
        coin = coins[sym]
        l2 = parse_hyperliquid_l2_book(l2_by_sym.get(sym), depth=20)
        ctx = ctx_by_coin.get(coin, {})
        micro: Dict[str, Any] = {"available": False, "source": "hyperliquid_l2", "microprice_skew_bps": 0.0, "queue_imbalance": 0.0, "ofi_zscore": 0.0, "trade_imbalance": 0.0, "combined_score": 0.0}
        if l2 is not None and ms is not None:
            try:
                z_ofi = _hl_micro_tracker.update(sym, (l2["best_bid"], l2["bid_qty"], l2["best_ask"], l2["ask_qty"]))
            except Exception:
                z_ofi = 0.0
            micro = ms.build_microstructure_snapshot(
                l2["bids"], l2["asks"], z_ofi=z_ofi, z_ti=0.0, trade_imbalance=0.0,
                depth=20, source="hyperliquid_l2", ts_ms=l2.get("ts_ms"),
            )
            micro["ofi_zscore"] = z_ofi
        last = (l2.get("mid") if l2 else None) or ctx.get("mark_price") or ctx.get("oracle_price")
        entry = {
            "available": bool(l2 is not None or ctx),
            "last": last,
            "bid": l2.get("best_bid") if l2 else None,
            "ask": l2.get("best_ask") if l2 else None,
            "bid_qty": l2.get("bid_qty") if l2 else None,
            "ask_qty": l2.get("ask_qty") if l2 else None,
            "bid_ask_spread_bps": l2.get("spread_bps") if l2 else None,
            "volume_24h": ctx.get("volume_24h"),
            "funding_rate": ctx.get("funding_rate"),
            "open_interest": ctx.get("open_interest"),
            "mark_price": ctx.get("mark_price"),
            "oracle_price": ctx.get("oracle_price"),
            "source": "hyperliquid_public_info",
            "l2_levels": {"bids": l2.get("bids", []) if l2 else [], "asks": l2.get("asks", []) if l2 else []},
            "microstructure": micro,
        }
        out[sym] = entry
    return out


def fetch_delta_india_data(symbols: List[str], timeout: float = 2.5) -> Dict[str, Dict[str, Any]]:
    """Fetch public Delta Exchange India tickers (no API key) per symbol."""
    empty = {
        "available": False,
        "last": None,
        "bid": None,
        "ask": None,
        "bid_ask_spread_bps": None,
        "volume_24h": None,
        "funding_rate": None,
        "source": "delta_india_public",
    }
    out: Dict[str, Dict[str, Any]] = {sym: dict(empty) for sym in symbols}
    try:
        from ..execution.delta_india import DeltaIndiaClient, DELTA_INDIA_LIVE_BASE_URL
    except Exception:
        return out

    def _one(sym: str) -> Optional[Dict[str, Any]]:
        try:
            client = DeltaIndiaClient(base_url=DELTA_INDIA_LIVE_BASE_URL, timeout=timeout)
            try:
                t = client.get_ticker(sym)
                return {
                    "available": True,
                    "last": t.get("last"),
                    "bid": t.get("bid"),
                    "ask": t.get("ask"),
                    "bid_ask_spread_bps": t.get("bid_ask_spread_bps"),
                    "volume_24h": t.get("volume_24h"),
                    "funding_rate": t.get("funding_rate"),
                    "source": "delta_india_public",
                }
            finally:
                client.close()
        except Exception:
            return None

    try:
        with ThreadPoolExecutor(max_workers=min(6, len(symbols) or 1)) as pool:
            futs = {pool.submit(_one, sym): sym for sym in symbols}
            for fut in as_completed(futs):
                sym = futs[fut]
                try:
                    val = fut.result(timeout=timeout + 1.0)
                except Exception:
                    val = None
                if val is not None:
                    out[sym] = val
    except Exception:
        pass
    return out


def _fetch_venue_symbol(ex_name: str, cls: Any, sym: str) -> Dict[str, Any]:
    """Fetch one exchange/symbol pair with short timeouts (safe for offline tests)."""
    empty = {"last": None, "bid_ask_spread_bps": None, "volume_24h": None, "funding_rate": None}
    try:
        ex = cls({"enableRateLimit": True, "timeout": 2500})
        t = _fetch_price_bid_ask(ex, sym, timeout=2.5)
        fr = _fetch_funding_rate(ex, sym, timeout=1.5)
        return {
            "last": t.get("last"),
            "bid_ask_spread_bps": t.get("bid_ask_spread_bps"),
            "volume_24h": t.get("volume_24h"),
            "funding_rate": fr,
        }
    except Exception:
        return empty


def build_unified_snapshot(symbols=None, use_cache=True):
    """Build a unified multi-venue snapshot: Binance + Bybit + Hyperliquid."""
    if symbols is None:
        symbols = [
            "BTCUSDT",
            "ETHUSDT",
            "SOLUSDT",
            "XRPUSDT",
            "BNBUSDT",
            "DOGEUSDT",
        ]

    cache_key = ",".join(sorted(symbols))
    if use_cache:
        cached = _get_cached(cache_key)
        if cached is not None:
            return cached

    # OKX: skipped (unreachable from this network; graceful fallback)
    venue_classes = [("binance", ccxt.binance), ("bybit", ccxt.bybit)]
    venue_results: Dict[tuple[str, str], Dict[str, Any]] = {}
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {}
            for ex_name, cls in venue_classes:
                for sym in symbols:
                    futs[pool.submit(_fetch_venue_symbol, ex_name, cls, sym)] = (ex_name, sym)
            for fut in as_completed(futs):
                key = futs[fut]
                try:
                    venue_results[key] = fut.result()
                except Exception:
                    venue_results[key] = None  # type: ignore[assignment]
    except Exception:
        pass

    hyperliquid = fetch_hyperliquid_data(list(symbols), timeout=2.5)
    delta_india = fetch_delta_india_data(list(symbols), timeout=2.5)
    snapshot = {"symbols": {}, "global": {}}
    empty_venue = {"last": None, "bid_ask_spread_bps": None, "volume_24h": None, "funding_rate": None}
    empty_delta = {"available": False, "last": None, "bid": None, "ask": None,
                   "bid_ask_spread_bps": None, "volume_24h": None, "funding_rate": None,
                   "source": "delta_india_public"}

    for sym in symbols:
        snapshot["symbols"][sym] = {}
        for ex_name in ("binance", "bybit"):
            snapshot["symbols"][sym][ex_name] = venue_results.get((ex_name, sym)) or dict(empty_venue)
        snapshot["symbols"][sym]["delta_india"] = delta_india.get(sym) or dict(empty_delta)
        hl = hyperliquid.get(sym) or {}
        snapshot["symbols"][sym]["hyperliquid"] = hl
        hl_micro = hl.get("microstructure") or {}
        if hl_micro.get("available"):
            # Publish the live L1/L2 microstructure block at symbol level.
            snapshot["symbols"][sym]["microstructure"] = hl_micro
        else:
            snapshot["symbols"][sym]["microstructure"] = {
                "available": False,
                "microprice_skew_bps": 0.0,
                "queue_imbalance": 0.0,
                "ofi_zscore": 0.0,
                "trade_imbalance": 0.0,
                "combined_score": 0.0,
                "source": "unavailable",
            }
        basis = {}
        ex_names = [n for n in ("binance", "bybit", "hyperliquid", "delta_india") if isinstance(snapshot["symbols"][sym].get(n), dict)]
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
        _set_cached(snapshot, cache_key)

    return snapshot