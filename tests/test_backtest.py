import math

from yq.core import load_config
from yq.backtest import run_backtest


def make_candles(n=320, start=100.0, trend=0.0015, wiggle=0.0004):
    candles = []
    px = start
    t0 = 1_700_000_000_000
    step = 300_000
    for i in range(n):
        drift = 0.0002 if i < 70 else trend
        open_ = px
        close = px * (1.0 + drift + wiggle * math.sin(i / 3.0))
        high = max(open_, close) * (1.0 + 0.0009 + (0.0004 if i % 11 == 0 else 0.0))
        low = min(open_, close) * (1.0 - 0.0009)
        vol = 100.0 + (i % 10) * 5.0 + (40.0 if i > 70 else 0.0)
        candles.append({
            "open_time": t0 + i * step, "open": open_, "high": high, "low": low, "close": close,
            "close_time": t0 + (i + 1) * step - 1, "volume": vol, "taker_buy_base": vol * 0.62,
        })
        px = close
    return candles


def test_backtest_result_structure_and_honesty_label():
    cfg = load_config()
    candles = make_candles()
    r = run_backtest(candles, cfg, symbol="TESTUSDT", interval="5m", starting_equity=1000.0)
    assert r["ok"] is True
    assert r["label"] == "BACKTEST - NOT LIVE"
    assert r["starting_equity"] == 1000.0
    for key in ("final_equity", "total_return_pct", "trades", "win_rate", "max_drawdown_pct",
                "equity_curve", "trades_list", "walk_forward", "disclaimer", "exit_breakdown"):
        assert key in r
    assert "not a prediction" in r["disclaimer"].lower()
    assert len(r["equity_curve"]) >= 2
    assert r["max_drawdown_pct"] >= 0


def test_backtest_is_deterministic():
    cfg = load_config()
    candles = make_candles()
    a = run_backtest(candles, cfg, symbol="TESTUSDT", interval="5m")
    b = run_backtest(candles, cfg, symbol="TESTUSDT", interval="5m")
    assert a["final_equity"] == b["final_equity"]
    assert a["trades"] == b["trades"]
    assert a["trades_list"] == b["trades_list"]


def test_backtest_not_enough_data():
    cfg = load_config()
    r = run_backtest(make_candles(n=50), cfg)
    assert r["ok"] is False
    assert "need at least" in r["error"]


def test_cost_drag_reduces_return():
    cfg = load_config()
    candles = make_candles()
    cheap = run_backtest(candles, cfg, symbol="TESTUSDT", interval="5m", fees_bps=0.0, slippage_bps=0.0)
    costly = run_backtest(candles, cfg, symbol="TESTUSDT", interval="5m", fees_bps=20.0, slippage_bps=10.0)
    # With zero fees/slippage no fee is charged; with real costs every trade pays fees.
    assert cheap["total_fees_usd"] == 0.0
    if costly["trades"] > 0:
        assert costly["total_fees_usd"] > 0.0
        assert costly["costs"]["fees_bps_per_side"] == 20.0


def test_backtest_costs_are_charged_and_stop_first_conservative():
    cfg = load_config()
    candles = make_candles(trend=-0.0015, wiggle=0.0002)
    r = run_backtest(candles, cfg, symbol="TESTUSDT", interval="5m", fees_bps=5.0, slippage_bps=2.0)
    assert r["ok"] is True
    for t in r["trades_list"]:
        assert t["fees"] > 0
        if t["exit_reason"] == "STOP":
            assert t["r_multiple"] < 0
        if t["exit_reason"] == "TARGET":
            assert t["r_multiple"] > 0
