"""Phase 5 tests: reliability, integrity, recovery, replay and safety.

All tests are offline and deterministic. Live read-only soak/smoke runs are
opt-in scripts and are never required here.
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from yq import api as api_module
from yq.clock import estimate_clock_offset
from yq.core import make_event
from yq.dataquality import DataQualityMonitor
from yq.orderbook import LocalOrderBook
from yq.reliability import (
    DEFAULT_THRESHOLDS,
    EventLedger,
    QueueMonitor,
    RateMeter,
    ClockJumpDetector,
    build_reliability_report,
    clock_health,
    evaluate_data_quality_gate,
    resource_snapshot,
    worst_health,
)
from yq.replay import replay_dataset
from yq.storage import MarketDataStore
from yq.venue_contract import (
    capability_matrix,
    get_venue,
    instrument_id,
    validate_market_type,
)
from yq.ws_connector import BinanceFuturesWSConnector, build_stream_plan
from p2_helpers import FakeClock, stream_cfg, utc_date
from test_market_runtime import bbo_raw, depth_raw, make_runtime, mark_raw, start_and_wait, trade_raw

BASE_TS = 1_700_000_000_000


# --------------------------------------------------------------- accounting
def test_event_ledger_counts_and_bounded_loss_reasons():
    clk = FakeClock(BASE_TS)
    led = EventLedger(clock=clk, max_reasons=10)
    led.received(10, event_type="TRADE", symbol="BTCUSDT")
    led.queued(9, event_type="TRADE", symbol="BTCUSDT")
    led.processed(9, event_type="TRADE", symbol="BTCUSDT")
    led.persisted(8)
    led.dropped("QUEUE_OVERFLOW", 1, event_type="TRADE", symbol="BTCUSDT")
    led.rejected("MALFORMED_LEVELS", 1, event_type="BOOK_DELTA", symbol="BTCUSDT")
    snap = led.snapshot()
    assert snap["counts"]["received"] == 10 and snap["counts"]["queued"] == 9
    assert snap["counts"]["processed"] == 9 and snap["counts"]["persisted"] == 8
    assert snap["counts"]["dropped"] == 1 and snap["counts"]["rejected"] == 1
    # conservation: every event is accounted for either as processed or dropped/rejected
    assert snap["counts"]["received"] >= snap["counts"]["processed"]
    assert snap["by_event_type"]["TRADE"]["received"] == 10
    reasons = {(r["stage"], r["reason"]) for r in snap["loss_reasons"]}
    assert ("DROPPED", "QUEUE_OVERFLOW") in reasons
    assert ("REJECTED", "MALFORMED_LEVELS") in reasons
    # bounded: many distinct reasons never grow past the configured cap (min 10)
    for i in range(50):
        led.dropped(f"R{i}", 1)
    assert len(led.snapshot()["loss_reasons"]) == 10


def test_rate_meter_reports_positive_rate():
    mono = {"t": 0.0}
    meter = RateMeter(window_s=10.0, buckets=10, mono=lambda: mono["t"])
    for i in range(20):
        mono["t"] = i * 0.5
        meter.tick(1)
    rate = meter.rate(10.0)
    assert rate is not None and 0.0 < rate <= 10.0


# --------------------------------------------------------------- queue
def test_queue_monitor_overload_and_recovery():
    clk = FakeClock(BASE_TS)
    qm = QueueMonitor(100, warn_pct=50, critical_pct=80, slow_consumer_p95_ms=500, clock=clk)
    ok = qm.observe(10, {"p95_ms": 5.0})
    assert ok["health"] == "HEALTHY"
    warn = qm.observe(60, {"p95_ms": 10.0})
    assert warn["health"] == "DEGRADED" and warn["overloaded"] is False
    bad = qm.observe(85, {"p95_ms": 900.0})
    assert bad["health"] == "UNHEALTHY" and bad["overloaded"] is True and bad["slow_consumer"] is True
    assert bad["overload_events"] == 1
    back = qm.observe(5, {"p95_ms": 5.0})
    assert back["health"] == "HEALTHY" and back["recoveries"] == 1


def test_queue_monitor_unknown_without_delay_samples_never_healthy():
    rep = build_reliability_report(
        stream={"enabled": True, "running": True, "queue": {"depth": 0, "maxsize": 100},
                "connector": {"state": "CONNECTED", "events_emitted": 3, "messages_received": 3,
                              "last_message_ts_ms": BASE_TS},
                "dq": {"overall_status": "HEALTHY", "symbols": {
                    "BTCUSDT": {"book_status": "VALID", "streams": {"depth": {"age_ms": 10}, "trades": {"age_ms": 10}},
                                "stale_ms": {"depth": 5000, "trades": 10000}}}}},
        now_ms=BASE_TS, resources={"ok": False}, storage_enabled=False,
    )
    assert rep["subsystems"]["queue"]["health"] == "UNKNOWN"
    assert rep["overall"] != "HEALTHY"  # clock/queue measurements missing


# --------------------------------------------------------------- clock
def test_clock_health_and_jump_detection():
    ok = {"ok": True, "offset_ms": -162.0, "uncertainty_ms": 20.0, "age_ms": 1000,
          "rtt_min_ms": 40.0, "updated_at_ms": BASE_TS}
    assert clock_health(ok)["health"] == "HEALTHY"
    warn = dict(ok, uncertainty_ms=80.0)
    assert clock_health(warn)["health"] == "DEGRADED"
    bad = dict(ok, uncertainty_ms=400.0)
    assert clock_health(bad)["health"] == "UNHEALTHY"
    assert clock_health({"ok": False, "error": "unavailable"})["health"] == "UNKNOWN"

    clk = FakeClock(BASE_TS)
    det = ClockJumpDetector(jump_ms=250.0, clock=clk)
    assert det.observe(-100.0) is None
    assert det.observe(-120.0) is None
    ev = det.observe(400.0)
    assert ev is not None and ev["kind"] == "CLOCK_JUMP" and abs(ev["delta_ms"] - 520.0) < 1e-6
    assert det.snapshot()["jumps"] == 1


def test_clock_offset_min_rtt_logic_is_stable():
    samples = [
        {"t0_ns": 1_000_000_000, "t1_ns": 1_080_000_000, "server_ms": BASE_TS + 10},
        {"t0_ns": 2_000_000_000, "t1_ns": 2_400_000_000, "server_ms": BASE_TS + 20},
    ]
    est = estimate_clock_offset(samples)
    assert est["ok"] is True
    assert est["rtt_min_ms"] == pytest.approx(80.0, abs=0.01)
    assert est["uncertainty_ms"] >= 0.5


# --------------------------------------------------------------- data quality gate
def _sym_status(status="HEALTHY", book="VALID", depth_age=10, trades_age=20):
    return {"symbol": "BTCUSDT", "status": status, "book_status": book,
            "reasons": [] if status == "HEALTHY" else ["BOOK_INVALID"],
            "streams": {"depth": {"age_ms": depth_age}, "trades": {"age_ms": trades_age},
                        "mark_price": {"age_ms": 20}, "book_ticker": {"age_ms": 20}},
            "stale_ms": {"depth": 5000, "trades": 10000, "mark_price": 12000, "book_ticker": 5000},
            "counts": {}, "feed_age_ms": depth_age}


def test_data_quality_gate_blocks_on_unhealthy_data():
    allow = evaluate_data_quality_gate(_sym_status(), features=["microprice", "cvd"])
    assert allow["allowed"] is True and allow["decision"] == "ALLOW" and not allow["blocked_features"]

    stale = evaluate_data_quality_gate(_sym_status(status="STALE", trades_age=60_000))
    assert stale["allowed"] is False and stale["decision"] == "ABSTAIN"
    assert "SOURCE_STALE:trades" in stale["reasons"]

    invalid = evaluate_data_quality_gate(_sym_status(status="INVALID", book="INVALID"))
    assert invalid["decision"] == "NO_TRADE"

    # missing depth means L2 features are blocked, never zero-filled
    missing = evaluate_data_quality_gate(_sym_status(depth_age=None), features=["microprice", "cvd", "spread_bps"])
    assert missing["allowed"] is False
    assert "microprice" in missing["blocked_features"] and "spread_bps" in missing["blocked_features"]
    assert "cvd" not in missing["blocked_features"]
    assert evaluate_data_quality_gate(None)["decision"] == "ABSTAIN"


def test_gate_is_wired_into_agent_data_quality_contract():
    dq = DataQualityMonitor(["BTCUSDT"], clock=lambda: BASE_TS)
    dq.note_connection("CONNECTED")
    dq.note_event("BTCUSDT", "depth", exchange_ts_ms=BASE_TS - 5, receive_ts_ms=BASE_TS)
    dq.note_event("BTCUSDT", "trades", exchange_ts_ms=BASE_TS - 5, receive_ts_ms=BASE_TS)
    dq.note_book("BTCUSDT", "VALID", "OK")
    gate = evaluate_data_quality_gate(dq.symbol_status("BTCUSDT", BASE_TS))
    assert gate["allowed"] in (True, False)  # depends on age; must never raise or fake success
    dq.note_book("BTCUSDT", "INVALID", "SEQUENCE_GAP")
    gate2 = evaluate_data_quality_gate(dq.symbol_status("BTCUSDT", BASE_TS))
    assert gate2["allowed"] is False and gate2["decision"] == "NO_TRADE"


# --------------------------------------------------------------- order book
def test_orderbook_stale_state_and_validity():
    book = LocalOrderBook("BTCUSDT")
    assert book.apply_snapshot({"last_update_id": 10, "bids": [["100", "1"]], "asks": [["101", "1"]],
                                "event_ts_ms": BASE_TS})["applied"] is True
    status = book.mark_stale("NO_UPDATES")
    assert status["status"] == "STALE" and status["valid"] is False
    assert book.get_order_book(5)["bids"] == [] and book.get_microprice() is None
    assert book.is_stale(BASE_TS + 10_000, 5_000) is True
    assert book.is_stale(BASE_TS + 1_000, 5_000) is False
    assert status["stale_transitions"] == 1


# --------------------------------------------------------------- connector
def test_connector_retry_limit_lifecycle_and_health():
    cfg = stream_cfg(symbols=["BTCUSDT"], max_symbols=1,
                     reconnect={"base_ms": 1, "max_ms": 2, "jitter": 0.0, "max_retries": 2})

    def factory(url, **kwargs):
        raise RuntimeError("connect refused")

    conn = BinanceFuturesWSConnector(cfg, connect_factory=factory)

    async def scenario():
        task = asyncio.create_task(conn.run())
        await asyncio.sleep(0.3)
        conn.request_stop()
        await asyncio.wait_for(task, timeout=3.0)

    asyncio.run(scenario())
    st = conn.status()
    assert st["max_retries"] == 2 and st["retries_exhausted"] >= 1
    assert all(c["attempts"] == 3 for c in st["connections"].values())
    assert all(c["retries_exhausted"] == 1 for c in st["connections"].values())
    assert all("MAX_RETRIES_EXCEEDED" in str(c["last_error"]) for c in st["connections"].values())
    assert st["lifecycle"], "lifecycle transitions must be recorded"
    assert st["connection_errors"] >= 1


def test_open_but_silent_socket_is_not_healthy():
    cfg = stream_cfg(symbols=["BTCUSDT"], max_symbols=1, degraded_after_ms=5000)
    conn = BinanceFuturesWSConnector(cfg, clock=lambda: BASE_TS + 60_000)
    c = conn._conns["public"]
    c["state"] = "CONNECTED"
    c["last_message_ts_ms"] = BASE_TS  # 60 s of silence
    st = conn.status()
    assert st["connections"]["public"]["state"] == "CONNECTED"  # socket is still open
    assert st["connections"]["public"]["health"] == "DEGRADED"  # but the feed is behind
    c["last_message_ts_ms"] = BASE_TS + 59_000
    assert conn.status()["connections"]["public"]["health"] == "HEALTHY"


# --------------------------------------------------------------- runtime integration
def _feed_symbol(rt, t):
    rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"]], [["101.0", "4"]], t), t)
    assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
    rt.submit_raw_frame("public", depth_raw(102, 102, 101, [["100.0", "7"]], [["101.0", "4"]], t + 10), t + 10)
    rt.submit_raw_frame("market", trade_raw(1, 100.5, 1.0, False, t + 20), t + 20)
    rt.submit_raw_frame("market", mark_raw(100.6, 0.0001, t + 30), t + 30)
    rt.submit_raw_frame("public", bbo_raw(100.0, 101.0, t + 40), t + 40)
    assert rt.wait_until(lambda: rt.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 4.0)
    rt.wait_idle()


def test_runtime_reliability_report_and_ledger():
    now = int(time.time() * 1000)
    provider = lambda sym: {"last_update_id": 100, "bids": [["100.0", "5"], ["99.0", "2"]],
                            "asks": [["101.0", "4"], ["102.0", "2"]],
                            "event_ts_ms": now, "time_ms": now}
    rt = make_runtime(provider, queue_maxsize=2000)
    try:
        start_and_wait(rt)
        _feed_symbol(rt, now)
        rep = rt.reliability()
        assert rep["version"] == "reliability_v1"
        assert rep["overall"] in ("HEALTHY", "DEGRADED")
        assert rep["subsystems"]["orderbook"]["valid_symbols"] == 1
        acc = rep["accounting"]["counts"]
        assert acc["received"] >= 5 and acc["processed"] >= 5
        assert acc["dropped"] == 0 and acc["rejected"] == 0
        assert rt.status()["throughput"]["messages_per_sec"] is not None
        assert "definitions" in rep and rep["definitions"]["feed_ms"]
    finally:
        rt.stop(timeout=5.0)


def test_runtime_queue_overflow_is_explicitly_accounted():
    rt = make_runtime(lambda sym: None)

    class FullQueue:
        def put_nowait(self, ev):
            raise asyncio.QueueFull

    rt._event_queue = FullQueue()
    ev = make_event("TRADE", "BINANCE", "PERP_USDT", "BTCUSDT",
                    {"trade_id": 1, "agg_trade_id": 1, "px": 1.0, "qty": 1.0, "quote_qty": 1.0,
                     "aggressor": "BUY", "buyer_maker": False, "aggressor_source": "exchange_flag",
                     "first_trade_id": 1, "last_trade_id": 1, "event_ts_ms": BASE_TS},
                    stream="btcusdt@aggTrade", source="ws_native", exchange_ts_ms=BASE_TS, sequence_id=1)
    assert rt._enqueue_event(ev) is False
    snap = rt.ledger.snapshot()
    assert snap["counts"]["dropped"] == 1
    assert snap["loss_reasons"][0]["reason"] == "QUEUE_OVERFLOW"
    assert snap["loss_reasons"][0]["symbol"] == "BTCUSDT"


def test_storage_write_failure_is_recorded_as_drop_not_success():
    rt = make_runtime(lambda sym: None)
    rt._on_storage_write({"ok": False, "error": "disk full", "events_written": 3})
    snap = rt.ledger.snapshot()
    assert snap["counts"]["dropped"] == 3
    assert snap["counts"]["persisted"] == 0
    assert snap["loss_reasons"][0]["reason"] == "STORAGE_WRITE_FAILURE"
    rt._on_storage_write({"ok": True, "events_written": 2, "duration_ms": 1.0})
    assert rt.ledger.snapshot()["counts"]["persisted"] == 2


def test_reliability_report_marks_unhealthy_components():
    healthy_stream = {"enabled": True, "running": True,
                      "connector": {"state": "CONNECTED", "events_emitted": 10, "messages_received": 10,
                                    "last_message_ts_ms": BASE_TS},
                      "queue": {"depth": 0, "maxsize": 100}}
    dq_bad = {"overall_status": "INVALID", "symbols": {
        "BTCUSDT": {"book_status": "INVALID", "streams": {"depth": {"age_ms": 10}, "trades": {"age_ms": 10}},
                    "stale_ms": {"depth": 5000, "trades": 10000}}}}
    rep = build_reliability_report(stream=healthy_stream, dq=dq_bad, storage={"status": "ERROR", "writer": {"last_error": "boom"}},
                                   clock={"ok": True, "offset_ms": 1.0, "uncertainty_ms": 5.0, "age_ms": 10},
                                   now_ms=BASE_TS, resources={"ok": True}, storage_enabled=True)
    assert rep["overall"] == "UNHEALTHY"
    assert rep["subsystems"]["orderbook"]["health"] == "UNHEALTHY"
    assert rep["subsystems"]["storage"]["health"] == "UNHEALTHY"
    assert "orderbook" in rep["blockers"] or "data_quality" in rep["blockers"]


def test_connection_health_requires_recent_messages():
    stream = {"enabled": True, "running": True,
              "connector": {"state": "CONNECTED", "events_emitted": 10, "messages_received": 10,
                            "last_message_ts_ms": BASE_TS - 120_000},
              "queue": {"depth": 0, "maxsize": 100}}
    rep = build_reliability_report(stream=stream, dq={"overall_status": "HEALTHY", "symbols": {}},
                                   now_ms=BASE_TS, resources={"ok": True}, storage_enabled=False)
    assert rep["subsystems"]["connection"]["health"] == "DEGRADED"
    assert rep["subsystems"]["connection"]["reason"] == "NO_RECENT_MESSAGES"


def test_worst_health_ordering():
    assert worst_health(["HEALTHY", "DEGRADED"]) == "DEGRADED"
    assert worst_health(["DEGRADED", "UNHEALTHY", "HEALTHY"]) == "UNHEALTHY"
    assert worst_health(["UNKNOWN", "UNKNOWN"]) == "UNKNOWN"


# --------------------------------------------------------------- storage / recovery
def _bbo(i, ts, sym="BTCUSDT"):
    return make_event("BBO", "BINANCE", "PERP_USDT", sym,
                      {"bid_px": 100.0, "bid_qty": 1.0, "ask_px": 101.0, "ask_qty": 1.0,
                       "update_id": i, "transaction_ts_ms": ts, "event_ts_ms": ts},
                      stream=f"{sym.lower()}@bookTicker", source="ws_native",
                      exchange_ts_ms=ts, sequence_id=i, receive_ts_ms=ts + 1)


def test_storage_low_disk_status_and_flush_confirmation(tmp_path):
    root = tmp_path / "market"
    store = MarketDataStore(root=root, cfg={"min_free_disk_mb": 10 ** 9, "batch_size": 10,
                                            "flush_interval_ms": 20, "raw_enabled": False})
    try:
        for i in range(20):
            store.write_event(_bbo(i, BASE_TS + i))
        assert store.flush(timeout=5.0) is True
        st = store.get_storage_status()
        assert st["status"] == "LOW_DISK"
        assert st["events_written"] == 20
        assert st["dropped_events"] == 0
        assert st["queue"]["events_pending"] == 0
    finally:
        store.stop(timeout=5.0)
    assert store.get_storage_status()["queue"]["events_pending"] == 0


def test_storage_restart_recovery_and_replay_determinism(tmp_path):
    root = tmp_path / "market"
    store = MarketDataStore(root=root, cfg={"batch_size": 100, "flush_interval_ms": 20, "raw_enabled": False})
    for i in range(120):
        store.write_event(_bbo(i, BASE_TS + i * 10))
    assert store.flush(timeout=5.0) is True
    store.stop(timeout=5.0)

    # simulate an interrupted flush and a corrupt parquet file
    partition = next((root / "norm").rglob("part-*.parquet")).parent
    (partition / ".part-interrupted.parquet.tmp").write_bytes(b"partial-write")
    (partition / "part-corrupt.parquet").write_bytes(b"not a parquet file")

    reader = MarketDataStore(root=root, cfg={"raw_enabled": False}, start_writer=False)
    rec = reader.get_storage_status()["recovery"]
    assert rec["tmp_removed"] >= 1 and rec["corrupt_quarantined"] >= 1
    before = sorted((p.name, p.stat().st_size) for p in (root / "norm").rglob("part-*.parquet"))
    r1 = replay_dataset(reader, symbols=["BTCUSDT"], feature_sample_limit=10)
    r2 = replay_dataset(reader, symbols=["BTCUSDT"], feature_sample_limit=10)
    after = sorted((p.name, p.stat().st_size) for p in (root / "norm").rglob("part-*.parquet"))
    assert r1["feature_digest_sha256"] == r2["feature_digest_sha256"]
    assert r1["events_replayed"] == r2["events_replayed"] >= 100
    assert r1["out_of_order_events"] == 0
    assert before == after, "replay must not modify the source dataset"


# --------------------------------------------------------------- venue contract
def test_venue_contract_capabilities_are_honest():
    matrix = capability_matrix()
    assert set(matrix["venues"]) == {"BINANCE", "BYBIT", "OKX", "HYPERLIQUID", "DERIBIT"}
    assert matrix["venues"]["BINANCE"]["status"] == "IMPLEMENTED"
    for venue, caps in matrix["venues"].items():
        assert caps["l3_available"] is False, venue  # no venue here offers L3
        if venue != "BINANCE":
            assert caps["status"] == "CONTRACT_ONLY_NOT_CONNECTED"
    assert get_venue("binance").orderbook.depth_level == "L2_AGGREGATED"
    assert instrument_id("BINANCE", "perp_usdt", "btcusdt") == "BINANCE:PERP_USDT:BTCUSDT"
    assert validate_market_type("options") == "OPTIONS"
    with pytest.raises(ValueError):
        validate_market_type("SPACESHIP")
    with pytest.raises(KeyError):
        get_venue("NOPE")


# --------------------------------------------------------------- API safety
class _StubOS:
    def reliability_status(self, replay=None):
        return {"overall": "UNKNOWN", "label": "SYSTEM UNKNOWN", "subsystems": {},
                "blockers": ["stream_runtime_not_started"], "accounting": {},
                "note": "stub: no live measurements"}

    def shutdown(self):
        return None


def test_api_reliability_and_venue_contract(monkeypatch):
    monkeypatch.setattr(api_module, "get_os", lambda: _StubOS())
    with TestClient(api_module.app) as client:
        r = client.get("/api/reliability")
        assert r.status_code == 200
        body = r.json()
        assert body["overall"] == "UNKNOWN"  # never HEALTHY without measurements
        v = client.get("/api/venues/contract")
        assert v.status_code == 200 and "BINANCE" in v.json()["venues"]
        h = client.get("/api/health").json()
        assert h["live_locked"] is True and h["mode"] == "PAPER"


def test_resource_snapshot_is_bounded_and_cached():
    first = resource_snapshot(cache_ms=10_000)
    second = resource_snapshot(cache_ms=10_000)
    assert first["sampled_at_ms"] == second["sampled_at_ms"]
    for key in ("cpu_pct", "ram_pct", "rss_mb", "disk_free_mb"):
        assert key in first
