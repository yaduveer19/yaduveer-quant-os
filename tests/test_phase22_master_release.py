"""Phase 22 — Delta Exchange India, live model discovery, dual-pass critic, exchange-native safety, logo."""
import hmac
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest
from fastapi.testclient import TestClient

import yq.api as api_mod
from yq.api import app
from yq.execution import exchange_settings as es
from yq.execution.delta_india import (
    DeltaIndiaClient,
    DELTA_INDIA_LIVE_BASE_URL,
    DELTA_INDIA_TESTNET_BASE_URL,
    parse_delta_ticker,
    parse_delta_orderbook,
)
from yq.execution.ccxt_executor import UnifiedExecutionEngine
from yq.harness import llm_providers
from yq.harness import trading_brain as tb


@pytest.fixture
def secrets_path(tmp_path, monkeypatch):
    p = tmp_path / "local_secrets.json"
    monkeypatch.setattr(es, "DEFAULT_SECRETS_PATH", p)
    monkeypatch.setattr(llm_providers, "DEFAULT_SECRETS_PATH", p)
    monkeypatch.setattr(api_mod, "_unified_engine", None)
    monkeypatch.setattr(api_mod, "_harness_brain", None)
    from yq.harness import autopilot_loop
    monkeypatch.setattr(autopilot_loop, "_autopilot_singleton", None)
    llm_providers.clear_model_discovery_cache()
    yield p
    llm_providers.clear_model_discovery_cache()


class _FakeResp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else json.dumps(payload or {})

    def json(self):
        return self._payload


# ---------------------------------------------------------------------------
# Part A — Multi-provider key persistence + live model discovery
# ---------------------------------------------------------------------------


class TestProviderKeyPersistence:
    def test_each_provider_key_preserved_across_switches(self, secrets_path):
        llm_providers.save_llm_config("nvidia", model="minimaxai/minimax-m2", api_key="nvapi-nv-11112222", path=secrets_path)
        llm_providers.save_llm_config("google", model="gemini-2.5-flash", api_key="gkey-google-33334444", path=secrets_path)
        llm_providers.save_llm_config("agni", model="agni-1", base_url="https://agni.example/v1", api_key="agni-secret-55556666", path=secrets_path)

        raw = json.loads(secrets_path.read_text(encoding="utf-8"))
        pk = raw["llm"]["provider_keys"]
        assert pk["nvidia"] == "nvapi-nv-11112222"
        assert pk["google"] == "gkey-google-33334444"
        assert pk["agni"] == "agni-secret-55556666"

        # Switching back to nvidia with a blank key keeps nvidia's own key.
        cfg = llm_providers.save_llm_config("nvidia", model="minimaxai/minimax-m2", api_key=None, path=secrets_path)
        assert cfg["api_key"] == "nvapi-nv-11112222"
        assert cfg["key_masked"] == "nvapi-****2222"

        pub = llm_providers.public_llm_payload(secrets_path)
        dumped = json.dumps(pub)
        for rawkey in ("nvapi-nv-11112222", "gkey-google-33334444", "agni-secret-55556666"):
            assert rawkey not in dumped
        assert pub["provider_key_status"]["nvidia"]["has_key"] is True
        assert pub["provider_key_status"]["google"]["has_key"] is True
        assert pub["provider_key_status"]["agni"]["has_key"] is True
        assert pub["provider_key_status"]["nvidia"]["key_masked"] == "nvapi-****2222"


class TestLiveModelDiscovery:
    def test_nvidia_discovery_ranks_preferred_and_returns_25_plus(self, secrets_path, monkeypatch):
        llm_providers.save_llm_config("nvidia", model="minimaxai/minimax-m2", api_key="nvapi-live-99998888", path=secrets_path)
        families = [
            "minimaxai/minimax-m2", "moonshotai/kimi-k2-instruct", "z-ai/glm4.7",
            "deepseek-ai/deepseek-r1", "qwen/qwen3-235b", "meta/llama-3.3-70b-instruct",
            "mistralai/mistral-large", "nvidia/llama-3.1-nemotron-70b",
        ]
        extras = [f"vendor{i}/chat-model-{i}" for i in range(25)]
        non_chat = ["nvidia/nv-embedqa-e5-v5", "nvidia/bge-m3", "nvidia/stt-whisper-large"]
        ids = [{"id": m} for m in families + extras + non_chat]
        calls = {"n": 0}

        def fake_get(url, headers=None, timeout=None, **kwargs):
            calls["n"] += 1
            assert url == "https://integrate.api.nvidia.com/v1/models"
            assert headers.get("Authorization") == "Bearer nvapi-live-99998888"
            return _FakeResp(200, {"data": ids})

        monkeypatch.setattr(llm_providers.httpx, "get", fake_get)
        res = llm_providers.discover_provider_models("nvidia", path=secrets_path)
        assert res["ok"] is True
        assert res["live"] is True
        assert res["source"] == "live"
        assert res["count"] >= 25
        model_ids = [m["id"] for m in res["models"]]
        assert "nvidia/nv-embedqa-e5-v5" not in model_ids
        assert "nvidia/bge-m3" not in model_ids
        assert "nvidia/stt-whisper-large" not in model_ids
        # Preferred families ranked at the top.
        top10 = set(model_ids[:10])
        for fam in ("minimax", "kimi", "glm", "deepseek", "qwen", "llama", "mistral"):
            assert any(fam in mid.lower() for mid in top10), f"{fam} not in top 10: {top10}"
        assert "nvapi-live-99998888" not in json.dumps(res)

        # Second call is served from the 10-minute cache (no extra HTTP call).
        res2 = llm_providers.discover_provider_models("nvidia", path=secrets_path)
        assert res2["cached"] is True
        assert calls["n"] == 1

    def test_discovery_fallback_to_presets_when_offline(self, secrets_path, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("offline")

        monkeypatch.setattr(llm_providers.httpx, "get", boom)
        res = llm_providers.discover_provider_models("nvidia", path=secrets_path)
        assert res["live"] is False
        assert res["source"] == "preset"
        assert res["count"] == len(llm_providers.get_provider("nvidia")["preset_models"])
        assert any(m["id"] == "minimaxai/minimax-m2" for m in res["models"])


class TestVerifyAllProviders:
    def test_verify_all_switches_active_default_to_verified_nvidia_model(self, secrets_path, monkeypatch):
        llm_providers.save_llm_config("nvidia", model="bad-model", api_key="nvapi-nv-11112222", path=secrets_path)
        llm_providers.save_llm_config("google", model="gemini-2.5-flash", api_key="gkey-google-33334444", path=secrets_path)
        llm_providers.save_llm_config("agni", model="agni-1", base_url="https://agni.example/v1", api_key="agni-secret-55556666", path=secrets_path)
        # Active provider is agni after last save; switch active back to nvidia.
        llm_providers.save_llm_config("nvidia", model="bad-model", api_key=None, path=secrets_path)

        def fake_discover(pid, timeout=10.0, path=None):
            if pid == "nvidia":
                models = [
                    {"id": "minimaxai/minimax-m2", "label": "MiniMax M2", "priority": 0, "tier": "preferred"},
                    {"id": "moonshotai/kimi-k2-instruct", "label": "Kimi", "priority": 1, "tier": "preferred"},
                ] * 15
            elif pid == "google":
                models = [{"id": "gemini-2.5-flash", "label": "Flash", "priority": 0, "tier": "preferred"}]
            else:
                models = [{"id": "agni-1", "label": "Agni", "priority": 0, "tier": "preferred"}]
            return {"ok": True, "provider": pid, "models": models, "count": len(models),
                    "source": "live", "live": True, "base_url": "",
                    "has_key": True, "key_masked": "****", "error": None}

        def fake_test(cfg, timeout=10.0):
            if cfg["provider"] == "nvidia":
                if cfg["model"] == "bad-model":
                    return {"ok": False, "latency_ms": 5, "model": cfg["model"], "error": "HTTP 404"}
                return {"ok": True, "latency_ms": 42, "model": cfg["model"], "reply_preview": "OK"}
            if cfg["provider"] == "google":
                return {"ok": True, "latency_ms": 20, "model": cfg["model"], "reply_preview": "OK"}
            return {"ok": False, "latency_ms": 20, "model": cfg["model"], "error": "HTTP 500"}

        monkeypatch.setattr(llm_providers, "discover_provider_models", fake_discover)
        monkeypatch.setattr(llm_providers, "test_llm_connection", fake_test)
        res = llm_providers.verify_all_configured_providers(path=secrets_path, timeout=3.0)
        assert res["ok"] is True
        assert res["active_default_updated"] is True
        assert res["active_provider"] == "nvidia"
        assert res["active_model"] in ("minimaxai/minimax-m2", "moonshotai/kimi-k2-instruct")
        by_id = {p["provider"]: p for p in res["providers"]}
        assert by_id["nvidia"]["ok"] is True
        assert by_id["nvidia"]["working_models_count"] == 30
        assert by_id["google"]["ok"] is True
        assert by_id["agni"]["ok"] is False
        dumped = json.dumps(res)
        for rawkey in ("nvapi-nv-11112222", "gkey-google-33334444", "agni-secret-55556666"):
            assert rawkey not in dumped
        assert es.load_exchange_config()["mode"] == "SHADOW_DRY_RUN"


# ---------------------------------------------------------------------------
# Part B — Delta Exchange India + exchange-native safety
# ---------------------------------------------------------------------------


class TestDeltaIndiaUnit:
    def test_hmac_signature_matches_spec(self):
        secret = "delta-secret-xyz"
        method, ts, path, query, payload = "POST", "1730000000", "/v2/orders", "", '{"a":1}'
        expected = hmac.new(
            secret.encode(),
            (method + ts + path + query + payload).encode(),
            hashlib.sha256,
        ).hexdigest()
        assert DeltaIndiaClient.sign(secret, method, ts, path, query, payload) == expected
        # GET with query string included.
        expected_get = hmac.new(
            secret.encode(),
            ("GET" + ts + "/v2/wallet/balances" + "a=1&b=2" + "").encode(),
            hashlib.sha256,
        ).hexdigest()
        assert DeltaIndiaClient.sign(secret, "GET", ts, "/v2/wallet/balances", "a=1&b=2", "") == expected_get

    def test_base_urls_and_global_blocked(self):
        assert DELTA_INDIA_LIVE_BASE_URL == "https://api.india.delta.exchange"
        assert DELTA_INDIA_TESTNET_BASE_URL == "https://cdn-ind.testnet.deltaex.org"
        c = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL)
        assert c.is_testnet is True
        c.close()
        with pytest.raises(ValueError):
            DeltaIndiaClient(base_url="https://api.delta.exchange")
        with pytest.raises(ValueError):
            DeltaIndiaClient(base_url="https://evil.example.com")

    def test_symbol_mapping(self):
        assert DeltaIndiaClient.canonical_symbol("BTCUSDT") == "BTCUSD"
        assert DeltaIndiaClient.canonical_symbol("ETHUSDT") == "ETHUSD"
        assert DeltaIndiaClient.canonical_symbol("SOLUSDT") == "SOLUSD"
        assert DeltaIndiaClient.canonical_symbol("XRPUSDT") == "XRPUSD"
        assert DeltaIndiaClient.canonical_symbol("BNBUSDT") == "BNBUSD"
        assert DeltaIndiaClient.canonical_symbol("DOGEUSDT") == "DOGEUSD"
        assert DeltaIndiaClient.canonical_symbol("BTCUSD") == "BTCUSD"

    def test_ticker_and_orderbook_parsers(self):
        t = parse_delta_ticker({
            "result": {
                "symbol": "BTCUSD",
                "mark_price": "50000",
                "quotes": {"best_bid": "49990", "best_ask": "50010"},
                "turnover_usd": "1234567",
                "funding_rate": "0.0001",
            }
        }, "BTCUSD")
        assert t["last"] == 50000.0
        assert t["bid"] == 49990.0
        assert t["ask"] == 50010.0
        assert t["bid_ask_spread_bps"] == pytest.approx((20 / 50000) * 10000)
        assert t["funding_rate"] == 0.0001
        ob = parse_delta_orderbook({
            "result": {"bids": [["49990", "10"], ["49980", "20"]], "asks": [["50010", "5"]]}
        }, "BTCUSD")
        assert ob["bids"][0] == [49990.0, 10.0]
        assert ob["asks"][0] == [50010.0, 5.0]


class FakeDeltaHttp:
    """Stateful fake Delta HTTP client. Never touches the network."""

    def __init__(self, fail_stop=False, close_all_clears=False):
        self.requests = []
        self.orders = []
        self.fail_stop = fail_stop
        self.close_all_clears = close_all_clears
        self.open_positions = [{"product_id": 27, "symbol": "BTCUSD", "size": 2, "side": "buy"}]
        self._order_seq = 0

    def request(self, method, url, headers=None, content=None):
        body = json.loads(content) if content else None
        self.requests.append({"method": method, "url": url, "headers": headers or {}, "body": body})
        path = url.split("delta.exchange")[-1].split("deltaex.org")[-1]
        if method == "GET" and path.startswith("/v2/products"):
            return _FakeResp(200, {"result": [
                {"id": 27, "symbol": "BTCUSD", "contract_value": "0.001", "state": "live", "contract_type": "perpetual_futures"},
                {"id": 28, "symbol": "ETHUSD", "contract_value": "0.01", "state": "live", "contract_type": "perpetual_futures"},
            ]})
        if method == "POST" and path.startswith("/v2/orders"):
            self.orders.append(body)
            if body and body.get("order_type") == "stop_market_order" and self.fail_stop:
                return _FakeResp(400, {"error": "stop rejected"}, text='{"error":"stop rejected"}')
            self._order_seq += 1
            if body and body.get("reduce_only") and body.get("order_type") == "market_order":
                self.open_positions = []
            return _FakeResp(200, {"result": {"id": f"ORD-{self._order_seq}", "success": True}})
        if method == "DELETE" and path.startswith("/v2/orders/all"):
            return _FakeResp(200, {"result": {"cancelled": True}})
        if method == "GET" and path.startswith("/v2/positions/margined"):
            return _FakeResp(200, {"result": list(self.open_positions)})
        if method == "POST" and path.startswith("/v2/positions/close_all"):
            if self.close_all_clears:
                self.open_positions = []
            return _FakeResp(200, {"result": {"ok": True}})
        return _FakeResp(404, {"error": "not found"}, text='{"error":"not found"}')


class TestDeltaExchangeNativeSafety:
    def test_order_attaches_exchange_native_sl_and_tp(self):
        http = FakeDeltaHttp()
        c = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL, api_key="k", api_secret="s", http_client=http)
        res = c.place_order("BTCUSDT", "BUY", quantity=1, stop_loss=49000.0, take_profit=52000.0)
        assert res["ok"] is True
        assert res["symbol"] == "BTCUSD"
        assert res["product_id"] == 27
        types = [o["order_type"] for o in http.orders]
        assert types == ["market_order", "stop_market_order", "take_profit_market"]
        sl, tp = http.orders[1], http.orders[2]
        assert sl["reduce_only"] is True and sl["side"] == "sell" and sl["stop_price"] == "49000.0"
        assert tp["reduce_only"] is True and tp["side"] == "sell" and tp["stop_price"] == "52000.0"
        assert res["stop_loss_order_id"] is not None
        assert res["take_profit_order_id"] is not None
        # Auth headers are present on POST /v2/orders.
        order_req = [r for r in http.requests if r["method"] == "POST"][0]
        for h in ("api-key", "signature", "timestamp", "User-Agent", "Content-Type"):
            assert h in order_req["headers"]

    def test_fail_safe_rollback_when_stop_fails(self):
        http = FakeDeltaHttp(fail_stop=True)
        c = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL, api_key="k", api_secret="s", http_client=http)
        res = c.place_order("BTCUSDT", "BUY", quantity=1, stop_loss=49000.0)
        assert res["ok"] is False
        assert res["position_closed"] is True
        assert res["rollback"]["ok"] is True
        # Sequence: market entry, stop (fails), reduce_only market close rollback.
        types = [o["order_type"] for o in http.orders]
        assert types == ["market_order", "stop_market_order", "market_order"]
        rollback = http.orders[-1]
        assert rollback["reduce_only"] is True
        assert rollback["side"] == "sell"

    def test_kill_switch_flattens_and_verifies_flat(self):
        http = FakeDeltaHttp(close_all_clears=False)
        c = DeltaIndiaClient(base_url=DELTA_INDIA_TESTNET_BASE_URL, api_key="k", api_secret="s", http_client=http)
        res = c.activate_kill_switch()
        assert res["kill_switch_active"] is True
        assert res["verified_flat"] is True
        assert res["cancel_all_orders"]["ok"] is True
        assert any(o.get("reduce_only") for o in http.orders)
        assert any(r["method"] == "DELETE" and "/v2/orders/all" in r["url"] for r in http.requests)


class FakeCCXT:
    def __init__(self, fail_stop=False, open_positions=None):
        self.calls = []
        self.fail_stop = fail_stop
        self.positions = list(open_positions or [])
        self._id = 0

    def create_order(self, symbol, otype, side, amount, price=None, params=None):
        self.calls.append({"symbol": symbol, "type": otype, "side": side, "amount": amount, "params": dict(params or {})})
        if otype == "STOP_MARKET" and self.fail_stop:
            raise RuntimeError("stop rejected")
        self._id += 1
        if otype == "market" and (params or {}).get("reduceOnly"):
            self.positions = []
        return {"id": f"CC-{self._id}", "status": "FILLED"}

    def cancel_all_orders(self, symbol=None):
        self.calls.append({"cancel_all_orders": symbol})
        return []

    def fetch_positions(self, symbols=None):
        return list(self.positions)

    def close(self):
        pass


class TestCCXTExchangeNativeSafety:
    def _engine(self, secrets_path, tmp_path):
        es.save_exchange_settings(
            active_exchange="binance",
            exchange_keys={
                "binance_testnet_api_key": "testnet-key-aaaa1111",
                "binance_testnet_api_secret": "testnet-secret-bbbb2222",
            },
        )
        return UnifiedExecutionEngine(mode="BINANCE_TESTNET", data_dir=str(tmp_path))

    def test_ccxt_registers_sl_tp_and_rollback(self, secrets_path, tmp_path):
        engine = self._engine(secrets_path, tmp_path)
        fake = FakeCCXT()
        engine._exchange = fake
        res = engine.place_order(symbol="BTCUSDT", side="BUY", order_type="MARKET", quantity=0.001,
                                 price=50000.0, stop_loss=49000.0, take_profit=52000.0)
        assert res["ok"] is True
        types = [c["type"] for c in fake.calls if "type" in c]
        assert "STOP_MARKET" in types and "TAKE_PROFIT_MARKET" in types
        sl_call = next(c for c in fake.calls if c.get("type") == "STOP_MARKET")
        assert sl_call["params"].get("reduceOnly") is True
        assert sl_call["side"] == "sell"
        assert res["stop_loss_order_id"] is not None

        # Rollback when protective stop fails.
        fake2 = FakeCCXT(fail_stop=True)
        engine._exchange = fake2
        res2 = engine.place_order(symbol="ETHUSDT", side="BUY", order_type="MARKET", quantity=0.001,
                                  price=3000.0, stop_loss=2900.0)
        assert res2["ok"] is False
        assert res2["rollback"]["ok"] is True
        assert any(c.get("type") == "market" and c.get("params", {}).get("reduceOnly") is True for c in fake2.calls)
        engine.close()

    def test_ccxt_kill_switch_flatten_and_verified_flat(self, secrets_path, tmp_path):
        engine = self._engine(secrets_path, tmp_path)
        fake = FakeCCXT(open_positions=[{"symbol": "BTC/USDT:USDT", "side": "long", "contracts": 0.001}])
        engine._exchange = fake
        ks = engine.activate_kill_switch()
        assert ks["kill_switch_active"] is True
        assert ks["verified_flat"] is True
        assert ks["exchange_flatten"]["attempted"] is True
        assert ks["exchange_flatten"]["cancelled"] is True
        assert any(c.get("type") == "market" and c.get("params", {}).get("reduceOnly") is True for c in fake.calls)
        assert any("cancel_all_orders" in c for c in fake.calls)
        engine.close()

    def test_status_reports_dynamic_llm_and_credentials(self, secrets_path, tmp_path):
        # No LLM key => fallback.
        engine = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(tmp_path))
        st = engine.status()
        assert st["llm_brain_status"] == "QUANT_SYNTH_FALLBACK"
        assert st["exchange"] == "delta_india"
        engine.close()

        llm_providers.save_llm_config("nvidia", model="minimaxai/minimax-m2", api_key="nvapi-xyz-12345678", path=secrets_path)
        engine2 = UnifiedExecutionEngine(mode="SHADOW_DRY_RUN", data_dir=str(tmp_path))
        st2 = engine2.status()
        assert st2["llm_brain_status"] == "LLM_CONNECTED"
        assert st2["llm_model"] == "minimaxai/minimax-m2"
        assert st2["credentials_configured"] is True
        engine2.close()


# ---------------------------------------------------------------------------
# Part C — Dual-pass adversarial critic + risk profiles
# ---------------------------------------------------------------------------


class TestAdversarialCritic:
    def _snapshot(self, spread=2.0, lasts=(50000.0, 50001.0), funding=0.0001):
        return {
            "symbols": {
                "BTCUSDT": {
                    "binance": {"last": lasts[0], "bid_ask_spread_bps": spread, "funding_rate": funding},
                    "bybit": {"last": lasts[1] if len(lasts) > 1 else lasts[0], "bid_ask_spread_bps": spread, "funding_rate": funding},
                    "delta_india": {"last": lasts[0], "bid_ask_spread_bps": spread, "funding_rate": funding},
                    "hyperliquid": {"last": lasts[-1], "bid_ask_spread_bps": spread, "funding_rate": funding},
                }
            },
            "global": {"fear_greed_index": 50},
        }

    def test_critic_approves_good_setup(self):
        decision = {"action": "LONG", "confidence": 0.8, "stop_loss_bps": 100.0, "take_profit_bps": 300.0}
        crit = tb.run_adversarial_critic(decision, self._snapshot(), "BTCUSDT",
                                         risk_profile={"name": "BALANCED", "min_rr": 2.0, "min_confidence": 0.65})
        assert crit["approved"] is True
        assert crit["verdict"] == "APPROVED"
        assert crit["reasons"] == []

    def test_critic_vetoes_weak_rr(self):
        decision = {"action": "LONG", "confidence": 0.8, "stop_loss_bps": 100.0, "take_profit_bps": 120.0}
        crit = tb.run_adversarial_critic(decision, self._snapshot(), "BTCUSDT",
                                         risk_profile={"name": "BALANCED", "min_rr": 2.0, "min_confidence": 0.65})
        assert crit["approved"] is False
        assert crit["verdict"] == "VETO"
        assert any(r.startswith("WEAK_RR") for r in crit["reasons"])

    def test_critic_vetoes_wide_spread_and_divergence_and_funding(self):
        decision = {"action": "SHORT", "confidence": 0.9, "stop_loss_bps": 100.0, "take_profit_bps": 300.0}
        snap = self._snapshot(spread=30.0, lasts=(50000.0, 51000.0), funding=0.005)
        crit = tb.run_adversarial_critic(decision, snap, "BTCUSDT",
                                         risk_profile={"name": "BALANCED", "min_rr": 2.0, "min_confidence": 0.65})
        assert crit["approved"] is False
        joined = " ".join(crit["reasons"])
        assert "WIDE_SPREAD" in joined
        assert "VENUE_DIVERGENCE" in joined
        assert "FUNDING_TRAP" in joined

    def test_decide_downgrades_vetoed_proposal_to_flat(self, secrets_path, monkeypatch):
        client = tb.LLMBrainClient()
        client.connected = False
        monkeypatch.setattr(client, "reload", lambda: client.status())
        monkeypatch.setattr(client, "_quant_synth_decide", lambda *a, **k: {
            "action": "LONG", "symbol": "BTCUSDT", "scenario": "SCENARIO_TREND_BREAKOUT",
            "confidence": 0.55, "entry_type": "MARKET", "stop_loss_bps": 100.0,
            "take_profit_bps": 120.0, "rationale": "proposer wants long",
        })
        decision = client.decide(self._snapshot(), "BTCUSDT", [], [])
        assert decision["proposed_action"] == "LONG"
        assert decision["action"] == "FLAT"
        assert decision["critic"]["approved"] is False
        assert "CRITIC VETO" in decision["rationale"]


class TestRiskProfiles:
    def test_profiles_selectable_and_apply_leverage_defaults(self, secrets_path):
        cfg = es.save_exchange_settings(risk_profile="CONSERVATIVE")
        assert cfg["profile"] == "CONSERVATIVE"
        assert cfg["risk"]["max_leverage"] == 3.0
        cfg = es.save_exchange_settings(risk_profile="CHALLENGE_AGGRESSIVE")
        assert cfg["profile"] == "CHALLENGE_AGGRESSIVE"
        assert cfg["risk"]["max_leverage"] == 15.0
        pub = es.public_exchange_payload()
        assert set(pub["profiles"].keys()) == {"CONSERVATIVE", "BALANCED", "CHALLENGE_AGGRESSIVE"}
        assert pub["profiles"]["CONSERVATIVE"]["min_rr"] == 2.0
        assert pub["profiles"]["CONSERVATIVE"]["min_confidence"] == 0.72
        assert pub["profiles"]["CHALLENGE_AGGRESSIVE"]["min_rr"] == 2.5
        assert pub["profiles"]["CHALLENGE_AGGRESSIVE"]["atr_trailing_stop"] is True
        with pytest.raises(ValueError):
            es.save_exchange_settings(risk_profile="YOLO")

    def test_delta_keys_saved_masked_and_live_guard(self, secrets_path):
        cfg = es.save_exchange_settings(exchange_keys={
            "delta_testnet_api_key": "deltatest-abcd1234",
            "delta_testnet_api_secret": "deltatest-secret-5678",
        })
        assert cfg["exchange"]["delta_testnet_api_key"] == "deltatest-abcd1234"
        pub = es.public_exchange_payload()
        assert pub["has_delta_testnet_keys"] is True
        assert pub["has_delta_live_keys"] is False
        assert pub["active_exchange"] == "delta_india"
        dumped = json.dumps(pub)
        assert "deltatest-abcd1234" not in dumped
        assert "deltatest-secret-5678" not in dumped
        assert pub["masked_keys"]["delta_testnet_api_key_masked"] == "delt****1234"

        # Delta live keys + 2-step phrase arms; without phrase it fails.
        with pytest.raises(ValueError):
            es.save_exchange_settings(
                exchange_keys={"delta_live_api_key": "deltalive-key-9999", "delta_live_api_secret": "deltalive-secret-8888"},
                mode="LIVE_ARMED",
            )
        cfg2 = es.save_exchange_settings(
            exchange_keys={"delta_live_api_key": "deltalive-key-9999", "delta_live_api_secret": "deltalive-secret-8888"},
            mode="LIVE_ARMED", confirm_phrase="ARM LIVE TRADING",
        )
        assert cfg2["mode"] == "LIVE_ARMED"
        assert es.public_exchange_payload()["has_delta_live_keys"] is True


# ---------------------------------------------------------------------------
# API + logo + shortcuts + desktop routes
# ---------------------------------------------------------------------------


class TestPhase22ApiAndAssets:
    def test_api_models_route_returns_200(self, secrets_path, monkeypatch):
        def fake_discover(pid, timeout=10.0, path=None):
            return {"ok": True, "provider": pid, "models": [{"id": "m1", "label": "m1"}], "count": 1,
                    "source": "live", "live": True, "cached": False}
        monkeypatch.setattr(llm_providers, "discover_provider_models", fake_discover)
        c = TestClient(app)
        r = c.get("/api/settings/llm/models?provider=nvidia")
        assert r.status_code == 200
        d = r.json()
        assert d["provider"] == "nvidia" and d["count"] == 1

    def test_api_verify_all_route_returns_200(self, secrets_path, monkeypatch):
        def fake_verify(path=None, timeout=8.0, max_candidates=5):
            return {"ok": True, "providers": [{"provider": "nvidia", "ok": True, "working_models_count": 30,
                    "verified_model": "minimaxai/minimax-m2", "latency_ms": 10, "error": None}],
                    "active_provider": "nvidia", "active_model": "minimaxai/minimax-m2",
                    "active_default_updated": False}
        monkeypatch.setattr(llm_providers, "verify_all_configured_providers", fake_verify)
        c = TestClient(app)
        r = c.post("/api/settings/llm/verify-all", json={})
        assert r.status_code == 200
        assert r.json()["providers"][0]["verified_model"] == "minimaxai/minimax-m2"

    def test_exchange_route_profile_and_delta(self, secrets_path):
        c = TestClient(app)
        r = c.post("/api/settings/exchange", json={
            "risk_profile": "CONSERVATIVE",
            "active_exchange": "delta_india",
            "delta_testnet_api_key": "delta-api-11112222",
            "delta_testnet_api_secret": "delta-sec-33334444",
        })
        assert r.status_code == 200
        d = r.json()
        assert d["profile"] == "CONSERVATIVE"
        assert d["active_exchange"] == "delta_india"
        assert d["has_delta_testnet_keys"] is True
        assert "delta-api-11112222" not in json.dumps(d)
        g = c.get("/api/settings/exchange")
        assert g.status_code == 200
        assert "delta-api-11112222" not in json.dumps(g.json())

    def test_logo_assets_exist(self):
        svg = ROOT / "desktop" / "assets" / "yaduveer_logo.svg"
        ico = ROOT / "desktop" / "assets" / "yaduveer_logo.ico"
        assert svg.exists() and svg.stat().st_size > 200
        assert ico.exists() and ico.stat().st_size > 1000
        assert "<svg" in svg.read_text(encoding="utf-8")
        # ICO file header magic: 00 00 01 00
        assert ico.read_bytes()[:4] == b"\x00\x00\x01\x00"

    def test_windows_shortcuts_exist(self):
        home = Path.home()
        desktop_candidates = [
            home / "OneDrive" / "Desktop" / "YADUVEER QUANT OS.lnk",
            home / "Desktop" / "YADUVEER QUANT OS.lnk",
        ]
        programs = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "YADUVEER QUANT OS.lnk"
        assert any(p.exists() and p.stat().st_size > 0 for p in desktop_candidates), "Desktop shortcut missing"
        assert programs.exists() and programs.stat().st_size > 0, "Start Menu shortcut missing"

    def test_desktop_os_routes_200(self, secrets_path):
        c = TestClient(app)
        for path in (
            "/",
            "/static/assets/yaduveer_logo.svg",
            "/static/assets/yaduveer_logo.ico",
            "/api/settings/llm",
            "/api/settings/exchange",
            "/api/execution/unified/status",
            "/api/autopilot/status",
            "/api/system/governance",
        ):
            r = c.get(path)
            assert r.status_code == 200, f"{path} returned {r.status_code}"
