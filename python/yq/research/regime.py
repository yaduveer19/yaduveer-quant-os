"""Deterministic Market Regime Engine (Phase 4).

Classifies market state using explicit rules and measurable evidence:
  TREND_UP, TREND_DOWN, RANGE, HIGH_VOL, LOW_VOL, VOL_EXPANSION,
  VOL_CONTRACTION, LIQUIDITY_STRESS, EVENT_SHOCK, CONFLICTING.

Also includes a lightweight, deterministic 3-state Gaussian-likelihood Bayesian
regime filter (no external HMM dependency) for research comparison against the
rule-based baseline. Complex models are NOT promoted unless they beat the
baseline out of sample.
"""
from __future__ import annotations

import math
from typing import Any, Sequence

from .. import quant as q
from . import features as fe
from .contracts import ExecutionMode, make_provenance

REGIME_MODEL_VERSION = "regime_v1"

REGIMES = (
    "TREND_UP",
    "TREND_DOWN",
    "RANGE",
    "HIGH_VOL",
    "LOW_VOL",
    "VOL_EXPANSION",
    "VOL_CONTRACTION",
    "LIQUIDITY_STRESS",
    "EVENT_SHOCK",
    "CONFLICTING",
)


def classify_regime(
    candles: Sequence[dict],
    *,
    book_features: dict | None = None,
    trade_flow: dict | None = None,
    prev_regime: str | None = None,
    data_quality: str = "OK",
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    data_mode: str | ExecutionMode = ExecutionMode.HISTORICAL,
) -> dict[str, Any]:
    """Classify the current market regime strictly from past closed bars + optional L2/flow."""
    if not candles or len(candles) < 30:
        return {
            "ok": False, "regime": "CONFLICTING", "coarse_regime": "RANGE",
            "confidence": 0.0, "evidence": {"bars": len(candles or [])},
            "transition_reason": "INSUFFICIENT_HISTORY", "model_version": REGIME_MODEL_VERSION,
            "data_quality": "INSUFFICIENT",
            "provenance": make_provenance(venue=venue, symbol=symbol, source="regime_engine",
                                          data_quality="INSUFFICIENT", data_mode=data_mode,
                                          calc_version=REGIME_MODEL_VERSION),
        }
    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    last_ts = int(candles[-1].get("close_time") or candles[-1].get("open_time") or 0)
    rets = fe.log_returns(closes)
    vol_short = fe.rolling_volatility(rets, 10)
    vol_long = fe.rolling_volatility(rets, min(60, len(rets)))
    vol_ratio = (vol_short / vol_long) if (vol_short is not None and vol_long and vol_long > 0) else 1.0
    atr_v = q.atr(highs, lows, closes, 14)
    atr_pct = (atr_v / closes[-1] * 100.0) if (atr_v is not None and closes[-1] > 0) else None
    slope_20 = q.linreg_slope(closes[-20:])
    slope_norm = (slope_20 / atr_v) if (slope_20 is not None and atr_v and atr_v > 0) else 0.0
    ret_20 = (closes[-1] / closes[-21] - 1.0) if len(closes) > 21 else 0.0
    vr5 = fe.variance_ratio(closes[-80:], 5) if len(closes) >= 25 else None
    last_z = abs(rets[-1]) / vol_long if (vol_long and vol_long > 0 and rets) else 0.0
    spread_bps = (book_features or {}).get("spread_bps")
    gap_flag = bool((book_features or {}).get("max_gap_bps") and (book_features or {}).get("max_gap_bps") > 25.0)
    flow_imb = (trade_flow or {}).get("buy_sell_imbalance")

    flags: list[str] = []
    # Explicit priority & transition rules (documented in docs/MARKET_REGIME_SPEC.md)
    regime = "RANGE"
    coarse = "RANGE"
    reason = "DEFAULT_RANGE"
    conf = 0.5

    if data_quality not in ("OK", "HEALTHY"):
        regime = "CONFLICTING"
        coarse = "RANGE"
        reason = f"DATA_QUALITY_{data_quality}"
        conf = 0.0
        flags.append(reason)
    elif last_z >= 4.0:
        regime = "EVENT_SHOCK"
        coarse = "HIGH_VOL"
        reason = f"RETURN_SHOCK_Z_{last_z:.2f}"
        conf = min(0.95, 0.55 + (last_z - 4.0) * 0.1)
        flags.append("SHOCK_BAR")
    elif (spread_bps is not None and spread_bps >= 12.0) or gap_flag:
        regime = "LIQUIDITY_STRESS"
        coarse = "HIGH_VOL"
        reason = "WIDE_SPREAD_OR_BOOK_GAP"
        conf = 0.72
        flags.append("LIQUIDITY_STRESS")
    elif vol_ratio >= 1.60 and (atr_pct or 0.0) >= 0.8:
        regime = "HIGH_VOL"
        coarse = "HIGH_VOL"
        reason = f"VOL_RATIO_{vol_ratio:.2f}"
        conf = min(0.90, 0.55 + (vol_ratio - 1.60) * 0.35)
    elif vol_ratio >= 1.35:
        regime = "VOL_EXPANSION"
        coarse = "HIGH_VOL"
        reason = f"VOL_EXPANDING_{vol_ratio:.2f}"
        conf = min(0.82, 0.50 + (vol_ratio - 1.35) * 0.45)
    elif vol_ratio <= 0.65:
        regime = "VOL_CONTRACTION"
        coarse = "RANGE"
        reason = f"VOL_CONTRACTING_{vol_ratio:.2f}"
        conf = min(0.82, 0.50 + (0.65 - vol_ratio) * 0.50)
    elif abs(slope_norm) >= 0.18 and abs(ret_20) >= 0.008:
        if slope_norm > 0 and ret_20 > 0:
            regime, coarse, reason = "TREND_UP", "TREND", "POSITIVE_SLOPE_AND_RETURN"
            conf = min(0.90, 0.50 + abs(slope_norm) * 0.6)
        elif slope_norm < 0 and ret_20 < 0:
            regime, coarse, reason = "TREND_DOWN", "TREND", "NEGATIVE_SLOPE_AND_RETURN"
            conf = min(0.90, 0.50 + abs(slope_norm) * 0.6)
        else:
            regime, coarse, reason = "CONFLICTING", "RANGE", "SLOPE_RETURN_DISAGREE"
            conf = 0.35
    elif atr_pct is not None and atr_pct <= 0.25 and (vr5 is None or 0.7 <= vr5 <= 1.3):
        regime = "LOW_VOL"
        coarse = "RANGE"
        reason = f"LOW_ATR_PCT_{atr_pct:.3f}"
        conf = 0.68
    else:
        regime = "RANGE"
        coarse = "RANGE"
        reason = "NO_TREND_OR_VOL_EXTREME"
        conf = 0.60 if (vr5 is not None and vr5 < 0.95) else 0.50

    if prev_regime and prev_regime != regime:
        transition = f"{prev_regime}->{regime}:{reason}"
    else:
        transition = f"STAY_{regime}:{reason}"

    return {
        "ok": True,
        "regime": regime,
        "coarse_regime": coarse,
        "confidence": round(max(0.0, min(1.0, conf)), 4),
        "evidence": {
            "vol_short": vol_short,
            "vol_long": vol_long,
            "vol_ratio": round(vol_ratio, 4),
            "atr_pct": round(atr_pct, 4) if atr_pct is not None else None,
            "slope_norm": round(slope_norm, 4),
            "ret_20": round(ret_20, 6),
            "variance_ratio_5": round(vr5, 4) if vr5 is not None else None,
            "last_return_z": round(last_z, 3),
            "spread_bps": spread_bps,
            "flow_imbalance": flow_imb,
            "flags": flags,
        },
        "feature_ts_ms": last_ts,
        "model_version": REGIME_MODEL_VERSION,
        "data_quality": data_quality,
        "transition_reason": transition,
        "provenance": make_provenance(
            venue=venue, symbol=symbol, source="regime_engine",
            event_ts_ms=last_ts, receive_ts_ms=last_ts, feature_ts_ms=last_ts,
            data_quality=data_quality, data_mode=data_mode, calc_version=REGIME_MODEL_VERSION,
        ),
    }


def bayesian_regime_filter(returns: Sequence[float]) -> dict[str, Any]:
    """Lightweight 3-state (DOWN / RANGE / UP) Bayesian Markov filter candidate.

    Pure numpy/math research candidate (no hmmlearn needed). Explicit sticky
    transition matrix and fixed uncalibrated emission parameters — for research
    comparison against the rule-based baseline only.
    """
    rs = [float(r) for r in returns if r is not None and math.isfinite(float(r))]
    if len(rs) < 20:
        return {"ok": False, "reason": "INSUFFICIENT_RETURNS"}
    sigma = max(fe.rolling_volatility(rs, len(rs)) or 0.001, 1e-6)
    means = (-0.6 * sigma, 0.0, 0.6 * sigma)
    stds = (1.1 * sigma, 0.7 * sigma, 1.1 * sigma)
    names = ("TREND_DOWN", "RANGE", "TREND_UP")
    # Sticky transition matrix (3x3)
    trans = (
        (0.88, 0.10, 0.02),
        (0.06, 0.88, 0.06),
        (0.02, 0.10, 0.88),
    )
    post = [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0]
    history: list[str] = []
    for r in rs:
        pred = [sum(post[i] * trans[i][j] for i in range(3)) for j in range(3)]
        lik = [math.exp(-0.5 * ((r - means[j]) / stds[j]) ** 2) / stds[j] for j in range(3)]
        un = [pred[j] * lik[j] for j in range(3)]
        z = sum(un) or 1e-18
        post = [u / z for u in un]
        history.append(names[max(range(3), key=lambda k: post[k])])
    best = max(range(3), key=lambda k: post[k])
    return {
        "ok": True,
        "model": "bayesian_markov_3state_candidate",
        "regime": names[best],
        "probabilities": {names[i]: round(post[i], 4) for i in range(3)},
        "confidence": round(post[best], 4),
        "samples": len(rs),
        "note": "Research candidate only; do not replace rule baseline without out-of-sample lift.",
    }
