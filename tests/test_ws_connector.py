"""WebSocket connector tests: parsing, normalization, reconnect (all mocked)."""
import asyncio
import json

import pytest

from yq.ws_connector import (BinanceFuturesWSConnector, MalformedMessage, build_stream_plan,
                             normalize_ws_message, parse_ws_frame)
from p2_helpers import stream_cfg


def depth_frame(sym="BTCUSDT", U=100, u=101, pu=99, bids=None, asks=None, E=1700000000000):
    return {"e": "depthUpdate", "E": E, "T": E - 1, "s": sym, "U": U, "u": u, "pu": pu,
            "b": bids if bids is not None else [["100.0", "5.0"]],
            "a": asks if asks is not None else [["101.0", "0"]]}


def trade_frame(sym="BTCUSDT", a=7, m=False, p="100.5", q="0.25", E=1700000000000):
    return {"e": "aggTrade", "E": E, "T": E - 1, "s": sym, "a": a, "p": p, "q": q,
            "f": 700, "l": 700, "m": m}


def mark_frame(sym="BTCUSDT", E=1700000000000):
    return {"e": "markPriceUpdate", "E": E, "s": sym, "p": "100.5", "i": "100.4", "P": "100.6",
            "r": "0.0001", "ap": "100.4", "T": E + 3600_000}


def bbo_frame(sym="BTCUSDT", E=1700000000000):
    return {"e": "bookTicker", "u": 123, "E": E, "T": E - 1, "s": sym,
            "b": "100.0", "B": "2.0", "a": "101.0", "A": "3.0"}


def test_stream_plan_two_routed_connections_lowercase_symbols():
    cfg = stream_cfg(symbols=["BTCUSDT", "ETHUSDT", "SOLUSDT"], max_symbols=2)
    plan = build_stream_plan(cfg["stream"])
    assert plan["symbols"] == ["BTCUSDT", "ETHUSDT"]
    conns = plan["connections"]
    assert set(conns) == {"public", "market"}
    assert conns["public"]["url"].startswith("wss://fstream.binance.com/public/stream?streams=")
    assert conns["market"]["url"].startswith("wss://fstream.binance.com/market/stream?streams=")
    assert conns["public"]["streams"] == ["btcusdt@depth@100ms", "btcusdt@bookTicker",
                                          "ethusdt@depth@100ms", "ethusdt@bookTicker"]
    assert conns["market"]["streams"] == ["btcusdt@aggTrade", "btcusdt@markPrice@1s",
                                          "ethusdt@aggTrade", "ethusdt@markPrice@1s"]
    # 2 connections for 2 symbols x 4 streams, never one connection per field
    assert len(conns) == 2


def test_parse_ws_frame_variants():
    stream, data = parse_ws_frame(json.dumps({"stream": "btcusdt@aggTrade", "data": trade_frame()}))
    assert stream == "btcusdt@aggTrade" and data["e"] == "aggTrade"
    stream2, data2 = parse_ws_frame(json.dumps(depth_frame()))
    assert stream2 is None and data2["e"] == "depthUpdate"
    _, ack = parse_ws_frame(json.dumps({"result": None, "id": 1}))
    assert ack["__ack__"] is True
    _, ack2 = parse_ws_frame(json.dumps({"result": 5, "id": "sub"}))
    assert ack2["__ack__"] is True
    with pytest.raises(MalformedMessage):
        parse_ws_frame("{not json")
    with pytest.raises(MalformedMessage):
        parse_ws_frame("[]")
    with pytest.raises(MalformedMessage):
        parse_ws_frame(json.dumps({"code": -1121, "msg": "Invalid symbol"}))
    with pytest.raises(MalformedMessage):
        parse_ws_frame(json.dumps({"stream": "x", "data": "not-an-object"}))
    with pytest.raises(MalformedMessage):
        parse_ws_frame(b"\xff\xfe")


def test_normalize_depth_update():
    ev = normalize_ws_message("btcusdt@depth@100ms", depth_frame(), 1700000000123)
    assert ev["event_type"] == "BOOK_DELTA" and ev["schema_version"] == "0.2.0"
    assert ev["symbol"] == "BTCUSDT" and ev["venue"] == "BINANCE" and ev["market_type"] == "PERP_USDT"
    assert ev["exchange_ts_ms"] == 1700000000000 and ev["receive_ts_ms"] == 1700000000123
    assert ev["sequence_id"] == 101 and ev["prev_sequence_id"] == 99
    p = ev["payload"]
    assert p["first_update_id"] == 100 and p["last_update_id"] == 101 and p["prev_update_id"] == 99
    assert p["bids"] == [["100.0", "5.0"]] and p["asks"] == [["101.0", "0"]]
    assert ev["data_quality"]["latency_ms"] == 123
    # malformed depth
    for bad in [{**depth_frame(), "u": 50}, {**depth_frame(), "s": ""},
                {**depth_frame(), "E": "x"}, {**depth_frame(), "b": [["bad", "1"]], "a": []},
                {**depth_frame(), "b": [], "a": []}, {**depth_frame(), "s": "BTC-USDT"}]:
        with pytest.raises(MalformedMessage):
            normalize_ws_message("x", bad, 1)


def test_normalize_aggtrade_aggressor():
    buy = normalize_ws_message("btcusdt@aggTrade", trade_frame(m=False), 1700000000010)
    assert buy["event_type"] == "TRADE" and buy["sequence_id"] == 7
    p = buy["payload"]
    assert p["aggressor"] == "BUY" and p["buyer_maker"] is False
    assert p["trade_id"] == 7 and p["agg_trade_id"] == 7
    assert p["px"] == 100.5 and p["qty"] == 0.25 and p["quote_qty"] == pytest.approx(25.125)
    assert p["first_trade_id"] == 700 and p["last_trade_id"] == 700
    assert p["aggressor_source"] == "exchange_flag"
    sell = normalize_ws_message("btcusdt@aggTrade", trade_frame(m=True), 1700000000010)
    assert sell["payload"]["aggressor"] == "SELL"
    for bad in [{k: v for k, v in trade_frame().items() if k != "m"},
                {**trade_frame(), "m": "true"}, {**trade_frame(), "p": "0"},
                {**trade_frame(), "q": "-1"}, {**trade_frame(), "a": None},
                {**trade_frame(), "p": "nan"}]:
        with pytest.raises(MalformedMessage):
            normalize_ws_message("x", bad, 1)


def test_normalize_mark_price_and_bbo():
    mk = normalize_ws_message("btcusdt@markPrice@1s", mark_frame(), 1700000000020)
    assert mk["event_type"] == "MARK_PRICE"
    p = mk["payload"]
    assert p["mark_px"] == 100.5 and p["index_px"] == 100.4 and p["funding_rate"] == 0.0001
    assert p["next_funding_ts_ms"] == 1700003600000
    bb = normalize_ws_message("btcusdt@bookTicker", bbo_frame(), 1700000000020)
    assert bb["event_type"] == "BBO" and bb["sequence_id"] == 123
    assert bb["payload"]["bid_px"] == 100.0 and bb["payload"]["bid_qty"] == 2.0
    assert bb["payload"]["ask_px"] == 101.0 and bb["payload"]["ask_qty"] == 3.0
    with pytest.raises(MalformedMessage):
        normalize_ws_message("x", {**bbo_frame(), "b": "102.0"}, 1)  # crossed
    with pytest.raises(MalformedMessage):
        normalize_ws_message("x", {**bbo_frame(), "B": "-2"}, 1)
    with pytest.raises(MalformedMessage):
        normalize_ws_message("x", {"e": "unknownEvent", "E": 1, "s": "BTCUSDT"}, 1)
    with pytest.raises(MalformedMessage):
        normalize_ws_message("x", "not-a-dict", 1)


def test_connector_ingest_counts_and_malformed_isolation():
    cfg = stream_cfg()
    events, raws, states, errors = [], [], [], []
    conn = BinanceFuturesWSConnector(cfg, on_event=events.append, on_raw=raws.append,
                                     on_state=states.append, on_error=lambda k, d: errors.append(k))
    conn.ingest_raw_frame("public", json.dumps({"stream": "btcusdt@depth@100ms", "data": depth_frame()}), 1000)
    conn.ingest_raw_frame("market", json.dumps({"stream": "btcusdt@aggTrade", "data": trade_frame()}), 1001)
    conn.ingest_raw_frame("market", "{bad json", 1002)
    conn.ingest_raw_frame("market", json.dumps({"result": None, "id": 1}), 1003)
    conn.ingest_raw_frame("market", json.dumps({"stream": "ethusdt@aggTrade", "data": trade_frame(sym="XRPUSDT")}), 1004)
    assert len(events) == 2
    assert events[0]["event_type"] == "BOOK_DELTA" and events[1]["event_type"] == "TRADE"
    assert events[1]["receive_ts_ms"] == 1001
    assert conn.messages_received == 5
    assert conn.malformed_messages == 1
    assert conn.acks_received == 1
    assert conn.unknown_symbol_messages == 1
    assert conn.events_emitted == 2
    assert "MALFORMED_MESSAGE" in errors
    assert conn.last_receive_ts_ms == 1001
    st = conn.status()
    assert st["source"] == "ws_native" and st["state"] == "STOPPED"
    assert set(st["connections"]) == {"public", "market"}


def test_connector_callback_exception_is_contained():
    cfg = stream_cfg()

    def bad_callback(_ev):
        raise RuntimeError("boom")

    conn = BinanceFuturesWSConnector(cfg, on_event=bad_callback)
    conn.ingest_raw_frame("public", json.dumps({"stream": "btcusdt@depth@100ms", "data": depth_frame()}), 1000)
    assert conn.events_emitted == 1
    assert conn.callback_errors == 1


def test_reconnect_with_exponential_backoff_mock():
    """First connect attempt fails, then the mock socket delivers frames and closes."""
    cfg = stream_cfg(symbols=["BTCUSDT"], max_symbols=1)
    attempts = {"n": 0}
    received = []
    states = []

    class FakeWS:
        def __init__(self, url):
            self.url = url
            self.sent = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def recv(self):
            self.sent += 1
            if self.sent == 1:
                if "public" in self.url:
                    return json.dumps({"stream": "btcusdt@depth@100ms", "data": depth_frame()})
                return json.dumps({"stream": "btcusdt@aggTrade", "data": trade_frame()})
            raise ConnectionError("closed by test")

    class FakeConnect:
        def __init__(self, url, **kwargs):
            self.url = url
            self.kwargs = kwargs

        async def __aenter__(self):
            attempts["n"] += 1
            if attempts["n"] <= 2:  # fail the first attempt of each connection
                raise OSError("connect failed")
            return await FakeWS(self.url).__aenter__()

        async def __aexit__(self, *exc):
            return False

    def factory(url, **kwargs):
        return FakeConnect(url, **kwargs)

    conn = BinanceFuturesWSConnector(cfg, on_event=received.append, on_state=states.append,
                                     connect_factory=factory, rng=__import__("random").Random(7))

    async def main():
        task = asyncio.create_task(conn.run())
        for _ in range(300):
            if len(received) >= 2 and conn.reconnects >= 2:
                break
            await asyncio.sleep(0.01)
        conn.request_stop()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(main())
    assert len(received) >= 2
    assert {e["event_type"] for e in received} >= {"BOOK_DELTA", "TRADE"}
    assert conn.reconnects >= 2
    assert conn.connection_errors >= 2
    assert conn.state == "STOPPED"
    assert conn.plan["connections"]["public"]["url"].endswith("btcusdt@depth@100ms/btcusdt@bookTicker")
    assert any(s["state"] == "RECONNECTING" for st in states for s in st["connections"].values())
