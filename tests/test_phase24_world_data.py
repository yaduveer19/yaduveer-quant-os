"""Phase 24 — Top 15 universe & no-key L1/L2 reference venue tests (100% mocked, NO network)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import pytest

import yq.data.world_data_hub as wdh


SAMPLE_COINBASE = {
    "sequence": 12345678,
    "bids": [["95000.10", "1.50", 3], ["94999.00", "2.00", 5]],
    "asks": [["95001.20", "0.80", 2], ["95002.50", "3.10", 4]],
}

SAMPLE_DERIBIT = {
    "jsonrpc": "2.0",
    "result": {
        "timestamp": 1700000000000,
        "instrument_name": "BTC-PERPETUAL",
        "bids": [[95000.0, 10000.0], [94995.0, 5000.0]],
        "asks": [[95001.0, 8000.0], [95005.0, 4000.0]],
        "best_bid_price": 95000.0,
        "best_bid_amount": 10000.0,
        "best_ask_price": 95001.0,
        "best_ask_amount": 8000.0,
        "last_price": 95000.5,
        "mark_price": 95000.4,
        "index_price": 94998.0,
        "current_funding": 0.00012,
        "funding_8h": 0.00015,
        "open_interest": 123456789.0,
        "stats": {"volume_usd": 456000000.0, "volume": 4800.0},
    },
}

SAMPLE_KRAKEN = {
    "result": "success",
    "serverTime": "2026-12-26T00:00:00.000Z",
    "orderBook": {
        "bids": [[94999.5, 2.5], [94998.0, 4.0]],
        "asks": [[95002.0, 1.8], [95004.0, 3.2]],
    },
}


class TestTop15UniverseConfig:
    def test_config_file_valid_with_15_pairs_and_honest_levels(self):
        cfg_path = ROOT / "config" / "top15_universe.json"
        assert cfg_path.exists()
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert raw["l3_available"] is False
        assert len(raw["pairs"]) == 15
        enabled = [p for p in raw["pairs"] if p["default_enabled"]]
        assert len(enabled) == 6
        expected_venues = {
            "binance", "bybit", "hyperliquid", "delta_india",
            "deribit", "coinbase", "kraken_futures",
        }
        assert set(raw["venues"].keys()) == expected_venues
        for vname, vinfo in raw["venues"].items():
            assert vinfo["data_level"] in {"L1", "L2_AGGREGATED"}, f"bad level for {vname}"
            assert vinfo["requires_key"] is False
        for pair in raw["pairs"]:
            assert set(pair["venues"].keys()) == expected_venues

    def test_load_top15_universe_all_and_enabled_only(self):
        all_u = wdh.load_top15_universe()
        assert all_u["fallback"] is False
        assert all_u["l3_available"] is False
        assert all_u["count"] == 15
        assert len(all_u["symbols"]) == 15
        assert len(all_u["default_symbols"]) == 6
        for lvl in all_u["venue_data_levels"].values():
            assert lvl in {"L1", "L2_AGGREGATED"}

        en_u = wdh.load_top15_universe(enabled_only=True)
        assert en_u["count"] == 6
        assert en_u["symbols"] == list(wdh.DEFAULT_SYMBOLS)

    def test_load_top15_universe_falls_back_when_missing_or_corrupt(self, tmp_path):
        missing = wdh.load_top15_universe(path=tmp_path / "does_not_exist.json")
        assert missing["fallback"] is True
        assert missing["source"] == "default_6_fallback"
        assert missing["symbols"] == list(wdh.DEFAULT_SYMBOLS)
        assert missing["l3_available"] is False

        bad = tmp_path / "bad.json"
        bad.write_text("{not valid json", encoding="utf-8")
        corrupt = wdh.load_top15_universe(path=bad)
        assert corrupt["fallback"] is True
        assert corrupt["symbols"] == list(wdh.DEFAULT_SYMBOLS)

    def test_load_top15_universe_sanitizes_any_l3_claim(self, tmp_path):
        tampered = tmp_path / "tampered.json"
        raw = json.loads((ROOT / "config" / "top15_universe.json").read_text(encoding="utf-8"))
        raw["venues"]["coinbase"]["data_level"] = "L3"
        tampered.write_text(json.dumps(raw), encoding="utf-8")
        u = wdh.load_top15_universe(path=tampered)
        assert u["venue_data_levels"]["coinbase"] in {"L1", "L2_AGGREGATED"}
        assert u["venue_data_levels"]["coinbase"] != "L3"


class TestCoinbaseL2Reference:
    def test_parse_coinbase_l2_book_success(self):
        parsed = wdh.parse_coinbase_l2_book(SAMPLE_COINBASE, depth=20)
        assert parsed is not None
        assert parsed["data_level"] == "L2_AGGREGATED"
        assert parsed["best_bid"] == pytest.approx(95000.10)
        assert parsed["bid_qty"] == pytest.approx(1.50)
        assert parsed["best_ask"] == pytest.approx(95001.20)
        assert parsed["ask_qty"] == pytest.approx(0.80)
        assert parsed["spread_bps"] > 0
        assert len(parsed["bids"]) == 2
        assert parsed["sequence"] == 12345678

    def test_parse_coinbase_invalid_returns_none(self):
        assert wdh.parse_coinbase_l2_book({}) is None
        assert wdh.parse_coinbase_l2_book({"bids": [], "asks": []}) is None
        assert wdh.parse_coinbase_l2_book(None) is None

    def test_fetch_coinbase_l2_success_and_bnb_unlisted(self, monkeypatch):
        def fake_get(url, params=None, timeout=2.5):
            assert params == {"level": 2}
            assert "BTC-USD" in url
            return SAMPLE_COINBASE, None

        monkeypatch.setattr(wdh, "_http_get_json", fake_get)
        out = wdh.fetch_coinbase_l2_data(["BTCUSDT", "BNBUSDT"], timeout=0.5)
        assert out["BTCUSDT"]["available"] is True
        assert out["BTCUSDT"]["data_level"] == "L2_AGGREGATED"
        assert out["BTCUSDT"]["market_type"] == "SPOT_REFERENCE"
        assert out["BTCUSDT"]["instrument"] == "BTC-USD"
        assert out["BTCUSDT"]["error"] is None
        assert out["BNBUSDT"]["available"] is False
        assert out["BNBUSDT"]["error"] == "symbol_not_listed"

    def test_fetch_coinbase_l2_offline_fallback(self, monkeypatch):
        monkeypatch.setattr(wdh, "_http_get_json", lambda url, params=None, timeout=2.5: (None, "ConnectError"))
        out = wdh.fetch_coinbase_l2_data(["BTCUSDT"], timeout=0.2)
        assert out["BTCUSDT"]["available"] is False
        assert out["BTCUSDT"]["data_level"] == "L2_AGGREGATED"
        assert out["BTCUSDT"]["error"] == "ConnectError"


class TestDeribitReference:
    def test_parse_deribit_order_book_success(self):
        parsed = wdh.parse_deribit_order_book(SAMPLE_DERIBIT, depth=20)
        assert parsed is not None
        assert parsed["data_level"] == "L2_AGGREGATED"
        assert parsed["instrument"] == "BTC-PERPETUAL"
        assert parsed["best_bid"] == pytest.approx(95000.0)
        assert parsed["best_ask"] == pytest.approx(95001.0)
        assert parsed["last"] == pytest.approx(95000.5)
        assert parsed["funding_rate"] == pytest.approx(0.00012)
        assert parsed["funding_8h"] == pytest.approx(0.00015)
        assert parsed["open_interest"] == pytest.approx(123456789.0)
        assert parsed["volume_24h"] == pytest.approx(456000000.0)

    def test_parse_deribit_invalid_returns_none(self):
        assert wdh.parse_deribit_order_book({}) is None
        assert wdh.parse_deribit_order_book({"result": {}}) is None

    def test_fetch_deribit_success_and_offline(self, monkeypatch):
        monkeypatch.setattr(wdh, "_http_get_json", lambda url, params=None, timeout=2.5: (SAMPLE_DERIBIT, None))
        out = wdh.fetch_deribit_data(["BTCUSDT"], timeout=0.5)
        btc = out["BTCUSDT"]
        assert btc["available"] is True
        assert btc["data_level"] == "L2_AGGREGATED"
        assert btc["market_type"] == "PERP"
        assert btc["funding_rate"] == pytest.approx(0.00012)
        assert btc["mark_price"] == pytest.approx(95000.4)

        monkeypatch.setattr(wdh, "_http_get_json", lambda url, params=None, timeout=2.5: (None, "TimeoutException"))
        off = wdh.fetch_deribit_data(["BTCUSDT"], timeout=0.2)
        assert off["BTCUSDT"]["available"] is False
        assert off["BTCUSDT"]["error"] == "TimeoutException"


class TestKrakenFuturesReference:
    def test_parse_kraken_orderbook_success(self):
        parsed = wdh.parse_kraken_futures_orderbook(SAMPLE_KRAKEN, depth=20)
        assert parsed is not None
        assert parsed["data_level"] == "L2_AGGREGATED"
        assert parsed["best_bid"] == pytest.approx(94999.5)
        assert parsed["best_ask"] == pytest.approx(95002.0)
        assert parsed["mid"] == pytest.approx(95000.75)
        assert parsed["spread_bps"] > 0

    def test_parse_kraken_rejects_error_result(self):
        assert wdh.parse_kraken_futures_orderbook({"result": "error", "error": "invalidSymbol"}) is None
        assert wdh.parse_kraken_futures_orderbook({}) is None

    def test_fetch_kraken_success_and_offline(self, monkeypatch):
        def fake_get(url, params=None, timeout=2.5):
            assert params == {"symbol": "PF_XBTUSD"}
            return SAMPLE_KRAKEN, None

        monkeypatch.setattr(wdh, "_http_get_json", fake_get)
        out = wdh.fetch_kraken_futures_data(["BTCUSDT"], timeout=0.5)
        assert out["BTCUSDT"]["available"] is True
        assert out["BTCUSDT"]["data_level"] == "L2_AGGREGATED"
        assert out["BTCUSDT"]["instrument"] == "PF_XBTUSD"

        monkeypatch.setattr(wdh, "_http_get_json", lambda url, params=None, timeout=2.5: (None, "http_503"))
        off = wdh.fetch_kraken_futures_data(["BTCUSDT"], timeout=0.2)
        assert off["BTCUSDT"]["available"] is False
        assert off["BTCUSDT"]["error"] == "http_503"


class TestSnapshotsAndBackwardCompat:
    def test_build_unified_snapshot_labels_honest_data_levels(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("offline")

        monkeypatch.setattr(wdh.ccxt, "binance", boom)
        monkeypatch.setattr(wdh.ccxt, "bybit", boom)
        monkeypatch.setattr(wdh, "fetch_hyperliquid_data", lambda symbols, timeout=2.5: {
            "BTCUSDT": {
                "available": True, "last": 95000.0, "bid": 94999.0, "ask": 95001.0,
                "microstructure": {"available": False},
            }
        })
        monkeypatch.setattr(wdh, "fetch_delta_india_data", lambda symbols, timeout=2.5: {
            "BTCUSDT": {"available": True, "last": 95010.0, "source": "delta_india_public"}
        })
        monkeypatch.setattr(wdh, "_fetch_fear_greed_cached", lambda timeout=5.0: {"fear_greed_index": 50, "classification": "Neutral", "ts": 0})
        monkeypatch.setattr(wdh, "_fetch_btc_dominance_cached", lambda timeout=5.0: 55.0)
        monkeypatch.setattr(wdh.httpx, "get", boom)

        snap = wdh.build_unified_snapshot(["BTCUSDT"], use_cache=False)
        btc = snap["symbols"]["BTCUSDT"]
        assert btc["binance"]["data_level"] == "L1"
        assert btc["bybit"]["data_level"] == "L1"
        assert btc["delta_india"]["data_level"] == "L1"
        assert btc["hyperliquid"]["data_level"] == "L2_AGGREGATED"
        assert btc["hyperliquid"]["last"] == 95000.0
        assert btc["delta_india"]["last"] == 95010.0

    def test_build_top15_reference_snapshot_mocked_offline(self, monkeypatch):
        def fake_get(url, params=None, timeout=2.5):
            if "coinbase.com" in url:
                return SAMPLE_COINBASE, None
            if "deribit.com" in url:
                return SAMPLE_DERIBIT, None
            if "kraken.com" in url:
                return SAMPLE_KRAKEN, None
            return None, "unexpected_url"

        monkeypatch.setattr(wdh, "_http_get_json", fake_get)
        monkeypatch.setattr(wdh, "build_unified_snapshot", lambda symbols=None, use_cache=True: {
            "symbols": {
                s: {
                    "binance": {"last": 95000.0, "data_level": "L1"},
                    "bybit": {"last": 95001.0, "data_level": "L1"},
                    "delta_india": {"available": True, "last": 95005.0, "data_level": "L1"},
                    "hyperliquid": {"available": True, "last": 95000.5, "data_level": "L2_AGGREGATED"},
                    "basis_bps": {"binance_vs_bybit": -0.1},
                }
                for s in (symbols or [])
            },
            "global": {"ts": 1700000000, "fear_greed_index": 50, "btc_dominance": 55.0},
        })

        snap = wdh.build_top15_reference_snapshot(symbols=["BTCUSDT", "ETHUSDT"], use_cache=False)
        assert snap["l3_available"] is False
        assert snap["count"] == 2
        assert set(snap["venues"].keys()) == {
            "binance", "bybit", "delta_india", "hyperliquid",
            "coinbase", "deribit", "kraken_futures",
        }
        for vname, vmeta in snap["venues"].items():
            assert vmeta["data_level"] in {"L1", "L2_AGGREGATED"}
            assert vmeta["available_count"] == 2
        btc = snap["symbols"]["BTCUSDT"]
        assert btc["coinbase"]["data_level"] == "L2_AGGREGATED"
        assert btc["deribit"]["data_level"] == "L2_AGGREGATED"
        assert btc["kraken_futures"]["data_level"] == "L2_AGGREGATED"
        assert btc["basis_bps"]["binance_vs_coinbase"] is not None
        assert btc["basis_bps"]["deribit_vs_kraken_futures"] is not None

    def test_probe_script_dry_run_no_network(self, capsys):
        sys.path.insert(0, str(ROOT))
        from scripts import phase24_data_probe as probe

        rc = probe.main(["--json"])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["mode"] == "dry_run"
        assert out["l3_available"] is False
        assert len(out["selected_symbols"]) == 6
