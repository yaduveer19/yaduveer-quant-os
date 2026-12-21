"""Data Quality monitor tests: explicit states, stale feeds, flags, latency."""
import pytest

from yq.dataquality import (ALL_STATUSES, DataQualityMonitor, LatencyTracker, percentile)
from p2_helpers import FakeClock


def fresh_dq(clock, symbols=("BTCUSDT",)):
    dq = DataQualityMonitor(list(symbols), stale_ms={"depth": 5000, "trades": 10000, "mark_price": 12000,
                                                     "book_ticker": 5000},
                            flag_ttl_ms=15000, clock=clock)
    dq.note_connection("CONNECTED")
    dq.note_connection_instance("public", "CONNECTED")
    dq.note_connection_instance("market", "CONNECTED")
    return dq


def feed(dq, clock, sym="BTCUSDT", kind="depth", ts=None, rx=None):
    ts = ts if ts is not None else clock.t
    dq.note_event(sym, kind, exchange_ts_ms=ts, receive_ts_ms=rx if rx is not None else clock.t, now_ms=clock.t)


def test_statuses_constant_and_empty_monitor():
    assert ALL_STATUSES == ("CONNECTING", "HEALTHY", "DEGRADED", "STALE", "DISCONNECTED", "INVALID")
    clock = FakeClock()
    dq = DataQualityMonitor(["BTCUSDT"], clock=clock)
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "CONNECTING"
    assert dq.overall_status() == "CONNECTING"
    assert dq.symbol_status("UNKNOWNX")["status"] == "INVALID"
    assert dq.to_agent_dq("BTCUSDT")["status"] == "INVALID"


def test_healthy_requires_book_synced_and_fresh_both_feeds():
    clock = FakeClock()
    dq = fresh_dq(clock)
    feed(dq, clock, kind="depth")
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "CONNECTING" and "BOOK_EMPTY" in s["reasons"]
    dq.note_book("BTCUSDT", "SYNCING", "SNAPSHOT_LOADED")
    feed(dq, clock, kind="depth")
    assert dq.symbol_status("BTCUSDT")["status"] == "CONNECTING"  # book still syncing
    dq.note_book("BTCUSDT", "VALID", "BRIDGED_SNAPSHOT")
    feed(dq, clock, kind="depth")
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "STALE" and "NO_TRADE_DATA" in s["reasons"]
    feed(dq, clock, kind="trades")
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "HEALTHY"
    assert s["feed_age_ms"] == 0
    assert dq.to_agent_dq("BTCUSDT")["status"] == "OK"
    assert dq.overall_status() == "HEALTHY"


def test_stale_feed_detection_and_trade_staleness():
    clock = FakeClock()
    dq = fresh_dq(clock)
    dq.note_book("BTCUSDT", "VALID")
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"
    clock.advance(4_000)
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"
    clock.advance(1_100)  # depth age 5100 > 5000
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "STALE" and "DEPTH_STALE" in s["reasons"]
    assert s["depth_age_ms"] == 5100
    out = dq.to_agent_dq("BTCUSDT")
    assert out["status"] == "INVALID" and out["confidence"] == 0.0
    assert "STREAM_STALE" in out["flags"]
    # fresh depth but old trades -> stale because trades age > 10000
    feed(dq, clock, kind="depth")
    clock.advance(5_000)
    s2 = dq.symbol_status("BTCUSDT")
    assert s2["status"] == "STALE" and "TRADES_STALE" in s2["reasons"]
    feed(dq, clock, kind="trades")
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"


def test_disconnected_connecting_and_invalid_book_states():
    clock = FakeClock()
    dq = fresh_dq(clock)
    dq.note_book("BTCUSDT", "VALID")
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    dq.note_connection("DISCONNECTED")
    assert dq.symbol_status("BTCUSDT")["status"] == "DISCONNECTED"
    assert dq.to_agent_dq("BTCUSDT")["status"] == "INVALID"
    assert dq.overall_status() == "DISCONNECTED"
    dq.note_connection("CONNECTED")
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"
    dq.note_book("BTCUSDT", "INVALID", "SEQUENCE_GAP")
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "INVALID" and "BOOK_INVALID" in s["reasons"]
    dq.note_book("BTCUSDT", "VALID", "SNAPSHOT_RESYNCED")
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"
    assert dq.symbol_status("BTCUSDT")["counts"]["book_resyncs"] == 1


def test_sequence_gap_flag_expires_but_counts_remain():
    clock = FakeClock()
    dq = fresh_dq(clock)
    dq.note_book("BTCUSDT", "VALID")
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    dq.note_gap("BTCUSDT", 101, 105, detail="SEQUENCE_GAP")
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "INVALID" and "SEQUENCE_GAP" in s["flags"]
    assert s["counts"]["sequence_gaps"] == 1
    assert dq.snapshot()["incidents"][0]["kind"] == "SEQUENCE_GAP"
    clock.advance(16_000)
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    s2 = dq.symbol_status("BTCUSDT")
    assert s2["status"] == "HEALTHY"
    assert s2["counts"]["sequence_gaps"] == 1  # counter is never reset


def test_malformed_overflow_storage_failures_degrade():
    clock = FakeClock()
    dq = fresh_dq(clock)
    dq.note_book("BTCUSDT", "VALID")
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    dq.note_malformed("BTCUSDT", "bad json")
    s = dq.symbol_status("BTCUSDT")
    assert s["status"] == "DEGRADED" and "MALFORMED_MESSAGE" in s["reasons"]
    assert s["counts"]["malformed_messages"] == 1
    assert dq.to_agent_dq("BTCUSDT")["status"] == "DEGRADED"

    clock2 = FakeClock()
    dq2 = fresh_dq(clock2)
    dq2.note_book("BTCUSDT", "VALID")
    feed(dq2, clock2, kind="depth")
    feed(dq2, clock2, kind="trades")
    dq2.note_overflow("BTCUSDT", 3)
    s2 = dq2.symbol_status("BTCUSDT")
    assert s2["status"] == "DEGRADED"
    assert s2["counts"]["queue_overflow"] == 3 and s2["counts"]["dropped_events"] == 3
    assert "QUEUE_OVERFLOW" in s2["reasons"]

    clock3 = FakeClock()
    dq3 = fresh_dq(clock3)
    dq3.note_book("BTCUSDT", "VALID")
    feed(dq3, clock3, kind="depth")
    feed(dq3, clock3, kind="trades")
    dq3.note_storage(False, "disk full")
    s3 = dq3.symbol_status("BTCUSDT")
    assert s3["status"] == "DEGRADED" and "STORAGE_WRITE_FAILURE" in s3["reasons"]
    assert s3["counts"]["storage_write_failures"] == 1
    # malformed frame without a symbol still flags all symbols
    clock4 = FakeClock()
    dq4 = fresh_dq(clock4, symbols=("BTCUSDT", "ETHUSDT"))
    dq4.note_malformed(None, "no symbol")
    assert dq4.symbol_status("ETHUSDT")["status"] in ("DEGRADED", "CONNECTING")


def test_duplicates_counted_and_mark_stale_degrades():
    clock = FakeClock()
    dq = fresh_dq(clock)
    dq.note_book("BTCUSDT", "VALID")
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    feed(dq, clock, kind="mark_price")
    feed(dq, clock, kind="book_ticker")
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"
    dq.note_duplicate("BTCUSDT", "trades")
    s = dq.symbol_status("BTCUSDT")
    assert s["counts"]["duplicate_messages"] == 1 and s["streams"]["trades"]["duplicates"] == 1
    assert s["status"] == "HEALTHY"  # duplicates alone do not degrade
    clock.advance(13_000)  # markPrice age 13s > 12s; bookTicker age 13s > 5s
    feed(dq, clock, kind="depth")
    feed(dq, clock, kind="trades")
    s2 = dq.symbol_status("BTCUSDT")
    assert s2["status"] == "DEGRADED"
    assert "MARK_PRICE_STALE" in s2["reasons"] and "BOOK_TICKER_STALE" in s2["reasons"]


def test_latency_tracker_and_percentiles():
    assert percentile([], 50) is None
    assert percentile([1.0], 50) == 1.0 and percentile([1.0], 99) == 1.0
    vals = [float(i) for i in range(1, 101)]
    assert percentile(vals, 50) == 50.0
    assert percentile(vals, 95) == 95.0
    assert percentile(vals, 99) == 99.0
    lt = LatencyTracker(max_samples=500)
    for v in vals:
        lt.add(v)
    lt.add(None)
    lt.add(float("nan"))
    st = lt.stats()
    assert st["count"] == 100 and st["p50_ms"] == 50.0 and st["p95_ms"] == 95.0 and st["p99_ms"] == 99.0
    assert st["min_ms"] == 1.0 and st["max_ms"] == 100.0
    assert LatencyTracker().stats()["p50_ms"] is None

    clock = FakeClock()
    dq = fresh_dq(clock)
    dq.note_event("BTCUSDT", "depth", exchange_ts_ms=clock.t - 40, receive_ts_ms=clock.t, now_ms=clock.t)
    dq.note_event("BTCUSDT", "depth", exchange_ts_ms=clock.t - 10, receive_ts_ms=clock.t, now_ms=clock.t)
    dq.note_processing(1.5)
    snap = dq.snapshot()
    assert snap["latency_ms"]["feed_exchange_to_receive"]["count"] == 2
    assert snap["latency_ms"]["feed_exchange_to_receive"]["max_ms"] == 40.0
    assert snap["latency_ms"]["processing"]["p50_ms"] == 1.5
    assert snap["latency_ms"]["exchange_ts_delay"]["count"] == 2
    assert snap["symbols"]["BTCUSDT"]["status"] in ("CONNECTING", "STALE")  # no book synced yet
    assert snap["totals"]["events"] == 2
    assert "public" in snap["connection"]["connections"]


def test_overall_status_aggregation():
    clock = FakeClock()
    dq = fresh_dq(clock, symbols=("BTCUSDT", "ETHUSDT"))
    for sym in ("BTCUSDT", "ETHUSDT"):
        dq.note_book(sym, "VALID")
        feed(dq, clock, sym=sym, kind="depth")
        feed(dq, clock, sym=sym, kind="trades")
    assert dq.overall_status() == "HEALTHY"
    clock.advance(6_000)
    feed(dq, clock, sym="BTCUSDT", kind="depth")
    feed(dq, clock, sym="BTCUSDT", kind="trades")
    assert dq.symbol_status("BTCUSDT")["status"] == "HEALTHY"
    assert dq.symbol_status("ETHUSDT")["status"] == "STALE"
    assert dq.overall_status() == "STALE"
    dq.note_book("BTCUSDT", "INVALID", "SEQUENCE_GAP")
    assert dq.overall_status() == "INVALID"
