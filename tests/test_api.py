"""API tests with no background scan loop and no network access."""
from fastapi.testclient import TestClient

import yq.api as api_mod
from yq.service import QuantOS


def make_client(monkeypatch):
    quant = QuantOS(start_loop=False)
    monkeypatch.setattr(api_mod, "_os_instance", quant)
    return TestClient(api_mod.app), quant


def test_health_agents_challenge_and_static(monkeypatch):
    client, quant = make_client(monkeypatch)
    with client as c:
        r = c.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["mode"] == "PAPER" and body["live_locked"] is True
        assert body["name"] == "YADUVEER QUANT AI"

        r = c.get("/api/agents")
        assert r.status_code == 200
        assert len(r.json()["agents"]) == 35

        r = c.get("/api/challenge")
        assert r.status_code == 200
        ch = r.json()
        assert ch["math"]["multiple_required"] == 90000.0
        assert "PAPER" in ch["tracker"]["mode"]
        assert ch["tracker"]["withdrawable_usd"] == 0.0

        r = c.get("/api/state")
        assert r.status_code == 200
        st = r.json()
        assert st["safety"]["live_locked"] is True
        assert st["safety"]["order_placement_enabled"] is False
        assert st["app"]["mode"] == "PAPER"
        assert len(st["agents_registry"]) == 35

        r = c.get("/")
        assert r.status_code == 200 and "YADUVEER" in r.text
        r = c.get("/static/app.js")
        assert r.status_code == 200 and "renderDashboard" in r.text
        r = c.get("/static/styles.css")
        assert r.status_code == 200


def test_input_validation(monkeypatch):
    client, _ = make_client(monkeypatch)
    with client as c:
        assert c.get("/api/market?symbol=bad%20symbol!").status_code == 400
        assert c.get("/api/market?symbol=BTCUSDT&interval=7m").status_code == 400
        assert c.get("/api/market?symbol=BTCUSDT&bars=10").status_code == 422
        assert c.post("/api/backtest", json={"symbol": "BTCUSDT", "interval": "15m", "bars": 50}).status_code == 422


def test_paper_toggle_kill_switch_and_reset(monkeypatch):
    client, _ = make_client(monkeypatch)
    with client as c:
        r = c.post("/api/auto-trade", json={"enabled": False})
        assert r.status_code == 200 and r.json()["auto_trade_paper"] is False
        r = c.post("/api/kill-switch", json={"active": True})
        assert r.status_code == 200 and r.json()["kill_switch"] is True
        r = c.get("/api/state")
        assert r.json()["account"]["kill_switch"] is True
        r = c.post("/api/kill-switch", json={"active": False})
        assert r.status_code == 200 and r.json()["kill_switch"] is False
        r = c.post("/api/paper/reset", json={"starting_equity": 11.11})
        assert r.status_code == 200
        assert r.json()["account"]["equity"] == 11.11
        r = c.post("/api/paper/close", json={"position_id": "pos_missing"})
        assert r.status_code == 200 and r.json()["ok"] is False
        r = c.post("/api/auto-trade", json={"enabled": True})
        assert r.json()["auto_trade_paper"] is True
