"""Phase 4 reproducible offline research benchmark (DETERMINISTIC SYNTHETIC DATA).

Evaluates the Phase 4 research pipeline end-to-end on a seeded synthetic series
(clearly labelled SYNTHETIC - NOT REAL MARKET DATA, never a profitability claim):
  - Feature extraction & zero look-ahead check
  - Regime engine & Bayesian candidate
  - Multi-timeframe alignment
  - Research strategies + Council aggregation
  - Research backtest (gross vs net, fees/spread/slippage/funding)
  - ML baseline vs candidate models (chronological purged split, Platt calibration)
  - Portfolio risk snapshot & theoretical Capital Challenge simulation
  - Live execution readiness blockers + CPU/RSS measurement

Run:
    .venv/Scripts/python.exe scripts/phase4_research_eval.py
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import psutil  # noqa: E402

from yq.research import RESEARCH_CALC_VERSION, RESEARCH_SCHEMA_VERSION  # noqa: E402
from yq.research.backtest import BacktestConfig, run_research_backtest  # noqa: E402
from yq.research.council import evaluate_strategy_council  # noqa: E402
from yq.research.execution_readiness import readiness_assessment  # noqa: E402
from yq.research.features import compute_feature_vector, log_returns  # noqa: E402
from yq.research.ml import build_tabular_dataset, train_and_compare_models  # noqa: E402
from yq.research.portfolio import analyze_portfolio, simulate_challenge  # noqa: E402
from yq.research.regime import bayesian_regime_filter, classify_regime  # noqa: E402
from yq.research.strategies import evaluate_all_strategies, multi_timeframe_analysis  # noqa: E402
from yq.research.validation import detect_lookahead_leakage, estimate_pbo  # noqa: E402


def gen_synthetic_candles(n: int = 360, seed: int = 2026) -> list[dict]:
    """Seeded regime-switching random walk (SYNTHETIC ONLY)."""
    rng = random.Random(seed)
    px = 50_000.0
    t0 = (1_700_000_000_000 // 3_600_000) * 3_600_000
    step = 900_000  # 15m
    out = []
    for i in range(n):
        phase = (i // 60) % 3
        drift = 0.0006 if phase == 0 else (-0.0005 if phase == 1 else 0.0)
        vol = 0.004 if phase != 2 else 0.003
        o = px
        c = px * math.exp(drift + rng.gauss(0, vol))
        h = max(o, c) * (1.0 + abs(rng.gauss(0, vol * 0.4)))
        l = min(o, c) * (1.0 - abs(rng.gauss(0, vol * 0.4)))
        out.append({
            "open_time": t0 + i * step,
            "close_time": t0 + (i + 1) * step,
            "open": o, "high": h, "low": l, "close": c,
            "volume": 100.0 + abs(rng.gauss(0, 25.0)),
        })
        px = c
    return out


def main() -> int:
    t0 = time.perf_counter()
    proc = psutil.Process(os.getpid())
    candles = gen_synthetic_candles(360, seed=2026)

    fv = compute_feature_vector(candles, symbol="BTCUSDT", source="synthetic_seed_2026")
    leak = detect_lookahead_leakage(lambda cs: compute_feature_vector(cs)["features"]["ret_10"], candles[:200])
    reg = classify_regime(candles, symbol="BTCUSDT")
    bayes = bayesian_regime_filter(log_returns([c["close"] for c in candles]))
    mtf = multi_timeframe_analysis(candles, timeframes=("15m", "1h", "4h"))
    strats = evaluate_all_strategies({"candles": candles, "features": fv["features"], "regime": reg})
    council = evaluate_strategy_council(strats, regime=reg["regime"], mtf_disagreements=mtf["disagreements"])

    # Run candle-only research backtests for 3 baseline strategies (honest net vs gross)
    bt_results = {}
    for sid in ("stat_momentum", "mean_reversion", "vol_breakout"):
        def _sig(hist, _sid=sid):
            sub_r = classify_regime(hist)
            sub_s = evaluate_all_strategies({"candles": hist, "regime": sub_r})
            for s in sub_s:
                if s.strategy_id == _sid and s.signal in ("LONG", "SHORT"):
                    return {"side": s.signal, "stop": s.stop, "target": s.target,
                            "time_exit_bars": s.time_exit_bars, "reasons": s.reasons}
            return None

        bt = run_research_backtest(
            candles, _sig,
            BacktestConfig(symbol="BTCUSDT", interval="15m", starting_equity=1000.0,
                           fees_bps_per_side=5.0, spread_bps=1.0, slippage_bps_per_side=2.0,
                           funding_rate_8h=0.0001, warmup=60),
        )
        bt_results[sid] = bt["metrics"] if bt.get("ok") else {"error": bt.get("reason")}

    ds = build_tabular_dataset(candles, horizon=5, threshold_bps=10.0, lookback=30)
    ml = train_and_compare_models(ds, seed=42)

    # PBO sanity check across 3 synthetic trial return series
    rng = random.Random(42)
    pbo = estimate_pbo([[rng.gauss(0, 0.01) for _ in range(120)] for _ in range(3)], n_splits=4)

    portfolio = analyze_portfolio(
        [{"symbol": "BTCUSDT", "side": "LONG", "qty": 0.005, "entry": 50000.0, "stop": 49000.0}],
        equity_usd=1000.0,
        funding_rates_8h={"BTCUSDT": 0.0001},
    )
    ch_cons = simulate_challenge(win_rate=0.55, reward_risk=1.5, risk_per_trade_pct=1.0, runs=2000, seed=42)
    ch_75 = simulate_challenge(win_rate=0.75, reward_risk=2.0, risk_per_trade_pct=1.0, runs=2000, seed=42)
    readiness = readiness_assessment()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    rss_mb = round(proc.memory_info().rss / (1024 ** 2), 2)

    result = {
        "label": "SYNTHETIC DETERMINISTIC BENCHMARK - NOT REAL MARKET DATA - NOT PROFITABILITY EVIDENCE",
        "schema_version": RESEARCH_SCHEMA_VERSION,
        "calc_version": RESEARCH_CALC_VERSION,
        "bars": len(candles),
        "elapsed_ms": elapsed_ms,
        "rss_mb": rss_mb,
        "lookahead_check": leak,
        "regime_rule": {"regime": reg["regime"], "confidence": reg["confidence"], "transition": reg["transition_reason"]},
        "regime_bayesian_candidate": bayes,
        "mtf_alignment": {"alignment": mtf["alignment"], "disagreements": mtf["disagreements"]},
        "council_snapshot": {"verdict": council["verdict"], "score": council["score"],
                             "confidence": council["confidence"], "reasons": council["reasons"]},
        "strategies_summary": [{"id": s.strategy_id, "signal": s.signal, "reason": s.abstain_reason or s.reasons}
                               for s in strats],
        "backtest_metrics_synthetic": bt_results,
        "ml_comparison_synthetic": ml,
        "pbo_sanity_synthetic": pbo,
        "portfolio_example": portfolio,
        "challenge_simulations": {"conservative_55wr_rr1_5": ch_cons, "optimistic_75wr_rr2": ch_75},
        "readiness_summary": {"ready_for_live": readiness["ready_for_live"],
                              "live_authorized_reachable": readiness["live_authorized_reachable"],
                              "open_blockers": readiness["open_blockers"]},
    }
    out_path = ROOT / "docs" / "PHASE4_EVAL_RESULTS.json"
    out_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {out_path} in {elapsed_ms} ms (RSS {rss_mb} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
