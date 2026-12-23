"""Phase 14.4 tests: canonical paths, Phase 14.3 repairs, evidence factory."""
from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from yq import paths
from yq.data.evidence_factory import (
    DEFAULT_READINESS_THRESHOLDS,
    BoundedQueue,
    DuckDBEvidenceCatalog,
    L2BookSync,
    ParquetBatchWriter,
    READINESS_STATUSES,
    classify_strategy_readiness,
    classify_symbol_readiness,
    collect_ops_status,
    normalize_rest_funding,
    normalize_rest_kline,
    normalize_rest_open_interest,
    normalize_ws_payload,
    probe_mcp,
    resource_snapshot,
)
from yq.research.dataset_engine import (
    build_orderflow_pit_dataset,
    normalize_mcp_event,
    ts_to_ms,
)
from yq.research import validation_lab as vl


# --------------------------------------------------------------- canonical paths
def test_repo_paths_resolve_real_repo():
    assert (paths.REPO_ROOT / "python" / "yq").is_dir()
    assert paths.DATA_ROOT.is_dir()
    # explicit repo_root: tests/conftest.py redirects YQ_DATA_DIR to a temp folder
    layout = paths.detect_historical_layout(paths.REPO_ROOT)
    assert layout["primary"] == "nested"
    assert layout["layouts"]["nested"]["has_klines"] is True
    assert layout["layouts"]["nested"]["has_funding"] is True
    assert paths.historical_root(paths.REPO_ROOT) == (paths.REPO_ROOT / "data" / "historical" / "historical")


def test_historical_layout_resolves_flat_and_nested_in_tmp(tmp_path):
    nested = tmp_path / "data" / "historical" / "historical" / "klines" / "BTCUSDT" / "1h"
    nested.mkdir(parents=True)
    (nested / "k.parquet").write_bytes(b"x")
    assert paths.historical_root(tmp_path) == tmp_path / "data" / "historical" / "historical"
    assert len(paths.historical_klines_files("BTCUSDT", "1h", tmp_path)) == 1

    flat_root = tmp_path / "flat" / "data" / "historical"
    (flat_root / "funding" / "BTCUSDT").mkdir(parents=True)
    (flat_root / "funding" / "BTCUSDT" / "f.parquet").write_bytes(b"y")
    assert paths.historical_root(tmp_path / "flat") == flat_root
    assert len(paths.historical_funding_files("BTCUSDT", tmp_path / "flat")) == 1


def test_resolve_symbols_reads_config_not_hardcoded(tmp_path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "default.json").write_text(json.dumps({
        "stream": {"symbols": ["abcusdt", "XYZUSDT"]},
        "market": {"watchlist": ["IGNORED"]},
    }), encoding="utf-8")
    assert paths.resolve_symbols(tmp_path) == ["ABCUSDT", "XYZUSDT"]


def test_resolve_symbols_matches_repo_config():
    syms = paths.resolve_symbols()
    assert syms and all(s.isupper() for s in syms)
    cfg = paths.load_symbol_config()
    assert syms[0] == cfg["stream"]["symbols"][0].upper()


# ------------------------------------------------------- MCP loading / isolation
def _mcp_event(symbol="BTCUSDT", ts=1798020540000, etype="TRADE", eid="E1"):
    return {
        "event_id": eid, "event_type": etype, "symbol": symbol, "venue": "BINANCE",
        "market_type": "PERP_USDT", "exchange_ts_ms": ts, "receive_ts_ms": ts + 50,
        "source": "test_capture", "payload": {"px": 100.0, "qty": 1.0},
        "quality_status": "OK",
    }


def test_load_mcp_events_supports_dict_wrapped_list_and_jsonl(tmp_path):
    evs = [_mcp_event("BTCUSDT", eid="A"), _mcp_event("BTCUSDT", ts=1798020541000, eid="B")]
    dict_path = tmp_path / "dict.json"
    dict_path.write_text(json.dumps({"symbol": "BTCUSDT", "event_count": 2, "events": evs}), encoding="utf-8")
    list_path = tmp_path / "list.json"
    list_path.write_text(json.dumps(evs), encoding="utf-8")
    jsonl_path = tmp_path / "events.jsonl"
    jsonl_path.write_text("\n".join(json.dumps(e) for e in evs) + "\n", encoding="utf-8")
    errors: list = []
    for p in (dict_path, list_path, jsonl_path):
        loaded = vl._load_mcp_events(p, errors)
        assert len(loaded) == 2, p
        assert all(e["symbol"] == "BTCUSDT" for e in loaded)
    assert errors == []


def test_mcp_raw_capture_has_64_btc_events_only():
    raw = vl._read_mcp_file(paths.REPORTS_ROOT / "phase14_2" / "CAPTURED_MCP_EVENTS.json")
    assert len(raw) == 64
    assert {e["symbol"] for e in raw} == {"BTCUSDT"}


def test_strict_symbol_isolation_never_attributes_btc_to_other_symbols():
    events = [normalize_mcp_event(e) for e in
              (_mcp_event("BTCUSDT", ts=1798020540000, eid="1"),
               _mcp_event("BTCUSDT", ts=1798020541000, eid="2"))]
    assert len(vl._filter_events_for_symbol(events, "BTCUSDT")) == 2
    for other in ("ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "PAXGUSDT", "DOGEUSDT"):
        assert vl._filter_events_for_symbol(events, other) == []
        pit = vl._build_pit_dataset(other, [], events, [])
        assert pit["mcp_event_count"] == 0
        assert pit["of_pit"]["snapshots"] == []
        assert pit["integrity"]["status"] == "UNAVAILABLE"
        assert "NO_MCP_EVENTS_FOR_SYMBOL" in pit["integrity"]["issues"]


def test_orderflow_pit_dataset_isolated_per_symbol():
    evs = [normalize_mcp_event(_mcp_event("BTCUSDT", ts=1798020540000, eid="1"))]
    btc = build_orderflow_pit_dataset("BTCUSDT", evs)
    eth = build_orderflow_pit_dataset("ETHUSDT", evs)
    assert len(btc["unique_timestamps"]) == 1
    assert eth["snapshots"] == [] and eth["unique_timestamps"] == []


# ---------------------------------------------------------- timestamp handling
def test_ts_to_ms_never_multiplies_milliseconds():
    ms = 1798020540000
    assert ts_to_ms(ms) == ms
    assert ts_to_ms(str(ms)) == ms
    assert ts_to_ms(ms // 1000) == (ms // 1000) * 1000
    assert ts_to_ms("2026-12-23T12:00:00Z") == 1798027200000
    assert ts_to_ms(None) is None
    assert ts_to_ms(True) is None


def test_validation_lab_repairs_record_errors_instead_of_hiding(tmp_path):
    # nonexistent path: empty list, no crash
    assert vl._load_mcp_events(tmp_path / "missing.json") == []
    # malformed JSON is recorded
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    errors: list = []
    assert vl._load_mcp_events(bad, errors) == []
    assert errors and errors[0]["stage"] == "load_mcp_file"


# ------------------------------------------------------------ WS normalization
def _agg(sym="BTCUSDT", ts=1798020540000):
    return {"e": "aggTrade", "E": ts, "s": sym, "a": 11, "p": "100.5", "q": "2.0",
            "f": 10, "l": 11, "T": ts, "m": False}


def test_normalize_ws_trade_preserves_provenance_fields():
    rec = normalize_ws_payload(_agg(), receive_ts_ms=1798020540100, stream="btcusdt@aggTrade")
    assert rec["event_type"] == "TRADE" and rec["symbol"] == "BTCUSDT"
    assert rec["exchange_ts_ms"] == 1798020540000
    assert rec["receive_ts_ms"] == 1798020540100
    assert rec["venue"] == "BINANCE" and rec["market_type"] == "PERP_USDT"
    assert rec["data_mode"] == "LIVE_PUBLIC" and rec["source"] == "binance_usdm_ws"
    assert rec["sequence_id"] == 11
    payload = json.loads(rec["payload_json"])
    assert payload["px"] == 100.5 and payload["aggressor"] == "BUY"


def test_normalize_ws_all_supported_types_and_unknown():
    bbo = normalize_ws_payload({"e": "bookTicker", "E": 1, "s": "ETHUSDT", "u": 9,
                                "b": "10", "B": "1", "a": "11", "A": "2"}, receive_ts_ms=2)
    assert bbo["event_type"] == "BBO" and bbo["sequence_id"] == 9
    depth = normalize_ws_payload({"e": "depthUpdate", "E": 5, "s": "BTCUSDT",
                                  "U": 100, "u": 105, "pu": 99, "b": [["1", "2"]], "a": []},
                                 receive_ts_ms=6)
    assert depth["event_type"] == "BOOK_DELTA"
    assert depth["sequence_id"] == 105 and depth["prev_sequence_id"] == 99
    assert json.loads(depth["payload_json"])["first_update_id"] == 100
    mark = normalize_ws_payload({"e": "markPriceUpdate", "E": 7, "s": "SOLUSDT",
                                 "p": "20", "i": "19.9", "r": "0.0001", "T": 8}, receive_ts_ms=9)
    assert mark["event_type"] == "MARK_PRICE"
    liq = normalize_ws_payload({"e": "forceOrder", "E": 10, "o": {"s": "BTCUSDT", "S": "SELL",
                                  "q": "1", "p": "100", "T": 9}}, receive_ts_ms=11)
    assert liq["event_type"] == "LIQUIDATION" and liq["exchange_ts_ms"] == 9
    assert normalize_ws_payload({"e": "unknown", "s": "BTCUSDT"}) is None
    assert normalize_ws_payload({"e": "aggTrade", "s": "BTCUSDT"}) is None


def test_candles_are_never_labelled_orderflow():
    rec = normalize_rest_kline("BTCUSDT", "1h",
                               [1798020540000, "1", "2", "0.5", "1.5", "10", 1798024139999,
                                "15", 3, "6", "9"])
    assert rec["event_type"] == "KLINE"
    assert rec["data_mode"] == "HISTORICAL"
    assert rec["source"] == "binance_usdm_rest"
    f = normalize_rest_funding("BTCUSDT", {"fundingTime": 1798020540000, "fundingRate": "0.0001"})
    assert f["event_type"] == "FUNDING"
    oi = normalize_rest_open_interest("BTCUSDT", {"timestamp": 1798020540000,
                                                  "sumOpenInterest": "123", "sumOpenInterestValue": "456"})
    assert oi["event_type"] == "OPEN_INTEREST"


# ------------------------------------------------------------------- L2 sync
def test_l2_snapshot_sync_and_buffer_apply():
    tr = L2BookSync("BTCUSDT")
    # buffered before snapshot
    assert tr.on_delta(100, 105, pu=99)["action"] == "BUFFERED"
    assert tr.on_delta(106, 110, pu=105)["action"] == "BUFFERED"
    res = tr.apply_snapshot_with_buffer(102)
    assert res["action"] == "RESYNC_APPLIED" and res["synced"] is True
    assert res["applied"] == 2 and res["discarded"] == 0
    assert tr.last_update_id == 110
    # chained live update applies
    r = tr.on_delta(111, 120, pu=110)
    assert r["action"] == "APPLIED" and tr.last_update_id == 120


def test_l2_gap_detection_and_resync():
    tr = L2BookSync("BTCUSDT")
    tr.on_snapshot(100)
    tr.apply_snapshot_with_buffer(100)
    assert tr.synced is True
    # stale delta dropped
    assert tr.on_delta(90, 95, pu=89)["action"] == "STALE_DROPPED"
    assert tr.stale_dropped == 1
    # contiguous update applies (pu == last_update_id)
    assert tr.on_delta(101, 105, pu=100)["action"] == "APPLIED"
    # gap: pu does not match last_update_id -> GAP + unsynced
    gap = tr.on_delta(108, 115, pu=107)
    assert gap["action"] == "GAP" and gap["resync_required"] is True
    assert tr.synced is False and tr.gap_count == 1
    # buffered while unsynced, then fresh snapshot resyncs
    tr.request_resync()
    assert tr.on_delta(116, 120, pu=115)["action"] == "BUFFERED"
    res = tr.apply_snapshot_with_buffer(118)
    assert res["synced"] is True and res["applied"] == 1
    assert tr.last_update_id == 120
    st = tr.stats()
    assert st["gap_count"] == 1 and st["resync_count"] >= 1 and st["snapshots_applied"] >= 2


# ------------------------------------------------------------------ queue
def test_bounded_queue_counts_drops():
    q = BoundedQueue(maxsize=3)
    assert [q.put(i) for i in range(3)] == [True, True, True]
    assert q.put(99) is False
    st = q.stats()
    assert st["dropped"] == 1 and st["depth"] == 3 and st["max_depth_seen"] == 3
    assert q.drain() == [0, 1, 2]
    assert q.stats()["depth"] == 0


# ----------------------------------------------------- parquet + manifest + duckdb
def _records(symbol="BTCUSDT", n=12, event_type="TRADE", ts0=1798020540000):
    out = []
    for i in range(n):
        out.append({
            "schema_version": "phase14_4_evidence_v1", "event_id": f"{symbol}-{event_type}-{i}",
            "event_type": event_type, "venue": "BINANCE", "market_type": "PERP_USDT",
            "instrument_id": f"BINANCE:PERP_USDT:{symbol}", "symbol": symbol,
            "exchange_ts_ms": ts0 + i * 1000, "receive_ts_ms": ts0 + i * 1000 + 5,
            "ingest_ts_ms": ts0 + i * 1000 + 5, "sequence_id": i, "prev_sequence_id": i - 1,
            "stream": f"{symbol.lower()}@aggTrade", "source": "test",
            "data_mode": "LIVE_PUBLIC", "quality_status": "OK", "quality_flags": "",
            "payload_json": json.dumps({"i": i}), "ingest_seq": None,
        })
    return out


def test_parquet_flush_partitions_manifest_sha256_and_duckdb(tmp_path):
    w = ParquetBatchWriter(tmp_path, quota={"batch_rows": 5})
    recs = _records("BTCUSDT", 7, "TRADE") + _records("ETHUSDT", 4, "BBO")
    for r in recs:
        assert w.add_record(r) is True
    # automatic flush wrote mature BTCUSDT partition; ETH remains buffered
    assert w.manifest["counts"]["rows"] >= 5
    assert w.flush_pending_rows() == 6
    w.add_record(recs[0])  # duplicate event_id skipped
    assert w.stats["duplicates_skipped"] == 1
    res = w.flush()
    assert res["flushed"] is True
    summary = w.dataset_summary()
    assert summary["rows"] == 11
    assert summary["by_symbol"] == {"BTCUSDT": 7, "ETHUSDT": 4}
    assert summary["by_event_type"] == {"BBO": 4, "TRADE": 7}

    # partition layout venue=BINANCE/event_type=.../symbol=.../date=YYYY-MM-DD/part-*.parquet
    files = sorted(tmp_path.rglob("*.parquet"))
    assert files
    for fp in files:
        rel = fp.relative_to(tmp_path).parts
        assert rel[0] == "venue=BINANCE"
        assert rel[1].startswith("event_type=") and rel[2].startswith("symbol=")
        assert rel[3].startswith("date=") and fp.name.startswith("part-")

    # manifest is atomic JSON and carries sha256 for every file
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"]
    assert all(len(info["sha256"]) == 64 for info in manifest["files"].values())
    assert not list(tmp_path.rglob("*.tmp"))
    ver = w.verify_manifest()
    assert ver["ok"] is True and ver["checked"] == len(manifest["files"])

    # DuckDB queries read the store without loading everything
    cat = DuckDBEvidenceCatalog(tmp_path)
    assert cat.count_by_symbol() == {"BTCUSDT": 7, "ETHUSDT": 4}
    assert cat.count_by_event_type() == {"BBO": 4, "TRADE": 7}
    pit = cat.point_in_time_asof("BTCUSDT", "TRADE", 1798020543000, limit=100)
    assert len(pit) == 4  # ts0, +1s, +2s, +3s <= as_of
    assert all(int(r["exchange_ts_ms"]) <= 1798020543000 for r in pit)
    recent = cat.recent(symbol="ETHUSDT", event_type="BBO", limit=2)
    assert len(recent) == 2 and all(r["symbol"] == "ETHUSDT" for r in recent)

    # tamper detection: corrupt a file -> SHA256 mismatch
    target = files[0]
    original = target.read_bytes()
    target.write_bytes(original[:-1] + bytes([original[-1] ^ 0xFF]))
    bad = w.verify_manifest()
    assert bad["ok"] is False
    assert any(f["reason"] in ("SHA256_MISMATCH", "SIZE_MISMATCH") for f in bad["failures"])


def test_writer_quota_min_free_disk_rejects_flush(tmp_path):
    w = ParquetBatchWriter(tmp_path, quota={"min_free_disk_mb": 10 ** 12})
    w.add_record(_records("BTCUSDT", 1)[0])
    with pytest.raises(Exception):
        w.flush()
    assert w.stats["quota_rejections"] >= 1
    # failed flush keeps the record buffered (no silent loss)
    assert w.flush_pending_rows() == 1


# ------------------------------------------------------------ readiness
def test_readiness_classification_all_tiers():
    base = {"events": 100000, "days_covered": 100.0,
            "event_types": {"TRADE": 1, "BBO": 1, "BOOK_DELTA": 1}}
    assert classify_symbol_readiness({**base, "events": 0})["status"] == "INSUFFICIENT_DATA"
    assert classify_symbol_readiness({**base, "events": 50, "days_covered": 0.5})["status"] == "DATA_COLLECTION_IN_PROGRESS"
    assert classify_symbol_readiness(base)["status"] == "STATISTICAL_REVIEW_READY"
    assert classify_symbol_readiness({**base, "events": 25000, "days_covered": 40.0})["status"] == "WALK_FORWARD_READY"
    assert classify_symbol_readiness({**base, "events": 7000, "days_covered": 10.0})["status"] == "BACKTEST_READY"
    assert classify_symbol_readiness({**base, "events": 500, "days_covered": 2.0})["status"] == "FEATURE_RESEARCH_READY"
    # quality failures take precedence
    q = classify_symbol_readiness({**base, "quality_ok": False})
    assert q["status"] == "DATA_QUALITY_FAILED"
    g = classify_symbol_readiness({**base, "gap_count": 500, "depth_deltas": 100})
    assert g["status"] == "DATA_QUALITY_FAILED"
    assert any("SEQUENCE_GAP" in r for r in g["reasons"])
    st = classify_symbol_readiness({**base, "collection_active": True, "freshness_ms": 120000})
    assert st["status"] == "DATA_QUALITY_FAILED"
    # explicit thresholds are configurable
    custom = {**DEFAULT_READINESS_THRESHOLDS, "statistical_review_min_events": 10 ** 9}
    assert classify_symbol_readiness(base, custom)["status"] == "WALK_FORWARD_READY"
    assert set(READINESS_STATUSES) >= {"INSUFFICIENT_DATA", "DATA_QUALITY_FAILED",
                                       "BACKTEST_READY", "STATISTICAL_REVIEW_READY"}


def test_strategy_readiness_requires_event_types():
    stats = {"events": 10000, "days_covered": 10.0,
             "event_types": {"TRADE": 100, "BBO": 100, "BOOK_DELTA": 100}}
    ok = classify_strategy_readiness(["TRADE", "BOOK_DELTA"], stats)
    assert ok["status"] == "BACKTEST_READY" and ok["missing_event_types"] == []
    missing = classify_strategy_readiness(["TRADE", "LIQUIDATION"], stats)
    assert missing["status"] == "INSUFFICIENT_DATA"
    assert missing["missing_event_types"] == ["LIQUIDATION"]


# ------------------------------------------------------------ ops / safety
def test_collect_ops_status_missing_store_is_not_available(tmp_path):
    st = collect_ops_status(tmp_path / "nope")
    assert st["ok"] is False and st["status"] == "NOT_AVAILABLE"
    assert st["reason"] == "NO_EVIDENCE_STORE"
    assert st["live_authorized"] == "UNREACHABLE"


def test_collect_ops_status_reads_manifest_without_fabrication(tmp_path):
    w = ParquetBatchWriter(tmp_path)
    for r in _records("BTCUSDT", 5):
        w.add_record(r)
    w.flush()
    (tmp_path / "state.json").write_text(json.dumps({
        "status": "COMPLETE", "symbols": ["BTCUSDT"],
        "ws": {"depth_gaps": 2, "depth_resyncs": 1, "queue_drops": 0,
               "per_symbol_events": {"BTCUSDT": 5},
               "last_exchange_ts_ms": {"BTCUSDT": int(time.time() * 1000)},
               "l2_stats": {"BTCUSDT": {"gap_count": 2, "resync_count": 1, "synced": True, "applied": 1000}}},
        "mcp": {"status": "MCP_UNAVAILABLE"},
    }), encoding="utf-8")
    st = collect_ops_status(tmp_path)
    assert st["ok"] is True and st["status"] == "COMPLETE"
    assert st["dataset"]["rows"] == 5
    assert st["dataset"]["by_symbol"] == {"BTCUSDT": 5}
    assert st["sequence_gaps"] == 2 and st["queue_drops"] == 0
    assert st["readiness"]["BTCUSDT"] == "DATA_COLLECTION_IN_PROGRESS"
    assert st["live_authorized"] == "UNREACHABLE" and st["research_only"] is True


def test_probe_mcp_offline_degrades_gracefully():
    # Unused local port -> MCP_UNAVAILABLE, never raises.
    res = probe_mcp("http://127.0.0.1:9/mcp", timeout=0.5)
    assert res["available"] is False and res["status"] == "MCP_UNAVAILABLE"


def test_resource_snapshot_measured_values_present():
    r = resource_snapshot()
    assert r.get("system_ram_total_mb", 0) > 0
    assert r.get("disk_total_gb", 0) > 0
    assert "measured_at_utc" in r


def test_live_authorized_stays_unreachable():
    from yq.live_execution import LIVE_AUTHORIZED
    from yq.capital_engine import LIVE_AUTHORIZED as CE
    from yq.alpha_factory import LIVE_AUTHORIZED as AF
    assert LIVE_AUTHORIZED == "UNREACHABLE"
    assert CE == "UNREACHABLE" and AF == "UNREACHABLE"
    # evidence factory never exposes execution capability
    from yq.data import evidence_factory as ef
    assert "submit_order" not in dir(ef)
    assert "create_order" not in dir(ef)
    assert "place_order" not in dir(ef)
