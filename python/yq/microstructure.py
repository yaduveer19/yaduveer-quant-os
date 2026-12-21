"""Deterministic market microstructure features (Phase 2).

Every function is pure and takes plain lists/dicts so it can be unit tested
without a WebSocket or a database. Inputs are *aggregated L2* levels
``(price, quantity)`` sorted best-first. Nothing here is L3 order-by-order data.

Formulas, units, assumptions, missing-data and invalid-book behaviour are
documented in docs/ORDER_BOOK_RECONSTRUCTION.md.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from . import quant as q

CALC_VERSION = "microstructure_v1"
MICRO_LEVELS_DEFAULT = 20
OBI_LEVELS_DEFAULT = 5
GAP_THRESHOLD_BPS_DEFAULT = 10.0


def _valid_level(level: Any) -> tuple[float, float] | None:
    try:
        px = float(level[0])
        qty = float(level[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (math.isfinite(px) and math.isfinite(qty)) or px <= 0 or qty < 0:
        return None
    return px, qty


def _clean_levels(levels: Iterable[Any] | None) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for lvl in levels or []:
        v = _valid_level(lvl)
        if v is not None and v[1] > 0:
            out.append(v)
    return out


def validate_book(bids: Sequence[Any] | None, asks: Sequence[Any] | None) -> bool:
    """True when both sides have levels, are sorted best-first and not crossed."""
    b = _clean_levels(bids)
    a = _clean_levels(asks)
    if not b or not a or len(b) != len(list(bids or [])) or len(a) != len(list(asks or [])):
        return False
    if b[0][0] >= a[0][0]:
        return False
    if any(b[i][0] <= b[i + 1][0] for i in range(len(b) - 1)):
        return False
    if any(a[i][0] >= a[i + 1][0] for i in range(len(a) - 1)):
        return False
    return True


def depth_sum(levels: Sequence[Sequence[float]], levels_n: int) -> float:
    """Total quantity in the top ``levels_n`` levels (base units)."""
    return float(sum(float(lvl[1]) for lvl in list(levels)[: max(0, levels_n)]))


def weighted_depth_imbalance(
    bids: Sequence[Sequence[float]], asks: Sequence[Sequence[float]], levels_n: int = MICRO_LEVELS_DEFAULT
) -> float | None:
    """Multi-level weighted imbalance in [-1, 1].

    w_i = (1 / (i + 1)) for level i (0 = best), normalised by sum of weights.
    value = sum_i w_i * (bid_qty_i - ask_qty_i) / (bid_qty_i + ask_qty_i).
    Missing level on one side counts as quantity 0 for that side.
    """
    n = max(0, levels_n)
    b = list(bids)[:n]
    a = list(asks)[:n]
    if not b or not a:
        return None
    w_sum = 0.0
    acc = 0.0
    for i in range(n):
        w = 1.0 / (i + 1.0)
        bq = float(b[i][1]) if i < len(b) else 0.0
        aq = float(a[i][1]) if i < len(a) else 0.0
        tot = bq + aq
        if tot <= 0:
            continue
        acc += w * (bq - aq) / tot
        w_sum += w
    if w_sum <= 0:
        return None
    return acc / w_sum


def liquidity_gaps(
    bids: Sequence[Sequence[float]],
    asks: Sequence[Sequence[float]],
    *,
    levels_n: int = MICRO_LEVELS_DEFAULT,
    gap_threshold_bps: float = GAP_THRESHOLD_BPS_DEFAULT,
) -> dict | None:
    """Adjacent-level price gaps in bps of each side's best price.

    gap_i_bps = (p_i - p_{i+1}) / p_i * 10_000 (bids, p_i > p_{i+1})
    gap_i_bps = (p_{i+1} - p_i) / p_i * 10_000 (asks, p_{i+1} > p_i)
    Returns None when either side has fewer than 2 levels.
    """
    b = list(bids)[: max(2, levels_n)]
    a = list(asks)[: max(2, levels_n)]
    if len(b) < 2 or len(a) < 2:
        return None

    def side_gaps(levels: Sequence[Sequence[float]]) -> list[float]:
        out: list[float] = []
        for i in range(len(levels) - 1):
            p0 = float(levels[i][0])
            p1 = float(levels[i + 1][0])
            if p0 <= 0 or p1 <= 0:
                continue
            out.append(abs(p0 - p1) / p0 * 10_000.0)
        return out

    bg = side_gaps(b)
    ag = side_gaps(a)
    if not bg or not ag:
        return None
    all_gaps = bg + ag
    return {
        "bid_gap_max_bps": round(max(bg), 6),
        "bid_gap_avg_bps": round(sum(bg) / len(bg), 6),
        "ask_gap_max_bps": round(max(ag), 6),
        "ask_gap_avg_bps": round(sum(ag) / len(ag), 6),
        "gap_max_bps": round(max(all_gaps), 6),
        "gap_count_over_threshold": int(sum(1 for g in all_gaps if g > gap_threshold_bps)),
        "gap_threshold_bps": float(gap_threshold_bps),
        "gap_levels": len(all_gaps),
    }


def _level_map(levels: Sequence[Sequence[float]], levels_n: int, descending: bool) -> dict[float, float]:
    cleaned = _clean_levels(levels)
    cleaned.sort(key=lambda x: x[0], reverse=descending)
    return {px: qty for px, qty in cleaned[: max(0, levels_n)]}


def depth_changes(
    prev_bids: Sequence[Sequence[float]] | None,
    prev_asks: Sequence[Sequence[float]] | None,
    new_bids: Sequence[Sequence[float]] | None,
    new_asks: Sequence[Sequence[float]] | None,
    *,
    levels_n: int = MICRO_LEVELS_DEFAULT,
) -> dict | None:
    """Changes in top-N depth between two consecutive valid book states.

    Counts added, removed and changed (quantity differs) price levels and the
    net change of total top-N quantity on each side (base units).
    Returns None when the previous state is missing.
    """
    if prev_bids is None or prev_asks is None:
        return None
    pb = _level_map(prev_bids, levels_n, True)
    pa = _level_map(prev_asks, levels_n, False)
    nb = _level_map(new_bids or [], levels_n, True)
    na = _level_map(new_asks or [], levels_n, False)
    if not pb or not pa:
        return None

    def diff(old: dict[float, float], new: dict[float, float]) -> tuple[int, int, int, float]:
        added = sum(1 for px in new if px not in old)
        removed = sum(1 for px in old if px not in new)
        changed = sum(1 for px in new if px in old and new[px] != old[px])
        delta_qty = sum(new.values()) - sum(old.values())
        return added, removed, changed, delta_qty

    b_add, b_rem, b_chg, b_dq = diff(pb, nb)
    a_add, a_rem, a_chg, a_dq = diff(pa, na)
    return {
        "levels_n": int(levels_n),
        "bid_levels_added": b_add,
        "bid_levels_removed": b_rem,
        "bid_levels_changed": b_chg,
        "ask_levels_added": a_add,
        "ask_levels_removed": a_rem,
        "ask_levels_changed": a_chg,
        "bid_depth_change_qty": round(b_dq, 8),
        "ask_depth_change_qty": round(a_dq, 8),
        "total_depth_change_qty": round(b_dq + a_dq, 8),
    }


def ofi_from_top(prev_top: dict | None, new_top: dict | None) -> float | None:
    """QF-005 Order Flow Imbalance between two valid top-of-book states.

    prev_top / new_top: {"bid", "bid_qty", "ask", "ask_qty"} in price/quantity units.
    OFI needs consecutive valid top-of-book states. Missing or invalid input -> None;
    it is never fabricated from trades.
    """
    if not prev_top or not new_top:
        return None
    try:
        return q.ofi_step(
            float(prev_top["bid"]), float(prev_top["bid_qty"]),
            float(prev_top["ask"]), float(prev_top["ask_qty"]),
            float(new_top["bid"]), float(new_top["bid_qty"]),
            float(new_top["ask"]), float(new_top["ask_qty"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def update_rate(
    timestamps_ms: Sequence[int],
    now_ms: int,
    *,
    window_ms: int = 1000,
) -> dict:
    """Book update rate over a trailing window.

    rate_per_sec = number of updates with (now_ms - window_ms) < ts <= now_ms, divided by window seconds.
    Also returns the mean interval between updates inside the window (ms).
    """
    window_ms = max(1, int(window_ms))
    lo = now_ms - window_ms
    ts = sorted(int(t) for t in timestamps_ms if lo < int(t) <= now_ms)
    count = len(ts)
    rate = count / (window_ms / 1000.0)
    if count >= 2:
        intervals = [ts[i] - ts[i - 1] for i in range(1, count)]
        mean_interval = sum(intervals) / len(intervals)
    else:
        mean_interval = None
    return {
        "window_ms": window_ms,
        "updates_in_window": count,
        "update_rate_per_sec": round(rate, 4),
        "mean_update_interval_ms": round(mean_interval, 3) if mean_interval is not None else None,
    }


def _empty_features(status: str, flags: list[str] | None = None) -> dict:
    return {
        "calc_version": CALC_VERSION,
        "book_status": status,
        "valid": False,
        "flags": list(flags or []),
        "best_bid": None, "best_bid_qty": None, "best_ask": None, "best_ask_qty": None,
        "mid": None, "spread": None, "spread_bps": None,
        "microprice": None, "microprice_dev_bps": None,
        "bid_depth_5": None, "ask_depth_5": None, "obi_5": None,
        "bid_depth_20": None, "ask_depth_20": None, "obi_20": None,
        "weighted_imbalance_20": None,
        "levels_bid": 0, "levels_ask": 0,
        "bid_gap_max_bps": None, "ask_gap_max_bps": None,
        "bid_gap_avg_bps": None, "ask_gap_avg_bps": None,
        "gap_max_bps": None, "gap_count_over_threshold": None,
    }


def compute_book_features(
    bids: Sequence[Sequence[float]] | None,
    asks: Sequence[Sequence[float]] | None,
    *,
    obi_levels: int = OBI_LEVELS_DEFAULT,
    deep_levels: int = MICRO_LEVELS_DEFAULT,
    gap_threshold_bps: float = GAP_THRESHOLD_BPS_DEFAULT,
) -> dict:
    """All deterministic book features for a valid L2 state.

    Returns a dict with book_status = "OK" and valid = True, or
    book_status = "INVALID"/"MISSING" with every feature set to None.
    A crossed, unsorted, one-sided or empty book is never reported as valid.
    """
    raw_b = list(bids or [])
    raw_a = list(asks or [])
    if not raw_b and not raw_a:
        return _empty_features("MISSING", ["NO_BOOK"])
    b = _clean_levels(raw_b)
    a = _clean_levels(raw_a)
    flags: list[str] = []
    if len(b) != len(raw_b) or len(a) != len(raw_a):
        flags.append("BAD_LEVEL")
    if not b or not a:
        flags.append("ONE_SIDED_BOOK")
        return _empty_features("INVALID", flags)
    if b[0][0] >= a[0][0]:
        flags.append("CROSSED_BOOK")
        return _empty_features("INVALID", flags)
    b.sort(key=lambda x: x[0], reverse=True)
    a.sort(key=lambda x: x[0])
    # Sorting is allowed only if the input was already best-first or was flagged;
    # recompute from sorted levels so features stay defined for unsorted input,
    # but mark the raw input invalid so callers never trust an unsorted book.
    if any(float(raw_b[i][0]) <= float(raw_b[i + 1][0]) for i in range(len(raw_b) - 1)) or \
       any(float(raw_a[i][0]) >= float(raw_a[i + 1][0]) for i in range(len(raw_a) - 1)):
        flags.append("UNSORTED_LEVELS")
    if flags:
        # Invalid input (bad level / unsorted) never yields trusted features.
        return _empty_features("INVALID", flags)
    valid = True
    bid_px, bid_qty = b[0]
    ask_px, ask_qty = a[0]
    mid = q.mid_price(bid_px, ask_px)
    spread = q.spread(bid_px, ask_px)
    spread_bps = q.relative_spread_bps(bid_px, ask_px)
    micro = q.microprice(bid_px, bid_qty, ask_px, ask_qty)
    micro_dev_bps = ((micro - mid) / mid * 10_000.0) if (micro is not None and mid) else None
    b5 = depth_sum(b, obi_levels)
    a5 = depth_sum(a, obi_levels)
    b20 = depth_sum(b, deep_levels)
    a20 = depth_sum(a, deep_levels)
    gaps = liquidity_gaps(b, a, levels_n=deep_levels, gap_threshold_bps=gap_threshold_bps) or {}
    return {
        "calc_version": CALC_VERSION,
        "book_status": "OK" if valid else "INVALID",
        "valid": valid,
        "flags": flags,
        "best_bid": bid_px, "best_bid_qty": bid_qty,
        "best_ask": ask_px, "best_ask_qty": ask_qty,
        "mid": mid, "spread": spread, "spread_bps": spread_bps,
        "microprice": micro,
        "microprice_dev_bps": round(micro_dev_bps, 6) if micro_dev_bps is not None else None,
        "bid_depth_5": b5, "ask_depth_5": a5, "obi_5": q.order_book_imbalance(b5, a5),
        "bid_depth_20": b20, "ask_depth_20": a20, "obi_20": q.order_book_imbalance(b20, a20),
        "weighted_imbalance_20": weighted_depth_imbalance(b, a, deep_levels),
        "levels_bid": len(b), "levels_ask": len(a),
        "bid_gap_max_bps": gaps.get("bid_gap_max_bps"),
        "bid_gap_avg_bps": gaps.get("bid_gap_avg_bps"),
        "ask_gap_max_bps": gaps.get("ask_gap_max_bps"),
        "ask_gap_avg_bps": gaps.get("ask_gap_avg_bps"),
        "gap_max_bps": gaps.get("gap_max_bps"),
        "gap_count_over_threshold": gaps.get("gap_count_over_threshold"),
        "gap_threshold_bps": gap_threshold_bps,
    }
