"""Phase 14.2 — Order-Flow Strategy Research Engine & Signal Council.

Twelve versioned research hypotheses with explicit, measurable conditions,
thresholds, invalidation rules, stops, targets, time exits, signal expiry and
data-quality gates. Every output is research-only: LIVE_AUTHORIZED is
UNREACHABLE and no order path exists here.

Signals are RESEARCH CANDIDATES, not trading advice and not calibrated win
probabilities. The council reuses the existing evidence-based Strategy Council
(council.py) for weighting, contradiction detection and final verdicts.
"""
from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from . import features as fe
from .contracts import ExecutionMode, make_provenance
from .council import evaluate_strategy_council
from .orderflow_features import (
    GROUP_REQUIRED_TOOLS, OF_FEATURE_VERSION, evaluate_quality_gate, infer_data_mode,
)
from .regime import EXTENDED_REGIMES

STRATEGY_ENGINE_VERSION = "orderflow_strategies_v1"
COUNCIL_WRAPPER_VERSION = "orderflow_council_v1"
THRESHOLD_SET_VERSION = "of_thresholds_2026-12-23_v1"

DEFAULT_STRATEGY_CONFIG: dict[str, Any] = {
    "version": THRESHOLD_SET_VERSION,
    "quality": {"min_quality": 0.60, "max_age_ms": 30_000, "max_group_age_ms": 90_000, "min_groups": 2},
    "min_reward_risk": 1.20,
    "max_confidence": 0.85,
    "cost_bps_rt": 14.0,
    "signal_max_age_ms": 60_000,
    "council": {"min_score": 0.20, "min_confidence": 0.48, "min_expected_net_bps": 0.0,
                "max_oppose_ratio": 0.55},
    "of_momentum_continuation": {
        "flow_imbalance_min": 0.20, "orderflow_momentum_min": 0.15, "vwap_dev_min_bps": 0.0,
        "stop_atr_mult": 1.2, "target_atr_mult": 2.0, "time_exit_minutes": 15,
    },
    "of_cvd_price_divergence": {
        "stop_atr_mult": 1.2, "target_atr_mult": 2.0, "time_exit_minutes": 20,
    },
    "of_absorption_reversal": {
        "absorption_proxy_min": 0.35, "flow_min": 0.10,
        "stop_atr_mult": 1.0, "target_atr_mult": 2.0, "time_exit_minutes": 10,
    },
    "of_liquidity_sweep_reclaim": {
        "sweep_score_min": 0.50, "stop_atr_mult": 1.0, "target_atr_mult": 2.2,
        "time_exit_minutes": 15,
    },
    "of_vwap_mean_reversion": {
        "dev_atr_mult": 1.8, "min_dev_bps": 5.0, "stop_atr_mult": 1.2,
        "target_atr_mult": 1.8, "time_exit_minutes": 20,
    },
    "of_volume_profile_auction": {
        "flow_confirm_min": 0.10, "stop_atr_mult": 1.2, "target_atr_mult": 2.0,
        "time_exit_minutes": 30,
    },
    "of_obi_continuation": {
        "obi_top_min": 0.20, "weighted_obi_min": 0.12, "book_pressure_min": 0.16,
        "stop_atr_mult": 1.0, "target_atr_mult": 1.8, "time_exit_minutes": 8,
    },
    "of_oi_price_interaction": {
        "oi_change_min_pct": 0.05, "stop_atr_mult": 1.2, "target_atr_mult": 2.2,
        "time_exit_minutes": 30,
    },
    "of_funding_basis_dislocation": {
        "funding_extreme_pct": 0.03, "basis_extreme_bps": 8.0, "stop_atr_mult": 1.2,
        "target_atr_mult": 2.0, "time_exit_minutes": 30,
    },
    "of_mtf_trend_continuation": {
        "stop_atr_mult": 1.2, "target_atr_mult": 2.4, "time_exit_minutes": 30,
    },
    "of_volatility_breakout": {
        "volume_z_min": 1.0, "vol_ratio_min": 1.20, "stop_atr_mult": 1.4,
        "target_atr_mult": 2.8, "time_exit_minutes": 20,
    },
    "of_cross_venue_divergence": {
        "divergence_bps_min": 10.0, "stop_atr_mult": 1.2, "target_atr_mult": 1.8,
        "time_exit_minutes": 15,
    },
}

ALLOWED_REGIMES_STD = [r for r in EXTENDED_REGIMES if r not in ("UNKNOWN", "UNCERTAIN")]


@dataclass
class OrderFlowStrategySpec:
    strategy_id: str
    version: str
    name: str
    family: str
    required_features: list[str]
    required_groups: list[str]
    eligible_regimes: list[str]
    long_conditions: list[str]
    short_conditions: list[str]
    entry_condition_codes: list[str]
    invalidating_conditions: list[str]
    stop_loss_calculation: str
    take_profit_calculation: str
    time_exit_minutes: int
    max_signal_age_ms: int
    min_data_quality: float
    expected_holding_horizon: str
    missing_data_behavior: str
    reason_codes: list[str]
    threshold_keys: list[str]
    research_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _spec(**kw: Any) -> OrderFlowStrategySpec:
    return OrderFlowStrategySpec(version="1.0", research_only=True, **kw)


ORDERFLOW_STRATEGY_SPECS: dict[str, OrderFlowStrategySpec] = {
    "of_momentum_continuation": _spec(
        strategy_id="of_momentum_continuation", name="Order-Flow Momentum Continuation",
        family="orderflow_momentum",
        required_features=["volume_imbalance", "orderflow_momentum", "session_vwap_dev_bps"],
        required_groups=["flow_series"],
        eligible_regimes=["TRENDING_BULLISH", "TRENDING_BEARISH", "HIGH_ORDERFLOW_IMBALANCE"],
        long_conditions=["volume_imbalance >= 0.20", "orderflow_momentum >= 0.15",
                         "session_vwap_dev_bps > 0 (price above flow VWAP)"],
        short_conditions=["volume_imbalance <= -0.20", "orderflow_momentum <= -0.15",
                          "session_vwap_dev_bps < 0 (price below flow VWAP)"],
        entry_condition_codes=["OF_MOMENTUM_LONG", "OF_MOMENTUM_SHORT"],
        invalidating_conditions=["volume_imbalance crosses below 0.05", "flow momentum sign flips",
                                 "price crosses session VWAP against position", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.0 * ATR_proxy",
        time_exit_minutes=15, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="5-15 minutes",
        missing_data_behavior="ABSTAIN if any required flow feature is missing, stale or below quality gate",
        reason_codes=["OF_MOMENTUM_LONG", "OF_MOMENTUM_SHORT", "OF_MOMENTUM_NO_SETUP"],
        threshold_keys=["of_momentum_continuation.flow_imbalance_min",
                        "of_momentum_continuation.orderflow_momentum_min"],
    ),
    "of_cvd_price_divergence": _spec(
        strategy_id="of_cvd_price_divergence", name="CVD-Price Divergence",
        family="orderflow_divergence",
        required_features=["delta_divergence"], required_groups=["flow_series"],
        eligible_regimes=["SIDEWAYS_RANGE", "LOW_VOLATILITY", "VOLATILITY_CONTRACTION",
                          "HIGH_ORDERFLOW_IMBALANCE", "TRENDING_BULLISH", "TRENDING_BEARISH"],
        long_conditions=["delta_divergence == +1 (price falls while CVD rises)"],
        short_conditions=["delta_divergence == -1 (price rises while CVD falls)"],
        entry_condition_codes=["OF_CVD_BULLISH_DIVERGENCE", "OF_CVD_BEARISH_DIVERGENCE"],
        invalidating_conditions=["delta_divergence becomes 0 or flips sign",
                                 "price makes new extreme with CVD confirming", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.0 * ATR_proxy",
        time_exit_minutes=20, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="10-20 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when flow_series group is missing",
        reason_codes=["OF_CVD_BULLISH_DIVERGENCE", "OF_CVD_BEARISH_DIVERGENCE", "OF_CVD_NO_DIVERGENCE"],
        threshold_keys=["of_cvd_price_divergence.stop_atr_mult",
                        "of_cvd_price_divergence.target_atr_mult"],
    ),
    "of_absorption_reversal": _spec(
        strategy_id="of_absorption_reversal", name="Absorption-Based Reversal (inferred proxy)",
        family="liquidity_reversal",
        required_features=["absorption_proxy", "volume_imbalance"],
        required_groups=["flow_series"],
        eligible_regimes=["SIDEWAYS_RANGE", "LOW_VOLATILITY", "VOLATILITY_CONTRACTION",
                          "HIGH_ORDERFLOW_IMBALANCE", "TRENDING_BULLISH", "TRENDING_BEARISH"],
        long_conditions=["absorption_proxy >= 0.35", "aggressive side is SELL (volume_imbalance <= -0.10) "
                         "or microstructure absorption side == bid"],
        short_conditions=["absorption_proxy >= 0.35", "aggressive side is BUY (volume_imbalance >= 0.10) "
                          "or microstructure absorption side == ask"],
        entry_condition_codes=["OF_ABSORPTION_LONG", "OF_ABSORPTION_SHORT"],
        invalidating_conditions=["absorption_proxy falls below 0.20", "price accepts beyond absorbed level",
                                 "time exit reached"],
        stop_loss_calculation="entry - direction * 1.0 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.0 * ATR_proxy",
        time_exit_minutes=10, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="5-10 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when absorption proxy cannot be computed",
        reason_codes=["OF_ABSORPTION_LONG", "OF_ABSORPTION_SHORT", "OF_ABSORPTION_BELOW_THRESHOLD"],
        threshold_keys=["of_absorption_reversal.absorption_proxy_min"],
    ),
    "of_liquidity_sweep_reclaim": _spec(
        strategy_id="of_liquidity_sweep_reclaim", name="Liquidity Sweep & Reclaim (inferred proxy)",
        family="liquidity_reversal",
        required_features=["liquidity_sweep_evidence"], required_groups=["flow_series"],
        eligible_regimes=["SIDEWAYS_RANGE", "LOW_VOLATILITY", "HIGH_VOLATILITY",
                          "VOLATILITY_EXPANSION", "HIGH_ORDERFLOW_IMBALANCE"],
        long_conditions=["liquidity_sweep_evidence >= +0.50 (low swept below prior range, close reclaimed)"],
        short_conditions=["liquidity_sweep_evidence <= -0.50 (high swept above prior range, close rejected)"],
        entry_condition_codes=["OF_SWEEP_RECLAIM_LONG", "OF_SWEEP_REJECT_SHORT"],
        invalidating_conditions=["close remains beyond swept level", "sweep score falls below 0.25",
                                 "time exit reached"],
        stop_loss_calculation="entry - direction * 1.0 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.2 * ATR_proxy",
        time_exit_minutes=15, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="5-15 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when flow_series OHLC is missing",
        reason_codes=["OF_SWEEP_RECLAIM_LONG", "OF_SWEEP_REJECT_SHORT", "OF_NO_SWEEP_EVIDENCE"],
        threshold_keys=["of_liquidity_sweep_reclaim.sweep_score_min"],
    ),
    "of_vwap_mean_reversion": _spec(
        strategy_id="of_vwap_mean_reversion", name="VWAP Deviation Mean Reversion",
        family="mean_reversion",
        required_features=["session_vwap_dev_bps", "session_vwap"], required_groups=["flow_series"],
        eligible_regimes=["SIDEWAYS_RANGE", "LOW_VOLATILITY", "VOLATILITY_CONTRACTION"],
        long_conditions=["session_vwap_dev_bps <= -max(1.8 * ATR_bps, 5 bps)"],
        short_conditions=["session_vwap_dev_bps >= +max(1.8 * ATR_bps, 5 bps)"],
        entry_condition_codes=["OF_VWAP_REVERSION_LONG", "OF_VWAP_REVERSION_SHORT"],
        invalidating_conditions=["price returns to session VWAP", "deviation exceeds 3x threshold",
                                 "session VWAP slopes against position", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="session VWAP (clamped to at most 1.8 * ATR_proxy)",
        time_exit_minutes=20, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="10-20 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when flow-series VWAP is unavailable",
        reason_codes=["OF_VWAP_REVERSION_LONG", "OF_VWAP_REVERSION_SHORT", "OF_VWAP_NEAR_FAIR_VALUE"],
        threshold_keys=["of_vwap_mean_reversion.dev_atr_mult", "of_vwap_mean_reversion.min_dev_bps"],
    ),
    "of_volume_profile_auction": _spec(
        strategy_id="of_volume_profile_auction", name="Volume-Profile Acceptance/Rejection",
        family="volume_profile",
        required_features=["val", "vah", "distance_from_val_bps", "distance_from_vah_bps",
                           "va_position", "volume_imbalance"],
        required_groups=["volume_profile", "flow_series"],
        eligible_regimes=["SIDEWAYS_RANGE", "LOW_VOLATILITY", "VOLATILITY_CONTRACTION",
                          "HIGH_ORDERFLOW_IMBALANCE"],
        long_conditions=["va_position == BELOW_VAL", "volume_imbalance >= 0.10 (buy flow rejecting lower prices)"],
        short_conditions=["va_position == ABOVE_VAH", "volume_imbalance <= -0.10 (sell flow rejecting higher prices)"],
        entry_condition_codes=["OF_VP_BELOW_VAL_REJECTION_LONG", "OF_VP_ABOVE_VAH_REJECTION_SHORT"],
        invalidating_conditions=["price accepts outside value area (VAH/VAL no longer reclaimed)",
                                 "flow imbalance flips against position", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="POC, or 2.0 * ATR_proxy if POC is closer than 0.8 * ATR",
        time_exit_minutes=30, max_signal_age_ms=120_000, min_data_quality=0.60,
        expected_holding_horizon="15-30 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when volume profile or flow is stale/missing",
        reason_codes=["OF_VP_BELOW_VAL_REJECTION_LONG", "OF_VP_ABOVE_VAH_REJECTION_SHORT",
                      "OF_VP_INSIDE_OR_NO_REJECTION"],
        threshold_keys=["of_volume_profile_auction.flow_confirm_min"],
    ),
    "of_obi_continuation": _spec(
        strategy_id="of_obi_continuation", name="Order-Book Imbalance Continuation",
        family="orderbook_imbalance",
        required_features=["obi_top", "weighted_obi", "book_pressure"], required_groups=["orderbook"],
        eligible_regimes=["TRENDING_BULLISH", "TRENDING_BEARISH", "HIGH_ORDERFLOW_IMBALANCE",
                          "SIDEWAYS_RANGE"],
        long_conditions=["obi_top >= 0.20", "weighted_obi >= 0.12", "book_pressure >= 0.16"],
        short_conditions=["obi_top <= -0.20", "weighted_obi <= -0.12", "book_pressure <= -0.16"],
        entry_condition_codes=["OF_OBI_CONTINUATION_LONG", "OF_OBI_CONTINUATION_SHORT"],
        invalidating_conditions=["obi_top crosses zero", "book pressure sign flips",
                                 "book flagged crossed/degraded reduces confidence", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.0 * ATR_proxy",
        take_profit_calculation="entry + direction * 1.8 * ATR_proxy",
        time_exit_minutes=8, max_signal_age_ms=30_000, min_data_quality=0.60,
        expected_holding_horizon="3-8 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when order-book snapshot is missing/stale",
        reason_codes=["OF_OBI_CONTINUATION_LONG", "OF_OBI_CONTINUATION_SHORT", "OF_OBI_BELOW_THRESHOLD"],
        threshold_keys=["of_obi_continuation.obi_top_min", "of_obi_continuation.weighted_obi_min"],
    ),
    "of_oi_price_interaction": _spec(
        strategy_id="of_oi_price_interaction", name="Open-Interest & Price Interaction",
        family="derivatives",
        required_features=["oi_change_pct", "funding_8h_pct", "derivatives_positioning_regime"],
        required_groups=["derivatives"],
        eligible_regimes=["TRENDING_BULLISH", "TRENDING_BEARISH", "DERIVATIVES_DRIVEN",
                          "HIGH_ORDERFLOW_IMBALANCE"],
        long_conditions=["derivatives_positioning_regime in (LONG_BUILDUP, SHORT_COVERING)",
                         "|oi_change_pct| >= 0.05", "funding_8h_pct below +0.03"],
        short_conditions=["derivatives_positioning_regime in (SHORT_BUILDUP, LONG_UNWINDING)",
                          "|oi_change_pct| >= 0.05", "funding_8h_pct above -0.03"],
        entry_condition_codes=["OF_OI_PRICE_LONG", "OF_OI_PRICE_SHORT"],
        invalidating_conditions=["positioning regime becomes NEUTRAL", "OI change sign flips",
                                 "funding becomes extreme against position", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.2 * ATR_proxy",
        time_exit_minutes=30, max_signal_age_ms=120_000, min_data_quality=0.60,
        expected_holding_horizon="15-30 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when derivatives aggregate/OI changes are missing",
        reason_codes=["OF_OI_PRICE_LONG", "OF_OI_PRICE_SHORT", "OF_OI_PRICE_NEUTRAL_OR_MISSING"],
        threshold_keys=["of_oi_price_interaction.oi_change_min_pct"],
    ),
    "of_funding_basis_dislocation": _spec(
        strategy_id="of_funding_basis_dislocation", name="Funding & Basis Dislocation",
        family="derivatives",
        required_features=["funding_8h_pct", "basis_bps"], required_groups=["derivatives"],
        eligible_regimes=["SIDEWAYS_RANGE", "LOW_VOLATILITY", "HIGH_VOLATILITY",
                          "TRENDING_BULLISH", "TRENDING_BEARISH", "HIGH_ORDERFLOW_IMBALANCE"],
        long_conditions=["funding_8h_pct <= -0.03 OR basis_bps <= -8.0 (crowded shorts / negative basis)"],
        short_conditions=["funding_8h_pct >= +0.03 OR basis_bps >= +8.0 (crowded longs / positive basis)"],
        entry_condition_codes=["OF_FUNDING_BASIS_LONG", "OF_FUNDING_BASIS_SHORT"],
        invalidating_conditions=["funding and |basis| fall below half of thresholds",
                                 "liquidation cascade flag active", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.0 * ATR_proxy",
        time_exit_minutes=30, max_signal_age_ms=120_000, min_data_quality=0.60,
        expected_holding_horizon="15-30 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when derivatives funding/basis are missing",
        reason_codes=["OF_FUNDING_BASIS_LONG", "OF_FUNDING_BASIS_SHORT", "OF_FUNDING_BASIS_NORMAL"],
        threshold_keys=["of_funding_basis_dislocation.funding_extreme_pct",
                        "of_funding_basis_dislocation.basis_extreme_bps"],
    ),
    "of_mtf_trend_continuation": _spec(
        strategy_id="of_mtf_trend_continuation", name="Multi-Timeframe Trend Continuation",
        family="mtf_trend",
        required_features=["mtf_alignment", "price_context_ret_20", "price_context_atr_pct"],
        required_groups=["price_context"],
        eligible_regimes=["TRENDING_BULLISH", "TRENDING_BEARISH", "HIGH_ORDERFLOW_IMBALANCE"],
        long_conditions=["mtf_alignment == ALIGNED_BULL", "price_context_ret_20 > 0"],
        short_conditions=["mtf_alignment == ALIGNED_BEAR", "price_context_ret_20 < 0"],
        entry_condition_codes=["OF_MTF_CONTINUATION_LONG", "OF_MTF_CONTINUATION_SHORT"],
        invalidating_conditions=["mtf_alignment becomes CONFLICTING or opposite",
                                 "closed higher-timeframe direction flips", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy (Binance candle ATR)",
        take_profit_calculation="entry + direction * 2.4 * ATR_proxy",
        time_exit_minutes=30, max_signal_age_ms=120_000, min_data_quality=0.60,
        expected_holding_horizon="15-30 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when Binance candle context or closed HTF bars are missing",
        reason_codes=["OF_MTF_CONTINUATION_LONG", "OF_MTF_CONTINUATION_SHORT", "OF_MTF_NOT_ALIGNED"],
        threshold_keys=["of_mtf_trend_continuation.stop_atr_mult",
                        "of_mtf_trend_continuation.target_atr_mult"],
    ),
    "of_volatility_breakout": _spec(
        strategy_id="of_volatility_breakout", name="Volatility Breakout with Flow Confirmation",
        family="volatility_breakout",
        required_features=["flow_breakout_direction", "volume_z_latest", "realized_vol_ratio"],
        required_groups=["flow_series"],
        eligible_regimes=["VOLATILITY_EXPANSION", "VOLATILITY_CONTRACTION", "HIGH_VOLATILITY",
                          "TRENDING_BULLISH", "TRENDING_BEARISH"],
        long_conditions=["flow_breakout_direction == +1 (close above prior 20-bar high)",
                         "volume_z_latest >= 1.0", "realized_vol_ratio >= 1.20"],
        short_conditions=["flow_breakout_direction == -1 (close below prior 20-bar low)",
                          "volume_z_latest >= 1.0", "realized_vol_ratio >= 1.20"],
        entry_condition_codes=["OF_VOL_BREAKOUT_LONG", "OF_VOL_BREAKOUT_SHORT"],
        invalidating_conditions=["close re-enters prior range", "volume z-score falls below 0.5",
                                 "time exit reached"],
        stop_loss_calculation="entry - direction * 1.4 * ATR_proxy",
        take_profit_calculation="entry + direction * 2.8 * ATR_proxy",
        time_exit_minutes=20, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="10-20 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when flow_series bars or volume_z are missing",
        reason_codes=["OF_VOL_BREAKOUT_LONG", "OF_VOL_BREAKOUT_SHORT", "OF_VOL_BREAKOUT_NO_SETUP"],
        threshold_keys=["of_volatility_breakout.volume_z_min", "of_volatility_breakout.vol_ratio_min"],
    ),
    "of_cross_venue_divergence": _spec(
        strategy_id="of_cross_venue_divergence", name="Cross-Venue Price Divergence",
        family="cross_venue",
        required_features=["cross_venue_divergence_bps", "cross_venue_leader_venue",
                           "cross_venue_leader_premium_bps"],
        required_groups=["venue_comparison"],
        eligible_regimes=["TRENDING_BULLISH", "TRENDING_BEARISH", "HIGH_ORDERFLOW_IMBALANCE",
                          "SIDEWAYS_RANGE", "VOLATILITY_EXPANSION", "HIGH_VOLATILITY"],
        long_conditions=["cross_venue_divergence_bps >= 10.0",
                         "leader premium vs median >= +0.5 * divergence threshold (leader leads up)"],
        short_conditions=["cross_venue_divergence_bps >= 10.0",
                          "leader premium vs median <= -0.5 * divergence threshold (leader leads down)"],
        entry_condition_codes=["OF_CROSS_VENUE_LONG", "OF_CROSS_VENUE_SHORT"],
        invalidating_conditions=["cross-venue divergence closes below half threshold",
                                 "venue leader changes", "time exit reached"],
        stop_loss_calculation="entry - direction * 1.2 * ATR_proxy",
        take_profit_calculation="entry + direction * 1.8 * ATR_proxy",
        time_exit_minutes=15, max_signal_age_ms=60_000, min_data_quality=0.60,
        expected_holding_horizon="5-15 minutes",
        missing_data_behavior="INSUFFICIENT_DATA when venue comparison snapshot is missing/stale",
        reason_codes=["OF_CROSS_VENUE_LONG", "OF_CROSS_VENUE_SHORT", "OF_CROSS_VENUE_CONVERGED"],
        threshold_keys=["of_cross_venue_divergence.divergence_bps_min"],
    ),
}

# Static hypothesis-correlation clusters for council redundancy checks.
STRATEGY_CLUSTERS: dict[str, str] = {
    "of_momentum_continuation": "trend_flow_cluster",
    "of_obi_continuation": "trend_flow_cluster",
    "of_volatility_breakout": "trend_flow_cluster",
    "of_mtf_trend_continuation": "trend_flow_cluster",
    "of_absorption_reversal": "liquidity_reversal_cluster",
    "of_liquidity_sweep_reclaim": "liquidity_reversal_cluster",
    "of_vwap_mean_reversion": "mean_reversion_cluster",
    "of_volume_profile_auction": "mean_reversion_cluster",
    "of_cvd_price_divergence": "flow_divergence_cluster",
    "of_oi_price_interaction": "derivatives_cluster",
    "of_funding_basis_dislocation": "derivatives_cluster",
    "of_cross_venue_divergence": "cross_venue_cluster",
}
CLUSTER_CORRELATIONS: dict[tuple[str, str], float] = {
    (a, b): 0.70
    for a in STRATEGY_CLUSTERS for b in STRATEGY_CLUSTERS
    if a < b and STRATEGY_CLUSTERS[a] == STRATEGY_CLUSTERS[b]
}


def strategy_catalog() -> list[dict[str, Any]]:
    return [s.to_dict() for s in ORDERFLOW_STRATEGY_SPECS.values()]


def _f(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        fv = float(v)
    except (TypeError, ValueError):
        return None
    return fv if math.isfinite(fv) else None


def _falseish(v: Any) -> bool:
    if v is None or v is False:
        return True
    if isinstance(v, float) and not math.isfinite(v):
        return True
    return False


def merge_strategy_config(config: dict[str, Any] | None = None) -> dict[str, Any]:
    out = copy.deepcopy(DEFAULT_STRATEGY_CONFIG)
    for k, v in (config or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**out[k], **v}
        else:
            out[k] = copy.deepcopy(v)
    for sid, spec in ORDERFLOW_STRATEGY_SPECS.items():
        sc = out.setdefault(sid, {})
        sc.setdefault("max_signal_age_ms", spec.max_signal_age_ms)
        sc.setdefault("time_exit_minutes", spec.time_exit_minutes)
    return out


def _atr_value(price: float | None, features: dict[str, Any]) -> tuple[float | None, str | None]:
    for k in ("price_context_atr_14", "atr_14_bars"):
        v = _f(features.get(k))
        if v is not None and v > 0:
            return v, k
    if price and price > 0:
        rng = _f(features.get("range_bps")) or _f(features.get("prior_range_bps"))
        if rng is not None and rng > 0:
            return max(price * rng / 10_000.0 * 1.5, price * 0.0005), "range_bps_proxy"
    return None, None


def _ref_price(fused: dict[str, Any], features: dict[str, Any]) -> float | None:
    for v in (fused.get("reference_price"), features.get("snapshot_mid"),
              features.get("snapshot_last"), features.get("orderbook_mid"),
              features.get("scan_last"), features.get("price_context_price")):
        fv = _f(v)
        if fv is not None and fv > 0:
            return fv
    return None


def _evidence(features: dict[str, Any], keys: Sequence[str], extra: Sequence[str] = ()) -> dict[str, Any]:
    ev: dict[str, Any] = {}
    for k in list(keys) + list(extra):
        if features.get(k) is not None:
            ev[k] = features[k]
    return ev


def _signal(
    spec: OrderFlowStrategySpec,
    fused: dict[str, Any],
    *,
    now_ms: int,
    status: str,
    direction: str,
    cfg: dict[str, Any],
    reasons: list[str],
    confidence: float = 0.0,
    price: float | None = None,
    atr: float | None = None,
    stop_mult: float | None = None,
    target_mult: float | None = None,
    target_price: float | None = None,
    evidence: dict[str, Any] | None = None,
    gate: dict[str, Any] | None = None,
    inferred_used: Sequence[str] = (),
    extra_invalidations: Sequence[str] = (),
) -> dict[str, Any]:
    sc = cfg.get(spec.strategy_id) or {}
    features = fused.get("features") or {}
    max_conf = float(cfg.get("max_confidence", 0.85))
    conf = round(max(0.0, min(max_conf, float(confidence))), 4)
    expiry = now_ms + int(sc.get("max_signal_age_ms", spec.max_signal_age_ms))
    entry_zone = None
    stop = target = None
    rr = None
    exp_net_bps = None
    if direction in ("LONG", "SHORT") and price and atr and stop_mult and target_mult:
        s = 1.0 if direction == "LONG" else -1.0
        stop_dist = max(atr * float(stop_mult), price * 0.001)
        tgt_dist = max(atr * float(target_mult), price * 0.001)
        if target_price is not None and ((direction == "LONG" and target_price > price)
                                         or (direction == "SHORT" and target_price < price)):
            td = abs(target_price - price)
            # Clamp structural target to at most target_atr_mult ATR away (conservative).
            if td >= price * 0.0005:
                tgt_dist = min(td, atr * float(target_mult)) if td > atr * float(target_mult) else td
        stop = round(price - s * stop_dist, 6)
        target = round(price + s * tgt_dist, 6)
        rr = round(tgt_dist / stop_dist, 4) if stop_dist > 0 else None
        half_zone = round(0.25 * atr, 6)
        entry_zone = {"low": round(price - half_zone, 6), "high": round(price + half_zone, 6)}
        cost = float(cfg.get("cost_bps_rt", 14.0))
        exp_gross = (tgt_dist / price * 10_000.0) * conf - (stop_dist / price * 10_000.0) * (1.0 - conf)
        exp_net_bps = round(exp_gross - cost, 3)
    feat = features
    evidence = evidence or _evidence(feat, spec.required_features)
    dq = fused.get("quality") or {}
    gate = gate or {"passed": False, "reasons": ["NOT_EVALUATED"]}
    inv = list(spec.invalidating_conditions) + list(extra_invalidations)
    mode = fused.get("data_mode") or "UNAVAILABLE"
    mode_label = fused.get("mode_label") or "UNAVAILABLE DATA"
    sig: dict[str, Any] = {
        "symbol": fused.get("symbol"),
        "strategy_id": spec.strategy_id,
        "version": spec.version,
        "name": spec.name,
        "family": spec.family,
        "threshold_set_version": cfg.get("version"),
        "status": status,                     # CANDIDATE | ABSTAIN | REJECTED_BY_QUALITY
        "direction": direction,               # LONG | SHORT | NONE
        "signal": direction if status == "CANDIDATE" else ("ABSTAIN" if status == "ABSTAIN" else "INSUFFICIENT_DATA"),
        "signal_ts_ms": now_ms,
        "reference_price": price,
        "entry_zone": entry_zone,
        "stop_loss_hypothesis": ({"price": stop, "distance_abs": round(abs(price - stop), 6),
                                  "distance_bps": round(abs(price - stop) / price * 10_000.0, 3),
                                  "rule": spec.stop_loss_calculation} if stop is not None and price else None),
        "take_profit_hypothesis": ({"price": target, "distance_abs": round(abs(target - price), 6),
                                    "distance_bps": round(abs(target - price) / price * 10_000.0, 3),
                                    "rule": spec.take_profit_calculation} if target is not None and price else None),
        "reward_risk_estimate": rr,
        "entry": price,
        "stop": stop,
        "target": target,
        "time_exit_minutes": int(sc.get("time_exit_minutes", spec.time_exit_minutes)),
        "expected_holding_horizon": spec.expected_holding_horizon,
        "regime": None,
        "feature_evidence": evidence,
        "inferred_features_used": sorted(set(inferred_used) & set(features)),
        "data_quality": {
            "score": dq.get("score"), "status": dq.get("status"),
            "gate_passed": bool(gate.get("passed")), "gate_reasons": list(gate.get("reasons") or []),
            "min_data_quality": spec.min_data_quality,
            "input_features_version": OF_FEATURE_VERSION,
        },
        "confidence_score": conf,
        "confidence": conf,
        "confidence_note": "Uncalibrated research confidence score, not a probability of winning.",
        "score": (conf if direction == "LONG" else (-conf if direction == "SHORT" else 0.0)),
        "expected_net_bps": exp_net_bps,
        "invalidating_conditions": inv,
        "missing_data_behavior": spec.missing_data_behavior,
        "reason_codes": sorted(set(reasons)),
        "reasons": sorted(set(reasons)),
        "signal_expiry_ms": expiry,
        "max_signal_age_ms": int(sc.get("max_signal_age_ms", spec.max_signal_age_ms)),
        "research_only": True,
        "live_authorized": "UNREACHABLE",
        "order_execution": False,
        "data_mode": mode,
        "mode_label": mode_label,
        "provenance": make_provenance(
            venue="ORDERFLOW_MCP", symbol=fused.get("symbol") or "UNKNOWN",
            market_type="PERP_USDT", source="orderflow_strategy_engine",
            event_ts_ms=fused.get("as_of_ts_ms"), receive_ts_ms=now_ms, feature_ts_ms=now_ms,
            data_quality="OK" if gate.get("passed") else "INSUFFICIENT",
            data_mode=ExecutionMode.PAPER, calc_version=STRATEGY_ENGINE_VERSION,
        ),
    }
    return sig


def _reject_quality(spec: OrderFlowStrategySpec, fused: dict[str, Any], now_ms: int,
                    cfg: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
    price = _ref_price(fused, fused.get("features") or {})
    return _signal(spec, fused, now_ms=now_ms, status="REJECTED_BY_QUALITY", direction="NONE",
                   cfg=cfg, reasons=["DATA_QUALITY_GATE_FAILED"] + list(gate.get("reasons") or []),
                   price=price, gate=gate, evidence=_evidence(fused.get("features") or {}, spec.required_features))


def _abstain(spec: OrderFlowStrategySpec, fused: dict[str, Any], now_ms: int, cfg: dict[str, Any],
             reasons: list[str], gate: dict[str, Any], *, price: float | None = None,
             atr: float | None = None, evidence: dict[str, Any] | None = None,
             confidence: float = 0.0) -> dict[str, Any]:
    return _signal(spec, fused, now_ms=now_ms, status="ABSTAIN", direction="NONE", cfg=cfg,
                   reasons=reasons, confidence=confidence, price=price, atr=atr, gate=gate,
                   evidence=evidence)


def _regime_gate(spec: OrderFlowStrategySpec, regime_name: str) -> str | None:
    if regime_name in ("UNKNOWN", "UNCERTAIN"):
        return f"REGIME_{regime_name}"
    if regime_name not in spec.eligible_regimes:
        return f"REGIME_INELIGIBLE_{regime_name}"
    return None


def evaluate_orderflow_strategies(
    fused: dict[str, Any],
    regime: dict[str, Any] | str | None = None,
    *,
    config: dict[str, Any] | None = None,
    now_ms: int | None = None,
) -> list[dict[str, Any]]:
    """Evaluate all 12 Phase 14.2 research strategies on fused features."""
    cfg = merge_strategy_config(config)
    now_v = int(now_ms if now_ms is not None else fused.get("generated_at_ms") or 0)
    if regime is None:
        from .regime import classify_orderflow_regime
        regime = classify_orderflow_regime(fused.get("features") or {},
                                          quality_score=(fused.get("quality") or {}).get("score"),
                                          symbol=fused.get("symbol") or "UNKNOWN")
    regime_name = regime.get("regime") if isinstance(regime, dict) else str(regime)
    regime_name = str(regime_name or "UNKNOWN")
    features = fused.get("features") or {}
    price = _ref_price(fused, features)
    atr, atr_src = _atr_value(price, features)
    qcfg = cfg.get("quality") or {}
    out: list[dict[str, Any]] = []

    def _gate(spec: OrderFlowStrategySpec) -> dict[str, Any]:
        g = evaluate_quality_gate(fused, spec.required_features, spec.required_groups, config=qcfg)
        if g["passed"] and (fused.get("quality") or {}).get("score", 0.0) < spec.min_data_quality:
            g["passed"] = False
            g["reasons"].append(f"BELOW_STRATEGY_MIN_DATA_QUALITY:{spec.min_data_quality}")
        return g

    def _prep(sid: str):
        spec = ORDERFLOW_STRATEGY_SPECS[sid]
        sc = cfg.get(sid) or {}
        gate = _gate(spec)
        if not gate["passed"]:
            return spec, sc, gate, _reject_quality(spec, fused, now_v, cfg, gate)
        rg = _regime_gate(spec, regime_name)
        if rg:
            return spec, sc, gate, _abstain(spec, fused, now_v, cfg, [rg], gate, price=price, atr=atr)
        if price is None:
            return spec, sc, gate, _abstain(spec, fused, now_v, cfg, ["MISSING_REFERENCE_PRICE"], gate)
        if atr is None or atr <= 0:
            return spec, sc, gate, _abstain(spec, fused, now_v, cfg, ["MISSING_ATR_PROXY"], gate, price=price)
        return spec, sc, gate, None

    def _finish(sig: dict[str, Any], reg: str) -> dict[str, Any]:
        sig["regime"] = reg
        return sig

    # 1. Order-flow momentum continuation
    sid = "of_momentum_continuation"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        imb, mom = _f(features.get("volume_imbalance")), _f(features.get("orderflow_momentum"))
        vw = _f(features.get("session_vwap_dev_bps"))
        ev = _evidence(features, spec.required_features, ("cvd_slope_norm", "atr_14_bars"))
        if imb is None or mom is None or vw is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["MISSING_MOMENTUM_FEATURES"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif imb >= sc["flow_imbalance_min"] and mom >= sc["orderflow_momentum_min"] and vw > sc["vwap_dev_min_bps"]:
            conf = 0.44 + 0.16 * min(1.0, abs(imb) / 0.5) + 0.10 * min(1.0, abs(mom) / 0.4) + (0.06 if regime_name == "TRENDING_BULLISH" else 0.0)
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="LONG",
                                       cfg=cfg, reasons=["OF_MOMENTUM_LONG"], confidence=conf, price=price, atr=atr,
                                       stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                       evidence=ev, gate=gate), regime_name))
        elif imb <= -sc["flow_imbalance_min"] and mom <= -sc["orderflow_momentum_min"] and vw < -sc["vwap_dev_min_bps"]:
            conf = 0.44 + 0.16 * min(1.0, abs(imb) / 0.5) + 0.10 * min(1.0, abs(mom) / 0.4) + (0.06 if regime_name == "TRENDING_BEARISH" else 0.0)
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="SHORT",
                                       cfg=cfg, reasons=["OF_MOMENTUM_SHORT"], confidence=conf, price=price, atr=atr,
                                       stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                       evidence=ev, gate=gate), regime_name))
        else:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_MOMENTUM_NO_SETUP"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))

    # 2. CVD-price divergence
    sid = "of_cvd_price_divergence"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        dd = _f(features.get("delta_divergence"))
        ev = _evidence(features, spec.required_features, ("exhaustion_proxy", "cvd_slope_norm", "cvd"))
        if dd is None or dd == 0:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_CVD_NO_DIVERGENCE"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            direction = "LONG" if dd > 0 else "SHORT"
            conf = 0.52 + (0.06 if (_f(features.get("exhaustion_proxy")) or 0) >= 0.3 else 0.0)
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                       cfg=cfg, reasons=["OF_CVD_BULLISH_DIVERGENCE" if dd > 0 else "OF_CVD_BEARISH_DIVERGENCE"],
                                       confidence=conf, price=price, atr=atr,
                                       stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                       evidence=ev, gate=gate), regime_name))

    # 3. Absorption-based reversal (INFERRED proxy)
    sid = "of_absorption_reversal"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        ab = _f(features.get("absorption_proxy"))
        imb = _f(features.get("volume_imbalance"))
        side = features.get("micro_absorption_side")
        ev = _evidence(features, spec.required_features,
                       ("absorption_event_count", "iceberg_event_count", "micro_absorption_side"))
        if ab is None or ab < sc["absorption_proxy_min"] or imb is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_ABSORPTION_BELOW_THRESHOLD"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            # side='bid' => sellers absorbed at bid (bullish); side='ask' => buyers absorbed at ask (bearish)
            if side == "bid":
                direction = "LONG"
            elif side == "ask":
                direction = "SHORT"
            elif abs(imb) >= sc["flow_min"]:
                direction = "SHORT" if imb > 0 else "LONG"
            else:
                direction = None
            if direction is None:
                out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_ABSORPTION_AMBIGUOUS_DIRECTION"], gate,
                                            price=price, atr=atr, evidence=ev), regime_name))
            else:
                conf = 0.46 + 0.14 * min(1.0, ab / 0.6) + (0.05 if side in ("bid", "ask") else 0.0)
                out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                           cfg=cfg, reasons=["OF_ABSORPTION_LONG" if direction == "LONG" else "OF_ABSORPTION_SHORT"],
                                           confidence=conf, price=price, atr=atr,
                                           stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                           evidence=ev, gate=gate,
                                           inferred_used=["absorption_proxy", "absorption_event_count", "iceberg_event_count"],
                                           extra_invalidations=["INFERRED_PROXY: absorption is not a confirmed hidden order"]),
                                regime_name))

    # 4. Liquidity sweep and reclaim (INFERRED proxy)
    sid = "of_liquidity_sweep_reclaim"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        sw = _f(features.get("liquidity_sweep_evidence"))
        ev = _evidence(features, spec.required_features, ("range_bps", "volume_z_latest"))
        if sw is None or abs(sw) < sc["sweep_score_min"]:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_NO_SWEEP_EVIDENCE"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            direction = "LONG" if sw > 0 else "SHORT"
            conf = 0.46 + 0.16 * min(1.0, (abs(sw) - 0.4) / 0.6)
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                       cfg=cfg, reasons=["OF_SWEEP_RECLAIM_LONG" if sw > 0 else "OF_SWEEP_REJECT_SHORT"],
                                       confidence=conf, price=price, atr=atr,
                                       stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                       evidence=ev, gate=gate, inferred_used=["liquidity_sweep_evidence"],
                                       extra_invalidations=["INFERRED_PROXY: sweep detection is inferred from OHLC"]),
                            regime_name))

    # 5. VWAP deviation mean reversion
    sid = "of_vwap_mean_reversion"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        dev = _f(features.get("session_vwap_dev_bps"))
        vwap = _f(features.get("session_vwap"))
        ev = _evidence(features, spec.required_features, ("session_vwap", "atr_14_bars"))
        atr_bps = atr / price * 10_000.0
        thr = max(sc["dev_atr_mult"] * atr_bps, sc["min_dev_bps"])
        if dev is None or vwap is None or price <= 0:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_VWAP_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif abs(dev) < thr:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_VWAP_NEAR_FAIR_VALUE"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            direction = "LONG" if dev <= -thr else "SHORT"
            s = 1.0 if direction == "LONG" else -1.0
            stop_dist = max(atr * sc["stop_atr_mult"], price * 0.001)
            target_ok = (vwap > price) if direction == "LONG" else (vwap < price)
            tgt_dist = abs(vwap - price) if target_ok else atr * sc["target_atr_mult"]
            tgt_dist = min(tgt_dist, atr * sc["target_atr_mult"])
            rr = tgt_dist / stop_dist if stop_dist > 0 else 0.0
            if rr < float(cfg.get("min_reward_risk", 1.2)):
                out.append(_finish(_abstain(spec, fused, now_v, cfg,
                                            [f"OF_VWAP_LOW_REWARD_RISK:{rr:.2f}"], gate,
                                            price=price, atr=atr, evidence=ev), regime_name))
            else:
                conf = 0.48 + 0.10 * min(1.0, abs(dev) / (2.0 * thr))
                out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                           cfg=cfg, reasons=["OF_VWAP_REVERSION_LONG" if direction == "LONG" else "OF_VWAP_REVERSION_SHORT"],
                                           confidence=conf, price=price, atr=atr,
                                           stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                           target_price=vwap, evidence=ev, gate=gate), regime_name))

    # 6. Volume-profile acceptance / rejection
    sid = "of_volume_profile_auction"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        pos = features.get("va_position")
        vah, val, poc = _f(features.get("vah")), _f(features.get("val")), _f(features.get("poc"))
        imb = _f(features.get("volume_imbalance"))
        ev = _evidence(features, spec.required_features, ("poc", "volume_acceptance_evidence"))
        if pos is None or imb is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_VP_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif pos == "BELOW_VAL" and imb >= sc["flow_confirm_min"]:
            conf = 0.50 + 0.08 * min(1.0, abs(imb) / 0.4) + 0.04
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="LONG",
                                       cfg=cfg, reasons=["OF_VP_BELOW_VAL_REJECTION_LONG"], confidence=conf,
                                       price=price, atr=atr, stop_mult=sc["stop_atr_mult"],
                                       target_mult=sc["target_atr_mult"], target_price=poc if poc else None,
                                       evidence=ev, gate=gate), regime_name))
        elif pos == "ABOVE_VAH" and imb <= -sc["flow_confirm_min"]:
            conf = 0.50 + 0.08 * min(1.0, abs(imb) / 0.4) + 0.04
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="SHORT",
                                       cfg=cfg, reasons=["OF_VP_ABOVE_VAH_REJECTION_SHORT"], confidence=conf,
                                       price=price, atr=atr, stop_mult=sc["stop_atr_mult"],
                                       target_mult=sc["target_atr_mult"], target_price=poc if poc else None,
                                       evidence=ev, gate=gate), regime_name))
        else:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_VP_INSIDE_OR_NO_REJECTION"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))

    # 7. Order-book imbalance continuation
    sid = "of_obi_continuation"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        obi = _f(features.get("obi_top"))
        wob = _f(features.get("weighted_obi"))
        bp = _f(features.get("book_pressure"))
        crossed = bool(features.get("book_crossed"))
        ev = _evidence(features, spec.required_features, ("obi_multi", "depth_imbalance", "spread_bps", "microprice"))
        if obi is None or wob is None or bp is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["MISSING_OBI_FEATURES"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            direction = None
            if obi >= sc["obi_top_min"] and wob >= sc["weighted_obi_min"] and bp >= sc["book_pressure_min"]:
                direction = "LONG"
            elif obi <= -sc["obi_top_min"] and wob <= -sc["weighted_obi_min"] and bp <= -sc["book_pressure_min"]:
                direction = "SHORT"
            if direction is None:
                out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_OBI_BELOW_THRESHOLD"], gate,
                                            price=price, atr=atr, evidence=ev), regime_name))
            else:
                conf = 0.46 + 0.12 * min(1.0, abs(bp) / 0.5) - (0.05 if crossed else 0.0)
                reasons = ["OF_OBI_CONTINUATION_LONG" if direction == "LONG" else "OF_OBI_CONTINUATION_SHORT"]
                if crossed:
                    reasons.append("OF_OBI_BOOK_CROSSED_PROXY")
                out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                           cfg=cfg, reasons=reasons, confidence=conf, price=price, atr=atr,
                                           stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                           evidence=ev, gate=gate), regime_name))

    # 8. OI and price interaction
    sid = "of_oi_price_interaction"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        oi = _f(features.get("oi_change_pct"))
        fund = _f(features.get("funding_8h_pct"))
        preg = features.get("derivatives_positioning_regime")
        ev = _evidence(features, spec.required_features, ("derivatives_price_change_pct", "basis_bps"))
        if oi is None or fund is None or preg is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_OI_PRICE_NEUTRAL_OR_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif abs(oi) < sc["oi_change_min_pct"] or preg == "NEUTRAL":
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_OI_PRICE_NEUTRAL_OR_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            direction = None
            if preg in ("LONG_BUILDUP", "SHORT_COVERING") and fund < 0.03:
                direction = "LONG"
            elif preg in ("SHORT_BUILDUP", "LONG_UNWINDING") and fund > -0.03:
                direction = "SHORT"
            if direction is None:
                out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_OI_PRICE_FUNDING_VETO"], gate,
                                            price=price, atr=atr, evidence=ev), regime_name))
            else:
                conf = 0.48 + 0.12 * min(1.0, abs(oi) / 0.5)
                out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                           cfg=cfg, reasons=["OF_OI_PRICE_LONG" if direction == "LONG" else "OF_OI_PRICE_SHORT"],
                                           confidence=conf, price=price, atr=atr,
                                           stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                           evidence=ev, gate=gate), regime_name))

    # 9. Funding and basis dislocation
    sid = "of_funding_basis_dislocation"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        fund = _f(features.get("funding_8h_pct"))
        basis = _f(features.get("basis_bps"))
        ev = _evidence(features, spec.required_features, ("spot_perp_divergence", "spot_perp_leader"))
        if fund is None or basis is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_FUNDING_BASIS_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            fx, bx = sc["funding_extreme_pct"], sc["basis_extreme_bps"]
            if fund >= fx or basis >= bx:
                direction, code = "SHORT", "OF_FUNDING_BASIS_SHORT"
            elif fund <= -fx or basis <= -bx:
                direction, code = "LONG", "OF_FUNDING_BASIS_LONG"
            else:
                direction, code = None, "OF_FUNDING_BASIS_NORMAL"
            if direction is None:
                out.append(_finish(_abstain(spec, fused, now_v, cfg, [code], gate,
                                            price=price, atr=atr, evidence=ev), regime_name))
            elif features.get("liquidation_cascade_now") is True:
                out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_FUNDING_BASIS_CASCADE_VETO"], gate,
                                            price=price, atr=atr, evidence=ev), regime_name))
            else:
                mag = max(abs(fund) / max(fx, 1e-9), abs(basis) / max(bx, 1e-9))
                conf = 0.48 + 0.10 * min(1.0, mag / 2.0)
                out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                           cfg=cfg, reasons=[code], confidence=conf, price=price, atr=atr,
                                           stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                           evidence=ev, gate=gate), regime_name))

    # 10. Multi-timeframe trend continuation
    sid = "of_mtf_trend_continuation"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        al = features.get("mtf_alignment")
        ret20 = _f(features.get("price_context_ret_20"))
        ev = _evidence(features, spec.required_features, ("mtf_bull_count", "mtf_bear_count", "mtf_conflict"))
        if al not in ("ALIGNED_BULL", "ALIGNED_BEAR") or ret20 is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_MTF_NOT_ALIGNED"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif al == "ALIGNED_BULL" and ret20 > 0:
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="LONG",
                                       cfg=cfg, reasons=["OF_MTF_CONTINUATION_LONG"], confidence=0.56,
                                       price=price, atr=atr, stop_mult=sc["stop_atr_mult"],
                                       target_mult=sc["target_atr_mult"], evidence=ev, gate=gate), regime_name))
        elif al == "ALIGNED_BEAR" and ret20 < 0:
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="SHORT",
                                       cfg=cfg, reasons=["OF_MTF_CONTINUATION_SHORT"], confidence=0.56,
                                       price=price, atr=atr, stop_mult=sc["stop_atr_mult"],
                                       target_mult=sc["target_atr_mult"], evidence=ev, gate=gate), regime_name))
        else:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_MTF_NOT_ALIGNED"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))

    # 11. Volatility breakout
    sid = "of_volatility_breakout"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        brk = _f(features.get("flow_breakout_direction"))
        vz = _f(features.get("volume_z_latest"))
        vr = _f(features.get("realized_vol_ratio"))
        ev = _evidence(features, spec.required_features, ("prior_range_bps", "range_bps"))
        if brk is None or vz is None or vr is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_VOL_BREAKOUT_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif brk == 0 or vz < sc["volume_z_min"] or vr < sc["vol_ratio_min"]:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_VOL_BREAKOUT_NO_SETUP"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        else:
            direction = "LONG" if brk > 0 else "SHORT"
            conf = 0.48 + 0.10 * min(1.0, vz / 3.0) + 0.04 * min(1.0, (vr - 1.0) / 0.8)
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction=direction,
                                       cfg=cfg, reasons=["OF_VOL_BREAKOUT_LONG" if direction == "LONG" else "OF_VOL_BREAKOUT_SHORT"],
                                       confidence=conf, price=price, atr=atr,
                                       stop_mult=sc["stop_atr_mult"], target_mult=sc["target_atr_mult"],
                                       evidence=ev, gate=gate), regime_name))

    # 12. Cross-venue divergence
    sid = "of_cross_venue_divergence"
    spec, sc, gate, done = _prep(sid)
    if done:
        out.append(_finish(done, regime_name))
    else:
        div = _f(features.get("cross_venue_divergence_bps"))
        lead = features.get("cross_venue_leader_venue")
        lead_prem = _f(features.get("cross_venue_leader_premium_bps"))
        ev = _evidence(features, spec.required_features, ("venue_count", "cross_venue_max_premium_bps",
                                                          "cross_venue_min_premium_bps"))
        thr = sc["divergence_bps_min"]
        if div is None or lead is None or lead_prem is None:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_CROSS_VENUE_MISSING"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif div < thr:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_CROSS_VENUE_CONVERGED"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))
        elif lead_prem >= 0.5 * thr:
            conf = 0.48 + 0.10 * min(1.0, div / (2.0 * thr))
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="LONG",
                                       cfg=cfg, reasons=["OF_CROSS_VENUE_LONG"], confidence=conf,
                                       price=price, atr=atr, stop_mult=sc["stop_atr_mult"],
                                       target_mult=sc["target_atr_mult"], evidence=ev, gate=gate), regime_name))
        elif lead_prem <= -0.5 * thr:
            conf = 0.48 + 0.10 * min(1.0, div / (2.0 * thr))
            out.append(_finish(_signal(spec, fused, now_ms=now_v, status="CANDIDATE", direction="SHORT",
                                       cfg=cfg, reasons=["OF_CROSS_VENUE_SHORT"], confidence=conf,
                                       price=price, atr=atr, stop_mult=sc["stop_atr_mult"],
                                       target_mult=sc["target_atr_mult"], evidence=ev, gate=gate), regime_name))
        else:
            out.append(_finish(_abstain(spec, fused, now_v, cfg, ["OF_CROSS_VENUE_CONVERGED"], gate,
                                        price=price, atr=atr, evidence=ev), regime_name))

    return out


def evaluate_orderflow_council(
    signals: Sequence[dict[str, Any]],
    fused: dict[str, Any],
    regime: dict[str, Any] | str | None,
    *,
    now_ms: int | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate Phase 14.2 candidate signals with the existing Strategy Council."""
    cfg = merge_strategy_config(config)
    now_v = int(now_ms if now_ms is not None else fused.get("generated_at_ms") or 0)
    regime_name = regime.get("regime") if isinstance(regime, dict) else str(regime or "UNKNOWN")
    regime_name = str(regime_name)
    mode = fused.get("data_mode") or "UNAVAILABLE"
    mode_label = fused.get("mode_label") or "UNAVAILABLE DATA"
    dq = fused.get("quality") or {}
    prov = make_provenance(
        venue="ORDERFLOW_MCP", symbol=fused.get("symbol") or "UNKNOWN", market_type="PERP_USDT",
        source="orderflow_signal_council", event_ts_ms=fused.get("as_of_ts_ms"),
        receive_ts_ms=now_v, feature_ts_ms=now_v,
        data_quality="OK" if dq.get("valid_for_signal") else "INSUFFICIENT",
        data_mode=ExecutionMode.PAPER, calc_version=COUNCIL_WRAPPER_VERSION,
    )

    def _base(verdict: str, reasons: list[str], extra: dict[str, Any] | None = None) -> dict[str, Any]:
        out = {
            "verdict": verdict,
            "direction": ("LONG" if verdict == "LONG_CANDIDATE" else
                          ("SHORT" if verdict == "SHORT_CANDIDATE" else "NONE")),
            "council_version": COUNCIL_WRAPPER_VERSION,
            "core_council_version": "council_v4.0",
            "symbol": fused.get("symbol"),
            "regime": regime_name,
            "score": 0.0,
            "confidence": 0.0,
            "confidence_note": "Uncalibrated research confidence; not a guarantee or win probability.",
            "entry": None,
            "stop": None,
            "target": None,
            "reward_risk_estimate": None,
            "expected_net_bps": None,
            "reasons": reasons,
            "explanation_codes": reasons,
            "contradictions": [],
            "correlated_hypotheses": [],
            "active_strategies": 0,
            "accepted_signals": [],
            "rejected_signals": [],
            "quality_gate": {
                "passed": bool(dq.get("valid_for_signal")),
                "score": dq.get("score"), "status": dq.get("status"),
                "warnings": dq.get("warnings") or [],
            },
            "threshold_set_version": cfg.get("version"),
            "signal_expiry_ms": None,
            "research_only": True,
            "live_authorized": "UNREACHABLE",
            "order_execution": False,
            "data_mode": mode,
            "mode_label": mode_label,
            "provenance": prov,
        }
        if extra:
            out.update(extra)
        return out

    norm = [dict(s) for s in (signals or [])]
    if not fused or not fused.get("ok") or not dq.get("valid_for_signal"):
        return _base("INSUFFICIENT_DATA", ["DATA_QUALITY_GATE_FAILED"] + list(dq.get("warnings") or []),
                     {"rejected_signals": [{"strategy_id": s.get("strategy_id"), "status": s.get("status"),
                                            "reasons": s.get("reason_codes") or []} for s in norm]})

    candidates = [s for s in norm if s.get("status") == "CANDIDATE" and s.get("direction") in ("LONG", "SHORT")]
    longs = [s for s in candidates if s["direction"] == "LONG"]
    shorts = [s for s in candidates if s["direction"] == "SHORT"]
    contradictions: list[dict[str, Any]] = []
    if longs and shorts:
        contradictions.append({
            "code": "CONTRADICTORY_STRATEGY_SIGNALS",
            "long_strategies": sorted(s["strategy_id"] for s in longs),
            "short_strategies": sorted(s["strategy_id"] for s in shorts),
            "note": "Opposite directions detected. Both sides are kept separate and the council cannot force a trade.",
        })
    # Correlated hypothesis clusters among active candidates (council applies redundancy discount).
    clusters: dict[str, list[str]] = {}
    for s in candidates:
        cl = STRATEGY_CLUSTERS.get(s["strategy_id"])
        if cl:
            clusters.setdefault(cl, []).append(s["strategy_id"])
    correlated = [{"cluster": cl, "strategies": sorted(ids), "note": "Correlated hypotheses; council discounts redundant weight."}
                  for cl, ids in sorted(clusters.items()) if len(ids) >= 2]

    if not candidates:
        rejected = []
        for s in norm:
            rejected.append({"strategy_id": s.get("strategy_id"), "status": s.get("status"),
                             "direction": s.get("direction"), "reasons": s.get("reason_codes") or []})
        verdict = ("INSUFFICIENT_DATA" if all(s.get("status") == "REJECTED_BY_QUALITY" for s in norm) and norm
                   else "NO_TRADE")
        return _base(verdict, ["NO_CANDIDATE_SIGNALS"], {
            "rejected_signals": rejected, "contradictions": contradictions,
            "correlated_hypotheses": correlated,
        })

    ccfg = cfg.get("council") or {}
    council_input = []
    for s in candidates:
        council_input.append({
            "strategy_id": s["strategy_id"], "version": s.get("version"), "symbol": s.get("symbol"),
            "signal": s["direction"], "score": float(s.get("score") or 0.0),
            "confidence": float(s.get("confidence_score") or 0.0),
            "entry": s.get("entry"), "stop": s.get("stop"), "target": s.get("target"),
            "expected_net_bps": s.get("expected_net_bps"),
            "expected_cost_bps_rt": float(cfg.get("cost_bps_rt", 14.0)),
            "reasons": s.get("reason_codes") or [], "evidence": s.get("feature_evidence") or {},
            "provenance": s.get("provenance") or {},
        })
    latest_age = dq.get("latest_event_age_ms")
    max_age = int((cfg.get("quality") or {}).get("max_age_ms", 30_000)) * 2
    core = evaluate_strategy_council(
        council_input, regime=regime_name, data_quality="OK", data_age_ms=latest_age,
        max_age_ms=max_age, signal_correlations=CLUSTER_CORRELATIONS,
        min_score=float(ccfg.get("min_score", 0.20)),
        min_confidence=float(ccfg.get("min_confidence", 0.48)),
        min_expected_net_bps=float(ccfg.get("min_expected_net_bps", 0.0)),
        max_oppose_ratio=float(ccfg.get("max_oppose_ratio", 0.55)),
        symbol=fused.get("symbol") or "UNKNOWN", venue="ORDERFLOW_MCP",
        data_mode=ExecutionMode.PAPER, as_of_ts_ms=now_v,
    )
    verdict = core.get("verdict") or "NO_TRADE"
    direction = ("LONG" if verdict == "LONG_CANDIDATE" else
                 ("SHORT" if verdict == "SHORT_CANDIDATE" else ""))
    accepted_ids = set()
    if verdict in ("LONG_CANDIDATE", "SHORT_CANDIDATE"):
        accepted_ids = {s["strategy_id"] for s in candidates if s["direction"] == direction}

    accepted = []
    rejected = []
    for s in norm:
        sid = s.get("strategy_id")
        if sid in accepted_ids:
            accepted.append({
                "strategy_id": sid, "direction": s.get("direction"), "confidence": s.get("confidence_score"),
                "reward_risk_estimate": s.get("reward_risk_estimate"),
                "expected_net_bps": s.get("expected_net_bps"),
                "reason_codes": s.get("reason_codes"), "feature_evidence": s.get("feature_evidence"),
            })
        else:
            why: list[str] = []
            if s.get("status") == "REJECTED_BY_QUALITY":
                why = ["DATA_QUALITY_GATE_FAILED"] + list((s.get("data_quality") or {}).get("gate_reasons") or [])
            elif s.get("status") == "ABSTAIN":
                why = list(s.get("reason_codes") or ["ABSTAIN"])
            elif s.get("status") == "CANDIDATE" and verdict in ("LONG_CANDIDATE", "SHORT_CANDIDATE"):
                if s.get("direction") != direction:
                    why = ["OPPOSES_COUNCIL_DIRECTION"]
                else:
                    why = ["SOLO_OR_WEIGHTED_BELOW_COUNCIL_THRESHOLD"] + list(core.get("reasons") or [])
            else:
                why = list(core.get("reasons") or ["COUNCIL_NO_TRADE"])
            rejected.append({"strategy_id": sid, "status": s.get("status"), "direction": s.get("direction"),
                             "reasons": sorted(set(why))})

    rr_vals = [a["reward_risk_estimate"] for a in accepted if a.get("reward_risk_estimate") is not None]
    expiry = None
    if accepted:
        acc_sigs = [s for s in norm if s.get("strategy_id") in accepted_ids and s.get("direction") == direction]
        if acc_sigs:
            expiry = min(int(s.get("signal_expiry_ms") or 0) for s in acc_sigs) or None
    return _base(verdict, list(core.get("reasons") or []), {
        "score": core.get("score"), "confidence": core.get("confidence"),
        "entry": core.get("entry"), "stop": core.get("stop"), "target": core.get("target"),
        "reward_risk_estimate": round(min(rr_vals), 4) if rr_vals else None,
        "expected_net_bps": core.get("expected_net_bps"),
        "expected_adverse_excursion_bps": core.get("expected_adverse_excursion_bps"),
        "active_strategies": len(candidates),
        "accepted_signals": accepted,
        "rejected_signals": rejected,
        "contradictions": contradictions,
        "correlated_hypotheses": correlated,
        "signal_expiry_ms": expiry,
        "weights": core.get("weights"),
        "council_detail": core,
    })


def evaluate_research_pipeline(
    fused: dict[str, Any],
    regime: dict[str, Any] | str | None = None,
    *,
    now_ms: int | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Convenience: strategies + council + expiry/expiration annotations."""
    cfg = merge_strategy_config(config)
    now_v = int(now_ms if now_ms is not None else fused.get("generated_at_ms") or 0)
    if regime is None:
        from .regime import classify_orderflow_regime
        regime = classify_orderflow_regime(
            fused.get("features") or {},
            quality_score=(fused.get("quality") or {}).get("score"),
            data_quality=(fused.get("quality") or {}).get("status"),
            symbol=fused.get("symbol") or "UNKNOWN",
            as_of_ts_ms=fused.get("as_of_ts_ms"),
        )
    signals = evaluate_orderflow_strategies(fused, regime, config=cfg, now_ms=now_v)
    council = evaluate_orderflow_council(signals, fused, regime, now_ms=now_v, config=cfg)
    return {"signals": signals, "council": council, "regime": regime,
            "threshold_set_version": cfg.get("version"), "engine_version": STRATEGY_ENGINE_VERSION}


def signal_is_expired(signal: dict[str, Any], now_ms: int) -> bool:
    exp = signal.get("signal_expiry_ms")
    return exp is not None and int(now_ms) > int(exp)
