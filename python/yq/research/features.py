"""Mathematical Feature Engineering Layer (Phase 4).

Every function is pure, deterministic, returns None when inputs are missing or
invalid, and never reads future bars. Uses only standard library + numpy/math
and reuses existing formulas from yq.quant and yq.microstructure without
duplicating core definitions.

See docs/FEATURE_ENGINEERING_CATALOG.md for formulas, units, assumptions,
edge cases and complexity.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

from .. import microstructure as ms
from .. import quant as q
from .contracts import ExecutionMode, make_provenance

FEATURE_VERSION = "features_v1"


def _finite(vals: Sequence[Any]) -> list[float]:
    out: list[float] = []
    for v in vals or []:
        if v is None or isinstance(v, bool):
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fv):
            out.append(fv)
    return out


def _pos_prices(vals: Sequence[Any]) -> list[float] | None:
    out = _finite(vals)
    if len(out) != len(vals) or any(p <= 0 for p in out):
        return None
    return out


# ------------------------------------------------------------ 1. Price & return
def simple_returns(closes: Sequence[float]) -> list[float]:
    px = _pos_prices(closes)
    if px is None or len(px) < 2:
        return []
    return [px[i] / px[i - 1] - 1.0 for i in range(1, len(px))]


def log_returns(closes: Sequence[float]) -> list[float]:
    px = _pos_prices(closes)
    if px is None or len(px) < 2:
        return []
    return [math.log(px[i] / px[i - 1]) for i in range(1, len(px))]


def multi_horizon_returns(closes: Sequence[float], horizons: Sequence[int] = (1, 3, 5, 10, 20, 60)) -> dict[str, float | None]:
    px = _pos_prices(closes)
    out: dict[str, float | None] = {}
    for h in horizons:
        key = f"ret_{int(h)}"
        if px is None or h <= 0 or len(px) <= h:
            out[key] = None
        else:
            out[key] = px[-1] / px[-1 - int(h)] - 1.0
    return out


def rolling_volatility(returns: Sequence[float], window: int = 20) -> float | None:
    rs = _finite(returns)
    if window < 2 or len(rs) < window:
        return None
    w = rs[-window:]
    m = sum(w) / window
    var = sum((x - m) ** 2 for x in w) / (window - 1)
    return math.sqrt(max(0.0, var))


def rolling_parkinson_vol(highs: Sequence[float], lows: Sequence[float], window: int = 20) -> float | None:
    if len(highs) < window or len(lows) < window or window < 1:
        return None
    terms: list[float] = []
    for h, l in zip(highs[-window:], lows[-window:]):
        try:
            fh, fl = float(h), float(l)
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(fh) and math.isfinite(fl)) or fh <= 0 or fl <= 0 or fh < fl:
            return None
        terms.append(math.log(fh / fl) ** 2)
    return math.sqrt(sum(terms) / (window * 4.0 * math.log(2.0)))


def rolling_garman_klass_vol(
    opens: Sequence[float], highs: Sequence[float], lows: Sequence[float], closes: Sequence[float],
    window: int = 20,
) -> float | None:
    """Rolling Garman-Klass volatility. Returns None if OHLC violates assumptions or variance < 0."""
    n = min(len(opens), len(highs), len(lows), len(closes))
    if n < window or window < 1:
        return None
    c2 = 2.0 * math.log(2.0) - 1.0
    total = 0.0
    for o, h, l, c in zip(opens[-window:], highs[-window:], lows[-window:], closes[-window:]):
        try:
            fo, fh, fl, fc = float(o), float(h), float(l), float(c)
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(x) and x > 0 for x in (fo, fh, fl, fc)) or fh < fl:
            return None
        if fo < fl * 0.999999 or fo > fh * 1.000001 or fc < fl * 0.999999 or fc > fh * 1.000001:
            return None
        total += 0.5 * math.log(fh / fl) ** 2 - c2 * math.log(fc / fo) ** 2
    mean_var = total / window
    return math.sqrt(max(0.0, mean_var))


def volatility_clustering(returns: Sequence[float], window: int = 40, lag: int = 1) -> float | None:
    """Lag-k autocorrelation of |r_t| (measures clustering of volatility shocks)."""
    rs = [abs(r) for r in _finite(returns)]
    if lag < 1 or len(rs) < max(window, lag + 3):
        return None
    w = rs[-window:]
    return autocorrelation(w, lag)


def drawdown_and_recovery(prices: Sequence[float]) -> dict[str, Any]:
    """Current drawdown, max drawdown, bars since peak, recovery ratio."""
    px = _pos_prices(prices)
    if not px:
        return {"current_dd": None, "max_dd": None, "bars_since_peak": None,
                "max_dd_duration": None, "recovery_pct": None, "peak": None}
    peak = px[0]
    peak_idx = 0
    mdd = 0.0
    cur_dur = 0
    max_dur = 0
    for i, p in enumerate(px):
        if p >= peak:
            peak = p
            peak_idx = i
            cur_dur = 0
        else:
            dd = (p - peak) / peak
            if dd < mdd:
                mdd = dd
            cur_dur += 1
            if cur_dur > max_dur:
                max_dur = cur_dur
    cur_dd = (px[-1] - peak) / peak
    trough = min(px[peak_idx:]) if peak_idx < len(px) else px[-1]
    denom = peak - trough
    recovery = 1.0 if cur_dd == 0.0 else ((px[-1] - trough) / denom if denom > 0 else None)
    return {
        "current_dd": cur_dd,
        "max_dd": abs(mdd),
        "bars_since_peak": len(px) - 1 - peak_idx,
        "max_dd_duration": max_dur,
        "recovery_pct": recovery,
        "peak": peak,
    }


# ------------------------------------------------------------ 2. Order-book
def order_book_research_features(
    bids: Sequence[Sequence[float]] | None,
    asks: Sequence[Sequence[float]] | None,
    *,
    prev_bids: Sequence[Sequence[float]] | None = None,
    prev_asks: Sequence[Sequence[float]] | None = None,
    impact_notional_usd: float = 1000.0,
    update_rate_per_sec: float | None = None,
) -> dict[str, Any]:
    """Extend microstructure_v1 with depth changes, impact proxy & queue pressure proxy.

    Explicit note: queue pressure proxy is derived from *aggregated L2* top-of-book
    quantities, NOT true L3 individual order queue position.
    """
    base = ms.compute_book_features(bids or [], asks or [])
    if not base.get("valid"):
        return {**base, "depth_change_bid_5": None, "depth_change_ask_5": None,
                "price_impact_buy_bps": None, "price_impact_sell_bps": None,
                "queue_pressure_proxy": None, "update_rate_per_sec": update_rate_per_sec,
                "data_level": "L2_AGGREGATED", "feature_version": FEATURE_VERSION}
    mid = base["mid"]
    qty_est = (impact_notional_usd / mid) if mid and mid > 0 else None
    buy_imp = q.walk_the_book(asks or [], qty_est, "BUY", mid) if qty_est else None
    sell_imp = q.walk_the_book(bids or [], qty_est, "SELL", mid) if qty_est else None
    dc_bid = dc_ask = None
    if prev_bids and prev_asks and ms.validate_book(prev_bids, prev_asks):
        dc_bid = ms.depth_sum(bids or [], 5) - ms.depth_sum(prev_bids, 5)
        dc_ask = ms.depth_sum(asks or [], 5) - ms.depth_sum(prev_asks, 5)
    b1q = float(bids[0][1]) if bids else 0.0
    a1q = float(asks[0][1]) if asks else 0.0
    qp = (b1q - a1q) / (b1q + a1q) if (b1q + a1q) > 0 else None
    return {
        **base,
        "depth_change_bid_5": dc_bid,
        "depth_change_ask_5": dc_ask,
        "price_impact_buy_bps": buy_imp["slippage_bps"] if buy_imp else None,
        "price_impact_sell_bps": sell_imp["slippage_bps"] if sell_imp else None,
        "queue_pressure_proxy": qp,
        "queue_pressure_note": "L2 top-of-book imbalance proxy; not L3 queue position.",
        "update_rate_per_sec": update_rate_per_sec,
        "data_level": "L2_AGGREGATED",
        "feature_version": FEATURE_VERSION,
    }


# ------------------------------------------------------------ 3. Trade-flow
def trade_flow_research_features(
    trades: Sequence[dict],
    *,
    prices: Sequence[float] | None = None,
    window_ms: int | None = None,
) -> dict[str, Any]:
    """Compute trade-flow research metrics from normalized aggTrade-like dicts.

    Expected keys per trade: px, qty, aggressor ('BUY'/'SELL'/'UNKNOWN'),
    exchange_ts_ms.
    """
    clean = [
        t for t in (trades or [])
        if isinstance(t, dict) and (t.get("px") or 0) > 0 and (t.get("qty") or 0) > 0
    ]
    if not clean:
        return {
            "buy_volume": 0.0, "sell_volume": 0.0, "unknown_volume": 0.0,
            "volume_delta": 0.0, "cvd": 0.0, "trade_count": 0,
            "trade_intensity_per_sec": None, "buy_sell_imbalance": None,
            "size_mean": None, "size_median": None, "size_p95": None, "size_max": None,
            "volume_acceleration": None, "delta_divergence": None,
            "flow_persistence": None, "data_level": "AGG_TRADE_100MS",
            "feature_version": FEATURE_VERSION,
        }
    if window_ms is not None and clean[-1].get("exchange_ts_ms") is not None:
        end_ts = int(clean[-1]["exchange_ts_ms"])
        clean = [t for t in clean if t.get("exchange_ts_ms") is not None and end_ts - int(t["exchange_ts_ms"]) <= window_ms]
    buy = sell = unk = 0.0
    sizes: list[float] = []
    signs: list[float] = []
    cvd_val = 0.0
    for t in clean:
        qty = float(t["qty"])
        sizes.append(qty)
        agg = str(t.get("aggressor") or "UNKNOWN").upper()
        if agg == "BUY":
            buy += qty
            cvd_val += qty
            signs.append(1.0)
        elif agg == "SELL":
            sell += qty
            cvd_val -= qty
            signs.append(-1.0)
        else:
            unk += qty
            signs.append(0.0)
    tot = buy + sell
    imb = (buy - sell) / tot if tot > 0 else None
    sizes_s = sorted(sizes)
    t_first = clean[0].get("exchange_ts_ms")
    t_last = clean[-1].get("exchange_ts_ms")
    dur_s = ((int(t_last) - int(t_first)) / 1000.0) if (t_first is not None and t_last is not None and int(t_last) > int(t_first)) else None
    intensity = len(clean) / dur_s if dur_s else None

    # Volume acceleration: second half volume minus first half volume, normalized
    vol_accel = None
    if len(sizes) >= 4:
        half = len(sizes) // 2
        v1 = sum(sizes[:half])
        v2 = sum(sizes[half:])
        vol_accel = (v2 - v1) / max(v1 + v2, 1e-12)

    # Flow persistence: lag-1 autocorrelation of signed aggressor indicators
    persistence = autocorrelation(signs, 1) if len(signs) >= 5 else None

    # Delta divergence: price change sign vs delta sign
    div = None
    if prices is not None and len(prices) >= 2 and prices[0] and prices[-1]:
        p_ret = float(prices[-1]) / float(prices[0]) - 1.0
        if tot > 0 and abs(p_ret) > 1e-12:
            d_norm = (buy - sell) / tot
            div = -1.0 if (p_ret > 0 and d_norm < -0.1) else (1.0 if (p_ret < 0 and d_norm > 0.1) else 0.0)
    elif len(clean) >= 2:
        p0, p1 = float(clean[0]["px"]), float(clean[-1]["px"])
        if p0 > 0 and tot > 0:
            p_ret = p1 / p0 - 1.0
            d_norm = (buy - sell) / tot
            div = -1.0 if (p_ret > 0 and d_norm < -0.1) else (1.0 if (p_ret < 0 and d_norm > 0.1) else 0.0)

    return {
        "buy_volume": buy,
        "sell_volume": sell,
        "unknown_volume": unk,
        "volume_delta": buy - sell,
        "cvd": cvd_val,
        "trade_count": len(clean),
        "trade_intensity_per_sec": intensity,
        "buy_sell_imbalance": imb,
        "size_mean": sum(sizes) / len(sizes),
        "size_median": quantile(sizes_s, 0.50),
        "size_p95": quantile(sizes_s, 0.95),
        "size_max": sizes_s[-1],
        "volume_acceleration": vol_accel,
        "delta_divergence": div,
        "flow_persistence": persistence,
        "data_level": "AGG_TRADE_100MS",
        "feature_version": FEATURE_VERSION,
    }


# ------------------------------------------------------------ 4. Volume & auction
def _candle_tp_vol(c: dict) -> tuple[float, float] | None:
    try:
        tp = (float(c["high"]) + float(c["low"]) + float(c["close"])) / 3.0
        v = float(c["volume"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(tp) and math.isfinite(v)) or tp <= 0 or v < 0:
        return None
    return tp, v


def vwap_suite(candles: Sequence[dict], *, rolling_window: int = 20, anchor_index: int | None = None,
               session_start_ms: int | None = None) -> dict[str, Any]:
    """Session VWAP, rolling VWAP, and anchored VWAP with explicit anchor metadata."""
    if not candles:
        return {"session_vwap": None, "rolling_vwap": None, "anchored_vwap": None,
                "anchor_index": anchor_index, "session_start_ms": session_start_ms}

    def _calc(sub: Sequence[dict]) -> float | None:
        ps, vs = [], []
        for c in sub:
            tv = _candle_tp_vol(c)
            if tv is not None:
                ps.append(tv[0])
                vs.append(tv[1])
        return q.vwap(ps, vs)

    if session_start_ms is not None:
        sess = [c for c in candles if (c.get("open_time") or 0) >= session_start_ms]
    else:
        # Default session: UTC day of the latest candle (explicitly noted).
        last_t = candles[-1].get("open_time")
        if last_t is not None:
            day_start = (int(last_t) // 86_400_000) * 86_400_000
            sess = [c for c in candles if (c.get("open_time") or 0) >= day_start]
            session_start_ms = day_start
        else:
            sess = list(candles)

    roll = list(candles[-max(1, rolling_window):])
    if anchor_index is not None and 0 <= anchor_index < len(candles):
        anc = list(candles[anchor_index:])
    else:
        anc = []
    return {
        "session_vwap": _calc(sess),
        "session_start_ms": session_start_ms,
        "rolling_vwap": _calc(roll),
        "rolling_window": rolling_window,
        "anchored_vwap": _calc(anc) if anc else None,
        "anchor_index": anchor_index if anc else None,
        "feature_version": FEATURE_VERSION,
    }


def volume_profile_extended(candles: Sequence[dict], *, bins: int = 24,
                            prev_candles: Sequence[dict] | None = None) -> dict[str, Any] | None:
    """Extend yq.quant.volume_profile with HHI concentration and distribution shift."""
    base = q.volume_profile(candles, bins=bins)
    if base is None:
        return None
    lo, hi = base["low"], base["high"]
    width = (hi - lo) / bins
    vols = [0.0] * bins
    for c in candles:
        tv = _candle_tp_vol(c)
        if tv is None:
            continue
        idx = min(bins - 1, max(0, int((tv[0] - lo) / width)))
        vols[idx] += tv[1]
    total = sum(vols)
    probs = [v / total for v in vols] if total > 0 else [0.0] * bins
    hhi = sum(p * p for p in probs)
    shift = None
    if prev_candles:
        p_vols = [0.0] * bins
        for c in prev_candles:
            tv = _candle_tp_vol(c)
            if tv is None:
                continue
            idx = min(bins - 1, max(0, int((tv[0] - lo) / width)))
            p_vols[idx] += tv[1]
        p_tot = sum(p_vols)
        if p_tot > 0:
            p_probs = [v / p_tot for v in p_vols]
            shift = 0.5 * sum(abs(a - b) for a, b in zip(probs, p_probs))  # TV distance [0, 1]
    return {
        **base,
        "concentration_hhi": hhi,
        "distribution_shift_tv": shift,
        "histogram": vols,
        "data_level": "CANDLE_APPROXIMATION",
        "feature_version": FEATURE_VERSION,
    }


# ------------------------------------------------------------ 5. Statistical
def quantile(sorted_vals: Sequence[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    p = max(0.0, min(1.0, float(p)))
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = p * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def quantiles(values: Sequence[float], probs: Sequence[float] = (0.05, 0.25, 0.50, 0.75, 0.95)) -> dict[str, float | None]:
    sv = sorted(_finite(values))
    return {f"q{int(round(p * 100)):02d}": quantile(sv, p) for p in probs}


def rolling_correlation(x: Sequence[float], y: Sequence[float], window: int | None = None) -> float | None:
    n = min(len(x), len(y))
    if window is not None:
        if n < window:
            return None
        xs = _finite(x[-window:])
        ys = _finite(y[-window:])
    else:
        xs = _finite(x[-n:])
        ys = _finite(y[-n:])
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    num = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    dx = math.sqrt(sum((a - mx) ** 2 for a in xs))
    dy = math.sqrt(sum((b - my) ** 2 for b in ys))
    if dx == 0 or dy == 0:
        return None
    return max(-1.0, min(1.0, num / (dx * dy)))


def cross_correlation(x: Sequence[float], y: Sequence[float], lag: int = 0) -> float | None:
    """Correlation of x_{t} with y_{t+lag} (lag > 0 means x leads y)."""
    n = min(len(x), len(y))
    if n <= abs(lag) + 2:
        return None
    if lag > 0:
        return rolling_correlation(x[: n - lag], y[lag:n])
    if lag < 0:
        k = -lag
        return rolling_correlation(x[k:n], y[: n - k])
    return rolling_correlation(x[:n], y[:n])


def autocorrelation(values: Sequence[float], lag: int = 1) -> float | None:
    vs = _finite(values)
    if lag < 1 or len(vs) <= lag + 2:
        return None
    m = sum(vs) / len(vs)
    den = sum((x - m) ** 2 for x in vs)
    if den == 0:
        return None
    num = sum((vs[i] - m) * (vs[i - lag] - m) for i in range(lag, len(vs)))
    return max(-1.0, min(1.0, num / den))


def partial_autocorrelation(values: Sequence[float], max_lag: int = 5) -> dict[int, float | None]:
    """Durbin-Levinson PACF from sample autocorrelations."""
    vs = _finite(values)
    out: dict[int, float | None] = {}
    acfs = [autocorrelation(vs, k) for k in range(1, max_lag + 1)]
    if any(a is None for a in acfs):
        return {k: None for k in range(1, max_lag + 1)}
    phi: list[list[float]] = [[0.0] * (max_lag + 1) for _ in range(max_lag + 1)]
    for k in range(1, max_lag + 1):
        rk = float(acfs[k - 1])  # type: ignore[arg-type]
        if k == 1:
            phi[1][1] = rk
        else:
            num = rk - sum(phi[k - 1][j] * float(acfs[k - j - 1]) for j in range(1, k))  # type: ignore[arg-type]
            den = 1.0 - sum(phi[k - 1][j] * float(acfs[j - 1]) for j in range(1, k))  # type: ignore[arg-type]
            if abs(den) < 1e-12:
                out[k] = None
                continue
            val = max(-1.0, min(1.0, num / den))
            phi[k][k] = val
            for j in range(1, k):
                phi[k][j] = phi[k - 1][j] - val * phi[k - 1][k - j]
        out[k] = phi[k][k]
    return out


def shannon_entropy(values: Sequence[float], bins: int = 12) -> float | None:
    """Histogram Shannon entropy in nats (0 = constant, ln(bins) = uniform)."""
    vs = _finite(values)
    if len(vs) < 5 or bins < 2:
        return None
    lo, hi = min(vs), max(vs)
    if hi <= lo:
        return 0.0
    width = (hi - lo) / bins
    counts = [0] * bins
    for v in vs:
        idx = min(bins - 1, max(0, int((v - lo) / width)))
        counts[idx] += 1
    n = len(vs)
    ent = 0.0
    for c in counts:
        if c > 0:
            p = c / n
            ent -= p * math.log(p)
    return ent


def skewness(values: Sequence[float]) -> float | None:
    vs = _finite(values)
    n = len(vs)
    if n < 3:
        return None
    m = sum(vs) / n
    m2 = sum((x - m) ** 2 for x in vs) / n
    if m2 <= 0:
        return None
    m3 = sum((x - m) ** 3 for x in vs) / n
    return m3 / (m2 ** 1.5)


def excess_kurtosis(values: Sequence[float]) -> float | None:
    vs = _finite(values)
    n = len(vs)
    if n < 4:
        return None
    m = sum(vs) / n
    m2 = sum((x - m) ** 2 for x in vs) / n
    if m2 <= 0:
        return None
    m4 = sum((x - m) ** 4 for x in vs) / n
    return m4 / (m2 * m2) - 3.0


def robust_volatility_mad(returns: Sequence[float]) -> float | None:
    """1.4826 * MAD (consistent estimator of Gaussian sigma, outlier-robust)."""
    rs = sorted(_finite(returns))
    if len(rs) < 5:
        return None
    med = quantile(rs, 0.5)
    if med is None:
        return None
    devs = sorted(abs(x - med) for x in rs)
    mad = quantile(devs, 0.5)
    return None if mad is None else 1.4826 * mad


def variance_ratio(prices: Sequence[float], k: int = 5) -> float | None:
    """Lo-MacKinlay variance ratio Var(r_k) / (k * Var(r_1)).

    VR < 1 suggests mean reversion; VR > 1 suggests trend persistence.
    """
    rets = log_returns(prices)
    if k < 2 or len(rets) < max(20, k * 4):
        return None
    m1 = sum(rets) / len(rets)
    v1 = sum((r - m1) ** 2 for r in rets) / (len(rets) - 1)
    if v1 <= 0:
        return None
    rk = [sum(rets[i: i + k]) for i in range(len(rets) - k + 1)]
    mk = sum(rk) / len(rk)
    vk = sum((r - mk) ** 2 for r in rk) / (len(rk) - 1)
    return vk / (k * v1)


def hurst_exponent(prices: Sequence[float], max_lag: int = 20) -> float | None:
    """Simple log-price variance-scaling Hurst estimate (H < 0.5 MR, > 0.5 trend).

    Requires >= 60 prices; labelled as an estimate, not a proof of regime.
    """
    px = _pos_prices(prices)
    if px is None or len(px) < 60:
        return None
    lp = [math.log(p) for p in px]
    lags = [l for l in range(2, min(max_lag + 1, len(lp) // 3))]
    if len(lags) < 4:
        return None
    xs: list[float] = []
    ys: list[float] = []
    for l in lags:
        diffs = [lp[i] - lp[i - l] for i in range(l, len(lp))]
        m = sum(diffs) / len(diffs)
        var = sum((d - m) ** 2 for d in diffs) / len(diffs)
        if var > 0:
            xs.append(math.log(l))
            ys.append(math.log(math.sqrt(var)))
    if len(xs) < 4:
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    return max(0.0, min(1.0, slope))


def ou_half_life(prices: Sequence[float]) -> float | None:
    """Estimate Ornstein-Uhlenbeck mean-reversion half-life in bars via AR(1) on log-price.

    Returns None when beta >= 0 (no mean reversion detected).
    """
    px = _pos_prices(prices)
    if px is None or len(px) < 30:
        return None
    lp = [math.log(p) for p in px]
    x = lp[:-1]
    dy = [lp[i] - lp[i - 1] for i in range(1, len(lp))]
    mx = sum(x) / len(x)
    my = sum(dy) / len(dy)
    den = sum((xi - mx) ** 2 for xi in x)
    if den <= 0:
        return None
    beta = sum((xi - mx) * (di - my) for xi, di in zip(x, dy)) / den
    if beta >= -1e-6:
        return None
    return -math.log(2.0) / beta


def compute_feature_vector(
    candles: Sequence[dict],
    *,
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    market_type: str = "PERP_USDT",
    data_mode: str | ExecutionMode = ExecutionMode.HISTORICAL,
    source: str = "historical_candles",
    bids: Sequence[Sequence[float]] | None = None,
    asks: Sequence[Sequence[float]] | None = None,
    trades: Sequence[dict] | None = None,
) -> dict[str, Any]:
    """Compute a complete, versioned, provenance-tagged feature vector strictly from past bars."""
    if not candles or len(candles) < 2:
        return {
            "ok": False,
            "reason": "INSUFFICIENT_CANDLES",
            "provenance": make_provenance(venue=venue, symbol=symbol, market_type=market_type,
                                          source=source, data_quality="INSUFFICIENT", data_mode=data_mode),
        }
    opens = [float(c["open"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    closes = [float(c["close"]) for c in candles]
    last_ts = int(candles[-1].get("close_time") or candles[-1].get("open_time") or 0)
    rets = log_returns(closes)
    srets = simple_returns(closes)
    mh = multi_horizon_returns(closes)
    vw = vwap_suite(candles, rolling_window=min(20, len(candles)))
    prev_slice = candles[-40:-20] if len(candles) >= 40 else None
    vp = volume_profile_extended(candles[-20:], bins=24, prev_candles=prev_slice)
    atr_v = q.atr(highs, lows, closes, 14)
    z20 = q.zscore(closes, min(20, len(closes)))
    dd = drawdown_and_recovery(closes)
    pacf = partial_autocorrelation(rets, 3)

    features: dict[str, Any] = {
        "price": closes[-1],
        "simple_return_1": srets[-1] if srets else None,
        "log_return_1": rets[-1] if rets else None,
        **mh,
        "rolling_vol_20": rolling_volatility(rets, 20),
        "realized_vol_20": q.realized_volatility(closes[-21:]) if len(closes) >= 21 else None,
        "ewma_vol": q.ewma_volatility(rets[-60:], 0.94) if rets else None,
        "atr_14": atr_v,
        "atr_pct": (atr_v / closes[-1] * 100.0) if (atr_v is not None and closes[-1] > 0) else None,
        "parkinson_vol_20": rolling_parkinson_vol(highs, lows, 20),
        "garman_klass_vol_20": rolling_garman_klass_vol(opens, highs, lows, closes, 20),
        "vol_clustering_40": volatility_clustering(rets, 40, 1),
        "drawdown": dd,
        "vwap": vw,
        "vwap_dev_bps": ((closes[-1] - vw["rolling_vwap"]) / vw["rolling_vwap"] * 10_000.0)
        if vw.get("rolling_vwap") else None,
        "volume_profile": {k: v for k, v in (vp or {}).items() if k != "histogram"} if vp else None,
        "zscore_20": z20,
        "rsi_14": q.rsi(closes, 14),
        "autocorr_1": autocorrelation(rets, 1),
        "pacf_1": pacf.get(1),
        "pacf_2": pacf.get(2),
        "pacf_3": pacf.get(3),
        "entropy_rets": shannon_entropy(rets[-60:], 12),
        "skew_rets": skewness(rets[-60:]),
        "kurtosis_rets": excess_kurtosis(rets[-60:]),
        "quantiles_rets": quantiles(rets[-60:]),
        "robust_vol_mad": robust_volatility_mad(rets[-60:]),
        "variance_ratio_5": variance_ratio(closes[-100:], 5),
        "hurst_est": hurst_exponent(closes[-120:]),
        "ou_half_life_bars": ou_half_life(closes[-120:]),
        "order_book": order_book_research_features(bids, asks) if (bids and asks) else None,
        "trade_flow": trade_flow_research_features(trades, prices=closes[-20:]) if trades else None,
    }
    return {
        "ok": True,
        "symbol": symbol.upper(),
        "bars": len(candles),
        "as_of_ts_ms": last_ts,
        "feature_version": FEATURE_VERSION,
        "features": features,
        "provenance": make_provenance(
            venue=venue, symbol=symbol, market_type=market_type, source=source,
            event_ts_ms=last_ts, receive_ts_ms=last_ts, feature_ts_ms=last_ts,
            data_quality="OK", data_mode=data_mode, calc_version=FEATURE_VERSION,
        ),
    }
