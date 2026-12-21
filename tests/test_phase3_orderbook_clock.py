"""Phase 3 tests: order-book integrity (randomized), clock offset, timestamps, DQ gates."""
from __future__ import annotations

import random
import time

import pyarrow.parquet as pq
import pytest

from yq.clock import ClockSync, estimate_clock_offset
from yq.core import SCHEMA_VERSION, now_ms
from yq.dataquality import DataQualityMonitor, LatencyTracker
from yq.market_runtime import MarketDataRuntime
from yq.microstructure import compute_book_features
from yq.orderbook import LocalOrderBook
from yq.storage import MarketDataStore
from p2_helpers import FakeClock, stream_cfg
from test_market_runtime import depth_raw, make_runtime, start_and_wait


def make_book(snap_id=100, bids=(("100.0", "5"), ("99.0", "2")), asks=(("101.0", "4"), ("102.0", "2"))):
    b = LocalOrderBook("BTCUSDT")
    snap = {"last_update_id": snap_id, "bids": [list(x) for x in bids],
            "asks": [list(x) for x in asks], "event_ts_ms": 1, "receive_ts_ms": 2}
    assert b.apply_snapshot(snap)["applied"] is True
    return b


def test_snapshot_rejects_bad_and_crossed_data():
    b = LocalOrderBook("BTCUSDT")
    # malformed snapshot levels are rejected and never raise
    r = b.apply_snapshot({"last_update_id": 10, "bids": [["bad", "1"]], "asks": [["101", "1"]]})
    assert r["applied"] is False and r["reason"] == "MALFORMED_LEVELS"
    assert b.status == "EMPTY" and b.get_order_book()["bids"] == []
    # negative / zero price, negative qty
    for bad in ([["-1", "1"]], [["0", "1"]]):
        r = b.apply_snapshot({"last_update_id": 10, "bids": bad, "asks": [["101", "1"]]})
        assert r["applied"] is False and r["reason"] == "MALFORMED_LEVELS"
    r = b.apply_snapshot({"last_update_id": 10, "bids": [["100", "1"]], "asks": [["101", "-1"]]})
    assert r["applied"] is False and b.status == "EMPTY"
    # bad id
    r = b.apply_snapshot({"last_update_id": "x", "bids": [], "asks": []})
    assert r["applied"] is False and r["reason"] == "BAD_SNAPSHOT_ID"
    # crossed snapshot -> INVALID, empty depth
    r = b.apply_snapshot({"last_update_id": 10, "bids": [["102", "1"]], "asks": [["101", "1"]]})
    assert r["applied"] is True and r["status"] == "INVALID" and r["reason"] == "CROSSED_BOOK"
    assert b.is_valid() is False and b.get_order_book()["bids"] == []
    # empty snapshot -> INVALID
    r = b.apply_snapshot({"last_update_id": 11, "bids": [], "asks": [["101", "1"]]})
    assert r["status"] == "INVALID" and r["reason"] == "EMPTY_SNAPSHOT"


def test_crossed_or_empty_book_after_diff_is_invalid_never_valid():
    # bridge delta removes the only ask level -> empty ask side
    b = make_book(100, bids=(("100.0", "5"),), asks=(("101.0", "4"),))
    r = b.apply_delta({"first_update_id": 100, "last_update_id": 101, "prev_update_id": 99,
                       "bids": [], "asks": [["101.0", "0"]]})
    assert r["applied"] is False and r["status"] == "INVALID" and r["need_snapshot"] is True
    assert r["reason"] == "EMPTY_ASK_SIDE" and b.status == "INVALID" and not b.is_valid()
    assert b.get_book_status()["status"] == "INVALID"
    assert b.get_order_book()["bids"] == [] and b.get_order_book()["asks"] == []
    feats = compute_book_features(b.get_order_book()["bids"], b.get_order_book()["asks"])
    assert feats["best_bid"] is None and feats["obi_5"] is None

    # valid book, then a diff adds a bid through the ask -> crossed
    b2 = make_book(100, bids=(("100.0", "5"),), asks=(("101.0", "4"),))
    r = b2.apply_delta({"first_update_id": 100, "last_update_id": 101, "prev_update_id": 99,
                        "bids": [["101.0", "1"]], "asks": []})
    assert r["status"] == "INVALID" and r["reason"] == "CROSSED_BOOK" and b2.status == "INVALID"
    # crossed book stays invalid until a new snapshot + bridge
    r2 = b2.apply_delta({"first_update_id": 102, "last_update_id": 102, "prev_update_id": 101,
                         "bids": [["99.0", "1"]], "asks": []})
    assert r2["applied"] is False and r2["status"] == "INVALID"


def test_zero_qty_deletion_absent_removal_sorting_and_duplicates():
    b = make_book(100)
    # remove absent ask level -> ignored, book still valid
    r = b.apply_delta({"first_update_id": 100, "last_update_id": 101, "prev_update_id": 99,
                       "bids": [["99.0", "0"], ["98.0", "3"]], "asks": [["105.0", "0"]]})
    assert r["applied"] and r["status"] == "VALID"
    assert b.get_order_book(10)["bids"] == [[100.0, 5.0], [98.0, 3.0]]
    assert b.get_order_book(10)["asks"] == [[101.0, 4.0], [102.0, 2.0]]
    # duplicate (u <= last_update_id) is ignored and does not mutate levels
    rdup = b.apply_delta({"first_update_id": 100, "last_update_id": 101, "prev_update_id": 99,
                          "bids": [["100.0", "999"]], "asks": []})
    assert rdup["applied"] is False and rdup["reason"] == "DUPLICATE_OR_STALE"
    assert b.get_best_bid() == (100.0, 5.0) and b.duplicate_count == 1
    # missing pu while VALID invalidates
    r3 = b.apply_delta({"first_update_id": 102, "last_update_id": 102, "prev_update_id": None,
                        "bids": [["100.0", "6"]], "asks": []})
    assert r3["applied"] is False and r3["reason"] == "MISSING_PREV_ID" and b.status == "INVALID"
    # invalid delta with u < U or bad levels is rejected without changing state
    b2 = make_book(100)
    assert b2.apply_delta({"first_update_id": 105, "last_update_id": 100, "prev_update_id": 99,
                           "bids": [], "asks": []})["reason"] == "MALFORMED_IDS"
    assert b2.apply_delta({"first_update_id": 100, "last_update_id": 101, "prev_update_id": 99,
                           "bids": [["bad", "1"]], "asks": []})["reason"] == "MALFORMED_LEVELS"
    assert b2.status == "SYNCING" and b2.last_update_id == 100


def test_randomized_order_book_sequences_preserve_invariants():
    """Randomized property test: valid sequence -> VALID & sorted; gaps -> INVALID."""
    for seed in range(12):
        rng = random.Random(seed)
        bids = {10000 - i: rng.randint(1, 50) for i in range(1, 15)}
        asks = {10000 + i: rng.randint(1, 50) for i in range(1, 15)}
        snap_id = rng.randint(100, 150)
        b = LocalOrderBook("TESTUSDT")
        r0 = b.apply_snapshot({
            "last_update_id": snap_id,
            "bids": [[str(p / 100), str(q)] for p, q in sorted(bids.items(), reverse=True)],
            "asks": [[str(p / 100), str(q)] for p, q in sorted(asks.items())],
        })
        assert r0["status"] == "SYNCING"
        # bridge delta spans the snapshot id
        u = snap_id + rng.randint(1, 5)
        r = b.apply_delta({"first_update_id": snap_id - 2, "last_update_id": u,
                           "prev_update_id": snap_id - 3, "bids": [], "asks": []})
        assert r["applied"] is True and b.status == "VALID", (seed, r)
        last_u = u
        reference_bids = dict(bids)
        reference_asks = dict(asks)
        for step in range(120):
            if rng.random() < 0.10:
                # inject a sequence gap -> book must become INVALID and expose no depth
                bad_pu = last_u + rng.randint(2, 4)
                rg = b.apply_delta({"first_update_id": bad_pu, "last_update_id": bad_pu + 1,
                                    "prev_update_id": bad_pu - 1, "bids": [["100", "1"]], "asks": []})
                assert rg["applied"] is False and rg["status"] == "INVALID" and rg["need_snapshot"] is True
                assert b.is_valid() is False and b.get_order_book()["bids"] == []
                assert b.get_order_book()["asks"] == []
                # resync with fresh snapshot and bridge
                snap_id = bad_pu + 10
                bids = {10000 - i: rng.randint(1, 50) for i in range(1, 15)}
                asks = {10000 + i: rng.randint(1, 50) for i in range(1, 15)}
                assert b.apply_snapshot({
                    "last_update_id": snap_id,
                    "bids": [[str(p / 100), str(q)] for p, q in bids.items()],
                    "asks": [[str(p / 100), str(q)] for p, q in asks.items()],
                })["status"] == "SYNCING"
                last_u = snap_id + 1
                rb = b.apply_delta({"first_update_id": snap_id - 1, "last_update_id": last_u,
                                    "prev_update_id": snap_id - 2, "bids": [], "asks": []})
                assert rb["applied"] is True and b.status == "VALID"
                reference_bids, reference_asks = dict(bids), dict(asks)
                continue
            n_bid = rng.randint(0, 3)
            n_ask = rng.randint(0, 3)
            b_upd = []
            for _ in range(n_bid):
                px = rng.choice([10000 - rng.randint(1, 18), 10000 + rng.randint(1, 3)])
                qty = rng.choice([0, rng.randint(1, 60)])
                b_upd.append([str(px / 100), str(qty)])
                if qty == 0:
                    reference_bids.pop(px, None)
                else:
                    reference_bids[px] = qty
            a_upd = []
            for _ in range(n_ask):
                px = rng.choice([10000 + rng.randint(1, 18), 10000 - rng.randint(1, 3)])
                qty = rng.choice([0, rng.randint(1, 60)])
                a_upd.append([str(px / 100), str(qty)])
                if qty == 0:
                    reference_asks.pop(px, None)
                else:
                    reference_asks[px] = qty
            # Skip cases where random updates intentionally cross the book; test separately.
            new_best_bid = max(reference_bids) if reference_bids else None
            new_best_ask = min(reference_asks) if reference_asks else None
            will_cross = (new_best_bid is None or new_best_ask is None or new_best_bid >= new_best_ask)
            u_new = last_u + rng.randint(1, 4)
            rd = b.apply_delta({"first_update_id": last_u + 1, "last_update_id": u_new,
                                "prev_update_id": last_u, "bids": b_upd, "asks": a_upd})
            last_u = u_new
            if will_cross:
                assert rd["applied"] is False and rd["status"] == "INVALID", (seed, step, rd)
                assert b.get_order_book()["bids"] == []
                # resync for the rest of the sequence
                snap_id = last_u + 5
                bids = {10000 - i: rng.randint(1, 50) for i in range(1, 15)}
                asks = {10000 + i: rng.randint(1, 50) for i in range(1, 15)}
                assert b.apply_snapshot({
                    "last_update_id": snap_id,
                    "bids": [[str(p / 100), str(q)] for p, q in bids.items()],
                    "asks": [[str(p / 100), str(q)] for p, q in asks.items()],
                })["status"] == "SYNCING"
                last_u = snap_id + 1
                assert b.apply_delta({"first_update_id": snap_id, "last_update_id": last_u,
                                      "prev_update_id": snap_id - 1, "bids": [], "asks": []})["applied"]
                reference_bids, reference_asks = dict(bids), dict(asks)
                continue
            assert rd["applied"] is True and rd["status"] == "VALID", (seed, step, rd)
            ob = b.get_order_book(10)
            bid_prices = [x[0] for x in ob["bids"]]
            ask_prices = [x[0] for x in ob["asks"]]
            assert bid_prices == sorted(bid_prices, reverse=True)
            assert ask_prices == sorted(ask_prices)
            assert bid_prices[0] < ask_prices[0]
            assert bid_prices[0] == pytest.approx(new_best_bid / 100)
            assert ask_prices[0] == pytest.approx(new_best_ask / 100)
            assert b.is_valid() is True


def test_high_update_volume_stays_consistent():
    b = make_book(1000, bids=(("100.0", "5"),), asks=(("101.0", "4"),))
    b.apply_delta({"first_update_id": 999, "last_update_id": 1000, "prev_update_id": 998,
                   "bids": [], "asks": []})
    last = 1000
    for i in range(1, 5001):
        px = 100.0 if i % 2 else 99.0
        r = b.apply_delta({"first_update_id": last + 1, "last_update_id": last + 1,
                           "prev_update_id": last, "bids": [[str(px), str((i % 9) + 1)]], "asks": []})
        assert r["applied"] and r["status"] == "VALID"
        last += 1
    assert b.applied_updates == 5001 and b.last_update_id == 6000
    assert b.get_best_bid()[0] == 100.0 and b.get_best_ask()[0] == 101.0


# --------------------------------------------------------------------------- clock/latency
def test_estimate_clock_offset_and_uncertainty():
    # local clock is 120 ms behind exchange; one low-RTT sample gives best estimate
    base = 1_700_000_000_000_000_000
    offset_ns = 120_000_000
    samples = []
    for i, rtt_ms in enumerate([40.0, 12.0, 30.0, 12.5]):
        t0 = base + i * 10_000_000
        t1 = t0 + int(rtt_ms * 1_000_000)
        server_ms = int(round(((t0 + t1) / 2 + offset_ns) / 1_000_000))
        samples.append({"t0_ns": t0, "t1_ns": t1, "server_ms": server_ms})
    est = estimate_clock_offset(samples)
    assert est["ok"] is True and est["samples"] == 4
    assert est["offset_ms"] == pytest.approx(120.0, abs=0.6)
    assert est["rtt_min_ms"] == 12.0
    assert est["uncertainty_ms"] >= 6.0
    assert est["corrected"] is True and "symmetric" in est["assumptions"]
    bad = estimate_clock_offset([{"t0_ns": 5, "t1_ns": 1, "server_ms": 2}, {"bogus": 1}])
    assert bad["ok"] is False and bad["offset_ms"] is None
    assert estimate_clock_offset([])["ok"] is False


def test_clock_sync_samples_and_status():
    base_ns = 1_700_000_000_000_000_000
    tick = {"n": 0}

    def wall_ns():
        tick["n"] += 1
        return base_ns + tick["n"] * 1_000_000

    def provider():
        # exchange clock = local + 85 ms (+ 2 ms RTT mid) at the moment of call
        now_ns = base_ns + (tick["n"] + 1) * 1_000_000
        return int((now_ns + 85_000_000 + 1_000_000) / 1_000_000)

    cs = ClockSync(provider, samples=3, spacing_s=0.0, clock=lambda: 1_700_000_000_500,
                   wall_ns=wall_ns, sleep=lambda s: None)
    st = cs.sync()
    assert st["ok"] is True and st["samples"] == 3 and st["offset_ms"] == pytest.approx(86.0, abs=1.0)
    assert st["uncertainty_ms"] is not None and st["uncertainty_ms"] >= 0.5
    status = cs.status()
    assert status["offset_applied"] is True and status["age_ms"] == 0
    assert status["source"].endswith("/fapi/v1/time") and status["method"] == "min_rtt_midpoint_v1"
    assert cs.offset_ms() == pytest.approx(86.0, abs=1.0)
    # provider failure keeps the last good offset but exposes the failed attempt
    cs.provider = lambda: None
    failed = cs.sync()
    assert failed["ok"] is False and failed["error"] and failed["offset_ms"] == pytest.approx(86.0, abs=1.0)
    assert failed["updated_at_ms"] == 1_700_000_000_500  # old good timestamp stays


def test_dq_keeps_observed_and_corrected_delays_separate_and_gates_percentiles():
    clock = FakeClock(1_700_000_000_000)
    dq = DataQualityMonitor(["BTCUSDT"], clock=clock, latency_min_samples=5)
    dq.note_connection("CONNECTED")
    dq.note_book("BTCUSDT", "VALID")
    for i in range(4):
        dq.note_event("BTCUSDT", "depth", exchange_ts_ms=clock.t - 80, receive_ts_ms=clock.t)
    dq.note_event("BTCUSDT", "trades", exchange_ts_ms=clock.t - 80, receive_ts_ms=clock.t)
    snap = dq.snapshot()
    obs = snap["latency_ms"]["observed_event_age"]
    corr = snap["latency_ms"]["clock_corrected_one_way_delay"]
    assert obs["count"] == 5 and obs["p50_ms"] == 80.0 and obs["sufficient"] is True
    assert corr["count"] == 0 and corr["p50_ms"] is None  # never reported before clock sync
    assert snap["latency_ms"]["queue_delay"]["p50_ms"] is None  # insufficient samples
    assert snap["latency_ms"]["queue_delay"]["count"] == 0
    dq.note_processing(2.0, queue_ms=1.0)
    assert dq.snapshot()["latency_ms"]["processing"]["p50_ms"] is None  # 1 < 5 samples
    for _ in range(4):
        dq.note_processing(2.0, queue_ms=1.0)
    lat = dq.snapshot()["latency_ms"]
    assert lat["processing"]["sufficient"] is True and lat["processing"]["p50_ms"] == 2.0
    assert lat["queue_delay"]["p50_ms"] == 1.0 and lat["queue_delay"]["sufficient"] is True
    # apply a 50 ms offset (exchange ahead of local): observed 80 -> corrected 30
    dq.set_clock_sync({"ok": True, "offset_ms": 50.0, "uncertainty_ms": 4.0})
    for _ in range(5):
        dq.note_event("BTCUSDT", "depth", exchange_ts_ms=clock.t - 80, receive_ts_ms=clock.t)
    lat2 = dq.snapshot()["latency_ms"]
    assert lat2["observed_event_age"]["p50_ms"] == 80.0
    assert lat2["clock_corrected_one_way_delay"]["count"] == 5
    assert lat2["clock_corrected_one_way_delay"]["p50_ms"] == 30.0
    assert dq.snapshot()["clock"]["offset_ms"] == 50.0
    # a later failed refresh keeps the estimate in use
    dq.set_clock_sync({"ok": False, "offset_ms": 50.0, "uncertainty_ms": 4.0, "error": "timeout"})
    dq.note_event("BTCUSDT", "depth", exchange_ts_ms=clock.t - 80, receive_ts_ms=clock.t)
    assert dq.snapshot()["latency_ms"]["clock_corrected_one_way_delay"]["count"] == 6
    # LatencyTracker gate itself
    lt = LatencyTracker(max_samples=100, min_samples=3)
    lt.add(1.0)
    lt.add(2.0)
    assert lt.stats()["p50_ms"] is None and lt.stats()["sufficient"] is False
    lt.add(3.0)
    assert lt.stats()["p50_ms"] == 2.0 and lt.stats()["sufficient"] is True


def test_runtime_timestamp_instrumentation_and_storage_completion(tmp_path):
    clock = FakeClock(1_700_000_000_000)
    calls = {"n": 0}

    def provider(sym):
        calls["n"] += 1
        return {"last_update_id": 100, "bids": [["100.0", "5"]], "asks": [["101.0", "4"]],
                "event_ts_ms": clock.t, "time_ms": clock.t}

    rt = make_runtime(provider, clock=clock, store_root=tmp_path / "market",
                      storage={"enabled": True, "raw_enabled": True, "batch_size": 20,
                               "flush_interval_ms": 20, "min_file_bytes": 100000})
    try:
        start_and_wait(rt)
        t = clock.t
        rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"]], [], t), t)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        rt.submit_raw_frame("market",
                            __import__("json").dumps({"stream": "btcusdt@aggTrade", "data": {
                                "e": "aggTrade", "E": t + 10, "T": t + 9, "s": "BTCUSDT", "a": 1,
                                "p": "100.5", "q": "1.0", "f": 1, "l": 1, "m": False}}), t + 10)
        rt.wait_idle()
        assert rt.store.flush(timeout=5.0)
        st = rt.status()
        lat = st["latency_ms"]
        assert lat["queue_delay"]["count"] >= 1 and lat["processing"]["count"] >= 2
        assert lat["storage_write"]["count"] >= 1
        assert lat["event_to_storage_write"]["count"] >= 2
        assert lat["clock_corrected_one_way_delay"]["count"] == 0  # mocks never enable clock sync
        assert st["clock"]["ok"] is False
        # stored trade/delta rows carry the separate timestamp fields
        delta_files = list((tmp_path / "market" / "norm" / "event_type=BOOK_DELTA").rglob("*.parquet"))
        assert delta_files
        tab = pq.ParquetFile(delta_files[0]).read()
        cols = tab.column_names
        for c in ("exchange_ts_ms", "receive_ts_ms", "receive_mono_ns",
                  "processing_start_mono_ns", "processing_done_mono_ns", "storage_write_ts_ms"):
            assert c in cols
        row = tab.to_pylist()[0]
        assert row["receive_mono_ns"] > 0
        assert row["receive_mono_ns"] <= row["processing_start_mono_ns"] <= row["processing_done_mono_ns"]
        assert row["storage_write_ts_ms"] >= row["receive_ts_ms"]
        assert row["exchange_ts_ms"] == t and row["receive_ts_ms"] == t
        raw_files = list((tmp_path / "market" / "raw").rglob("*.parquet"))
        assert raw_files and "storage_write_ts_ms" in pq.ParquetFile(raw_files[0]).read().column_names
        # snapshot event itself is stored with the new schema fields
        assert st["storage"]["files"] >= 3
    finally:
        rt.stop()
