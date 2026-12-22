import pytest

from yq.quant_agents import (AGENT_REGISTRY, breakout_strategy, build_features,
                       council_decision, evaluate_strategies, liquidity_strategy,
                       mean_reversion_strategy, momentum_strategy, registry_with_status)


def active_feats(**kw):
    base = {"ok": True, "price": 100.0, "atr": 1.0, "regime": "TREND", "regime_label": "TREND_UP",
            "dq": {"status": "OK", "flags": [], "confidence": 1.0}, "has_book": False, "has_derivs": False}
    base.update(kw)
    return base


def prop(agent, signal, score, conf=None):
    return {"agent": agent, "number": 0, "agent_version": "test", "signal": signal, "score": score,
            "confidence": conf if conf is not None else abs(score), "rationale_codes": ["TEST"]}


def test_registry_has_35_agents():
    assert len(AGENT_REGISTRY) == 35
    assert [a["n"] for a in AGENT_REGISTRY] == list(range(1, 36))
    rows = registry_with_status(None, [])
    assert len(rows) == 35


def test_no_data_abstains():
    feats = build_features({"symbol": "BTCUSDT", "candles": [], "errors": ["klines"]}, {"risk": {}})
    assert feats["ok"] is False
    d = council_decision(feats, {"risk": {}})
    assert d["side"] == "NO_TRADE"
    assert "NO_FEATURE_DATA" in d["rationale_codes"]
    p = momentum_strategy(feats)
    assert p["signal"] == "ABSTAIN"


def test_dq_gate_blocks_council():
    feats = active_feats(dq={"status": "DEGRADED", "flags": ["STALE"], "confidence": 0.6})
    props = [prop("momentum_strategy_agent", "BUY", 0.7), prop("breakout_strategy_agent", "BUY", 0.7)]
    d = council_decision(feats, {"risk": {"min_confidence": 0.55, "stop_atr_mult": 1.2, "target_atr_mult": 2.4}}, props)
    assert d["side"] == "NO_TRADE"
    assert "DATA_QUALITY_GATE" in d["rationale_codes"]


def test_council_requires_agreement_and_sets_levels():
    cfg = {"risk": {"min_confidence": 0.55, "stop_atr_mult": 1.2, "target_atr_mult": 2.4}}
    props = [
        prop("momentum_strategy_agent", "BUY", 0.6),
        prop("breakout_strategy_agent", "BUY", 0.6),
        prop("mean_reversion_strategy_agent", "ABSTAIN", 0.0),
        prop("order_flow_strategy_agent", "ABSTAIN", 0.0),
        prop("liquidity_strategy_agent", "ABSTAIN", 0.0),
        prop("derivatives_strategy_agent", "ABSTAIN", 0.0),
    ]
    d = council_decision(active_feats(), cfg, props, gate_dq=False)
    assert d["side"] == "BUY"
    assert d["action"] == "LONG"
    assert d["supporters"] == 2
    assert d["confidence"] >= 0.55
    assert d["entry"] == pytest.approx(100.0)
    assert d["stop"] == pytest.approx(98.8)
    assert d["target"] == pytest.approx(102.4)
    assert d["rr_gross"] == pytest.approx(2.0)
    assert "COUNCIL_APPROVED" in d["rationale_codes"]

    # single supporter is not enough
    only = [props[0]] + props[2:]
    d2 = council_decision(active_feats(), cfg, only, gate_dq=False)
    assert d2["side"] == "NO_TRADE"
    assert "INSUFFICIENT_AGREEMENT" in d2["rationale_codes"]


def test_council_blocks_conflicting_weighted_signals():
    cfg = {"risk": {"min_confidence": 0.55, "stop_atr_mult": 1.2, "target_atr_mult": 2.4}}
    props = [
        prop("momentum_strategy_agent", "BUY", 0.6),
        prop("breakout_strategy_agent", "BUY", 0.6),
        prop("order_flow_strategy_agent", "SELL", -0.8),
        prop("liquidity_strategy_agent", "SELL", -0.8),
        prop("mean_reversion_strategy_agent", "SELL", -0.8),
        prop("derivatives_strategy_agent", "ABSTAIN", 0.0),
    ]
    d = council_decision(active_feats(), cfg, props, gate_dq=False)
    assert d["side"] == "NO_TRADE"
    assert "CONFLICTING_SIGNALS" in d["rationale_codes"]
    assert d["oppose_weighted"] >= 0.6 * d["support_weighted"]


def test_strategy_rules_fire_on_clear_inputs():
    m = momentum_strategy({"ok": True, "trend": "UP", "trend_strength": 1.1, "roc10": 1.5, "rsi": 60.0})
    assert m["signal"] == "BUY" and m["score"] > 0.2
    m2 = momentum_strategy({"ok": True, "trend": "DOWN", "trend_strength": -1.1, "roc10": -1.5, "rsi": 40.0})
    assert m2["signal"] == "SELL" and m2["score"] < -0.2
    mr = mean_reversion_strategy({"ok": True, "zscore20": -2.0, "rsi": 30.0, "trend_strength": 0.2})
    assert mr["signal"] == "BUY"
    mr2 = mean_reversion_strategy({"ok": True, "zscore20": 2.0, "rsi": 70.0, "trend_strength": 0.2})
    assert mr2["signal"] == "SELL"
    liq = liquidity_strategy({"ok": True, "price": 100.0, "sweep_down": True, "profile": {"val": 99.0, "vah": 101.0}})
    assert liq["signal"] == "BUY"
    bo = breakout_strategy({"ok": True, "price": 105.0, "donchian_high": 104.0, "donchian_low": 98.0,
                            "volume_z": 1.5, "rv_ratio": 1.2})
    assert bo["signal"] == "BUY"
    # no book -> order-flow and liquidity wall logic abstain instead of inventing depth
    feats = active_feats(has_book=False)
    out = evaluate_strategies(feats)
    by_agent = {p["agent"]: p for p in out}
    assert by_agent["order_flow_strategy_agent"]["signal"] == "ABSTAIN"
    assert by_agent["derivatives_strategy_agent"]["signal"] == "ABSTAIN"
    assert len(out) == 6
