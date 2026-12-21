"""Phase 4 tests: strategies, MTF alignment, council, backtest, validation & PBO."""
from __future__ import annotations

import math
import random

import pytest

from yq.research.backtest import BacktestConfig, estimate_l2_execution, run_research_backtest
from yq.research.council import evaluate_strategy_council
from yq.research.strategies import (
    STRATEGY_SPECS,
    StrategySignal,
    evaluate_all_strategies,
    multi_timeframe_analysis,
    resample_closed_candles,
)
from yq.research.validation import (
    bootstrap_ci,
    chronological_split,
    deflated_sharpe_ratio,
    detect_label_overlap,
    detect_lookahead_leakage,
    estimate_pbo,
    monte_carlo_trade_sequence,
    multiple_testing_correction,
    parameter_sensitivity,
    purged_walk_forward_splits,
)


def _candles(n: int = 240, drift: float = 0.001, vol: float = 0.004, step_ms: int = 300_000) -> list[dict]:
    rng = random.Random(7)
    px = 100.0
    t0 = 1_700_000_000_000
    t0 = (t0 // 3_600_000) * 3_600_000  # align cleanly to hour boundary
    out = []
    for i in range(n):
        o = px
        c = px * math.exp(drift + rng.gauss(0, vol))
        out.append({
            "open_time": t0 + i * step_ms,
            "close_time": t0 + (i + 1) * step_ms,
            "open": o, "high": max(o, c) * 1.002, "low": min(o, c) * 0.998, "close": c,
            "volume": 50.0 + abs(rng.gauss(0, 10.0)),
        })
        px = c
    return out


def test_strategies_determinism_and_abstention():
    cs = _candles(120)
    assert len(STRATEGY_SPECS) == 10
    s1 = evaluate_all_strategies({"candles": cs}, symbol="BTCUSDT")
    s2 = evaluate_all_strategies({"candles": cs}, symbol="BTCUSDT")
    assert len(s1) == 10
    assert [x.to_dict() for x in s1] == [x.to_dict() for x in s2]
    # Book/trade-dependent strategies must emit INSUFFICIENT_DATA when data absent
    by_id = {x.strategy_id: x for x in s1}
    assert by_id["orderflow_imbalance"].signal == "INSUFFICIENT_DATA"
    assert by_id["delta_cvd_divergence"].signal == "INSUFFICIENT_DATA"
    assert by_id["cross_sectional_rs"].signal == "INSUFFICIENT_DATA"
    # Degraded data blocks all strategies
    bad = evaluate_all_strategies({"candles": cs, "data_quality": "STALE"}, symbol="BTCUSDT")
    assert all(x.signal == "INSUFFICIENT_DATA" for x in bad)


def test_mtf_no_htf_lookahead():
    # 5m candles; partial 1h candle at the end must NOT appear in resampled 1h bars
    cs = _candles(18)  # 18 * 5m = 90 minutes = 1 complete 1h + 30m forming
    as_of = cs[-1]["close_time"]
    h1 = resample_closed_candles(cs, "1h", as_of)
    assert len(h1) == 1
    assert h1[0]["close_time"] <= as_of

    # Look-ahead test on multi_timeframe_analysis itself
    cs_long = _candles(200)
    leak = detect_lookahead_leakage(
        lambda sub: multi_timeframe_analysis(sub, timeframes=("5m", "15m", "1h"))["alignment"],
        cs_long,
    )
    assert leak["ok"] is True


def test_council_evidence_redundancy_and_gates():
    s_long1 = StrategySignal("stat_momentum", "1.0", "BTCUSDT", "LONG", 0.7, 0.72, 100.0, 98.0, 104.0, expected_net_bps=25.0)
    s_long2 = StrategySignal("vol_breakout", "1.0", "BTCUSDT", "LONG", 0.65, 0.68, 100.0, 97.5, 105.0, expected_net_bps=20.0)
    s_abstain = StrategySignal("mean_reversion", "1.0", "BTCUSDT", "ABSTAIN", 0.0, 0.0, abstain_reason="NO_EXTREME")

    ok = evaluate_strategy_council([s_long1, s_long2, s_abstain], regime="TREND_UP")
    assert ok["verdict"] == "LONG_CANDIDATE"
    assert ok["risk_approval_required"] is True and ok["abstained_strategies"] == 1

    # Correlation redundancy penalty reduces weight of correlated peer
    corr_res = evaluate_strategy_council(
        [s_long1, s_long2], regime="TREND_UP",
        signal_correlations={("stat_momentum", "vol_breakout"): 0.95},
    )
    assert corr_res["weight_factors"]["stat_momentum"]["redundancy"] < 0.6

    # Stale / bad DQ / shock regime veto
    assert evaluate_strategy_council([s_long1, s_long2], data_quality="STALE")["verdict"] == "INSUFFICIENT_DATA"
    assert evaluate_strategy_council([s_long1, s_long2], data_age_ms=20_000, max_age_ms=15_000)["verdict"] == "INSUFFICIENT_DATA"
    assert evaluate_strategy_council([s_long1, s_long2], regime="EVENT_SHOCK")["verdict"] == "NO_TRADE"

    # Conflicting signals -> NO_TRADE
    s_short = StrategySignal("vol_breakout", "1.0", "BTCUSDT", "SHORT", -0.7, 0.70, 100.0, 102.0, 96.0, expected_net_bps=20.0)
    assert evaluate_strategy_council([s_long1, s_short], regime="RANGE")["verdict"] == "NO_TRADE"


def test_research_backtest_costs_and_inconclusive_flag():
    cs = _candles(140, drift=0.002, vol=0.006)
    triggered = {"done": 0}

    def sig(history):
        if len(history) in (65, 95, 115):
            triggered["done"] += 1
            p = history[-1]["close"]
            return {"side": "LONG", "stop": p * 0.985, "target": p * 1.03, "time_exit_bars": 12}
        return None

    cfg = BacktestConfig(fees_bps_per_side=5.0, slippage_bps_per_side=2.0, spread_bps=1.0,
                         funding_rate_8h=0.0001, impact_k_bps=1.0, min_conclusive_trades=30)
    res = run_research_backtest(cs, sig, cfg)
    assert res["ok"] is True and res["label"] == "HISTORICAL - NOT LIVE"
    m = res["metrics"]
    assert m["trades"] >= 1 and m["statistically_inconclusive"] is True
    assert m["total_fees_usd"] > 0 and m["total_slippage_usd"] > 0
    assert "gross_return_pct" in m and "total_net_return_pct" in m
    # Net return must be strictly less than gross return when costs are positive
    assert m["total_net_return_pct"] < m["gross_return_pct"]
    assert estimate_l2_execution([[99.0, 2.0]], [[101.0, 2.0]], "BUY", 1.0)["ok"] is True
    assert estimate_l2_execution([[99.0, 2.0]], [[101.0, 2.0]], "BUY", 5.0)["ok"] is False


def test_validation_splits_leakage_ci_dsr_pbo():
    sp = chronological_split(100, train_frac=0.6, val_frac=0.2, purge_bars=2, embargo_bars=2)
    assert max(sp["train"]) < min(sp["val"]) and max(sp["val"]) < min(sp["test"])
    assert min(sp["val"]) - max(sp["train"]) >= 5

    folds = purged_walk_forward_splits(120, n_folds=3, min_train_bars=40, purge_bars=3, embargo_bars=2)
    assert len(folds) == 3
    for f in folds:
        assert min(f["test_idx"]) - max(f["train_idx"]) >= 6

    ov = detect_label_overlap([i + 10 for i in range(50)], list(range(30)), list(range(35, 50)))
    assert ov["overlap_detected"] is True
    no_ov = detect_label_overlap([i + 2 for i in range(50)], list(range(30)), list(range(35, 50)))
    assert no_ov["ok"] is True

    ci = bootstrap_ci([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], seed=42)
    assert ci["ok"] is True and ci["ci_low"] <= ci["point"] <= ci["ci_high"]
    mc = monte_carlo_trade_sequence([1.5, -1.0, 2.0, -1.0, 0.5, 1.0, -1.0], runs=200)
    assert mc["ok"] is True and 0.0 <= mc["p_ruin"] <= 1.0

    mt = multiple_testing_correction([0.01, 0.04, 0.20])
    assert mt["ok"] is True and mt["bonferroni_adjusted"][0] == pytest.approx(0.03)
    dsr = deflated_sharpe_ratio(1.8, n_trials=20, n_obs=100)
    assert dsr["ok"] is True and 0.0 <= dsr["dsr"] <= 1.0

    rng = random.Random(1)
    r1 = [rng.gauss(0.0, 0.01) for _ in range(80)]
    r2 = [rng.gauss(0.0, 0.01) for _ in range(80)]
    pbo = estimate_pbo([r1, r2], n_splits=4)
    assert pbo["ok"] is True and 0.0 <= pbo["pbo"] <= 1.0

    ps = parameter_sensitivity([10, 20, 30], lambda p: {"total_return_pct": float(p) - 15.0, "trades": 10})
    assert ps["ok"] is True and ps["positive_fraction"] == pytest.approx(2 / 3, abs=1e-3)
