"""Phase 21 — Exchange API, Risk Limits, 2-step LIVE_ARMED guard and release readiness tests."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest
from fastapi.testclient import TestClient

import yq.api as api_mod
from yq.api import app
from yq.execution import exchange_settings as es
from yq.execution.ccxt_executor import UnifiedExecutionEngine
from yq.harness import llm_providers


@pytest.fixture
def secrets_path(tmp_path, monkeypatch):
    p = tmp_path / "local_secrets.json"
    monkeypatch.setattr(es, "DEFAULT_SECRETS_PATH", p)
    monkeypatch.setattr(api_mod, "_unified_engine", None)
    from yq.harness import autopilot_loop
    monkeypatch.setattr(autopilot_loop, "_autopilot_singleton", None)
    return p


class TestExchangeSettingsPersistence:
    def test_defaults_safe(self, secrets_path):
        cfg = es.load_exchange_config()
        assert cfg["mode"] == "SHADOW_DRY_RUN"
        assert cfg["risk"]["max_order_notional_usd"] == 100.0
        assert cfg["risk"]["max_leverage"] == 5.0
        assert cfg["risk"]["max_daily_loss_pct"] == 2.0
        assert cfg["risk"]["max_open_positions"] == 3

    def test_save_keys_masked_and_llm_preserved(self, secrets_path):
        # Pre-existing LLM key must survive exchange writes.
        llm_providers.save_llm_config("nvidia", model="z-ai/glm4.7", api_key="nvapi-keep-9999", path=secrets_path)
        cfg = es.save_exchange_settings(exchange_keys={
            "binance_testnet_api_key": "abcd1234testkeywxyz",
            "binance_testnet_api_secret": "secret-testnet-0001",
        })
        assert cfg["exchange"]["binance_testnet_api_key"] == "abcd1234testkeywxyz"
        raw = json.loads(secrets_path.read_text(encoding="utf-8"))
        assert raw["llm"]["api_key"] == "nvapi-keep-9999"

        pub = es.public_exchange_payload()
        dumped = json.dumps(pub)
        assert pub["has_testnet_keys"] is True
        assert pub["has_live_keys"] is False
        assert pub["has_bybit_keys"] is False
        assert pub["masked_keys"]["binance_testnet_api_key_masked"] == "abcd****wxyz"
        assert "abcd1234testkeywxyz" not in dumped
        assert "secret-testnet-0001" not in dumped

    def test_blank_key_preserves_existing(self, secrets_path):
        es.save_exchange_settings(exchange_keys={"bybit_api_key": "bybit-key-12345678", "bybit_api_secret": "bybit-sec-12345678"})
        cfg = es.save_exchange_settings(exchange_keys={"bybit_api_key": "", "bybit_api_secret": None})
        assert cfg["exchange"]["bybit_api_key"] == "bybit-key-12345678"
        assert cfg["exchange"]["bybit_api_secret"] == "bybit-sec-12345678"
        assert es.public_exchange_payload()["has_bybit_keys"] is True


class TestTwoStepLiveGuard:
    def test_live_rejected_without_confirm_phrase(self, secrets_path):
        with pytest.raises(ValueError) as exc:
            es.save_exchange_settings(
                exchange_keys={
                    "binance_live_api_key": "live-key-aaaa1111",
                    "binance_live_api_secret": "live-secret-bbbb2222",
                },
                mode="LIVE_ARMED",
            )
        assert "ARM LIVE TRADING" in str(exc.value)
        assert es.load_exchange_config()["mode"] == "SHADOW_DRY_RUN"

    def test_live_rejected_with_wrong_phrase(self, secrets_path):
        with pytest.raises(ValueError):
            es.save_exchange_settings(
                exchange_keys={
                    "binance_live_api_key": "live-key-aaaa1111",
                    "binance_live_api_secret": "live-secret-bbbb2222",
                },
                mode="LIVE_ARMED",
                confirm_phrase="arm live trading",
            )

    def test_live_rejected_without_live_keys(self, secrets_path):
        with pytest.raises(ValueError) as exc:
            es.save_exchange_settings(mode="LIVE_ARMED", confirm_phrase="ARM LIVE TRADING")
        assert "Live" in str(exc.value) or "live" in str(exc.value)

    def test_live_rejected_when_kill_switch_active(self, secrets_path):
        es.save_exchange_settings(exchange_keys={
            "binance_live_api_key": "live-key-aaaa1111",
            "binance_live_api_secret": "live-secret-bbbb2222",
        })
        with pytest.raises(ValueError) as exc:
            es.save_exchange_settings(mode="LIVE_ARMED", confirm_phrase="ARM LIVE TRADING", kill_switch_active=True)
        assert "kill" in str(exc.value).lower()

    def test_live_accepted_with_2step(self, secrets_path):
        es.save_exchange_settings(exchange_keys={
            "binance_live_api_key": "live-key-aaaa1111",
            "binance_live_api_secret": "live-secret-bbbb2222",
        })
        cfg = es.save_exchange_settings(mode="LIVE_ARMED", confirm_phrase="ARM LIVE TRADING")
        assert cfg["mode"] == "LIVE_ARMED"
        assert es.public_exchange_payload()["live_trading_locked"] is False

    def test_kill_switch_reverts_armed_mode_to_shadow(self, secrets_path):
        es.save_exchange_settings(exchange_keys={
            "binance_live_api_key": "live-key-aaaa1111",
            "binance_live_api_secret": "live-secret-bbbb2222",
        })
        es.save_exchange_settings(mode="LIVE_ARMED", confirm_phrase="ARM LIVE TRADING")
        assert es.load_exchange_config()["mode"] == "LIVE_ARMED"
        es.force_shadow_mode()
        assert es.load_exchange_config()["mode"] == "SHADOW_DRY_RUN"

    def test_engine_kill_switch_reverts_and_blocks_order(self, secrets_path, tmp_path):
        es.save_exchange_settings(exchange_keys={
            "binance_live_api_key": "live-key-aaaa1111",
            "binance_live_api_secret": "live-secret-bbbb2222",
        })
        es.save_exchange_settings(mode="LIVE_ARMED", confirm_phrase="ARM LIVE TRADING")
        engine = UnifiedExecutionEngine(data_dir=str(tmp_path))
        assert engine.mode == "LIVE_ARMED"
        ks = engine.activate_kill_switch()
        assert ks["kill_switch_active"] is True
        assert engine.mode == "SHADOW_DRY_RUN"
        assert es.load_exchange_config()["mode"] == "SHADOW_DRY_RUN"
        r = engine.place_order(symbol="BTCUSDT", side="BUY", quantity=0.001, price=50000.0, stop_loss=49000.0)
        assert r["ok"] is False
        assert r["reason"] == "KILL_SWITCH_ACTIVE"
        engine.close()


class TestRiskLimits:
    def test_risk_bounds_validation(self, secrets_path):
        with pytest.raises(ValueError):
            es.save_exchange_settings(risk={"max_leverage": 21})
        with pytest.raises(ValueError):
            es.save_exchange_settings(risk={"max_leverage": 0})
        with pytest.raises(ValueError):
            es.save_exchange_settings(risk={"max_order_notional_usd": -5})
        with pytest.raises(ValueError):
            es.save_exchange_settings(risk={"max_daily_loss_pct": 99})
        with pytest.raises(ValueError):
            es.save_exchange_settings(risk={"max_open_positions": 0})

    def test_valid_risk_persists_and_engine_reads(self, secrets_path, tmp_path):
        cfg = es.save_exchange_settings(risk={
            "max_order_notional_usd": 250.0,
            "max_leverage": 10,
            "max_daily_loss_pct": 1.5,
            "max_open_positions": 2,
        })
        assert cfg["risk"]["max_order_notional_usd"] == 250.0
        assert cfg["risk"]["max_leverage"] == 10.0
        assert cfg["risk"]["max_open_positions"] == 2
        engine = UnifiedExecutionEngine(data_dir=str(tmp_path))
        assert engine.limits.max_order_notional_usd == 250.0
        assert engine.max_leverage == 10.0
        assert engine.limits.max_daily_loss_pct == 1.5
        assert engine.limits.max_open_positions == 2
        # Order above notional cap is rejected using the saved limit.
        r = engine.place_order(symbol="BTCUSDT", side="BUY", quantity=0.01, price=50000.0, stop_loss=49000.0)
        assert r["ok"] is False
        assert r["reason"] == "NOTIONAL_CAP_EXCEEDED"
        engine.close()


class TestExchangeSettingsApi:
    def test_get_exchange_defaults(self, secrets_path):
        c = TestClient(app)
        r = c.get("/api/settings/exchange")
        assert r.status_code == 200
        d = r.json()
        assert d["mode"] == "SHADOW_DRY_RUN"
        assert d["has_testnet_keys"] is False
        assert d["has_live_keys"] is False
        assert d["has_bybit_keys"] is False
        assert "risk" in d and d["risk"]["max_leverage"] == 5.0
        assert "api_key" not in json.dumps(d) or "masked" in json.dumps(d)

    def test_post_exchange_saves_masked(self, secrets_path):
        c = TestClient(app)
        r = c.post("/api/settings/exchange", json={
            "binance_testnet_api_key": "testnet-key-abcd1234",
            "binance_testnet_api_secret": "testnet-secret-wxyz5678",
            "max_order_notional_usd": 200.0,
            "max_leverage": 8,
        })
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True
        assert d["has_testnet_keys"] is True
        assert d["risk"]["max_order_notional_usd"] == 200.0
        assert d["risk"]["max_leverage"] == 8.0
        dumped = json.dumps(d)
        assert "testnet-key-abcd1234" not in dumped
        assert "testnet-secret-wxyz5678" not in dumped
        assert d["masked_keys"]["binance_testnet_api_key_masked"] == "test****1234"
        g = c.get("/api/settings/exchange")
        assert g.status_code == 200
        assert "testnet-key-abcd1234" not in json.dumps(g.json())

    def test_post_exchange_live_without_phrase_returns_400(self, secrets_path):
        c = TestClient(app)
        r = c.post("/api/settings/exchange", json={
            "binance_live_api_key": "live-key-abcd1234",
            "binance_live_api_secret": "live-secret-wxyz5678",
            "mode": "LIVE_ARMED",
        })
        assert r.status_code == 400
        assert "ARM LIVE TRADING" in str(r.json().get("detail"))

    def test_post_exchange_live_with_phrase_returns_200(self, secrets_path):
        c = TestClient(app)
        r = c.post("/api/settings/exchange", json={
            "binance_live_api_key": "live-key-abcd1234",
            "binance_live_api_secret": "live-secret-wxyz5678",
            "mode": "LIVE_ARMED",
            "confirm_phrase": "ARM LIVE TRADING",
        })
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True
        assert d["mode"] == "LIVE_ARMED"
        assert d["has_live_keys"] is True
        assert "live-key-abcd1234" not in json.dumps(d)

    def test_post_exchange_bad_risk_returns_400(self, secrets_path):
        c = TestClient(app)
        r = c.post("/api/settings/exchange", json={"max_leverage": 25})
        assert r.status_code == 400
        assert "max_leverage" in str(r.json().get("detail"))

    def test_exchange_test_route_modes(self, secrets_path, monkeypatch):
        calls = []

        def fake_test(mode=None, path=None, timeout=8.0):
            calls.append(mode)
            return {"ok": True, "mode": mode or "SHADOW_DRY_RUN", "latency_ms": 12, "balance_summary": {"probe": "ok"}}

        monkeypatch.setattr(es, "test_exchange_connection", fake_test)
        c = TestClient(app)
        r = c.post("/api/settings/exchange/test", json={"mode": "BINANCE_TESTNET"})
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True and d["mode"] == "BINANCE_TESTNET"
        assert calls == ["BINANCE_TESTNET"]

    def test_exchange_test_no_keys_reports_error(self, secrets_path):
        c = TestClient(app)
        r = c.post("/api/settings/exchange/test", json={"mode": "BINANCE_TESTNET"})
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is False
        assert "not configured" in (d.get("error") or "").lower()

    def test_release_routes_200(self, secrets_path):
        c = TestClient(app)
        for path in (
            "/",
            "/api/system/governance",
            "/api/research/leaderboards",
            "/api/research/validation_365d",
            "/api/settings/llm",
            "/api/settings/exchange",
            "/api/autopilot/status",
            "/api/execution/unified/status",
        ):
            r = c.get(path)
            assert r.status_code == 200, f"{path} returned {r.status_code}"
