"""Phase 16 — Binance Futures Testnet execution adapter + Desktop OS wiring tests.

No network required. SHADOW_DRY_RUN mode (no env keys in CI).
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest
from fastapi.testclient import TestClient

from yq.api import app
from yq.execution.binance_testnet import (
    BinanceFuturesTestnetClient,
    LiveExecutionBlockedError,
    TESTNET_BASE_URL,
    CANONICAL_SYMBOLS,
)


# ---------------------------------------------------------------------------
# LiveExecutionBlockedError on non-testnet URLs
# ---------------------------------------------------------------------------
class TestLiveBlock:
    def test_mainnet_url_raises(self):
        with pytest.raises(LiveExecutionBlockedError):
            BinanceFuturesTestnetClient(base_url="https://fapi.binance.com")

    def test_other_host_raises(self):
        with pytest.raises(LiveExecutionBlockedError):
            BinanceFuturesTestnetClient(base_url="https://example.com")

    def test_testnet_url_ok(self):
        c = BinanceFuturesTestnetClient()
        assert c.base_url == TESTNET_BASE_URL


# ---------------------------------------------------------------------------
# Risk guard rejections
# ---------------------------------------------------------------------------
class TestRiskGuard:
    def _client(self):
        return BinanceFuturesTestnetClient(starting_equity_usd=1000.0)

    def test_non_canonical_symbol_rejected(self):
        c = self._client()
        r = c.place_order(symbol="FOOUSDT", side="BUY", quantity=0.001, price=10.0)
        assert r["ok"] is False
        assert r["reason"] == "NON_CANONICAL_SYMBOL"

    def test_notional_cap_exceeded(self):
        c = self._client()
        # 10 * 100 = 1000 > 100 cap
        r = c.place_order(symbol="BTCUSDT", side="BUY", quantity=10, price=100.0)
        assert r["ok"] is False
        assert r["reason"] == "NOTIONAL_CAP_EXCEEDED"

    def test_daily_loss_breaker(self):
        c = self._client()
        c._daily_realized_loss_usd = 50.0  # 5% of 1000 > 2%
        r = c.place_order(symbol="BTCUSDT", side="BUY", quantity=0.001, price=10.0)
        assert r["ok"] is False
        assert r["reason"] == "DAILY_LOSS_CIRCUIT_BREAKER"

    def test_kill_switch_blocks(self):
        c = self._client()
        c.activate_kill_switch()
        r = c.place_order(symbol="BTCUSDT", side="BUY", quantity=0.001, price=10.0)
        assert r["ok"] is False
        assert r["reason"] == "KILL_SWITCH_ACTIVE"


# ---------------------------------------------------------------------------
# SHADOW_DRY_RUN order lifecycle + kill-switch flatten + audit log
# ---------------------------------------------------------------------------
class TestShadowDryRun:
    def test_order_lifecycle_and_audit(self, tmp_path):
        c = BinanceFuturesTestnetClient(data_dir=str(tmp_path / "data"))
        assert c.mode == "SHADOW_DRY_RUN"
        r = c.place_order(symbol="BTCUSDT", side="BUY", order_type="MARKET", quantity=0.001, price=50000.0)
        assert r["ok"] is True
        assert r["mode"] == "SHADOW_DRY_RUN"
        assert r["status"] == "FILLED"
        # position updated
        assert c._positions.get("BTCUSDT", 0) == pytest.approx(0.001)
        # audit log written
        audit_path = tmp_path / "data" / "testnet_audit" / "orders.jsonl"
        assert audit_path.exists()
        lines = audit_path.read_text().strip().splitlines()
        assert len(lines) >= 1
        import json
        rec = json.loads(lines[-1])
        assert rec["action"] == "place_order"
        assert rec["result"] == "FILLED"

    def test_kill_switch_flatten(self, tmp_path):
        c = BinanceFuturesTestnetClient(data_dir=str(tmp_path / "data2"))
        c.place_order(symbol="BTCUSDT", side="BUY", quantity=0.001, price=50000.0)
        assert c._positions.get("BTCUSDT", 0) != 0
        res = c.flatten_all_positions()
        assert res["ok"] is True
        assert res["kill_switch_active"] is True
        assert c.kill_switch_active is True
        # positions zeroed
        assert c._positions.get("BTCUSDT", 0) == 0
        # subsequent order blocked
        r = c.place_order(symbol="ETHUSDT", side="BUY", quantity=0.001, price=3000.0)
        assert r["ok"] is False
        assert r["reason"] == "KILL_SWITCH_ACTIVE"

    def test_kill_switch_reset(self, tmp_path):
        c = BinanceFuturesTestnetClient(data_dir=str(tmp_path / "data3"))
        c.activate_kill_switch()
        assert c.kill_switch_active is True
        c.reset_kill_switch()
        assert c.kill_switch_active is False


# ---------------------------------------------------------------------------
# Desktop API routes
# ---------------------------------------------------------------------------
@pytest.fixture
def client():
    return TestClient(app)


class TestDesktopApiRoutes:
    def test_governance(self, client):
        r = client.get("/api/system/governance")
        assert r.status_code == 200
        d = r.json()
        assert d["live_authorized"] == "UNREACHABLE"
        assert "testnet_mode" in d
        assert "kill_switch_active" in d

    def test_leaderboards(self, client):
        r = client.get("/api/research/leaderboards")
        assert r.status_code == 200
        d = r.json()
        assert d["live_authorized"] == "UNREACHABLE"
        assert d["phase15"] is not None
        assert isinstance(d["phase15"].get("leaderboard"), list)
        assert len(d["phase15"]["leaderboard"]) > 0

    def test_testnet_status(self, client):
        r = client.get("/api/execution/testnet/status")
        assert r.status_code == 200
        d = r.json()
        assert d["mode"] in ("SHADOW_DRY_RUN", "TESTNET_READY")
        assert d["live_authorized"] == "UNREACHABLE"

    def test_kill_switch_endpoint(self, client):
        r = client.post("/api/execution/testnet/kill-switch", json={"active": True})
        assert r.status_code == 200
        d = r.json()
        assert d["kill_switch_active"] is True
        # reset
        r2 = client.post("/api/execution/testnet/kill-switch", json={"active": False})
        assert r2.status_code == 200
        assert r2.json()["kill_switch_active"] is False

    def test_dry_run_order_endpoint(self, client):
        # reset kill switch first
        client.post("/api/execution/testnet/kill-switch", json={"active": False})
        r = client.post("/api/execution/testnet/dry-run-order", json={
            "symbol": "BTCUSDT", "side": "BUY", "order_type": "MARKET",
            "quantity": 0.001, "price": 50000.0,
        })
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True
