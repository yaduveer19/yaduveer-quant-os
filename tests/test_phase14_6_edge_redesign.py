"""Phase 14.6 behavioral tests: cost-grid reporting fix, causal order-flow
resampling, v2 regime calibration, untouched holdout chronology, HTF filter,
and the LIVE_AUTHORIZED = UNREACHABLE invariant.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from yq.live_execution import LIVE_AUTHORIZED
from yq.research.orderflow_backtest import (
    DEFAULT_COST_GRID,
    OrderFlowExecutionConfig,
    orderflow_cost_sensitivity,
    simulate_orderflow_signals,
)
from yq.research.vision_redesign import (
    V2_STOP_TARGET,
    build_pit_fused_snapshot_v2,
    build_v2_config,
    classify_orderflow_regime_v2,
    htf_trend_series,
    render_leaderboard_v2_markdown,
    split_holdout,
)
from yq.research.vision_resampler import resample_orderflow_bars, resample_to_timeframe
from yq.research.vision_walkforward import extract_cost_grid_rows, run_vision_walk_forward


# ----------------------------------------------------------------- helpers
def _make_5m_bars(n: int = 24, start: int = 1_700_000_100_000) -> list[dict[str, Any]]:
    # Align to the hour so a 24-bar (2h) series produces exactly two 1h buckets.
    base = (start // 3_600_000) * 3_600_000
    bars = []
    cvd = 0.0
    for i in range(n):
        ot = base + i * 300_000
        o = 100.0 + i
        h = 101.0 + i
        l = 99.0 + i
        c = 100.5 + i
        vol = 10.0 + i
        buy = vol * 0.6
        sell = vol * 0.4
        delta = buy - sell
        cvd += delta
        bars.append({
            "symbol": "BTCUSDT", "venue": "BINANCE", "market_type": "PERP_USDT",
            "open_time": ot, "close_time": ot + 299_999,
            "open": o, "high": h, "low": l, "close": c,
            "volume": vol, "quote_volume": c * vol,
            "buy_vol": buy, "sell_vol": sell, "delta": delta, "cvd": cvd,
            "volume_imbalance": delta / vol,
            "trade_count": 10 + i, "buy_count": 6 + i, "sell_count": 4,
            "vwap": c, "poc_price": c, "vah": h, "val": l,
            "large_trade_delta": 0.1 * i, "large_trade_count": i % 3,
            "absorption_score": 0.2 + 0.01 * i, "footprint_imbalance": 0.1,
            "data_mode": "HISTORICAL_BINANCE_VISION", "source": "binance_vision_aggtrades",
        })
    return bars


# ------------------------------------------------------------ resampler
def test_resample_15m_and_1h_exact_orderflow_aggregation():
    bars = _make_5m_bars(24)
    b15 = resample_orderflow_bars(bars, 15)
    assert len(b15) == 8
    first = b15[0]
    g = bars[:3]
    assert first["open_time"] == g[0]["open_time"]
    assert first["close_time"] == first["open_time"] + 899_999
    assert first["open"] == pytest.approx(g[0]["open"])
    assert first["high"] == pytest.approx(max(x["high"] for x in g))
    assert first["low"] == pytest.approx(min(x["low"] for x in g))
    assert first["close"] == pytest.approx(g[-1]["close"])
    assert first["volume"] == pytest.approx(sum(x["volume"] for x in g))
    assert first["buy_vol"] == pytest.approx(sum(x["buy_vol"] for x in g))
    assert first["sell_vol"] == pytest.approx(sum(x["sell_vol"] for x in g))
    assert first["delta"] == pytest.approx(first["buy_vol"] - first["sell_vol"])
    assert first["cvd"] == pytest.approx(first["delta"])
    assert first["volume_imbalance"] == pytest.approx(first["delta"] / first["volume"], rel=1e-4)
    expected_vwap = sum(x["close"] * x["volume"] for x in g) / sum(x["volume"] for x in g)
    assert first["vwap"] == pytest.approx(expected_vwap, rel=1e-4)
    assert first["val"] <= first["poc_price"] <= first["vah"]
    assert first["large_trade_delta"] == pytest.approx(sum(x["large_trade_delta"] for x in g))
    assert first["source_bars"] == 3
    assert first["data_mode"] == "HISTORICAL_BINANCE_VISION"
    assert first["resampled_from"] == "aggtrades_5m"
    # CVD accumulates across resampled bars.
    assert b15[1]["cvd"] == pytest.approx(b15[0]["cvd"] + b15[1]["delta"])
    # Absorption is volume-weighted across constituents.
    w_abs = sum(x["absorption_score"] * x["volume"] for x in g) / sum(x["volume"] for x in g)
    assert first["absorption_score"] == pytest.approx(w_abs, rel=1e-4)

    b1h = resample_to_timeframe(bars, "1h")
    assert len(b1h) == 2
    h0 = b1h[0]
    g12 = bars[:12]
    assert h0["source_bars"] == 12
    assert h0["open"] == pytest.approx(g12[0]["open"])
    assert h0["close"] == pytest.approx(g12[-1]["close"])
    assert h0["high"] == pytest.approx(max(x["high"] for x in g12))
    assert h0["low"] == pytest.approx(min(x["low"] for x in g12))
    assert h0["volume"] == pytest.approx(sum(x["volume"] for x in g12))
    assert h0["delta"] == pytest.approx(sum(x["delta"] for x in g12))
    expected_vwap_1h = sum(x["close"] * x["volume"] for x in g12) / sum(x["volume"] for x in g12)
    assert h0["vwap"] == pytest.approx(expected_vwap_1h, rel=1e-4)
    assert h0["close_time"] == h0["open_time"] + 3_599_999


def test_resampler_has_no_lookahead():
    bars = _make_5m_bars(24)
    base_15 = resample_orderflow_bars(bars, 15)
    mutated = copy.deepcopy(bars)
    for k in range(6, len(mutated)):
        mutated[k]["close"] *= 7.0
        mutated[k]["high"] *= 8.0
        mutated[k]["low"] *= 0.1
        mutated[k]["volume"] *= 50.0
        mutated[k]["buy_vol"] *= 50.0
        mutated[k]["delta"] = -99999.0
        mutated[k]["absorption_score"] = 0.99
    mut_15 = resample_orderflow_bars(mutated, 15)
    # Buckets covering bars 0..5 must be identical.
    for a, b in zip(base_15[:2], mut_15[:2]):
        for key in ("open", "high", "low", "close", "volume", "buy_vol", "sell_vol",
                    "delta", "cvd", "vwap", "poc_price", "vah", "val", "absorption_score",
                    "large_trade_delta", "volume_imbalance"):
            assert a[key] == b[key]
    # Later bucket did change.
    assert base_15[6]["close"] != mut_15[6]["close"]


def test_resampler_rejects_invalid_timeframe_and_handles_empty():
    assert resample_orderflow_bars([], 15) == []
    assert resample_to_timeframe([], "1h") == []
    with pytest.raises(ValueError):
        resample_orderflow_bars(_make_5m_bars(2), 7)


# ------------------------------------------------- cost-grid reporting fix
def test_extract_cost_grid_rows_reads_backtester_rows_key():
    bars = []
    price = 100.0
    for i in range(60):
        ot = 1_700_000_000_000 + i * 900_000
        bars.append({
            "open_time": ot, "close_time": ot + 899_999,
            "open": price, "high": price + 0.5, "low": price - 0.5,
            "close": price + 0.1, "volume": 100.0,
        })
        price += 0.1
    sigs = [{
        "strategy_id": "of_momentum_continuation", "symbol": "BTCUSDT",
        "ts_ms": bars[10]["close_time"], "side": "LONG",
        "stop": bars[10]["close"] - 1.0, "target": bars[10]["close"] + 2.0,
        "time_exit_minutes": 60, "confidence": 0.6,
    }]
    cfg = OrderFlowExecutionConfig(symbol="BTCUSDT", interval_minutes=15, starting_equity=1000.0)
    cs = orderflow_cost_sensitivity(sigs, bars, base_cfg=cfg, cost_grid=DEFAULT_COST_GRID)
    # The backtester stores metric rows under "rows" (the original bug looked for "grid").
    assert "rows" in cs and "grid" not in cs
    rows = extract_cost_grid_rows(cs)
    assert len(rows) == 4
    labels = [r["label"] for r in rows]
    assert labels == ["low", "base", "high", "stress"]
    assert all(r["trades"] and r["trades"] > 0 for r in rows)
    assert all(isinstance(r["net_return_pct"], (int, float)) and math.isfinite(r["net_return_pct"]) for r in rows)
    assert all(r["net_return_pct"] is not None for r in rows)
    # Cost drag is monotonic: higher cost tiers cannot earn more net return than lower tiers.
    nets = [float(r["net_return_pct"]) for r in rows]
    assert nets[0] >= nets[1] >= nets[2] >= nets[3]


def _synthetic_vision_bars(n: int = 700) -> list[dict[str, Any]]:
    base = 1_700_000_000_000
    base = (base // 300_000) * 300_000
    bars = []
    price = 100.0
    cvd = 0.0
    for i in range(n):
        ot = base + i * 300_000
        step = 0.25 if (i // 25) % 2 == 0 else -0.22
        o = price
        c = max(10.0, price + step)
        h = max(o, c) + 0.15
        l = min(o, c) - 0.15
        vol = 100.0 + (i % 10) * 15.0
        imb = 0.45 if step > 0 else -0.45
        delta = vol * imb
        cvd += delta
        bars.append({
            "symbol": "BTCUSDT", "venue": "BINANCE", "market_type": "PERP_USDT",
            "open_time": ot, "close_time": ot + 299_999,
            "open": o, "high": h, "low": l, "close": c,
            "volume": vol, "quote_volume": vol * c,
            "buy_vol": vol * (1 + imb) / 2, "sell_vol": vol * (1 - imb) / 2,
            "delta": delta, "cvd": cvd, "volume_imbalance": imb,
            "vwap": c, "poc_price": c, "vah": h, "val": l,
            "absorption_score": 0.42 if i % 11 == 0 else 0.10,
            "large_trade_delta": delta * 0.1, "trade_count": 50,
            "data_mode": "HISTORICAL_BINANCE_VISION", "source": "binance_vision_aggtrades",
        })
        price = c
    return bars


def test_walkforward_leaderboard_populates_numeric_cost_base_avg(tmp_path: Path):
    bars = _synthetic_vision_bars(700)
    metrics = []
    for i, b in enumerate(bars):
        metrics.append({
            "symbol": "BTCUSDT", "event_ts_ms": b["open_time"],
            "open_interest": 100_000.0 * (1.0 + 0.002 * i),
            "open_interest_value": 1_000_000.0,
            "data_mode": "HISTORICAL_BINANCE_VISION", "source": "binance_vision_metrics",
        })
    funding = [{
        "symbol": "BTCUSDT", "event_ts_ms": bars[0]["open_time"] - 1,
        "funding_rate": 0.0001, "mark_price": bars[0]["close"],
        "data_mode": "HISTORICAL_REST", "source": "binance_fapi_fundingRate",
    }]
    root = tmp_path / "vision"
    for kind, recs in (("aggtrades_5m", bars), ("metrics_5m", metrics), ("funding", funding)):
        d = root / kind / "BTCUSDT"
        d.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(recs), d / "synthetic.parquet")

    res = run_vision_walk_forward(
        ["BTCUSDT"], vision_root=root, n_folds=4, purge_bars=6, embargo_bars=6, warmup_bars=50,
    )
    rows = {r["strategy_id"]: r for r in res["leaderboard"]}
    traded = [r for r in rows.values() if (r.get("oos_trades") or 0) > 0]
    assert traded, "synthetic data should generate OOS trades for at least one strategy"
    for r in traded:
        assert r["cost_base_avg_return_pct"] is not None, f"{r['strategy_id']} missing cost_base_avg_return_pct"
        assert isinstance(r["cost_base_avg_return_pct"], (int, float))
        assert r["cost_high_avg_return_pct"] is not None
    # Baselines now use the corrected metric key (total_net_return_pct).
    bh = res["baselines_5m"]["BTCUSDT"]["momentum"]
    assert bh["net_return_pct"] is not None


# -------------------------------------------------- v2 regime calibration
def _trend_features() -> dict[str, Any]:
    return {
        "price_context_ret_20": 0.015,
        "price_context_ret_60": 0.03,
        "session_vwap_dev_bps": 25.0,
        "mtf_alignment": "ALIGNED_BULL",
        "realized_vol_ratio": 0.95,
        "price_context_atr_pct": 0.55,
        "volume_imbalance": 0.05,
        "orderflow_momentum": 0.02,
        "cvd_slope_norm": 0.05,
        "delta_divergence": 0.0,
        "oi_change_pct": 0.10,
        "funding_8h_pct": 0.01,
        "basis_bps": 76.0,
        "basis_fresh": False,
    }


def test_v2_regime_calibration_blocks_mild_derivatives_and_flags_extreme():
    f = _trend_features()
    mild = classify_orderflow_regime_v2(f, quality_score=0.85, symbol="BTCUSDT")
    assert mild["regime"] != "DERIVATIVES_DRIVEN"
    assert mild["regime"] == "TRENDING_BULLISH"
    assert mild["calibration"]["stale_basis_ignored"] is True
    assert mild["calibration"]["derivatives_extreme"] is False

    # Extreme OI (>= 0.5%) is a genuine dislocation.
    f_oi = dict(f, oi_change_pct=0.80)
    r_oi = classify_orderflow_regime_v2(f_oi, quality_score=0.85, symbol="BTCUSDT")
    assert r_oi["regime"] == "DERIVATIVES_DRIVEN"
    assert "OI_CHANGE_EXTREME" in r_oi["calibration"]["derivative_flags"]

    # Extreme funding (>= 0.03%) is a genuine dislocation.
    f_fund = dict(f, funding_8h_pct=0.05)
    r_fund = classify_orderflow_regime_v2(f_fund, quality_score=0.85, symbol="BTCUSDT")
    assert r_fund["regime"] == "DERIVATIVES_DRIVEN"
    assert "FUNDING_EXTREME" in r_fund["calibration"]["derivative_flags"]

    # A fresh, real basis dislocation also flags.
    f_basis = dict(f, basis_bps=25.0, basis_fresh=True)
    r_basis = classify_orderflow_regime_v2(f_basis, quality_score=0.85, symbol="BTCUSDT")
    assert r_basis["regime"] == "DERIVATIVES_DRIVEN"


def test_v2_regime_distribution_is_non_degenerate():
    cases = {
        "trend_up": _trend_features(),
        "trend_down": {**_trend_features(), "price_context_ret_20": -0.015,
                       "price_context_ret_60": -0.03, "session_vwap_dev_bps": -25.0,
                       "mtf_alignment": "ALIGNED_BEAR", "oi_change_pct": -0.1},
        "high_vol": {**_trend_features(), "price_context_ret_20": 0.0,
                     "price_context_ret_60": 0.0, "session_vwap_dev_bps": 0.0,
                     "mtf_alignment": "CONFLICTING", "price_context_atr_pct": 2.2,
                     "realized_vol_ratio": 1.0},
        "vol_expansion": {**_trend_features(), "price_context_ret_20": 0.0,
                          "price_context_ret_60": 0.0, "session_vwap_dev_bps": 0.0,
                          "mtf_alignment": "CONFLICTING", "realized_vol_ratio": 1.6,
                          "price_context_atr_pct": 0.8},
        "sideways": {**_trend_features(), "price_context_ret_20": 0.0,
                     "price_context_ret_60": 0.0, "session_vwap_dev_bps": 0.0,
                     "mtf_alignment": "CONFLICTING", "realized_vol_ratio": 1.0,
                     "price_context_atr_pct": 0.35, "volume_imbalance": 0.0,
                     "oi_change_pct": 0.0},
    }
    labels = {name: classify_orderflow_regime_v2(f, quality_score=0.85)["regime"] for name, f in cases.items()}
    assert labels["trend_up"] == "TRENDING_BULLISH"
    assert labels["trend_down"] == "TRENDING_BEARISH"
    assert "DERIVATIVES_DRIVEN" not in labels.values()
    assert len(set(labels.values())) >= 3


def test_v2_snapshot_ignores_stale_funding_mark_price_for_basis():
    bars5 = _synthetic_vision_bars(480)
    bars15 = resample_orderflow_bars(bars5, 15)
    assert len(bars15) >= 100
    metrics = [{"event_ts_ms": b["open_time"], "open_interest": 100_000.0 + i * 10.0}
               for i, b in enumerate(bars5)]
    funding = [{"event_ts_ms": bars5[0]["open_time"] - 1, "funding_rate": 0.0001,
                "mark_price": bars5[0]["close"] * 0.99}]
    mts = [m["event_ts_ms"] for m in metrics]
    fts = [f["event_ts_ms"] for f in funding]
    snap = build_pit_fused_snapshot_v2(
        "BTCUSDT", bars15, 60, interval_minutes=15,
        metrics=metrics, metrics_ts=mts, funding=funding, funding_ts=fts,
    )
    assert snap["features"]["basis_bps"] is None
    assert snap["features"]["basis_fresh"] is False
    assert "STALE_FUNDING_MARK_IGNORED" in snap["provenance"]["basis_note"]
    reg = classify_orderflow_regime_v2(snap["features"], quality_score=snap["quality"]["score"])
    assert reg["regime"] != "DERIVATIVES_DRIVEN"
    # Strict causality: mutating future bars does not change the snapshot.
    mutated = copy.deepcopy(bars15)
    for k in range(61, len(mutated)):
        mutated[k]["close"] *= 4.0
        mutated[k]["volume"] *= 20.0
        mutated[k]["delta"] = -99999.0
    snap2 = build_pit_fused_snapshot_v2(
        "BTCUSDT", mutated, 60, interval_minutes=15,
        metrics=metrics, metrics_ts=mts, funding=funding, funding_ts=fts,
    )
    assert snap["features"] == snap2["features"]


def test_v2_config_respects_stop_target_rr_and_horizon_bounds():
    for tm, lo_t, hi_t in ((15, 180, 360), (60, 360, 720)):
        cfg = build_v2_config(tm)
        assert cfg["min_reward_risk"] >= 1.5
        assert cfg["of_oi_price_interaction"]["oi_change_min_pct"] >= 0.5
        for sid, (stop, target, t15, t60) in V2_STOP_TARGET.items():
            sc = cfg[sid]
            assert 1.8 <= sc["stop_atr_mult"] <= 2.5
            assert 3.0 <= sc["target_atr_mult"] <= 4.5
            assert sc["target_atr_mult"] / sc["stop_atr_mult"] >= 1.5
            assert lo_t <= sc["time_exit_minutes"] <= hi_t
        assert cfg["v2_cooldown_minutes"] > 0


def test_htf_trend_filter_is_causal_and_uses_only_closed_bars():
    htf = []
    base_open = 1_700_000_000_000
    base_open = (base_open // 3_600_000) * 3_600_000
    for j in range(10):
        ot = base_open + j * 3_600_000
        htf.append({"open_time": ot, "close_time": ot + 3_599_999,
                    "open": 100.0 + j, "high": 101.0 + j, "low": 99.0 + j,
                    "close": 100.5 + j, "volume": 10.0})
    base = [{"open_time": base_open + j * 900_000, "close_time": base_open + j * 900_000 + 899_999}
            for j in range(28)]
    trends = htf_trend_series(base, htf, sma_period=3)
    # At base bar ending 10:14:59, only the 09:00 hourly bar is closed.
    assert trends[0] == "NEUTRAL"  # only 1 closed HTF bar; SMA(3) not ready
    assert trends[11] in ("BULL", "NEUTRAL")
    # Mutating future HTF bars must not change earlier base trend values.
    mutated_htf = copy.deepcopy(htf)
    for k in range(6, len(mutated_htf)):
        mutated_htf[k]["close"] = 1.0
        mutated_htf[k]["open"] = 1.0
        mutated_htf[k]["high"] = 1.0
        mutated_htf[k]["low"] = 1.0
    trends2 = htf_trend_series(base, mutated_htf, sma_period=3)
    # Base bars that close before the 6th HTF bar closes are unaffected.
    cutoff = htf[6]["close_time"]
    for i, b in enumerate(base):
        if b["close_time"] < cutoff:
            assert trends[i] == trends2[i]


# ----------------------------------------- untouched holdout chronology
def test_holdout_is_strictly_after_walkforward_and_folds():
    from yq.research.orderflow_backtest import make_walk_forward_folds

    base = 1_700_000_000_000
    base = (base // 900_000) * 900_000
    bars = []
    for i in range(1000):
        ot = base + i * 900_000
        bars.append({"open_time": ot, "close_time": ot + 899_999,
                     "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 50.0})
    sp = split_holdout(bars, 0.30)
    assert sp["strictly_after"] is True
    assert sp["holdout_start_ts_ms"] > sp["walkforward_end_ts_ms"]
    assert sp["split_idx"] == 700
    assert len(sp["holdout_bars"]) == 300
    folds = make_walk_forward_folds(
        len(sp["walkforward_bars"]), [b["open_time"] for b in sp["walkforward_bars"]],
        n_folds=4, min_train_obs=175, purge=6, embargo=6, expanding=True,
    )["folds"]
    assert len(folds) == 4
    for f in folds:
        assert f["test_end_idx"] < sp["split_idx"]
        assert sp["walkforward_bars"][f["test_end_idx"]]["close_time"] < sp["holdout_start_ts_ms"]


def test_v2_maker_limit_fill_requires_next_bar_touch():
    bars = []
    ot0 = 1_700_000_000_000 - (1_700_000_000_000 % 900_000)
    # Bar 0 signal bar; bar 1 opens above the limit and never trades down to it -> no fill.
    bars.append({"open_time": ot0, "close_time": ot0 + 899_999, "open": 100.0,
                 "high": 101.0, "low": 99.5, "close": 100.0, "volume": 10.0})
    bars.append({"open_time": ot0 + 900_000, "close_time": ot0 + 1_799_999, "open": 101.0,
                 "high": 103.0, "low": 100.5, "close": 102.0, "volume": 10.0})
    bars.append({"open_time": ot0 + 1_800_000, "close_time": ot0 + 2_699_999, "open": 102.0,
                 "high": 104.0, "low": 101.5, "close": 103.0, "volume": 10.0})
    bars.append({"open_time": ot0 + 2_700_000, "close_time": ot0 + 3_599_999, "open": 103.0,
                 "high": 105.0, "low": 102.5, "close": 104.0, "volume": 10.0})
    sig = {
        "strategy_id": "of_momentum_continuation", "symbol": "BTCUSDT",
        "ts_ms": bars[0]["close_time"], "side": "LONG", "stop": 98.0, "target": 106.0,
        "limit_price": 100.0, "time_exit_minutes": 60, "confidence": 0.6,
    }
    cfg = OrderFlowExecutionConfig(symbol="BTCUSDT", interval_minutes=15, entry_order_type="limit")
    res = simulate_orderflow_signals([sig], bars, cfg)
    assert res["trade_count"] == 0
    assert res["expired_count"] >= 1

    # Now bar 1 trades down through the limit -> maker fill occurs.
    bars2 = copy.deepcopy(bars)
    bars2[1]["low"] = 99.5
    res2 = simulate_orderflow_signals([sig], bars2, cfg)
    assert res2["trade_count"] == 1
    assert res2["trades"][0]["entry_order_type"] == "limit"
    assert res2["trades"][0]["entry"] == pytest.approx(100.0)

    # Market entry fills at the next bar open in the same scenario.
    cfg_m = OrderFlowExecutionConfig(symbol="BTCUSDT", interval_minutes=15, entry_order_type="market")
    res_m = simulate_orderflow_signals([sig], bars, cfg_m)
    assert res_m["trade_count"] == 1
    assert res_m["trades"][0]["entry_order_type"] == "market"


# ------------------------------------------------- invariant
def test_live_authorized_remains_unreachable_phase14_6():
    assert LIVE_AUTHORIZED == "UNREACHABLE"
    md = render_leaderboard_v2_markdown({
        "generated_at_utc": "2026-12-24T00:00:00Z",
        "data_mode": "HISTORICAL_BINANCE_VISION",
        "live_authorized": "UNREACHABLE",
        "protocol": {"split": "70/30"},
        "leaderboard": [],
        "summary": {
            "verdict": "NO_VALIDATED_POSITIVE_EDGE",
            "verdict_criteria": "test",
            "holdout_passing_edge": [],
        },
    })
    assert "LIVE_AUTHORIZED = UNREACHABLE" in md
    assert "NO_VALIDATED_POSITIVE_EDGE" in md
