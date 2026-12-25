"""Phase 24 — Zero-look-ahead L1/L2 microstructure signal engine (Rank #1-#4).

Implements mathematically explicit, free-feed-honest microstructure signals with
strict event-time net-of-fee evaluation (signal at t fills at t+1, never at t):

  Rank 1: Multi-level Order-Flow Imbalance (Cont, Kukanov & Stoikov 2014) +
          rolling z-score + Trade Imbalance (Lee & Ready 1991 quote rule with
          tick-test fallback) + combined score S_t = alpha*z(OFI) + beta*z(TI).
  Rank 2: Stoikov (2018) L1 microprice & queue imbalance (M_t, I_t, d_t) +
          L2 top-k depth-weighted microprice.
  Rank 3: Realized-only Liquidation Cascade Detector (C_{t,w}, R_{t,w},
          delta_OI) supporting continuation and post-cascade reclaim setups;
          modeled heatmaps are explicitly rejected/labeled NON_REALIZED.
  Rank 4: Cross-Venue Lead-Lag Detector (G_{t,delta} return-gap and basis
          forms) with explicit clock-skew guard and two-leg taker fee hurdle.

Provenance rules:
  * Only "L1" and "L2_AGGREGATED" data levels are permitted (never "L3").
  * Small samples return explicit status="INSUFFICIENT_DATA" and has_edge=False.
  * Research-only helpers; never authorize or transmit live orders.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .microstructure_ofi import (
    _level,
    compute_ofi_event,
    compute_stoikov_microprice,
    compute_trade_imbalance,
    normalize_book_levels,
)

ENGINE_VERSION = "quant_signals_v2_phase24"
ALLOWED_DATA_LEVELS: frozenset[str] = frozenset({"L1", "L2_AGGREGATED"})

# Hyperliquid Tier-0 default fee schedule (bps per side)
DEFAULT_TAKER_FEE_BPS = 4.5
DEFAULT_MAKER_FEE_BPS = 1.5

NON_REALIZED_KEYWORDS: Tuple[str, ...] = (
    "heatmap",
    "modeled",
    "modelled",
    "estimated",
    "predicted",
    "projected",
    "simulated_cluster",
    "synthetic_cluster",
    "non_realized",
    "non-realized",
    "liquidation_map",
)

LONG_LIQ_SIDES: frozenset[str] = frozenset({"LONG", "LIQ_LONG", "FORCE_SELL", "SELL", "LONG_LIQ"})
SHORT_LIQ_SIDES: frozenset[str] = frozenset({"SHORT", "LIQ_SHORT", "FORCE_BUY", "BUY", "SHORT_LIQ"})

BUY_SIDE_TOKENS: frozenset[str] = frozenset({"BUY", "B", "BID", "TAKER_BUY", "LONG", "+1", "1"})
SELL_SIDE_TOKENS: frozenset[str] = frozenset({"SELL", "S", "ASK", "TAKER_SELL", "SHORT", "-1"})


def _num(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return default
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _num_req(value: Any, default: float = 0.0) -> float:
    out = _num(value, default)
    return default if out is None else out


def _round(value: Optional[float], digits: int = 6) -> Optional[float]:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def validate_data_level(data_level: str) -> str:
    """Enforce honest provenance: only L1 or L2_AGGREGATED, never L3."""
    lvl = str(data_level or "").upper().strip()
    if "L3" in lvl or "ORDER_BY_ORDER" in lvl or "MBO" in lvl:
        raise ValueError(
            f"Forbidden data_level={data_level!r}: public free feeds are never L3. "
            "Use 'L1' or 'L2_AGGREGATED'."
        )
    if lvl not in ALLOWED_DATA_LEVELS:
        raise ValueError(f"Unsupported data_level={data_level!r}. Allowed: {sorted(ALLOWED_DATA_LEVELS)}.")
    return lvl


def _extract_levels(book: Mapping[str, Any], depth: int) -> Tuple[List[List[float]], List[List[float]]]:
    if "bids" in book and "asks" in book:
        norm = normalize_book_levels(book.get("bids") or [], book.get("asks") or [], depth=depth)
        return norm["bids"], norm["asks"]
    pb = _num(book.get("best_bid", book.get("bid")))
    qb = _num(book.get("bid_qty", book.get("best_bid_qty", book.get("bid_size"))))
    pa = _num(book.get("best_ask", book.get("ask")))
    qa = _num(book.get("ask_qty", book.get("best_ask_qty", book.get("ask_size"))))
    if pb and pa and pb > 0 and pa > 0 and qb is not None and qa is not None:
        return [[pb, max(0.0, qb)]], [[pa, max(0.0, qa)]]
    return [], []


def _level_weights(k: int, *, weights: Optional[Sequence[float]] = None, weight_scheme: str = "equal", decay: float = 0.5) -> List[float]:
    if k <= 0:
        return []
    if weights is not None:
        w = [max(0.0, _num_req(x, 0.0)) for x in weights[:k]]
        if len(w) < k:
            w.extend([0.0] * (k - len(w)))
        return w
    scheme = str(weight_scheme or "equal").lower().strip()
    if scheme == "decay":
        raw = [math.exp(-max(0.0, float(decay)) * m) for m in range(k)]
        s = sum(raw)
        return [x / s for x in raw] if s > 0 else [1.0 / k] * k
    if scheme == "inverse_rank":
        raw = [1.0 / (m + 1.0) for m in range(k)]
        s = sum(raw)
        return [x / s for x in raw] if s > 0 else [1.0 / k] * k
    return [1.0] * k


def causal_rolling_zscore(
    values: Sequence[Optional[float]],
    *,
    window: int = 20,
    min_periods: int = 5,
    ddof: int = 0,
    z_clip: Optional[float] = None,
) -> List[Optional[float]]:
    """Compute strictly causal rolling z-scores.

    At index t, ONLY values[max(0, t - window + 1) : t + 1] are inspected.
    Zero look-ahead into future indices > t.
    """
    w = max(2, int(window))
    mp = max(2, min(int(min_periods), w))
    out: List[Optional[float]] = []
    for t in range(len(values)):
        start = max(0, t - w + 1)
        cur = _num(values[t])
        if cur is None:
            out.append(None)
            continue
        hist = [v for v in (_num(x) for x in values[start : t + 1]) if v is not None]
        if len(hist) < mp:
            out.append(None)
            continue
        n = len(hist)
        mean = sum(hist) / n
        denom_n = n - ddof
        if denom_n <= 0:
            out.append(None)
            continue
        var = sum((x - mean) ** 2 for x in hist) / denom_n
        std = math.sqrt(max(0.0, var))
        if std <= 1e-12:
            out.append(0.0)
            continue
        z = (cur - mean) / std
        if z_clip is not None and z_clip > 0:
            z = max(-float(z_clip), min(float(z_clip), z))
        out.append(z)
    return out


def _base_envelope(
    *,
    rank: int,
    signal_id: str,
    symbol: str,
    venue: str,
    data_level: str,
    n_samples: int,
    min_samples: int,
) -> Dict[str, Any]:
    lvl = validate_data_level(data_level)
    return {
        "engine_version": ENGINE_VERSION,
        "rank": rank,
        "signal_id": signal_id,
        "symbol": str(symbol or "UNKNOWN").upper(),
        "venue": str(venue or "UNKNOWN").upper(),
        "data_level": lvl,
        "n_samples": int(n_samples),
        "min_samples": int(min_samples),
        "research_only": True,
        "live_authorized": "UNREACHABLE",
        "execution_rule": "SIGNAL_T_FILL_T_PLUS_1",
    }


# ---------------------------------------------------------------------------
# Rank 1: Multi-Level OFI (CKS 2014) + Trade Imbalance (Lee-Ready 1991)
# ---------------------------------------------------------------------------
def compute_multilevel_ofi_event(
    prev_bids: Sequence[Any],
    prev_asks: Sequence[Any],
    bids: Sequence[Any],
    asks: Sequence[Any],
    *,
    depth: int = 5,
    weights: Optional[Sequence[float]] = None,
    weight_scheme: str = "equal",
    decay: float = 0.5,
) -> Dict[str, Any]:
    """Cont, Kukanov & Stoikov (2014) OFI summed across top ``depth`` L2 levels.

    For each level m in 0..K-1:
      e_m = I(P^b_n >= P^b_{n-1}) Q^b_n - I(P^b_n <= P^b_{n-1}) Q^b_{n-1}
          - I(P^a_n <= P^a_{n-1}) Q^a_n + I(P^a_n >= P^a_{n-1}) Q^a_{n-1}
      OFI = sum_m w_m * e_m
    """
    k = max(1, int(depth))
    pb = normalize_book_levels(prev_bids, [], depth=k)["bids"]
    pa = normalize_book_levels([], prev_asks, depth=k)["asks"]
    cb = normalize_book_levels(bids, [], depth=k)["bids"]
    ca = normalize_book_levels([], asks, depth=k)["asks"]
    active_k = min(k, len(pb), len(pa), len(cb), len(ca))
    if active_k == 0:
        return {"ofi": 0.0, "level_ofis": [], "weights": [], "levels_used": 0}
    w = _level_weights(active_k, weights=weights, weight_scheme=weight_scheme, decay=decay)
    level_ofis: List[float] = []
    weighted_sum = 0.0
    for m in range(active_k):
        e_m = compute_ofi_event(
            pb[m][0], pb[m][1], pa[m][0], pa[m][1],
            cb[m][0], cb[m][1], ca[m][0], ca[m][1],
        )
        level_ofis.append(e_m)
        weighted_sum += w[m] * e_m
    return {
        "ofi": weighted_sum,
        "level_ofis": level_ofis,
        "weights": w,
        "levels_used": active_k,
    }


def compute_multilevel_ofi_series(
    books: Sequence[Mapping[str, Any]],
    *,
    depth: int = 5,
    weights: Optional[Sequence[float]] = None,
    weight_scheme: str = "equal",
    decay: float = 0.5,
) -> List[Optional[float]]:
    """Compute aligned multi-level OFI series (index 0 is None, no prior book)."""
    n = len(books)
    if n == 0:
        return []
    out: List[Optional[float]] = [None]
    prev_b, prev_a = _extract_levels(books[0], depth=depth)
    for t in range(1, n):
        cur_b, cur_a = _extract_levels(books[t], depth=depth)
        if not prev_b or not prev_a or not cur_b or not cur_a:
            out.append(None)
        else:
            ev = compute_multilevel_ofi_event(
                prev_b, prev_a, cur_b, cur_a,
                depth=depth, weights=weights, weight_scheme=weight_scheme, decay=decay,
            )
            out.append(ev["ofi"])
        prev_b, prev_a = cur_b, cur_a
    return out


def classify_trade_lee_ready(
    price: float,
    *,
    bid: Optional[float] = None,
    ask: Optional[float] = None,
    prev_price: Optional[float] = None,
    prev_sign: int = 0,
    side: Any = None,
    eps: float = 1e-12,
) -> Dict[str, Any]:
    """Classify aggressor sign (+1 buy, -1 sell, 0 unknown) via Lee & Ready (1991).

    Order of precedence:
      1. Explicit exchange aggressor side (when present and unambiguous).
      2. Quote rule: compare trade price against prevailing mid = (bid + ask)/2.
      3. Tick test fallback (for exact midpoint prints or missing quotes):
         uptick -> +1, downtick -> -1, zero tick -> carry ``prev_sign``.
    """
    if side is not None and str(side).strip() != "":
        tok = str(side).strip().upper()
        if tok in BUY_SIDE_TOKENS:
            return {"sign": 1, "rule": "EXPLICIT_SIDE"}
        if tok in SELL_SIDE_TOKENS:
            return {"sign": -1, "rule": "EXPLICIT_SIDE"}

    px = _num(price)
    if px is None or px <= 0.0:
        return {"sign": 0, "rule": "INVALID_PRICE"}

    b = _num(bid)
    a = _num(ask)
    if b is not None and a is not None and b > 0.0 and a > 0.0 and a >= b:
        mid = 0.5 * (b + a)
        if px > mid + eps:
            return {"sign": 1, "rule": "LEE_READY_QUOTE_BUY"}
        if px < mid - eps:
            return {"sign": -1, "rule": "LEE_READY_QUOTE_SELL"}
        # Exact midpoint -> tick test fallback
        fallback_prefix = "LEE_READY_MID_TICK"
    else:
        fallback_prefix = "TICK_TEST"

    pp = _num(prev_price)
    if pp is not None and pp > 0.0:
        if px > pp + eps:
            return {"sign": 1, "rule": f"{fallback_prefix}_UPTICK"}
        if px < pp - eps:
            return {"sign": -1, "rule": f"{fallback_prefix}_DOWNTICK"}
        if prev_sign in (-1, 1):
            return {"sign": int(prev_sign), "rule": f"{fallback_prefix}_ZERO_TICK"}
        return {"sign": 0, "rule": f"{fallback_prefix}_ZERO_TICK_UNCLASSIFIED"}

    if prev_sign in (-1, 1):
        return {"sign": int(prev_sign), "rule": f"{fallback_prefix}_CARRY"}
    return {"sign": 0, "rule": "UNCLASSIFIED"}


def classify_trades_lee_ready(
    trades: Sequence[Mapping[str, Any]],
    *,
    default_bid: Optional[float] = None,
    default_ask: Optional[float] = None,
) -> Dict[str, Any]:
    """Classify a chronological sequence of trades and aggregate buy/sell volume."""
    prev_price: Optional[float] = None
    prev_sign = 0
    buy_vol = 0.0
    sell_vol = 0.0
    unclassified_vol = 0.0
    rule_counts: Dict[str, int] = {}
    classified: List[Dict[str, Any]] = []

    for tr in trades:
        px = _num(tr.get("price", tr.get("px")), 0.0) or 0.0
        qty = max(0.0, _num_req(tr.get("qty", tr.get("size", tr.get("sz", tr.get("volume", 0.0)))), 0.0))
        bid = _num(tr.get("bid", tr.get("best_bid")), default_bid)
        ask = _num(tr.get("ask", tr.get("best_ask")), default_ask)
        side = tr.get("side", tr.get("aggressor_side"))
        res = classify_trade_lee_ready(
            px, bid=bid, ask=ask, prev_price=prev_price, prev_sign=prev_sign, side=side,
        )
        sign = int(res["sign"])
        rule = str(res["rule"])
        rule_counts[rule] = rule_counts.get(rule, 0) + 1
        if sign == 1:
            buy_vol += qty
            prev_sign = 1
        elif sign == -1:
            sell_vol += qty
            prev_sign = -1
        else:
            unclassified_vol += qty
        if px > 0.0:
            prev_price = px
        classified.append({"price": px, "qty": qty, "sign": sign, "rule": rule})

    ti = compute_trade_imbalance(buy_vol, sell_vol)
    return {
        "buy_volume": buy_vol,
        "sell_volume": sell_vol,
        "unclassified_volume": unclassified_vol,
        "trade_imbalance": ti,
        "rule_counts": rule_counts,
        "trades": classified,
    }


def compute_rank1_ofi_ti_signal(
    books: Sequence[Mapping[str, Any]],
    trades: Optional[Sequence[Mapping[str, Any]]] = None,
    *,
    depth: int = 5,
    window: int = 20,
    min_periods: int = 5,
    min_samples: int = 30,
    alpha: float = 0.6,
    beta: float = 0.4,
    entry_z: float = 1.5,
    weights: Optional[Sequence[float]] = None,
    weight_scheme: str = "equal",
    decay: float = 0.5,
    z_clip: Optional[float] = None,
    data_level: str = "L2_AGGREGATED",
    symbol: str = "UNKNOWN",
    venue: str = "UNKNOWN",
) -> Dict[str, Any]:
    """Rank #1 signal: Multi-level OFI z-score + Lee-Ready Trade Imbalance z-score.

    Combined score: S_t = alpha * z(OFI_t) + beta * z(TI_t)
    Directional signals are strictly causal (computed using <= t only).
    """
    n = len(books)
    env = _base_envelope(
        rank=1,
        signal_id="rank1_multilevel_ofi_ti",
        symbol=symbol,
        venue=venue,
        data_level=data_level,
        n_samples=n,
        min_samples=min_samples,
    )
    if n == 0:
        return {
            **env,
            "status": "INSUFFICIENT_DATA",
            "has_edge": False,
            "signal": "NONE",
            "latest_score": None,
            "ofi_series": [],
            "z_ofi_series": [],
            "ti_series": [],
            "z_ti_series": [],
            "score_series": [],
            "directions": [],
        }

    ofi_series = compute_multilevel_ofi_series(
        books, depth=depth, weights=weights, weight_scheme=weight_scheme, decay=decay,
    )
    z_ofi_series = causal_rolling_zscore(ofi_series, window=window, min_periods=min_periods, z_clip=z_clip)

    # Causal trade imbalance per book snapshot:
    #   - If books carry buy_volume/sell_volume (or trade_imbalance), use them directly.
    #   - Otherwise bucket provided trades causally by ts_ms into (prev_ts, cur_ts].
    ti_series: List[Optional[float]] = []
    used_lee_ready = False
    if trades is not None:
        used_lee_ready = True
        sorted_trades = sorted(trades, key=lambda x: int(x.get("ts_ms") or 0))
        t_idx = 0
        prev_price: Optional[float] = None
        prev_sign = 0
        for b_idx, b in enumerate(books):
            b_ts = int(b.get("ts_ms") or 0)
            prev_ts = int(books[b_idx - 1].get("ts_ms") or 0) if b_idx > 0 else -10**18
            bids_l, asks_l = _extract_levels(b, depth=1)
            bid = bids_l[0][0] if bids_l else None
            ask = asks_l[0][0] if asks_l else None
            bv = sv = 0.0
            while t_idx < len(sorted_trades):
                tr_ts = int(sorted_trades[t_idx].get("ts_ms") or 0)
                if b_ts > 0 and tr_ts > b_ts:
                    break
                if b_ts > 0 and tr_ts <= prev_ts:
                    t_idx += 1
                    continue
                tr = sorted_trades[t_idx]
                t_idx += 1
                px = _num(tr.get("price", tr.get("px")), 0.0) or 0.0
                qty = max(0.0, _num_req(tr.get("qty", tr.get("size", tr.get("sz", tr.get("volume", 0.0)))), 0.0))
                res = classify_trade_lee_ready(
                    px,
                    bid=_num(tr.get("bid", tr.get("best_bid")), bid),
                    ask=_num(tr.get("ask", tr.get("best_ask")), ask),
                    prev_price=prev_price,
                    prev_sign=prev_sign,
                    side=tr.get("side", tr.get("aggressor_side")),
                )
                if res["sign"] == 1:
                    bv += qty
                    prev_sign = 1
                elif res["sign"] == -1:
                    sv += qty
                    prev_sign = -1
                if px > 0.0:
                    prev_price = px
            ti_series.append(compute_trade_imbalance(bv, sv) if (bv + sv) > 0 else None)
    else:
        for b in books:
            if "trade_imbalance" in b and _num(b.get("trade_imbalance")) is not None:
                ti_series.append(max(-1.0, min(1.0, float(b["trade_imbalance"]))))
            elif "buy_volume" in b or "sell_volume" in b:
                bv = _num_req(b.get("buy_volume"), 0.0)
                sv = _num_req(b.get("sell_volume"), 0.0)
                ti_series.append(compute_trade_imbalance(bv, sv) if (bv + sv) > 0 else None)
            else:
                ti_series.append(None)

    has_ti = any(v is not None for v in ti_series)
    z_ti_series = causal_rolling_zscore(ti_series, window=window, min_periods=min_periods, z_clip=z_clip) if has_ti else [None] * n

    score_series: List[Optional[float]] = []
    directions: List[int] = []
    for t in range(n):
        zo = z_ofi_series[t]
        zt = z_ti_series[t]
        if zo is None and zt is None:
            score_series.append(None)
            directions.append(0)
            continue
        score = float(alpha) * (zo if zo is not None else 0.0) + float(beta) * (zt if zt is not None else 0.0)
        score_series.append(score)
        if score >= float(entry_z):
            directions.append(1)
        elif score <= -float(entry_z):
            directions.append(-1)
        else:
            directions.append(0)

    latest_score = score_series[-1]
    latest_dir = directions[-1]
    signal = "LONG" if latest_dir == 1 else ("SHORT" if latest_dir == -1 else "NONE")
    status = "INSUFFICIENT_DATA" if n < min_samples else "SIGNAL_READY"
    return {
        **env,
        "status": status,
        "has_edge": False,  # Signal generation never claims edge without net-of-fee evaluation
        "signal": signal,
        "alpha": float(alpha),
        "beta": float(beta),
        "entry_z": float(entry_z),
        "depth": int(depth),
        "weight_scheme": weight_scheme,
        "used_lee_ready": used_lee_ready,
        "latest_ofi": _round(ofi_series[-1]),
        "latest_z_ofi": _round(z_ofi_series[-1]),
        "latest_ti": _round(ti_series[-1]),
        "latest_z_ti": _round(z_ti_series[-1]),
        "latest_score": _round(latest_score),
        "ofi_series": ofi_series,
        "z_ofi_series": z_ofi_series,
        "ti_series": ti_series,
        "z_ti_series": z_ti_series,
        "score_series": score_series,
        "directions": directions,
        "formula": "S_t = alpha * z(OFI_t) + beta * z(TI_t)",
    }


# ---------------------------------------------------------------------------
# Rank 2: Stoikov (2018) L1 microprice & L2 top-k depth-weighted microprice
# ---------------------------------------------------------------------------
def compute_l2_microprice(
    bids: Sequence[Any],
    asks: Sequence[Any],
    *,
    top_k: int = 5,
    decay: float = 0.0,
) -> Dict[str, Any]:
    """Compute Stoikov (2018) L1 microprice (M_t, I_t, d_t) + L2 top-k microprice.

    L1 exact formulas:
      mid = (P_a + P_b) / 2
      spread = P_a - P_b
      I_t = (Q_b - Q_a) / (Q_b + Q_a)
      M_t = (P_a * Q_b + P_b * Q_a) / (Q_b + Q_a)
      d_t = (M_t - mid) / spread       (equals 0.5 * I_t when spread > 0)

    L2 top-k depth-weighted microprice:
      w_m = exp(-decay * m)
      V_b = sum w_m * q^b_m,   V_a = sum w_m * q^a_m
      VWAP_b = sum(w_m * p^b_m * q^b_m) / V_b
      VWAP_a = sum(w_m * p^a_m * q^a_m) / V_a
      I_{k,t} = (V_b - V_a) / (V_b + V_a)
      M_{k,t} = (VWAP_a * V_b + VWAP_b * V_a) / (V_b + V_a)
      d_{k,t} = (M_{k,t} - mid_L1) / spread_L1
    """
    k = max(1, int(top_k))
    norm = normalize_book_levels(bids, asks, depth=k)
    b = norm["bids"]
    a = norm["asks"]
    if not b or not a:
        return {
            "available": False,
            "mid": 0.0,
            "spread": 0.0,
            "spread_bps": 0.0,
            "l1_microprice": 0.0,
            "l1_queue_imbalance": 0.0,
            "l1_deviation_d": 0.0,
            "l1_skew_bps": 0.0,
            "l2_microprice": 0.0,
            "l2_queue_imbalance": 0.0,
            "l2_deviation_d": 0.0,
            "l2_skew_bps": 0.0,
            "l2_bid_volume": 0.0,
            "l2_ask_volume": 0.0,
            "levels_used_bid": len(b),
            "levels_used_ask": len(a),
        }

    pb, qb = b[0]
    pa, qa = a[0]
    l1 = compute_stoikov_microprice(pb, qb, pa, qa)
    mid = l1["mid"]
    spread = max(0.0, pa - pb)
    spread_bps = (spread / mid * 10_000.0) if mid > 0 else 0.0
    m1 = l1["microprice"]
    i1 = l1["queue_imbalance"]
    d1 = ((m1 - mid) / spread) if spread > 0 else 0.0

    # L2 top-k weighted volumes and VWAPs
    vb = 0.0
    pb_vwap_num = 0.0
    for m, (px, qty) in enumerate(b):
        wm = math.exp(-max(0.0, float(decay)) * m)
        wqty = wm * max(0.0, qty)
        vb += wqty
        pb_vwap_num += wqty * px

    va = 0.0
    pa_vwap_num = 0.0
    for m, (px, qty) in enumerate(a):
        wm = math.exp(-max(0.0, float(decay)) * m)
        wqty = wm * max(0.0, qty)
        va += wqty
        pa_vwap_num += wqty * px

    v_tot = vb + va
    if v_tot <= 0.0 or vb <= 0.0 or va <= 0.0:
        # Degenerate side with zero volume: fall back cleanly
        if v_tot <= 0.0:
            mk = mid
            ik = 0.0
        elif vb <= 0.0:
            mk = b[0][0]
            ik = -1.0
        else:
            mk = a[0][0]
            ik = 1.0
    else:
        vwap_b = pb_vwap_num / vb
        vwap_a = pa_vwap_num / va
        ik = (vb - va) / v_tot
        mk = (vwap_a * vb + vwap_b * va) / v_tot

    dk = ((mk - mid) / spread) if spread > 0 else 0.0
    skew_k_bps = ((mk - mid) / mid * 10_000.0) if mid > 0 else 0.0
    return {
        "available": True,
        "mid": mid,
        "spread": spread,
        "spread_bps": spread_bps,
        "l1_microprice": m1,
        "l1_queue_imbalance": i1,
        "l1_deviation_d": d1,
        "l1_skew_bps": l1["microprice_skew_bps"],
        "l2_microprice": mk,
        "l2_queue_imbalance": max(-1.0, min(1.0, ik)),
        "l2_deviation_d": dk,
        "l2_skew_bps": skew_k_bps,
        "l2_bid_volume": vb,
        "l2_ask_volume": va,
        "levels_used_bid": len(b),
        "levels_used_ask": len(a),
    }


def compute_rank2_microprice_signal(
    books: Sequence[Mapping[str, Any]],
    *,
    top_k: int = 5,
    decay: float = 0.0,
    entry_d: float = 0.25,
    use_l2_for_signal: bool = True,
    min_samples: int = 30,
    data_level: str = "L2_AGGREGATED",
    symbol: str = "UNKNOWN",
    venue: str = "UNKNOWN",
) -> Dict[str, Any]:
    """Rank #2 signal series using Stoikov L1 & L2 top-k microprice deviation d_t."""
    n = len(books)
    env = _base_envelope(
        rank=2,
        signal_id="rank2_stoikov_microprice",
        symbol=symbol,
        venue=venue,
        data_level=data_level,
        n_samples=n,
        min_samples=min_samples,
    )
    if n == 0:
        return {
            **env,
            "status": "INSUFFICIENT_DATA",
            "has_edge": False,
            "signal": "NONE",
            "snapshots": [],
            "directions": [],
            "deviation_series": [],
        }

    snaps: List[Dict[str, Any]] = []
    devs: List[Optional[float]] = []
    dirs: List[int] = []
    for bk in books:
        bl, al = _extract_levels(bk, depth=top_k)
        mp = compute_l2_microprice(bl, al, top_k=top_k, decay=decay)
        snaps.append(mp)
        if not mp["available"]:
            devs.append(None)
            dirs.append(0)
            continue
        d_val = mp["l2_deviation_d"] if use_l2_for_signal else mp["l1_deviation_d"]
        devs.append(d_val)
        if d_val >= float(entry_d):
            dirs.append(1)
        elif d_val <= -float(entry_d):
            dirs.append(-1)
        else:
            dirs.append(0)

    last = snaps[-1]
    last_dir = dirs[-1]
    signal = "LONG" if last_dir == 1 else ("SHORT" if last_dir == -1 else "NONE")
    return {
        **env,
        "status": "INSUFFICIENT_DATA" if n < min_samples else "SIGNAL_READY",
        "has_edge": False,
        "signal": signal,
        "top_k": int(top_k),
        "decay": float(decay),
        "entry_d": float(entry_d),
        "latest": last,
        "snapshots": snaps,
        "deviation_series": devs,
        "directions": dirs,
        "formula": "M_t=(Pa*Qb+Pb*Qa)/(Qb+Qa); I_t=(Qb-Qa)/(Qb+Qa); d_t=(M_t-mid)/spread",
    }


# ---------------------------------------------------------------------------
# Rank 3: Realized-only Liquidation Cascade Detector (C_{t,w}, R_{t,w}, dOI)
# ---------------------------------------------------------------------------
def is_non_realized_liquidation_event(event: Mapping[str, Any]) -> Tuple[bool, str]:
    """Return (True, reason) if an event represents a modeled/heatmap estimate."""
    if event.get("is_realized") is False or event.get("realized") is False:
        return True, "EXPLICIT_IS_REALIZED_FALSE"
    for field in ("source_type", "event_type", "source", "kind", "data_type", "label"):
        val = str(event.get(field) or "").lower()
        if not val:
            continue
        for kw in NON_REALIZED_KEYWORDS:
            if kw in val:
                return True, f"NON_REALIZED_KEYWORD:{kw}"
    return False, ""


def compute_rank3_liquidation_cascade(
    liquidation_events: Sequence[Mapping[str, Any]],
    *,
    now_ts_ms: Optional[int] = None,
    window_ms: int = 60_000,
    reclaim_lookback_ms: int = 180_000,
    oi_prev: Optional[float] = None,
    oi_now: Optional[float] = None,
    price_start: Optional[float] = None,
    price_now: Optional[float] = None,
    reclaim_anchor_price: Optional[float] = None,
    min_cascade_usd: float = 500_000.0,
    min_imbalance: float = 0.50,
    min_oi_drop_pct: float = -0.002,
    cool_ratio: float = 0.40,
    modeled_heatmap: Any = None,
    min_samples: int = 5,
    symbol: str = "UNKNOWN",
    venue: str = "UNKNOWN",
) -> Dict[str, Any]:
    """Rank #3: Liquidation Cascade Detector using ONLY realized public events.

    Formulas over active window [now - window_ms, now]:
      C_{t,w} = L_{t,w} + S_{t,w}                       (total realized USD)
      R_{t,w} = (L_{t,w} - S_{t,w}) / (L_{t,w} + S_{t,w}) in [-1, 1]
      delta_OI = OI_now - OI_prev
      delta_OI_pct = delta_OI / OI_prev

    Setups:
      * CONTINUATION: active realized cascade + |R_{t,w}| >= min_imbalance +
        OI contraction (delta_OI_pct <= min_oi_drop_pct) + aligned price move.
      * POST_CASCADE_RECLAIM: prior realized cascade cooled (C_{t,w} <= cool_ratio * prev_C)
        and price reclaimed across ``reclaim_anchor_price``.

    Modeled liquidation heatmaps are NEVER used and are explicitly labeled
    NON_REALIZED.
    """
    heatmap_rejection: Optional[Dict[str, Any]] = None
    if modeled_heatmap is not None:
        heatmap_rejection = {
            "label": "NON_REALIZED",
            "used_in_signal": False,
            "reason": "Modeled liquidation heatmaps are rejected; only realized public liquidation events are permitted.",
        }

    realized: List[Dict[str, Any]] = []
    rejected_non_realized: List[Dict[str, Any]] = []
    for ev in liquidation_events or []:
        bad, why = is_non_realized_liquidation_event(ev)
        if bad:
            rejected_non_realized.append({"reason": why, "ts_ms": ev.get("ts_ms")})
            continue
        ts = int(ev.get("ts_ms") or 0)
        notional = _num(ev.get("notional_usd"))
        if notional is None:
            px = _num(ev.get("price", ev.get("px")), 0.0) or 0.0
            qty = _num(ev.get("qty", ev.get("size", ev.get("sz"))), 0.0) or 0.0
            notional = px * qty
        notional = max(0.0, float(notional))
        side_tok = str(ev.get("side", ev.get("liq_side", ""))).upper().strip()
        if side_tok in LONG_LIQ_SIDES:
            bucket = "LONG_LIQ"
        elif side_tok in SHORT_LIQ_SIDES:
            bucket = "SHORT_LIQ"
        else:
            continue
        realized.append({"ts_ms": ts, "bucket": bucket, "notional_usd": notional})

    env = _base_envelope(
        rank=3,
        signal_id="rank3_liquidation_cascade",
        symbol=symbol,
        venue=venue,
        data_level="L1",
        n_samples=len(realized),
        min_samples=min_samples,
    )

    # All provided events were modeled/non-realized
    if not realized and (rejected_non_realized or heatmap_rejection is not None):
        return {
            **env,
            "status": "NON_REALIZED",
            "has_edge": False,
            "realized_only": True,
            "heatmap_policy": "REJECT_NON_REALIZED",
            "heatmap_rejection": heatmap_rejection,
            "rejected_non_realized_count": len(rejected_non_realized),
            "setup": "NONE",
            "signal": "NONE",
            "C_tw": 0.0,
            "R_tw": 0.0,
            "long_liq_usd": 0.0,
            "short_liq_usd": 0.0,
            "delta_oi": None,
            "delta_oi_pct": None,
            "reason": "ALL_EVENTS_NON_REALIZED_REJECTED",
        }

    if now_ts_ms is None:
        now_ts_ms = max((e["ts_ms"] for e in realized), default=0)

    win_start = int(now_ts_ms) - max(1, int(window_ms))
    prior_start = win_start - max(1, int(reclaim_lookback_ms))

    # Active window [win_start, now_ts_ms] — strictly excludes future events > now_ts_ms
    long_cur = sum(e["notional_usd"] for e in realized if win_start <= e["ts_ms"] <= int(now_ts_ms) and e["bucket"] == "LONG_LIQ")
    short_cur = sum(e["notional_usd"] for e in realized if win_start <= e["ts_ms"] <= int(now_ts_ms) and e["bucket"] == "SHORT_LIQ")
    c_tw = long_cur + short_cur
    r_tw = ((long_cur - short_cur) / c_tw) if c_tw > 0.0 else 0.0

    # Prior window [prior_start, win_start)
    long_prev = sum(e["notional_usd"] for e in realized if prior_start <= e["ts_ms"] < win_start and e["bucket"] == "LONG_LIQ")
    short_prev = sum(e["notional_usd"] for e in realized if prior_start <= e["ts_ms"] < win_start and e["bucket"] == "SHORT_LIQ")
    c_prev = long_prev + short_prev
    r_prev = ((long_prev - short_prev) / c_prev) if c_prev > 0.0 else 0.0

    delta_oi: Optional[float] = None
    delta_oi_pct: Optional[float] = None
    if oi_prev is not None and oi_now is not None:
        op, on = _num(oi_prev), _num(oi_now)
        if op is not None and on is not None:
            delta_oi = on - op
            delta_oi_pct = (delta_oi / op) if op > 0 else None

    oi_dropped = (delta_oi_pct is not None and delta_oi_pct <= float(min_oi_drop_pct))
    price_change_pct: Optional[float] = None
    if price_start is not None and price_now is not None:
        ps, pn = _num(price_start), _num(price_now)
        if ps is not None and pn is not None and ps > 0:
            price_change_pct = (pn - ps) / ps

    setup = "NONE"
    signal = "NONE"
    reason = "NO_CASCADE_TRIGGER"

    # 1) Continuation setup: active realized cascade + OI drop + aligned price impulse
    if c_tw >= float(min_cascade_usd) and abs(r_tw) >= float(min_imbalance) and oi_dropped:
        if r_tw > 0 and (price_change_pct is None or price_change_pct < 0):
            setup = "CONTINUATION"
            signal = "SHORT"
            reason = "ACTIVE_LONG_LIQ_CASCADE_WITH_OI_DROP"
        elif r_tw < 0 and (price_change_pct is None or price_change_pct > 0):
            setup = "CONTINUATION"
            signal = "LONG"
            reason = "ACTIVE_SHORT_LIQ_CASCADE_WITH_OI_DROP"

    # 2) Post-cascade reclaim setup: prior cascade cooled + price reclaimed anchor
    if setup == "NONE" and c_prev >= float(min_cascade_usd) and abs(r_prev) >= float(min_imbalance):
        cooled = c_tw <= float(cool_ratio) * c_prev
        pn = _num(price_now)
        anchor = _num(reclaim_anchor_price)
        if cooled and pn is not None and anchor is not None and anchor > 0:
            if r_prev > 0 and pn > anchor:
                setup = "POST_CASCADE_RECLAIM"
                signal = "LONG"
                reason = "POST_LONG_LIQ_EXHAUSTION_RECLAIM_UP"
            elif r_prev < 0 and pn < anchor:
                setup = "POST_CASCADE_RECLAIM"
                signal = "SHORT"
                reason = "POST_SHORT_LIQ_EXHAUSTION_RECLAIM_DOWN"

    status = "INSUFFICIENT_DATA" if len(realized) < min_samples else "SIGNAL_READY"
    return {
        **env,
        "status": status,
        "has_edge": False,
        "realized_only": True,
        "heatmap_policy": "REJECT_NON_REALIZED",
        "heatmap_rejection": heatmap_rejection,
        "rejected_non_realized_count": len(rejected_non_realized),
        "window_ms": int(window_ms),
        "reclaim_lookback_ms": int(reclaim_lookback_ms),
        "now_ts_ms": int(now_ts_ms),
        "long_liq_usd": long_cur,
        "short_liq_usd": short_cur,
        "C_tw": c_tw,
        "R_tw": r_tw,
        "prev_C_tw": c_prev,
        "prev_R_tw": r_prev,
        "delta_oi": delta_oi,
        "delta_oi_pct": delta_oi_pct,
        "price_change_pct": price_change_pct,
        "setup": setup,
        "signal": signal,
        "reason": reason,
        "formula": "C_{t,w}=L+S; R_{t,w}=(L-S)/(L+S); delta_OI=OI_now-OI_prev",
    }


# ---------------------------------------------------------------------------
# Rank 4: Cross-Venue Lead-Lag Detector (G_{t,delta} & basis form)
# ---------------------------------------------------------------------------
def compute_rank4_lead_lag(
    leader_series: Sequence[Mapping[str, Any]],
    follower_series: Sequence[Mapping[str, Any]],
    *,
    delta_bars: int = 1,
    max_clock_skew_ms: int = 250,
    estimated_clock_offset_ms: float = 0.0,
    leg1_taker_fee_bps: float = DEFAULT_TAKER_FEE_BPS,
    leg2_taker_fee_bps: float = DEFAULT_TAKER_FEE_BPS,
    spread_bps: float = 1.0,
    slippage_bps_per_leg: float = 1.0,
    min_edge_buffer_bps: float = 0.0,
    mode: str = "gap",  # "gap" (G_{t,delta}) | "basis"
    min_samples: int = 30,
    data_level: str = "L1",
    symbol: str = "UNKNOWN",
    leader_venue: str = "BINANCE",
    follower_venue: str = "HYPERLIQUID",
) -> Dict[str, Any]:
    """Rank #4: Cross-Venue Lead-Lag Detector with clock-skew guard & fee hurdle.

    Formulas (for causally matched leader_ts <= follower_ts):
      r_L(t, delta) = (P^L_t - P^L_{t-delta}) / P^L_{t-delta}
      r_F(t, delta) = (P^F_t - P^F_{t-delta}) / P^F_{t-delta}
      G_{t,delta} = (r_L(t, delta) - r_F(t, delta)) * 10000    [bps]
      basis_bps   = (P^L_t - P^F_t) / P^F_t * 10000            [bps]

    Two-leg taker fee hurdle:
      fee_only_two_leg_bps = leg1_taker_fee_bps + leg2_taker_fee_bps
      total_hurdle_bps = fee_only_two_leg_bps + spread_bps + 2*slippage_bps_per_leg + min_edge_buffer_bps
    """
    n_f = len(follower_series)
    n_l = len(leader_series)
    env = _base_envelope(
        rank=4,
        signal_id="rank4_cross_venue_lead_lag",
        symbol=symbol,
        venue=f"{leader_venue}->{follower_venue}",
        data_level=data_level,
        n_samples=min(n_f, n_l),
        min_samples=min_samples,
    )
    fee_only_two_leg_bps = max(0.0, float(leg1_taker_fee_bps)) + max(0.0, float(leg2_taker_fee_bps))
    total_hurdle_bps = (
        fee_only_two_leg_bps
        + max(0.0, float(spread_bps))
        + 2.0 * max(0.0, float(slippage_bps_per_leg))
        + max(0.0, float(min_edge_buffer_bps))
    )
    hurdle_meta = {
        "leg1_taker_fee_bps": float(leg1_taker_fee_bps),
        "leg2_taker_fee_bps": float(leg2_taker_fee_bps),
        "fee_only_two_leg_bps": fee_only_two_leg_bps,
        "spread_bps": float(spread_bps),
        "slippage_bps_per_leg": float(slippage_bps_per_leg),
        "min_edge_buffer_bps": float(min_edge_buffer_bps),
        "total_hurdle_bps": total_hurdle_bps,
    }

    # Global clock-offset guard
    if abs(float(estimated_clock_offset_ms)) > float(max_clock_skew_ms):
        return {
            **env,
            "status": "CLOCK_SKEW_REJECTED",
            "has_edge": False,
            "tradable": False,
            "signal": "NONE",
            "blocked_reason": "CLOCK_OFFSET_EXCEEDS_LIMIT",
            "estimated_clock_offset_ms": float(estimated_clock_offset_ms),
            "max_clock_skew_ms": int(max_clock_skew_ms),
            "fee_hurdle": hurdle_meta,
            "matched_pairs": 0,
            "clock_skew_rejected": 1,
            "latest_gap_bps": None,
            "latest_basis_bps": None,
            "gap_series_bps": [],
            "basis_series_bps": [],
            "directions": [],
        }

    def _px(obs: Mapping[str, Any]) -> Optional[float]:
        for k in ("mid", "price", "close", "last"):
            v = _num(obs.get(k))
            if v is not None and v > 0:
                return v
        b = _num(obs.get("bid", obs.get("best_bid")))
        a = _num(obs.get("ask", obs.get("best_ask")))
        if b is not None and a is not None and b > 0 and a > 0:
            return 0.5 * (b + a)
        return None

    leaders = sorted(
        [(int(x.get("ts_ms") or 0), _px(x)) for x in leader_series],
        key=lambda t: t[0],
    )
    followers = sorted(
        [(int(x.get("ts_ms") or 0), _px(x)) for x in follower_series],
        key=lambda t: t[0],
    )

    matched: List[Tuple[int, float, float, int]] = []  # (f_ts, l_px, f_px, skew_ms)
    clock_skew_rejected = 0
    l_ptr = 0
    for f_ts, f_px in followers:
        if f_px is None:
            continue
        # Advance leader pointer strictly to latest leader_ts <= f_ts (zero look-ahead)
        while l_ptr + 1 < len(leaders) and leaders[l_ptr + 1][0] <= f_ts:
            l_ptr += 1
        if l_ptr >= len(leaders):
            continue
        l_ts, l_px = leaders[l_ptr]
        if l_ts > f_ts or l_px is None:
            continue
        skew_ms = abs(f_ts - l_ts)
        if skew_ms > int(max_clock_skew_ms):
            clock_skew_rejected += 1
            continue
        matched.append((f_ts, l_px, f_px, skew_ms))

    env["n_samples"] = len(matched)
    if not matched:
        return {
            **env,
            "status": "CLOCK_SKEW_REJECTED" if clock_skew_rejected > 0 else "INSUFFICIENT_DATA",
            "has_edge": False,
            "tradable": False,
            "signal": "NONE",
            "blocked_reason": "NO_SYNCHRONIZED_PAIRS" if clock_skew_rejected > 0 else "NO_DATA",
            "max_clock_skew_ms": int(max_clock_skew_ms),
            "fee_hurdle": hurdle_meta,
            "matched_pairs": 0,
            "clock_skew_rejected": clock_skew_rejected,
            "latest_gap_bps": None,
            "latest_basis_bps": None,
            "gap_series_bps": [],
            "basis_series_bps": [],
            "directions": [],
        }

    d = max(1, int(delta_bars))
    gap_series: List[Optional[float]] = []
    basis_series: List[float] = []
    directions: List[int] = []
    use_basis = str(mode or "gap").lower().strip() == "basis"

    for i in range(len(matched)):
        _, lp, fp, _ = matched[i]
        basis_bps = ((lp - fp) / fp) * 10_000.0
        basis_series.append(basis_bps)
        if i < d:
            gap_bps = None
        else:
            _, lp0, fp0, _ = matched[i - d]
            r_l = (lp - lp0) / lp0
            r_f = (fp - fp0) / fp0
            gap_bps = (r_l - r_f) * 10_000.0
        gap_series.append(gap_bps)

        edge_bps = basis_bps if use_basis else gap_bps
        if edge_bps is None or abs(edge_bps) <= total_hurdle_bps:
            directions.append(0)
        else:
            directions.append(1 if edge_bps > 0 else -1)

    latest_gap = gap_series[-1]
    latest_basis = basis_series[-1]
    latest_edge = latest_basis if use_basis else latest_gap
    latest_dir = directions[-1]
    tradable = (latest_edge is not None and abs(latest_edge) > total_hurdle_bps)
    signal = "LONG" if latest_dir == 1 else ("SHORT" if latest_dir == -1 else "NONE")
    blocked_reason = None
    if not tradable:
        blocked_reason = "BELOW_TWO_LEG_FEE_HURDLE" if latest_edge is not None else "WARMUP_DELTA"

    status = "INSUFFICIENT_DATA" if len(matched) < min_samples else ("SIGNAL_READY" if tradable else "FILTERED_BY_FEE_HURDLE")
    return {
        **env,
        "status": status,
        "has_edge": False,
        "mode": "basis" if use_basis else "gap",
        "delta_bars": d,
        "tradable": tradable,
        "signal": signal,
        "blocked_reason": blocked_reason,
        "max_clock_skew_ms": int(max_clock_skew_ms),
        "estimated_clock_offset_ms": float(estimated_clock_offset_ms),
        "matched_pairs": len(matched),
        "clock_skew_rejected": clock_skew_rejected,
        "fee_hurdle": hurdle_meta,
        "latest_gap_bps": latest_gap,
        "latest_basis_bps": latest_basis,
        "gap_series_bps": gap_series,
        "basis_series_bps": basis_series,
        "directions": directions,
        "formula": "G_{t,delta}=(r_L-r_F)*10000; basis=(P_L-P_F)/P_F*10000",
    }


# ---------------------------------------------------------------------------
# Strict Event-Time Net-of-Fee Evaluator (signal at t -> fill at t+1)
# ---------------------------------------------------------------------------
@dataclass
class FeeModel:
    """Hyperliquid Tier-0 default fee/cost configuration (bps)."""
    taker_fee_bps: float = DEFAULT_TAKER_FEE_BPS
    maker_fee_bps: float = DEFAULT_MAKER_FEE_BPS
    slippage_bps_per_side: float = 1.0
    spread_bps: float = 1.0
    funding_bps_per_8h: float = 1.0
    max_spread_bps: float = 15.0
    entry_mode: str = "taker"  # "taker" | "maker"
    exit_mode: str = "taker"   # "taker" | "maker"
    bar_duration_ms: int = 60_000
    cost_multiplier: float = 1.0


def _obs_entry_price(obs: Mapping[str, Any]) -> Optional[float]:
    for k in ("entry_price", "open", "mid", "price", "close", "last"):
        v = _num(obs.get(k))
        if v is not None and v > 0:
            return v
    return None


def _obs_exit_price(obs: Mapping[str, Any]) -> Optional[float]:
    for k in ("exit_price", "close", "mid", "price", "open", "last"):
        v = _num(obs.get(k))
        if v is not None and v > 0:
            return v
    return None


def _obs_spread_bps(obs: Mapping[str, Any], default_bps: float) -> float:
    sp = _num(obs.get("spread_bps"))
    if sp is not None and sp >= 0:
        return sp
    b = _num(obs.get("bid", obs.get("best_bid")))
    a = _num(obs.get("ask", obs.get("best_ask")))
    if b is not None and a is not None and b > 0 and a >= b:
        mid = 0.5 * (b + a)
        return ((a - b) / mid * 10_000.0) if mid > 0 else default_bps
    return max(0.0, float(default_bps))


def _compute_eval_metrics(trades: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "n_trades": 0,
            "win_rate": 0.0,
            "avg_gross_bps": 0.0,
            "avg_cost_bps": 0.0,
            "avg_net_bps": 0.0,
            "total_gross_bps": 0.0,
            "total_cost_bps": 0.0,
            "total_net_bps": 0.0,
            "std_net_bps": 0.0,
            "sharpe_per_trade": 0.0,
            "t_stat": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_bps": 0.0,
        }
    gross = [float(t["gross_return_bps"]) for t in trades]
    costs = [float(t["total_cost_bps"]) for t in trades]
    nets = [float(t["net_return_bps"]) for t in trades]
    wins = sum(1 for x in nets if x > 0)
    sum_pos = sum(x for x in nets if x > 0)
    sum_neg = abs(sum(x for x in nets if x < 0))
    pf = (sum_pos / sum_neg) if sum_neg > 1e-12 else (float("inf") if sum_pos > 0 else 0.0)

    avg_net = sum(nets) / n
    if n >= 2:
        var = sum((x - avg_net) ** 2 for x in nets) / (n - 1)
        std = math.sqrt(max(0.0, var))
    else:
        std = 0.0
    sharpe = (avg_net / std) if std > 1e-12 else 0.0
    t_stat = (sharpe * math.sqrt(n)) if std > 1e-12 else 0.0

    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for x in nets:
        cum += x
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd

    return {
        "n_trades": n,
        "win_rate": wins / n,
        "avg_gross_bps": sum(gross) / n,
        "avg_cost_bps": sum(costs) / n,
        "avg_net_bps": avg_net,
        "total_gross_bps": sum(gross),
        "total_cost_bps": sum(costs),
        "total_net_bps": sum(nets),
        "std_net_bps": std,
        "sharpe_per_trade": sharpe,
        "t_stat": t_stat,
        "profit_factor": pf if math.isfinite(pf) else None,
        "max_drawdown_bps": max_dd,
    }


def evaluate_signal_series_net_of_fee(
    observations: Sequence[Mapping[str, Any]],
    signals: Sequence[int],
    *,
    fee_model: Optional[FeeModel] = None,
    hold_bars: int = 1,
    min_samples: int = 30,
    non_overlapping: bool = True,
    data_level: str = "L2_AGGREGATED",
    signal_name: str = "custom",
    symbol: str = "UNKNOWN",
    venue: str = "UNKNOWN",
    run_stress_2x: bool = True,
) -> Dict[str, Any]:
    """Strict event-time net-of-fee evaluator.

    HARD INVARIANT: Signal emitted at index ``t`` executes strictly at ``t + 1``.
    Same-bar/same-tick close fills are impossible.
    """
    lvl = validate_data_level(data_level)
    fm = fee_model or FeeModel()
    n = min(len(observations), len(signals))
    hb = max(1, int(hold_bars))
    mult = max(0.0, float(fm.cost_multiplier))

    entry_is_taker = str(fm.entry_mode).lower().strip() != "maker"
    exit_is_taker = str(fm.exit_mode).lower().strip() != "maker"
    entry_fee_bps = mult * (fm.taker_fee_bps if entry_is_taker else fm.maker_fee_bps)
    exit_fee_bps = mult * (fm.taker_fee_bps if exit_is_taker else fm.maker_fee_bps)

    trades: List[Dict[str, Any]] = []
    rejected_spread = 0
    unfilled_end = 0
    skipped_overlap = 0
    next_free_idx = 0

    for t in range(n):
        d = int(signals[t] or 0)
        if d == 0:
            continue
        direction = 1 if d > 0 else -1
        entry_idx = t + 1  # ZERO LOOK-AHEAD: strictly t+1
        if entry_idx >= len(observations):
            unfilled_end += 1
            continue
        if non_overlapping and entry_idx < next_free_idx:
            skipped_overlap += 1
            continue

        entry_obs = observations[entry_idx]
        exit_idx = min(entry_idx + hb, len(observations) - 1)
        if exit_idx <= entry_idx:
            unfilled_end += 1
            continue
        exit_obs = observations[exit_idx]

        entry_spread = _obs_spread_bps(entry_obs, fm.spread_bps)
        if entry_spread > float(fm.max_spread_bps):
            rejected_spread += 1
            continue
        exit_spread = _obs_spread_bps(exit_obs, fm.spread_bps)

        entry_px = _obs_entry_price(entry_obs)
        exit_px = _obs_exit_price(exit_obs)
        if entry_px is None or exit_px is None:
            continue

        gross_bps = direction * ((exit_px - entry_px) / entry_px) * 10_000.0
        spread_cost_bps = mult * (
            (0.5 * entry_spread if entry_is_taker else 0.0)
            + (0.5 * exit_spread if exit_is_taker else 0.0)
        )
        slip_cost_bps = mult * (
            (max(0.0, float(fm.slippage_bps_per_side)) if entry_is_taker else 0.0)
            + (max(0.0, float(fm.slippage_bps_per_side)) if exit_is_taker else 0.0)
        )
        e_ts = _num(entry_obs.get("ts_ms"))
        x_ts = _num(exit_obs.get("ts_ms"))
        if e_ts is not None and x_ts is not None and x_ts > e_ts:
            holding_ms = x_ts - e_ts
        else:
            holding_ms = (exit_idx - entry_idx) * max(1, int(fm.bar_duration_ms))
        funding_bps = mult * abs(float(fm.funding_bps_per_8h)) * (holding_ms / 28_800_000.0)

        total_cost_bps = entry_fee_bps + exit_fee_bps + spread_cost_bps + slip_cost_bps + funding_bps
        net_bps = gross_bps - total_cost_bps

        trades.append({
            "signal_idx": t,
            "entry_idx": entry_idx,
            "exit_idx": exit_idx,
            "direction": direction,
            "entry_price": entry_px,
            "exit_price": exit_px,
            "gross_return_bps": gross_bps,
            "fee_bps": entry_fee_bps + exit_fee_bps,
            "spread_bps": spread_cost_bps,
            "slippage_bps": slip_cost_bps,
            "funding_bps": funding_bps,
            "total_cost_bps": total_cost_bps,
            "net_return_bps": net_bps,
            "holding_ms": holding_ms,
        })
        if non_overlapping:
            next_free_idx = exit_idx

    metrics = _compute_eval_metrics(trades)

    stress_2x: Optional[Dict[str, Any]] = None
    if run_stress_2x and abs(mult - 1.0) < 1e-12:
        fm2 = FeeModel(**{**asdict(fm), "cost_multiplier": 2.0})
        stress_res = evaluate_signal_series_net_of_fee(
            observations,
            signals,
            fee_model=fm2,
            hold_bars=hb,
            min_samples=min_samples,
            non_overlapping=non_overlapping,
            data_level=lvl,
            signal_name=signal_name,
            symbol=symbol,
            venue=venue,
            run_stress_2x=False,
        )
        stress_2x = stress_res["metrics"]

    n_trades = metrics["n_trades"]
    if n_trades < int(min_samples):
        status = "INSUFFICIENT_DATA"
        has_edge = False
    elif metrics["avg_net_bps"] > 0 and metrics["t_stat"] >= 2.0 and (stress_2x is None or stress_2x["avg_net_bps"] > 0):
        status = "CANDIDATE_EDGE_RESEARCH_ONLY"
        has_edge = True
    elif metrics["avg_net_bps"] > 0 and stress_2x is not None and stress_2x["avg_net_bps"] <= 0:
        status = "FRAGILE_COST_SENSITIVE"
        has_edge = False
    else:
        status = "NO_EDGE"
        has_edge = False

    return {
        "engine_version": ENGINE_VERSION,
        "signal_name": signal_name,
        "symbol": str(symbol or "UNKNOWN").upper(),
        "venue": str(venue or "UNKNOWN").upper(),
        "data_level": lvl,
        "execution_rule": "SIGNAL_T_FILL_T_PLUS_1",
        "cost_multiplier": mult,
        "fee_model": asdict(fm),
        "status": status,
        "has_edge": has_edge,
        "metrics": metrics,
        "stress_2x": stress_2x,
        "rejected_spread_filter": rejected_spread,
        "unfilled_end_of_series": unfilled_end,
        "skipped_overlap": skipped_overlap,
        "trades": trades,
        "live_authorized": "UNREACHABLE",
        "disclaimer": "Historical/event simulation only. Not live fills or guaranteed profit.",
    }


# ---------------------------------------------------------------------------
# Public Catalog for API / Desktop OS UI
# ---------------------------------------------------------------------------
def get_signals_v2_catalog() -> Dict[str, Any]:
    """Return exact specs, formulas, data levels, and fee hurdles for Rank #1-#4."""
    hl_rt_taker_bps = 2.0 * DEFAULT_TAKER_FEE_BPS
    hl_rt_maker_bps = 2.0 * DEFAULT_MAKER_FEE_BPS
    return {
        "engine_version": ENGINE_VERSION,
        "execution_rule": "SIGNAL_T_FILL_T_PLUS_1",
        "default_fee_schedule": {
            "venue": "Hyperliquid Tier-0",
            "taker_fee_bps": DEFAULT_TAKER_FEE_BPS,
            "maker_fee_bps": DEFAULT_MAKER_FEE_BPS,
            "round_trip_taker_fee_bps": hl_rt_taker_bps,
            "round_trip_maker_fee_bps": hl_rt_maker_bps,
            "stress_multiplier": 2.0,
        },
        "allowed_data_levels": sorted(ALLOWED_DATA_LEVELS),
        "forbidden_claims": ["L3_ORDER_BY_ORDER_ON_FREE_FEEDS", "MODELED_LIQUIDATION_HEATMAPS", "SAME_BAR_CLOSE_FILLS"],
        "signals": [
            {
                "rank": 1,
                "id": "rank1_multilevel_ofi_ti",
                "name": "Multi-Level OFI + Trade Imbalance (Lee-Ready)",
                "formula": "S_t = alpha * z(OFI_t) + beta * z(TI_t)",
                "references": ["Cont, Kukanov & Stoikov (2014)", "Lee & Ready (1991)"],
                "data_level": "L2_AGGREGATED",
                "min_fee_hurdle_bps": hl_rt_taker_bps,
                "maker_fee_hurdle_bps": hl_rt_maker_bps,
                "entry_point": "compute_rank1_ofi_ti_signal",
            },
            {
                "rank": 2,
                "id": "rank2_stoikov_microprice",
                "name": "Stoikov L1 & L2 Depth-Weighted Microprice",
                "formula": "M_t=(Pa*Qb+Pb*Qa)/(Qb+Qa); I_t=(Qb-Qa)/(Qb+Qa); d_t=(M_t-mid)/spread",
                "references": ["Stoikov (2018)"],
                "data_level": "L2_AGGREGATED",
                "min_fee_hurdle_bps": hl_rt_taker_bps,
                "maker_fee_hurdle_bps": hl_rt_maker_bps,
                "entry_point": "compute_rank2_microprice_signal",
            },
            {
                "rank": 3,
                "id": "rank3_liquidation_cascade",
                "name": "Realized Liquidation Cascade Detector",
                "formula": "C_{t,w}=L+S; R_{t,w}=(L-S)/(L+S); delta_OI=OI_now-OI_prev",
                "references": ["Realized public liquidation tape only; heatmaps rejected as NON_REALIZED"],
                "data_level": "L1",
                "min_fee_hurdle_bps": hl_rt_taker_bps,
                "maker_fee_hurdle_bps": hl_rt_maker_bps,
                "entry_point": "compute_rank3_liquidation_cascade",
            },
            {
                "rank": 4,
                "id": "rank4_cross_venue_lead_lag",
                "name": "Cross-Venue Lead-Lag (Clock-Skew Guarded)",
                "formula": "G_{t,delta}=(r_L-r_F)*10000; basis=(P_L-P_F)/P_F*10000",
                "references": ["Two-leg taker fee hurdle + strict clock-skew filter"],
                "data_level": "L1",
                "min_fee_hurdle_bps": hl_rt_taker_bps,
                "maker_fee_hurdle_bps": hl_rt_maker_bps,
                "entry_point": "compute_rank4_lead_lag",
            },
        ],
        "evaluator_entry_point": "evaluate_signal_series_net_of_fee",
        "research_only": True,
        "live_authorized": "UNREACHABLE",
    }
