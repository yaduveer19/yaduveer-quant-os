import math

import pytest

from yq import quant as q


def test_spread_mid_microprice_examples():
    assert q.spread(100.0, 100.10) == pytest.approx(0.10)
    assert q.mid_price(100.0, 100.10) == pytest.approx(100.05)
    assert q.microprice(100.0, 2.0, 100.10, 1.0) == pytest.approx(100.066667, abs=1e-5)
    # edge cases
    assert q.microprice(100.0, 0.0, 100.10, 1.0) is None
    assert q.microprice(100.10, 1.0, 100.0, 1.0) is None  # crossed
    assert q.spread(100.10, 100.0) is None
    assert q.mid_price(None, 100.0) is None


def test_obi_and_ofi():
    assert q.order_book_imbalance(120.0, 80.0) == pytest.approx(0.20)
    assert q.order_book_imbalance(0.0, 0.0) is None
    assert q.order_book_imbalance(5.0, 0.0) == 1.0
    assert q.ofi_step(100.00, 5.0, 100.10, 4.0, 100.05, 6.0, 100.10, 3.0) == pytest.approx(7.0)


def test_cvd_and_vwap():
    assert q.cvd([3.0, -1.5, 2.0]) == pytest.approx(3.5)
    assert q.vwap([100.0, 101.0, 99.0], [2.0, 3.0, 1.0]) == pytest.approx(100.333333, abs=1e-5)
    assert q.vwap([], []) is None
    assert q.taker_delta(10.0, 7.5) == pytest.approx(5.0)


def test_volatility_estimators():
    prices = [100.0, 101.0, 100.5, 102.0]
    assert q.realized_volatility(prices) == pytest.approx(0.018524, abs=1e-5)
    assert q.parkinson_vol(102.0, 98.0) == pytest.approx(0.024026, abs=1e-5)
    assert q.garman_klass_vol(102.0, 98.0, 100.0, 101.0) == pytest.approx(0.027604, abs=1e-5)
    assert q.parkinson_vol(98.0, 102.0) is None
    assert 0 < q.ewma_volatility([0.01, -0.02, 0.015]) < 0.05


def test_gex_basis_and_options_examples():
    gex = q.dollar_gex(60000.0, 0.0004, 1000.0, 1.0, 1.0)
    assert gex == pytest.approx(14_400_000.0)
    assert q.basis_annualized(61_200.0, 60_000.0, 30.0) == pytest.approx(0.243333, abs=1e-5)
    g = q.bs_greeks("CALL", 60000.0, 60000.0, 30.0 / 365.0, 0.05, 0.60)
    assert g["price"] == pytest.approx(4228.13, abs=0.05)
    assert g["delta"] == pytest.approx(0.543755, abs=1e-5)
    assert g["gamma"] == pytest.approx(0.00003842, abs=1e-8)
    assert g["vega"] == pytest.approx(6821.08, abs=0.5)
    assert g["theta"] == pytest.approx(-26316.79, abs=1.0)
    assert g["rho"] == pytest.approx(2334.01, abs=1.0)
    put = q.bs_price("PUT", 60000.0, 60000.0, 30.0 / 365.0, 0.05, 0.60)
    assert put == pytest.approx(3982.07, abs=0.05)
    # put-call parity: C - P = S - K e^{-rT}
    call = q.bs_price("CALL", 60000.0, 60000.0, 30.0 / 365.0, 0.05, 0.60)
    assert call - put == pytest.approx(60000.0 - 60000.0 * math.exp(-0.05 * 30.0 / 365.0), abs=1e-6)


def test_implied_vol_round_trip():
    side, s, k, t, r, sigma = "CALL", 60000.0, 60000.0, 30.0 / 365.0, 0.05, 0.60
    price = q.bs_price(side, s, k, t, r, sigma)
    iv = q.implied_vol(side, price, s, k, t, r)
    assert iv == pytest.approx(sigma, abs=1e-3)
    assert q.implied_vol(side, 0.0, s, k, t, r) is None


def test_expectancy_kelly_risk_of_ruin():
    assert q.expectancy(0.55, 40.0, 20.0, 5.0) == pytest.approx(8.0)
    assert q.kelly_fraction(0.55, 40.0, 20.0) == pytest.approx(0.325)
    assert q.kelly_fraction(0.55, 40.0, 20.0) / 4 == pytest.approx(0.08125)
    assert q.risk_of_ruin(0.55, 10) == pytest.approx(0.134431, abs=1e-5)
    assert q.risk_of_ruin(0.5, 10) is None


def test_challenge_math():
    start_usd = 1000.0 / 90.0
    multiple = q.challenge_multiple(start_usd, 1_000_000.0)
    assert multiple == pytest.approx(90000.0, abs=1.0)
    per_trade = q.required_growth_per_trade(multiple, 100)
    assert per_trade * 100 == pytest.approx(12.0837, abs=1e-4)
    assert q.gross_up(per_trade, 0.001) * 100 == pytest.approx(12.1959, abs=1e-4)
    r = q.trades_to_target(0.85, 0.01, 3.0, 90000.0)
    assert r["trades_needed"] == pytest.approx(483, abs=1)
    assert q.log_growth_per_trade(0.55, 0.04, 0.01) > 0
    assert q.trades_to_target(0.4, 0.01, 1.0, 90000.0)["trades_needed"] is None


def test_drawdown_and_ratios():
    assert q.max_drawdown([100.0, 110.0, 105.0, 120.0, 96.0, 130.0]) == pytest.approx(0.20)
    assert q.profit_factor([10.0, -5.0, 5.0]) == pytest.approx(3.0)
    assert q.profit_factor([-5.0, -5.0]) == pytest.approx(0.0)
    assert q.sharpe_ratio([0.01, 0.02, -0.005, 0.01], 365) > 0
    assert q.sharpe_ratio([0.01], 365) is None


def test_indicators_and_profile():
    closes = [100 + i for i in range(60)]
    assert q.sma(closes, 5)[-1] == pytest.approx(sum(closes[-5:]) / 5)
    assert q.ema(closes, 9)[-1] is not None and q.ema(closes, 9)[-1] > 100
    assert q.rsi(closes, 14) == pytest.approx(100.0)
    atr = q.atr([c + 1 for c in closes], [c - 2 for c in closes], closes, 14)
    assert atr is not None and atr > 2
    assert q.zscore(closes, 20) > 0
    assert q.roc(closes, 10) > 0
    assert q.linreg_slope([1.0, 2.0, 3.0, 4.0]) == pytest.approx(1.0)
    candles = [{"high": 100 + i + 1, "low": 100 + i - 1, "close": 100 + i, "volume": 10 + i} for i in range(40)]
    prof = q.volume_profile(candles, 12)
    assert prof is not None and prof["val"] <= prof["poc"] <= prof["vah"]
    assert prof["vah"] > prof["val"]


def test_monte_carlo_is_deterministic_and_honest():
    a = q.monte_carlo_challenge(0.75, 0.1209, 0.02, 100, 90000.0, 500, seed=42)
    b = q.monte_carlo_challenge(0.75, 0.1209, 0.02, 100, 90000.0, 500, seed=42)
    assert a == b
    assert a["p_reach_target"] == 0.0  # matches the Phase 0 illustration at 5,000 runs
    assert a["p_ruin"] == 0.0
    c = q.monte_carlo_challenge(0.55, 0.015, 0.01, 100, 90000.0, 500, seed=42)
    assert c["p_reach_target"] == 0.0


def test_walk_the_book():
    levels = [[100.0, 1.0], [100.1, 2.0], [100.2, 5.0]]
    r = q.walk_the_book(levels, 3.0, "BUY", 99.95)
    assert r is not None
    expected_vwap = (100.0 * 1.0 + 100.1 * 2.0) / 3.0
    assert r["vwap_fill"] == pytest.approx(expected_vwap)
    assert r["slippage_bps"] > 0
    assert q.walk_the_book(levels, 20.0, "BUY", 99.95) is None
    assert q.walk_the_book([], 1.0, "BUY", 100.0) is None
