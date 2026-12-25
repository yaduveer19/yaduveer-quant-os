"""Unit tests for Phase 24 High-Leverage Challenge & Risk-of-Ruin Analyzer."""

from __future__ import annotations

import json
import math

import pytest

from yq.quant_math.challenge_analyzer import (
    CHALLENGE_ANALYZER_VERSION,
    analyze_challenge,
    run_standard_scenarios,
    simulate_challenge_monte_carlo,
)


def test_closed_form_501_in_5_days():
    res = analyze_challenge(
        starting_capital_usd=100.0,
        target_capital_usd=50_100.0,
        num_trades=50,
        num_days=5.0,
        leverage=40.0,
        maintenance_margin_rate=0.0125,
        win_rate=0.55,
        risk_fraction_per_trade=0.5,
        avg_win_pct=1.0,
        avg_loss_pct=0.5,
        mc_runs=500,
        seed=42,
    )
    expected_daily_pct = (501.0 ** (1.0 / 5.0) - 1.0) * 100.0
    assert res["equity_multiple"] == pytest.approx(501.0, rel=1e-6)
    assert res["daily_compounded_return_pct"] == pytest.approx(expected_daily_pct, abs=1e-2)
    assert res["daily_compounded_return_pct"] == pytest.approx(246.71, abs=0.01)
    assert res["continuous_daily_rate"] == pytest.approx(math.log(501.0) / 5.0, abs=1e-5)


def test_closed_form_90000_in_100_trades():
    res = analyze_challenge(
        starting_inr=1000.0,
        usd_inr=90.0,
        target_capital_usd=1_000_000.0,
        num_trades=100,
        num_days=5.0,
        leverage=40.0,
        maintenance_margin_rate=0.0125,
        win_rate=0.75,
        risk_fraction_per_trade=1.0,
        avg_win_pct=0.45,
        avg_loss_pct=0.15,
        mc_runs=500,
        seed=42,
    )
    assert res["inputs"]["starting_capital_usd"] == pytest.approx(1000.0 / 90.0, abs=1e-5)
    assert res["equity_multiple"] == pytest.approx(90_000.0, abs=1e-2)
    expected_per_trade_pct = (90_000.0 ** (1.0 / 100.0) - 1.0) * 100.0
    assert res["per_trade_net_compounded_growth_pct"] == pytest.approx(
        expected_per_trade_pct, abs=1e-4
    )
    assert res["per_trade_net_compounded_growth_pct"] == pytest.approx(12.0837, abs=1e-4)


def test_40x_taker_fee_drag_and_liquidation_buffer():
    res = analyze_challenge(
        starting_capital_usd=100.0,
        target_capital_usd=50_100.0,
        num_trades=50,
        num_days=5.0,
        leverage=40.0,
        maintenance_margin_rate=0.0125,
        taker_fee_bps=4.5,
        maker_fee_bps=1.5,
        slippage_bps=0.0,
        execution_mode="taker_taker",
        mc_runs=200,
        seed=7,
    )
    # 2 * 4.5 bps * 40x = 0.0009 * 40 = 3.6% of margin
    assert res["fee_drag_per_round_trip_pct_of_margin"] == pytest.approx(3.6, abs=1e-6)
    # 1/40 - 0.0125 = 0.0125 -> 1.25%
    assert res["approx_adverse_move_to_liquidation_pct"] == pytest.approx(1.25, abs=1e-6)
    assert res["round_trips_to_burn_daily_target"] == pytest.approx(
        res["daily_compounded_return_pct"] / 3.6, abs=1e-3
    )
    assert res["round_trips_to_wipe_margin_fees_only"] == pytest.approx(100.0 / 3.6, abs=1e-3)


def test_execution_modes_reduce_fee_drag():
    common = dict(
        starting_capital_usd=1000.0,
        target_capital_usd=2000.0,
        num_trades=20,
        num_days=5.0,
        leverage=40.0,
        taker_fee_bps=4.5,
        maker_fee_bps=1.5,
        mc_runs=100,
        seed=1,
    )
    tt = analyze_challenge(**common, execution_mode="taker_taker")
    mt = analyze_challenge(**common, execution_mode="maker_taker")
    mm = analyze_challenge(**common, execution_mode="maker_maker")
    assert tt["fee_drag_per_round_trip_pct_of_margin"] == pytest.approx(3.6, abs=1e-6)
    assert mt["fee_drag_per_round_trip_pct_of_margin"] == pytest.approx(2.4, abs=1e-6)
    assert mm["fee_drag_per_round_trip_pct_of_margin"] == pytest.approx(1.2, abs=1e-6)


def test_negative_expectancy_ruins_faster_at_higher_leverage():
    common = dict(
        starting_capital_usd=1000.0,
        target_capital_usd=10_000.0,
        num_trades=60,
        num_days=10.0,
        win_rate=0.45,
        risk_fraction_per_trade=1.0,
        avg_win_pct=1.0,
        avg_loss_pct=1.2,
        taker_fee_bps=4.5,
        slippage_bps=2.0,
        execution_mode="taker_taker",
        mc_runs=1500,
        seed=42,
    )
    low_lev = analyze_challenge(**common, leverage=5.0, maintenance_margin_rate=0.05)
    high_lev = analyze_challenge(**common, leverage=40.0, maintenance_margin_rate=0.0125)

    assert low_lev["net_expectancy_per_trade_pct_of_margin"] < 0
    assert high_lev["net_expectancy_per_trade_pct_of_margin"] < low_lev["net_expectancy_per_trade_pct_of_margin"]
    assert high_lev["monte_carlo"]["p_ruin"] > low_lev["monte_carlo"]["p_ruin"]
    assert high_lev["monte_carlo"]["median_final_equity"] <= low_lev["monte_carlo"]["median_final_equity"]
    assert high_lev["verdict"] == "NEGATIVE_EXPECTANCY_HOSTILE"


def test_liquidation_buffer_absorbs_account_all_in():
    # Adverse move 1.5% >= 1.25% buffer at 40x, all-in -> any single loss wipes account to 0
    mc = simulate_challenge_monte_carlo(
        starting_capital_usd=100.0,
        target_capital_usd=10_000.0,
        num_trades=50,
        leverage=40.0,
        maintenance_margin_rate=0.0125,
        win_rate=0.75,
        risk_fraction_per_trade=1.0,
        avg_win_pct=1.0,
        avg_loss_pct=1.5,
        taker_fee_bps=4.5,
        slippage_bps=5.0,
        execution_mode="taker_taker",
        mc_runs=1000,
        seed=42,
    )
    # P(never losing in 50 trades) = 0.75^50 ~= 5.66e-7 -> ~100% ruin at end;
    # a rare 17-win streak (0.75^17 ~= 0.0075) can briefly touch $10k before blowing up to $0.
    assert mc["p_ruin"] == pytest.approx(1.0, abs=1e-3)
    assert mc["p_end_above_target"] == 0.0
    assert mc["median_final_equity"] == 0.0
    assert mc["p_hit_target"] < 0.02


def test_costs_exceed_gross_win_sets_impossible_breakeven():
    res = analyze_challenge(
        starting_capital_usd=1000.0,
        target_capital_usd=2000.0,
        num_trades=20,
        num_days=5.0,
        leverage=40.0,
        win_rate=0.95,
        avg_win_pct=0.05,  # gross win 2.0% < 3.6% taker round trip
        avg_loss_pct=0.05,
        taker_fee_bps=4.5,
        execution_mode="taker_taker",
        mc_runs=200,
        seed=42,
    )
    assert res["net_win_pct_of_margin"] < 0
    assert res["break_even_win_rate_after_fees"] is None
    assert res["kelly_fraction"] == 0.0
    assert res["quarter_kelly_fraction"] == 0.0
    assert res["verdict"] == "NEGATIVE_EXPECTANCY_HOSTILE"
    assert "COSTS_EXCEED_GROSS_WIN" in res["risk_flags"]


def test_deterministic_seed_reproducibility():
    a = simulate_challenge_monte_carlo(
        starting_capital_usd=5000.0,
        target_capital_usd=10_000.0,
        num_trades=30,
        leverage=10.0,
        maintenance_margin_rate=0.025,
        win_rate=0.58,
        risk_fraction_per_trade=0.30,
        avg_win_pct=1.8,
        avg_loss_pct=1.1,
        mc_runs=1000,
        seed=12345,
    )
    b = simulate_challenge_monte_carlo(
        starting_capital_usd=5000.0,
        target_capital_usd=10_000.0,
        num_trades=30,
        leverage=10.0,
        maintenance_margin_rate=0.025,
        win_rate=0.58,
        risk_fraction_per_trade=0.30,
        avg_win_pct=1.8,
        avg_loss_pct=1.1,
        mc_runs=1000,
        seed=12345,
    )
    assert a == b
    assert 0.0 <= a["p_hit_target"] <= 1.0
    assert 0.0 <= a["p_ruin"] <= 1.0
    assert a["p10_final_equity"] <= a["median_final_equity"] <= a["p90_final_equity"]
    assert a["max_drawdown_median"] <= a["max_drawdown_p95"]


def test_standard_scenarios_are_json_safe_and_honest():
    payload = run_standard_scenarios(mc_runs=1000, seed=42)
    # Must serialize cleanly without NaN/Infinity
    dumped = json.dumps(payload, allow_nan=False)
    assert len(dumped) > 500
    assert payload["analyzer_version"] == CHALLENGE_ANALYZER_VERSION
    ids = [s["id"] for s in payload["scenarios"]]
    assert "user_1k_inr_to_1m_optimistic_fixed_stop" in ids
    assert "user_1k_inr_to_1m_realistic_liq_drag" in ids
    assert "challenge_5k_to_10k_10d_moderate_5x" in ids
    assert "challenge_5k_to_10k_10d_high_40x" in ids
    assert "extreme_50000pct_5d_40x" in ids

    by_id = {s["id"]: s["analysis"] for s in payload["scenarios"]}
    assert by_id["user_1k_inr_to_1m_realistic_liq_drag"]["monte_carlo"]["p_ruin"] == pytest.approx(1.0, abs=1e-3)
    assert by_id["extreme_50000pct_5d_40x"]["daily_compounded_return_pct"] == pytest.approx(246.71, abs=0.01)
    assert by_id["challenge_5k_to_10k_10d_high_40x"]["fee_drag_per_round_trip_pct_of_margin"] > (
        by_id["challenge_5k_to_10k_10d_moderate_5x"]["fee_drag_per_round_trip_pct_of_margin"]
    )
    for s in payload["scenarios"]:
        assert "guarantee" not in s["analysis"]["verdict"].lower()


def test_input_validation_errors():
    with pytest.raises(ValueError):
        analyze_challenge(starting_capital_usd=None, starting_inr=None)
    with pytest.raises(ValueError):
        analyze_challenge(starting_capital_usd=100.0, leverage=0.5)
    with pytest.raises(ValueError):
        analyze_challenge(starting_capital_usd=100.0, win_rate=1.2)
    with pytest.raises(ValueError):
        analyze_challenge(starting_capital_usd=100.0, execution_mode="invalid_mode")
    with pytest.raises(ValueError):
        analyze_challenge(starting_capital_usd=100.0, risk_fraction_per_trade=0.0)
