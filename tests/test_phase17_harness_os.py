"""Phase 17 — World Data Hub + Harness Brain + Unified Execution OS tests."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest
from fastapi.testclient import TestClient

from yq.api import app
from yq.data.world_data_hub import build_unified_snapshot
from yq.harness.trading_brain import TradingHarnessBrain, SCENARIOS
from yq.execution.ccxt_executor import UnifiedExecutionEngine, LiveExecutionBlockedError


class TestWorldDataHubFallback:
    def test_minimal_snapshot_components(self):
        snap = build_unified_snapshot(["BTCUSDT"])
        assert "symbols" in snap
        assert "global" in snap
        keys = list(snap["symbols"]["BTCUSDT"].keys())
        assert "binance" in keys or "bybit" in keys or "basis_bps" in keys


class TestTradingHarnessBrainScoring:
    def test_scenarios_constant_count(self):
        assert len(SCENARIOS) == 4

    def test_all_four_scenarios_present_in_output(self):
        brain = TradingHarnessBrain(data_dir=str(ROOT / "data"))
        snap = build_unified_snapshot(["BTCUSDT"])
        result = brain.evaluate(snap, symbol="BTCUSDT")
        scenarios = result.get("scenarios", {})
        for s in SCENARIOS:
            assert s in scenarios
            sc = scenarios[s]
            assert "score" in sc
            assert "rationale" in sc
            assert isinstance(sc["score"], (int, float))
            assert 0.0 <= sc["score"] <= 1.0

    def test_llm_decision_schema(self):
        brain = TradingHarnessBrain(data_dir=str(ROOT / "data"))
        snap = build_unified_snapshot(["BTCUSDT"])
        result = brain.evaluate(snap, symbol="BTCUSDT")
        decision = result.get("llm_decision", {})
        required_keys = {"action", "symbol", "scenario", "confidence", "entry_type",
                         "stop_loss_bps", "take_profit_bps", "rationale"}
        for k in required_keys:
            assert k in decision

    def test_llm_decision_confidence_range(self):
        brain = TradingHarnessBrain(data_dir=str(ROOT / "data"))
        snap = build_unified_snapshot(["BTCUSDT"])
        result = brain.evaluate(snap, symbol="BTCUSDT")
        conf = result.get("llm_decision", {}).get("confidence", -1)
        assert 0.0 <= conf <= 1.0

    def test_llm_decision_scenario_is_known(self):
        brain = TradingHarnessBrain(data_dir=str(ROOT / "data"))
        snap = build_unified_snapshot(["BTCUSDT"])
        result = brain.evaluate(snap, symbol="BTCUSDT")
        llm_scenario = result.get("llm_decision", {}).get("scenario", "")
        # Scenario name should be one of the known scenarios (with or without SCENARIO_ prefix)
        scenario_keys = list(result.get("scenarios", {}).keys())
        scenario_names = [s.replace("SCENARIO_", "") for s in scenario_keys]
        assert llm_scenario in scenario_keys or llm_scenario in scenario_names


class TestUnifiedExecutionModes:
    def test_shadow_dry_run_mode(self):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(ROOT / "data"))
        assert engine.mode == "SHADOW_DRY_RUN"

    def test_live_armed_raises_block_error(self):
        with pytest.raises(LiveExecutionBlockedError):
            UnifiedExecutionEngine(mode="LIVE_ARMED", data_dir=str(ROOT / "data"))

    def test_shadow_dry_run_place_order_ok(self):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(ROOT / "data"))
        r = engine.place_order(
            symbol="BTCUSDT", side="BUY", order_type="MARKET",
            quantity=0.001, price=50000.0, stop_loss=49000.0
        )
        assert r["ok"] is True
        assert r["mode"] == "SHADOW_DRY_RUN"

    def test_shadow_dry_run_kill_switch_blocks_subsequent(self):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(ROOT / "data"))
        engine.place_order(symbol="BTCUSDT", side="BUY", order_type="MARKET",
                          quantity=0.001, price=50000.0, stop_loss=49000.0)
        ks = engine.activate_kill_switch()
        assert ks.get("kill_switch_active") is True
        r = engine.place_order(symbol="ETHUSDT", side="BUY", order_type="MARKET",
                              quantity=0.001, price=3000.0, stop_loss=2900.0)
        assert r["ok"] is False
        assert r.get("reason") == "KILL_SWITCH_ACTIVE"

    def test_shadow_dry_run_kill_switch_reset(self):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(ROOT / "data"))
        engine.activate_kill_switch()
        assert engine.kill_switch_active is True
        engine.reset_kill_switch()
        assert engine.kill_switch_active is False

    def test_non_canonical_symbol_rejected(self):
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(ROOT / "data"))
        r = engine.place_order(symbol="FOOUSDT", side="BUY", quantity=0.001, price=10.0)
        assert r["ok"] is False
        assert r["reason"] == "NON_CANONICAL_SYMBOL"


@pytest.fixture
def client():
    return TestClient(app)


class TestDesktopApiRoutes:

    def test_world_snapshot_endpoint(self, client):
        r = client.get("/api/world/snapshot")
        assert r.status_code == 200
        d = r.json()
        assert "symbols" in d
        assert "global" in d

    def test_harness_evaluate_endpoint(self, client):
        r = client.post("/api/harness/evaluate", json={"symbol": "BTCUSDT"})
        assert r.status_code == 200
        d = r.json()
        assert d.get("ok") or "llm_decision" in d

    def test_unified_engine_status(self, client):
        r = client.get("/api/execution/unified/status")
        assert r.status_code == 200
        d = r.json()
        assert d.get("mode") == "SHADOW_DRY_RUN"
        assert d.get("live_authorized") == "UNREACHABLE"

    def test_world_harness_routes_exist(self, client):
        r = client.get("/api/world/snapshot")
        assert r.status_code == 200
        r = client.post("/api/harness/evaluate", json={"symbol": "BTCUSDT"})
        assert r.status_code == 200
        r = client.get("/api/execution/unified/status")
        assert r.status_code == 200
        r = client.post("/api/execution/testnet/kill-switch", json={"active": False})
        assert r.status_code == 200
        r = client.post("/api/execution/testnet/dry-run-order", json={
            "symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET",
            "quantity": 0.001, "price": 50000.0,
        })
        assert r.status_code == 200
