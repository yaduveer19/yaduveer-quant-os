"""L1/L2 order-flow and Stoikov microprice microstructure signals.

Implements:
  * Order-Flow Imbalance (OFI) from Cont, Kukanov & Stoikov (2014), with a
    rolling z-score.
  * Trade Imbalance (TI) from buy/sell volume.
  * Stoikov (2018) microprice, queue imbalance and microprice skew in bps.
  * Combined short-horizon score S = alpha*z(OFI) + beta*z(TI) + gamma*z(I).

These are deterministic research/signal helpers. They never place orders.
"""
from __future__ import annotations

import math
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        v = float(value)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _level(level: Any) -> Tuple[float, float]:
    """Parse a level from dict or [price, size] form."""
    if isinstance(level, dict):
        return (
            _num(level.get("price", level.get("px"))),
            _num(level.get("qty", level.get("sz", level.get("size", level.get("quantity"))))),
        )
    if isinstance(level, (list, tuple)) and len(level) >= 2:
        return _num(level[0]), _num(level[1])
    return 0.0, 0.0


def compute_trade_imbalance(buy_volume: float, sell_volume: float) -> float:
    """TI = (V_buy - V_sell) / (V_buy + V_sell). Range [-1, 1]."""
    buy = max(0.0, _num(buy_volume))
    sell = max(0.0, _num(sell_volume))
    total = buy + sell
    if total <= 0.0:
        return 0.0
    return max(-1.0, min(1.0, (buy - sell) / total))


def compute_stoikov_microprice(
    best_bid: float,
    bid_qty: float,
    best_ask: float,
    ask_qty: float,
) -> Dict[str, float]:
    """Stoikov (2018) microprice and queue imbalance.

    M = (P_ask * Q_bid + P_bid * Q_ask) / (Q_bid + Q_ask)
    I = (Q_bid - Q_ask) / (Q_bid + Q_ask)
    skew_bps = (M - mid) / mid * 10000
    """
    pb, qb, pa, qa = _num(best_bid), _num(bid_qty), _num(best_ask), _num(ask_qty)
    if pb <= 0.0 or pa <= 0.0 or qb < 0.0 or qa < 0.0:
        return {"mid": 0.0, "microprice": 0.0, "queue_imbalance": 0.0, "microprice_skew_bps": 0.0}
    mid = (pb + pa) / 2.0
    total_qty = qb + qa
    if total_qty <= 0.0:
        microprice = mid
        queue_imbalance = 0.0
    else:
        microprice = (pa * qb + pb * qa) / total_qty
        queue_imbalance = (qb - qa) / total_qty
    skew_bps = ((microprice - mid) / mid * 10000.0) if mid > 0.0 else 0.0
    return {
        "mid": mid,
        "microprice": microprice,
        "queue_imbalance": max(-1.0, min(1.0, queue_imbalance)),
        "microprice_skew_bps": skew_bps,
    }


def compute_ofi_event(
    prev_bid: float,
    prev_bid_qty: float,
    prev_ask: float,
    prev_ask_qty: float,
    bid: float,
    bid_qty: float,
    ask: float,
    ask_qty: float,
) -> float:
    """One consecutive top-of-book OFI contribution (Cont, Kukanov & Stoikov 2014).

    e_n = 1[P^b_n >= P^b_{n-1}] Q^b_n - 1[P^b_n <= P^b_{n-1}] Q^b_{n-1}
          - 1[P^a_n <= P^a_{n-1}] Q^a_n + 1[P^a_n >= P^a_{n-1}] Q^a_{n-1}
    """
    pb0, qb0 = _num(prev_bid), _num(prev_bid_qty)
    pa0, qa0 = _num(prev_ask), _num(prev_ask_qty)
    pb1, qb1 = _num(bid), _num(bid_qty)
    pa1, qa1 = _num(ask), _num(ask_qty)
    if pb0 <= 0.0 or pa0 <= 0.0 or pb1 <= 0.0 or pa1 <= 0.0:
        return 0.0
    bid_part = (qb1 if pb1 >= pb0 else 0.0) - (qb0 if pb1 <= pb0 else 0.0)
    ask_part = -(qa1 if pa1 <= pa0 else 0.0) + (qa0 if pa1 >= pa0 else 0.0)
    return bid_part + ask_part


def compute_ofi_from_books(books: Sequence[Any]) -> List[float]:
    """Compute a sequence of OFI event contributions from top-of-book snapshots.

    Each book can be a dict with bid/bid_qty/ask/ask_qty, or a dict with
    bids/asks level lists, or a pair (best_bid, bid_qty, best_ask, ask_qty).
    """
    events: List[float] = []
    prev: Optional[Tuple[float, float, float, float]] = None
    for book in books:
        top = _extract_top(book)
        if top is None:
            continue
        if prev is not None:
            events.append(compute_ofi_event(*prev, *top))
        prev = top
    return events


def _extract_top(book: Any) -> Optional[Tuple[float, float, float, float]]:
    if isinstance(book, (list, tuple)) and len(book) == 4 and not isinstance(book[0], (list, tuple, dict)):
        return tuple(_num(x) for x in book)  # type: ignore[return-value]
    if isinstance(book, dict):
        if "bids" in book and "asks" in book:
            bids = book.get("bids") or []
            asks = book.get("asks") or []
            if not bids or not asks:
                return None
            pb, qb = _level(bids[0])
            pa, qa = _level(asks[0])
            return pb, qb, pa, qa
        if all(k in book for k in ("best_bid", "best_ask")):
            return (
                _num(book.get("best_bid")),
                _num(book.get("bid_qty", book.get("best_bid_qty"))),
                _num(book.get("best_ask")),
                _num(book.get("ask_qty", book.get("best_ask_qty"))),
            )
        if all(k in book for k in ("bid", "ask")):
            return (
                _num(book.get("bid")),
                _num(book.get("bid_qty", book.get("bid_size"))),
                _num(book.get("ask")),
                _num(book.get("ask_qty", book.get("ask_size"))),
            )
    return None


def compute_ofi_zscore(ofi_events: Sequence[float], window: int = 20) -> float:
    """Rolling z-score of the latest OFI event vs the last ``window`` events."""
    vals = [float(x) for x in ofi_events if x is not None and math.isfinite(float(x))]
    if not vals:
        return 0.0
    w = max(2, int(window))
    recent = vals[-w:]
    if len(recent) < 2:
        return 0.0
    arr = np.asarray(recent, dtype=float)
    std = float(arr.std(ddof=0))
    if std <= 1e-12:
        return 0.0
    mean = float(arr.mean())
    return float((arr[-1] - mean) / std)


def compute_combined_microstructure_score(
    z_ofi: float,
    z_ti: float,
    queue_imbalance: float,
    alpha: float = 0.5,
    beta: float = 0.3,
    gamma: float = 0.2,
) -> float:
    """S = alpha*z(OFI) + beta*z(TI) + gamma*z(I_t)."""
    zq = max(-3.0, min(3.0, _num(z_ti)))
    # Queue imbalance is already bounded [-1, 1]; treat it as its own z-like term.
    qi = max(-1.0, min(1.0, _num(queue_imbalance)))
    return float(alpha * _num(z_ofi) + beta * zq + gamma * qi)


def normalize_book_levels(bids: Iterable[Any], asks: Iterable[Any], depth: int = 20) -> Dict[str, List[List[float]]]:
    """Normalize and trim L2 levels to [[price, size], ...]."""
    d = max(1, int(depth))

    def _norm(levels: Iterable[Any], reverse: bool = False) -> List[List[float]]:
        out: List[List[float]] = []
        for lv in levels or []:
            px, qty = _level(lv)
            if px > 0.0 and qty >= 0.0:
                out.append([px, qty])
        out.sort(key=lambda x: x[0], reverse=reverse)
        return out[:d]

    return {"bids": _norm(bids, reverse=True), "asks": _norm(asks, reverse=False)}


def build_microstructure_snapshot(
    bids: Sequence[Any],
    asks: Sequence[Any],
    *,
    z_ofi: float = 0.0,
    z_ti: float = 0.0,
    trade_imbalance: float = 0.0,
    depth: int = 20,
    source: str = "l2_book",
    ts_ms: Optional[int] = None,
    alpha: float = 0.5,
    beta: float = 0.3,
    gamma: float = 0.2,
) -> Dict[str, Any]:
    """Build a compact live microstructure block from L2 bids/asks."""
    book = normalize_book_levels(bids, asks, depth=depth)
    b = book["bids"]
    a = book["asks"]
    if not b or not a:
        return {
            "available": False,
            "source": source,
            "ts_ms": ts_ms if ts_ms is not None else int(time.time() * 1000),
            "bids": b,
            "asks": a,
            "microprice": 0.0,
            "mid": 0.0,
            "queue_imbalance": 0.0,
            "microprice_skew_bps": 0.0,
            "ofi_zscore": _num(z_ofi),
            "trade_imbalance": _num(trade_imbalance),
            "combined_score": 0.0,
        }
    pb, qb = b[0]
    pa, qa = a[0]
    mp = compute_stoikov_microprice(pb, qb, pa, qa)
    spread_bps = ((pa - pb) / mp["mid"] * 10000.0) if mp["mid"] > 0 and pa >= pb else 0.0
    combined = compute_combined_microstructure_score(z_ofi, z_ti, mp["queue_imbalance"], alpha, beta, gamma)
    return {
        "available": True,
        "source": source,
        "ts_ms": ts_ms if ts_ms is not None else int(time.time() * 1000),
        "best_bid": pb,
        "bid_qty": qb,
        "best_ask": pa,
        "ask_qty": qa,
        "mid": mp["mid"],
        "microprice": mp["microprice"],
        "queue_imbalance": mp["queue_imbalance"],
        "microprice_skew_bps": mp["microprice_skew_bps"],
        "spread_bps": spread_bps,
        "ofi_zscore": _num(z_ofi),
        "trade_imbalance": _num(trade_imbalance),
        "combined_score": combined,
        "bids": b,
        "asks": a,
    }


class MicrostructureTracker:
    """Stateful tracker for rolling OFI z-scores from successive L2 books."""

    def __init__(self, window: int = 20) -> None:
        self.window = max(2, int(window))
        self._prev: Dict[str, Tuple[float, float, float, float]] = {}
        self._events: Dict[str, List[float]] = {}

    def update(self, symbol: str, top: Tuple[float, float, float, float]) -> float:
        sym = (symbol or "").upper()
        prev = self._prev.get(sym)
        if prev is not None:
            e = compute_ofi_event(*prev, *top)
            self._events.setdefault(sym, []).append(e)
            if len(self._events[sym]) > 500:
                self._events[sym] = self._events[sym][-500:]
        self._prev[sym] = top
        return compute_ofi_zscore(self._events.get(sym, []), self.window)

    def ofi_zscore(self, symbol: str) -> float:
        return compute_ofi_zscore(self._events.get((symbol or "").upper(), []), self.window)
