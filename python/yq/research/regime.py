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

# ============================================================================
# Phase 14.2 — Extended Order-Flow Regime Engine (additive, keeps classify_regime)
# ============================================================================

EXTENDED_REGIME_MODEL_VERSION = "regime_v2_orderflow"

EXTENDED_REGIMES = (
    "TRENDING_BULLISH",
    "TRENDING_BEARISH",
    "SIDEWAYS_RANGE",
    "HIGH_VOLATILITY",
    "LOW_VOLATILITY",
    "VOLATILITY_EXPANSION",
    "VOLATILITY_CONTRACTION",
    "LIQUIDITY_DRIVEN",
    "HIGH_ORDERFLOW_IMBALANCE",
    "DERIVATIVES_DRIVEN",
    "UNCERTAIN",
    "UNKNOWN",
)

EXTENDED_REGIME_THRESHOLDS: dict[str, float] = {
    "trend_ret_20_min": 0.002,
    "trend_ret_60_min": 0.004,
    "trend_score_min": 0.40,
    "vol_ratio_expansion": 1.35,
    "vol_ratio_contraction": 0.70,
    "atr_pct_high": 1.50,
    "atr_pct_low": 0.30,
    "realized_vol_high_pct": 120.0,
    "spread_bps_high": 8.0,
    "book_instability_high": 0.50,
    "liquidity_change_high": 0.50,
    "sweep_score_high": 0.50,
    "flow_score_high": 0.25,
    "volume_imbalance_high": 0.35,
    "oi_change_pct_high": 0.50,
    "funding_8h_pct_high": 0.03,
    "basis_bps_high": 10.0,
    "liq_imbalance_high": 0.80,
    "capacity": 0.90,
}


def _rf(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return None
    return fv if math.isfinite(fv) else None


def classify_orderflow_regime(
    features: dict[str, Any] | None,
    *,
    group_meta: dict[str, Any] | None = None,
    prev_regime: str | None = None,
    data_quality: str | None = None,
    quality_score: float | None = None,
    symbol: str = "BTCUSDT",
    venue: str = "ORDERFLOW_MCP",
    data_mode: str | ExecutionMode = ExecutionMode.PAPER,
    as_of_ts_ms: int | None = None,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Quantitative order-flow regime classification from fused features.

    Uses independent dimensions: price/trend, volatility, volume/flow, CVD,
    order-book liquidity, VWAP deviation, open interest, funding and
    liquidations. Returns UNKNOWN when evidence is insufficient and UNCERTAIN
    when strong dimensions conflict. Confidence is an uncalibrated rule score,
    never a probability of future returns.
    """
    t = {**EXTENDED_REGIME_THRESHOLDS, **(thresholds or {})}
    f = features if isinstance(features, dict) else {}
    ts = int(as_of_ts_ms) if as_of_ts_ms is not None else None
    dq = (str(data_quality).upper() if data_quality is not None else
          ("OK" if quality_score is None or quality_score >= 0.6 else "DEGRADED"))

    def _out(label: str, confidence: float, codes: list[str], supporting: dict[str, Any],
             conflicting: list[str], dims: dict[str, Any], quality: str) -> dict[str, Any]:
        conf = round(max(0.0, min(float(t["capacity"]), confidence)), 4)
        trans = (f"{prev_regime}->{label}" if prev_regime and prev_regime != label
                 else (f"STAY_{label}" if prev_regime else f"INIT_{label}"))
        return {
            "ok": label not in ("UNKNOWN",),
            "regime": label,
            "extended_regime": label,
            "regime_version": EXTENDED_REGIME_MODEL_VERSION,
            "confidence": conf,
            "probability_note": "Rule confidence only; not a calibrated win probability.",
            "explanation_codes": codes,
            "supporting_features": supporting,
            "conflicting_features": conflicting,
            "dimensions": dims,
            "data_quality": quality,
            "quality_score": quality_score,
            "feature_ts_ms": ts,
            "as_of_ts_ms": ts,
            "transition_reason": trans,
            "model_version": EXTENDED_REGIME_MODEL_VERSION,
            "provenance": make_provenance(
                venue=venue, symbol=symbol, source="orderflow_regime_engine",
                event_ts_ms=ts, receive_ts_ms=ts, feature_ts_ms=ts,
                data_quality=quality, data_mode=data_mode,
                calc_version=EXTENDED_REGIME_MODEL_VERSION,
            ),
        }

    if not f:
        return _out("UNKNOWN", 0.0, ["NO_FEATURES"], {}, [], {}, "INSUFFICIENT")

    # ---- Dimension 1: trend / price momentum
    trend_votes: list[tuple[str, float, float]] = []
    for key in ("price_context_ret_20", "price_context_ret_60"):
        v = _rf(f.get(key))
        if v is not None:
            min_v = t["trend_ret_20_min"] if key.endswith("20") else t["trend_ret_60_min"]
            if abs(v) >= min_v:
                trend_votes.append((key, 1.0 if v > 0 else -1.0, v))
    vwap_dev = _rf(f.get("price_context_vwap_dev_bps"))
    if vwap_dev is None:
        vwap_dev = _rf(f.get("snapshot_vwap_dev_bps"))
    if vwap_dev is None:
        vwap_dev = _rf(f.get("session_vwap_dev_bps"))
    if vwap_dev is not None and abs(vwap_dev) >= 2.0:
        trend_votes.append(("vwap_dev_bps", 1.0 if vwap_dev > 0 else -1.0, vwap_dev))
    mtf = f.get("mtf_alignment") or f.get("horizon_alignment")
    if mtf == "ALIGNED_BULL" or mtf == "BULL":
        trend_votes.append(("mtf_alignment", 1.0, 1.0))
    elif mtf == "ALIGNED_BEAR" or mtf == "BEAR":
        trend_votes.append(("mtf_alignment", -1.0, -1.0))
    trend_score = (sum(v for _, v, _ in trend_votes) / len(trend_votes)) if trend_votes else None

    # ---- Dimension 2: volatility
    realized_vol_ratio = _rf(f.get("realized_vol_ratio"))
    atr_pct = _rf(f.get("price_context_atr_pct"))
    rv_ann = _rf(f.get("snapshot_realized_vol_5m_ann_pct"))
    rv_bars = _rf(f.get("realized_vol_bars"))
    vol_evidence = {
        "vol_ratio": realized_vol_ratio, "atr_pct": atr_pct,
        "realized_vol_5m_ann_pct": rv_ann, "realized_vol_bars": rv_bars,
        "range_bps": _rf(f.get("range_bps")),
    }
    vol_expansion = realized_vol_ratio is not None and realized_vol_ratio >= t["vol_ratio_expansion"]
    vol_contraction = realized_vol_ratio is not None and realized_vol_ratio <= t["vol_ratio_contraction"]
    high_vol = ((atr_pct is not None and atr_pct >= t["atr_pct_high"])
                or (rv_ann is not None and rv_ann >= t["realized_vol_high_pct"])
                or (rv_bars is not None and rv_bars >= 1.5))
    low_vol = ((atr_pct is not None and atr_pct <= t["atr_pct_low"])
               and not high_vol and not vol_expansion)

    # ---- Dimension 3: order-flow / CVD / trade flow
    flow_inputs: dict[str, float] = {}
    for key in ("volume_imbalance", "orderflow_momentum", "cvd_slope_norm",
                "trade_imbalance", "big_trade_imbalance"):
        v = _rf(f.get(key))
        if v is not None:
            flow_inputs[key] = max(-1.0, min(1.0, v))
    dd = _rf(f.get("delta_divergence"))
    if dd is not None:
        flow_inputs["delta_divergence"] = float(dd)
    if f.get("footprint_price_level_imbalance") is not None:
        flow_inputs["footprint_imbalance"] = max(-1.0, min(1.0, float(f["footprint_price_level_imbalance"])))
    flow_score = (sum(flow_inputs.values()) / len(flow_inputs)) if flow_inputs else None
    high_flow = ((flow_score is not None and abs(flow_score) >= t["flow_score_high"])
                 or (_rf(f.get("volume_imbalance")) is not None
                     and abs(float(f["volume_imbalance"])) >= t["volume_imbalance_high"]))

    # ---- Dimension 4: liquidity / order book
    spread = _rf(f.get("spread_bps")) or _rf(f.get("snapshot_spread_bps"))
    book_inst = _rf(f.get("book_instability"))
    liq_change = _rf(f.get("liquidity_change_rate"))
    sweep = _rf(f.get("liquidity_sweep_evidence"))
    book_crossed = bool(f.get("book_crossed"))
    obi = _rf(f.get("book_pressure"))
    if obi is None:
        obi = _rf(f.get("obi_top")) or _rf(f.get("snapshot_obi"))
    liq_flags = []
    if spread is not None and spread >= t["spread_bps_high"]:
        liq_flags.append("SPREAD_WIDE")
    if book_inst is not None and book_inst >= t["book_instability_high"]:
        liq_flags.append("BOOK_UNSTABLE")
    if liq_change is not None and abs(liq_change) >= t["liquidity_change_high"]:
        liq_flags.append("LIQUIDITY_CHANGE_LARGE")
    if sweep is not None and abs(sweep) >= t["sweep_score_high"]:
        liq_flags.append("SWEEP_EVIDENCE")
    if book_crossed:
        liq_flags.append("BOOK_CROSSED")
    liquidity_driven = bool(any(k != "BOOK_CROSSED" for k in liq_flags))
    liq_evidence = {"spread_bps": spread, "book_instability": book_inst,
                    "liquidity_change_rate": liq_change, "sweep_evidence": sweep,
                    "obi": obi, "book_crossed": book_crossed, "flags": liq_flags}

    # ---- Dimension 5: derivatives / funding / liquidations
    oi_change = _rf(f.get("oi_change_pct"))
    if oi_change is None:
        oi_change = _rf(f.get("snapshot_oi_change_5m_pct")) or _rf(f.get("scan_oi_change_5m_pct"))
    funding = _rf(f.get("funding_8h_pct"))
    if funding is None:
        funding = _rf(f.get("snapshot_funding_8h_pct")) or _rf(f.get("scan_funding_8h_pct"))
    basis = _rf(f.get("basis_bps"))
    if basis is None:
        basis = _rf(f.get("snapshot_basis_bps"))
    liq_vol = _rf(f.get("liquidation_volume_usd"))
    liq_imb = _rf(f.get("long_short_liquidation_imbalance"))
    cascade = f.get("liquidation_cascade_now") is True
    spot_perp = _rf(f.get("spot_perp_divergence"))
    pos_regime = f.get("derivatives_positioning_regime")
    deriv_flags = []
    if oi_change is not None and abs(oi_change) >= t["oi_change_pct_high"]:
        deriv_flags.append("OI_CHANGE_LARGE")
    if funding is not None and abs(funding) >= t["funding_8h_pct_high"]:
        deriv_flags.append("FUNDING_EXTREME")
    if basis is not None and abs(basis) >= t["basis_bps_high"]:
        deriv_flags.append("BASIS_DISLOCATION")
    if cascade:
        deriv_flags.append("LIQUIDATION_CASCADE")
    if liq_imb is not None and liq_vol and liq_vol > 0 and abs(liq_imb) >= t["liq_imbalance_high"]:
        deriv_flags.append("LIQUIDATION_IMBALANCE_HIGH")
    derivatives_driven = bool(deriv_flags)
    deriv_evidence = {"oi_change_pct": oi_change, "funding_8h_pct": funding, "basis_bps": basis,
                      "liquidation_volume_usd": liq_vol, "liquidation_imbalance": liq_imb,
                      "cascade": cascade, "spot_perp_divergence": spot_perp,
                      "positioning_regime": pos_regime, "flags": deriv_flags}

    dims = {
        "trend": {"score": round(trend_score, 4) if trend_score is not None else None,
                  "votes": [(k, v) for k, _, v in trend_votes]},
        "volatility": vol_evidence,
        "flow": {"score": round(flow_score, 4) if flow_score is not None else None,
                 "inputs": flow_inputs},
        "liquidity": liq_evidence,
        "derivatives": deriv_evidence,
    }
    n_present = 0
    if trend_votes:
        n_present += 1
    if any(v is not None for v in vol_evidence.values()):
        n_present += 1
    if flow_inputs:
        n_present += 1
    if any(v is not None for k, v in liq_evidence.items() if k != "flags"):
        n_present += 1
    if any(v is not None for k, v in deriv_evidence.items() if k != "flags"):
        n_present += 1
    if n_present < 2:
        return _out("UNKNOWN", 0.0, ["INSUFFICIENT_EVIDENCE"], {}, [], dims, "INSUFFICIENT")
    if quality_score is not None and quality_score < 0.30:
        return _out("UNKNOWN", 0.0, ["QUALITY_TOO_LOW"], {}, [], dims, "INSUFFICIENT")

    supporting: dict[str, Any] = {}
    conflicting: list[str] = []
    codes: list[str] = []

    # Conflicting strong dimensions -> UNCERTAIN (no forced label).
    if trend_score is not None and flow_score is not None:
        if trend_score >= 0.5 and flow_score <= -0.30:
            conflicting = ["PRICE_TREND_BULLISH", "ORDER_FLOW_BEARISH"]
            supporting = {"trend_score": round(trend_score, 3), "flow_score": round(flow_score, 3)}
            return _out("UNCERTAIN", 0.35, ["TREND_FLOW_CONFLICT"], supporting, conflicting,
                        dims, dq if dq != "INSUFFICIENT" else "DEGRADED")
        if trend_score <= -0.5 and flow_score >= 0.30:
            conflicting = ["PRICE_TREND_BEARISH", "ORDER_FLOW_BULLISH"]
            supporting = {"trend_score": round(trend_score, 3), "flow_score": round(flow_score, 3)}
            return _out("UNCERTAIN", 0.35, ["TREND_FLOW_CONFLICT"], supporting, conflicting,
                        dims, dq if dq != "INSUFFICIENT" else "DEGRADED")

    # Priority rules (explicit, measurable thresholds).
    if liquidity_driven:
        supporting = {"liquidity": liq_evidence}
        return _out("LIQUIDITY_DRIVEN", 0.62 + 0.06 * min(len(liq_flags), 3),
                    ["LIQUIDITY_STRESS"] + liq_flags, supporting, conflicting, dims, dq)
    if derivatives_driven:
        supporting = {"derivatives": deriv_evidence}
        conf = 0.58 + 0.07 * min(len(deriv_flags), 3)
        if pos_regime and pos_regime != "NEUTRAL":
            supporting["positioning_regime"] = pos_regime
        return _out("DERIVATIVES_DRIVEN", conf, ["DERIVATIVES_ACTIVE"] + deriv_flags,
                    supporting, conflicting, dims, dq)
    if high_vol:
        return _out("HIGH_VOLATILITY", 0.66, ["VOL_LEVEL_HIGH"], {"volatility": vol_evidence},
                    conflicting, dims, dq)
    if vol_expansion:
        return _out("VOLATILITY_EXPANSION", 0.62, ["VOL_RATIO_EXPANDING"],
                    {"volatility": vol_evidence}, conflicting, dims, dq)
    if vol_contraction:
        return _out("VOLATILITY_CONTRACTION", 0.60, ["VOL_RATIO_CONTRACTING"],
                    {"volatility": vol_evidence}, conflicting, dims, dq)
    if high_flow:
        direction = "BULLISH" if (flow_score or 0) >= 0 else "BEARISH"
        supporting = {"flow": {"score": round(flow_score, 4) if flow_score is not None else None,
                               "inputs": flow_inputs},
                      "volume_imbalance": _rf(f.get("volume_imbalance"))}
        if obi is not None and (obi > 0) != ((flow_score or 0) > 0):
            conflicting.append("ORDER_BOOK_IMBALANCE_OPPOSES_FLOW")
        return _out("HIGH_ORDERFLOW_IMBALANCE", 0.56 + 0.1 * min(1.0, abs(flow_score or 0.0)),
                    [f"FLOW_IMBALANCE_{direction}"], supporting, conflicting, dims, dq)
    if trend_score is not None and abs(trend_score) >= t["trend_score_min"] and trend_votes:
        label = "TRENDING_BULLISH" if trend_score > 0 else "TRENDING_BEARISH"
        supporting = {"trend": {"score": round(trend_score, 4),
                                "votes": {k: round(v, 6) for k, _, v in trend_votes}}}
        if flow_score is not None and ((trend_score > 0 and flow_score < -0.1)
                                       or (trend_score < 0 and flow_score > 0.1)):
            conflicting.append("ORDER_FLOW_CONTRADICTS_TREND")
        conf = 0.52 + 0.22 * abs(trend_score)
        if flow_score is not None and ((trend_score > 0 and flow_score > 0)
                                       or (trend_score < 0 and flow_score < 0)):
            conf += 0.06
            supporting["flow_alignment"] = round(flow_score, 4)
        return _out(label, conf, ["TREND_VOTES_ALIGNED", f"TREND_{label.split('_')[-1]}"],
                    supporting, conflicting, dims, dq)
    if low_vol:
        return _out("LOW_VOLATILITY", 0.56, ["VOL_LEVEL_LOW"], {"volatility": vol_evidence},
                    conflicting, dims, dq)
    return _out("SIDEWAYS_RANGE", 0.42, ["NO_EXTREME_DIMENSION"],
                {"trend": dims["trend"], "flow": dims["flow"], "volatility": dims["volatility"]},
                conflicting, dims, dq)
