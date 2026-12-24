"""Phase 15 — Structural 1h/4h crypto futures edge strategies."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Sequence

STRATEGY_IDS = (
    "ts_donchian_atr_trend",
    "cs_relative_strength_rebal",
    "funding_basis_carry_fade",
    "oi_cvd_trend_v3",
)

PHASE15_VERSION = "phase15_structural_edge_v1"


def _atr(bars: Sequence[dict], period: int = 14) -> list[float]:
    """ATR series (Wilder smoothing). Returns list aligned to bars."""
    if not bars:
        return []
    trs = []
    for i, b in enumerate(bars):
        h = float(b.get("high") or 0.0)
        l = float(b.get("low") or 0.0)
        if i == 0:
            trs.append(h - l)
        else:
            prev_c = float(bars[i - 1].get("close") or 0.0)
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            trs.append(tr)
    out = [0.0] * len(bars)
    if len(bars) < period:
        return out
    # Initial SMA
    s = sum(trs[:period]) / period
    out[period - 1] = s
    for i in range(period, len(bars)):
        s = (s * (period - 1) + trs[i]) / period
        out[i] = s
    # Fill early values
    for i in range(period - 1):
        out[i] = out[period - 1] if period - 1 < len(out) else 0.0
    return out


def _ema(values: Sequence[float], span: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (span + 1)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(alpha * float(v) + (1 - alpha) * out[-1])
    return out


def _donchian_high(bars: Sequence[dict], lookback: int, i: int) -> float:
    start = max(0, i - lookback)
    return max(float(bars[j].get("high") or 0.0) for j in range(start, i))


def _donchian_low(bars: Sequence[dict], lookback: int, i: int) -> float:
    start = max(0, i - lookback)
    return min(float(bars[j].get("low") or 0.0) for j in range(start, i))


def _volatility_adjusted_return(bars: Sequence[dict], lookback: int, i: int) -> float:
    if i < lookback:
        return 0.0
    c_now = float(bars[i].get("close") or 0.0)
    c_then = float(bars[i - lookback].get("close") or 0.0)
    if c_then <= 0:
        return 0.0
    ret = (c_now - c_then) / c_then
    atr_vals = _atr(bars[:i + 1], 14)
    atr_now = atr_vals[-1] if atr_vals else 0.0
    if atr_now <= 0:
        return ret
    return ret / (atr_now / c_now) if c_now > 0 else ret


def generate_signals_ts_donchian_atr_trend(
    bars: Sequence[dict],
    *,
    lookback: int = 20,
    atr_period: int = 14,
    atr_stop_mult: float = 2.5,
    warmup: int = 50,
) -> list[dict]:
    """Time-series Donchian channel breakout with ATR trailing stop."""
    signals = []
    if len(bars) < warmup:
        return signals
    atrs = _atr(bars, atr_period)
    closes = [float(b.get("close") or 0.0) for b in bars]
    ema20 = _ema(closes, 20)
    for i in range(warmup, len(bars)):
        if i < lookback:
            continue
        c = float(bars[i].get("close") or 0.0)
        h_prev = _donchian_high(bars, lookback, i)
        l_prev = _donchian_low(bars, lookback, i)
        atr_now = atrs[i] if i < len(atrs) else 0.0
        if atr_now <= 0:
            continue
        delta = float(bars[i].get("delta") or 0.0)
        # Long: close breaks above N-bar high, positive EMA slope, positive delta
        ema_slope = (ema20[i] - ema20[i - 5]) / max(1e-9, ema20[i - 5]) if i >= 5 else 0.0
        if c > h_prev and ema_slope > 0 and delta > 0:
            stop = c - atr_stop_mult * atr_now
            target = c + 3.0 * atr_stop_mult * atr_now
            signals.append({
                "strategy_id": "ts_donchian_atr_trend",
                "ts_ms": int(bars[i].get("close_time") or bars[i].get("open_time") or 0),
                "side": "LONG",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": 48 * 60,
                "confidence": 0.6,
                "reason_codes": ["DONCHIAN_BREAKOUT", "EMA_SLOPE_POS", "DELTA_POS"],
            })
        # Short: close breaks below N-bar low, negative EMA slope, negative delta
        elif c < l_prev and ema_slope < 0 and delta < 0:
            stop = c + atr_stop_mult * atr_now
            target = c - 3.0 * atr_stop_mult * atr_now
            signals.append({
                "strategy_id": "ts_donchian_atr_trend",
                "ts_ms": int(bars[i].get("close_time") or bars[i].get("open_time") or 0),
                "side": "SHORT",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": 48 * 60,
                "confidence": 0.6,
                "reason_codes": ["DONCHIAN_BREAKDOWN", "EMA_SLOPE_NEG", "DELTA_NEG"],
            })
    return signals


def generate_signals_cs_relative_strength_rebal(
    bars_by_symbol: dict[str, Sequence[dict]],
    *,
    lookback_hours: int = 72,
    rebal_hours: int = 8,
    warmup: int = 100,
) -> dict[str, list[dict]]:
    """Cross-sectional momentum: rank symbols by vol-adjusted return, long top-2/short bottom-2."""
    result = {sym: [] for sym in bars_by_symbol}
    # Align by timestamp
    all_ts = set()
    for sym, bars in bars_by_symbol.items():
        for b in bars:
            all_ts.add(int(b.get("close_time") or b.get("open_time") or 0))
    all_ts = sorted(all_ts)
    # Track last rebal time
    last_rebal = 0
    for ts in all_ts:
        # Check if rebal time
        if ts - last_rebal < rebal_hours * 3_600_000:
            continue
        # Get current bar index for each symbol
        ranks = []
        for sym, bars in bars_by_symbol.items():
            # Find bar at this ts
            idx = None
            for j, b in enumerate(bars):
                bt = int(b.get("close_time") or b.get("open_time") or 0)
                if bt == ts:
                    idx = j
                    break
                if bt > ts:
                    idx = j - 1
                    break
            if idx is None or idx < 0 or idx >= len(bars):
                idx = len(bars) - 1
            if idx < warmup:
                continue
            va_ret = _volatility_adjusted_return(bars, lookback_hours, idx)
            ranks.append((sym, va_ret, idx))
        if len(ranks) < 4:
            continue
        ranks.sort(key=lambda x: x[1], reverse=True)
        last_rebal = ts
        # Long top-2, short bottom-2
        for sym, va_ret, idx in ranks[:2]:
            bars = bars_by_symbol[sym]
            b = bars[idx]
            c = float(b.get("close") or 0.0)
            atrs = _atr(bars[:idx + 1], 14)
            atr_now = atrs[-1] if atrs else c * 0.02
            if atr_now <= 0:
                atr_now = c * 0.02
            stop = c - 2.0 * atr_now
            target = c + 4.0 * atr_now
            result[sym].append({
                "strategy_id": "cs_relative_strength_rebal",
                "ts_ms": ts,
                "side": "LONG",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": rebal_hours * 60,
                "confidence": 0.55,
                "reason_codes": ["CS_MOMENTUM_TOP2", f"VA_RET={round(va_ret, 4)}"],
            })
        for sym, va_ret, idx in ranks[-2:]:
            bars = bars_by_symbol[sym]
            b = bars[idx]
            c = float(b.get("close") or 0.0)
            atrs = _atr(bars[:idx + 1], 14)
            atr_now = atrs[-1] if atrs else c * 0.02
            if atr_now <= 0:
                atr_now = c * 0.02
            stop = c + 2.0 * atr_now
            target = c - 4.0 * atr_now
            result[sym].append({
                "strategy_id": "cs_relative_strength_rebal",
                "ts_ms": ts,
                "side": "SHORT",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": rebal_hours * 60,
                "confidence": 0.55,
                "reason_codes": ["CS_MOMENTUM_BOTTOM2", f"VA_RET={round(va_ret, 4)}"],
            })
    return result


def generate_signals_funding_basis_carry_fade(
    bars: Sequence[dict],
    premium_bars: Sequence[dict],
    funding_rates: Sequence[dict],
    *,
    lookback_days: int = 30,
    warmup: int = 100,
) -> list[dict]:
    """Fade extreme funding + basis when price shows momentum exhaustion."""
    signals = []
    if len(bars) < warmup:
        return signals
    # Build funding lookup by timestamp
    funding_by_ts = {}
    for fr in (funding_rates or []):
        ts = int(fr.get("event_ts_ms") or fr.get("calc_time") or 0)
        funding_by_ts[ts] = float(fr.get("funding_rate") or fr.get("last_funding_rate") or 0.0)
    # Build premium basis lookup
    premium_by_ts = {}
    for pb in (premium_bars or []):
        ts = int(pb.get("close_time") or pb.get("open_time") or 0)
        premium_by_ts[ts] = float(pb.get("basis_bps") or (float(pb.get("close") or 0.0) * 10000.0))
    # Rolling percentile of funding and basis
    lb = lookback_days * 24
    funding_history = []
    basis_history = []
    for i in range(warmup, len(bars)):
        c = float(bars[i].get("close") or 0.0)
        prev_c = float(bars[i - 1].get("close") or 0.0) if i > 0 else c
        ts = int(bars[i].get("close_time") or bars[i].get("open_time") or 0)
        # Find nearest funding
        fr = 0.0
        for fts in sorted(funding_by_ts.keys(), reverse=True):
            if fts <= ts:
                fr = funding_by_ts[fts]
                break
        basis = premium_by_ts.get(ts, 0.0)
        # If no exact match, find nearest
        if ts not in premium_by_ts:
            for pts in sorted(premium_by_ts.keys(), reverse=True):
                if pts <= ts:
                    basis = premium_by_ts[pts]
                    break
        funding_history.append(fr)
        basis_history.append(basis)
        if len(funding_history) > lb:
            funding_history.pop(0)
            basis_history.pop(0)
        if len(funding_history) < lb // 2:
            continue
        # Percentile
        fr_pct = sum(1 for x in funding_history if x <= fr) / len(funding_history)
        basis_pct = sum(1 for x in basis_history if x <= basis) / len(basis_history)
        delta = float(bars[i].get("delta") or 0.0)
        # Extreme funding + basis + momentum exhaustion
        # Short fade: funding very positive (>95th pct) and basis very positive, price reverses down
        if fr_pct >= 0.95 and basis_pct >= 0.95 and c < prev_c and delta < 0:
            atrs = _atr(bars[:i + 1], 14)
            atr_now = atrs[-1] if atrs else c * 0.02
            if atr_now <= 0:
                atr_now = c * 0.02
            stop = c + 3.0 * atr_now
            target = c - 5.0 * atr_now
            signals.append({
                "strategy_id": "funding_basis_carry_fade",
                "ts_ms": ts,
                "side": "SHORT",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": 36 * 60,
                "confidence": 0.6,
                "reason_codes": ["EXTREME_FUNDING_POS", "EXTREME_BASIS_POS", "MOMENTUM_EXHAUSTION"],
            })
        # Long fade: funding very negative (<5th pct) and basis very negative, price reverses up
        elif fr_pct <= 0.05 and basis_pct <= 0.05 and c > prev_c and delta > 0:
            atrs = _atr(bars[:i + 1], 14)
            atr_now = atrs[-1] if atrs else c * 0.02
            if atr_now <= 0:
                atr_now = c * 0.02
            stop = c - 3.0 * atr_now
            target = c + 5.0 * atr_now
            signals.append({
                "strategy_id": "funding_basis_carry_fade",
                "ts_ms": ts,
                "side": "LONG",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": 36 * 60,
                "confidence": 0.6,
                "reason_codes": ["EXTREME_FUNDING_NEG", "EXTREME_BASIS_NEG", "MOMENTUM_EXHAUSTION"],
            })
    return signals


def generate_signals_oi_cvd_trend_v3(
    bars: Sequence[dict],
    *,
    lookback: int = 20,
    cvd_thrust_bars: int = 5,
    warmup: int = 50,
) -> list[dict]:
    """Upgraded trend: breakout + multi-bar CVD thrust + volatility expansion."""
    signals = []
    if len(bars) < warmup:
        return signals
    atrs = _atr(bars, 14)
    closes = [float(b.get("close") or 0.0) for b in bars]
    ema20 = _ema(closes, 20)
    for i in range(warmup, len(bars)):
        if i < lookback:
            continue
        c = float(bars[i].get("close") or 0.0)
        h_prev = _donchian_high(bars, lookback, i)
        l_prev = _donchian_low(bars, lookback, i)
        atr_now = atrs[i] if i < len(atrs) else 0.0
        if atr_now <= 0:
            continue
        # CVD thrust: sum of deltas over last N bars
        cvd_thrust = sum(float(bars[j].get("delta") or 0.0) for j in range(max(0, i - cvd_thrust_bars + 1), i + 1))
        # Volatility expansion: current ATR > 1.2x average ATR
        atr_avg = sum(atrs[max(0, i - 20):i + 1]) / min(21, i + 1) if i > 0 else atr_now
        vol_expansion = atr_now > 1.2 * atr_avg if atr_avg > 0 else False
        ema_slope = (ema20[i] - ema20[i - 5]) / max(1e-9, ema20[i - 5]) if i >= 5 else 0.0
        # Long
        if c > h_prev and ema_slope > 0 and cvd_thrust > 0 and vol_expansion:
            stop = c - 3.0 * atr_now
            target = c + 6.0 * atr_now
            signals.append({
                "strategy_id": "oi_cvd_trend_v3",
                "ts_ms": int(bars[i].get("close_time") or bars[i].get("open_time") or 0),
                "side": "LONG",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": 48 * 60,
                "confidence": 0.65,
                "reason_codes": ["DONCHIAN_BREAKOUT", "CVD_THRUST_POS", "VOL_EXPANSION"],
            })
        # Short
        elif c < l_prev and ema_slope < 0 and cvd_thrust < 0 and vol_expansion:
            stop = c + 3.0 * atr_now
            target = c - 6.0 * atr_now
            signals.append({
                "strategy_id": "oi_cvd_trend_v3",
                "ts_ms": int(bars[i].get("close_time") or bars[i].get("open_time") or 0),
                "side": "SHORT",
                "stop": round(stop, 8),
                "target": round(target, 8),
                "limit_price": None,
                "time_exit_minutes": 48 * 60,
                "confidence": 0.65,
                "reason_codes": ["DONCHIAN_BREAKDOWN", "CVD_THRUST_NEG", "VOL_EXPANSION"],
            })
    return signals


def generate_all_signals(
    bars_1h: Sequence[dict],
    bars_4h: Sequence[dict] | None = None,
    premium_1h: Sequence[dict] | None = None,
    funding_rates: Sequence[dict] | None = None,
    bars_by_symbol_1h: dict[str, Sequence[dict]] | None = None,
) -> dict[str, list[dict]]:
    """Generate signals for all 4 strategies. Returns {strategy_id: [signals]}."""
    result = {sid: [] for sid in STRATEGY_IDS}
    # Strategy 1: ts_donchian_atr_trend
    result["ts_donchian_atr_trend"] = generate_signals_ts_donchian_atr_trend(list(bars_1h))
    # Strategy 2: cs_relative_strength_rebal (needs multi-symbol data)
    if bars_by_symbol_1h and len(bars_by_symbol_1h) >= 4:
        cs_signals = generate_signals_cs_relative_strength_rebal(bars_by_symbol_1h)
        for sym, sigs in cs_signals.items():
            for s in sigs:
                s["symbol"] = sym
            result["cs_relative_strength_rebal"].extend(sigs)
    # Strategy 3: funding_basis_carry_fade
    result["funding_basis_carry_fade"] = generate_signals_funding_basis_carry_fade(
        list(bars_1h), list(premium_1h) if premium_1h else [], list(funding_rates) if funding_rates else [])
    # Strategy 4: oi_cvd_trend_v3
    result["oi_cvd_trend_v3"] = generate_signals_oi_cvd_trend_v3(list(bars_1h))
    return result