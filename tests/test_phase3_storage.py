"""Phase 3 storage tests: batching, rotation, bounded buffers, errors, concurrent readers."""
from __future__ import annotations

import threading
import time

import pyarrow.parquet as pq

from yq.core import make_event
from yq.storage import MarketDataStore
from p2_helpers import utc_date

BASE_TS = 1_700_000_000_000


def bbo_event(i: int, ts: int, symbol: str = "BTCUSDT", bid: float = 100.0):
    return make_event("BBO", "BINANCE", "PERP_USDT", symbol,
                      {"bid_px": bid, "bid_qty": 1.0, "ask_px": bid + 1.0, "ask_qty": 1.0,
                       "update_id": i, "transaction_ts_ms": ts, "event_ts_ms": ts},
                      stream=f"{symbol.lower()}@bookTicker", source="ws_native",
                      exchange_ts_ms=ts, sequence_id=i, receive_ts_ms=ts + 2,
                      receive_mono_ns=1_000_000_000 + i)


def trade_event(tid: int, ts: int, symbol: str = "BTCUSDT", px: float = 100.0, qty: float = 1.0):
    return make_event("TRADE", "BINANCE", "PERP_USDT", symbol,
                      {"trade_id": tid, "agg_trade_id": tid, "px": px, "qty": qty,
                       "quote_qty": px * qty, "aggressor": "BUY", "buyer_maker": False,
                       "aggressor_source": "exchange_flag", "first_trade_id": tid,
                       "last_trade_id": tid, "event_ts_ms": ts},
                      stream=f"{symbol.lower()}@aggTrade", source="ws_native",
                      exchange_ts_ms=ts, sequence_id=tid, receive_ts_ms=ts + 2)


def _wait(pred, timeout: float = 4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def test_rotation_by_rows_creates_larger_fewer_files(tmp_path):
    root = tmp_path / "m"
    cfg = {"batch_size": 10, "flush_interval_ms": 10, "rotation_max_rows": 20,
           "min_file_bytes": 10 ** 9, "rotation_max_age_ms": 600000, "raw_enabled": False,
           "retention_days": 36500}
    store = MarketDataStore(root=root, cfg=cfg, start_writer=True)
    try:
        for i in range(45):
            assert store.write_event(bbo_event(i, BASE_TS + i))
        assert _wait(lambda: store.get_storage_status()["events_written"] >= 40), \
            store.get_storage_status()["events_written"]
        for i in range(45, 55):
            assert store.write_event(bbo_event(i, BASE_TS + i))
        assert store.flush(timeout=5.0) is True
        st = store.get_storage_status()
        assert st["events_written"] == 55 and st["dropped_events"] == 0 and st["errors"] == 0
        assert st["buffers"]["open_partitions"] == 0 and st["buffers"]["events_buffered"] == 0
        date = utc_date(BASE_TS)
        files = list((root / "norm" / "event_type=BBO" / "venue=BINANCE" / "symbol=BTCUSDT" /
                      f"date={date}").glob("*.parquet"))
        assert len(files) >= 3 and len(files) <= 6, f"expected rotation into >=3 files, got {len(files)}"
        assert st["files"] == len(files) and st["files_written"] == len(files)
        rows = sum(pq.read_metadata(f).num_rows for f in files)
        assert rows == 55
        for f in files:
            assert not f.name.startswith(".") and not f.name.endswith(".tmp")
        assert st["write_latency_ms"]["count"] >= 1
        assert st["event_to_write_latency_ms"]["count"] == 55
    finally:
        store.stop(timeout=5.0)


def test_rotation_by_age_flushes_idle_partition(tmp_path):
    root = tmp_path / "m"
    cfg = {"batch_size": 5, "flush_interval_ms": 10, "rotation_max_rows": 100000,
           "min_file_bytes": 10 ** 9, "rotation_max_age_ms": 200, "raw_enabled": False,
           "retention_days": 36500}
    store = MarketDataStore(root=root, cfg=cfg, start_writer=True)
    try:
        for i in range(3):
            assert store.write_event(bbo_event(i, BASE_TS + i))
        date = utc_date(BASE_TS)
        folder = root / "norm" / "event_type=BBO" / "venue=BINANCE" / "symbol=BTCUSDT" / f"date={date}"
        assert _wait(lambda: len(list(folder.glob("*.parquet"))) == 1, 3.0), \
            "idle buffer was not rotated by age"
        st = store.get_storage_status()
        assert st["events_written"] == 3 and st["buffers"]["open_partitions"] == 0
    finally:
        store.stop(timeout=5.0)


def test_bounded_buffers_under_high_write_volume(tmp_path):
    root = tmp_path / "m"
    cfg = {"batch_size": 25, "flush_interval_ms": 10, "min_file_bytes": 8192,
           "rotation_max_rows": 100000, "rotation_max_age_ms": 600000,
           "max_buffer_bytes": 16384, "max_buffer_rows": 100000,
           "raw_enabled": False, "retention_days": 36500}
    store = MarketDataStore(root=root, cfg=cfg, start_writer=True)
    try:
        total = 300
        for i in range(total):
            assert store.write_event(bbo_event(i, BASE_TS + i))
        assert _wait(lambda: (lambda s: s["events_written"] + s["buffers"]["events_buffered"] == total)(
            store.get_storage_status()), 5.0)
        time.sleep(0.15)
        st = store.get_storage_status()
        assert st["dropped_events"] == 0 and st["errors"] == 0
        assert st["buffers"]["estimated_bytes"] <= cfg["max_buffer_bytes"], st["buffers"]
        assert st["events_written"] > 0
        assert st["events_written"] + st["buffers"]["events_buffered"] == total  # no silent loss
        assert st["files"] >= 2
        assert store.flush(timeout=5.0) is True
        st2 = store.get_storage_status()
        assert st2["events_written"] == total and st2["buffers"]["open_partitions"] == 0
        assert st2["buffers"]["events_buffered"] == 0 and st2["avg_file_bytes"] > 0
    finally:
        store.stop(timeout=5.0)


def test_write_failure_is_counted_not_silent_and_recovers(tmp_path):
    root = tmp_path / "m"
    store = MarketDataStore(root=root, cfg={"raw_enabled": False, "retention_days": 36500},
                            start_writer=False)
    try:
        original = store._write_due

        def boom(due):
            raise OSError("simulated disk full")

        store._write_due = boom  # type: ignore[method-assign]
        res = store.write_batch([trade_event(i, BASE_TS + i) for i in range(5)])
        assert res["accepted"] == 5
        st = store.get_storage_status()
        assert st["errors"] == 1 and st["dropped_events"] == 5 and st["events_written"] == 0
        assert any(i["kind"] == "WRITE_FAILED" for i in st["incidents"])
        store._write_due = original  # type: ignore[method-assign]
        store.write_batch([trade_event(100 + i, BASE_TS + i) for i in range(3)])
        st2 = store.get_storage_status()
        assert st2["events_written"] == 3 and st2["dropped_events"] == 5 and st2["errors"] == 1
        assert len(store.query_trades()) == 3
    finally:
        store.stop()


def test_concurrent_reader_sees_atomic_completed_files(tmp_path):
    root = tmp_path / "m"
    cfg = {"batch_size": 25, "flush_interval_ms": 10, "min_file_bytes": 4096,
           "rotation_max_rows": 100, "raw_enabled": False, "retention_days": 36500}
    writer = MarketDataStore(root=root, cfg=cfg, start_writer=True)
    reader = MarketDataStore(root=root, cfg={}, start_writer=False)
    try:
        writer.write_batch([trade_event(i, BASE_TS + i) for i in range(40)])
        assert len(reader.query_trades()) == 40
        stop = threading.Event()
        errors: list[BaseException] = []

        def producer():
            try:
                for start in range(40, 440, 20):
                    writer.write_batch([trade_event(i, BASE_TS + i) for i in range(start, start + 20)])
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                stop.set()

        t = threading.Thread(target=producer)
        counts: list[int] = []
        t.start()
        while not stop.is_set():
            rows = reader.query_trades()
            counts.append(len(rows))
            assert len(rows) == len({r["trade_id"] for r in rows})
            time.sleep(0.005)
        t.join(timeout=10.0)
        assert not errors and not t.is_alive()
        assert writer.flush(timeout=5.0)
        assert counts == sorted(counts)  # monotonic: reader never sees partial/corrupt batches
        final = reader.query_trades()
        assert len(final) == 440 and counts[-1] <= 440
    finally:
        reader.stop()
        writer.stop(timeout=5.0)


def test_long_run_simulation_no_loss_bounded_files(tmp_path):
    root = tmp_path / "m"
    cfg = {"batch_size": 100, "flush_interval_ms": 10, "min_file_bytes": 32768,
           "rotation_max_rows": 250, "rotation_max_age_ms": 600000,
           "max_buffer_bytes": 262144, "raw_enabled": False, "retention_days": 36500}
    store = MarketDataStore(root=root, cfg=cfg, start_writer=True)
    try:
        total = 3000
        for i in range(total):
            sym = "BTCUSDT" if i % 2 == 0 else "ETHUSDT"
            ev = (bbo_event(i, BASE_TS + i, sym) if i % 3 == 0
                  else trade_event(i, BASE_TS + i, sym))
            assert store.write_event(ev)
        assert store.flush(timeout=10.0) is True
        st = store.get_storage_status()
        assert st["events_written"] == total and st["dropped_events"] == 0
        assert st["errors"] == 0 and st["duplicates_ignored"] == 0
        assert st["buffers"]["open_partitions"] == 0 and st["queue"]["events_pending"] == 0
        # Compacted file count: far below one file per event and the old 116-file flush pattern.
        # With 4 partitions, 1000 BBO (~400 B est) + 2000 TRADE (~540 B est) at min_file_bytes=32768
        # rotates in ~42-48 files.
        assert st["files"] <= 48, st["files"]
        assert st["avg_file_bytes"] and st["avg_file_bytes"] > 1000
        assert len(store.query_events(event_type="BBO", limit=5000)) == 1000
        assert len(store.query_events(event_type="TRADE", limit=5000)) == 2000
    finally:
        store.stop(timeout=5.0)
