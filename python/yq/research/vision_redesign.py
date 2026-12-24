"""Phase 14.6 — multi-timeframe (15m / 1h) order-flow edge redesign (v2).

Versioned v2 research hypotheses built on the Phase 14.5 Binance Vision archive.
Leaves Phase 14.5 v1 code and reports untouched.

Changes vs v1 (all fixed a priori from the Phase 14.5 loss diagnosis, never
tuned on the final holdout):
  1. Regime calibration: ``DERIVATIVES_DRIVEN`` requires a genuine derivative
     dislocation (|OI change| >= 0.5% OR |funding 8h| >= 0.03% OR fresh basis
     >= 10 bps). Stale funding-time mark prices are NOT used as a live basis;
     ``basis_bps`` is None when no fresh mark price exists in the archive.
  2. Multi-horizon: evaluates 15m and 1h bars resampled causally from 5m.
  3. Wider structural stops (1.8-2.5x ATR) and targets (3.0-4.4x ATR), min R:R
     >= 1.5, longer holding horizons (180-360 min on 15m, 360-720 min on 1h).
  4. Anti-overtrading: OI threshold >= 0.5%, per-strategy entry cooldown and a
     higher-timeframe trend alignment filter for trend-family strategies.
  5. Taker (market) vs maker (limit, next-bar touch fill) execution across the
     4-tier DEFAULT_COST_GRID.
  6. Chronological 70/30 split: first 70% for purged walk-forward (4 folds,
     purge=6, embargo=6); final 30% is an untouched holdout.

Safety: LIVE_AUTHORIZED = UNREACHABLE; offline research only, no orders.
"""
from __future__ import annotations

import bisect
import copy
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from yq import paths
from yq.data.binance_vision import VISION_ROOT, load_vision_bars
from yq.research.orderflow_backtest import (
    DEFAULT_COST_GRID,
    STRATEGY_IDS,
    OrderFlowExecutionConfig,
    make_walk_forward_folds,
    orderflow_cost_sensitivity,
    run_baseline_backtest,
    simulate_orderflow_signals,
)
from yq.research.orderflow_strategies import (
    DEFAULT_STRATEGY_CONFIG,
    evaluate_orderflow_strategies,
    merge_strategy_config,
)
from yq.research.regime import classify_orderflow_regime
from yq.research.vision_resampler import RESAMPLER_VERSION, resample_orderflow_bars
from yq.research.vision_walkforward import (
    UNAVAILABLE_IN_VISION_ARCHIVE,
    UNAVAILABLE_STRATEGY_IDS,
    extract_cost_grid_rows,
)

REDESIGN_VERSION = "vision_edge_redesign_v2"
V2_REGIME_VERSION = "regime_v2_calibrated_phase14_6"
V2_CONFIG_VERSION = "of_thresholds_2026-12-24_v2"
V2_MIN_REWARD_RISK = 1.5

# Fixed v2 derivative dislocation thresholds (same values used by the regime
# engine's own "high" thresholds; applied explicitly here).
V2_DERIVATIVE_THRESHOLDS: dict[str, float] = {
    "oi_change_pct": 0.50,
    "funding_8h_pct": 0.03,
    "basis_bps": 10.0,
}

# strategy_id -> (stop_atr_mult, target_atr_mult, time_exit_min_15m, time_exit_min_1h)
V2_STOP_TARGET: dict[str, tuple[float, float, int, int]] = {
    "of_momentum_continuation": (2.0, 3.4, 240, 480),
    "of_cvd_price_divergence": (2.0, 3.2, 240, 480),
    "of_absorption_reversal": (1.8, 3.0, 180, 360),
    "of_liquidity_sweep_reclaim": (1.8, 3.2, 240, 480),
    "of_vwap_mean_reversion": (1.8, 3.0, 180, 360),
    "of_volume_profile_auction": (1.8, 3.0, 240, 480),
    "of_obi_continuation": (2.0, 3.2, 240, 480),
    "of_oi_price_interaction": (2.5, 4.0, 360, 720),
    "of_funding_basis_dislocation": (2.0, 3.2, 360, 720),
    "of_mtf_trend_continuation": (2.2, 3.6, 360, 720),
    "of_volatility_breakout": (2.4, 4.4, 240, 480),
    "of_cross_venue_divergence": (2.0, 3.2, 240, 480),
}

V2_STRATEGY_THRESHOLDS: dict[str, dict[str, Any]] = {
    "of_momentum_continuation": {
        "flow_imbalance_min": 0.15, "orderflow_momentum_min": 0.10, "vwap_dev_min_bps": 0.0,
    },
    "of_cvd_price_divergence": {},
    "of_absorption_reversal": {"absorption_proxy_min": 0.35, "flow_min": 0.10},
    "of_liquidity_sweep_reclaim": {"sweep_score_min": 0.35},
    "of_vwap_mean_reversion": {"dev_atr_mult": 2.2, "min_dev_bps": 10.0},
    "of_volume_profile_auction": {"flow_confirm_min": 0.15},
    "of_obi_continuation": {"obi_top_min": 0.20, "weighted_obi_min": 0.12, "book_pressure_min": 0.16},
    "of_oi_price_interaction": {"oi_change_min_pct": 0.50},
    "of_funding_basis_dislocation": {"funding_extreme_pct": 0.03, "basis_extreme_bps": 8.0},
    "of_mtf_trend_continuation": {},
    "of_volatility_breakout": {"volume_z_min": 1.5, "vol_ratio_min": 1.30},
    "of_cross_venue_divergence": {"divergence_bps_min": 10.0},
}

# Trend-family strategies that must align with the closed higher-timeframe trend.
V2_TREND_STRATEGIES: tuple[str, ...] = (
    "of_momentum_continuation",
    "of_mtf_trend_continuation",
    "of_volatility_breakout",
    "of_oi_price_interaction",
)

V2_COOLDOWN_MINUTES: dict[int, int] = {15: 240, 60: 360}
HTF_FOR_INTERVAL: dict[int, int] = {15: 60, 60: 240}
BASELINE_NAMES: tuple[str, ...] = ("buy_and_hold", "flat", "momentum", "mean_reversion", "random_entry")


# ----------------------------------------------------------------- helpers
def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _atr(bars: Sequence[dict[str, Any]], end_i: int, period: int = 14) -> float:
    start = max(1, end_i - period + 1)
    trs: list[float] = []
    for k in range(start, end_i + 1):
        h = float(bars[k]["high"])
        l = float(bars[k]["low"])
        pc = float(bars[k - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if not trs:
        b = bars[end_i]
        return max(1e-8, float(b["high"]) - float(b["low"]))
    return max(1e-8, _mean(trs))


def _latest_asof(records: Sequence[dict[str, Any]], ts_list: Sequence[int], ts_ms: int) -> dict[str, Any] | None:
    if not records:
        return None
    idx = bisect.bisect_right(ts_list, ts_ms) - 1
    return records[idx] if idx >= 0 else None


def _fmt_tf(interval_minutes: int) -> str:
    return "1h" if int(interval_minutes) == 60 else f"{int(interval_minutes)}m"


# ----------------------------------------------------------- v2 configuration
def build_v2_config(interval_minutes: int) -> dict[str, Any]:
    """Return the versioned v2 strategy configuration for one timeframe."""
    tm = int(interval_minutes)
    cfg = copy.deepcopy(DEFAULT_STRATEGY_CONFIG)
    cfg["version"] = f"{V2_CONFIG_VERSION}_{_fmt_tf(tm)}"
    cfg["min_reward_risk"] = V2_MIN_REWARD_RISK
    cfg["max_confidence"] = 0.85
    cfg["cost_bps_rt"] = 14.0
    cfg["signal_max_age_ms"] = 120_000
    cfg["v2_interval_minutes"] = tm
    cfg["v2_htf_interval_minutes"] = HTF_FOR_INTERVAL.get(tm, tm * 4)
    cfg["v2_cooldown_minutes"] = V2_COOLDOWN_MINUTES.get(tm, 240)
    for sid, (stop_mult, target_mult, t15, t60) in V2_STOP_TARGET.items():
        sc = cfg.setdefault(sid, {})
        sc["stop_atr_mult"] = float(stop_mult)
        sc["target_atr_mult"] = float(target_mult)
        sc["time_exit_minutes"] = int(t15 if tm <= 15 else t60)
        sc["max_signal_age_ms"] = 120_000
        sc.update(V2_STRATEGY_THRESHOLDS.get(sid, {}))
    return merge_strategy_config(cfg)


# --------------------------------------------------------- v2 PIT snapshot
def build_pit_fused_snapshot_v2(
    symbol: str,
    bars: Sequence[dict[str, Any]],
    bar_idx: int,
    *,
    interval_minutes: int = 15,
    metrics: Sequence[dict[str, Any]] = (),
    metrics_ts: Sequence[int] = (),
    funding: Sequence[dict[str, Any]] = (),
    funding_ts: Sequence[int] = (),
    premium_index: Sequence[dict[str, Any]] = (),
    premium_index_ts: Sequence[int] = (),
) -> dict[str, Any]:
    """Strictly causal PIT feature snapshot on resampled order-flow bars."""
    tm = int(interval_minutes)
    b = bars[bar_idx]
    ts_ms = int(b.get("close_time") or b["open_time"])
    close = float(b["close"])
    high = float(b["high"])
    low = float(b["low"])
    vol = float(b.get("volume") or 0.0)
    atr_val = _atr(bars, bar_idx, period=14)
    atr_pct = (atr_val / close * 100.0) if close > 0 else 0.0

    bars_per_day = max(6, int(round(1440.0 / tm)))
    div_lookback_bars = max(2, int(round(30.0 / tm)))

    # --- 1. flow_series (causal windows scaled to timeframe) ---
    vol_imb = float(b.get("volume_imbalance") or 0.0)
    win_start = max(0, bar_idx - 5)
    of_momentum = _mean([float(bars[k].get("volume_imbalance") or 0.0)
                         for k in range(win_start, bar_idx + 1)])

    sess_start = max(0, bar_idx - (bars_per_day - 1))
    sum_qv = sum(
        float(bars[k].get("quote_volume") or (float(bars[k]["close"]) * float(bars[k].get("volume") or 0.0)))
        for k in range(sess_start, bar_idx + 1)
    )
    sum_v = sum(float(bars[k].get("volume") or 0.0) for k in range(sess_start, bar_idx + 1))
    session_vwap = (sum_qv / sum_v) if sum_v > 0 else float(b.get("vwap") or close)
    vwap_dev_bps = ((close - session_vwap) / session_vwap * 10_000.0) if session_vwap > 0 else 0.0

    div_idx = max(0, bar_idx - div_lookback_bars)
    p_chg = close - float(bars[div_idx]["close"])
    cvd_chg = float(b.get("cvd") or 0.0) - float(bars[div_idx].get("cvd") or 0.0)
    if p_chg < -0.25 * atr_val and cvd_chg > 0:
        delta_div = 1.0
    elif p_chg > 0.25 * atr_val and cvd_chg < 0:
        delta_div = -1.0
    else:
        delta_div = 0.0

    cvd_win = [float(bars[k].get("delta") or 0.0) for k in range(div_idx, bar_idx + 1)]
    vol_win = sum(float(bars[k].get("volume") or 0.0) for k in range(div_idx, bar_idx + 1))
    cvd_slope_norm = (sum(cvd_win) / vol_win) if vol_win > 0 else 0.0
    absorption_proxy = float(b.get("absorption_score") or 0.0)

    sweep_ev = 0.0
    breakout_dir = 0.0
    vol_z = 0.0
    vol_ratio = 1.0
    if bar_idx >= 20:
        prior_low = min(float(bars[k]["low"]) for k in range(bar_idx - 20, bar_idx))
        prior_high = max(float(bars[k]["high"]) for k in range(bar_idx - 20, bar_idx))
        if low < prior_low and close > prior_low:
            sweep_ev = min(1.0, 0.55 + 0.45 * min(1.0, (close - low) / max(1e-8, atr_val)))
        elif high > prior_high and close < prior_high:
            sweep_ev = -min(1.0, 0.55 + 0.45 * min(1.0, (high - close) / max(1e-8, atr_val)))
        if close > prior_high:
            breakout_dir = 1.0
        elif close < prior_low:
            breakout_dir = -1.0
        p_vols = [float(bars[k].get("volume") or 0.0) for k in range(bar_idx - 20, bar_idx)]
        m_v, s_v = _mean(p_vols), _std(p_vols)
        vol_z = ((vol - m_v) / s_v) if s_v > 0 else 0.0
        rets_20 = [
            math.log(float(bars[k]["close"]) / max(1e-9, float(bars[k - 1]["close"])))
            for k in range(bar_idx - 19, bar_idx + 1)
        ]
        s_short = _std(rets_20[-6:])
        s_long = _std(rets_20)
        vol_ratio = (s_short / s_long) if s_long > 0 else 1.0

    # --- 2. volume profile (rolling 24-bar causal window) ---
    vp_start = max(0, bar_idx - 23)
    vp_bars = bars[vp_start: bar_idx + 1]
    vp_poc = max(vp_bars, key=lambda x: float(x.get("volume") or 0.0))
    poc_price = float(vp_poc.get("poc_price") or vp_poc["close"])
    vah = max(float(x.get("vah") or x["high"]) for x in vp_bars)
    val = min(float(x.get("val") or x["low"]) for x in vp_bars)
    vp_prices = sorted(float(x.get("poc_price") or x["close"]) for x in vp_bars)
    if len(vp_prices) >= 5:
        val = vp_prices[max(0, int(0.15 * (len(vp_prices) - 1)))]
        vah = vp_prices[min(len(vp_prices) - 1, int(0.85 * (len(vp_prices) - 1)))]
    dist_val_bps = ((close - val) / val * 10_000.0) if val > 0 else 0.0
    dist_vah_bps = ((close - vah) / vah * 10_000.0) if vah > 0 else 0.0
    if close < val:
        va_pos = "BELOW_VAL"
    elif close > vah:
        va_pos = "ABOVE_VAH"
    else:
        va_pos = "INSIDE_VA"

    # --- 3. price context / MTF alignment (3, 12, 48 bars) ---
    ret_20 = ((close / float(bars[max(0, bar_idx - 20)]["close"])) - 1.0) if bar_idx >= 20 else 0.0
    ret_3 = ((close / float(bars[max(0, bar_idx - 3)]["close"])) - 1.0) if bar_idx >= 3 else 0.0
    ret_12 = ((close / float(bars[max(0, bar_idx - 12)]["close"])) - 1.0) if bar_idx >= 12 else 0.0
    ret_48 = ((close / float(bars[max(0, bar_idx - 48)]["close"])) - 1.0) if bar_idx >= 48 else 0.0
    if ret_3 > 0 and ret_12 > 0 and ret_48 > 0:
        mtf_align = "ALIGNED_BULL"
    elif ret_3 < 0 and ret_12 < 0 and ret_48 < 0:
        mtf_align = "ALIGNED_BEAR"
    else:
        mtf_align = "CONFLICTING"

    available_groups = ["flow_series", "volume_profile", "price_context"]
    features: dict[str, Any] = {
        "reference_price": close,
        "atr_14_bars": atr_val,
        "atr_proxy": atr_val,
        "volume_imbalance": vol_imb,
        "orderflow_momentum": of_momentum,
        "session_vwap": session_vwap,
        "session_vwap_dev_bps": vwap_dev_bps,
        "delta_divergence": delta_div,
        "cvd_slope_norm": cvd_slope_norm,
        "absorption_proxy": absorption_proxy,
        "liquidity_sweep_evidence": sweep_ev,
        "flow_breakout_direction": breakout_dir,
        "volume_z_latest": vol_z,
        "realized_vol_ratio": vol_ratio,
        "poc": poc_price,
        "vah": vah,
        "val": val,
        "distance_from_val_bps": dist_val_bps,
        "distance_from_vah_bps": dist_vah_bps,
        "va_position": va_pos,
        "mtf_alignment": mtf_align,
        "price_context_ret_20": ret_20,
        "price_context_atr_pct": atr_pct,
        "obi_top": None,
        "weighted_obi": None,
        "book_pressure": None,
        "cross_venue_divergence_bps": None,
        "cross_venue_leader_venue": None,
        "cross_venue_leader_premium_bps": None,
    }

    # --- 4. derivatives (OI + funding); stale mark price is NOT used as basis ---
    m_now = _latest_asof(metrics, metrics_ts, ts_ms)
    m_prev = _latest_asof(metrics, metrics_ts, ts_ms - 1_800_000)
    f_now = _latest_asof(funding, funding_ts, ts_ms)
    basis_note = "UNAVAILABLE_NO_FRESH_MARK_PRICE"
    if m_now is not None and f_now is not None:
        oi_now = float(m_now.get("open_interest") or 0.0)
        oi_prev = float(m_prev.get("open_interest") or 0.0) if m_prev else 0.0
        oi_chg_pct = ((oi_now - oi_prev) / oi_prev * 100.0) if oi_prev > 0 else 0.0
        fund_8h_pct = float(f_now.get("funding_rate") or 0.0) * 100.0
        # v2 calibration: only extreme OI (>=0.5%) sets a positioning regime.
        thr = V2_DERIVATIVE_THRESHOLDS["oi_change_pct"]
        if p_chg > 0 and oi_chg_pct >= thr:
            pos_reg = "LONG_BUILDUP"
        elif p_chg < 0 and oi_chg_pct >= thr:
            pos_reg = "SHORT_BUILDUP"
        elif p_chg > 0 and oi_chg_pct <= -thr:
            pos_reg = "SHORT_COVERING"
        elif p_chg < 0 and oi_chg_pct <= -thr:
            pos_reg = "LONG_UNWINDING"
        else:
            pos_reg = "NEUTRAL"
        features["oi_change_pct"] = oi_chg_pct
        features["funding_8h_pct"] = fund_8h_pct
        features["derivatives_positioning_regime"] = pos_reg
        mp = _num(f_now.get("mark_price"))
        f_age_ms = ts_ms - int(f_now.get("event_ts_ms") or 0)
        basis_bps: float | None = None
        if mp is not None and mp > 0 and 0 <= f_age_ms <= 300_000:
            basis_bps = round((close - mp) / mp * 10_000.0, 6)
            basis_note = "FRESH_FUNDING_MARK_PRICE"
        elif mp is not None and mp > 0:
            basis_note = f"STALE_FUNDING_MARK_IGNORED_AGE_MS_{f_age_ms}"
        features["basis_bps"] = basis_bps
        features["basis_fresh"] = basis_bps is not None
        available_groups.append("derivatives")

    # Premium-index basis (5m) takes precedence when fresh; funding mark price is
    # intentionally not used as a live basis when it is stale.
    p_now = _latest_asof(premium_index, premium_index_ts, ts_ms)
    premium_basis: float | None = None
    premium_age: int | None = None
    if p_now is not None:
        premium_basis = _num(p_now.get("basis_bps"))
        if premium_basis is None:
            pc = _num(p_now.get("close"))
            if pc is not None:
                premium_basis = pc * 10000.0
        pts = int(p_now.get("close_time") or p_now.get("open_time") or 0)
        premium_age = (ts_ms - pts) if pts else None
    if premium_basis is not None and premium_age is not None and 0 <= premium_age <= 300_000:
        features["basis_bps"] = round(premium_basis, 6)
        features["basis_fresh"] = True
        basis_note = "PREMIUM_INDEX_5M"
    elif premium_basis is not None and not features.get("basis_fresh"):
        basis_note = f"STALE_PREMIUM_INDEX_IGNORED_AGE_MS_{premium_age}"

    features.setdefault("basis_bps", None)
    features.setdefault("basis_fresh", False)

    group_meta = {
        g: {"available": True, "age_ms": 0, "stale": False, "quality_status": "OK", "source": "binance_vision"}
        for g in available_groups
    }
    for ug in UNAVAILABLE_IN_VISION_ARCHIVE:
        group_meta[ug] = {
            "available": False, "age_ms": None, "stale": True,
            "quality_status": "UNAVAILABLE", "source": "UNAVAILABLE_IN_VISION_ARCHIVE",
        }

    feature_group = {
        "volume_imbalance": "flow_series", "orderflow_momentum": "flow_series",
        "session_vwap": "flow_series", "session_vwap_dev_bps": "flow_series",
        "delta_divergence": "flow_series", "cvd_slope_norm": "flow_series",
        "absorption_proxy": "flow_series", "liquidity_sweep_evidence": "flow_series",
        "flow_breakout_direction": "flow_series", "volume_z_latest": "flow_series",
        "realized_vol_ratio": "flow_series",
        "poc": "volume_profile", "vah": "volume_profile", "val": "volume_profile",
        "distance_from_val_bps": "volume_profile", "distance_from_vah_bps": "volume_profile",
        "va_position": "volume_profile",
        "mtf_alignment": "price_context", "price_context_ret_20": "price_context",
        "price_context_atr_pct": "price_context",
        "oi_change_pct": "derivatives", "funding_8h_pct": "derivatives",
        "derivatives_positioning_regime": "derivatives", "basis_bps": "derivatives",
        "obi_top": "orderbook", "weighted_obi": "orderbook", "book_pressure": "orderbook",
        "cross_venue_divergence_bps": "venue_comparison",
        "cross_venue_leader_venue": "venue_comparison",
        "cross_venue_leader_premium_bps": "venue_comparison",
    }

    return {
        "ok": True,
        "symbol": symbol.upper(),
        "generated_at_ms": ts_ms,
        "reference_price": close,
        "interval_minutes": tm,
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "features": features,
        "feature_group": feature_group,
        "group_meta": group_meta,
        "group_status": group_meta,
        "available_groups": available_groups,
        "unavailable_groups": list(UNAVAILABLE_IN_VISION_ARCHIVE),
        "quality": {
            "status": "OK",
            "score": 0.85,
            "latest_event_age_ms": 0,
            "available_groups": len(available_groups),
            "coverage_pct": round(
                len(available_groups) / (len(available_groups) + len(UNAVAILABLE_IN_VISION_ARCHIVE)) * 100.0, 2
            ),
        },
        "provenance": {
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_aggtrades_resampled+metrics+funding",
            "resampler_version": RESAMPLER_VERSION,
            "basis_note": basis_note,
            "live_authorized": "UNREACHABLE",
        },
    }


# ------------------------------------------------------------- v2 regime
def classify_orderflow_regime_v2(
    features: Mapping[str, Any] | None,
    *,
    quality_score: float | None = None,
    symbol: str = "BTCUSDT",
    thresholds: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Calibrated regime classifier: derivatives mask nothing unless extreme."""
    f = dict(features or {})
    t = {**V2_DERIVATIVE_THRESHOLDS, **dict(thresholds or {})}
    oi = _num(f.get("oi_change_pct"))
    fund = _num(f.get("funding_8h_pct"))
    basis = _num(f.get("basis_bps")) if f.get("basis_fresh", f.get("basis_bps") is not None) else None
    flags: list[str] = []
    if oi is not None and abs(oi) >= t["oi_change_pct"]:
        flags.append("OI_CHANGE_EXTREME")
    if fund is not None and abs(fund) >= t["funding_8h_pct"]:
        flags.append("FUNDING_EXTREME")
    if basis is not None and abs(basis) >= t["basis_bps"]:
        flags.append("BASIS_DISLOCATION")
    deriv_extreme = bool(flags)

    # Disable the base classifier's derivative triggers; decide them explicitly.
    disabled = {
        "oi_change_pct_high": 1e9,
        "funding_8h_pct_high": 1e9,
        "basis_bps_high": 1e9,
        "liq_imbalance_high": 1e9,
    }
    base = classify_orderflow_regime(f, quality_score=quality_score, symbol=symbol, thresholds=disabled)
    base_label = str(base.get("regime") or "UNKNOWN")
    out = dict(base)
    out["regime_version"] = V2_REGIME_VERSION
    out["calibration"] = {
        "derivative_thresholds": dict(t),
        "derivative_flags": flags,
        "derivatives_extreme": deriv_extreme,
        "base_regime": base_label,
        "stale_basis_ignored": f.get("basis_fresh") is False,
    }
    if deriv_extreme and base_label not in ("UNKNOWN", "UNCERTAIN", "LIQUIDITY_DRIVEN"):
        out["regime"] = "DERIVATIVES_DRIVEN"
        out["extended_regime"] = "DERIVATIVES_DRIVEN"
        out["explanation_codes"] = ["DERIVATIVES_EXTREME_CALIBRATED"] + flags
    else:
        out["explanation_codes"] = list(base.get("explanation_codes") or []) + ["DERIVATIVES_GATE_APPLIED"]
    return out


# --------------------------------------------------------- HTF trend filter
def htf_trend_series(
    base_bars: Sequence[dict[str, Any]],
    htf_bars: Sequence[dict[str, Any]],
    *,
    sma_period: int = 12,
) -> list[str]:
    """Causal closed-HTF trend per base bar ('BULL' | 'BEAR' | 'NEUTRAL')."""
    if not base_bars or not htf_bars:
        return ["NEUTRAL"] * len(base_bars)
    ordered = sorted(htf_bars, key=lambda b: int(b["open_time"]))
    closes: list[float] = []
    htf_times: list[int] = []
    htf_trends: list[str] = []
    for j, b in enumerate(ordered):
        c = float(b["close"])
        closes.append(c)
        trend = "NEUTRAL"
        if j + 1 >= sma_period:
            sma = _mean(closes[-sma_period:])
            if sma > 0 and c > sma * 1.0002:
                trend = "BULL"
            elif sma > 0 and c < sma * 0.9998:
                trend = "BEAR"
        htf_times.append(int(b.get("close_time") or b["open_time"]))
        htf_trends.append(trend)
    out: list[str] = []
    for b in base_bars:
        ts = int(b.get("close_time") or b["open_time"])
        idx = bisect.bisect_right(htf_times, ts) - 1  # only HTF bars already closed
        out.append(htf_trends[idx] if idx >= 0 else "NEUTRAL")
    return out


# ----------------------------------------------------------- signal generation
def generate_symbol_signals_v2(
    symbol: str,
    bars: Sequence[dict[str, Any]],
    *,
    interval_minutes: int = 15,
    metrics: Sequence[dict[str, Any]] = (),
    funding: Sequence[dict[str, Any]] = (),
    premium_index: Sequence[dict[str, Any]] = (),
    warmup_bars: int = 50,
    htf_trend: Sequence[str] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate strictly causal v2 signals for one symbol on one timeframe."""
    sym = symbol.upper()
    tm = int(interval_minutes)
    cfg = dict(config) if config is not None else build_v2_config(tm)
    cooldown_min = float(cfg.get("v2_cooldown_minutes", V2_COOLDOWN_MINUTES.get(tm, 240)))
    cooldown_bars = max(1, int(round(cooldown_min / tm)))
    metrics_sorted = sorted(metrics, key=lambda m: int(m.get("event_ts_ms") or 0))
    funding_sorted = sorted(funding, key=lambda f: int(f.get("event_ts_ms") or 0))
    premium_sorted = sorted(premium_index, key=lambda p: int(p.get("close_time") or p.get("open_time") or 0))
    metrics_ts = [int(m.get("event_ts_ms") or 0) for m in metrics_sorted]
    funding_ts = [int(f.get("event_ts_ms") or 0) for f in funding_sorted]
    premium_ts = [int(p.get("close_time") or p.get("open_time") or 0) for p in premium_sorted]

    signals_by_strategy: dict[str, list[dict[str, Any]]] = {sid: [] for sid in STRATEGY_IDS}
    status_counts: dict[str, dict[str, int]] = {sid: {} for sid in STRATEGY_IDS}
    regime_counts: dict[str, int] = {}
    last_kept_bar: dict[str, int] = {}
    htf_blocked = 0
    cooldown_blocked = 0

    for i in range(max(0, warmup_bars), len(bars)):
        fused = build_pit_fused_snapshot_v2(
            sym, bars, i, interval_minutes=tm,
            metrics=metrics_sorted, metrics_ts=metrics_ts,
            funding=funding_sorted, funding_ts=funding_ts,
            premium_index=premium_sorted, premium_index_ts=premium_ts,
        )
        reg = classify_orderflow_regime_v2(
            fused["features"], quality_score=fused["quality"]["score"], symbol=sym,
        )
        rname = str(reg.get("regime") or "UNKNOWN")
        regime_counts[rname] = regime_counts.get(rname, 0) + 1
        current_htf = htf_trend[i] if htf_trend is not None and i < len(htf_trend) else "NEUTRAL"
        sigs = evaluate_orderflow_strategies(fused, reg, config=cfg, now_ms=fused["generated_at_ms"])
        for sig in sigs:
            sid = str(sig.get("strategy_id") or "")
            if sid not in signals_by_strategy:
                continue
            st = str(sig.get("status") or "UNKNOWN")
            sc = status_counts[sid]
            sc[st] = sc.get(st, 0) + 1
            if st != "CANDIDATE" or sig.get("direction") not in ("LONG", "SHORT"):
                continue
            direction = str(sig["direction"])
            if sid in V2_TREND_STRATEGIES:
                if current_htf == "NEUTRAL":
                    htf_blocked += 1
                    continue
                if direction == "LONG" and current_htf != "BULL":
                    htf_blocked += 1
                    continue
                if direction == "SHORT" and current_htf != "BEAR":
                    htf_blocked += 1
                    continue
            prev = last_kept_bar.get(sid)
            if prev is not None and (i - prev) < cooldown_bars:
                cooldown_blocked += 1
                continue
            last_kept_bar[sid] = i
            price = sig.get("entry") if sig.get("entry") is not None else fused["reference_price"]
            sc_cfg = cfg.get(sid) or {}
            signals_by_strategy[sid].append({
                "strategy_id": sid,
                "symbol": sym,
                "ts_ms": int(fused["generated_at_ms"]),
                "bar_idx": i,
                "side": direction,
                "stop": sig.get("stop") if sig.get("stop") is not None else sig.get("stop_loss"),
                "target": sig.get("target") if sig.get("target") is not None else sig.get("take_profit"),
                # Maker (limit) entries use the signal-bar close; next-bar touch fill is checked
                # by simulate_orderflow_signals. Market entries ignore this field.
                "limit_price": float(price) if price is not None else None,
                "time_exit_minutes": sig.get("time_exit_minutes") or sc_cfg.get("time_exit_minutes"),
                "confidence": sig.get("confidence") or 0.5,
                "reason_codes": sig.get("reason_codes") or [],
                "regime": rname,
                "htf_trend": current_htf,
            })

    return {
        "symbol": sym,
        "interval_minutes": tm,
        "bars_total": len(bars),
        "bars_evaluated": max(0, len(bars) - max(0, warmup_bars)),
        "cooldown_bars": cooldown_bars,
        "cooldown_minutes": cooldown_min,
        "warmup_bars": warmup_bars,
        "regime_counts": regime_counts,
        "status_counts": status_counts,
        "htf_blocked": htf_blocked,
        "cooldown_blocked": cooldown_blocked,
        "signals_by_strategy": signals_by_strategy,
        "config_version": cfg.get("version"),
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "resampler_version": RESAMPLER_VERSION,
        "live_authorized": "UNREACHABLE",
    }


# ------------------------------------------------------------ split & metrics
def split_holdout(bars: Sequence[dict[str, Any]], holdout_frac: float = 0.30) -> dict[str, Any]:
    """Chronological 70/30 split; final segment is strictly after walk-forward bars."""
    n = len(bars)
    if n < 4:
        raise ValueError("Need at least 4 bars to split walk-forward and holdout")
    frac = min(0.5, max(0.05, float(holdout_frac)))
    split_idx = max(1, min(n - 1, int(n * (1.0 - frac))))
    wf_bars = list(bars[:split_idx])
    holdout_bars = list(bars[split_idx:])
    wf_end = int(wf_bars[-1].get("close_time") or wf_bars[-1]["open_time"])
    holdout_start = int(holdout_bars[0]["open_time"])
    return {
        "split_idx": split_idx,
        "n_bars": n,
        "holdout_frac_requested": frac,
        "holdout_frac_actual": round(len(holdout_bars) / n, 4),
        "walkforward_bars": wf_bars,
        "holdout_bars": holdout_bars,
        "walkforward_end_ts_ms": wf_end,
        "holdout_start_ts_ms": holdout_start,
        "strictly_after": holdout_start > wf_end,
    }


def summarize_trade_pnls(
    pnls: Sequence[tuple[int, float]],
    *,
    starting_equity: float = 1000.0,
) -> dict[str, Any]:
    """Aggregate trade PnL list [(exit_ts, net_pnl)] into leaderboard metrics."""
    ordered = sorted(((int(ts or 0), float(p or 0.0)) for ts, p in pnls), key=lambda x: x[0])
    vals = [p for _, p in ordered]
    n = len(vals)
    wins = [p for p in vals if p > 0]
    gross_wins = sum(wins)
    gross_losses = sum(abs(p) for p in vals if p <= 0)
    if gross_losses > 0:
        pf: float | None = round(gross_wins / gross_losses, 3)
        pf_inf = False
    elif gross_wins > 0:
        pf = None
        pf_inf = True
    else:
        pf = 0.0
        pf_inf = False
    net = sum(vals)
    eq = peak = float(starting_equity)
    max_dd = 0.0
    for p in vals:
        eq += p
        if eq > peak:
            peak = eq
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
    return {
        "trades": n,
        "wins": len(wins),
        "win_rate_pct": round(len(wins) / n * 100.0, 2) if n else None,
        "gross_wins_usd": round(gross_wins, 4),
        "gross_losses_usd": round(gross_losses, 4),
        "profit_factor": pf,
        "profit_factor_is_infinite": pf_inf,
        "expectancy_net_usd": round(net / n, 4) if n else None,
        "net_pnl_usd": round(net, 4),
        "max_drawdown_pct": round(max_dd, 2),
    }


def profit_factor_gt(metrics: Mapping[str, Any], threshold: float = 1.2) -> bool:
    if metrics.get("profit_factor_is_infinite") and int(metrics.get("trades") or 0) > 0:
        return True
    pf = metrics.get("profit_factor")
    return pf is not None and float(pf) > float(threshold)


def _compact_cost_map(cs_rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in cs_rows:
        lbl = str(row.get("label") or "")
        if not lbl:
            continue
        out[lbl] = {
            "trades": int(row.get("trades") or 0),
            "net_return_pct": row.get("net_return_pct"),
            "profit_factor_net": row.get("profit_factor_net"),
            "expectancy_net_usd": row.get("expectancy_net_usd"),
            "max_drawdown_pct": row.get("max_drawdown_pct"),
        }
    return out


def _mean_cost_grid(per_symbol_maps: Sequence[Mapping[str, Mapping[str, Any]]]) -> dict[str, Any]:
    """Mean net return % per cost tier across symbols that actually traded."""
    labels = [str(g["label"]) for g in DEFAULT_COST_GRID]
    out: dict[str, Any] = {}
    for lbl in labels:
        vals = []
        for m in per_symbol_maps:
            row = m.get(lbl)
            if row and int(row.get("trades") or 0) > 0 and row.get("net_return_pct") is not None:
                vals.append(float(row["net_return_pct"]))
        out[lbl] = {
            "symbols_with_trades": len(vals),
            "avg_net_return_pct": round(_mean(vals), 4) if vals else None,
        }
    return out


def _load_v1_reference() -> dict[str, Any]:
    path = paths.REPORTS_ROOT / "phase14_5" / "evidence.json"
    if not path.exists():
        return {"available": False, "reason": "PHASE14_5_EVIDENCE_MISSING"}
    try:
        ev = __import__("json").loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"READ_ERROR:{type(exc).__name__}"}
    rows = []
    for r in ev.get("leaderboard") or []:
        rows.append({
            "strategy_id": r.get("strategy_id"),
            "promotion_status": r.get("promotion_status"),
            "oos_trades": r.get("oos_trades"),
            "win_rate_pct": r.get("win_rate_pct"),
            "profit_factor": r.get("profit_factor"),
            "expectancy_net_usd": r.get("expectancy_net_usd"),
            "net_pnl_usd": r.get("net_pnl_usd"),
            "max_drawdown_pct": r.get("max_drawdown_pct"),
            "cost_base_avg_return_pct": r.get("cost_base_avg_return_pct"),
        })
    return {
        "available": True,
        "source": "reports/phase14_5/evidence.json",
        "phase": ev.get("phase"),
        "summary": ev.get("summary"),
        "leaderboard": rows,
        "baselines_5m": ev.get("baselines_5m"),
    }


def _run_baselines_on_holdout(
    holdout_bars: Sequence[dict[str, Any]],
    symbol: str,
    tf_label: str,
    starting_equity: float,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in BASELINE_NAMES:
        res = run_baseline_backtest(
            name, holdout_bars, symbol=symbol, interval=tf_label, starting_equity=starting_equity,
        )
        m = res.get("metrics") or {}
        net_ret = m.get("total_net_return_pct")
        if net_ret is None:
            net_ret = m.get("net_return_pct")
        out[name] = {
            "trades": len(res.get("trades") or []),
            "net_return_pct": net_ret,
            "max_drawdown_pct": m.get("max_drawdown_pct"),
        }
    return out


def _aggregate_baselines(
    accum: dict[str, dict[str, list[Any]]],
    sym_baselines: Mapping[str, Mapping[str, Any]],
) -> None:
    for name, r in sym_baselines.items():
        a = accum.setdefault(name, {"trades": [], "net_return_pct": [], "max_drawdown_pct": []})
        a["trades"].append(int(r.get("trades") or 0))
        if r.get("net_return_pct") is not None:
            a["net_return_pct"].append(float(r["net_return_pct"]))
        if r.get("max_drawdown_pct") is not None:
            a["max_drawdown_pct"].append(float(r["max_drawdown_pct"]))


def _finalize_baselines(accum: Mapping[str, Mapping[str, list[Any]]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, a in accum.items():
        out[name] = {
            "trades_total": int(sum(a["trades"])),
            "net_return_pct_avg": round(_mean(a["net_return_pct"]), 4) if a["net_return_pct"] else None,
            "max_drawdown_pct_avg": round(_mean(a["max_drawdown_pct"]), 4) if a["max_drawdown_pct"] else None,
            "symbols_with_data": len(a["net_return_pct"]),
        }
    return out


# ---------------------------------------------------------------- main runner
def run_phase14_6_redesign(
    symbols: Sequence[str] | None = None,
    *,
    vision_root: Path | None = None,
    timeframes: Sequence[int] = (15, 60),
    holdout_frac: float = 0.30,
    n_folds: int = 4,
    purge_bars: int = 6,
    embargo_bars: int = 6,
    warmup_bars: int = 50,
    starting_equity: float = 1000.0,
    include_5m_baselines: bool = True,
) -> dict[str, Any]:
    """Run the full Phase 14.6 v2 redesign validation on stored Vision archives."""
    root = Path(vision_root) if vision_root is not None else VISION_ROOT
    syms = [str(s).upper() for s in (symbols or paths.resolve_symbols())]

    # Nested aggregators keyed by (tf_minutes, exec_type, strategy_id)
    agg: dict[tuple[int, str, str], dict[str, Any]] = {}
    for tm in timeframes:
        for exec_type in ("market", "limit"):
            for sid in STRATEGY_IDS:
                agg[(tm, exec_type, sid)] = {
                    "wf_pnls": [], "hold_pnls": [],
                    "per_symbol": {}, "wf_cost_maps": [], "hold_cost_maps": [],
                    "candidate_signals": 0, "status_counts": {},
                    "wf_fold_returns": [],
                }

    per_symbol_summary: dict[str, Any] = {}
    regime_counts_by_tf: dict[str, dict[str, int]] = {_fmt_tf(t): {} for t in timeframes}
    baseline_accum: dict[str, dict[str, dict[str, list[Any]]]] = {
        _fmt_tf(t): {} for t in timeframes
    }
    if include_5m_baselines:
        baseline_accum["5m"] = {}
    dataset_summary: dict[str, Any] = {}
    load_errors: list[str] = []

    for sym in syms:
        bars_5m = load_vision_bars(sym, "aggtrades_5m", root=root)
        if not bars_5m:
            bars_5m = load_vision_bars(sym, "klines_5m", root=root)
        metrics = load_vision_bars(sym, "metrics_5m", root=root)
        funding = load_vision_bars(sym, "funding", root=root)
        if not funding:
            try:
                from yq.research.dataset_engine import load_funding as _load_hist_funding
                funding = _load_hist_funding(sym).get("records") or []
            except Exception as exc:  # noqa: BLE001
                funding = []
                load_errors.append(f"funding[{sym}]: {type(exc).__name__}: {exc}")

        sym_ds: dict[str, Any] = {
            "bars_5m": len(bars_5m), "metrics_rows": len(metrics),
            "funding_rows": len(funding),
            "funding_source": "vision" if load_vision_bars(sym, "funding", root=root) else "local_historical_fallback",
        }
        per_symbol_summary.setdefault(sym, {})
        if len(bars_5m) < 100:
            per_symbol_summary[sym]["status"] = "INSUFFICIENT_DATA"
            dataset_summary[sym] = sym_ds
            continue

        if include_5m_baselines and "5m" in baseline_accum:
            sp5 = split_holdout(bars_5m, holdout_frac)
            _aggregate_baselines(
                baseline_accum["5m"],
                _run_baselines_on_holdout(sp5["holdout_bars"], sym, "5m", starting_equity),
            )

        for tm in timeframes:
            tf_label = _fmt_tf(tm)
            bars_tf = resample_orderflow_bars(bars_5m, tm, symbol=sym)
            htf_minutes = HTF_FOR_INTERVAL.get(tm, tm * 4)
            htf_bars = resample_orderflow_bars(bars_5m, htf_minutes, symbol=sym)
            htf_trend = htf_trend_series(bars_tf, htf_bars, sma_period=12)
            sym_ds[f"bars_{tf_label}"] = len(bars_tf)
            sym_ds[f"htf_{tf_label}"] = _fmt_tf(htf_minutes)

            if len(bars_tf) < warmup_bars + 100:
                per_symbol_summary[sym][tf_label] = {
                    "status": "INSUFFICIENT_DATA", "bars": len(bars_tf),
                }
                continue

            sp = split_holdout(bars_tf, holdout_frac)
            wf_bars = sp["walkforward_bars"]
            hold_bars = sp["holdout_bars"]
            split_idx = int(sp["split_idx"])
            ts_wf = [int(b["open_time"]) for b in wf_bars]
            folds_info = make_walk_forward_folds(
                len(wf_bars), ts_wf, n_folds=n_folds,
                min_train_obs=max(warmup_bars, len(wf_bars) // 4),
                purge=purge_bars, embargo=embargo_bars, expanding=True,
            )
            folds = folds_info.get("folds") or []

            gen = generate_symbol_signals_v2(
                sym, bars_tf, interval_minutes=tm, metrics=metrics, funding=funding,
                warmup_bars=warmup_bars, htf_trend=htf_trend,
            )
            for rname, cnt in (gen.get("regime_counts") or {}).items():
                rc = regime_counts_by_tf[tf_label]
                rc[rname] = rc.get(rname, 0) + int(cnt)

            _aggregate_baselines(
                baseline_accum[tf_label],
                _run_baselines_on_holdout(hold_bars, sym, tf_label, starting_equity),
            )

            fold_ranges = [(int(f["test_start_idx"]), int(f["test_end_idx"])) for f in folds]
            per_symbol_summary[sym][tf_label] = {
                "status": "EVALUATED",
                "bars": len(bars_tf),
                "span_days": round((int(bars_tf[-1]["close_time"]) - int(bars_tf[0]["open_time"])) / 86_400_000.0, 3),
                "walkforward_bars": len(wf_bars),
                "holdout_bars": len(hold_bars),
                "split_idx": split_idx,
                "walkforward_end_ts_ms": sp["walkforward_end_ts_ms"],
                "holdout_start_ts_ms": sp["holdout_start_ts_ms"],
                "holdout_strictly_after_walkforward": sp["strictly_after"],
                "holdout_days": round(len(hold_bars) * tm / 1440.0, 3),
                "folds": len(folds),
                "regime_counts": gen["regime_counts"],
                "cooldown_bars": gen["cooldown_bars"],
                "cooldown_minutes": gen["cooldown_minutes"],
                "htf_blocked": gen["htf_blocked"],
                "cooldown_blocked": gen["cooldown_blocked"],
                "candidate_signals": sum(len(v) for v in gen["signals_by_strategy"].values()),
            }

            for sid in STRATEGY_IDS:
                sigs = gen["signals_by_strategy"].get(sid) or []
                if sid not in UNAVAILABLE_STRATEGY_IDS:
                    for exec_type in ("market", "limit"):
                        key = (tm, exec_type, sid)
                        bucket = agg[key]
                        bucket["candidate_signals"] += len(sigs)
                        sc = bucket["status_counts"]
                        sc_this = (gen.get("status_counts") or {}).get(sid) or {}
                        for st, cnt in sc_this.items():
                            sc[st] = sc.get(st, 0) + int(cnt)
                        cfg = OrderFlowExecutionConfig(
                            symbol=sym, starting_equity=starting_equity, interval_minutes=tm,
                            entry_order_type=exec_type, label=f"PHASE14_6_V2_{tf_label}_{exec_type}",
                        )
                        # ---- purged walk-forward folds (first 70% only) ----
                        sym_wf_sigs: list[dict[str, Any]] = []
                        sym_wf_trade_count = 0
                        for f in folds:
                            a, b = int(f["test_start_idx"]), int(f["test_end_idx"])
                            fold_bars = wf_bars[a: b + 1]
                            fold_sigs = [s for s in sigs if a <= int(s["bar_idx"]) <= b]
                            sym_wf_sigs.extend(fold_sigs)
                            bt = simulate_orderflow_signals(fold_sigs, fold_bars, cfg)
                            fold_trades = bt.get("trades") or []
                            sym_wf_trade_count += len(fold_trades)
                            for t in fold_trades:
                                bucket["wf_pnls"].append((int(t.get("exit_ts") or 0), float(t.get("net_pnl") or 0.0)))
                            mf = bt.get("metrics") or {}
                            fr = mf.get("total_net_return_pct")
                            if fr is None:
                                fr = mf.get("net_return_pct")
                            bucket["wf_fold_returns"].append(round(float(fr or 0.0), 4))

                        if folds:
                            first_oos = int(folds[0]["test_start_idx"])
                            oos_bars = wf_bars[first_oos:]
                            oos_sigs = [s for s in sigs if any(a <= int(s["bar_idx"]) <= b for a, b in fold_ranges)]
                            cs_wf = orderflow_cost_sensitivity(oos_sigs, oos_bars, base_cfg=cfg, cost_grid=DEFAULT_COST_GRID)
                            bucket["wf_cost_maps"].append(_compact_cost_map(extract_cost_grid_rows(cs_wf)))

                        # ---- untouched final 30% holdout ----
                        hold_sigs = [s for s in sigs if int(s["bar_idx"]) >= split_idx]
                        bt_h = simulate_orderflow_signals(hold_sigs, hold_bars, cfg)
                        hold_trades = bt_h.get("trades") or []
                        for t in hold_trades:
                            bucket["hold_pnls"].append((int(t.get("exit_ts") or 0), float(t.get("net_pnl") or 0.0)))
                        cs_h = orderflow_cost_sensitivity(hold_sigs, hold_bars, base_cfg=cfg, cost_grid=DEFAULT_COST_GRID)
                        hold_cost_map = _compact_cost_map(extract_cost_grid_rows(cs_h))
                        bucket["hold_cost_maps"].append(hold_cost_map)
                        mh = bt_h.get("metrics") or {}
                        hold_net_ret = mh.get("total_net_return_pct")
                        if hold_net_ret is None:
                            hold_net_ret = mh.get("net_return_pct")
                        bucket["per_symbol"][sym] = {
                            "wf_trades": sym_wf_trade_count,
                            "wf_signals_in_folds": len(sym_wf_sigs),
                            "holdout_signals": len(hold_sigs),
                            "holdout_trades": len(hold_trades),
                            "holdout_net_pnl_usd": round(sum(float(t.get("net_pnl") or 0.0) for t in hold_trades), 4),
                            "holdout_net_return_pct": hold_net_ret,
                            "holdout_cost_grid": hold_cost_map,
                            "wf_cost_grid": bucket["wf_cost_maps"][-1] if bucket["wf_cost_maps"] else {},
                        }

        dataset_summary[sym] = sym_ds

    # ------------------ Build leaderboard rows ------------------
    cost_labels = [str(g["label"]) for g in DEFAULT_COST_GRID]
    leaderboard: list[dict[str, Any]] = []
    for tm in timeframes:
        tf_label = _fmt_tf(tm)
        for exec_type in ("market", "limit"):
            exec_label = "taker" if exec_type == "market" else "maker"
            for sid in STRATEGY_IDS:
                bucket = agg[(tm, exec_type, sid)]
                row: dict[str, Any] = {
                    "timeframe": tf_label,
                    "timeframe_minutes": tm,
                    "execution": exec_label,
                    "entry_order_type": exec_type,
                    "strategy_id": sid,
                    "status": "EVALUATED",
                    "candidate_signals": bucket["candidate_signals"],
                    "status_counts": bucket["status_counts"],
                }
                if sid in UNAVAILABLE_STRATEGY_IDS:
                    row["status"] = "UNAVAILABLE_IN_VISION_ARCHIVE"
                    row["wf"] = summarize_trade_pnls([])
                    row["holdout"] = summarize_trade_pnls([])
                    row["cost_grid_wf_avg"] = {lbl: {"symbols_with_trades": 0, "avg_net_return_pct": None}
                                               for lbl in cost_labels}
                    row["cost_base_avg_return_pct"] = None
                    row["cost_grid_holdout_avg"] = row["cost_grid_wf_avg"]
                    row["cost_base_holdout_avg_return_pct"] = None
                    row["holdout_positive_expectancy"] = False
                    row["holdout_profit_factor_gt_1_2"] = False
                    row["holdout_positive_edge"] = False
                    row["note"] = "Requires live L2 orderbook or multi-venue feed (not in Vision archives)."
                    leaderboard.append(row)
                    continue

                wf_sum = summarize_trade_pnls(bucket["wf_pnls"], starting_equity=starting_equity)
                hold_sum = summarize_trade_pnls(bucket["hold_pnls"], starting_equity=starting_equity)
                wf_cost = _mean_cost_grid(bucket["wf_cost_maps"])
                hold_cost = _mean_cost_grid(bucket["hold_cost_maps"])
                row.update({
                    "wf": wf_sum,
                    "holdout": hold_sum,
                    "cost_grid_wf_avg": wf_cost,
                    "cost_base_avg_return_pct": (wf_cost.get("base") or {}).get("avg_net_return_pct"),
                    "cost_grid_holdout_avg": hold_cost,
                    "cost_base_holdout_avg_return_pct": (hold_cost.get("base") or {}).get("avg_net_return_pct"),
                    "wf_fold_returns_pct": bucket["wf_fold_returns"],
                    "per_symbol": bucket["per_symbol"],
                })
                pos_exp = bool(hold_sum["trades"] > 0 and (hold_sum["expectancy_net_usd"] or 0.0) > 0)
                pf_gt = bool(hold_sum["trades"] > 0 and profit_factor_gt(hold_sum, 1.2))
                row["holdout_positive_expectancy"] = pos_exp
                row["holdout_profit_factor_gt_1_2"] = pf_gt
                row["holdout_positive_edge"] = bool(pos_exp and pf_gt)
                row["holdout_min_10_trades"] = bool(hold_sum["trades"] >= 10)
                row["wf_positive_expectancy"] = bool(wf_sum["trades"] > 0 and (wf_sum["expectancy_net_usd"] or 0.0) > 0)
                row["wf_profit_factor_gt_1_2"] = bool(wf_sum["trades"] > 0 and profit_factor_gt(wf_sum, 1.2))
                if bucket["candidate_signals"] == 0:
                    row["note"] = "No candidate signals (see status_counts; e.g. missing fresh basis or filters)."
                leaderboard.append(row)

    # Sort: positive holdout edge first, then holdout expectancy, then wf trades.
    leaderboard.sort(
        key=lambda r: (
            1 if r.get("holdout_positive_edge") else 0,
            float((r.get("holdout") or {}).get("expectancy_net_usd") or -1e9),
            int((r.get("wf") or {}).get("trades") or 0),
        ),
        reverse=True,
    )

    passing = [
        {
            "timeframe": r["timeframe"], "execution": r["execution"], "strategy_id": r["strategy_id"],
            "holdout_trades": r["holdout"]["trades"],
            "holdout_expectancy_net_usd": r["holdout"]["expectancy_net_usd"],
            "holdout_profit_factor": r["holdout"]["profit_factor"],
            "holdout_profit_factor_is_infinite": r["holdout"]["profit_factor_is_infinite"],
            "holdout_net_pnl_usd": r["holdout"]["net_pnl_usd"],
            "holdout_cost_base_avg_return_pct": r["cost_base_holdout_avg_return_pct"],
        }
        for r in leaderboard if r.get("holdout_positive_edge")
    ]
    passing_with_min_trades = [p for p in passing if p["holdout_trades"] >= 10]
    consistent = []
    for r in leaderboard:
        if (r.get("holdout_positive_edge") and r.get("holdout_min_10_trades")
                and r.get("wf_positive_expectancy") and r.get("wf_profit_factor_gt_1_2")):
            consistent.append({
                "timeframe": r["timeframe"], "execution": r["execution"],
                "strategy_id": r["strategy_id"],
                "wf_trades": r["wf"]["trades"], "wf_profit_factor": r["wf"]["profit_factor"],
                "wf_expectancy_net_usd": r["wf"]["expectancy_net_usd"],
                "holdout_trades": r["holdout"]["trades"],
                "holdout_profit_factor": r["holdout"]["profit_factor"],
                "holdout_expectancy_net_usd": r["holdout"]["expectancy_net_usd"],
                "holdout_cost_base_avg_return_pct": r["cost_base_holdout_avg_return_pct"],
                "holdout_cost_stress_avg_return_pct": (
                    (r.get("cost_grid_holdout_avg") or {}).get("stress") or {}
                ).get("avg_net_return_pct"),
            })

    baselines_out = {tf: _finalize_baselines(acc) for tf, acc in baseline_accum.items() if acc}
    if not passing:
        verdict = "NO_VALIDATED_POSITIVE_EDGE"
    elif not passing_with_min_trades:
        verdict = "POSITIVE_HOLDOUT_ROWS_TOO_FEW_TRADES"
    else:
        verdict = "HOLDOUT_POSITIVE_CANDIDATES_NOT_VALIDATED"
    # "Validated" requires holdout rule pass, walk-forward consistency, >=10 holdout trades
    # and a positive holdout result at the stress cost tier. None of the rows satisfy all.
    validated_positive_edge = bool(
        consistent and all(
            (c.get("holdout_cost_stress_avg_return_pct") or 0.0) > 0 for c in consistent
        )
        and len(consistent) > 0
    )

    return {
        "phase": "phase14_6",
        "engine_version": REDESIGN_VERSION,
        "regime_version": V2_REGIME_VERSION,
        "resampler_version": RESAMPLER_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "live_authorized": "UNREACHABLE",
        "research_only": True,
        "order_execution": False,
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "unavailable_groups_in_vision": list(UNAVAILABLE_IN_VISION_ARCHIVE),
        "unavailable_strategy_ids": list(UNAVAILABLE_STRATEGY_IDS),
        "symbols": syms,
        "protocol": {
            "timeframes": [_fmt_tf(t) for t in timeframes],
            "resampled_from": "aggtrades_5m",
            "split": f"chronological: first {round((1.0 - holdout_frac) * 100)}% walk-forward, final {round(holdout_frac * 100)}% untouched holdout",
            "holdout_frac_requested": holdout_frac,
            "walk_forward": {"n_folds": n_folds, "purge_bars": purge_bars, "embargo_bars": embargo_bars, "expanding": True},
            "warmup_bars": warmup_bars,
            "execution_models": ["market (taker)", "limit (maker, next-bar touch fill)"],
            "cost_grid": DEFAULT_COST_GRID,
            "v2_thresholds": {
                "stop_atr_mult_range": [1.8, 2.5],
                "target_atr_mult_range": [3.0, 4.4],
                "min_reward_risk": V2_MIN_REWARD_RISK,
                "time_exit_minutes": {_fmt_tf(t): (
                    "180-360" if t <= 15 else "360-720"
                ) for t in timeframes},
                "oi_change_min_pct": 0.50,
                "cooldown_minutes": {_fmt_tf(t): V2_COOLDOWN_MINUTES.get(t) for t in timeframes},
                "htf_trend_filter": "trend-family strategies must align with closed HTF close vs SMA(12)",
                "derivative_regime_thresholds": V2_DERIVATIVE_THRESHOLDS,
            },
            "no_holdout_tuning": True,
            "note": ("v2 configuration is fixed a priori from the Phase 14.5 loss diagnosis. "
                     "The final holdout was never used to choose thresholds or parameters."),
        },
        "dataset": {
            "vision_root": str(root),
            "per_symbol": dataset_summary,
            "load_errors": load_errors,
        },
        "per_symbol": per_symbol_summary,
        "baselines_holdout": baselines_out,
        "regime_counts_by_timeframe": regime_counts_by_tf,
        "leaderboard": leaderboard,
        "v1_reference": _load_v1_reference(),
        "summary": {
            "total_strategy_timeframe_execution_rows": len(leaderboard),
            "strategies_evaluated_with_holdout_trades": sum(
                1 for r in leaderboard
                if r.get("status") == "EVALUATED" and (r.get("holdout") or {}).get("trades", 0) > 0
            ),
            "strategies_with_wf_trades": sum(
                1 for r in leaderboard
                if r.get("status") == "EVALUATED" and (r.get("wf") or {}).get("trades", 0) > 0
            ),
            "total_wf_trades": sum(int((r.get("wf") or {}).get("trades") or 0) for r in leaderboard),
            "total_holdout_trades": sum(int((r.get("holdout") or {}).get("trades") or 0) for r in leaderboard),
            "holdout_passing_edge": passing,
            "holdout_passing_edge_min_10_trades": passing_with_min_trades,
            "holdout_and_walkforward_consistent": consistent,
            "validated_positive_edge": validated_positive_edge,
            "verdict": verdict,
            "verdict_criteria": "untouched final holdout: net expectancy > 0 AND profit factor > 1.2 at base costs",
            "verdict_note": (
                "Rows that pass the numeric holdout rule are reported explicitly. They are "
                "CANDIDATES, not promoted strategies: samples are small, 40 strategy/timeframe/"
                "execution comparisons were run, walk-forward consistency is required for "
                "validation, and full promotion gates (100+ trades, DSR/PBO, cost robustness) "
                "were not met. 'validated_positive_edge' is true only if a candidate also has "
                "positive walk-forward expectancy with PF > 1.2 and holds positive under the "
                "stress cost tier on the holdout."
            ),
            "live_authorized": "UNREACHABLE",
        },
    }


# ------------------------------------------------------------------ markdown
def render_leaderboard_v2_markdown(result: Mapping[str, Any]) -> str:
    s = result.get("summary") or {}
    lines = [
        "# Phase 14.6 — Multi-Timeframe Order-Flow Strategy Leaderboard (v2)",
        "",
        f"Generated: `{result.get('generated_at_utc')}`  ",
        f"Data: `{result.get('data_mode')}` — 15m/1h order-flow bars resampled causally from 5m aggTrades  ",
        f"Protocol: {result.get('protocol', {}).get('split')}; walk-forward n_folds=4, purge=6, embargo=6  ",
        f"Safety: `LIVE_AUTHORIZED = {result.get('live_authorized')}`",
        "",
        "## Verdict",
        "",
        f"**{s.get('verdict')}** — criteria: {s.get('verdict_criteria')}.",
        "",
    ]
    passing = s.get("holdout_passing_edge") or []
    consistent = s.get("holdout_and_walkforward_consistent") or []
    if passing:
        lines.append(
            "Rows passing the numeric holdout rule (expectancy > 0 and PF > 1.2 at base costs). "
            "These are CANDIDATES, not promoted strategies: samples are small and 40 strategy/timeframe/"
            "execution rows were compared."
        )
        for p in passing:
            pf = "inf" if p.get("holdout_profit_factor_is_infinite") else p.get("holdout_profit_factor")
            lines.append(
                f"- `{p['strategy_id']}` ({p['timeframe']}, {p['execution']}): holdout trades={p['holdout_trades']}, "
                f"expectancy=${p['holdout_expectancy_net_usd']}, PF={pf}, net=${p['holdout_net_pnl_usd']}, "
                f"holdout base-cost avg return={p['holdout_cost_base_avg_return_pct']}%"
            )
        if consistent:
            lines.append(f"Also positive on walk-forward: {[c['strategy_id'] + ' (' + c['timeframe'] + ',' + c['execution'] + ')' for c in consistent]}")
        else:
            lines.append("No passing row also has positive walk-forward expectancy with PF > 1.2 at base costs.")
        lines.append(
            "Validated positive edge (holdout + walk-forward + stress-cost confirmation): "
            f"**{bool(s.get('validated_positive_edge'))}**."
        )
    else:
        lines.append("No strategy/timeframe/execution row achieved positive net expectancy and Profit Factor > 1.2 on the untouched holdout at base costs.")
    lines.extend([
        "",
        "## v2 Leaderboard — Walk-Forward (first 70%) and Untouched Holdout (final 30%)",
        "",
        "| TF | Exec | Strategy | WF Trades | WF PF | WF Exp $ | WF Net $ | WF Base Cost Avg % | Holdout Trades | Holdout WR | Holdout PF | Holdout Exp $ | Holdout Net $ | Holdout Base Cost Avg % | Holdout Rule Pass? |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ])
    for r in result.get("leaderboard") or []:
        wf = r.get("wf") or {}
        ho = r.get("holdout") or {}

        def _f(v, fmt):
            if v is None:
                return "—"
            try:
                return format(float(v), fmt)
            except (TypeError, ValueError):
                return "—"

        wf_pf = ("∞" if wf.get("profit_factor_is_infinite") else _f(wf.get("profit_factor"), ".2f"))
        ho_pf = ("∞" if ho.get("profit_factor_is_infinite") else _f(ho.get("profit_factor"), ".2f"))
        cb = _f(r.get("cost_base_avg_return_pct"), ".2f")
        ch = _f(r.get("cost_base_holdout_avg_return_pct"), ".2f")
        edge = "YES" if r.get("holdout_positive_edge") else (
            "no" if r.get("status") == "EVALUATED" else "unavailable"
        )
        if r.get("status") == "EVALUATED":
            lines.append(
                f"| {r['timeframe']} | {r['execution']} | `{r['strategy_id']}` | {wf.get('trades', 0)} | "
                f"{wf_pf} | {_f(wf.get('expectancy_net_usd'), '.3f')} | {_f(wf.get('net_pnl_usd'), '.2f')} | {cb}% | "
                f"{ho.get('trades', 0)} | {_f(ho.get('win_rate_pct'), '.1f')}% | {ho_pf} | "
                f"{_f(ho.get('expectancy_net_usd'), '.3f')} | {_f(ho.get('net_pnl_usd'), '.2f')} | {ch}% | {edge} |"
            )
        else:
            lines.append(
                f"| {r['timeframe']} | {r['execution']} | `{r['strategy_id']}` | — | — | — | — | — | — | — | — | — | — | — | unavailable |"
            )

    # v1 reference
    v1 = result.get("v1_reference") or {}
    lines.extend([
        "",
        "## Phase 14.5 v1 (5m) Reference (read-only historical artifact)",
        "",
    ])
    if v1.get("available"):
        lines.append("| Strategy | Status | OOS Trades | Win Rate | PF | Expectancy $ | Net PnL $ | Max DD | Base Cost Avg % |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
        for r in v1.get("leaderboard") or []:
            pf = r.get("profit_factor")
            pf_s = f"{float(pf):.2f}" if pf is not None else "—"
            wr = r.get("win_rate_pct")
            wr_s = f"{float(wr):.1f}%" if wr is not None else "—"
            ex = r.get("expectancy_net_usd")
            ex_s = f"{float(ex):.3f}" if ex is not None else "—"
            bc = r.get("cost_base_avg_return_pct")
            bc_s = f"{float(bc):.2f}%" if bc is not None else "— (Phase 14.5 reporting bug; fixed in Phase 14.6)"
            lines.append(
                f"| `{r.get('strategy_id')}` | `{r.get('promotion_status')}` | {r.get('oos_trades')} | {wr_s} | {pf_s} | "
                f"{ex_s} | {float(r.get('net_pnl_usd') or 0.0):.2f} | {float(r.get('max_drawdown_pct') or 0.0):.2f}% | {bc_s} |"
            )
    else:
        lines.append(f"v1 evidence unavailable: {v1.get('reason')}")

    # Baselines
    lines.extend([
        "",
        "## Baselines on the Untouched Holdout (same 30% window per timeframe, base costs)",
        "",
        "| Timeframe | Baseline | Trades | Avg Net Return % | Avg Max DD % |",
        "|---|---|---:|---:|---:|",
    ])
    for tf_label, bl in (result.get("baselines_holdout") or {}).items():
        for name in BASELINE_NAMES:
            b = bl.get(name) or {}
            nr = b.get("net_return_pct_avg")
            dd = b.get("max_drawdown_pct_avg")
            lines.append(
                f"| {tf_label} | `{name}` | {b.get('trades_total', 0)} | "
                f"{'—' if nr is None else f'{float(nr):.3f}%'} | {'—' if dd is None else f'{float(dd):.2f}%'} |"
            )

    lines.extend([
        "",
        "## Summary",
        f"- Total v2 rows (timeframe x execution x strategy): **{s.get('total_strategy_timeframe_execution_rows', 0)}**",
        f"- Rows with walk-forward trades: **{s.get('strategies_with_wf_trades', 0)}**; total WF trades: **{s.get('total_wf_trades', 0)}**",
        f"- Rows with holdout trades: **{s.get('strategies_evaluated_with_holdout_trades', 0)}**; total holdout trades: **{s.get('total_holdout_trades', 0)}**",
        f"- Verdict: **{s.get('verdict')}**",
        "- `of_obi_continuation` and `of_cross_venue_divergence` are unavailable in Vision archives (no L2 depth / multi-venue quotes).",
        "- `of_funding_basis_dislocation` only trades when a fresh basis is available; Vision archives have no 5m mark-price basis, so it abstains rather than use stale funding-time mark prices.",
        "",
    ])
    return "\n".join(lines)
