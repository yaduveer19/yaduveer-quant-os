"""Shared helpers for Phase 2 tests (pure functions, no network)."""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from yq.core import load_config


class FakeClock:
    def __init__(self, t: int = 1_700_000_000_000):
        self.t = int(t)

    def __call__(self) -> int:
        return self.t

    def advance(self, ms: int) -> int:
        self.t += int(ms)
        return self.t


def stream_cfg(**overrides) -> dict:
    cfg = copy.deepcopy(load_config())
    s = cfg["stream"]
    s["symbols"] = overrides.pop("symbols", ["BTCUSDT", "ETHUSDT"])
    s["max_symbols"] = overrides.pop("max_symbols", 6)
    s["stale_ms"] = {"depth": 5000, "trades": 10000, "mark_price": 12000, "book_ticker": 5000}
    s["flag_ttl_ms"] = 15000
    s["resync"] = {"min_interval_ms": 0, "delta_buffer_max": 500}
    # Synthetic tests produce only a few events, so they opt out of the production
    # minimum-sample gate (default config uses 100) while keeping the same code path.
    s["latency_min_samples"] = overrides.pop("latency_min_samples", 1)
    s["storage"] = {"enabled": False}
    s["queue_maxsize"] = 2000
    s["reconnect"] = {"base_ms": 10, "max_ms": 40, "jitter": 0.0}
    for k, v in overrides.items():
        s[k] = v
    return cfg


def make_candles(n: int = 80, start_close_ms: int = 1_700_000_000_000, price: float = 100.0) -> list[dict]:
    out = []
    px = price
    for i in range(n):
        o = px
        c = px * (1.0 + (0.0004 if i % 3 else -0.0002))
        h = max(o, c) * 1.0005
        l = min(o, c) * 0.9995
        v = 100.0 + (i % 7) * 5.0
        tb = v * (0.55 if i % 2 == 0 else 0.45)
        close_time = start_close_ms - (n - i) * 60_000
        out.append({"open_time": close_time - 59_999, "close_time": close_time, "open": o, "high": h,
                    "low": l, "close": c, "volume": v, "taker_buy_base": tb})
        px = c
    return out


def rest_snapshot(symbol: str = "BTCUSDT", now: int = 1_700_000_000_000) -> dict:
    """Minimal Phase 1 REST snapshot shape with valid candles + book."""
    return {
        "symbol": symbol,
        "fetched_at_ms": now - 100,
        "errors": [],
        "optional_errors": [],
        "candles": make_candles(90, now),
        "ticker": {"last": 100.0, "change_pct": 0.5, "open_interest_contracts": 1000.0},
        "book": {
            "time_ms": now - 100,
            "last_update_id": 555,
            "bids": [[99.9, 5.0], [99.8, 8.0], [99.7, 10.0]],
            "asks": [[100.1, 4.0], [100.2, 7.0], [100.3, 9.0]],
        },
        "book_ticker": {"bid": 99.9, "bid_qty": 5.0, "ask": 100.1, "ask_qty": 4.0, "time_ms": now - 100},
    }


def utc_date(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
