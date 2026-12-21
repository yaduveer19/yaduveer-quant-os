"""Trade stream normalization and trade-derived flow metrics (Phase 2).

Source: Binance USD-M aggregate trade stream ``<symbol>@aggTrade``. The
aggregate stream groups fills with the same price and taking side every 100 ms.
The exchange supplies ``m`` (buyer is maker). Aggressor side is derived with
the official convention:
    m == False -> taker bought (aggressor BUY)
    m == True  -> taker sold  (aggressor SELL)

This is aggregated trade data, NOT full individual order execution history or
L3 order data. Trade delta / CVD here are clearly separate from book OFI.
"""
from __future__ import annotations

import math
from collections import deque
from typing import Any, Deque, Iterable

CALC_VERSION = "tradeflow_v1"
DEFAULT_WINDOWS_MS = (1000, 5000, 60000)


def interpret_aggressor(buyer_maker: Any) -> str:
    """Exchange aggTrade ``m`` flag -> aggressor side. Unknown flag -> UNKNOWN."""
    if buyer_maker is True:
        return "SELL"
    if buyer_maker is False:
        return "BUY"
    return "UNKNOWN"


def _num(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class TradeWindow:
    """Bounded rolling trade statistics with cumulative delta (CVD).

    All window calculations use exchange timestamps (event clock), so replaying
    the same trades at any replay speed gives identical values. Trades are
    assumed to arrive in non-decreasing exchange timestamp order; a late trade
    is still stored but may fall outside a just-finished window.
    """

    def __init__(self, *, windows_ms: Iterable[int] = DEFAULT_WINDOWS_MS, max_trades: int = 5000) -> None:
        self.windows_ms = tuple(sorted({max(1, int(w)) for w in windows_ms}))
        self.max_trades = max(10, int(max_trades))
        self._trades: Deque[dict] = deque(maxlen=self.max_trades)
        self._seen_ids: set[int] = set()
        self._seen_order: Deque[int] = deque()
        self.cvd = 0.0
        self.buy_volume_total = 0.0
        self.sell_volume_total = 0.0
        self.unknown_volume_total = 0.0
        self.trade_count_total = 0
        self.duplicate_count = 0
        self.last_trade_id: int | None = None
        self.last_exchange_ts_ms: int | None = None
        self.last_receive_ts_ms: int | None = None
        self.last_sequence_gap: dict | None = None
        self.sequence_gaps = 0
        self._last_agg_id: int | None = None
        self._last_raw_trade_id: int | None = None

    def reset(self) -> None:
        self._trades.clear()
        self._seen_ids.clear()
        self._seen_order.clear()
        self.cvd = 0.0
        self.buy_volume_total = 0.0
        self.sell_volume_total = 0.0
        self.unknown_volume_total = 0.0
        self.trade_count_total = 0
        self.duplicate_count = 0
        self.last_trade_id = None
        self.last_exchange_ts_ms = None
        self.last_receive_ts_ms = None
        self.last_sequence_gap = None
        self.sequence_gaps = 0
        self._last_agg_id = None
        self._last_raw_trade_id = None

    def _remember_id(self, trade_id: int) -> bool:
        """Return False if this trade id was already seen (duplicate)."""
        if trade_id in self._seen_ids:
            self.duplicate_count += 1
            return False
        self._seen_ids.add(trade_id)
        self._seen_order.append(trade_id)
        while len(self._seen_order) > self.max_trades:
            old = self._seen_order.popleft()
            self._seen_ids.discard(old)
        return True

    def add_trade(self, trade: dict) -> dict:
        """Add a normalized trade.

        trade keys: trade_id (int|None), px, qty, aggressor (BUY/SELL/UNKNOWN),
        exchange_ts_ms, receive_ts_ms, optional agg_trade_id, first_trade_id,
        last_trade_id, buyer_maker.
        Returns {"added", "duplicate", "delta", "cvd"}.
        """
        px = _num(trade.get("px"))
        qty = _num(trade.get("qty"))
        if px is None or qty is None or px <= 0 or qty <= 0:
            return {"added": False, "duplicate": False, "reason": "INVALID_TRADE", "delta": 0.0, "cvd": self.cvd}
        aggressor = str(trade.get("aggressor") or "UNKNOWN").upper()
        if aggressor not in ("BUY", "SELL"):
            aggressor = "UNKNOWN"
        trade_id_raw = trade.get("trade_id")
        try:
            trade_id = int(trade_id_raw) if trade_id_raw is not None else None
        except (TypeError, ValueError):
            trade_id = None
        if trade_id is not None and not self._remember_id(trade_id):
            return {"added": False, "duplicate": True, "reason": "DUPLICATE_TRADE_ID", "delta": 0.0, "cvd": self.cvd}

        # Sequence gap detection on aggregate trade id and raw trade id.
        agg_id = trade.get("agg_trade_id", trade_id)
        try:
            agg_id_i = int(agg_id) if agg_id is not None else None
        except (TypeError, ValueError):
            agg_id_i = None
        if agg_id_i is not None and self._last_agg_id is not None and agg_id_i > self._last_agg_id + 1:
            self.sequence_gaps += 1
            self.last_sequence_gap = {"kind": "AGG_TRADE_ID", "expected_next": self._last_agg_id + 1,
                                      "got": agg_id_i, "missing": agg_id_i - self._last_agg_id - 1}
        if agg_id_i is not None:
            self._last_agg_id = agg_id_i
        first_raw = trade.get("first_trade_id")
        last_raw = trade.get("last_trade_id")
        try:
            first_i = int(first_raw) if first_raw is not None else None
            last_i = int(last_raw) if last_raw is not None else None
        except (TypeError, ValueError):
            first_i = last_i = None
        if first_i is not None and self._last_raw_trade_id is not None and first_i > self._last_raw_trade_id + 1:
            self.sequence_gaps += 1
            self.last_sequence_gap = {"kind": "RAW_TRADE_ID", "expected_next": self._last_raw_trade_id + 1,
                                      "got": first_i, "missing": first_i - self._last_raw_trade_id - 1}
        if last_i is not None:
            self._last_raw_trade_id = last_i

        ex_ts = trade.get("exchange_ts_ms")
        rx_ts = trade.get("receive_ts_ms")
        ex_ms = int(ex_ts) if isinstance(ex_ts, (int, float)) else None
        rx_ms = int(rx_ts) if isinstance(rx_ts, (int, float)) else ex_ms
        signed = qty if aggressor == "BUY" else (-qty if aggressor == "SELL" else 0.0)
        quote_qty = _num(trade.get("quote_qty"))
        rec = {
            "trade_id": trade_id, "px": px, "qty": qty,
            "quote_qty": quote_qty if quote_qty is not None else px * qty,
            "aggressor": aggressor, "buyer_maker": trade.get("buyer_maker"),
            "exchange_ts_ms": ex_ms, "receive_ts_ms": rx_ms, "delta": signed,
        }
        self._trades.append(rec)
        self.trade_count_total += 1
        if aggressor == "BUY":
            self.buy_volume_total += qty
        elif aggressor == "SELL":
            self.sell_volume_total += qty
        else:
            self.unknown_volume_total += qty
        self.cvd += signed
        if trade_id is not None:
            self.last_trade_id = trade_id
        if ex_ms is not None:
            self.last_exchange_ts_ms = ex_ms
        if rx_ms is not None:
            self.last_receive_ts_ms = rx_ms
        return {"added": True, "duplicate": False, "delta": signed, "cvd": self.cvd}

    def add_events(self, events: Iterable[dict]) -> int:
        n = 0
        for ev in events:
            if self.add_trade(ev).get("added"):
                n += 1
        return n

    def _window(self, now_ms: int, window_ms: int) -> dict:
        cutoff = now_ms - window_ms
        buy = sell = unknown = 0.0
        count = 0
        notional = 0.0
        for t in reversed(self._trades):
            ts = t["exchange_ts_ms"]
            if ts is None or ts <= cutoff:
                break
            count += 1
            if t["aggressor"] == "BUY":
                buy += t["qty"]
            elif t["aggressor"] == "SELL":
                sell += t["qty"]
            else:
                unknown += t["qty"]
            notional += t["px"] * t["qty"]
        sec = window_ms / 1000.0
        return {
            "window_ms": window_ms,
            "buy_volume": round(buy, 8),
            "sell_volume": round(sell, 8),
            "unknown_volume": round(unknown, 8),
            "volume": round(buy + sell + unknown, 8),
            "delta": round(buy - sell, 8),
            "trade_count": count,
            "trade_intensity_per_sec": round(count / sec, 4),
            "volume_per_sec": round((buy + sell + unknown) / sec, 8),
            "vwap": round(notional / (buy + sell + unknown), 8) if (buy + sell + unknown) > 0 else None,
        }

    def snapshot(self, now_ms: int) -> dict:
        """Rolling trade metrics at ``now_ms`` (event clock)."""
        windows = {str(w): self._window(now_ms, w) for w in self.windows_ms}
        largest = windows[str(self.windows_ms[-1])]
        return {
            "calc_version": CALC_VERSION,
            "source": "aggTrade",
            "instrument_note": "aggregated fills (100ms), not individual order execution history",
            "now_ms": int(now_ms),
            "buy_volume": largest["buy_volume"],
            "sell_volume": largest["sell_volume"],
            "delta": largest["delta"],
            "cvd": round(self.cvd, 8),
            "trade_count": largest["trade_count"],
            "trade_intensity_per_sec": largest["trade_intensity_per_sec"],
            "buy_sell_ratio": round(largest["buy_volume"] / largest["sell_volume"], 6) if largest["sell_volume"] > 0 else None,
            "windows": windows,
            "buy_volume_total": round(self.buy_volume_total, 8),
            "sell_volume_total": round(self.sell_volume_total, 8),
            "unknown_volume_total": round(self.unknown_volume_total, 8),
            "trade_count_total": self.trade_count_total,
            "duplicate_count": self.duplicate_count,
            "sequence_gaps": self.sequence_gaps,
            "last_trade_id": self.last_trade_id,
            "last_trade_ts_ms": self.last_exchange_ts_ms,
            "last_receive_ts_ms": self.last_receive_ts_ms,
            "last_sequence_gap": self.last_sequence_gap,
        }

    def recent_trades(self, limit: int = 30) -> list[dict]:
        limit = max(1, min(500, int(limit)))
        out = []
        for t in list(self._trades)[-limit:][::-1]:
            out.append(dict(t))
        return out
