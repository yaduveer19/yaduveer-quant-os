"""Parquet + DuckDB storage tests and deterministic replay tests."""
import json
import time

import pytest

from yq.core import make_event
from yq.replay import REPLAY_LABEL, ReplayEngine, replay_dataset
from yq.storage import MarketDataStore
from p2_helpers import utc_date

BASE_TS = 1_700_000_000_000


def depth_event(U, u, pu, bids, asks, ts, symbol="BTCUSDT"):
    return make_event("BOOK_DELTA", "BINANCE", "PERP_USDT", symbol,
                      {"first_update_id": U, "last_update_id": u, "prev_update_id": pu,
                       "bids": bids, "asks": asks, "event_ts_ms": ts},
                      stream=f"{symbol.lower()}@depth@100ms", source="ws_native",
                      exchange_ts_ms=ts, sequence_id=u, prev_sequence_id=pu, receive_ts_ms=ts + 2)


def snapshot_event(last_id, bids, asks, ts, symbol="BTCUSDT"):
    return make_event("BOOK_SNAPSHOT", "BINANCE", "PERP_USDT", symbol,
                      {"last_update_id": last_id, "bids": bids, "asks": asks, "depth": len(bids)},
                      stream="rest_snapshot", source="rest_snapshot", exchange_ts_ms=ts,
                      receive_ts_ms=ts + 2)


def trade_event(tid, px, qty, buyer_maker, ts, symbol="BTCUSDT"):
    return make_event("TRADE", "BINANCE", "PERP_USDT", symbol,
                      {"trade_id": tid, "agg_trade_id": tid, "px": px, "qty": qty,
                       "quote_qty": px * qty, "aggressor": "SELL" if buyer_maker else "BUY",
                       "buyer_maker": buyer_maker, "aggressor_source": "exchange_flag",
                       "first_trade_id": tid, "last_trade_id": tid, "event_ts_ms": ts},
                      stream=f"{symbol.lower()}@aggTrade", source="ws_native",
                      exchange_ts_ms=ts, sequence_id=tid, receive_ts_ms=ts + 3)


def mark_event(ts, symbol="BTCUSDT"):
    return make_event("MARK_PRICE", "BINANCE", "PERP_USDT", symbol,
                      {"mark_px": 100.5, "index_px": 100.4, "funding_rate": 0.0001,
                       "next_funding_ts_ms": ts + 3600_000, "mark_avg_px": 100.4, "event_ts_ms": ts},
                      stream=f"{symbol.lower()}@markPrice@1s", source="ws_native",
                      exchange_ts_ms=ts, receive_ts_ms=ts + 4)


def sample_dataset(symbol="BTCUSDT", base=BASE_TS):
    """Snapshot 100, bridge delta 100->101, deltas 102..104, trades, mark."""
    evs = [
        snapshot_event(100, [["100.0", "5"], ["99.0", "2"]], [["101.0", "4"], ["102.0", "2"]], base),
        depth_event(100, 101, 99, [["100.0", "6"], ["99.0", "0"], ["98.0", "3"]],
                    [["101.0", "4"], ["102.0", "0"], ["103.0", "1"]], base + 100, symbol),
        trade_event(500, 100.5, 1.0, False, base + 150, symbol),
        trade_event(501, 100.5, 0.5, True, base + 200, symbol),
        depth_event(102, 102, 101, [["100.0", "7"]], [], base + 250, symbol),
        depth_event(103, 104, 102, [["99.0", "1"]], [["102.0", "3"]], base + 300, symbol),
        mark_event(base + 350, symbol),
    ]
    return evs


# --------------------------------------------------------------------------- storage
def test_storage_writes_queries_and_partitions(tmp_path):
    store = MarketDataStore(root=tmp_path / "market", cfg={"batch_size": 50, "flush_interval_ms": 50}, start_writer=True)
    try:
        evs = sample_dataset()
        res = store.write_batch(evs, raw=[{"receive_ts_ms": BASE_TS + 1, "venue": "BINANCE", "stream": "btcusdt@aggTrade",
                                           "symbol": "BTCUSDT", "raw_json": "{...}", "parsed": True, "error": None}])
        assert res["accepted"] == len(evs) and res["duplicates"] == 0 and res["dropped"] == 0
        assert store.flush(timeout=5.0) is True
        st = store.get_storage_status()
        assert st["status"] == "HEALTHY"
        assert st["writer"]["single_writer"] is True and st["writer"]["running"] is True
        assert st["events_written"] == len(evs) and st["raw_written"] == 1
        assert st["schema_version"] == "0.2.0"
        assert st["write_latency_ms"]["count"] >= 1 and st["write_latency_ms"]["p50_ms"] is not None
        assert st["disk"]["free_mb"] is not None
        assert st["batches"] >= 1
        # partitioning by event_type / venue / symbol / date
        date = utc_date(BASE_TS)
        norm = tmp_path / "market" / "norm"
        assert (norm / "event_type=TRADE" / "venue=BINANCE" / "symbol=BTCUSDT" / f"date={date}").is_dir()
        assert list((norm / "event_type=BOOK_DELTA" / "venue=BINANCE" / "symbol=BTCUSDT" / f"date={date}").glob("*.parquet"))
        assert list((tmp_path / "market" / "raw" / "venue=BINANCE" / f"date={date}").glob("*.parquet"))
        assert not list((tmp_path / "market").rglob("*.tmp"))
        manifest = json.loads((tmp_path / "market" / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["schema_version"] == "0.2.0" and "partitioning" in manifest
        trade_files = list((norm / "event_type=TRADE").rglob("*.parquet"))

        # DuckDB queries
        rows = store.query_events(event_type="TRADE", symbol="BTCUSDT")
        assert len(rows) == 2
        assert [r["payload"]["trade_id"] for r in rows] == [500, 501]
        assert rows[0]["source"] == "ws_native" and rows[0]["venue"] == "BINANCE"
        assert rows[0]["payload"]["aggressor"] == "BUY" and rows[1]["payload"]["aggressor"] == "SELL"
        assert rows[0]["quality_flags"] == []
        trades = store.query_trades(symbol="BTCUSDT")
        assert len(trades) == 2
        assert trades[0]["px"] == 100.5 and trades[0]["qty"] == 1.0 and trades[0]["aggressor"] == "BUY"
        assert trades[1]["buyer_maker"] is True
        assert trades[0]["exchange_ts_ms"] == BASE_TS + 150
        deltas = store.query_order_book_events(symbol="BTCUSDT")
        assert len(deltas) == 3
        assert deltas[0]["first_update_id"] == 100 and deltas[0]["last_update_id"] == 101
        assert deltas[0]["prev_update_id"] == 99
        assert deltas[0]["bids"] == [["100.0", "6"], ["99.0", "0"], ["98.0", "3"]]
        assert store.query_order_book_events(event_type="BAD") == []
        marks = store.query_events(event_type="MARK_PRICE")
        assert marks[0]["payload"]["funding_rate"] == 0.0001
        # range filters
        only_late = store.query_trades(symbol="BTCUSDT", start_ms=BASE_TS + 180)
        assert [t["trade_id"] for t in only_late] == [501]
        # limit / desc
        desc = store.query_events(event_type="TRADE", limit=1, order="desc")
        assert desc[0]["payload"]["trade_id"] == 501
        # DuckDB reads the Parquet files directly (no full load into RAM)
        assert trade_files and store.query_events(symbol="NOPE") == []
    finally:
        store.stop(timeout=5.0)


def test_storage_dedupe_and_invalid_rejection(tmp_path):
    store = MarketDataStore(root=tmp_path / "m", cfg={"batch_size": 10, "flush_interval_ms": 30}, start_writer=True)
    try:
        t = trade_event(999, 100.0, 1.0, False, BASE_TS)
        assert store.write_event(t) is True
        assert store.write_event(dict(t)) is False  # same trade_id
        res = store.write_batch([dict(t), trade_event(999, 100.0, 1.0, False, BASE_TS)])
        assert res["accepted"] == 0 and res["duplicates"] == 2  # both copies of the seen trade id
        assert store.write_event({"event_type": "TRADE", "symbol": "BTCUSDT"}) is False  # no venue
        assert store.write_event({"symbol": "BTCUSDT", "venue": "BINANCE"}) is False   # no event_type
        assert store.write_event("not a dict") is False
        assert store.flush(timeout=5.0)
        st = store.get_storage_status()
        assert st["events_written"] == 1 and st["duplicates_ignored"] == 3 and st["rejected_events"] == 3
        # a reused trade_id with a different price is still a duplicate
        assert store.write_event(trade_event(999, 555.0, 9.0, True, BASE_TS)) is False
    finally:
        store.stop(timeout=5.0)


def test_storage_queue_overflow_is_explicit(tmp_path):
    store = MarketDataStore(root=tmp_path / "m", cfg={"queue_maxsize": 10, "batch_size": 5}, start_writer=False)
    accepted = 0
    for i in range(15):
        if store.write_event(trade_event(1000 + i, 100.0, 1.0, False, BASE_TS + i)):
            accepted += 1
    assert accepted == 10
    st = store.get_storage_status()
    assert st["dropped_events"] == 5
    assert st["status"] == "DEGRADED"
    assert st["queue"]["events_pending"] == 10
    assert any(i["kind"] == "QUEUE_OVERFLOW" for i in st["incidents"])
    # synchronous flush writes exactly the accepted events
    assert store.flush() is True
    st2 = store.get_storage_status()
    assert st2["events_written"] == 10 and st2["queue"]["events_pending"] == 0
    rows = store.query_trades()
    assert len(rows) == 10
    store.stop()


def test_storage_recovery_removes_tmp_and_quarantines_corrupt(tmp_path):
    root = tmp_path / "m"
    long_ret = {"batch_size": 10, "flush_interval_ms": 30, "retention_days": 36500}
    store = MarketDataStore(root=root, cfg=long_ret, start_writer=True)
    store.write_batch(sample_dataset())
    store.flush(timeout=5.0)
    store.stop(timeout=5.0)

    norm = root / "norm" / "event_type=TRADE" / "venue=BINANCE" / "symbol=BTCUSDT" / f"date={utc_date(BASE_TS)}"
    tmp_file = norm / ".leftover.parquet.tmp"
    tmp_file.write_text("partial", encoding="utf-8")
    bad_file = norm / "part-corrupt.parquet"
    bad_file.write_bytes(b"not a parquet file")

    store2 = MarketDataStore(root=root, cfg=long_ret, start_writer=True)
    try:
        rec = store2.get_storage_status()["recovery"]
        assert rec["tmp_removed"] >= 1 and rec["corrupt_quarantined"] >= 1 and rec["repaired"] is True
        assert not tmp_file.exists()
        assert not bad_file.exists() and bad_file.with_suffix(".parquet.corrupt").exists()
        assert any(i["kind"] == "RECOVERY_PERFORMED" for i in store2.get_storage_status()["incidents"])
        # previously written data is still queryable after recovery
        assert len(store2.query_trades(symbol="BTCUSDT")) == 2
        # new writes continue after recovery
        store2.write_batch([trade_event(777, 101.0, 2.0, False, BASE_TS + 5000)])
        store2.flush(timeout=5.0)
        assert len(store2.query_trades(symbol="BTCUSDT")) == 3
    finally:
        store2.stop(timeout=5.0)


def test_storage_retention_prunes_old_partitions(tmp_path):
    from yq.core import now_ms
    now = now_ms()
    old_ts = now - 30 * 86_400_000
    store = MarketDataStore(root=tmp_path / "m", cfg={"retention_days": 7, "flush_interval_ms": 30}, start_writer=True)
    try:
        store.write_batch([trade_event(1, 100.0, 1.0, False, old_ts), trade_event(2, 100.0, 1.0, False, now)])
        store.flush(timeout=5.0)
        assert len(store.query_trades()) == 2
        res = store.prune()
        assert res["files_removed"] >= 1 and utc_date(old_ts) in res["dates_removed"]
        rows = store.query_trades()
        assert [r["trade_id"] for r in rows] == [2]
        assert store.prune()["files_removed"] == 0
    finally:
        store.stop(timeout=5.0)
    # a read-only reader must not delete historical partitions on open
    reader = MarketDataStore(root=tmp_path / "m", cfg={"retention_days": 7}, start_writer=False)
    try:
        store2 = MarketDataStore(root=tmp_path / "m2", cfg={"retention_days": 7, "flush_interval_ms": 30}, start_writer=True)
        store2.write_batch([trade_event(1, 100.0, 1.0, False, old_ts)])
        store2.flush(timeout=5.0)
        store2.stop(timeout=5.0)
    finally:
        reader.stop()
    ro = MarketDataStore(root=tmp_path / "m2", cfg={"retention_days": 7}, start_writer=False)
    try:
        assert len(ro.query_trades()) == 1
    finally:
        ro.stop()


# --------------------------------------------------------------------------- replay
def test_replay_deterministic_from_recorded_parquet(tmp_path):
    root = tmp_path / "m"
    store = MarketDataStore(root=root, cfg={"batch_size": 50, "flush_interval_ms": 30}, start_writer=True)
    store.write_batch(sample_dataset())
    store.flush(timeout=5.0)
    store.stop(timeout=5.0)
    reader = MarketDataStore(root=root, cfg={"flush_interval_ms": 30}, start_writer=False)
    try:
        r1 = ReplayEngine(reader, feature_sample_limit=10).run(symbols=["BTCUSDT"])
        r2 = replay_dataset(reader, symbols=["BTCUSDT"], feature_sample_limit=10)
        assert r1["ok"] and r2["ok"]
        assert r1["label"] == REPLAY_LABEL == "REPLAY - NOT LIVE"
        assert r1["mode"] == "REPLAY" and r1["source"] == "replay"
        assert "not live" in r1["note"].lower()
        assert r1["events_replayed"] == len(sample_dataset())
        assert r1["by_type"]["TRADE"] == 2 and r1["by_type"]["BOOK_DELTA"] == 3
        assert r1["invalid_events"] == 0 and r1["missing_timestamp_events"] == 0
        assert r1["book_sequence_gaps"] == 0 and r1["book_resync_requests"] == 0
        assert r1["feature_count"] if "feature_count" in r1 else r1["feature_snapshots"] > 0
        assert r1["feature_digest_sha256"] == r2["feature_digest_sha256"]
        assert r1["features_sample"] == r2["features_sample"]
        fb = r1["final_books"]["BTCUSDT"]
        assert fb["status"] == "VALID" and fb["valid"] is True
        assert fb["bids"] == [[100.0, 7.0], [99.0, 1.0], [98.0, 3.0]]
        assert fb["asks"] == [[101.0, 4.0], [102.0, 3.0], [103.0, 1.0]]
        last = r1["last_features_by_symbol"]["BTCUSDT"]
        assert last["source"] == "replay" and last["mode"] == "REPLAY"
        assert last["trade_delta"] == pytest.approx(0.5)  # +1.0 buy - 0.5 sell
        assert last["cvd"] == pytest.approx(0.5)
        assert last["best_bid"] == 100.0 and last["best_ask"] == 101.0
        assert all(f["source"] == "replay" and f["mode"] == "REPLAY" for f in r1["features_sample"])
        # replay dataset from the store is ordered by exchange timestamp
        evs = list(reader.replay_dataset(symbols=["BTCUSDT"]))
        ts = [e["exchange_ts_ms"] for e in evs]
        assert ts == sorted(ts) and len(evs) == len(sample_dataset())
        # event-type filter
        only_trades = list(reader.replay_dataset(event_types=["TRADE"]))
        assert len(only_trades) == 2
    finally:
        reader.stop()


def test_replay_speed_does_not_change_digest():
    events = sample_dataset()
    sleeps = []
    base = ReplayEngine(speed=0).run(events=iter(events))
    paced = ReplayEngine(speed=10.0, sleep_fn=sleeps.append).run(events=iter(sample_dataset()))
    assert base["feature_digest_sha256"] == paced["feature_digest_sha256"]
    assert base["last_features_by_symbol"] == paced["last_features_by_symbol"]
    assert base["wall_duration_ms"] != paced["wall_duration_ms"] or base["replay_speed"] != paced["replay_speed"]
    assert paced["replay_speed"] == 10.0
    assert sum(sleeps) > 0  # wall-clock pacing happened, outputs unchanged
    # normal speed (1x) also deterministic
    normal = ReplayEngine(speed=1.0, sleep_fn=lambda s: None).run(events=iter(sample_dataset()))
    assert normal["feature_digest_sha256"] == base["feature_digest_sha256"]
    # different data yields a different digest
    other = sample_dataset()
    other[2] = trade_event(500, 100.5, 9.0, False, BASE_TS + 150)
    diff = ReplayEngine().run(events=iter(other))
    assert diff["feature_digest_sha256"] != base["feature_digest_sha256"]


def test_replay_detects_sequence_gaps_invalid_events_and_missing_symbols():
    evs = sample_dataset()
    # drop delta 102 and jump to 103->104 whose pu=102 != last applied 101
    gap_evs = [e for e in evs if not (e["event_type"] == "BOOK_DELTA" and e["payload"]["last_update_id"] == 102)]
    gap_evs.append({"event_type": "BOGUS", "symbol": "BTCUSDT", "exchange_ts_ms": BASE_TS + 1})
    gap_evs.append({"event_type": "TRADE", "symbol": "BTCUSDT", "payload": {}})
    gap_evs.append("not-an-event")
    res = ReplayEngine().run(events=iter(gap_evs), symbols=["BTCUSDT", "ETHUSDT"])
    assert res["book_sequence_gaps"] >= 1 and res["book_resync_requests"] >= 1
    assert res["final_books"]["BTCUSDT"]["status"] == "INVALID"
    assert res["final_books"]["BTCUSDT"]["bids"] == [] and res["final_books"]["BTCUSDT"]["asks"] == []
    assert res["invalid_events"] == 2 and res["missing_timestamp_events"] == 1
    reasons = {d["reason"] for d in res["invalid_event_details"]}
    assert {"UNKNOWN_EVENT", "MISSING_TIMESTAMP"} <= reasons
    assert res["missing_symbol_data"] == ["ETHUSDT"]
    assert res["sequence_gap_details"] and res["sequence_gap_details"][0]["reason"] == "SEQUENCE_GAP"

    # deltas without any snapshot stay buffered: the book never becomes valid
    no_snapshot = [e for e in sample_dataset() if e["event_type"] != "BOOK_SNAPSHOT"]
    buffered = ReplayEngine().run(events=iter(no_snapshot), symbols=["BTCUSDT"])
    assert buffered["final_books"]["BTCUSDT"]["status"] == "EMPTY"
    assert buffered["final_books"]["BTCUSDT"]["bids"] == []
    assert buffered["book_resync_requests"] == 0  # nothing to resync from yet

    # snapshot arriving after buffered deltas resyncs the book if the buffered range bridges it
    evs2 = sample_dataset()
    reordered = [evs2[1], evs2[0]] + evs2[2:]  # bridge delta first, then snapshot 100
    resync = ReplayEngine().run(events=iter(reordered), symbols=["BTCUSDT"])
    assert resync["final_books"]["BTCUSDT"]["status"] == "VALID"
    assert resync["book_sequence_gaps"] == 0


def test_replay_empty_store_returns_clean_error_shape(tmp_path):
    store = MarketDataStore(root=tmp_path / "empty", cfg={}, start_writer=False)
    r = store.replay_dataset()
    assert list(r) == []
    assert store.query_trades() == [] and store.query_events() == []
    with pytest.raises(ValueError):
        ReplayEngine(None).run()


def test_storage_prune_latency_ms_measure_present(tmp_path):
    """Storage write latency percentiles become available after a real batch."""
    store = MarketDataStore(root=tmp_path / "m", cfg={"batch_size": 5, "flush_interval_ms": 20}, start_writer=True)
    try:
        for i in range(3):
            store.write_batch([trade_event(2000 + j, 100.0, 1.0, False, BASE_TS + i * 1000 + j) for j in range(5)])
            store.flush(timeout=5.0)
        stats = store.get_storage_status()["write_latency_ms"]
        assert stats["count"] >= 1 and stats["p50_ms"] is not None and stats["p99_ms"] is not None
        assert stats["p99_ms"] >= stats["p50_ms"] >= 0
    finally:
        store.stop(timeout=5.0)
