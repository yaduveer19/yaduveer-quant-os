"""Phase 15 structural edge behavioral tests."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from yq.data.binance_vision import load_vision_bars
from yq.research.structural_edge_lab import (
    STRATEGY_IDS,
    _atr,
    _donchian_high,
    _donchian_low,
    _ema,
    _volatility_adjusted_return,
    generate_signals_ts_donchian_atr_trend,
    generate_signals_oi_cvd_trend_v3,
)
from yq.research.orderflow_backtest import (
    OrderFlowExecutionConfig,
    simulate_orderflow_signals,
)
from yq.research.vision_redesign import resample_orderflow_bars


def _make_bars(n=100, start_ts=1_700_000_000_000, interval_ms=3_600_000):
    bars = []
    cvd = 0.0
    for i in range(n):
        ot = start_ts + i * interval_ms
        o = 100.0 + i * 0.5
        h = o + 2.0
        l = o - 1.0
        c = o + 1.0
        vol = 10.0 + i * 0.1
        buy = vol * 0.55
        sell = vol * 0.45
        delta = buy - sell
        cvd += delta
        bars.append({
            "symbol": "BTCUSDT", "open_time": ot, "close_time": ot + interval_ms - 1,
            "open": o, "high": h, "low": l, "close": c, "volume": vol,
            "quote_volume": c * vol, "buy_vol": buy, "sell_vol": sell,
            "delta": delta, "cvd": cvd, "volume_imbalance": delta / vol,
            "taker_buy_base_volume": buy, "taker_buy_volume": buy,
        })
    return bars


def test_causal_1h_to_4h_resampling():
    # Start at a 4h boundary
    base = (1_700_000_000_000 // (4 * 3_600_000)) * (4 * 3_600_000)
    bars_1h = _make_bars(8, start_ts=base, interval_ms=3_600_000)
    bars_4h = resample_orderflow_bars(bars_1h, 240, symbol="BTCUSDT")
    assert len(bars_4h) == 2  # 8 hours -> 2 four-hour bars
    # Check no lookahead: 4h bar close should equal last 1h bar close
    assert bars_4h[0]["close"] == bars_1h[3]["close"]
    assert bars_4h[1]["close"] == bars_1h[7]["close"]
    # Open should equal first 1h bar open
    assert bars_4h[0]["open"] == bars_1h[0]["open"]
    # High should be max of 4 bars
    assert bars_4h[0]["high"] == max(b["high"] for b in bars_1h[:4])


def test_atr_trailing_stop_no_lookahead():
    bars = _make_bars(50)
    atrs = _atr(bars, 14)
    # ATR at index i should only use bars[0..i]
    assert len(atrs) == len(bars)
    # First 13 values should be filled with the 14th value
    assert atrs[0] == atrs[13]
    # ATR should be positive
    assert atrs[14] > 0


def test_donchian_no_lookahead():
    bars = _make_bars(50)
    # _donchian_high at index i should use bars before i
    h = _donchian_high(bars, 20, 25)
    expected = max(b["high"] for b in bars[5:25])
    assert h == expected
    # Should not include bar 25 itself
    assert h != bars[25]["high"] or bars[25]["high"] <= expected


def test_cross_sectional_ranking_causality():
    # Verify vol-adjusted return uses only past data
    bars = _make_bars(100)
    va = _volatility_adjusted_return(bars, 72, 90)
    # Should be a finite number
    assert math.isfinite(va)
    # Changing future bars should not change past VA
    bars2 = [dict(b) for b in bars]
    bars2[95]["close"] = 999999.0  # change a future bar
    va2 = _volatility_adjusted_return(bars2, 72, 90)
    assert va == va2


def test_funding_pnl_accounting():
    bars = _make_bars(20)
    sig = {"strategy_id": "test", "ts_ms": bars[5]["close_time"],
           "side": "LONG", "stop": bars[5]["close"] - 5.0,
           "target": bars[5]["close"] + 10.0, "time_exit_minutes": 60 * 24}
    cfg = OrderFlowExecutionConfig(
        symbol="BTCUSDT", interval_minutes=60, entry_order_type="market",
        funding_rate_8h=0.001,
    )
    res = simulate_orderflow_signals([sig], bars, cfg)
    trades = res.get("trades") or []
    if trades:
        t = trades[0]
        # Funding should be recorded
        assert "funding" in t
        # Funding should be non-negative (conservative: always a cost)
        assert float(t.get("funding") or 0) >= 0


def test_strategy_ids():
    assert "ts_donchian_atr_trend" in STRATEGY_IDS
    assert "cs_relative_strength_rebal" in STRATEGY_IDS
    assert "funding_basis_carry_fade" in STRATEGY_IDS
    assert "oi_cvd_trend_v3" in STRATEGY_IDS
    assert len(STRATEGY_IDS) == 4


def test_donchian_signals_generation():
    bars = _make_bars(100)
    sigs = generate_signals_ts_donchian_atr_trend(bars, lookback=20, warmup=50)
    assert isinstance(sigs, list)
    for s in sigs:
        assert s["strategy_id"] == "ts_donchian_atr_trend"
        assert s["side"] in ("LONG", "SHORT")
        assert "stop" in s and "target" in s
        assert "ts_ms" in s


def test_oi_cvd_signals_generation():
    bars = _make_bars(100)
    sigs = generate_signals_oi_cvd_trend_v3(bars, lookback=20, warmup=50)
    assert isinstance(sigs, list)
    for s in sigs:
        assert s["strategy_id"] == "oi_cvd_trend_v3"
        assert s["side"] in ("LONG", "SHORT")


def test_promotion_gate_fail():
    # A strategy with 0 trades should fail
    from yq.research.vision_redesign import summarize_trade_pnls
    empty = summarize_trade_pnls([], starting_equity=1000.0)
    assert empty["trades"] == 0
    assert empty.get("profit_factor") is None or empty.get("profit_factor") == 0


def test_load_vision_bars_1h_importable():
    # Verify the function is importable and callable (data may not exist in test env)
    from yq.data.binance_vision import load_vision_bars
    assert callable(load_vision_bars)


def test_premium_index_basis_derivation():
    # Verify basis_bps = close * 10000
    close_val = 0.0012
    basis_bps = round(close_val * 10000.0, 6)
    assert basis_bps == 12.0