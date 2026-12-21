"""API tests for Phase 2 stream/storage endpoints (mocked, no network)."""
from fastapi.testclient import TestClient

import yq.api as api_mod
from yq.service import QuantOS
from p2_helpers import rest_snapshot


def make_client(monkeypatch):
    quant = QuantOS(start_loop=False)
    monkeypatch.setattr(api_mod, "_os_instance", quant)
    return TestClient(api_mod.app), quant


def test_stream_and_storage_endpoints_report_honest_offline_state(monkeypatch):
    client, _ = make_client(monkeypatch)
    with client as c:
        r = c.get("/api/stream/status")
        assert r.status_code == 200
        s = r.json()
        assert s["running"] is False and s["overall_status"] == "DISCONNECTED"
        assert s["data_mode"] == "OFFLINE" and "NOT live streaming" in s["note"]
        assert s["dropped_events"] == 0 and s["storage"]["status"] == "DISABLED"
        assert "LIVE" not in s["label"].replace("STREAM OFF", "")

        r = c.get("/api/stream/symbol?symbol=ETHUSDT")
        assert r.status_code == 200
        sym = r.json()
        assert sym["symbol"] == "ETHUSDT" and sym["mode"] == "OFFLINE"
        assert sym["feed_status"] == "DISCONNECTED" and sym["book"] is None
        assert sym["recent_trades"] == []

        r = c.get("/api/storage/status")
        assert r.status_code == 200 and r.json()["status"] == "DISABLED"

        assert c.get("/api/stream/symbol?symbol=bad%20symbol!").status_code == 400

        r = c.get("/api/state")
        st = r.json()
        assert st["stream"]["running"] is False and st["stream"]["data_mode"] == "OFFLINE"
        assert st["storage"]["status"] == "DISABLED"
        assert "stream" in st["config_public"]
        assert st["safety"]["live_locked"] is True and st["safety"]["order_placement_enabled"] is False

        agents = {a["agent"]: a for a in c.get("/api/agents").json()["agents"]}
        assert agents["order_book_agent"]["status"] == "ACTIVE"
        assert agents["footprint_agent"]["status"] == "PARTIAL"
        assert agents["liquidity_agent"]["status"] == "PARTIAL"
        assert "WebSocket" in agents["binance_data_agent"]["note"]


def test_quantos_does_not_start_stream_when_disabled_or_start_loop_false(monkeypatch):
    quant = QuantOS(start_loop=False)
    assert quant.market_runtime is None
    cfg = quant.cfg
    assert cfg["stream"]["enabled"] is True  # enabled in default config…
    st = quant.stream_status()
    assert st["running"] is False  # …but tests / no-loop mode never start it
    assert quant.stream_symbol("BTCUSDT")["feed_status"] == "DISCONNECTED"
    assert quant.storage_status()["status"] == "DISABLED"

    cfg2 = __import__("copy").deepcopy(cfg)
    cfg2["stream"]["enabled"] = False
    q2 = QuantOS(cfg2, start_loop=False, start_stream=True)
    assert q2.market_runtime is None  # disabled config never opens a socket
    assert q2.stream_status()["label"] == "STREAM OFF - REST FALLBACK"


def test_analyze_symbol_uses_rest_fallback_without_runtime(monkeypatch):
    quant = QuantOS(start_loop=False)
    snap = rest_snapshot("BTCUSDT")
    call = {"enrich": 0}

    class FakeClient:
        def snapshot(self, symbol, interval, bars):
            return snap

    quant.client = FakeClient()
    a = quant.analyze_symbol("BTCUSDT", "5m", 300, snapshot=snap)
    assert a["error"] is None
    feats = a["features"]
    assert feats["ok"] is True and feats["dq"]["status"] == "OK"
    assert feats["dq"]["source"] == "rest_snapshot" and feats["has_book"] is True
    assert a["decision"]["provenance"]["source"] == "rest_snapshot"
    assert a["risk"]["action"] in ("APPROVE", "NO_TRADE", "REJECT")
    assert all("provenance" in ag for ag in a["analysis_agents"])
    assert all("provenance" in p for p in a["proposals"])


def test_analyze_symbol_with_injected_stream_runtime_enriches_and_gates(monkeypatch):
    from yq.market_runtime import MarketDataRuntime
    from p2_helpers import FakeClock, stream_cfg

    clock = FakeClock(1_700_000_000_000)
    cfg = stream_cfg(symbols=["BTCUSDT"])
    rt = MarketDataRuntime(cfg, start_connector=False, clock=clock,
                           snapshot_provider=lambda sym: {"last_update_id": 100, "bids": [["100.0", "5"]],
                                                          "asks": [["101.0", "4"]], "event_ts_ms": clock.t,
                                                          "time_ms": clock.t})
    quant = QuantOS(cfg, start_loop=False, client=object())
    quant.market_runtime = rt  # injected, not started -> stream OFFLINE
    snap = rest_snapshot("BTCUSDT", clock.t)

    class FakeClient:
        def snapshot(self, symbol, interval, bars):
            return snap

    quant.client = FakeClient()
    a = quant.analyze_symbol("BTCUSDT", "5m", 300, snapshot=snap)
    assert a["error"] is None
    feats = a["features"]
    assert feats["dq"]["status"] == "INVALID" and feats["dq"]["source"] == "stream_blocked"
    assert "STREAM_DISCONNECTED" in feats["dq"]["flags"]
    assert a["decision"]["side"] == "NO_TRADE"
    assert "DATA_QUALITY_GATE" in a["decision"]["rationale_codes"]
    assert a["risk"]["approved"] is False
    assert quant._live_mid("BTCUSDT") is None
