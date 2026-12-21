"""Phase 4 tests: contracts, provenance, features, footprint, absorption, regime."""
from __future__ import annotations

import math

import pytest

from yq.research.contracts import (
    FEATURE_CATALOG,
    ExecutionMode,
    assert_mode_allowed,
    check_mode_mixing,
    make_provenance,
    validate_provenance,
)
from yq.research import features as fe
from yq.research.orderflow import (
    build_footprint,
    detect_absorption_and_liquidity,
    validate_orderflow_signal,
)
from yq.research.regime import bayesian_regime_filter, classify_regime
from yq.research.validation import detect_lookahead_leakage


def _gen_candles(n: int = 120, start_px: float = 100.0, drift: float = 0.001, vol: float = 0.005,
                 step_ms: int = 900_000) -> list[dict]:
    import random
    rng = random.Random(42)
    px = start_px
    t0 = 1_700_000_000_000
    out = []
    for i in range(n):
        ret = drift + rng.gauss(0, vol)
        o = px
        c = px * math.exp(ret)
        h = max(o, c) * (1.0 + abs(rng.gauss(0, vol * 0.4)))
        l = min(o, c) * (1.0 - abs(rng.gauss(0, vol * 0.4)))
        out.append({
            "open_time": t0 + i * step_ms,
            "close_time": t0 + (i + 1) * step_ms,
            "open": o, "high": h, "low": l, "close": c,
            "volume": 100.0 + abs(rng.gauss(0, 20.0)),
        })
        px = c
    return out


def test_provenance_and_live_authorized_hard_block():
    with pytest.raises(PermissionError):
        assert_mode_allowed(ExecutionMode.LIVE_AUTHORIZED)
    with pytest.raises(PermissionError):
        assert_mode_allowed("LIVE_AUTHORIZED")
    with pytest.raises(ValueError):
        assert_mode_allowed("BOGUS_MODE")
    assert assert_mode_allowed("PAPER") == "PAPER"

    prov = make_provenance(symbol="btcusdt", event_ts_ms=100, feature_ts_ms=120, data_mode="REPLAY")
    assert prov["symbol"] == "BTCUSDT" and prov["mode_label"] == "REPLAY - NOT LIVE"
    assert validate_provenance(prov) == []

    bad = dict(prov, feature_ts_ms=50)
    assert "FEATURE_BEFORE_EVENT_TS" in validate_provenance(bad)
    assert validate_provenance(None) == ["PROVENANCE_MISSING"]
    assert check_mode_mixing(["HISTORICAL", "HISTORICAL"])["ok"] is True
    assert check_mode_mixing(["HISTORICAL", "REPLAY"])["mixed"] is True
    assert len(FEATURE_CATALOG) >= 16


def test_mathematical_features_formulas_and_edge_cases():
    prices = [100.0, 102.0, 101.0, 105.0, 103.0]
    sr = fe.simple_returns(prices)
    lr = fe.log_returns(prices)
    assert sr[0] == pytest.approx(0.02, rel=1e-9)
    assert lr[0] == pytest.approx(math.log(1.02), rel=1e-9)
    assert fe.simple_returns([100.0, -5.0]) == []
    assert fe.rolling_volatility(lr, 3) is not None and fe.rolling_volatility(lr, 10) is None
    assert fe.rolling_parkinson_vol([102.0, 103.0], [100.0, 101.0], 2) > 0
    assert fe.rolling_parkinson_vol([99.0, 100.0], [100.0, 101.0], 2) is None  # high < low
    assert fe.rolling_garman_klass_vol([100.0, 101.0], [102.0, 103.0], [99.0, 100.0], [101.0, 102.0], 2) >= 0

    dd = fe.drawdown_and_recovery([100.0, 120.0, 96.0, 108.0])
    assert dd["max_dd"] == pytest.approx(0.20, rel=1e-9)
    assert dd["current_dd"] == pytest.approx(-0.10, rel=1e-9)
    assert dd["recovery_pct"] == pytest.approx(0.50, rel=1e-9)

    assert fe.shannon_entropy([1.0] * 10) == 0.0
    assert fe.skewness([1.0, 2.0, 3.0, 4.0, 5.0]) == pytest.approx(0.0, abs=1e-9)
    assert fe.excess_kurtosis([1.0, 1.0, 1.0, 1.0, 10.0]) is not None
    assert fe.robust_volatility_mad([1.0, 1.0, 1.0, 1.0, 100.0]) == 0.0
    assert fe.autocorrelation([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 1) > 0
    pacf = fe.partial_autocorrelation([1.0, -1.0, 1.0, -1.0, 1.0, -1.0, 1.0, -1.0], 3)
    assert pacf[1] is not None

    candles = _gen_candles(130)
    fv = fe.compute_feature_vector(candles, symbol="BTCUSDT", bids=[[100.0, 5.0], [99.5, 4.0]],
                                   asks=[[100.5, 3.0], [101.0, 4.0]])
    assert fv["ok"] is True and fv["features"]["order_book"]["data_level"] == "L2_AGGREGATED"
    assert fv["features"]["vwap"]["rolling_vwap"] > 0
    assert fv["features"]["volume_profile"]["poc"] > 0
    assert fv["features"]["hurst_est"] is not None
    assert fe.compute_feature_vector(candles[:1])["ok"] is False

    # Verify zero look-ahead leakage on compute_feature_vector
    leak = detect_lookahead_leakage(lambda cs: fe.compute_feature_vector(cs)["features"]["ret_5"], candles)
    assert leak["ok"] is True and leak["leakage_detected"] is False


def test_footprint_all_modes_and_imbalances():
    t0 = 1_700_000_000_000
    trades = [
        {"px": 100.0, "qty": 10.0, "aggressor": "BUY", "exchange_ts_ms": t0},
        {"px": 101.0, "qty": 12.0, "aggressor": "BUY", "exchange_ts_ms": t0 + 500},
        {"px": 102.0, "qty": 15.0, "aggressor": "BUY", "exchange_ts_ms": t0 + 1000},
        {"px": 100.0, "qty": 1.0, "aggressor": "SELL", "exchange_ts_ms": t0 + 1500},
        {"px": 103.0, "qty": 8.0, "aggressor": "SELL", "exchange_ts_ms": t0 + 70_000},
    ]
    for mode, bsize in [("time", 60_000), ("tick", 2), ("volume", 20), ("range", 2.0)]:
        fp = build_footprint(trades, tick_size=1.0, mode=mode, bucket_size=bsize, stacked_min=2)
        assert fp["ok"] is True and fp["bar_count"] >= 2
        assert fp["data_level"] == "AGG_TRADE_100MS"
    t_fp = build_footprint(trades, tick_size=1.0, mode="time", bucket_size=60_000, stacked_min=2)
    b0 = t_fp["bars"][0]
    assert b0["buy_vol"] == 37.0 and b0["sell_vol"] == 1.0 and b0["delta"] == 36.0
    assert b0["has_stacked_buy"] is True
    assert build_footprint(trades, mode="invalid")["ok"] is False


def test_absorption_is_probabilistic_and_never_fabricates_iceberg():
    t0 = 1_700_000_000_000
    # Heavy aggressive buying, price goes nowhere/drops slightly -> probable sell absorption
    trades = [{"px": 100.1 - 0.01 * i, "qty": 10.0, "aggressor": "BUY", "exchange_ts_ms": t0 + i * 100}
              for i in range(10)]
    snaps = [
        {"asks": [[100.1, 20.0], [100.2, 20.0]]},
        {"asks": [[100.1, 25.0], [100.2, 20.0]]},
        {"asks": [[100.1, 30.0], [100.2, 20.0]]},
    ]
    res = detect_absorption_and_liquidity(trades, snaps, tick_size=0.1, baseline_vol=20.0)
    assert res["ok"] is True and res["probabilistic"] is True
    assert res["iceberg_quantity_estimated"] is None
    assert res["direction"] == "SELL_ABSORPTION" and res["score"] > 0.35
    assert detect_absorption_and_liquidity(trades[:1])["ok"] is False

    # Signal validation check
    sig = [0.5 if i % 4 == 0 else 0.0 for i in range(60)]
    pxs = [100.0 + i * 0.2 for i in range(60)]
    val = validate_orderflow_signal(sig, pxs, horizons=(1, 5), cost_bps_round_trip=10.0)
    assert val["ok"] is True and "h1" in val["horizons"] and "h5" in val["horizons"]


def test_regime_engine_and_bayesian_candidate():
    up = _gen_candles(100, drift=0.004, vol=0.002)
    r_up = classify_regime(up)
    assert r_up["ok"] is True and r_up["regime"] in ("TREND_UP", "VOL_EXPANSION", "HIGH_VOL")
    assert r_up["model_version"] == "regime_v1"

    shock = list(up)
    shock[-1] = dict(shock[-1], close=shock[-2]["close"] * 1.15, high=shock[-2]["close"] * 1.16)
    assert classify_regime(shock)["regime"] == "EVENT_SHOCK"
    assert classify_regime(up, book_features={"spread_bps": 20.0})["regime"] == "LIQUIDITY_STRESS"
    assert classify_regime(up, data_quality="STALE")["regime"] == "CONFLICTING"

    br = bayesian_regime_filter(fe.log_returns([c["close"] for c in up]))
    assert br["ok"] is True and sum(br["probabilities"].values()) == pytest.approx(1.0, abs=0.01)
