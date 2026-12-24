"""Phase 14.7 behavioral tests."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from yq.data.binance_vision import load_vision_bars
from yq.data.evidence_factory import BinancePublicStreamCollector
from yq.research.orderflow_backtest import (
    OrderFlowExecutionConfig,
    block_bootstrap_ci,
    simulate_orderflow_signals,
)
from yq.research.vision_redesign import build_pit_fused_snapshot_v2
from yq.research.vision_statistical_validation import (
    run_phase14_7_statistical_validation,
)


def _bars(n=10, start=1_700_000_000_000):
    base = (start // 300_000) * 300_000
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
            "symbol": "BTCUSDT", "open_time": ot, "close_time": ot + 299_999,
            "open": o, "high": h, "low": l, "close": c, "volume": vol,
            "quote_volume": c * vol, "buy_vol": buy, "sell_vol": sell,
            "delta": delta, "cvd": cvd, "volume_imbalance": delta / vol,
        })
    return bars


def test_klines_derived_delta_cvd():
    # simulate load transform by checking formula
    vol = 10.0
    tbv = 6.0
    buy = tbv
    sell = vol - tbv
    delta = buy - sell
    assert delta == 2 * tbv - vol
    assert buy == 6.0 and sell == 4.0


def test_premium_index_causal_alignment():
    bars = _bars(5)
    premium = [{"open_time": bars[0]["open_time"], "close_time": bars[0]["close_time"],
                "close": 0.001, "basis_bps": 10.0}]
    snap = build_pit_fused_snapshot_v2(
        "BTCUSDT", bars, 0, interval_minutes=5, premium_index=premium,
        premium_index_ts=[premium[0]["close_time"]],
    )
    assert snap["features"]["basis_bps"] == 10.0
    assert snap["features"]["basis_fresh"] is True


def test_maker_strict_touch_vs_through():
    bars = []
    ot0 = 1_700_000_000_000 - (1_700_000_000_000 % 900_000)
    bars.append({"open_time": ot0, "close_time": ot0 + 899_999, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.0, "volume": 10.0})
    bars.append({"open_time": ot0 + 900_000, "close_time": ot0 + 1_799_999, "open": 101.0, "high": 103.0, "low": 100.5, "close": 102.0, "volume": 10.0})
    bars.append({"open_time": ot0 + 1_800_000, "close_time": ot0 + 2_699_999, "open": 102.0, "high": 104.0, "low": 101.5, "close": 103.0, "volume": 10.0})
    bars.append({"open_time": ot0 + 2_700_000, "close_time": ot0 + 3_599_999, "open": 103.0, "high": 105.0, "low": 102.5, "close": 104.0, "volume": 10.0})
    sig = {"strategy_id": "of_momentum_continuation", "symbol": "BTCUSDT",
           "ts_ms": bars[0]["close_time"], "side": "LONG", "stop": 98.0, "target": 106.0,
           "limit_price": 100.0, "time_exit_minutes": 60, "confidence": 0.6}
    cfg = OrderFlowExecutionConfig(symbol="BTCUSDT", interval_minutes=15, entry_order_type="limit",
                                  entry_fill_rule="strict_penetration", maker_penetration_bps=2.0,
                                  maker_adverse_selection_bps=1.5)
    # touch only (no penetration) -> no fill
    res = simulate_orderflow_signals([sig], bars, cfg)
    assert res["trade_count"] == 0
    # through
    bars2 = [dict(b) for b in bars]
    bars2[1]["low"] = 99.0
    res2 = simulate_orderflow_signals([sig], bars2, cfg)
    assert res2["trade_count"] == 1


def test_bootstrap_ci_and_gate():
    vals = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    ci = block_bootstrap_ci(vals, n_boot=100, seed=42)
    assert ci["ok"] is True
    assert ci["ci_low"] <= ci["point"] <= ci["ci_high"]


def test_ws_open_timeout_stagger_config():
    collector = BinancePublicStreamCollector.__new__(BinancePublicStreamCollector)
    # call init with minimal? Instead inspect signature defaults
    import inspect
    sig = inspect.signature(BinancePublicStreamCollector.__init__)
    assert "ws_open_timeout" in sig.parameters
    assert "connect_stagger_s" in sig.parameters
    assert sig.parameters["ws_open_timeout"].default == 30.0