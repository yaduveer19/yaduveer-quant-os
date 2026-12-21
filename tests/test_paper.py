import copy

from yq.core import load_config
from yq.paper import PaperBroker


def make_cfg():
    cfg = copy.deepcopy(load_config())
    cfg["app"]["mode"] = "PAPER"
    cfg["app"]["live_locked"] = True
    cfg["paper"]["starting_equity_usd"] = 1000.0
    cfg["paper"]["auto_trade"] = True
    cfg["risk"]["cooldown_after_losses"] = 2
    cfg["risk"]["cooldown_minutes"] = 15
    cfg["risk"]["taker_fee_bps"] = 5.0
    cfg["risk"]["slippage_bps"] = 2.0
    return cfg


def make_verdict(side="BUY", entry=100.0, stop=99.0, target=103.0, qty=1.0, risk=5.0):
    return {"approved": True, "side": side, "entry": entry, "stop": stop, "target": target,
            "qty": qty, "risk_amount_usd": risk, "confidence_used": 0.65, "notional_usd": entry * qty}


def test_open_and_target_exit(tmp_path):
    b = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    pos = b.open_position(make_verdict(), {"rationale_codes": ["TEST"]}, "TESTUSDT", bar_ts=1000, now=1000)
    assert pos is not None
    assert pos["state"] == "FILLED"
    assert pos["entry"] > 100.0  # adverse slippage on BUY entry
    snap = b.account_snapshot(now=1500)
    assert snap["open_positions"] == 1
    assert snap["live_locked"] is True
    assert snap["mode"] == "PAPER"
    closed = b.mark_prices({"TESTUSDT": 103.5}, now=2000)
    assert len(closed) == 1
    t = closed[0]
    assert t["exit_reason"] == "TARGET"
    assert t["pnl"] > 0
    assert t["r_multiple"] > 0
    assert b.account_snapshot(now=2500)["open_positions"] == 0
    # state persists to disk
    b2 = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    assert b2.account_snapshot(now=3000)["closed_trades"] == 1


def test_stop_exit_and_loss_streak_cooldown(tmp_path):
    b = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    # one entry per bar per symbol
    b.open_position(make_verdict(stop=99.0, target=103.0), {}, "AAAUSDT", bar_ts=100, now=100)
    assert b.open_position(make_verdict(), {}, "AAAUSDT", bar_ts=100, now=100) is None
    closed = b.mark_prices({"AAAUSDT": 98.5}, now=200)
    t = closed[0]
    assert t["exit_reason"] == "STOP"
    assert t["pnl"] < 0
    assert t["r_multiple"] < 0
    # gap below stop fills below the stop (worse), not at the stop
    assert t["exit"] < 99.0
    b.open_position(make_verdict(), {}, "BBBUSDT", bar_ts=300, now=300)
    closed2 = b.mark_prices({"BBBUSDT": 98.0}, now=400)
    assert closed2[0]["pnl"] < 0
    snap = b.account_snapshot(now=500)
    assert snap["consecutive_losses"] == 2
    assert snap["cooldown_active"] is True
    assert snap["cooldown_until_ms"] == 400 + 15 * 60_000


def test_short_position_target_and_stop(tmp_path):
    b = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    b.open_position(make_verdict(side="SELL", stop=101.0, target=97.0, risk=5.0), {}, "SHORTUSDT", bar_ts=10, now=10)
    closed = b.mark_prices({"SHORTUSDT": 96.8}, now=20)
    assert closed[0]["exit_reason"] == "TARGET"
    assert closed[0]["pnl"] > 0
    b.open_position(make_verdict(side="SELL", stop=101.0, target=97.0, risk=5.0), {}, "SHORT2USDT", bar_ts=30, now=30)
    closed2 = b.mark_prices({"SHORT2USDT": 102.0}, now=40)
    assert closed2[0]["exit_reason"] == "STOP"
    assert closed2[0]["pnl"] < 0
    assert closed2[0]["exit"] >= 101.0


def test_kill_switch_closes_and_blocks_then_resets(tmp_path):
    b = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    b.open_position(make_verdict(), {}, "TESTUSDT", bar_ts=100, now=100)
    res = b.activate_kill_switch({"TESTUSDT": 100.5}, now=300)
    assert res["kill_switch"] is True
    assert len(res["closed_trades"]) == 1
    assert res["closed_trades"][0]["exit_reason"] == "KILL_SWITCH"
    assert b.open_position(make_verdict(), {}, "NEWUSDT", bar_ts=400, now=400) is None
    snap = b.account_snapshot(now=500)
    assert snap["kill_switch"] is True
    assert snap["open_positions"] == 0
    b.reset_kill_switch()
    assert b.account_snapshot(now=600)["kill_switch"] is False


def test_reset_restores_starting_equity(tmp_path):
    b = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    b.open_position(make_verdict(), {}, "TESTUSDT", bar_ts=100, now=100)
    b.mark_prices({"TESTUSDT": 103.5}, now=200)
    assert b.account_snapshot(now=250)["closed_trades"] == 1
    snap = b.reset(starting_equity=25.0)
    assert snap["equity"] == 25.0
    assert snap["starting_equity"] == 25.0
    assert b.trades_list() == []


def test_manual_close(tmp_path):
    b = PaperBroker(make_cfg(), store=None, state_path=tmp_path / "paper.json")
    pos = b.open_position(make_verdict(), {}, "TESTUSDT", bar_ts=100, now=100)
    t = b.close_manual(pos["id"], 101.0, reason="MANUAL", now=200)
    assert t is not None and t["exit_reason"] == "MANUAL"
    assert b.close_manual("missing", 101.0) is None
