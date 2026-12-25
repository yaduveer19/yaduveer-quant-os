"""Phase 19 — fixes + 365d structural edge validation tests."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import json
import pytest
from fastapi.testclient import TestClient
from yq.api import app
from yq.data.world_data_hub import (
    fetch_recent_ohlcv, _compute_1h_momentum_bps,
    _compute_14bar_atr_bps, _compute_4h_trend_direction,
)
from yq.harness.autopilot_loop import HarnessAutopilotLoop


class TestPhase19OhlcvFixes:
    def test_fetch_returns_bars(self):
        bars = fetch_recent_ohlcv("BTCUSDT", "1h", 10)
        assert isinstance(bars, list)
        assert len(bars) > 0

    def test_atr_reasonable(self):
        bars = fetch_recent_ohlcv("BTCUSDT", "1h", 50)
        atr = _compute_14bar_atr_bps(bars)
        assert isinstance(atr, (int, float))
        assert 0 <= atr <= 5000

    def test_trend_direction_valid(self):
        bars_4h = fetch_recent_ohlcv("BTCUSDT", "4h", 50)
        trend = _compute_4h_trend_direction(bars_4h)
        assert trend in ("up", "down", "sideways")


class TestPhase19ApiEndpoint:
    def test_validation_365d_endpoint(self):
        c = TestClient(app)
        r = c.get("/api/research/validation_365d")
        assert r.status_code == 200
        d = r.json()
        assert "live_authorized" in d
        assert d["live_authorized"] == "UNREACHABLE"
        assert "phase19" in d
        if d["phase19"] is not None:
            assert "verdict" in d["phase19"]
            assert "leaderboard" in d["phase19"]


class TestPhase19AutopilotBestStrategy:
    def test_status_has_best_validated_strategy(self):
        ap = HarnessAutopilotLoop(interval_seconds=5, symbols=["BTCUSDT"], data_dir=str(ROOT / "data"))
        s = ap.status()
        assert "best_validated_strategy" in s
