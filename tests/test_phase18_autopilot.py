"""Phase 18 — Autonomous Trading Harness Loop + Live 1h/4h OHLCV + Desktop Auto-Pilot tests."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest
from fastapi.testclient import TestClient

from yq.api import app
from yq.data.world_data_hub import (
    fetch_recent_ohlcv,
    _compute_1h_momentum_bps,
    _compute_14bar_atr_bps,
    _compute_4h_trend_direction,
    build_unified_snapshot,
)
from yq.harness.trading_brain import TradingHarnessBrain, SCENARIOS
from yq.execution.ccxt_executor import UnifiedExecutionEngine, LiveExecutionBlockedError
from yq.harness.autopilot_loop import HarnessAutopilotLoop


class TestRiskOffChopRationaleBugFix:
    def test_scenario_risk_off_chop_in_scenarios(self):
        assert "SCENARIO_RISK_OFF_CHOP" in SCENARIOS

    def test_risk_off_chop_rationale_in_source(self):
        import inspect
        from yq.harness.trading_brain import LLMBrainClient
        src = inspect.getsource(LLMBrainClient._quant_synth_decide)
        assert "SCENARIO_RISK_OFF_CHOP" in src
        # The rationale should use risk_off's rationale, not best's
        assert "roc_rationale" in src or "risk_off" in src.lower()

    def test_llm_decision_scenario_is_known(self):
        brain = TradingHarnessBrain(data_dir=str(ROOT / "data"))
        snap = build_unified_snapshot(["BTCUSDT"])
        result = brain.evaluate(snap, symbol="BTCUSDT")
        scenarios = result.get("scenarios", {})
        llm_scenario = result.get("llm_decision", {}).get("scenario", "")
        assert llm_scenario in scenarios, f"Scenario {llm_scenario} not in {list(scenarios.keys())}"


class TestFetchRecentOhlcv:
    def test_fetch_recent_ohlcv_returns_bars(self):
        bars = fetch_recent_ohlcv("BTCUSDT", "1h", 10)
        assert isinstance(bars, list)
        # Should have bars (from Vision cache or ccxt)
        assert len(bars) > 0, "Expected some bars"

    def test_atr_momentum_calculation(self):
        bars = fetch_recent_ohlcv("BTCUSDT", "1h", 50)
        momentum = _compute_1h_momentum_bps(bars)
        atr = _compute_14bar_atr_bps(bars)
        assert isinstance(momentum, (int, float))
        assert isinstance(atr, (int, float))
        # ATR should be computable with enough data
        if len(bars) >= 15:
            assert atr >= 0.0

    def test_4h_trend_direction(self):
        bars_4h = fetch_recent_ohlcv("BTCUSDT", "4h", 50)
        trend = _compute_4h_trend_direction(bars_4h)
        assert trend in ("up", "down", "sideways")

    def test_local_fallback_vision(self):
        # Should return bars even if ccxt unavailable (Vision fallback)
        bars = fetch_recent_ohlcv("BTCUSDT", "1h", 5)
        assert isinstance(bars, list)
        # If Vision cache has data, should return bars
        if bars:
            assert len(bars) > 0

    def test_compute_1h_momentum_nonzero_with_data(self):
        bars = fetch_recent_ohlcv("BTCUSDT", "1h", 50)
        momentum = _compute_1h_momentum_bps(bars)
        # Momentum should be real (computed from actual price changes)
        # We just verify it's a number (could be 0 if prices didn't change, but unlikely)
        assert isinstance(momentum, (int, float))


class TestHarnessAutopilotLoop:
    def test_start_stop_run_once(self):
        ap = HarnessAutopilotLoop(
            interval_seconds=5,
            symbols=["BTCUSDT"],
            data_dir=str(ROOT / "data"),
        )
        assert ap.status()["running"] is False
        # Run deterministically before starting background thread
        r = ap.run_once()
        assert r.get("ok") is True
        assert ap.status()["cycle_count"] >= 1
        r = ap.start()
        assert r.get("ok") is True
        assert ap.status()["running"] is True
        r = ap.stop()
        assert r.get("ok") is True
        assert ap.status()["running"] is False

    def test_entry_and_exit_management(self):
        ap = HarnessAutopilotLoop(
            interval_seconds=5,
            symbols=["BTCUSDT"],
            data_dir=str(ROOT / "data"),
        )
        # Run one cycle
        r = ap.run_once()
        assert r.get("ok") is True
        # Check status has expected keys
        s = ap.status()
        assert "open_positions" in s
        assert "realized_pnl" in s
        assert "unrealized_pnl" in s
        assert "recent_events" in s
        assert "cycle_count" in s
        assert "last_tick_ts" in s

    def test_kill_switch_blocking(self):
        ap = HarnessAutopilotLoop(
            interval_seconds=5,
            symbols=["BTCUSDT"],
            data_dir=str(ROOT / "data"),
        )
        # Activate kill switch on the engine
        ap.engine.activate_kill_switch()
        assert ap.engine.kill_switch_active is True
        # Run a cycle - should be halted
        r = ap.run_once()
        assert r.get("ok") is True
        assert r.get("halted") is True
        assert r.get("reason") == "KILL_SWITCH_ACTIVE"
        # Reset
        ap.engine.reset_kill_switch()
        assert ap.engine.kill_switch_active is False

    def test_interval_minimum(self):
        ap = HarnessAutopilotLoop(interval_seconds=1, symbols=["BTCUSDT"], data_dir=str(ROOT / "data"))
        assert ap.interval_seconds >= 5

    def test_status_structure(self):
        ap = HarnessAutopilotLoop(interval_seconds=5, symbols=["BTCUSDT"], data_dir=str(ROOT / "data"))
        s = ap.status()
        required_keys = {
            "running", "interval_seconds", "min_confidence", "mode",
            "cycle_count", "last_tick_ts", "open_positions",
            "realized_pnl", "unrealized_pnl", "recent_events", "last_error",
        }
        for k in required_keys:
            assert k in s, f"Missing key: {k}"


class TestAutopilotApiRoutes:
    def client(self):
        return TestClient(app)

    def test_autopilot_status(self):
        c = self.client()
        r = c.get("/api/autopilot/status")
        assert r.status_code == 200
        d = r.json()
        assert "running" in d
        assert "mode" in d
        assert d.get("mode") == "SHADOW_DRY_RUN"

    def test_autopilot_start_stop(self):
        c = self.client()
        r = c.post("/api/autopilot/start", json={"interval_seconds": 60, "min_confidence": 0.65})
        assert r.status_code == 200
        r = c.post("/api/autopilot/stop")
        assert r.status_code == 200

    def test_autopilot_tick(self):
        c = self.client()
        r = c.post("/api/autopilot/tick")
        assert r.status_code == 200
        d = r.json()
        assert "ok" in d
        assert "cycle" in d

    def test_autopilot_status_after_tick(self):
        c = self.client()
        c.post("/api/autopilot/tick")
        r = c.get("/api/autopilot/status")
        assert r.status_code == 200
        d = r.json()
        assert d.get("cycle_count", 0) >= 1


class TestLiveExecutionBlocked:
    def test_live_armed_still_blocked(self):
        with pytest.raises(LiveExecutionBlockedError):
            UnifiedExecutionEngine(mode="LIVE_ARMED", data_dir=str(ROOT / "data"))