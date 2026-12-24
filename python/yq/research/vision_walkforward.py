"""Phase 14.5 — Point-in-Time Vision Order-Flow Builder & Walk-Forward Validation Engine.

Builds strictly causal (no look-ahead) Point-in-Time (PIT) feature snapshots from
historical Binance Data Vision 5m order-flow bars (aggregated from aggTrades),
5m metrics (open interest), and funding rates, then evaluates all 12 Phase 14.2
order-flow strategy hypotheses across chronological purged walk-forward folds
and a 4-tier realistic cost grid.

Strict provenance & honesty rules:
  - ``LIVE_AUTHORIZED = UNREACHABLE``; strictly offline research/backtesting.
  - Features requiring live L2 order-book depth (``orderbook`` / ``of_obi_continuation``)
    or multi-venue live quotes (``venue_comparison`` / ``of_cross_venue_divergence``)
    are explicitly omitted and tagged ``UNAVAILABLE_IN_VISION_ARCHIVE`` — never fabricated.
  - Signals emitted at bar ``i`` execute strictly at bar ``i + 1`` open via
    ``simulate_orderflow_signals``.
"""
from __future__ import annotations

import bisect
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from yq import paths
from yq.data.binance_vision import VISION_ROOT, load_vision_bars
from yq.research.contracts import ExecutionMode
from yq.research.orderflow_backtest import (
    BACKTEST_ENGINE_VERSION,
    DEFAULT_COST_GRID,
    DEFAULT_PROMOTION_GATES,
    PROMOTION_FRAMEWORK_VERSION,
    STRATEGY_IDS,
    WALK_FORWARD_VERSION,
    OrderFlowExecutionConfig,
    classify_strategy_status,
    evaluate_statistical_validation,
    make_walk_forward_folds,
    orderflow_cost_sensitivity,
    rank_strategies,
    run_baseline_backtest,
    simulate_orderflow_signals,
)
from yq.research.orderflow_strategies import evaluate_orderflow_strategies
from yq.research.regime import classify_orderflow_regime

VISION_WF_VERSION = "vision_walkforward_v1"
UNAVAILABLE_IN_VISION_ARCHIVE = ("orderbook", "venue_comparison")
UNAVAILABLE_STRATEGY_IDS = ("of_obi_continuation", "of_cross_venue_divergence")


def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _std(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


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


def extract_cost_grid_rows(cs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Return metric rows from ``orderflow_cost_sensitivity`` output.

    The backtester stores per-cost metrics under ``"rows"`` and the cost settings
    under ``"cost_grid"``. Older code looked for ``"grid"`` and silently produced
    no metrics, which blanked ``Base Cost Avg %`` in the leaderboard.
    """
    if not isinstance(cs, Mapping):
        return []
    for key in ("rows", "grid"):
        val = cs.get(key)
        if isinstance(val, list) and val and all(isinstance(r, Mapping) for r in val):
            if any(("net_return_pct" in r) or ("trades" in r) for r in val):
                return [dict(r) for r in val]
    return []


def _latest_asof(records: Sequence[dict[str, Any]], ts_list: Sequence[int], ts_ms: int) -> dict[str, Any] | None:
    """Return latest record with event_ts_ms <= ts_ms (strictly causal)."""
    if not records:
        return None
    idx = bisect.bisect_right(ts_list, ts_ms) - 1
    return records[idx] if idx >= 0 else None


def build_pit_fused_snapshot(
    symbol: str,
    bars: Sequence[dict[str, Any]],
    bar_idx: int,
    *,
    metrics: Sequence[dict[str, Any]] = (),
    metrics_ts: Sequence[int] = (),
    funding: Sequence[dict[str, Any]] = (),
    funding_ts: Sequence[int] = (),
) -> dict[str, Any]:
    """Build a strictly causal fused feature dict at ``bars[bar_idx]``.

    Uses ONLY ``bars[0..bar_idx]`` and metrics/funding with timestamp <= ``bars[bar_idx]['close_time']``.
    """
    b = bars[bar_idx]
    ts_ms = int(b.get("close_time") or b["open_time"])
    close = float(b["close"])
    high = float(b["high"])
    low = float(b["low"])
    vol = float(b.get("volume") or 0.0)
    atr_val = _atr(bars, bar_idx, period=14)
    atr_pct = (atr_val / close * 100.0) if close > 0 else 0.0

    # --- 1. flow_series features (causal window) ---
    vol_imb = float(b.get("volume_imbalance") or 0.0)
    win_start = max(0, bar_idx - 5)
    recent_imbs = [float(bars[k].get("volume_imbalance") or 0.0) for k in range(win_start, bar_idx + 1)]
    of_momentum = _mean(recent_imbs)

    # Session VWAP (rolling 24h = 288 5m bars, strictly causal)
    sess_start = max(0, bar_idx - 287)
    sum_qv = sum(float(bars[k].get("quote_volume") or (float(bars[k]["close"]) * float(bars[k].get("volume") or 0.0)))
                 for k in range(sess_start, bar_idx + 1))
    sum_v = sum(float(bars[k].get("volume") or 0.0) for k in range(sess_start, bar_idx + 1))
    session_vwap = (sum_qv / sum_v) if sum_v > 0 else float(b.get("vwap") or close)
    vwap_dev_bps = ((close - session_vwap) / session_vwap * 10_000.0) if session_vwap > 0 else 0.0

    # CVD-price divergence over last 6 bars (30 min)
    div_lookback = max(0, bar_idx - 6)
    p_chg = close - float(bars[div_lookback]["close"])
    cvd_chg = float(b.get("cvd") or 0.0) - float(bars[div_lookback].get("cvd") or 0.0)
    if p_chg < -0.25 * atr_val and cvd_chg > 0:
        delta_div = 1.0
    elif p_chg > 0.25 * atr_val and cvd_chg < 0:
        delta_div = -1.0
    else:
        delta_div = 0.0

    # Normalized CVD slope
    cvd_win = [float(bars[k].get("delta") or 0.0) for k in range(div_lookback, bar_idx + 1)]
    vol_win = sum(float(bars[k].get("volume") or 0.0) for k in range(div_lookback, bar_idx + 1))
    cvd_slope_norm = (sum(cvd_win) / vol_win) if vol_win > 0 else 0.0

    # Absorption proxy (from aggTrades bar)
    absorption_proxy = float(b.get("absorption_score") or 0.0)

    # Liquidity sweep & reclaim over prior 20 bars (strictly prior: [bar_idx-20 .. bar_idx-1])
    sweep_ev = 0.0
    if bar_idx >= 20:
        prior_low = min(float(bars[k]["low"]) for k in range(bar_idx - 20, bar_idx))
        prior_high = max(float(bars[k]["high"]) for k in range(bar_idx - 20, bar_idx))
        if low < prior_low and close > prior_low:
            sweep_ev = min(1.0, 0.55 + 0.45 * min(1.0, (close - low) / max(1e-8, atr_val)))
        elif high > prior_high and close < prior_high:
            sweep_ev = -min(1.0, 0.55 + 0.45 * min(1.0, (high - close) / max(1e-8, atr_val)))

    # Volatility breakout & volume z-score (prior 20 bars)
    breakout_dir = 0.0
    vol_z = 0.0
    vol_ratio = 1.0
    if bar_idx >= 20:
        prior_high = max(float(bars[k]["high"]) for k in range(bar_idx - 20, bar_idx))
        prior_low = min(float(bars[k]["low"]) for k in range(bar_idx - 20, bar_idx))
        if close > prior_high:
            breakout_dir = 1.0
        elif close < prior_low:
            breakout_dir = -1.0
        p_vols = [float(bars[k].get("volume") or 0.0) for k in range(bar_idx - 20, bar_idx)]
        m_v, s_v = _mean(p_vols), _std(p_vols)
        vol_z = ((vol - m_v) / s_v) if s_v > 0 else 0.0
        # Realized vol ratio: short 6-bar vs 20-bar log-return std
        rets_20 = [
            math.log(float(bars[k]["close"]) / max(1e-9, float(bars[k - 1]["close"])))
            for k in range(bar_idx - 19, bar_idx + 1)
        ]
        s_short = _std(rets_20[-6:])
        s_long = _std(rets_20)
        vol_ratio = (s_short / s_long) if s_long > 0 else 1.0

    # --- 2. volume_profile features (rolling 24-bar = 2h causal window) ---
    vp_start = max(0, bar_idx - 23)
    vp_bars = bars[vp_start : bar_idx + 1]
    vp_poc = max(vp_bars, key=lambda x: float(x.get("volume") or 0.0))
    poc_price = float(vp_poc.get("poc_price") or vp_poc["close"])
    vah = max(float(x.get("vah") or x["high"]) for x in vp_bars)
    val = min(float(x.get("val") or x["low"]) for x in vp_bars)
    # Tighten VAH/VAL to 15th/85th percentile of bar closes/pocs if wide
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

    # --- 3. price_context (MTF alignment: 5m, 15m=3 bars, 1h=12 bars) ---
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

    # --- 4. derivatives (causal OI from metrics + fundingRate) ---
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
        # Explicitly None for unavailable L2/cross-venue features (never fabricated)
        "obi_top": None,
        "weighted_obi": None,
        "book_pressure": None,
        "cross_venue_divergence_bps": None,
        "cross_venue_leader_venue": None,
        "cross_venue_leader_premium_bps": None,
    }

    m_now = _latest_asof(metrics, metrics_ts, ts_ms)
    m_prev = _latest_asof(metrics, metrics_ts, ts_ms - 1_800_000)  # 30m earlier
    f_now = _latest_asof(funding, funding_ts, ts_ms)
    if m_now is not None and f_now is not None:
        oi_now = float(m_now.get("open_interest") or 0.0)
        oi_prev = float(m_prev.get("open_interest") or 0.0) if m_prev else 0.0
        oi_chg_pct = ((oi_now - oi_prev) / oi_prev * 100.0) if oi_prev > 0 else 0.0
        fund_8h_pct = float(f_now.get("funding_rate") or 0.0) * 100.0
        if p_chg > 0 and oi_chg_pct >= 0.05:
            pos_reg = "LONG_BUILDUP"
        elif p_chg < 0 and oi_chg_pct >= 0.05:
            pos_reg = "SHORT_BUILDUP"
        elif p_chg > 0 and oi_chg_pct <= -0.05:
            pos_reg = "SHORT_COVERING"
        elif p_chg < 0 and oi_chg_pct <= -0.05:
            pos_reg = "LONG_UNWINDING"
        else:
            pos_reg = "NEUTRAL"
        features["oi_change_pct"] = oi_chg_pct
        features["funding_8h_pct"] = fund_8h_pct
        features["derivatives_positioning_regime"] = pos_reg
        # basis_bps from funding mark_price vs close when mark_price is present
        mp = f_now.get("mark_price")
        features["basis_bps"] = ((close - float(mp)) / float(mp) * 10_000.0) if mp and float(mp) > 0 else 0.0
        available_groups.append("derivatives")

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
        "volume_imbalance": "flow_series",
        "orderflow_momentum": "flow_series",
        "session_vwap": "flow_series",
        "session_vwap_dev_bps": "flow_series",
        "delta_divergence": "flow_series",
        "cvd_slope_norm": "flow_series",
        "absorption_proxy": "flow_series",
        "liquidity_sweep_evidence": "flow_series",
        "flow_breakout_direction": "flow_series",
        "volume_z_latest": "flow_series",
        "realized_vol_ratio": "flow_series",
        "poc": "volume_profile",
        "vah": "volume_profile",
        "val": "volume_profile",
        "distance_from_val_bps": "volume_profile",
        "distance_from_vah_bps": "volume_profile",
        "va_position": "volume_profile",
        "mtf_alignment": "price_context",
        "price_context_ret_20": "price_context",
        "price_context_atr_pct": "price_context",
        "oi_change_pct": "derivatives",
        "funding_8h_pct": "derivatives",
        "derivatives_positioning_regime": "derivatives",
        "basis_bps": "derivatives",
        "obi_top": "orderbook",
        "weighted_obi": "orderbook",
        "book_pressure": "orderbook",
        "cross_venue_divergence_bps": "venue_comparison",
        "cross_venue_leader_venue": "venue_comparison",
        "cross_venue_leader_premium_bps": "venue_comparison",
    }

    return {
        "ok": True,
        "symbol": symbol.upper(),
        "generated_at_ms": ts_ms,
        "reference_price": close,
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
            "coverage_pct": round(len(available_groups) / (len(available_groups) + len(UNAVAILABLE_IN_VISION_ARCHIVE)) * 100.0, 2),
        },
        "provenance": {
            "data_mode": "HISTORICAL_BINANCE_VISION",
            "source": "binance_vision_aggtrades+metrics+funding",
            "live_authorized": "UNREACHABLE",
        },
    }


def generate_symbol_signals(
    symbol: str,
    bars: Sequence[dict[str, Any]],
    *,
    metrics: Sequence[dict[str, Any]] = (),
    funding: Sequence[dict[str, Any]] = (),
    warmup_bars: int = 50,
    stride: int = 1,
) -> dict[str, Any]:
    """Generate strictly causal PIT signals across all 12 strategies for one symbol."""
    sym = symbol.upper()
    metrics_ts = [int(m.get("event_ts_ms") or 0) for m in metrics]
    funding_ts = [int(f.get("event_ts_ms") or 0) for f in funding]

    signals_by_strategy: dict[str, list[dict[str, Any]]] = {sid: [] for sid in STRATEGY_IDS}
    eval_counts: dict[str, int] = {sid: 0 for sid in STRATEGY_IDS}
    regime_counts: dict[str, int] = {}

    for i in range(warmup_bars, len(bars), max(1, int(stride))):
        fused = build_pit_fused_snapshot(
            sym, bars, i,
            metrics=metrics, metrics_ts=metrics_ts,
            funding=funding, funding_ts=funding_ts,
        )
        reg = classify_orderflow_regime(
            fused["features"],
            quality_score=fused["quality"]["score"],
            symbol=sym,
        )
        rname = str(reg.get("regime") or "UNKNOWN")
        regime_counts[rname] = regime_counts.get(rname, 0) + 1
        sigs = evaluate_orderflow_strategies(fused, reg, now_ms=fused["generated_at_ms"])
        for sig in sigs:
            sid = str(sig.get("strategy_id") or "")
            if sid not in signals_by_strategy:
                continue
            eval_counts[sid] += 1
            if sig.get("status") == "CANDIDATE" and sig.get("direction") in ("LONG", "SHORT"):
                signals_by_strategy[sid].append({
                    "strategy_id": sid,
                    "symbol": sym,
                    "ts_ms": int(fused["generated_at_ms"]),
                    "bar_idx": i,
                    "side": sig["direction"],
                    "stop": sig.get("stop") if sig.get("stop") is not None else sig.get("stop_loss"),
                    "target": sig.get("target") if sig.get("target") is not None else sig.get("take_profit"),
                    "time_exit_minutes": sig.get("time_exit_minutes") or 20,
                    "confidence": sig.get("confidence") or 0.5,
                    "reason_codes": sig.get("reason_codes") or [],
                    "regime": rname,
                })

    return {
        "symbol": sym,
        "bars_total": len(bars),
        "bars_evaluated": max(0, (len(bars) - warmup_bars) // max(1, int(stride))),
        "regime_counts": regime_counts,
        "eval_counts": eval_counts,
        "signals_by_strategy": signals_by_strategy,
    }


def run_vision_walk_forward(
    symbols: Sequence[str] | None = None,
    *,
    vision_root: Path | None = None,
    n_folds: int = 4,
    purge_bars: int = 6,
    embargo_bars: int = 6,
    warmup_bars: int = 50,
    starting_equity: float = 1000.0,
) -> dict[str, Any]:
    """Run full chronological purged walk-forward validation on Binance Vision 5m archives."""
    root = Path(vision_root) if vision_root is not None else VISION_ROOT
    syms = [s.upper() for s in (symbols or paths.resolve_symbols())]

    per_symbol_summary: dict[str, Any] = {}
    per_strategy_agg: dict[str, dict[str, Any]] = {
        sid: {
            "strategy_id": sid,
            "unavailable_in_vision": sid in UNAVAILABLE_STRATEGY_IDS,
            "symbols_with_trades": 0,
            "candidate_signals": 0,
            "oos_trades": [],
            "oos_fold_returns": [],
            "per_symbol": {},
            "cost_grid_net_returns": {g["label"]: [] for g in DEFAULT_COST_GRID},
        }
        for sid in STRATEGY_IDS
    }
    baselines_summary: dict[str, Any] = {}

    for sym in syms:
        bars = load_vision_bars(sym, "aggtrades_5m", root=root)
        if not bars:
            bars = load_vision_bars(sym, "klines_5m", root=root)
        metrics = load_vision_bars(sym, "metrics_5m", root=root)
        funding = load_vision_bars(sym, "funding", root=root)
        if not funding:
            try:
                from yq.research.dataset_engine import load_funding as _load_hist_funding
                funding = _load_hist_funding(sym).get("records") or []
            except Exception:
                funding = []

        if len(bars) < warmup_bars + 100:
            per_symbol_summary[sym] = {
                "status": "INSUFFICIENT_DATA",
                "bars": len(bars),
                "metrics_rows": len(metrics),
                "funding_rows": len(funding),
            }
            continue

        # Normalize bar fields for simulate_orderflow_signals
        bt_bars = [
            {
                "open_time": int(b["open_time"]),
                "close_time": int(b["close_time"]),
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "volume": float(b.get("volume") or 0.0),
            }
            for b in bars
        ]
        ts_list = [b["open_time"] for b in bt_bars]
        folds_info = make_walk_forward_folds(
            len(bt_bars),
            ts_list,
            n_folds=n_folds,
            min_train_obs=max(warmup_bars, len(bt_bars) // 4),
            purge=purge_bars,
            embargo=embargo_bars,
            expanding=True,
        )
        gen = generate_symbol_signals(sym, bars, metrics=metrics, funding=funding, warmup_bars=warmup_bars)

        # Baselines on same 5m bars
        b_cfg = OrderFlowExecutionConfig(
            symbol=sym, starting_equity=starting_equity, interval_minutes=5, label="HISTORICAL_BINANCE_VISION"
        )
        sym_baselines = {}
        for bname in ("buy_and_hold", "flat", "momentum", "mean_reversion", "random_entry"):
            bres = run_baseline_backtest(bname, bt_bars, symbol=sym, interval="5m", starting_equity=starting_equity)
            m = bres.get("metrics") or {}
            net_ret = m.get("total_net_return_pct")
            if net_ret is None:
                net_ret = m.get("net_return_pct")
            sym_baselines[bname] = {
                "trades": len(bres.get("trades") or []),
                "net_return_pct": net_ret,
                "max_drawdown_pct": m.get("max_drawdown_pct"),
            }
        baselines_summary[sym] = sym_baselines

        per_symbol_summary[sym] = {
            "status": "EVALUATED",
            "bars": len(bars),
            "span_days": round((bt_bars[-1]["close_time"] - bt_bars[0]["open_time"]) / 86_400_000.0, 3),
            "metrics_rows": len(metrics),
            "funding_rows": len(funding),
            "folds": len(folds_info.get("folds") or []),
            "regime_counts": gen["regime_counts"],
            "total_candidate_signals": sum(len(v) for v in gen["signals_by_strategy"].values()),
        }

        # Evaluate each strategy on OOS folds
        folds = folds_info.get("folds") or []
        for sid in STRATEGY_IDS:
            agg = per_strategy_agg[sid]
            sigs = gen["signals_by_strategy"][sid]
            agg["candidate_signals"] += len(sigs)

            if sid in UNAVAILABLE_STRATEGY_IDS or not folds:
                agg["per_symbol"][sym] = {
                    "candidate_signals": len(sigs),
                    "oos_trades": 0,
                    "status": "UNAVAILABLE_IN_VISION_ARCHIVE" if sid in UNAVAILABLE_STRATEGY_IDS else "INSUFFICIENT_DATA",
                }
                continue

            # Collect strictly OOS signals across all chronological folds
            oos_trades_sym: list[dict[str, Any]] = []
            fold_nets: list[float] = []
            oos_sigs_all: list[dict[str, Any]] = []
            for f in folds:
                t_start = f["test_start_idx"]
                t_end = f["test_end_idx"]
                fold_bars = bt_bars[t_start : t_end + 1]
                fold_sigs = [s for s in sigs if t_start <= int(s["bar_idx"]) <= t_end]
                oos_sigs_all.extend(fold_sigs)
                bt = simulate_orderflow_signals(fold_sigs, fold_bars, b_cfg)
                f_trades = bt.get("trades") or []
                oos_trades_sym.extend(f_trades)
                m = bt.get("metrics") or {}
                fold_nets.append(float(m.get("net_return_pct") or 0.0))

            # Full OOS cost sensitivity on combined OOS bars from first test fold onward
            first_oos_idx = folds[0]["test_start_idx"]
            oos_bars_span = bt_bars[first_oos_idx:]
            cs = orderflow_cost_sensitivity(
                oos_sigs_all,
                oos_bars_span,
                base_cfg=b_cfg,
                cost_grid=DEFAULT_COST_GRID,
            )
            cs_map: dict[str, Any] = {}
            for row in extract_cost_grid_rows(cs):
                lbl = str(row.get("label") or "")
                if not lbl:
                    continue
                nr = float(row.get("net_return_pct") or 0.0)
                cs_map[lbl] = nr
                if lbl in agg["cost_grid_net_returns"]:
                    agg["cost_grid_net_returns"][lbl].append(nr)

            if oos_trades_sym:
                agg["symbols_with_trades"] += 1
                agg["oos_trades"].extend(oos_trades_sym)
            agg["oos_fold_returns"].extend(fold_nets)

            wins = sum(1 for t in oos_trades_sym if float(t.get("net_pnl") or 0.0) > 0)
            net_pnl = sum(float(t.get("net_pnl") or 0.0) for t in oos_trades_sym)
            agg["per_symbol"][sym] = {
                "candidate_signals": len(sigs),
                "oos_trades": len(oos_trades_sym),
                "win_rate_pct": round(wins / len(oos_trades_sym) * 100.0, 2) if oos_trades_sym else None,
                "net_pnl_usd": round(net_pnl, 4),
                "fold_net_returns_pct": [round(x, 4) for x in fold_nets],
                "cost_grid_net_return_pct": cs_map,
            }

    # Build ranked strategy leaderboard
    leaderboard_rows: list[dict[str, Any]] = []
    for sid in STRATEGY_IDS:
        agg = per_strategy_agg[sid]
        trades = agg["oos_trades"]
        n_tr = len(trades)
        if agg["unavailable_in_vision"]:
            leaderboard_rows.append({
                "strategy_id": sid,
                "status": "UNAVAILABLE_IN_VISION_ARCHIVE",
                "promotion_status": "INSUFFICIENT_DATA",
                "candidate_signals": 0,
                "oos_trades": 0,
                "win_rate_pct": None,
                "profit_factor": None,
                "expectancy_net_usd": None,
                "net_pnl_usd": 0.0,
                "max_drawdown_pct": 0.0,
                "cost_base_avg_return_pct": None,
                "note": "Requires live L2 orderbook or multi-venue feed (not in Vision archives).",
                "per_symbol": agg["per_symbol"],
            })
            continue

        # Compute cumulative equity curve & drawdown on OOS trade sequence
        eq = starting_equity
        peak = eq
        max_dd = 0.0
        eq_curve: list[tuple[int, float]] = [(0, eq)]
        for t in sorted(trades, key=lambda x: int(x.get("exit_ts") or 0)):
            eq += float(t.get("net_pnl") or 0.0)
            eq_curve.append((int(t.get("exit_ts") or 0), eq))
            if eq > peak:
                peak = eq
            dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd

        stat = evaluate_statistical_validation(trades, eq_curve, n_trials=len(STRATEGY_IDS))
        wins = [float(t.get("net_pnl") or 0.0) for t in trades if float(t.get("net_pnl") or 0.0) > 0]
        losses = [abs(float(t.get("net_pnl") or 0.0)) for t in trades if float(t.get("net_pnl") or 0.0) <= 0]
        gross_wins = sum(wins)
        gross_losses = sum(losses)
        pf = (gross_wins / gross_losses) if gross_losses > 0 else (float("inf") if gross_wins > 0 else 0.0)
        net_pnl = sum(float(t.get("net_pnl") or 0.0) for t in trades)
        exp_net = (net_pnl / n_tr) if n_tr > 0 else 0.0
        wr = (len(wins) / n_tr * 100.0) if n_tr > 0 else None

        base_rets = agg["cost_grid_net_returns"].get("base") or []
        high_rets = agg["cost_grid_net_returns"].get("high") or []
        cost_base_avg = round(_mean(base_rets), 4) if base_rets else None
        cost_high_avg = round(_mean(high_rets), 4) if high_rets else None

        promo_ev = {
            "trades": n_tr,
            "independent_observations": n_tr,
            "oos_trades": n_tr,
            "folds": n_folds,
            "expectancy_net_usd": exp_net,
            "profit_factor_net": pf if math.isfinite(pf) else 99.0,
            "max_drawdown_pct": max_dd,
            "dsr": (stat.get("deflated_sharpe") or {}).get("dsr") if isinstance(stat.get("deflated_sharpe"), dict) else None,
            "pbo": None,
            "oos_positive": net_pnl > 0,
            "cost_sensitivity_positive": (cost_base_avg is not None and cost_base_avg > 0),
            "data_quality_ok": True,
        }
        cls = classify_strategy_status(promo_ev, DEFAULT_PROMOTION_GATES)

        leaderboard_rows.append({
            "strategy_id": sid,
            "status": "EVALUATED",
            "promotion_status": cls.get("status") or "INSUFFICIENT_DATA",
            "promotion_reasons": cls.get("reasons") or [],
            "candidate_signals": agg["candidate_signals"],
            "oos_trades": n_tr,
            "symbols_with_trades": agg["symbols_with_trades"],
            "win_rate_pct": round(wr, 2) if wr is not None else None,
            "profit_factor": round(pf, 3) if math.isfinite(pf) else None,
            "expectancy_net_usd": round(exp_net, 4) if n_tr > 0 else None,
            "net_pnl_usd": round(net_pnl, 4),
            "max_drawdown_pct": round(max_dd, 2),
            "cost_base_avg_return_pct": cost_base_avg,
            "cost_high_avg_return_pct": cost_high_avg,
            "statistical_status": stat.get("status"),
            "per_symbol": agg["per_symbol"],
        })

    # Rank by net_pnl_usd descending (evaluated with trades first)
    leaderboard_rows.sort(
        key=lambda r: (
            1 if r["oos_trades"] > 0 else 0,
            float(r["expectancy_net_usd"] or -1e9),
            float(r["net_pnl_usd"] or -1e9),
        ),
        reverse=True,
    )

    paper_eligible = [r["strategy_id"] for r in leaderboard_rows if r["promotion_status"] == "PAPER_ELIGIBLE"]
    positive_oos = [r["strategy_id"] for r in leaderboard_rows if r["oos_trades"] > 0 and (r["net_pnl_usd"] or 0.0) > 0]

    return {
        "phase": "phase14_5",
        "engine_version": VISION_WF_VERSION,
        "backtest_engine_version": BACKTEST_ENGINE_VERSION,
        "walk_forward_version": WALK_FORWARD_VERSION,
        "promotion_framework_version": PROMOTION_FRAMEWORK_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "live_authorized": "UNREACHABLE",
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "unavailable_groups_in_vision": list(UNAVAILABLE_IN_VISION_ARCHIVE),
        "symbols": syms,
        "per_symbol": per_symbol_summary,
        "baselines_5m": baselines_summary,
        "leaderboard": leaderboard_rows,
        "summary": {
            "total_strategies": len(STRATEGY_IDS),
            "strategies_evaluated_with_trades": sum(1 for r in leaderboard_rows if r["oos_trades"] > 0),
            "total_oos_trades": sum(int(r["oos_trades"] or 0) for r in leaderboard_rows),
            "positive_oos_strategies": positive_oos,
            "paper_eligible_strategies": paper_eligible,
        },
    }


def render_leaderboard_markdown(result: Mapping[str, Any]) -> str:
    lines = [
        "# Phase 14.5 — Order-Flow Strategy Walk-Forward Leaderboard",
        "",
        f"Generated: `{result.get('generated_at_utc')}`  ",
        f"Data Mode: `{result.get('data_mode')}` (5m aggTrades order-flow bars + metrics OI + funding)  ",
        f"Safety: `LIVE_AUTHORIZED = {result.get('live_authorized')}`",
        "",
        "| Rank | Strategy | Status | OOS Trades | Win Rate | Profit Factor | Expectancy ($) | Net PnL ($) | Max DD | Base Cost Avg % |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for idx, r in enumerate(result.get("leaderboard") or [], start=1):
        wr = f"{r['win_rate_pct']:.1f}%" if r.get("win_rate_pct") is not None else "—"
        pf = f"{r['profit_factor']:.2f}" if r.get("profit_factor") is not None else "—"
        exp = f"{r['expectancy_net_usd']:.3f}" if r.get("expectancy_net_usd") is not None else "—"
        bc = f"{r['cost_base_avg_return_pct']:.2f}%" if r.get("cost_base_avg_return_pct") is not None else "—"
        lines.append(
            f"| {idx} | `{r['strategy_id']}` | `{r['promotion_status']}` | {r['oos_trades']} | {wr} | {pf} | {exp} | {r['net_pnl_usd']:.2f} | {r['max_drawdown_pct']:.2f}% | {bc} |"
        )
    s = result.get("summary") or {}
    lines.extend([
        "",
        "## Summary",
        f"- Total OOS trades across all strategies: **{s.get('total_oos_trades', 0)}**",
        f"- Strategies with positive net OOS PnL: `{s.get('positive_oos_strategies', [])}`",
        f"- Strategies passing full `PAPER_ELIGIBLE` gates: `{s.get('paper_eligible_strategies', [])}`",
        f"- Strategies unavailable in Vision archives (require live L2 / multi-venue): `{list(UNAVAILABLE_STRATEGY_IDS)}`",
    ])
    return "\n".join(lines) + "\n"
