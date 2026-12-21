"""Public market-data adapters (no API keys, no order placement).

Verified working from this machine on 2026-12-21:
  - Binance USD-M futures REST (fapi.binance.com)
  - Binance spot REST (api.binance.com / data-api.binance.vision)
  - Bybit V5 linear public REST (api.bybit.com)
  - Deribit public index (deribit.com)
OKX V5 is implemented but was unreachable from this network on 2026-12-21.
Hyperliquid and vendor feeds are not implemented in Phase 1.

Only read-only public endpoints are called. Live trading is locked.
"""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import httpx

from . import quant as q
from .core import log, now_ms, safe_float

BINANCE_FAPI = "https://fapi.binance.com"
BINANCE_SPOT = "https://api.binance.com"
BINANCE_VISION = "https://data-api.binance.vision"
BYBIT = "https://api.bybit.com"
DERIBIT = "https://www.deribit.com"
OKX = "https://www.okx.com"

BYBIT_INTERVAL = {
    "1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30",
    "1h": "60", "2h": "120", "4h": "240", "6h": "360", "12h": "720", "1d": "D",
}
OI_PERIODS = {"1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"}


class MarketDataClient:
    def __init__(self, timeout: float = 12.0) -> None:
        # Force IPv4: on this machine the first IPv6 connection attempt to Binance
        # stalls for 15-20 s before falling back. local_address="0.0.0.0" keeps the
        # socket AF_INET, which made the first request ~0.4 s instead of ~20 s.
        transport = httpx.HTTPTransport(
            local_address="0.0.0.0",
            limits=httpx.Limits(max_connections=24, max_keepalive_connections=12),
            retries=1,
        )
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "YADUVEER-QUANT-AI/0.1 public-data research"},
            follow_redirects=True,
        )
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()
        self._status: dict[str, dict] = {}

    # ------------------------------------------------------------- core fetch
    def _mark(self, source: str, ok: bool, ms: float, error: str | None = None) -> None:
        prev = self._status.get(source, {})
        entry = {
            "source": source,
            "ok": ok,
            "latency_ms": round(ms, 1),
            "last_attempt_ms": now_ms(),
            "last_ok_ms": now_ms() if ok else prev.get("last_ok_ms"),
            "last_error": None if ok else (error or "error")[:200],
            "ok_count": prev.get("ok_count", 0) + (1 if ok else 0),
            "error_count": prev.get("error_count", 0) + (0 if ok else 1),
        }
        self._status[source] = entry

    def _get(self, source: str, base: str, path: str, params: dict | None = None, ttl: float = 4.0):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        url = f"{base}{path}"
        key = url + "?" + urlencode(sorted(params.items()))
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] > now:
                return hit[1]
        t0 = time.perf_counter()
        try:
            r = self._client.get(url, params=params)
            if r.status_code in (418, 429, 500, 502, 503, 504):
                # one polite retry for rate limits / transient server errors
                time.sleep(0.8)
                r = self._client.get(url, params=params)
            ms = (time.perf_counter() - t0) * 1000.0
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            ctype = r.headers.get("content-type", "")
            if "json" not in ctype.lower():
                raise RuntimeError("non-JSON response (blocked or HTML error page)")
            data = r.json()
            if isinstance(data, dict) and isinstance(data.get("code"), int) and data["code"] < 0:
                raise RuntimeError(f"API error {data.get('code')}: {data.get('msg')}")
            self._mark(source, True, ms)
            with self._lock:
                self._cache[key] = (now + ttl, data)
            return data
        except Exception as exc:  # network, JSON, HTTP errors -> recorded, None returned
            ms = (time.perf_counter() - t0) * 1000.0
            msg = str(exc) or f"{type(exc).__name__} (timeout or connection reset)"
            self._mark(source, False, ms, msg)
            return None

    def source_status(self) -> list[dict]:
        with self._lock:
            return sorted(self._status.values(), key=lambda s: s["source"])

    def binance_server_time(self, timeout: float = 4.0) -> int | None:
        """Official USD-M server time endpoint (GET /fapi/v1/time), never cached.

        Read-only public endpoint used only to estimate local clock offset.
        """
        t0 = time.perf_counter()
        try:
            r = self._client.get(f"{BINANCE_FAPI}/fapi/v1/time", timeout=timeout)
            ms = (time.perf_counter() - t0) * 1000.0
            if r.status_code != 200 or "json" not in r.headers.get("content-type", "").lower():
                raise RuntimeError(f"HTTP {r.status_code}")
            data = r.json()
            server_ms = int(data["serverTime"])
            self._mark("binance_server_time", True, ms)
            return server_ms
        except Exception as exc:
            ms = (time.perf_counter() - t0) * 1000.0
            self._mark("binance_server_time", False, ms, str(exc) or type(exc).__name__)
            return None

    # ------------------------------------------------------------- Binance USD-M
    def binance_klines(self, symbol: str, interval: str = "5m", limit: int = 300, ttl: float = 5.0):
        data = self._get("binance_futures_klines", BINANCE_FAPI, "/fapi/v1/klines",
                         {"symbol": symbol, "interval": interval, "limit": min(int(limit), 1500)}, ttl)
        if not isinstance(data, list):
            return None
        out = []
        for k in data:
            try:
                out.append({
                    "open_time": int(k[0]), "open": float(k[1]), "high": float(k[2]),
                    "low": float(k[3]), "close": float(k[4]), "volume": float(k[5]),
                    "close_time": int(k[6]), "quote_volume": float(k[7]), "trades": int(k[8]),
                    "taker_buy_base": float(k[9]), "taker_buy_quote": float(k[10]),
                })
            except (IndexError, TypeError, ValueError):
                continue
        return out or None

    def binance_spot_klines(self, symbol: str, interval: str = "5m", limit: int = 2):
        data = self._get("binance_spot_klines", BINANCE_SPOT, "/api/v3/klines",
                         {"symbol": symbol, "interval": interval, "limit": limit}, 5.0)
        if not isinstance(data, list) or not data:
            return None
        return {"close": safe_float(data[-1][4]), "close_time": int(data[-1][6])}

    def binance_ticker(self, symbol: str):
        d = self._get("binance_ticker_24h", BINANCE_FAPI, "/fapi/v1/ticker/24hr", {"symbol": symbol}, 4.0)
        if not isinstance(d, dict) or "lastPrice" not in d:
            return None
        return {
            "last": safe_float(d.get("lastPrice")),
            "change_pct": safe_float(d.get("priceChangePercent")),
            "high_24h": safe_float(d.get("highPrice")),
            "low_24h": safe_float(d.get("lowPrice")),
            "quote_volume_24h": safe_float(d.get("quoteVolume")),
            "open_interest_contracts": safe_float(d.get("openInterest")),
            "time_ms": d.get("closeTime"),
        }

    def binance_book_ticker(self, symbol: str):
        d = self._get("binance_book_ticker", BINANCE_FAPI, "/fapi/v1/ticker/bookTicker", {"symbol": symbol}, 1.5)
        if not isinstance(d, dict) or "bidPrice" not in d:
            return None
        return {
            "bid": safe_float(d.get("bidPrice")), "bid_qty": safe_float(d.get("bidQty")),
            "ask": safe_float(d.get("askPrice")), "ask_qty": safe_float(d.get("askQty")),
            "time_ms": d.get("time"), "update_id": d.get("lastUpdateId"),
        }

    def binance_depth(self, symbol: str, limit: int = 20):
        d = self._get("binance_depth", BINANCE_FAPI, "/fapi/v1/depth", {"symbol": symbol, "limit": limit}, 1.5)
        if not isinstance(d, dict) or "bids" not in d:
            return None
        bids = [[float(p), float(q)] for p, q in d.get("bids", []) if float(q) > 0]
        asks = [[float(p), float(q)] for p, q in d.get("asks", []) if float(q) > 0]
        if not bids or not asks:
            return None
        return {"bids": bids, "asks": asks, "last_update_id": d.get("lastUpdateId"), "time_ms": d.get("E")}

    def binance_depth_snapshot(self, symbol: str, limit: int = 1000):
        """Official REST depth snapshot for L2 book reconstruction (no cache).

        Valid limits per Binance docs: 5, 10, 20, 50, 100, 500, 1000 (weight 2..20).
        Levels are kept as strings so the local book applies them exactly.
        """
        try:
            lim = int(limit)
        except (TypeError, ValueError):
            lim = 1000
        lim = 1000 if lim > 500 else (500 if lim > 100 else (100 if lim > 50 else 50))
        d = self._get("binance_depth_snapshot", BINANCE_FAPI, "/fapi/v1/depth",
                      {"symbol": symbol.upper(), "limit": lim}, 0.0)
        if not isinstance(d, dict) or "bids" not in d or "asks" not in d or "lastUpdateId" not in d:
            return None
        return {
            "last_update_id": int(d["lastUpdateId"]),
            "bids": d.get("bids") or [], "asks": d.get("asks") or [],
            "event_ts_ms": d.get("E"), "transaction_ts_ms": d.get("T"),
            "limit": lim, "receive_ts_ms": now_ms(),
        }

    def binance_premium_index(self, symbol: str):
        d = self._get("binance_premium_index", BINANCE_FAPI, "/fapi/v1/premiumIndex", {"symbol": symbol}, 4.0)
        if not isinstance(d, dict) or "markPrice" not in d:
            return None
        return {
            "mark": safe_float(d.get("markPrice")), "index": safe_float(d.get("indexPrice")),
            "funding_rate": safe_float(d.get("lastFundingRate")),
            "next_funding_time": d.get("nextFundingTime"), "time_ms": d.get("time"),
        }

    def binance_open_interest(self, symbol: str):
        d = self._get("binance_open_interest", BINANCE_FAPI, "/fapi/v1/openInterest", {"symbol": symbol}, 5.0)
        if not isinstance(d, dict) or "openInterest" not in d:
            return None
        return {"open_interest": safe_float(d.get("openInterest")), "time_ms": d.get("time")}

    def binance_oi_hist(self, symbol: str, period: str = "5m", limit: int = 12):
        if period not in OI_PERIODS:
            period = "5m"
        d = self._get("binance_oi_hist", BINANCE_FAPI, "/futures/data/openInterestHist",
                      {"symbol": symbol, "period": period, "limit": limit}, 15.0)
        if not isinstance(d, list) or not d:
            return None
        return [
            {"ts": x.get("timestamp"), "oi": safe_float(x.get("sumOpenInterest")),
             "oi_value": safe_float(x.get("sumOpenInterestValue"))}
            for x in d
        ]

    def binance_long_short(self, symbol: str, period: str = "5m"):
        if period not in OI_PERIODS:
            period = "5m"
        d = self._get("binance_long_short_ratio", BINANCE_FAPI, "/futures/data/globalLongShortAccountRatio",
                      {"symbol": symbol, "period": period, "limit": 1}, 20.0)
        if not isinstance(d, list) or not d:
            return None
        x = d[-1]
        return {
            "long_account": safe_float(x.get("longAccount")),
            "short_account": safe_float(x.get("shortAccount")),
            "long_short_ratio": safe_float(x.get("longShortRatio")),
            "ts": x.get("timestamp"),
        }

    def binance_taker_ratio(self, symbol: str, period: str = "5m"):
        if period not in OI_PERIODS:
            period = "5m"
        d = self._get("binance_taker_ratio", BINANCE_FAPI, "/futures/data/takerlongshortRatio",
                      {"symbol": symbol, "period": period, "limit": 1}, 20.0)
        if not isinstance(d, list) or not d:
            return None
        x = d[-1]
        return {
            "buy_sell_ratio": safe_float(x.get("buySellRatio")),
            "buy_vol": safe_float(x.get("buyVol")), "sell_vol": safe_float(x.get("sellVol")),
            "ts": x.get("timestamp"),
        }

    def binance_funding_history(self, symbol: str, limit: int = 8):
        d = self._get("binance_funding_history", BINANCE_FAPI, "/fapi/v1/fundingRate",
                      {"symbol": symbol, "limit": limit}, 60.0)
        if not isinstance(d, list):
            return None
        return [{"ts": x.get("fundingTime"), "rate": safe_float(x.get("fundingRate"))} for x in d]

    # ------------------------------------------------------------- Bybit V5
    def bybit_klines(self, symbol: str, interval: str = "5m", limit: int = 2):
        iv = BYBIT_INTERVAL.get(interval, "5")
        d = self._get("bybit_klines", BYBIT, "/v5/market/kline",
                      {"category": "linear", "symbol": symbol, "interval": iv, "limit": min(int(limit), 1000)}, 5.0)
        if not isinstance(d, dict) or d.get("retCode") != 0:
            return None
        rows = (d.get("result") or {}).get("list") or []
        out = []
        for row in reversed(rows):
            try:
                out.append({
                    "open_time": int(row[0]), "open": float(row[1]), "high": float(row[2]),
                    "low": float(row[3]), "close": float(row[4]), "volume": float(row[5]),
                })
            except (IndexError, TypeError, ValueError):
                continue
        return out or None

    def bybit_ticker(self, symbol: str):
        d = self._get("bybit_ticker", BYBIT, "/v5/market/tickers",
                      {"category": "linear", "symbol": symbol}, 4.0)
        if not isinstance(d, dict) or d.get("retCode") != 0:
            return None
        rows = (d.get("result") or {}).get("list") or []
        if not rows:
            return None
        x = rows[0]
        return {
            "last": safe_float(x.get("lastPrice")), "mark": safe_float(x.get("markPrice")),
            "index": safe_float(x.get("indexPrice")), "funding_rate": safe_float(x.get("fundingRate")),
            "change_pct": (safe_float(x.get("price24hPcnt")) or 0.0) * 100.0,
            "open_interest": safe_float(x.get("openInterest")),
            "open_interest_value": safe_float(x.get("openInterestValue")),
            "time_ms": d.get("time"),
        }

    # ------------------------------------------------------------- Deribit
    def deribit_index(self, asset: str = "btc"):
        d = self._get("deribit_index", DERIBIT, "/api/v2/public/get_index_price",
                      {"index_name": f"{asset.lower()}_usd"}, 5.0)
        if not isinstance(d, dict):
            return None
        res = d.get("result") or {}
        return {"index": safe_float(res.get("index_price")), "time_ms": now_ms()}

    # ------------------------------------------------------------- OKX (unreachable here)
    def okx_candles(self, inst_id: str = "BTC-USDT-SWAP", bar: str = "5m", limit: int = 2):
        d = self._get("okx_candles", OKX, "/api/v5/market/candles",
                      {"instId": inst_id, "bar": bar, "limit": limit}, 5.0)
        if not isinstance(d, dict) or d.get("code") != "0":
            return None
        rows = d.get("data") or []
        out = []
        for row in reversed(rows):
            try:
                out.append({
                    "open_time": int(row[0]), "open": float(row[1]), "high": float(row[2]),
                    "low": float(row[3]), "close": float(row[4]), "volume": float(row[5]),
                })
            except (IndexError, TypeError, ValueError):
                continue
        return out or None

    # ------------------------------------------------------------- snapshot
    def snapshot(self, symbol: str, interval: str = "5m", bars: int = 300) -> dict:
        """Fetch one multi-source snapshot. Each source can fail independently."""
        symbol = symbol.upper()
        fetched_at = now_ms()
        tasks = {
            "klines": lambda: self.binance_klines(symbol, interval, bars),
            "ticker": lambda: self.binance_ticker(symbol),
            "book_ticker": lambda: self.binance_book_ticker(symbol),
            "depth": lambda: self.binance_depth(symbol, 20),
            "premium": lambda: self.binance_premium_index(symbol),
            "open_interest": lambda: self.binance_open_interest(symbol),
            "oi_hist": lambda: self.binance_oi_hist(symbol, interval, 12),
            "long_short": lambda: self.binance_long_short(symbol, interval),
            "taker_ratio": lambda: self.binance_taker_ratio(symbol, interval),
            "spot": lambda: self.binance_spot_klines(symbol, interval, 2),
            "bybit_klines": lambda: self.bybit_klines(symbol, interval, 2),
            "bybit_ticker": lambda: self.bybit_ticker(symbol),
        }
        # Deribit index only exists for BTC/ETH; skipping it for other symbols must
        # not mark the snapshot as partial.
        if symbol.startswith(("BTC", "ETH")):
            asset = "btc" if symbol.startswith("BTC") else "eth"
            tasks["deribit_index"] = lambda a=asset: self.deribit_index(a)
        results: dict[str, object] = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {k: pool.submit(fn) for k, fn in tasks.items() if fn}
            for k, fut in futs.items():
                try:
                    results[k] = fut.result(timeout=15)
                except Exception as exc:  # noqa: BLE001
                    results[k] = None
                    log(f"snapshot task {k} failed: {type(exc).__name__} {exc}")
        # One polite retry for core feeds that timed out or hit a transient error.
        for k in ("klines", "ticker", "book_ticker", "depth", "premium"):
            if k in tasks and results.get(k) is None:
                time.sleep(0.35)
                try:
                    results[k] = tasks[k]()
                except Exception as exc:  # noqa: BLE001
                    results[k] = None
                    log(f"snapshot retry {k} failed: {type(exc).__name__} {exc}")
        # Core Binance feeds decide data quality. Bybit/Deribit cross-checks and
        # slow ratio endpoints are optional: their failure must not block a symbol.
        optional = {"bybit_klines", "bybit_ticker", "deribit_index", "long_short", "taker_ratio", "oi_hist", "spot"}
        errors = [k for k, v in results.items() if v is None and k not in optional]
        optional_errors = [k for k, v in results.items() if v is None and k in optional]
        snap = {
            "symbol": symbol,
            "venue": "BINANCE",
            "market_type": "PERP_USDT",
            "interval": interval,
            "fetched_at_ms": fetched_at,
            "fetch_latency_ms": now_ms() - fetched_at,
            "candles": results.get("klines") or [],
            "ticker": results.get("ticker"),
            "book_ticker": results.get("book_ticker"),
            "book": results.get("depth"),
            "premium": results.get("premium"),
            "open_interest": results.get("open_interest"),
            "oi_hist": results.get("oi_hist"),
            "long_short": results.get("long_short"),
            "taker_ratio": results.get("taker_ratio"),
            "spot": results.get("spot"),
            "bybit_klines": results.get("bybit_klines"),
            "bybit_ticker": results.get("bybit_ticker"),
            "deribit_index": results.get("deribit_index"),
            "errors": errors,
            "optional_errors": optional_errors,
            "partial": bool(errors),
            "live": False,  # REST snapshot, not streaming
        }
        return snap


def closed_candles(candles: list[dict], now: int | None = None) -> list[dict]:
    """Drop a still-forming last candle so features never use incomplete bars."""
    if not candles:
        return []
    now = now or now_ms()
    out = list(candles)
    while out and out[-1].get("close_time", 0) > now:
        out.pop()
    return out


def mark_price(snap: dict) -> float | None:
    """Best available live price: book mid -> book ticker mid -> ticker last -> last close."""
    bt = snap.get("book_ticker") or {}
    bid, ask = bt.get("bid"), bt.get("ask")
    if bid and ask and ask >= bid:
        return (bid + ask) / 2.0
    tk = snap.get("ticker") or {}
    if tk.get("last"):
        return tk["last"]
    c = snap.get("candles") or []
    if c:
        return c[-1].get("close")
    return None


def book_freshness_ms(snap: dict) -> int | None:
    now = now_ms()
    bt = snap.get("book_ticker") or {}
    ts = bt.get("time_ms") or (snap.get("book") or {}).get("time_ms")
    if not ts:
        return None
    age = now - int(ts)
    return max(0, age) if abs(age) < 10**9 else None


def annualized_basis_bps(futures_price: float | None, spot_price: float | None) -> float | None:
    """Perp-spot basis in bps (spot-perp), plus annualized % for display."""
    if not futures_price or not spot_price:
        return None
    return (futures_price - spot_price) / spot_price * 10_000.0


def funding_apr_pct(rate: float | None, intervals_per_day: float = 3.0) -> float | None:
    if rate is None or not math.isfinite(rate):
        return None
    return q.funding_annualized(rate, intervals_per_day) * 100.0
