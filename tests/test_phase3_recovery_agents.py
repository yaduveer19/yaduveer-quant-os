"""Phase 3 tests: WS subscription options, disconnect/reconnect recovery, agent gating."""
from __future__ import annotations

import asyncio
import json
import random

from yq.quant_agents import build_features, council_decision, evaluate_strategies, run_analysis_agents
from yq.ws_connector import BinanceFuturesWSConnector, build_stream_plan
from p2_helpers import FakeClock, rest_snapshot, stream_cfg
from test_market_runtime import depth_raw, make_runtime, start_and_wait
from test_ws_connector import depth_frame, trade_frame


def test_subscription_options_disable_optional_streams():
    cfg = stream_cfg(symbols=["BTCUSDT", "ETHUSDT"], max_symbols=2,
                     book_ticker_enabled=False, mark_price_enabled=True)
    plan = build_stream_plan(cfg["stream"])
    assert plan["book_ticker_enabled"] is False
    assert plan["mark_price_enabled"] is True
    assert plan["connections"]["public"]["streams"] == ["btcusdt@depth@100ms", "ethusdt@depth@100ms"]
    assert plan["connections"]["market"]["streams"] == [
        "btcusdt@aggTrade", "btcusdt@markPrice@1s",
        "ethusdt@aggTrade", "ethusdt@markPrice@1s",
    ]
    # String "off"/"none"/"disabled" also disables optional streams
    cfg2 = stream_cfg(symbols=["BTCUSDT"], max_symbols=1,
                      book_ticker_stream="off", mark_price_stream="none")
    plan2 = build_stream_plan(cfg2["stream"])
    assert plan2["book_ticker_enabled"] is False and plan2["mark_price_enabled"] is False
    assert plan2["connections"]["public"]["streams"] == ["btcusdt@depth@100ms"]
    assert plan2["connections"]["market"]["streams"] == ["btcusdt@aggTrade"]
    conn = BinanceFuturesWSConnector(cfg)
    st = conn.status()
    assert st["subscriptions"] == {k: v["streams"] for k, v in plan["connections"].items()}
    assert st["subscription_options"] == {"book_ticker_enabled": False, "mark_price_enabled": True}


def test_ws_reconnect_restores_subscriptions_and_records_backoff():
    cfg = stream_cfg(symbols=["BTCUSDT"], max_symbols=1, book_ticker_enabled=False)
    conn_counts = {"public": 0, "market": 0}
    events = []

    class FakeWS:
        def __init__(self, kind: str, seq: int):
            self.kind = kind
            self.seq = seq
            self.sent = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def recv(self):
            self.sent += 1
            if self.sent == 1:
                if self.kind == "public":
                    return json.dumps({"stream": "btcusdt@depth@100ms",
                                       "data": depth_frame(U=100 + self.seq, u=100 + self.seq, pu=99 + self.seq)})
                return json.dumps({"stream": "btcusdt@aggTrade",
                                   "data": trade_frame(a=self.seq)})
            if self.seq == 1:
                raise ConnectionError("simulated drop")
            await asyncio.sleep(0.05)
            return json.dumps({"result": None, "id": 1})

    class FakeConnect:
        def __init__(self, url, **kwargs):
            self.url = url

        async def __aenter__(self):
            kind = "public" if "/public/" in self.url else "market"
            conn_counts[kind] += 1
            return FakeWS(kind, conn_counts[kind])

        async def __aexit__(self, *exc):
            return False

    conn = BinanceFuturesWSConnector(
        cfg, on_event=events.append, connect_factory=lambda url, **kw: FakeConnect(url, **kw),
        rng=random.Random(3),
    )

    async def main():
        task = asyncio.create_task(conn.run())
        for _ in range(300):
            if conn_counts["public"] >= 2 and conn_counts["market"] >= 2:
                st = conn.status()["connections"]
                if (st["public"].get("subscriptions_restored", 0) >= 1
                        and st["market"].get("subscriptions_restored", 0) >= 1):
                    break
            await asyncio.sleep(0.01)
        conn.request_stop()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(main())
    st = conn.status()["connections"]
    for kind in ("public", "market"):
        assert st[kind]["attempts"] >= 2
        assert st[kind]["reconnects"] >= 1
        assert st[kind]["subscriptions_restored"] >= 1
        assert st[kind]["last_backoff_ms"] is not None and st[kind]["last_backoff_ms"] >= 10.0
        assert st[kind]["last_disconnected_at_ms"] is not None
    assert len(events) >= 4


def test_runtime_public_disconnect_invalidates_book_and_reconnect_resyncs():
    clock = FakeClock(1_700_000_000_000)
    snap_calls = {"n": 0}

    def provider(sym):
        snap_calls["n"] += 1
        if snap_calls["n"] == 1:
            return {"last_update_id": 100, "bids": [["100.0", "5"]], "asks": [["101.0", "4"]],
                    "event_ts_ms": clock.t, "time_ms": clock.t}
        return {"last_update_id": 500, "bids": [["102.0", "3"]], "asks": [["103.0", "2"]],
                "event_ts_ms": clock.t, "time_ms": clock.t}

    rt = make_runtime(provider, clock=clock)
    try:
        start_and_wait(rt)
        t = clock.t
        rt._apply_connector_status({
            "state": "CONNECTED",
            "connections": {"public": {"state": "CONNECTED"}, "market": {"state": "CONNECTED"}},
        })
        rt.submit_raw_frame("public", depth_raw(100, 101, 99, [["100.0", "6"]], [], t), t)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        assert snap_calls["n"] == 1

        # Market-route disconnect must NOT invalidate the L2 book (depth is on public).
        rt._apply_connector_status({
            "state": "DISCONNECTED",
            "connections": {"public": {"state": "CONNECTED"}, "market": {"state": "DISCONNECTED"}},
        })
        assert rt._state["BTCUSDT"]["book"].status == "VALID"

        # Public-route disconnect MUST invalidate the book immediately.
        rt._apply_connector_status({
            "state": "DISCONNECTED",
            "connections": {"public": {"state": "DISCONNECTED"}, "market": {"state": "CONNECTED"}},
        })
        assert rt._state["BTCUSDT"]["book"].status == "INVALID"
        assert rt._state["BTCUSDT"]["last_depth_reason"] == "WS_DISCONNECT"
        assert rt.symbol_snapshot("BTCUSDT")["book"]["valid"] is False

        # Public reconnect requests a fresh snapshot, stays non-VALID until bridge delta arrives.
        rt._apply_connector_status({
            "state": "CONNECTED",
            "connections": {"public": {"state": "CONNECTED"}, "market": {"state": "CONNECTED"}},
        })
        assert rt.wait_until(lambda: snap_calls["n"] == 2, 4.0)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "SYNCING", 4.0)
        assert rt._state["BTCUSDT"]["book"].is_valid() is False

        # Bridge delta for snapshot 500 restores VALID with the fresh prices.
        rt.submit_raw_frame("public", depth_raw(499, 501, 498, [["102.0", "4"]], [], t + 20), t + 20)
        assert rt.wait_until(lambda: rt._state["BTCUSDT"]["book"].status == "VALID", 4.0)
        assert rt._state["BTCUSDT"]["book"].get_best_bid() == (102.0, 4.0)
        assert rt._state["BTCUSDT"]["book"].get_best_ask() == (103.0, 2.0)
    finally:
        rt.stop()


def _healthy_stream(symbol: str = "BTCUSDT", **overrides) -> dict:
    base = {
        "symbol": symbol,
        "feed_status": "HEALTHY",
        "mode": "LIVE_PUBLIC_STREAM",
        "source": "ws_native",
        "label": "LIVE PUBLIC STREAM",
        "data_level": "L2",
        "last_event_ts_ms": 1_700_000_000_000,
        "feed_age_ms": 50,
        "reasons": [],
        "provenance": {
            "source": "ws_native",
            "venue": "BINANCE",
            "symbol": symbol,
            "data_quality": "HEALTHY",
        },
        "book_status": {"status": "VALID", "valid": True},
        "book": {
            "valid": True,
            "bids": [[100.0, 5.0], [99.0, 2.0]],
            "asks": [[101.0, 4.0], [102.0, 2.0]],
            "mid": 100.5,
            "spread_bps": 99.5,
            "last_update_id": 101,
        },
        "features": {
            "obi_5": 0.1,
            "obi_20": 0.1,
            "weighted_imbalance_20": 0.1,
            "microprice": 100.55,
            "microprice_dev_bps": 0.5,
        },
        "flow": {"cvd": 12.0, "buy_volume": 20.0, "sell_volume": 8.0, "trade_count": 5},
    }
    base.update(overrides)
    return base


def _base_snap(symbol: str = "BTCUSDT", stream: dict | None = None) -> dict:
    snap = rest_snapshot(symbol=symbol)
    if stream is not None:
        snap["stream"] = stream
    return snap


def test_agent_gate_defense_in_depth():
    cfg = {"risk": {}, "agents": {}}

    # Valid healthy live stream passes and sets ws_native provenance
    ok_feats = build_features(_base_snap(stream=_healthy_stream()), cfg)
    assert ok_feats["has_book"] is True
    assert ok_feats["dq"]["status"] == "OK"
    assert ok_feats["dq"]["source"] == "ws_native"
    assert ok_feats["book"]["source"] == "ws_native_l2"

    # Spoofed HEALTHY label with REPLAY mode / label / source is blocked
    for bad_stream, expected_flag in [
        (_healthy_stream(mode="REPLAY"), "STREAM_NOT_LIVE_REPLAY"),
        (_healthy_stream(label="REPLAY - NOT LIVE"), "STREAM_NOT_LIVE_REPLAY"),
        (_healthy_stream(source="replay"), "STREAM_NOT_LIVE_REPLAY"),
        (_healthy_stream(source="rest_snapshot"), "STREAM_NOT_LIVE"),
        (_healthy_stream(mode="SIMULATED"), "STREAM_NOT_LIVE"),
        (_healthy_stream(provenance=None), "STREAM_PROVENANCE_MISSING"),
        (_healthy_stream(provenance={"source": "ws_native", "venue": "BINANCE",
                                     "symbol": "ETHUSDT", "data_quality": "HEALTHY"}),
         "STREAM_SYMBOL_MISMATCH"),
        (_healthy_stream(book_status={"status": "INVALID", "valid": False}), "STREAM_BOOK_INVALID"),
        (_healthy_stream(book={"valid": False, "bids": [[100.0, 1.0]], "asks": [[101.0, 1.0]]}),
         "STREAM_BOOK_INVALID"),
        (_healthy_stream(book={"valid": True, "bids": [], "asks": [[101.0, 1.0]]}),
         "STREAM_BOOK_INVALID"),
    ]:
        feats = build_features(_base_snap(stream=bad_stream), cfg)
        assert feats["has_book"] is False, expected_flag
        assert feats["dq"]["status"] == "INVALID", expected_flag
        assert feats["dq"]["source"] == "stream_blocked", expected_flag
        assert "STREAM_INVALID" in feats["dq"]["flags"], expected_flag
        assert expected_flag in feats["dq"]["flags"], (expected_flag, feats["dq"]["flags"])
        assert feats["book"]["rest_fallback_not_trusted"] is True
        # Council must refuse to emit an entry signal when blocked
        run_analysis_agents(feats)
        strats = evaluate_strategies(feats)
        dec = council_decision(feats, cfg, strats)
        assert dec["side"] == "NO_TRADE" and dec["action"] == "FLAT"
        assert "DATA_QUALITY_GATE" in dec["rationale_codes"]
        assert "STREAM_INVALID" in dec["rationale_codes"]

    # DEGRADED / STALE streams block trusted book without silently falling back to REST
    deg = build_features(_base_snap(stream=_healthy_stream(feed_status="DEGRADED", reasons=["HIGH_LATENCY"])), cfg)
    assert deg["has_book"] is False and deg["dq"]["status"] == "DEGRADED"
    assert "STREAM_DEGRADED" in deg["dq"]["flags"]
    stale = build_features(_base_snap(stream=_healthy_stream(feed_status="STALE", reasons=["DEPTH_STALE"])), cfg)
    assert stale["has_book"] is False and stale["dq"]["status"] == "INVALID"
    assert "STREAM_STALE" in stale["dq"]["flags"]

    # No runtime attached -> Phase 1 REST path unchanged
    rest_only = build_features(_base_snap(stream=None), cfg)
    assert rest_only["dq"]["source"] == "rest_snapshot"
