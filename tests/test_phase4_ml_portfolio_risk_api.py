"""Phase 4 tests: ML pipeline, portfolio, challenge simulator, readiness, risk & API."""
from __future__ import annotations

import math
import random

import pytest
from fastapi.testclient import TestClient

from yq.api import app
from yq.research.execution_readiness import (
    OrderRecord,
    make_client_order_id,
    readiness_assessment,
    reconcile_positions,
    validate_exchange_precision,
)
from yq.research.ml import (
    build_tabular_dataset,
    expected_calibration_error,
    ks_drift_check,
    population_stability_index,
    register_model_record,
    train_and_compare_models,
)
from yq.research.portfolio import (
    analyze_portfolio,
    fractional_kelly_research,
    inverse_volatility_weights,
    simulate_challenge,
)
from yq.risk import evaluate_risk


def _candles(n: int = 240) -> list[dict]:
    rng = random.Random(99)
    px = 100.0
    t0 = 1_700_000_000_000
    out = []
    for i in range(n):
        o = px
        c = px * math.exp(0.0005 + rng.gauss(0, 0.008))
        out.append({
            "open_time": t0 + i * 900_000,
            "close_time": t0 + (i + 1) * 900_000,
            "open": o, "high": max(o, c) * 1.003, "low": min(o, c) * 0.997, "close": c,
            "volume": 100.0 + abs(rng.gauss(0, 20.0)),
        })
        px = c
    return out


def test_ml_pipeline_calibration_drift_and_registry(tmp_path):
    cs = _candles(260)
    ds = build_tabular_dataset(cs, horizon=5, threshold_bps=5.0, lookback=30)
    assert ds["ok"] is True and ds["samples"] >= 200
    res = train_and_compare_models(ds, seed=42)
    assert res["ok"] is True
    assert res["label_overlap_check"]["ok"] is True
    assert "logistic_baseline" in res["models"]
    assert res["execution_authority"].startswith("NONE")
    assert 0.0 <= expected_calibration_error([0, 1, 0, 1], [0.2, 0.8, 0.3, 0.7]) <= 1.0
    psi_same = population_stability_index(list(range(50)), list(range(50)))
    assert psi_same is not None and psi_same < 0.01
    ks = ks_drift_check([float(i) for i in range(40)], [float(i + 100) for i in range(40)])
    assert ks["ok"] is True and ks["drift_detected"] is True
    reg = register_model_record({"selected_model": res["selected_model"]}, registry_dir=tmp_path)
    assert reg["ok"] is True and len(reg["record_sha256"]) == 64


def test_portfolio_and_challenge_simulator():
    pos = [
        {"symbol": "BTCUSDT", "side": "LONG", "qty": 0.01, "entry": 50000.0, "stop": 49000.0},
        {"symbol": "ETHUSDT", "side": "SHORT", "qty": 0.1, "entry": 2000.0, "stop": 2100.0},
    ]
    rets = {
        "BTCUSDT": [0.01, -0.02, 0.015, -0.005, 0.01] * 5,
        "ETHUSDT": [0.012, -0.018, 0.014, -0.004, 0.011] * 5,
    }
    p = analyze_portfolio(pos, equity_usd=1000.0, returns_by_symbol=rets, funding_rates_8h={"BTCUSDT": 0.0001})
    assert p["ok"] is True and p["gross_exposure_usd"] == 700.0 and p["net_exposure_usd"] == 300.0
    assert 0.0 < p["concentration_hhi"] <= 1.0
    assert len(p["stress_scenarios"]) == 3
    w = inverse_volatility_weights({"BTCUSDT": 0.02, "ETHUSDT": 0.04})
    assert w["BTCUSDT"] > w["ETHUSDT"] and sum(w.values()) == pytest.approx(1.0, abs=1e-3)
    fk = fractional_kelly_research(0.55, 0.02, 0.01)
    assert fk["ok"] is True and fk["capped_research_risk_frac"] <= 0.02

    sim = simulate_challenge(start_capital_usd=11.111111, target_capital_usd=1_000_000.0,
                             trades=100, win_rate=0.55, reward_risk=1.5, risk_per_trade_pct=1.0, runs=500)
    assert sim["ok"] is True and "THEORETICAL" in sim["label"]
    assert sim["math"]["multiple_required"] == pytest.approx(90000.0, rel=1e-2)
    assert sim["outcomes"]["p_reach_target"] == 0.0


def test_execution_readiness_and_order_state_machine():
    cid1 = make_client_order_id("stat_momentum", "BTCUSDT", "BUY", 1700000000000)
    cid2 = make_client_order_id("stat_momentum", "BTCUSDT", "BUY", 1700000000000)
    assert cid1 == cid2 and len(cid1) <= 36

    o = OrderRecord(cid1, "BTCUSDT", "BUY", 0.01, 50000.0)
    o.transition("PENDING_SUBMIT")
    o.transition("SUBMITTED")
    o.transition("PARTIALLY_FILLED")
    o.transition("FILLED")
    with pytest.raises(ValueError):
        o.transition("CANCELLED")

    assert validate_exchange_precision(0.0129, 50000.123, step_size=0.001, tick_size=0.1, min_notional=5.0)["qty"] == 0.012
    assert validate_exchange_precision(0.0001, 50000.0, step_size=0.001, min_notional=5.0)["ok"] is False
    assert reconcile_positions({"BTCUSDT": 0.1}, {"BTCUSDT": 0.1})["ok"] is True
    assert reconcile_positions({"BTCUSDT": 0.1}, {"BTCUSDT": 0.2})["action"] == "HALT_AND_RECONCILE"

    rd = readiness_assessment()
    assert rd["ready_for_live"] is False and rd["live_authorized_reachable"] is False
    assert rd["open_blockers"] >= 5


def test_strengthened_risk_engine_phase4_gates():
    cfg = {"app": {"mode": "PAPER", "live_locked": True},
           "risk": {"risk_per_trade_pct": 0.5, "max_notional_per_trade_usd": 100.0, "max_leverage": 3.0,
                    "min_rr": 1.2, "max_spread_bps": 8.0, "max_slippage_bps": 10.0,
                    "max_funding_rate_bps": 10.0, "max_account_leverage": 2.0,
                    "max_correlated_exposure_pct": 50.0, "taker_fee_bps": 5.0, "slippage_bps": 2.0}}
    dec = {"symbol": "BTCUSDT", "side": "BUY", "entry": 100.0, "stop": 98.0, "target": 105.0, "confidence": 0.65}
    acct = {"equity": 1000.0, "drawdown_pct": 0.0, "daily_pnl_pct": 0.0, "open_positions": 0, "open_symbols": []}
    dq = {"status": "OK", "age_ms": 200, "spread_bps": 1.0, "book_valid": True}
    assert evaluate_risk(dec, acct, dq, cfg)["approved"] is True
    assert "MANUAL_TRADING_LOCK" in evaluate_risk(dec, {**acct, "manual_trading_lock": True}, dq, cfg)["rejects"]
    assert "EXCHANGE_UNAVAILABLE" in evaluate_risk(dec, {**acct, "exchange_available": False}, dq, cfg)["rejects"]
    assert "ORDER_BOOK_INVALID" in evaluate_risk(dec, acct, {**dq, "book_valid": False}, cfg)["rejects"]
    assert "SLIPPAGE_TOO_HIGH" in evaluate_risk(dec, acct, {**dq, "estimated_slippage_bps": 25.0}, cfg)["rejects"]
    assert "FUNDING_RATE_EXTREME" in evaluate_risk(dec, acct, {**dq, "funding_rate_bps": 20.0}, cfg)["rejects"]
    assert "MAX_ACCOUNT_LEVERAGE" in evaluate_risk(dec, {**acct, "gross_leverage": 2.5}, dq, cfg)["rejects"]
    assert "MAX_CORRELATED_EXPOSURE" in evaluate_risk(dec, {**acct, "correlated_exposure_pct": 60.0}, dq, cfg)["rejects"]
    assert "LIVE_AUTHORIZED_FORBIDDEN" in evaluate_risk(
        dec, acct, dq, {**cfg, "app": {"mode": "LIVE_AUTHORIZED", "live_locked": False}}
    )["rejects"]


def test_research_api_endpoints_offline(monkeypatch):
    import yq.api as api_mod
    from yq.service import QuantOS

    q = QuantOS(start_loop=False)
    monkeypatch.setattr(api_mod, "_os_instance", q)
    client = TestClient(app)

    assert client.get("/api/research/catalog").status_code == 200
    assert client.get("/api/research/readiness").json()["ready_for_live"] is False
    assert client.get("/api/research/portfolio").status_code == 200
    sim = client.post("/api/research/challenge-sim", json={"trades": 100, "runs": 200})
    assert sim.status_code == 200 and sim.json()["ok"] is True
    assert "THEORETICAL" in sim.json()["label"]
    monkeypatch.setattr(api_mod, "_os_instance", None)
