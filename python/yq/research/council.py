"""Upgraded Evidence-Based Strategy Council (Phase 4).

Replaces naive majority voting with:
  - Evidence quality & data freshness gating
  - Regime suitability weights
  - Historical out-of-sample performance & probability calibration weights
  - Pairwise correlation / redundancy penalty
  - Expected net return vs adverse excursion screening
  - Explicit disagreement & abstention handling

Returns one of: LONG_CANDIDATE | SHORT_CANDIDATE | NO_TRADE | INSUFFICIENT_DATA.
Never places an order; only the deterministic Risk Engine can authorize paper trades.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .contracts import ExecutionMode, make_provenance
from .strategies import STRATEGY_SPECS, StrategySignal

COUNCIL_VERSION = "council_v4.0"

REGIME_SUITABILITY: dict[str, dict[str, float]] = {
    "TREND_UP": {"stat_momentum": 1.0, "vol_breakout": 0.9, "regime_conditional": 0.9,
                 "orderflow_imbalance": 0.7, "liquidity_pressure": 0.6, "cross_sectional_rs": 0.8,
                 "delta_cvd_divergence": 0.4, "mean_reversion": 0.15, "vwap_reversion": 0.2, "volume_profile": 0.4},
    "TREND_DOWN": {"stat_momentum": 1.0, "vol_breakout": 0.9, "regime_conditional": 0.9,
                   "orderflow_imbalance": 0.7, "liquidity_pressure": 0.6, "cross_sectional_rs": 0.8,
                   "delta_cvd_divergence": 0.4, "mean_reversion": 0.15, "vwap_reversion": 0.2, "volume_profile": 0.4},
    "RANGE": {"mean_reversion": 1.0, "vwap_reversion": 0.95, "volume_profile": 0.9,
              "liquidity_pressure": 0.75, "orderflow_imbalance": 0.65, "delta_cvd_divergence": 0.75,
              "regime_conditional": 0.8, "stat_momentum": 0.25, "vol_breakout": 0.25, "cross_sectional_rs": 0.5},
    "LOW_VOL": {"mean_reversion": 0.95, "vwap_reversion": 0.9, "volume_profile": 0.9,
                "vol_breakout": 0.6, "liquidity_pressure": 0.7, "orderflow_imbalance": 0.6,
                "delta_cvd_divergence": 0.7, "regime_conditional": 0.8, "stat_momentum": 0.2, "cross_sectional_rs": 0.4},
    "VOL_EXPANSION": {"vol_breakout": 1.0, "stat_momentum": 0.85, "orderflow_imbalance": 0.7,
                      "liquidity_pressure": 0.55, "regime_conditional": 0.6, "delta_cvd_divergence": 0.5,
                      "mean_reversion": 0.2, "vwap_reversion": 0.2, "volume_profile": 0.35, "cross_sectional_rs": 0.6},
    "VOL_CONTRACTION": {"vol_breakout": 0.85, "mean_reversion": 0.75, "volume_profile": 0.8,
                        "vwap_reversion": 0.7, "orderflow_imbalance": 0.5, "liquidity_pressure": 0.55,
                        "delta_cvd_divergence": 0.5, "regime_conditional": 0.6, "stat_momentum": 0.3, "cross_sectional_rs": 0.4},
    "HIGH_VOL": {"vol_breakout": 0.6, "orderflow_imbalance": 0.5, "liquidity_pressure": 0.4,
                 "delta_cvd_divergence": 0.5, "stat_momentum": 0.4, "mean_reversion": 0.2,
                 "vwap_reversion": 0.2, "volume_profile": 0.3, "regime_conditional": 0.3, "cross_sectional_rs": 0.4},
}


# Phase 14.2 — additive regime suitability for the extended order-flow regimes and
# order-flow strategy IDs. Existing regime keys above are unchanged.
_OF_IDS = (
    "of_momentum_continuation", "of_cvd_price_divergence", "of_absorption_reversal",
    "of_liquidity_sweep_reclaim", "of_vwap_mean_reversion", "of_volume_profile_auction",
    "of_obi_continuation", "of_oi_price_interaction", "of_funding_basis_dislocation",
    "of_mtf_trend_continuation", "of_volatility_breakout", "of_cross_venue_divergence",
)

def _of_weights(**overrides: float) -> dict[str, float]:
    base = {sid: 0.30 for sid in _OF_IDS}
    base.update(overrides)
    return base


REGIME_SUITABILITY.update({
    "TRENDING_BULLISH": _of_weights(
        of_momentum_continuation=1.0, of_mtf_trend_continuation=0.95, of_obi_continuation=0.75,
        of_oi_price_interaction=0.80, of_volatility_breakout=0.85, of_cross_venue_divergence=0.60,
        of_cvd_price_divergence=0.35, of_absorption_reversal=0.25, of_liquidity_sweep_reclaim=0.30,
        of_vwap_mean_reversion=0.15, of_volume_profile_auction=0.35, of_funding_basis_dislocation=0.40),
    "TRENDING_BEARISH": _of_weights(
        of_momentum_continuation=1.0, of_mtf_trend_continuation=0.95, of_obi_continuation=0.75,
        of_oi_price_interaction=0.80, of_volatility_breakout=0.85, of_cross_venue_divergence=0.60,
        of_cvd_price_divergence=0.35, of_absorption_reversal=0.25, of_liquidity_sweep_reclaim=0.30,
        of_vwap_mean_reversion=0.15, of_volume_profile_auction=0.35, of_funding_basis_dislocation=0.40),
    "SIDEWAYS_RANGE": _of_weights(
        of_vwap_mean_reversion=0.95, of_volume_profile_auction=0.90, of_cvd_price_divergence=0.80,
        of_absorption_reversal=0.80, of_liquidity_sweep_reclaim=0.75, of_obi_continuation=0.60,
        of_cross_venue_divergence=0.50, of_funding_basis_dislocation=0.40, of_oi_price_interaction=0.40,
        of_momentum_continuation=0.25, of_mtf_trend_continuation=0.25, of_volatility_breakout=0.25),
    "HIGH_VOLATILITY": _of_weights(
        of_volatility_breakout=0.60, of_liquidity_sweep_reclaim=0.50, of_obi_continuation=0.50,
        of_cross_venue_divergence=0.50, of_momentum_continuation=0.45, of_mtf_trend_continuation=0.40,
        of_absorption_reversal=0.40, of_funding_basis_dislocation=0.40, of_cvd_price_divergence=0.35,
        of_oi_price_interaction=0.35, of_volume_profile_auction=0.30, of_vwap_mean_reversion=0.25),
    "LOW_VOLATILITY": _of_weights(
        of_vwap_mean_reversion=0.90, of_volume_profile_auction=0.90, of_cvd_price_divergence=0.70,
        of_absorption_reversal=0.70, of_liquidity_sweep_reclaim=0.60, of_volatility_breakout=0.55,
        of_obi_continuation=0.55, of_cross_venue_divergence=0.40, of_funding_basis_dislocation=0.40,
        of_oi_price_interaction=0.40, of_momentum_continuation=0.20, of_mtf_trend_continuation=0.20),
    "VOLATILITY_EXPANSION": _of_weights(
        of_volatility_breakout=1.0, of_momentum_continuation=0.85, of_mtf_trend_continuation=0.75,
        of_obi_continuation=0.65, of_oi_price_interaction=0.60, of_cross_venue_divergence=0.55,
        of_liquidity_sweep_reclaim=0.50, of_cvd_price_divergence=0.40, of_funding_basis_dislocation=0.40,
        of_absorption_reversal=0.35, of_volume_profile_auction=0.30, of_vwap_mean_reversion=0.20),
    "VOLATILITY_CONTRACTION": _of_weights(
        of_volume_profile_auction=0.80, of_volatility_breakout=0.80, of_vwap_mean_reversion=0.75,
        of_absorption_reversal=0.70, of_cvd_price_divergence=0.60, of_liquidity_sweep_reclaim=0.50,
        of_obi_continuation=0.50, of_cross_venue_divergence=0.40, of_funding_basis_dislocation=0.40,
        of_oi_price_interaction=0.40, of_momentum_continuation=0.25, of_mtf_trend_continuation=0.25),
    "LIQUIDITY_DRIVEN": _of_weights(
        of_liquidity_sweep_reclaim=0.85, of_absorption_reversal=0.50, of_volume_profile_auction=0.50,
        of_obi_continuation=0.50, of_vwap_mean_reversion=0.40, of_funding_basis_dislocation=0.40,
        of_cross_venue_divergence=0.40, of_momentum_continuation=0.30, of_volatility_breakout=0.30,
        of_cvd_price_divergence=0.30, of_oi_price_interaction=0.30, of_mtf_trend_continuation=0.25),
    "HIGH_ORDERFLOW_IMBALANCE": _of_weights(
        of_momentum_continuation=0.85, of_obi_continuation=0.85, of_cvd_price_divergence=0.65,
        of_oi_price_interaction=0.60, of_liquidity_sweep_reclaim=0.55, of_absorption_reversal=0.55,
        of_volume_profile_auction=0.50, of_cross_venue_divergence=0.50, of_volatility_breakout=0.45,
        of_mtf_trend_continuation=0.40, of_funding_basis_dislocation=0.40, of_vwap_mean_reversion=0.30),
    "DERIVATIVES_DRIVEN": _of_weights(
        of_oi_price_interaction=0.95, of_funding_basis_dislocation=0.95, of_momentum_continuation=0.55,
        of_mtf_trend_continuation=0.45, of_volatility_breakout=0.45, of_obi_continuation=0.40,
        of_cross_venue_divergence=0.40, of_cvd_price_divergence=0.35, of_vwap_mean_reversion=0.30,
        of_volume_profile_auction=0.30, of_absorption_reversal=0.30, of_liquidity_sweep_reclaim=0.25),
})


def _redundancy_factor(strategy_id: str, active_ids: Sequence[str],
                       corr_matrix: Mapping[tuple[str, str], float] | None) -> float:
    """Discount weight when strategy signals correlate strongly with already-included peers."""
    if not corr_matrix:
        return 1.0
    max_corr = 0.0
    for other in active_ids:
        if other == strategy_id:
            continue
        c = corr_matrix.get((strategy_id, other), corr_matrix.get((other, strategy_id), 0.0))
        try:
            cf = abs(float(c))
        except (TypeError, ValueError):
            cf = 0.0
        if math.isfinite(cf):
            max_corr = max(max_corr, min(1.0, cf))
    # 0.0 corr -> 1.00 weight; 0.90 corr -> 0.55 weight (never zero so evidence stays visible)
    return max(0.35, 1.0 - 0.5 * max_corr)


def evaluate_strategy_council(
    signals: Sequence[StrategySignal | dict],
    *,
    regime: str = "RANGE",
    data_quality: str = "OK",
    data_age_ms: int | None = None,
    max_age_ms: int = 15_000,
    oos_metrics: Mapping[str, Mapping[str, Any]] | None = None,
    calibration_scores: Mapping[str, float] | None = None,
    signal_correlations: Mapping[tuple[str, str], float] | None = None,
    mtf_disagreements: Sequence[str] | None = None,
    min_score: float = 0.22,
    min_confidence: float = 0.50,
    min_expected_net_bps: float = 2.0,
    max_oppose_ratio: float = 0.55,
    symbol: str = "BTCUSDT",
    venue: str = "BINANCE",
    data_mode: str | ExecutionMode = ExecutionMode.HISTORICAL,
    as_of_ts_ms: int | None = None,
) -> dict[str, Any]:
    """Aggregate research strategy signals into an explainable council record."""
    prov = make_provenance(
        venue=venue, symbol=symbol, source="strategy_council_v4",
        event_ts_ms=as_of_ts_ms, receive_ts_ms=as_of_ts_ms, feature_ts_ms=as_of_ts_ms,
        data_quality=data_quality, data_mode=data_mode, calc_version=COUNCIL_VERSION,
    )
    def _rec(verdict: str, reasons: list[str], extra: dict | None = None) -> dict[str, Any]:
        out = {
            "verdict": verdict,
            "council_version": COUNCIL_VERSION,
            "symbol": symbol.upper(),
            "regime": regime,
            "score": 0.0,
            "confidence": 0.0,
            "expected_net_bps": None,
            "expected_adverse_excursion_bps": None,
            "reasons": reasons,
            "disagreements": list(mtf_disagreements or []),
            "active_strategies": 0,
            "abstained_strategies": 0,
            "insufficient_strategies": 0,
            "weights": {},
            "votes": [],
            "entry": None,
            "stop": None,
            "target": None,
            "data_freshness_ms": data_age_ms,
            "risk_approval_required": True,
            "provenance": prov,
        }
        if extra:
            out.update(extra)
        return out

    # Hard data quality & freshness gates
    if str(data_quality).upper() not in ("OK", "HEALTHY"):
        return _rec("INSUFFICIENT_DATA", [f"DATA_QUALITY_{str(data_quality).upper()}"])
    if data_age_ms is not None and data_age_ms > max_age_ms:
        return _rec("INSUFFICIENT_DATA", ["DATA_STALE", f"AGE_MS_{int(data_age_ms)}"])
    if regime in ("EVENT_SHOCK", "LIQUIDITY_STRESS", "CONFLICTING"):
        return _rec("NO_TRADE", [f"REGIME_VETO_{regime}"])

    norm: list[dict[str, Any]] = [s.to_dict() if isinstance(s, StrategySignal) else dict(s) for s in (signals or [])]
    if not norm:
        return _rec("INSUFFICIENT_DATA", ["NO_STRATEGY_SIGNALS"])

    active = [s for s in norm if s.get("signal") in ("LONG", "SHORT")]
    abstained = [s for s in norm if s.get("signal") == "ABSTAIN"]
    insuff = [s for s in norm if s.get("signal") == "INSUFFICIENT_DATA"]
    if not active:
        return _rec("INSUFFICIENT_DATA" if len(insuff) == len(norm) else "NO_TRADE",
                    ["ALL_STRATEGIES_ABSTAINED_OR_INSUFFICIENT"],
                    {"abstained_strategies": len(abstained), "insufficient_strategies": len(insuff), "votes": norm})

    suit_map = REGIME_SUITABILITY.get(regime, REGIME_SUITABILITY["RANGE"])
    active_ids = [str(s.get("strategy_id")) for s in active]
    raw_weights: dict[str, float] = {}
    penalties: dict[str, dict[str, float]] = {}

    for s in active:
        sid = str(s.get("strategy_id"))
        w_regime = float(suit_map.get(sid, 0.4))
        # Historical OOS performance multiplier (defaults to neutral 0.75 if no OOS history yet)
        oos = (oos_metrics or {}).get(sid) or {}
        if oos and oos.get("trades", 0) >= 30 and oos.get("expectancy") is not None:
            exp_val = float(oos["expectancy"])
            w_oos = 1.25 if exp_val > 0 else 0.35
        else:
            w_oos = 0.75  # unvalidated strategies are discounted, never boosted
        # Calibration multiplier: Brier score [0, 1] (lower better; 0.25 = coin flip)
        brier = (calibration_scores or {}).get(sid)
        if brier is not None and math.isfinite(float(brier)):
            w_cal = max(0.30, min(1.25, 1.0 - (float(brier) - 0.20) * 2.0))
        else:
            w_cal = 0.80
        w_red = _redundancy_factor(sid, active_ids, signal_correlations)
        raw_w = max(0.01, w_regime * w_oos * w_cal * w_red)
        raw_weights[sid] = raw_w
        penalties[sid] = {"regime": round(w_regime, 3), "oos": round(w_oos, 3),
                          "calibration": round(w_cal, 3), "redundancy": round(w_red, 3)}

    w_sum = sum(raw_weights.values()) or 1.0
    weights = {k: v / w_sum for k, v in raw_weights.items()}

    net_score = sum(weights[str(s["strategy_id"])] * float(s.get("score") or 0.0) for s in active)
    direction = 1 if net_score > 0 else -1
    support = [s for s in active if (1 if s["signal"] == "LONG" else -1) == direction]
    oppose = [s for s in active if (1 if s["signal"] == "LONG" else -1) != direction]
    sup_w = sum(weights[str(s["strategy_id"])] * abs(float(s.get("score") or 0.0)) for s in support)
    opp_w = sum(weights[str(s["strategy_id"])] * abs(float(s.get("score") or 0.0)) for s in oppose)
    avg_conf = sum(weights[str(s["strategy_id"])] * float(s.get("confidence") or 0.0) for s in support) / max(
        sum(weights[str(s["strategy_id"])] for s in support), 1e-9
    )
    # Require stronger confidence if MTF timeframes disagree
    mtf_penalty = 0.82 if mtf_disagreements else 1.0
    adj_conf = max(0.0, min(0.90, avg_conf * mtf_penalty * (1.0 - 0.35 * (opp_w / max(sup_w, 1e-9)))))

    exp_nets = [float(s["expected_net_bps"]) for s in support if s.get("expected_net_bps") is not None]
    exp_net_bps = sum(exp_nets) / len(exp_nets) if exp_nets else None
    # Conservative adverse excursion estimate from stop distances
    maes = [
        abs(float(s["entry"]) - float(s["stop"])) / float(s["entry"]) * 10_000.0
        for s in support
        if s.get("entry") and s.get("stop") and float(s["entry"]) > 0
    ]
    exp_mae_bps = max(maes) if maes else None

    entries = [float(s["entry"]) for s in support if s.get("entry")]
    stops = [float(s["stop"]) for s in support if s.get("stop")]
    targets = [float(s["target"]) for s in support if s.get("target")]
    entry_px = sum(entries) / len(entries) if entries else None
    # Conservative stop = tightest distance; conservative target = nearest target
    stop_px = (max(stops) if direction > 0 else min(stops)) if stops else None
    target_px = (min(targets) if direction > 0 else max(targets)) if targets else None

    reasons: list[str] = []
    if len(support) < 2 and adj_conf < 0.65:
        reasons.append("SINGLE_STRATEGY_LOW_CONFIDENCE")
    if opp_w > 0 and (opp_w / max(sup_w, 1e-9)) >= max_oppose_ratio:
        reasons.append("CONFLICTING_SIGNALS")
    if abs(net_score) < min_score:
        reasons.append("SCORE_BELOW_THRESHOLD")
    if adj_conf < min_confidence:
        reasons.append("CONFIDENCE_BELOW_MIN")
    if exp_net_bps is not None and exp_net_bps < min_expected_net_bps:
        reasons.append("EXPECTED_NET_RETURN_TOO_LOW")
    if mtf_disagreements:
        reasons.append("MTF_DISAGREEMENT_PENALTY")

    blocking = [r for r in reasons if r != "MTF_DISAGREEMENT_PENALTY"]
    verdict = "NO_TRADE" if blocking else ("LONG_CANDIDATE" if direction > 0 else "SHORT_CANDIDATE")
    if not blocking:
        reasons.append(f"COUNCIL_{verdict}")
    return _rec(
        verdict,
        reasons,
        {
            "score": round(net_score, 4),
            "confidence": round(adj_conf, 4),
            "expected_net_bps": round(exp_net_bps, 3) if exp_net_bps is not None else None,
            "expected_adverse_excursion_bps": round(exp_mae_bps, 3) if exp_mae_bps is not None else None,
            "active_strategies": len(active),
            "support_count": len(support),
            "oppose_count": len(oppose),
            "abstained_strategies": len(abstained),
            "insufficient_strategies": len(insuff),
            "weights": {k: round(v, 4) for k, v in weights.items()},
            "weight_factors": penalties,
            "votes": norm,
            "entry": entry_px,
            "stop": stop_px,
            "target": target_px,
            "spec_count": len(STRATEGY_SPECS),
            "calibration_note": (
                "Uses OOS/Brier weights when provided; otherwise discounts unvalidated strategies."
            ),
        },
    )
