"""MarketDataRuntime integration tests with mocked raw frames and snapshots (no network)."""
import asyncio
import json
import time

from yq.quant_agents import build_features, council_decision, evaluate_strategies, run_analysis_agents
from yq.core import now_ms
from yq.market_runtime import MarketDataRuntime
from yq.storage import MarketDataStore
from p2_helpers import FakeClock, rest_snapshot, stream_cfg


def depth_raw(U, u, pu, bids, asks, E, sym="BTCUSDT"):
    return json.dumps({"stream": f"{sym.lower()}@depth@100ms",
                       "data": {"e": "depthUpdate", "E": E, "T": E - 1, "s": sym, "U": U, "u": u, "pu": pu,
                                "b": bids, "a": asks}})


def trade_raw(a, p, q, m, E, sym="BTCUSDT"):
    return json.dumps({"stream": f"{sym.lower()}@aggTrade",
                       "data": {"e": "aggTrade", "E": E, "T": E - 1, "s": sym, "a": a, "p": str(p), "q": str(q),
                                "f": a, "l": a, "m": m}})


def mark_raw(p, r, E, sym="BTCUSDT"):
    return json.dumps({"stream": f"{sym.lower()}@markPrice@1s",
                       "data": {"e": "markPriceUpdate", "E": E, "s": sym, "p": str(p), "i": str(p),
                                "P": str(p), "r": str(r), "ap": str(p), "T": E + 3600_000}})


def bbo_raw(bid, ask, E, sym="BTCUSDT", u=5):
    return json.dumps({"stream": f"{sym.lower()}@bookTicker",
                       "data": {"e": "bookTicker", "u": u, "E": E, "T": E - 1, "s": sym,
                                "b": str(bid), "B": "1.0", "a": str(ask), "A": "1.0"}})


def make_runtime(provider, clock=None, symbols=("BTCUSDT",), store_root=None, **overrides):
    storage = overrides.pop("storage", {"enabled": False})
    cfg = stream_cfg(symbols=list(symbols), storage=storage, **overrides)
    rt = MarketDataRuntime(cfg, start_connector=False, snapshot_provider=provider,
                           store_root=store_root, clock=clock or now_ms)
    return rt


def start_and_wait(rt):
    rt.start()
    assert rt.wait_until(lambda: rt._event_queue is not None, 3.0), "runtime loop did not start"
    return rt


def test_runtime_sync_gap_resync_and_features():
    calls = {"n": 0}
    now = now_ms()

    def provider(sym):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"last_update_id": 100, "bids": [["100.0", "5"], ["99.0", "2"]],
                    "asks": [["101.0", "4"], ["102.0", "2"]], "event_ts_ms": now, "time_ms": now}
        return {"last_update_id": 300, "bids": [["100.2", "3"], ["99.0", "1"]],
                "asks": [["101.2", "2"], ["102.0", "4"]], "event_ts_ms": now_ms(), "time_ms": now_ms()}

    rt = make_runtime(provider)
    try:
        start_and_wait(rt)
        t = now_ms()
        # first delta arrives before any snapshot -> buffered, snapshot requested
        rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"], ["99.0", "0"]], [["102.0", "0"]], t), t)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        assert calls["n"] == 1
        book = rt._state["BTCUSDT"]["book"]
        assert book.last_update_id == 101
        assert book.get_best_bid() == (100.0, 6.0) and book.get_best_ask() == (101.0, 4.0)
        assert book.get_order_book(5)["bids"] == [[100.0, 6.0]]  # 99.0 removed by qty 0

        # live delta (pu == previous u) applies immediately
        rt.submit_raw_frame("public", depth_raw(102, 102, 101, [["100.0", "7"]], [["101.0", "4"]], t + 10), t + 10)
        # trades, mark price, BBO
        rt.submit_raw_frame("market", trade_raw(1, 100.5, 1.0, False, t + 20), t + 20)
        rt.submit_raw_frame("market", trade_raw(2, 100.5, 0.5, True, t + 30), t + 30)
        rt.submit_raw_frame("market", mark_raw(100.6, 0.0001, t + 40), t + 40)
        rt.submit_raw_frame("public", bbo_raw(100.0, 101.0, t + 50), t + 50)
        assert rt.wait_until(lambda: rt.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 4.0), \
            rt.symbol_snapshot("BTCUSDT")["reasons"]
        rt.wait_idle()

        snap = rt.symbol_snapshot("BTCUSDT")
        assert snap["mode"] == "LIVE_PUBLIC_STREAM" and snap["label"] == "LIVE PUBLIC WS"
        assert snap["data_mode"] == "LIVE_PUBLIC_STREAM" and snap["source"] == "ws_native"
        assert snap["feed_status"] == "HEALTHY" and snap["running"] is True
        assert snap["book_status"]["status"] == "VALID"
        b = snap["book"]
        assert b["bids"][0] == [100.0, 7.0] and b["asks"][0] == [101.0, 4.0]
        assert b["mid"] == 100.5 and b["spread"] == 1.0 and b["last_update_id"] == 102
        f = snap["features"]
        assert f["calc_version"] == "microstructure_v1"
        assert f["best_bid"] == 100.0 and f["best_ask"] == 101.0
        assert f["microprice"] == (101.0 * 7.0 + 100.0 * 4.0) / 11.0
        assert f["obi_20"] is not None and f["ofi_cumulative"] is not None
        assert f["provenance"]["source"] == "ws_native" and f["provenance"]["venue"] == "BINANCE"
        assert f["provenance"]["symbol"] == "BTCUSDT"
        assert f["provenance"]["calc_version"] == "microstructure_v1"
        assert f["provenance"]["event_ts_ms"] == t + 30  # last processed event (trade)
        assert f["provenance"]["feature_ts_ms"] == t + 30
        # flattened summary fields read by the terminal stream panel
        assert snap["best_bid"] == 100.0 and snap["best_ask"] == 101.0
        assert snap["spread_bps"] is not None and snap["obi_20"] == f["obi_20"]
        assert snap["microprice"] == f["microprice"] and snap["last_update_id"] == 102
        assert snap["update_rate_per_sec"] is not None and snap["trade_count"] is not None
        assert snap["sequence_gaps"] == 0 and snap["book_resyncs"] == 0
        fw = snap["flow_window"]
        assert fw["buy_volume"] == 1.0 and fw["sell_volume"] == 0.5 and fw["delta"] == 0.5
        assert snap["flow"]["cvd"] == 0.5 and snap["flow"]["trade_count_total"] == 2
        assert len(snap["recent_trades"]) == 2 and snap["recent_trades"][0]["trade_id"] == 2
        assert snap["mark"]["mark_px"] == 100.6 and snap["mark"]["funding_rate"] == 0.0001
        assert snap["bbo"]["bid_px"] == 100.0 and snap["bbo"]["ask_px"] == 101.0
        assert snap["feed_age_ms"] is not None and snap["feed_age_ms"] < 5000
        assert snap["last_event_ts_ms"] is not None and snap["last_receive_ts_ms"] is not None
        assert snap["provenance"]["data_quality"] == "HEALTHY"
        assert snap["dropped_events"] == 0 and snap["storage"] == {"status": "DISABLED"}
        assert snap["levels_bid"] == 1 and snap["levels_ask"] == 1

        st = rt.status()
        assert st["running"] is True and st["overall_status"] == "HEALTHY"
        assert st["symbols"] == ["BTCUSDT"] and st["data_mode"] == "LIVE_PUBLIC_STREAM"
        s = st["symbols_summary"]["BTCUSDT"]
        assert s["feed_status"] == "HEALTHY" and s["best_bid"] == 100.0 and s["best_ask"] == 101.0
        assert s["trade_delta"] == 0.5 and s["cvd"] == 0.5
        assert s["dropped_events"] == 0 and s["sequence_gaps"] == 0 and s["events"] == 4  # 2 depth + 2 trades
        assert st["latency_ms"]["feed_exchange_to_receive"]["count"] >= 5
        assert st["latency_ms"]["processing"]["p50_ms"] is not None
        assert st["queue"]["depth"] == 0 and st["queue"]["maxsize"] == 2000

        # ---- sequence gap: pu=105 != last_update_id=102
        rt.submit_raw_frame("public", depth_raw(106, 106, 105, [["100.0", "1"]], [], t + 100), t + 100)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].snapshot_update_id == 300, 4.0)
        assert calls["n"] == 2
        dq_s = rt.dq.symbol_status("BTCUSDT")
        assert dq_s["counts"]["sequence_gaps"] >= 1 and dq_s["counts"]["book_resyncs"] >= 1
        assert book.gap_count == 1 and book.resync_count == 1
        # bridging delta for the fresh snapshot restores a trusted book
        rt.submit_raw_frame("public", depth_raw(300, 301, 299, [["100.3", "2"]], [], t + 200), t + 200)
        assert rt.wait_until(lambda: book.status == "VALID" and book.last_update_id == 301, 4.0)
        assert book.get_best_bid() == (100.3, 2.0) and book.get_best_ask() == (101.2, 2.0)
        assert rt.wait_until(lambda: rt.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 3.0)
        snap2 = rt.symbol_snapshot("BTCUSDT")
        assert snap2["book"]["bids"][0] == [100.3, 2.0]
        assert rt.status()["sequence_gap_total"] >= 1 and rt.status()["book_resync_total"] >= 1

        # duplicate / stale delta is counted and does not corrupt the book
        rt.submit_raw_frame("public", depth_raw(300, 301, 299, [["100.3", "999"]], [], t + 210), t + 210)
        rt.wait_idle()
        assert rt.dq.symbol_status("BTCUSDT")["counts"]["duplicate_messages"] >= 1
        assert book.get_best_bid() == (100.3, 2.0)

        # malformed frame never crashes the runtime
        rt.submit_raw_frame("public", "{bad json", t + 220)
        rt.wait_idle()
        # malformed frame without a symbol is counted globally and degrades the feed
        assert rt.dq.snapshot()["totals"]["malformed_messages"] >= 1
        assert rt.connector.malformed_messages >= 1
        assert rt.symbol_snapshot("BTCUSDT")["feed_status"] == "DEGRADED"
        assert "MALFORMED_MESSAGE" in rt.symbol_snapshot("BTCUSDT")["reasons"]
    finally:
        rt.stop()


def test_runtime_enrichment_agent_provenance_and_stale_blocking():
    clock = FakeClock(1_700_000_000_000)
    calls = {"n": 0}

    def provider(sym):
        calls["n"] += 1
        return {"last_update_id": 100, "bids": [["100.0", "5"], ["99.0", "2"], ["98.0", "1"]],
                "asks": [["101.0", "4"], ["102.0", "2"], ["103.0", "1"]],
                "event_ts_ms": clock.t, "time_ms": clock.t}

    rt = make_runtime(provider, clock=clock)
    cfg = rt.cfg
    try:
        start_and_wait(rt)
        t = clock.t
        rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"], ["99.0", "0"]], [], t), t)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        rt.submit_raw_frame("public", depth_raw(102, 102, 101, [["100.0", "7"]], [], t + 10), t + 10)
        rt.submit_raw_frame("market", trade_raw(1, 100.5, 2.0, False, t + 20), t + 20)
        rt.submit_raw_frame("market", trade_raw(2, 100.5, 0.5, True, t + 30), t + 30)
        assert rt.wait_until(lambda: rt.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 4.0), \
            rt.symbol_snapshot("BTCUSDT")["reasons"]

        rest = rest_snapshot("BTCUSDT", clock.t)
        enriched = rt.enrich_snapshot("BTCUSDT", rest)
        feats = build_features(enriched, cfg, now=clock.t)
        assert feats["ok"] is True
        assert feats["dq"]["status"] == "OK" and feats["dq"]["source"] == "ws_native"
        assert feats["dq"]["stream_status"] == "HEALTHY"
        assert feats["has_book"] is True and feats["book"]["source"] == "ws_native_l2"
        assert feats["book"]["data_level"] == "L2_AGGREGATED"
        assert feats["book"]["bid"] == 100.0 and feats["book"]["ask"] == 101.0
        assert feats["book"]["book_last_update_id"] == 102
        assert feats["book"]["update_rate_per_sec"] is not None
        assert feats["price"] == 100.5  # live mid, not REST close
        assert feats["flow_source"] == "binance_agg_trade_stream"
        sf = feats["stream_flow"]
        assert sf["buy_volume_60s"] == 2.0 and sf["sell_volume_60s"] == 0.5
        assert sf["delta_60s"] == 1.5 and sf["cvd"] == 1.5
        assert sf["trade_count_60s"] == 2 and sf["sequence_gaps"] == 0
        assert "aggregated fills" in sf["instrument_note"]
        assert feats["stream"]["feed_status"] == "HEALTHY"
        assert feats["stream"]["label"] == "LIVE PUBLIC WS"
        assert feats["stream"]["data_level"] == "L2_AGGREGATED+DEPTH_AND_AGGTRADE"
        prov = feats["provenance"]
        assert prov["source"] == "ws_native" and prov["venue"] == "BINANCE" and prov["symbol"] == "BTCUSDT"
        assert prov["event_ts_ms"] == t + 30 and prov["feature_ts_ms"] == t + 30
        assert prov["receive_ts_ms"] is not None and prov["data_quality"] == "OK"
        assert prov["calc_version"] == "agents_v1.1+microstructure_v1"

        # analysis agents report stream-aware states + provenance
        agents = run_analysis_agents(feats)
        by_n = {a["number"]: a for a in agents}
        assert len(agents) == 13
        assert by_n[7]["status"] == "OK" and "Streaming L2" in by_n[7]["summary"]
        assert by_n[7]["features"]["source"] == "ws_native_l2"
        assert by_n[8]["status"] == "PARTIAL" and "aggTrade stream" in by_n[8]["summary"]
        assert by_n[9]["status"] == "OK" and "Stream delta(60s)" in by_n[9]["summary"]
        assert by_n[9]["features"]["source"] == "binance_agg_trade_stream"
        assert by_n[11]["status"] in ("OK", "PARTIAL")  # observed state; registry marks it PARTIAL
        assert by_n[19]["status"] == "OK" and "stream HEALTHY" in by_n[19]["summary"]
        for a in agents:
            pv = a["provenance"]
            for key in ("source", "venue", "symbol", "event_ts_ms", "receive_ts_ms", "data_quality",
                        "feature_ts_ms", "calc_version"):
                assert key in pv, (a["agent"], key)
        proposals = evaluate_strategies(feats)
        assert len(proposals) == 6
        assert all("provenance" in p and p["provenance"]["symbol"] == "BTCUSDT" for p in proposals)
        dec = council_decision(feats, cfg, proposals)
        assert "DATA_QUALITY_GATE" not in dec["rationale_codes"]
        assert dec["provenance"]["data_quality"] == "OK"
        assert dec["provenance"]["source"] == "ws_native"

        # ---- stale stream: downstream must not trust REST data any more
        clock.advance(6_000)  # depth age 6000 ms > stale_ms.depth 5000
        enriched2 = rt.enrich_snapshot("BTCUSDT", rest_snapshot("BTCUSDT", clock.t))
        assert enriched2["stream"]["feed_status"] == "STALE"
        assert "DEPTH_STALE" in enriched2["stream"]["reasons"]
        feats2 = build_features(enriched2, cfg, now=clock.t)
        assert feats2["ok"] is True
        assert feats2["dq"]["status"] == "INVALID" and feats2["dq"]["source"] == "stream_blocked"
        assert "STREAM_STALE" in feats2["dq"]["flags"]
        assert feats2["has_book"] is False
        assert feats2["book"]["stale"] is True and feats2["book"]["source"] != "ws_native_l2"
        assert feats2["book"]["book_status"] == "STREAM_STALE"
        assert feats2["dq"]["confidence"] == 0.0
        assert "stream_flow" not in feats2
        p2 = evaluate_strategies(feats2)
        d2 = council_decision(feats2, cfg, p2)
        assert d2["side"] == "NO_TRADE"
        assert "DATA_QUALITY_GATE" in d2["rationale_codes"]
        assert any(c.startswith("STREAM_STALE") for c in d2["rationale_codes"])
        a2 = {a["number"]: a for a in run_analysis_agents(feats2)}
        assert a2[7]["status"] == "ABSTAIN" and "STALE" in a2[7]["summary"]
        assert a2[9]["status"] == "OK" and "Delta(12 bars)" in a2[9]["summary"]  # candle fallback, dq blocks
        assert a2[19]["status"] in ("INVALID", "OK", "ABSTAIN") or a2[19]["features"]["status"] == "INVALID"
        assert a2[19]["features"]["status"] == "INVALID"

        # ---- invalid book (gap) also blocks with STREAM_INVALID
        world = {"t": 1_700_100_000_000}
        c2 = FakeClock(world["t"])
        snap_calls = {"n": 0}

        def provider2(sym):
            snap_calls["n"] += 1
            last_id = 100 if snap_calls["n"] == 1 else 500
            return {"last_update_id": last_id, "bids": [["100.0", "5"]], "asks": [["101.0", "4"]],
                    "event_ts_ms": c2.t, "time_ms": c2.t}

        rt2 = make_runtime(provider2, clock=c2)
        try:
            start_and_wait(rt2)
            t2 = c2.t
            rt2.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"]], [], t2), t2)
            assert rt2.wait_until(lambda: rt2._state["BTCUSDT"]["book"].status == "VALID", 4.0)
            rt2.submit_raw_frame("market", trade_raw(1, 100.5, 1.0, False, t2 + 10), t2 + 10)
            rt2.submit_raw_frame("public", depth_raw(110, 111, 109, [["100.0", "1"]], [], t2 + 20), t2 + 20)
            # gap invalidates the book; the resync snapshot (500) only leaves it SYNCING
            # and the SEQUENCE_GAP flag keeps the feed INVALID until a bridge delta lands.
            assert rt2.wait_until(lambda: rt2.symbol_snapshot("BTCUSDT")["feed_status"] == "INVALID", 3.0)
            assert rt2.wait_until(lambda: rt2._state["BTCUSDT"]["book"].snapshot_update_id == 500, 3.0)
            assert rt2._state["BTCUSDT"]["book"].status == "SYNCING"
            bad = rt2.symbol_snapshot("BTCUSDT")
            assert bad["feed_status"] == "INVALID" and "SEQUENCE_GAP" in bad["reasons"]
            assert bad["book"]["bids"] == [] and bad["book"]["valid"] is False
            enr = rt2.enrich_snapshot("BTCUSDT", rest_snapshot("BTCUSDT", c2.t))
            assert enr["stream"]["feed_status"] == "INVALID"
            f3 = build_features(enr, rt2.cfg, now=c2.t)
            assert f3["dq"]["status"] == "INVALID" and f3["has_book"] is False
            assert "STREAM_INVALID" in f3["dq"]["flags"] and "STREAM_SEQUENCE_GAP" in f3["dq"]["flags"]
            d3 = council_decision(f3, rt2.cfg, evaluate_strategies(f3))
            assert d3["side"] == "NO_TRADE" and "DATA_QUALITY_GATE" in d3["rationale_codes"]
            assert any(c == "STREAM_INVALID" for c in d3["rationale_codes"])
            rt2.submit_raw_frame("public", depth_raw(500, 501, 499, [["100.1", "2"]], [], t2 + 30), t2 + 30)
            assert rt2.wait_until(lambda: rt2._state["BTCUSDT"]["book"].status == "VALID", 4.0)
            assert rt2.wait_until(lambda: rt2.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 3.0)
            good = rt2.symbol_snapshot("BTCUSDT")
            assert good["book"]["bids"][0] == [100.1, 2.0] and good["levels_bid"] == 2
        finally:
            rt2.stop()
    finally:
        rt.stop()


def test_runtime_stream_off_enrichment_blocks_and_rest_fallback_only_when_not_configured():
    """When a stream runtime is attached but not running, its snapshot is OFFLINE and blocks."""
    clock = FakeClock(1_700_000_000_000)
    rt = make_runtime(lambda sym: None, clock=clock)  # not started
    enr = rt.enrich_snapshot("BTCUSDT", rest_snapshot("BTCUSDT", clock.t))
    assert enr["stream"]["mode"] == "OFFLINE" and enr["stream"]["feed_status"] == "DISCONNECTED"
    feats = build_features(enr, rt.cfg, now=clock.t)
    assert feats["dq"]["status"] == "INVALID" and feats["has_book"] is False
    assert "STREAM_DISCONNECTED" in feats["dq"]["flags"]
    d = council_decision(feats, rt.cfg, evaluate_strategies(feats))
    assert d["side"] == "NO_TRADE" and "DATA_QUALITY_GATE" in d["rationale_codes"]

    # Without any stream runtime attached, Phase 1 REST path behaves exactly as before.
    plain = build_features(rest_snapshot("BTCUSDT", clock.t), rt.cfg, now=clock.t)
    assert plain["ok"] is True and plain["dq"]["status"] == "OK" and plain["dq"]["source"] == "rest_snapshot"
    assert plain["has_book"] is True and plain["book"]["source"] == "rest_snapshot"
    assert "stream" not in plain and plain["provenance"]["source"] == "rest_snapshot"
    p = evaluate_strategies(plain)
    assert all(pr["provenance"]["source"] == "rest_snapshot" for pr in p)


def test_runtime_degraded_stream_blocks_council():
    clock = FakeClock(1_700_000_000_000)
    rt = make_runtime(lambda sym: {"last_update_id": 100, "bids": [["100.0", "5"]], "asks": [["101.0", "4"]],
                                   "event_ts_ms": clock.t, "time_ms": clock.t}, clock=clock)
    try:
        start_and_wait(rt)
        t = clock.t
        rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"]], [], t), t)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        rt.submit_raw_frame("market", trade_raw(1, 100.5, 1.0, False, t + 10), t + 10)
        assert rt.wait_until(lambda: rt.symbol_snapshot("BTCUSDT")["feed_status"] == "HEALTHY", 4.0)
        rt.dq.note_overflow("BTCUSDT", 2)  # queue overflow degrades the feed
        enr = rt.enrich_snapshot("BTCUSDT", rest_snapshot("BTCUSDT", t))
        assert enr["stream"]["feed_status"] == "DEGRADED"
        f = build_features(enr, rt.cfg, now=t)
        assert f["dq"]["status"] == "DEGRADED" and f["has_book"] is False
        assert "STREAM_DEGRADED" in f["dq"]["flags"] and "STREAM_QUEUE_OVERFLOW" in f["dq"]["flags"]
        d = council_decision(f, rt.cfg, evaluate_strategies(f))
        assert d["side"] == "NO_TRADE" and "DATA_QUALITY_GATE" in d["rationale_codes"]
    finally:
        rt.stop()


def test_runtime_event_queue_overflow_is_bounded():
    rt = make_runtime(lambda sym: None)

    async def main():
        rt._event_queue = asyncio.Queue(maxsize=2)
        ev = {"event_type": "TRADE", "symbol": "BTCUSDT", "payload": {}}
        results = [rt._enqueue_event(ev) for _ in range(4)]
        assert results == [True, True, False, False]
        assert rt._dropped_queue == 2
        assert rt._event_queue.qsize() == 2

    asyncio.run(main())
    s = rt.dq.symbol_status("BTCUSDT")
    assert s["counts"]["dropped_events"] == 2 and s["counts"]["queue_overflow"] == 2
    assert rt.submit_event({"event_type": "TRADE", "symbol": "BTCUSDT"}) is False  # not running


def test_runtime_runs_connector_task_and_reports_connection_state():
    """Covers the start_connector=True path (the live smoke found a bug there)."""
    holder: dict = {}

    class StubConnector:
        state = "CONNECTED"

        def __init__(self):
            self.started = False
            self.stop_requested = False

        async def run(self):
            self.started = True
            holder["rt"].dq.note_connection("CONNECTED", detail="stub connected")
            await holder["rt"]._stop_async.wait()

        def request_stop(self):
            self.stop_requested = True

        def status(self):
            return {"state": self.state, "connections": {
                "public": {"state": self.state, "messages": 0, "errors": 0, "reconnects": 0,
                           "stream_count": 2, "last_message_ts_ms": None, "last_error": None}}}

    cfg = stream_cfg(symbols=["BTCUSDT"], storage={"enabled": False})
    stub = StubConnector()
    rt = MarketDataRuntime(cfg, connector=stub, start_connector=True, snapshot_provider=lambda s: None)
    holder["rt"] = rt
    try:
        rt.start()
        assert rt.wait_until(lambda: stub.started, 3.0), "connector.run() task never started"
        assert rt.wait_until(lambda: rt.dq.connection == "CONNECTED", 3.0)
        st = rt.status()
        assert st["running"] is True and st["connector"]["state"] == "CONNECTED"
        assert st["connector"]["connections"]["public"]["stream_count"] == 2
        # the watchdog mirrors connector state into DQ
        stub.state = "RECONNECTING"
        assert rt.wait_until(lambda: rt.dq.connection == "DISCONNECTED", 3.5)
    finally:
        rt.stop()
    assert stub.stop_requested is True
    time.sleep(0.2)
    assert rt.status()["running"] is False
    assert rt.dq.connection in ("STOPPED", "DISCONNECTED")


def test_runtime_persists_events_and_raw_to_parquet(tmp_path):
    now = now_ms()

    def provider(sym):
        return {"last_update_id": 100, "bids": [["100.0", "5"]], "asks": [["101.0", "4"]],
                "event_ts_ms": now, "time_ms": now}

    rt = make_runtime(provider, store_root=tmp_path / "market",
                      storage={"enabled": True, "batch_size": 50, "flush_interval_ms": 50, "raw_enabled": True})
    try:
        start_and_wait(rt)
        t = now_ms()
        rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"]], [], t), t)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        rt.submit_raw_frame("market", trade_raw(1, 100.5, 2.0, False, t + 10), t + 10)
        rt.submit_raw_frame("market", trade_raw(2, 100.5, 1.0, True, t + 20), t + 20)
        rt.submit_raw_frame("market", mark_raw(100.6, 0.0001, t + 30), t + 30)
        rt.wait_idle()
        assert rt.store.flush(timeout=5.0)
        assert rt.store.get_storage_status()["events_written"] >= 4
        trades = rt.store.query_trades(symbol="BTCUSDT")
        assert len(trades) == 2 and trades[0]["aggressor"] == "BUY" and trades[1]["aggressor"] == "SELL"
        deltas = rt.store.query_order_book_events(symbol="BTCUSDT")
        assert len(deltas) >= 1 and deltas[0]["last_update_id"] == 101
        raw_files = list((tmp_path / "market" / "raw").rglob("*.parquet"))
        assert raw_files, "raw frames must be stored separately"
        st = rt.storage_status()
        assert st["status"] == "HEALTHY" and st["raw_written"] >= 4
        assert rt.symbol_snapshot("BTCUSDT")["storage"]["status"] == "HEALTHY"
        snap_status = rt.status()
        assert snap_status["storage"]["events_written"] >= 4
    finally:
        rt.stop()
    # data survives shutdown and can be re-opened read-only
    reader = MarketDataStore(root=tmp_path / "market", cfg={}, start_writer=False)
    try:
        assert len(reader.query_trades(symbol="BTCUSDT")) == 2
    finally:
        reader.stop()
