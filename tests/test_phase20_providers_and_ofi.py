"""Phase 20 — NVIDIA-first LLM providers, Hyperliquid L2 feed, and OFI/Microprice tests."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import json
import math
import pytest
from fastapi.testclient import TestClient

from yq.api import app
from yq.harness import llm_providers
from yq.research import microstructure_ofi as ms
import yq.data.world_data_hub as wdh


class TestLLMProviderOrdering:
    def test_provider_order_nvidia_first(self):
        ids = [p["id"] for p in llm_providers.get_providers()]
        assert ids[0] == "nvidia"
        assert ids.index("google") < ids.index("opencode") < ids.index("agni")

    def test_nvidia_presets_include_expected_models(self):
        nv = llm_providers.get_provider("nvidia")
        assert nv["base_url"] == "https://integrate.api.nvidia.com/v1"
        model_ids = {m["id"] for m in nv["preset_models"]}
        assert "minimaxai/minimax-m2" in model_ids
        assert "moonshotai/kimi-k2-instruct" in model_ids
        assert "z-ai/glm4.7" in model_ids
        assert "deepseek-ai/deepseek-r1" in model_ids

    def test_google_and_ollama_defaults(self):
        google = llm_providers.get_provider("google")
        assert google["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai/"
        assert {"gemini-2.5-flash", "gemini-2.5-pro"} <= {m["id"] for m in google["preset_models"]}
        ollama = llm_providers.get_provider("ollama")
        assert ollama["base_url"] == "http://localhost:11434/v1"
        assert ollama["requires_key"] is False

    def test_opencode_and_agni_are_configurable(self):
        for pid in ("opencode", "agni"):
            p = llm_providers.get_provider(pid)
            assert p["allow_custom_model"] is True
            assert p["configurable_base_url"] is True
            assert p["base_url"] == ""


class TestMaskedKeyPersistence:
    def test_save_and_mask_key_in_temp_file(self, tmp_path):
        secret_path = tmp_path / "local_secrets.json"
        cfg = llm_providers.save_llm_config(
            "nvidia",
            model="moonshotai/kimi-k2-instruct",
            api_key="nvapi-test-secret-1234",
            path=secret_path,
        )
        assert cfg["provider"] == "nvidia"
        assert cfg["api_key"] == "nvapi-test-secret-1234"
        on_disk = json.loads(secret_path.read_text(encoding="utf-8"))
        assert on_disk["llm"]["api_key"] == "nvapi-test-secret-1234"

        public = llm_providers.public_llm_payload(secret_path)
        assert public["providers"][0]["id"] == "nvidia"
        assert public["has_key"] is True
        assert public["key_masked"] == "nvapi-****1234"
        assert "nvapi-test-secret-1234" not in json.dumps(public)

    def test_blank_key_preserves_existing_for_same_provider(self, tmp_path):
        secret_path = tmp_path / "local_secrets.json"
        llm_providers.save_llm_config("nvidia", model="z-ai/glm4.7", api_key="nvapi-keep-9999", path=secret_path)
        cfg = llm_providers.save_llm_config("nvidia", model="z-ai/glm4.7", api_key=None, path=secret_path)
        assert cfg["api_key"] == "nvapi-keep-9999"
        assert cfg["key_masked"] == "nvapi-****9999"

    def test_mask_function_never_returns_raw(self):
        raw = "sk-abcdefghijklmnop"
        masked = llm_providers.mask_api_key(raw)
        assert masked != raw and "****" in masked
        assert llm_providers.mask_api_key("") == ""


class TestHyperliquidParser:
    SAMPLE_L2 = {
        "coin": "BTC",
        "time": 1700000000000,
        "levels": [
            [{"px": "100.0", "qty": "10"}, {"px": "99.5", "qty": "20"}],
            [{"px": "101.0", "qty": "5"}, {"px": "101.5", "qty": "7"}],
        ],
    }

    SAMPLE_META = [
        {"universe": [{"name": "BTC"}, {"name": "ETH"}]},
        [
            {"funding": "0.0001", "openInterest": "1000", "markPx": "100.5", "oraclePx": "100.4", "dayNtlVlm": "500000"},
            {"funding": "-0.0002", "openInterest": "2000", "markPx": "3000", "oraclePx": "2999", "dayNtlVlm": "900000"},
        ],
    ]

    def test_l2_parser_normalizes_top_levels(self):
        parsed = wdh.parse_hyperliquid_l2_book(self.SAMPLE_L2, depth=20)
        assert parsed is not None
        assert parsed["best_bid"] == 100.0
        assert parsed["bid_qty"] == 10.0
        assert parsed["best_ask"] == 101.0
        assert parsed["ask_qty"] == 5.0
        assert parsed["mid"] == 100.5
        assert parsed["bids"][0] == [100.0, 10.0]
        assert parsed["asks"][0] == [101.0, 5.0]
        assert parsed["spread_bps"] == pytest.approx((1.0 / 100.5) * 10000.0)

    def test_l2_parser_handles_real_hyperliquid_sz_field(self):
        payload = {
            "time": 1700000000000,
            "levels": [
                [{"px": "49811.0", "sz": "9.80148", "n": 29}],
                [{"px": "49812.0", "sz": "2.30309", "n": 11}],
            ],
        }
        parsed = wdh.parse_hyperliquid_l2_book(payload)
        assert parsed is not None
        assert parsed["bid_qty"] == pytest.approx(9.80148)
        assert parsed["ask_qty"] == pytest.approx(2.30309)
        mp = ms.compute_stoikov_microprice(parsed["best_bid"], parsed["bid_qty"], parsed["best_ask"], parsed["ask_qty"])
        assert mp["queue_imbalance"] > 0.0
        assert mp["microprice_skew_bps"] > 0.0

    def test_meta_parser_reads_funding_oi_mark(self):
        parsed = wdh.parse_hyperliquid_meta_and_ctxs(self.SAMPLE_META)
        assert parsed["BTC"]["funding_rate"] == pytest.approx(0.0001)
        assert parsed["BTC"]["open_interest"] == 1000.0
        assert parsed["ETH"]["mark_price"] == 3000.0

    def test_hyperliquid_fetch_falls_back_gracefully(self, monkeypatch):
        monkeypatch.setattr(wdh, "_hyperliquid_post", lambda payload, timeout=3.0: None)
        out = wdh.fetch_hyperliquid_data(["BTCUSDT", "ETHUSDT"], timeout=0.2)
        assert set(out) == {"BTCUSDT", "ETHUSDT"}
        assert out["BTCUSDT"]["available"] is False
        assert out["BTCUSDT"]["microstructure"]["available"] is False

    def test_hyperliquid_fetch_success_includes_microstructure(self, monkeypatch):
        def fake_post(payload, timeout=3.0):
            if payload.get("type") == "metaAndAssetCtxs":
                return self.SAMPLE_META
            if payload.get("type") == "l2Book" and payload.get("coin") == "BTC":
                return self.SAMPLE_L2
            return None

        monkeypatch.setattr(wdh, "_hyperliquid_post", fake_post)
        out = wdh.fetch_hyperliquid_data(["BTCUSDT"], timeout=0.2)
        btc = out["BTCUSDT"]
        assert btc["available"] is True
        assert btc["funding_rate"] == pytest.approx(0.0001)
        assert btc["microstructure"]["available"] is True
        assert btc["microstructure"]["source"] == "hyperliquid_l2"
        assert btc["microstructure"]["best_bid"] == 100.0

    def test_unified_snapshot_has_three_venues_offline(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("offline")

        monkeypatch.setattr(wdh.ccxt, "binance", boom)
        monkeypatch.setattr(wdh.ccxt, "bybit", boom)
        monkeypatch.setattr(wdh, "fetch_hyperliquid_data", lambda symbols, timeout=3.0: {
            "BTCUSDT": {
                "available": True, "last": 100.5, "bid": 100.0, "ask": 101.0,
                "bid_ask_spread_bps": 99.5, "volume_24h": 1.0, "funding_rate": 0.0001,
                "open_interest": 10.0, "mark_price": 100.5, "oracle_price": 100.4,
                "l2_levels": {"bids": [[100.0, 10.0]], "asks": [[101.0, 5.0]]},
                "microstructure": {"available": True, "microprice_skew_bps": 1.0, "queue_imbalance": 0.2,
                                   "ofi_zscore": 0.0, "trade_imbalance": 0.0, "combined_score": 0.1,
                                   "source": "hyperliquid_l2"},
            }
        })
        monkeypatch.setattr(wdh, "_fetch_fear_greed_cached", lambda timeout=5.0: {"fear_greed_index": 50, "classification": "Neutral", "ts": 0})
        monkeypatch.setattr(wdh, "_fetch_btc_dominance_cached", lambda timeout=5.0: 50.0)
        monkeypatch.setattr(wdh.httpx, "get", boom)

        snap = wdh.build_unified_snapshot(["BTCUSDT"], use_cache=False)
        d = snap["symbols"]["BTCUSDT"]
        assert "binance" in d and "bybit" in d and "hyperliquid" in d
        assert d["microstructure"]["available"] is True
        assert "binance_vs_hyperliquid" in d["basis_bps"]


class TestOFIAndStoikovMicroprice:
    def test_trade_imbalance(self):
        assert ms.compute_trade_imbalance(70, 30) == pytest.approx(0.4)
        assert ms.compute_trade_imbalance(30, 70) == pytest.approx(-0.4)
        assert ms.compute_trade_imbalance(0, 0) == 0.0

    def test_stoikov_microprice_and_queue_imbalance(self):
        r = ms.compute_stoikov_microprice(100.0, 10.0, 101.0, 5.0)
        assert r["mid"] == pytest.approx(100.5)
        assert r["microprice"] == pytest.approx((101.0 * 10.0 + 100.0 * 5.0) / 15.0)
        assert r["queue_imbalance"] == pytest.approx(5.0 / 15.0)
        expected_skew = (r["microprice"] - 100.5) / 100.5 * 10000.0
        assert r["microprice_skew_bps"] == pytest.approx(expected_skew)
        assert r["microprice_skew_bps"] > 0.0

    def test_ofi_event_consecutive_top_of_book(self):
        e = ms.compute_ofi_event(100.0, 10.0, 101.0, 5.0, 100.0, 12.0, 101.0, 5.0)
        assert e == pytest.approx(2.0)
        e2 = ms.compute_ofi_event(100.0, 10.0, 101.0, 5.0, 100.0, 10.0, 102.0, 5.0)
        assert e2 == pytest.approx(5.0)

    def test_ofi_rolling_zscore(self):
        events = [1.0, 2.0, 3.0, 4.0, 5.0]
        expected = (5.0 - 3.0) / math.sqrt(2.0)
        assert ms.compute_ofi_zscore(events, window=5) == pytest.approx(expected)
        assert ms.compute_ofi_zscore([], window=5) == 0.0
        assert ms.compute_ofi_zscore([2.0, 2.0, 2.0], window=5) == 0.0

    def test_combined_score_formula(self):
        s = ms.compute_combined_microstructure_score(2.0, 1.0, 0.5, alpha=0.5, beta=0.3, gamma=0.2)
        assert s == pytest.approx(0.5 * 2.0 + 0.3 * 1.0 + 0.2 * 0.5)

    def test_build_snapshot_from_l2(self):
        out = ms.build_microstructure_snapshot(
            [[100.0, 10.0], [99.5, 20.0]],
            [[101.0, 5.0], [101.5, 7.0]],
            z_ofi=1.5, z_ti=0.4, trade_imbalance=0.4, depth=20, source="test_l2",
        )
        assert out["available"] is True
        assert out["best_bid"] == 100.0
        assert out["best_ask"] == 101.0
        assert out["queue_imbalance"] == pytest.approx(5.0 / 15.0)
        assert out["combined_score"] == pytest.approx(0.5 * 1.5 + 0.3 * 0.4 + 0.2 * (5.0 / 15.0))


class TestOfflineVisionFallback:
    def test_fetch_recent_ohlcv_offline_uses_vision(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("offline ccxt")

        monkeypatch.setattr(wdh.ccxt, "binanceusdm", boom)
        bars = wdh.fetch_recent_ohlcv("BTCUSDT", "1h", 5)
        assert len(bars) == 5
        assert set(bars[0].keys()) >= {"ts", "open", "high", "low", "close", "volume"}
        assert bars[0]["ts"] <= bars[-1]["ts"]

    def test_load_vision_bars_1h_falls_back_to_5m(self, monkeypatch):
        from yq.data import binance_vision

        def fake_load(symbol, kind="klines_1h", root=None):
            if kind == "klines_1h":
                return []
            return [{"open_time": i, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10.0} for i in range(1, 21)]

        monkeypatch.setattr(binance_vision, "load_vision_bars", fake_load)
        bars = wdh._load_vision_bars_1h("BTCUSDT", limit=5)
        assert len(bars) == 5
        assert bars[-1]["ts"] == 20
        assert set(bars[0].keys()) == {"ts", "open", "high", "low", "close", "volume"}


class TestLLMSettingsApi:
    def test_get_settings_llm_200_nvidia_first(self):
        c = TestClient(app)
        r = c.get("/api/settings/llm")
        assert r.status_code == 200
        d = r.json()
        assert d["providers"][0]["id"] == "nvidia"
        assert "has_key" in d and "key_masked" in d
        assert "api_key" not in d

    def test_post_settings_llm_masks_key_with_temp_store(self, tmp_path, monkeypatch):
        secret_path = tmp_path / "local_secrets.json"
        monkeypatch.setattr(llm_providers, "DEFAULT_SECRETS_PATH", secret_path)
        c = TestClient(app)
        r = c.post("/api/settings/llm", json={
            "provider": "nvidia",
            "model": "minimaxai/minimax-m2",
            "base_url": "https://integrate.api.nvidia.com/v1",
            "api_key": "nvapi-test-abcd1234",
        })
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] is True
        assert d["active_provider"] == "nvidia"
        assert d["has_key"] is True
        assert d["key_masked"] == "nvapi-****1234"
        assert "nvapi-test-abcd1234" not in json.dumps(d)
        g = c.get("/api/settings/llm")
        assert g.status_code == 200
        gd = g.json()
        assert gd["key_masked"] == "nvapi-****1234"
        assert "nvapi-test-abcd1234" not in json.dumps(gd)
