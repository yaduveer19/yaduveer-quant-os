import copy

from yq.core import load_config
from yq.risk import evaluate_risk


def make_cfg():
    cfg = copy.deepcopy(load_config())
    cfg["app"]["mode"] = "PAPER"
    cfg["app"]["live_locked"] = True
    cfg["risk"]["max_notional_per_trade_usd"] = 1000.0
    cfg["risk"]["risk_per_trade_pct"] = 0.5
    cfg["risk"]["max_open_positions"] = 3
    cfg["paper"]["lot_step"] = 0.000001
    return cfg


def make_decision(**kw):
    d = {"side": "BUY", "entry": 100.0, "stop": 99.0, "target": 103.0, "confidence": 0.65,
         "symbol": "TESTUSDT", "rr_gross": 3.0}
    d.update(kw)
    return d


def make_account(**kw):
    a = {"equity": 1000.0, "peak_equity": 1000.0, "drawdown_pct": 0.0, "daily_pnl_pct": 0.0,
         "open_positions": 0, "open_symbols": [], "cooldown_until_ms": 0, "kill_switch": False}
    a.update(kw)
    return a


def make_dq(**kw):
    d = {"status": "OK", "age_ms": 500, "flags": [], "confidence": 1.0, "spread_bps": 1.5}
    d.update(kw)
    return d


NOW = 1_000_000


def test_clean_trade_is_approved_and_sized():
    v = evaluate_risk(make_decision(), make_account(), make_dq(), make_cfg(), now=NOW)
    assert v["approved"] is True
    assert v["action"] == "APPROVE"
    assert v["rejects"] == []
    assert v["side"] == "BUY"
    assert v["qty"] > 0
    assert v["notional_usd"] <= 1000.0
    assert v["risk_amount_usd"] == 5.0
    assert v["estimated_stop_loss_usd"] <= 5.0 * 1.02
    assert v["rr_net"] >= 1.2
    assert v["ev_r"] > 0
    assert v["leverage_used"] <= 3.0


def test_rejects_no_trade_decision():
    v = evaluate_risk(make_decision(side="NO_TRADE"), make_account(), make_dq(), make_cfg(), now=NOW)
    assert v["approved"] is False
    assert v["action"] == "NO_TRADE"
    assert "NO_COUNCIL_TRADE" in v["rejects"]


def test_kill_switch_blocks_everything():
    v = evaluate_risk(make_decision(), make_account(kill_switch=True), make_dq(), make_cfg(), now=NOW)
    assert v["approved"] is False
    assert "KILL_SWITCH_ACTIVE" in v["rejects"]


def test_live_mode_is_hard_locked():
    cfg = make_cfg()
    cfg["app"]["mode"] = "LIVE"
    v = evaluate_risk(make_decision(), make_account(), make_dq(), cfg, now=NOW)
    assert v["approved"] is False
    assert "LIVE_LOCKED_PHASE1" in v["rejects"]
    cfg2 = make_cfg()
    cfg2["app"]["live_locked"] = False
    v2 = evaluate_risk(make_decision(), make_account(), make_dq(), cfg2, now=NOW)
    assert "LIVE_LOCKED_PHASE1" in v2["rejects"]


def test_data_quality_vetoes():
    v = evaluate_risk(make_decision(), make_account(), make_dq(status="DEGRADED"), make_cfg(), now=NOW)
    assert "DATA_QUALITY_BLOCK" in v["rejects"]
    v = evaluate_risk(make_decision(), make_account(), make_dq(age_ms=99_999), make_cfg(), now=NOW)
    assert "STALE_DATA" in v["rejects"]
    v = evaluate_risk(make_decision(), make_account(), make_dq(age_ms=None), make_cfg(), now=NOW)
    assert "BOOK_FRESHNESS_UNKNOWN" in v["rejects"]
    v = evaluate_risk(make_decision(), make_account(), make_dq(spread_bps=50.0), make_cfg(), now=NOW)
    assert "SPREAD_TOO_WIDE" in v["rejects"]
    v = evaluate_risk(make_decision(), make_account(), {}, make_cfg(), now=NOW)
    assert v["approved"] is False and "DATA_QUALITY_BLOCK" in v["rejects"]


def test_halts_and_portfolio_limits():
    assert "MAX_DRAWDOWN_HALT" in evaluate_risk(make_decision(), make_account(drawdown_pct=12.0), make_dq(), make_cfg(), now=NOW)["rejects"]
    assert "DAILY_LOSS_HALT" in evaluate_risk(make_decision(), make_account(daily_pnl_pct=-2.5), make_dq(), make_cfg(), now=NOW)["rejects"]
    assert "LOSS_STREAK_COOLDOWN" in evaluate_risk(make_decision(), make_account(cooldown_until_ms=NOW + 60_000), make_dq(), make_cfg(), now=NOW)["rejects"]
    assert "MAX_OPEN_POSITIONS" in evaluate_risk(make_decision(), make_account(open_positions=3), make_dq(), make_cfg(), now=NOW)["rejects"]
    assert "POSITION_ALREADY_OPEN" in evaluate_risk(make_decision(), make_account(open_positions=1, open_symbols=["TESTUSDT"]), make_dq(), make_cfg(), now=NOW)["rejects"]
    assert "NO_EQUITY" in evaluate_risk(make_decision(), make_account(equity=0.0), make_dq(), make_cfg(), now=NOW)["rejects"]


def test_stop_target_and_ev_vetoes():
    v = evaluate_risk(make_decision(stop=101.0, target=103.0), make_account(), make_dq(), make_cfg(), now=NOW)
    assert "INVALID_STOP_OR_TARGET" in v["rejects"]
    v = evaluate_risk(make_decision(side="SELL", stop=99.0, target=97.0), make_account(), make_dq(), make_cfg(), now=NOW)
    assert "INVALID_STOP_OR_TARGET" in v["rejects"]
    # tiny target: RR after costs too low
    v = evaluate_risk(make_decision(stop=99.9, target=100.3), make_account(), make_dq(), make_cfg(), now=NOW)
    assert v["approved"] is False
    assert "RR_AFTER_COSTS_TOO_LOW" in v["rejects"]
    # low confidence: negative EV
    v = evaluate_risk(make_decision(confidence=0.30, stop=99.0, target=101.0), make_account(), make_dq(), make_cfg(), now=NOW)
    assert "NEGATIVE_EXPECTED_VALUE" in v["rejects"]
    # missing inputs
    v = evaluate_risk(make_decision(stop=None), make_account(), make_dq(), make_cfg(), now=NOW)
    assert "MISSING_RISK_INPUTS" in v["rejects"]


def test_sizing_decreases_with_wider_stop_and_respects_caps():
    cfg = make_cfg()
    narrow = evaluate_risk(make_decision(stop=99.5), make_account(), make_dq(), cfg, now=NOW)
    wide = evaluate_risk(make_decision(stop=97.0, target=106.0), make_account(), make_dq(), cfg, now=NOW)
    assert narrow["approved"] and wide["approved"]
    assert wide["qty"] < narrow["qty"]

    cfg2 = make_cfg()
    cfg2["risk"]["max_notional_per_trade_usd"] = 50.0
    capped = evaluate_risk(make_decision(), make_account(), make_dq(), cfg2, now=NOW)
    assert capped["approved"] is True
    assert capped["notional_usd"] <= 50.0
    assert capped["binding_constraint"] == "notional_cap"

    cfg3 = make_cfg()
    cfg3["risk"]["max_notional_per_trade_usd"] = 0.5
    cfg3["risk"]["min_notional_usd"] = 1.0
    tiny = evaluate_risk(make_decision(), make_account(), make_dq(), cfg3, now=NOW)
    assert tiny["approved"] is False
    assert "BELOW_MIN_NOTIONAL" in tiny["rejects"]


def test_sell_side_is_approved_when_rr_is_good():
    v = evaluate_risk(make_decision(side="SELL", entry=100.0, stop=101.0, target=97.0, symbol="TESTUSDT"),
                      make_account(), make_dq(), make_cfg(), now=NOW)
    assert v["approved"] is True
    assert v["side"] == "SELL"
    assert v["rr_gross"] == 3.0
