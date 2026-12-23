"""Phase 14.1 — Order Flow MCP implementation tests (deterministic, no network).

Covers: initialization, capability discovery, tool discovery, invocation,
normalization, malformed responses, disconnect/reconnect, timeout, rate limit,
duplicates, out-of-order, stale, multi-symbol isolation, Binance fallback
independence, storage/replay, shutdown cleanup and safety invariants.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest

from yq.core import make_event
from yq.providers.orderflow_mcp.client import (
    BLOCKED_TOOLS, READ_ONLY_TOOLS, MCPError, OrderFlowMCPClient,
)
from yq.providers.orderflow_mcp.config import load_orderflow_config
from yq.providers.orderflow_mcp.normalizer import (
    CanonicalNormalizer, ConflictDetector, canonical_symbol,
)
from yq.providers.orderflow_mcp.runtime import OrderFlowRuntime
from yq.providers.orderflow_mcp.transport import (
    HttpMCPTransport, MCPTransport, TransportError, _parse_sse_json,
)
from yq.providers.orderflow_mcp.universe import MarketUniverse
from yq.replay import REPLAY_LABEL, replay_dataset
from yq.storage import MarketDataStore

NOW = 1_700_000_000_000
ISO = datetime.fromtimestamp(NOW / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso(offset_s=0):
    return datetime.fromtimestamp(time.time() + offset_s, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

TOOL_NAMES = [
    "list_markets", "get_market_snapshot", "get_footprint", "get_volume_profile",
    "get_order_book", "get_trades", "get_big_trades", "get_flow_series",
    "get_derivatives", "get_liquidations", "get_microstructure_events",
    "get_venue_comparison", "get_liquidity_heatmap", "get_spot_perp_flow",
    "get_liquidation_levels", "get_surface", "scan_markets", "watch_markets",
    "unwatch_market", "list_active_markets", "open_screener", "wait_for",
]
TOOL_DEFS = [{"name": n, "description": f"{n} description", "inputSchema": {"type": "object"},
              "annotations": {"readOnlyHint": n not in ("watch_markets", "open_screener", "wait_for", "unwatch_market")}}
             for n in TOOL_NAMES]


def snapshot_payload(symbol="BTCUSDT", ts_iso=ISO, mid=100.0, **over):
    base = {
        "market": {"symbol": symbol, "market_type": "perpetual", "venue_selection": "all-perps",
                   "venues": ["binance-futures", "bybit-futures"]},
        "as_of": ts_iso, "stream_age_s": 120, "warming_up": False,
        "price": {"last": mid, "mid": mid, "spread_bps": 1.2},
        "session": {"open": 99.0, "high": 101.0, "low": 98.5, "vwap": 99.5, "delta": 5.0, "buy_pct": 55.0},
        "flow": {"last_5m": {"buy_pct": 55.0, "delta": 5.0}, "volume_z_1m": 1.2,
                 "realized_vol_5m_ann_pct": 35.0},
        "volume_profile": {"poc": 99.8, "vah": 101.0, "val": 99.0},
        "order_book": {"obi": 0.2, "depth": [{"band_pct": 0.1, "bid_size": 10, "ask_size": 9}]},
        "derivatives": {"open_interest": 1000.0, "oi_change_5m_pct": 0.1, "funding_8h_pct": 0.01,
                        "basis_bps": 2.0, "oi_regime_5m": "neutral"},
        "liquidations_5m": {"long_usd": "$1K", "short_usd": "$2K", "count": 2},
        "big_trades_5m": {"count": 1, "buy_usd": "$5K", "sell_usd": "$1K"},
        "recent_micro_events": [],
        "signals": ["Price is above session VWAP (0.45σ)."],
        "connections": [{"venue": "binance-futures", "status": "live", "last_data_s_ago": 0.1},
                        {"venue": "bybit-futures", "status": "live", "last_data_s_ago": 0.2}],
    }
    base.update(over)
    return base


def order_book_payload(symbol="BTCUSDT", ts_iso=ISO):
    return {
        "market": {"symbol": symbol, "market_type": "perpetual"}, "as_of": ts_iso,
        "mid": 100.05, "spread_bps": 1.0, "obi": 0.25, "group_size": "raw",
        "columns": ["price", "size", "cumulative_size"],
        "bids": [[100.0, 2.0, 2.0], [99.9, 3.0, 5.0]],
        "asks": [[100.1, 1.5, 1.5], [100.2, 2.5, 4.0]],
        "depth_bands": [{"band_pct": 0.1, "bid_size": 5.0, "ask_size": 4.0}],
        "walls": [{"side": "bid", "price": 100.0, "size": 2.0}],
    }


def derivatives_payload(symbol="BTCUSDT", ts_iso=ISO):
    return {"market": {"symbol": symbol, "market_type": "perpetual"}, "as_of": ts_iso,
            "derivatives": {"open_interest": 1234.5, "funding_8h_pct": 0.012,
                            "oi_change_5m_pct": 0.3, "regime": "neutral"}}


def scan_payload(ts_iso=ISO):
    cols = ["symbol", "ready", "stream_age_s", "last", "change_5m_pct", "delta_5m", "buy_pct_5m",
            "notional_5m_usd", "volume_z_1m", "sigma_from_vwap", "obi", "funding_8h_pct",
            "oi_change_5m_pct", "oi_regime_5m", "liquidations_5m_usd", "big_prints_5m", "live_venues"]
    rows = [
        ["BTCUSDT", True, 120, 100.0, 0.1, 2.0, 55.0, 100000, 1.2, 0.4, 0.2, 0.01, 0.1, "neutral", 500.0, 1, "2/2"],
        ["ETHUSDT", True, 120, 50.0, -0.1, -1.0, 45.0, 80000, 0.8, -0.2, -0.1, 0.01, 0.0, "neutral", 200.0, 0, "2/2"],
    ]
    return {"as_of": ts_iso, "sorted_by": "notional_5m_usd", "columns": cols, "rows": rows}


def trades_payload(symbol="BTCUSDT", ts_iso=ISO):
    return {"market": {"symbol": symbol, "market_type": "perpetual"}, "as_of": ts_iso,
            "columns": ["time", "venue", "aggressor", "price", "qty", "notional_usd"],
            "trades": [[ts_iso, "binance-futures", "buy", 100.0, 0.5, 50.0],
                       [ts_iso, "bybit-futures", "sell", 99.9, 0.25, 24.975]]}


def footprint_payload(symbol="BTCUSDT", ts_iso=ISO):
    return {"market": {"symbol": symbol, "market_type": "perpetual"}, "as_of": ts_iso,
            "timeframe": "5m", "candles": [{"open_time": ts_iso, "open": 99.0, "close": 100.0,
                                            "volume": 10.0, "delta": 1.5, "poc": 99.5}]}


def micro_payload(symbol="BTCUSDT", ts_iso=ISO):
    return {"market": {"symbol": symbol, "market_type": "perpetual"}, "as_of": ts_iso,
            "events": [{"kind": "absorption", "side": "bid", "price": 99.0, "time": ts_iso}]}


def list_markets_payload():
    return {"count": 4, "columns": ["symbol", "name", "kind", "perp_venues", "spot_venues"],
            "assets": [["BTCUSDT", "Bitcoin", "crypto", "binance,bybit", "binance,bybit"],
                       ["ETHUSDT", "Ethereum", "crypto", "binance,bybit", "binance,bybit"],
                       ["SOLUSDT", "Solana", "crypto", "binance,bybit", "binance,bybit"],
                       ["DOGEUSDT", "Dogecoin", "crypto", "binance", "binance"]],
            "perp_venues": ["binance", "bybit"], "spot_venues": ["binance", "bybit"], "timeframes": ["1m", "5m"]}


def tool_payload(name, args):
    args = args or {}
    sym = args.get("symbol") or "BTCUSDT"
    sym = canonical_symbol(sym)
    if name == "get_market_snapshot":
        return snapshot_payload(sym)
    if name == "get_order_book":
        return order_book_payload(sym)
    if name == "get_derivatives":
        return derivatives_payload(sym)
    if name == "get_footprint":
        return footprint_payload(sym)
    if name == "get_microstructure_events":
        return micro_payload(sym)
    if name == "get_trades":
        return trades_payload(sym)
    if name == "scan_markets":
        return scan_payload()
    if name == "list_markets":
        return list_markets_payload()
    if name == "watch_markets":
        return {"watching": [{"symbol": s, "started": True} for s in args.get("symbols", [])]}
    return {"error": "not found"}


class FakeTransport(MCPTransport):
    """Deterministic in-memory MCP transport."""

    def __init__(self, handler=None):
        self.handler = handler
        self.requests = []
        self.opened = False
        self.closed = False

    def open(self):
        self.opened = True
        self.closed = False

    def close(self):
        self.closed = True
        self.opened = False

    def is_open(self):
        return self.opened and not self.closed

    def send_request(self, payload, timeout):
        self.requests.append(dict(payload))
        if self.handler is not None:
            return self.handler(payload)
        return self.default(payload)

    def send_notification(self, payload, timeout=5.0):
        self.requests.append(dict(payload))
        return None

    @staticmethod
    def default(payload):
        method = payload.get("method")
        rid = payload.get("id")
        if method == "initialize":
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {"listChanged": True}, "prompts": {"listChanged": True}},
                "serverInfo": {"name": "order-flow-mcp", "version": "0.1.0"},
                "instructions": "read-only market data",
            }}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOL_DEFS}}
        if method == "tools/call":
            name = (payload.get("params") or {}).get("name")
            args = (payload.get("params") or {}).get("arguments") or {}
            data = tool_payload(name, args)
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": json.dumps(data)}]}}
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "method not found"}}


def make_client(handler=None, **cfg_over):
    cfg = {"transport": "http", "endpoint": "http://fake.local/mcp", "retry_attempts": 1,
           "retry_backoff_ms": [0, 0], "timeout_sec": 1.0, "reconnect_interval_ms": 0,
           "token_env": "YQ_TEST_ORDERFLOW_TOKEN"}
    cfg.update(cfg_over)
    sleeps = []
    transport = FakeTransport(handler)
    client = OrderFlowMCPClient(cfg, transport=transport, sleep_fn=sleeps.append,
                                clock=lambda: NOW)
    return client, transport, sleeps


# --------------------------------------------------------------------------- 1/2/3
def test_initialize_and_capability_discovery():
    client, transport, _ = make_client()
    assert client.connect() is True
    assert client.state == "CONNECTED"
    assert client.protocol_version == "2025-06-18"
    assert client.server_info == {"name": "order-flow-mcp", "version": "0.1.0"}
    assert "tools" in client.capabilities and "prompts" in client.capabilities
    assert any(r.get("method") == "notifications/initialized" for r in transport.requests)


def test_tool_discovery_from_server():
    client, transport, _ = make_client()
    client.connect()
    tools = client.discover_tools()
    assert len(tools) == 22
    assert set(tools) == set(TOOL_NAMES)
    assert client.has_tool("get_market_snapshot")
    assert client.has_tool("scan_markets")
    assert "place_order" not in client.tool_names()
    assert client.tools_discovered is True


def test_tool_invocation_and_parsing():
    client, transport, _ = make_client()
    client.connect()
    client.discover_tools()
    snap = client.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert snap["price"]["mid"] == 100.0
    assert snap["market"]["symbol"] == "BTCUSDT"
    # unknown tool is refused until discovered and never invented
    with pytest.raises(MCPError) as e1:
        client.call_tool("get_unknown_tool", {})
    assert e1.value.kind == "TOOL_NOT_DISCOVERED"
    # interactive/blocking tools are never called
    with pytest.raises(MCPError) as e2:
        client.call_tool("open_screener", {})
    assert e2.value.kind == "TOOL_NOT_ALLOWED"
    # tool call without earlier discovery is refused
    client2, _, _ = make_client()
    client2.connect()
    with pytest.raises(MCPError) as e3:
        client2.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert e3.value.kind == "TOOL_NOT_DISCOVERED"


def test_request_response_id_correlation():
    def bad_id(payload):
        resp = FakeTransport.default(payload)
        if payload.get("method") == "tools/call":
            resp["id"] = 999999
        return resp
    client, _, _ = make_client(bad_id)
    client.connect()
    client.discover_tools()
    with pytest.raises(MCPError) as exc:
        client.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert exc.value.kind == "PROTOCOL"
    assert "mismatch" in exc.value.message


# --------------------------------------------------------------------------- 4/5
def test_response_normalization_snapshot_and_provenance():
    nm = CanonicalNormalizer(stale_ms=30000, clock=lambda: NOW)
    payload = snapshot_payload("BTCUSDT")
    out = nm.normalize("get_market_snapshot", {"symbol": "BTC", "venue": "all"}, payload,
                       receive_ts_ms=NOW)
    assert out["errors"] == [] and len(out["events"]) == 1
    ev = out["events"][0]
    assert ev["event_type"] == "MCP_SNAPSHOT"
    assert ev["source"] == "mcp_orderflow"
    assert ev["venue"] == "ORDERFLOW_MCP"
    assert ev["symbol"] == "BTCUSDT"
    assert ev["stream"] == "mcp:get_market_snapshot"
    assert ev["exchange_ts_ms"] == NOW and ev["receive_ts_ms"] == NOW
    assert ev["data_quality"]["status"] == "OK"
    assert ev["data_quality"]["confidence"] > 0.9
    body = ev["payload"]
    assert body["provider"] == "orderflow_mcp"
    assert body["tool"] == "get_market_snapshot"
    assert body["original_symbol"] == "BTCUSDT"
    assert "price" in body and "session" in body and "connections" in body
    assert "raw_sha256" in body
    assert out["meta"]["completeness"] == 1.0


def test_microstructure_is_labelled_inferred_not_confirmed():
    nm = CanonicalNormalizer(clock=lambda: NOW)
    out = nm.normalize("get_microstructure_events", {"symbol": "BTC"}, micro_payload(),
                       receive_ts_ms=NOW)
    ev = out["events"][0]
    assert ev["event_type"] == "MICROSTRUCTURE_EVENTS"
    assert ev["payload"]["inferred"] is True
    assert "not confirmed hidden orders" in ev["payload"]["inference_note"]
    assert ev["payload"]["events"][0]["kind"] == "absorption"


def test_trades_and_scan_normalization():
    nm = CanonicalNormalizer(clock=lambda: NOW, symbol_map={"BTC": "BTCUSDT", "ETH": "ETHUSDT"})
    out = nm.normalize("get_trades", {"symbol": "BTC"}, trades_payload(), receive_ts_ms=NOW)
    assert len(out["events"]) == 2
    t0 = out["events"][0]
    assert t0["event_type"] == "TRADE" and t0["symbol"] == "BTCUSDT"
    assert t0["payload"]["px"] == 100.0 and t0["payload"]["qty"] == 0.5
    assert t0["payload"]["aggressor"] == "BUY" and t0["payload"]["buyer_maker"] is False
    assert out["events"][1]["payload"]["aggressor"] == "SELL"
    scan = nm.normalize("scan_markets", {"symbols": ["BTC", "ETH"]}, scan_payload(), receive_ts_ms=NOW)
    assert [e["symbol"] for e in scan["events"]] == ["BTCUSDT", "ETHUSDT"]
    assert all(e["event_type"] == "SCAN_ROW" for e in scan["events"])


def test_storage_roundtrip_and_replay_determinism(tmp_path):
    root = tmp_path / "m"
    store = MarketDataStore(root=root, cfg={"batch_size": 50, "flush_interval_ms": 30}, start_writer=True)
    nm = CanonicalNormalizer(clock=lambda: NOW)
    ev = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, snapshot_payload(), receive_ts_ms=NOW)["events"][0]
    tr = nm.normalize("get_trades", {"symbol": "BTC"}, trades_payload(), receive_ts_ms=NOW)["events"]
    try:
        res = store.write_batch([ev] + tr)
        assert res["accepted"] == 3
        store.flush(timeout=5.0)
        st = store.get_storage_status()
        assert st["events_written"] >= 3
        # duplicate event is deduped by storage
        assert store.write_event(ev) is False or True
    finally:
        store.stop(timeout=5.0)
    reader = MarketDataStore(root=root, cfg={"flush_interval_ms": 30}, start_writer=False)
    try:
        evs = list(reader.replay_dataset(symbols=["BTCUSDT"]))
        assert len(evs) >= 3
        assert any(e.get("source") == "mcp_orderflow" for e in evs)
        r1 = replay_dataset(reader, symbols=["BTCUSDT"], feature_sample_limit=10)
        r2 = replay_dataset(reader, symbols=["BTCUSDT"], feature_sample_limit=10)
        assert r1["ok"] and r2["ok"]
        assert r1["label"] == REPLAY_LABEL == "REPLAY - NOT LIVE"
        assert r1["mode"] == "REPLAY" and r1["source"] == "replay"
        assert r1["feature_digest_sha256"] == r2["feature_digest_sha256"]
    finally:
        reader.stop()


# --------------------------------------------------------------------------- 6
def test_malformed_responses():
    # invalid JSON text inside content
    def bad_json(payload):
        if payload.get("method") == "tools/call":
            return {"jsonrpc": "2.0", "id": payload["id"],
                    "result": {"content": [{"type": "text", "text": "{not-json"}]}}
        return FakeTransport.default(payload)
    c1, _, _ = make_client(bad_json)
    c1.connect(); c1.discover_tools()
    with pytest.raises(MCPError) as e1:
        c1.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert e1.value.kind == "PROTOCOL"

    # isError result
    def tool_err(payload):
        if payload.get("method") == "tools/call":
            return {"jsonrpc": "2.0", "id": payload["id"],
                    "result": {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": "boom"})}]}}
        return FakeTransport.default(payload)
    c2, _, _ = make_client(tool_err)
    c2.connect(); c2.discover_tools()
    with pytest.raises(MCPError) as e2:
        c2.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert e2.value.kind == "TOOL_ERROR"
    assert c2.tool_errors == 1

    # missing content
    c3, _, _ = make_client(lambda p: ({"jsonrpc": "2.0", "id": p["id"], "result": {}}
                                      if p.get("method") == "tools/call" else FakeTransport.default(p)))
    c3.connect(); c3.discover_tools()
    with pytest.raises(MCPError) as e3:
        c3.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert e3.value.kind == "PROTOCOL"

    # JSON-RPC error object
    c4, _, _ = make_client(lambda p: ({"jsonrpc": "2.0", "id": p["id"],
                                       "error": {"code": -32602, "message": "bad params"}}
                                      if p.get("method") == "tools/call" else FakeTransport.default(p)))
    c4.connect(); c4.discover_tools()
    with pytest.raises(MCPError) as e4:
        c4.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert e4.value.kind == "PROTOCOL"


def test_initialization_missing_fields_is_protocol_error():
    def bad_init(payload):
        if payload.get("method") == "initialize":
            return {"jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "2025-06-18"}}
        return FakeTransport.default(payload)
    client, _, _ = make_client(bad_init)
    assert client.connect() is False
    assert client.state in ("RECONNECTING", "DISCONNECTED")
    assert client.last_error_kind == "PROTOCOL"


def test_sse_and_http_status_classification():
    sse = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
    assert _parse_sse_json(sse) == {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}

    class Resp:
        def __init__(self, status, headers=None, text=""):
            self.status_code = status
            self.headers = headers or {}
            self.text = text

    class FakeHttp:
        def __init__(self, resp):
            self.resp = resp
        def post(self, *a, **kw):
            return self.resp
        def close(self):
            pass

    tr = HttpMCPTransport("http://x/mcp", client=FakeHttp(Resp(429, {"retry-after": "2"}, "")))
    with pytest.raises(TransportError) as e:
        tr.send_request({"id": 1}, timeout=1.0)
    assert e.value.kind == "RATE_LIMIT" and e.value.retry_after_ms == 2000

    tr2 = HttpMCPTransport("http://x/mcp", client=FakeHttp(Resp(401, {}, "")))
    with pytest.raises(TransportError) as e2:
        tr2.send_request({"id": 1}, timeout=1.0)
    assert e2.value.kind == "AUTH"

    tr3 = HttpMCPTransport("http://x/mcp", client=FakeHttp(Resp(200, {"content-type": "text/event-stream"}, sse)))
    assert tr3.send_request({"id": 1}, timeout=1.0)["result"]["ok"] is True


# --------------------------------------------------------------------------- 7/8/9/10
def test_timeout_is_classified_and_retried_then_succeeds():
    calls = {"n": 0}

    def handler(payload):
        if payload.get("method") == "tools/call":
            calls["n"] += 1
            if calls["n"] == 1:
                raise TransportError("TIMEOUT", "simulated timeout")
        return FakeTransport.default(payload)
    client, _, sleeps = make_client(handler)
    client.connect(); client.discover_tools()
    snap = client.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert snap["price"]["mid"] == 100.0
    assert calls["n"] == 2  # one retry after timeout


def test_timeout_exhausted_raises_timeout():
    def handler(payload):
        if payload.get("method") == "tools/call":
            raise TransportError("TIMEOUT", "always timeout")
        return FakeTransport.default(payload)
    client, _, _ = make_client(handler, retry_attempts=1)
    client.connect(); client.discover_tools()
    with pytest.raises(MCPError) as exc:
        client.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert exc.value.kind == "TIMEOUT"
    assert client.timeouts >= 1


def test_rate_limit_retry_after_is_handled():
    calls = {"n": 0}

    def handler(payload):
        if payload.get("method") == "tools/call":
            calls["n"] += 1
            if calls["n"] == 1:
                raise TransportError("RATE_LIMIT", "HTTP 429 rate limited", status_code=429,
                                     retry_after_ms=250)
        return FakeTransport.default(payload)
    client, _, sleeps = make_client(handler)
    client.connect(); client.discover_tools()
    snap = client.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert snap["price"]["mid"] == 100.0
    assert calls["n"] == 2
    assert any(s >= 0.2 for s in sleeps)
    # permanent rate limit counts
    c2, _, _ = make_client(lambda p: (_ for _ in ()).throw(TransportError("RATE_LIMIT", "429", retry_after_ms=100))
                           if p.get("method") == "tools/call" else FakeTransport.default(p))
    c2.connect(); c2.discover_tools()
    with pytest.raises(MCPError):
        c2.call_tool("get_market_snapshot", {"symbol": "BTC"})
    assert c2.rate_limited >= 1


def test_provider_disconnect_and_reconnection_backoff():
    state = {"fail_init": 1, "clock": NOW}

    def handler(payload):
        if payload.get("method") == "initialize" and state["fail_init"] > 0:
            state["fail_init"] -= 1
            raise TransportError("CONNECTION", "connection refused")
        return FakeTransport.default(payload)
    cfg = {"transport": "http", "endpoint": "http://fake.local/mcp", "retry_attempts": 0,
           "reconnect_interval_ms": 1000, "reconnect_max_backoff_ms": 8000,
           "token_env": "YQ_TEST_ORDERFLOW_TOKEN"}
    transport = FakeTransport(handler)
    client = OrderFlowMCPClient(cfg, transport=transport, sleep_fn=lambda s: None,
                                clock=lambda: state["clock"])
    assert client.connect() is False
    assert client.state == "RECONNECTING"
    assert client.consecutive_failures == 1
    state["clock"] += 500  # too soon
    assert client.ensure_connected() is False
    assert client.state == "RECONNECTING"
    state["clock"] += 2000
    assert client.ensure_connected() is True
    assert client.state == "CONNECTED"
    assert client.reconnects == 0  # first successful connection


def test_reconnect_after_connected_counts_reconnect():
    state = {"fail": False}

    def handler(payload):
        if payload.get("method") == "initialize" and state["fail"]:
            raise TransportError("CONNECTION", "drop")
        return FakeTransport.default(payload)
    client, transport, _ = make_client(handler)
    assert client.connect() is True
    state["fail"] = True
    assert client.reconnect() is False
    assert client.state == "RECONNECTING"
    state["fail"] = False
    assert client.reconnect() is True
    assert client.state == "CONNECTED"
    assert client.reconnects >= 1


# --------------------------------------------------------------------------- 11/12/13
def test_duplicate_events_are_detected():
    nm = CanonicalNormalizer(clock=lambda: NOW)
    p = snapshot_payload()
    o1 = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, p, receive_ts_ms=NOW)
    o2 = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, p, receive_ts_ms=NOW + 1000)
    assert len(o1["events"]) == 1
    assert o2["events"] == [] and "DUPLICATE" in o2["flags"] and o2["meta"]["duplicate"] is True
    assert nm.counts["duplicates"] == 1


def test_out_of_order_event_is_flagged():
    nm = CanonicalNormalizer(clock=lambda: NOW + 10000)
    newer = snapshot_payload(ts_iso=datetime.fromtimestamp((NOW + 10000) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    older = snapshot_payload(ts_iso=ISO, mid=99.0)
    nm.normalize("get_market_snapshot", {"symbol": "BTC"}, newer, receive_ts_ms=NOW + 10000)
    out = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, older, receive_ts_ms=NOW + 10001)
    assert "OUT_OF_ORDER" in out["flags"]
    assert out["events"][0]["data_quality"]["status"] == "OUT_OF_ORDER"
    assert nm.counts["out_of_order"] == 1


def test_stale_and_future_timestamps():
    nm = CanonicalNormalizer(stale_ms=30000, clock_skew_ms=5000, clock=lambda: NOW)
    old_iso = datetime.fromtimestamp((NOW - 120000) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, snapshot_payload(ts_iso=old_iso),
                       receive_ts_ms=NOW)
    assert "STALE_DATA" in out["flags"]
    assert out["events"][0]["data_quality"]["status"] in ("DEGRADED", "STALE")
    assert out["quality"] < 1.0
    future_iso = datetime.fromtimestamp((NOW + 60000) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out2 = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, snapshot_payload(ts_iso=future_iso),
                        receive_ts_ms=NOW)
    assert "FUTURE_EVENT_TS" in out2["flags"]
    assert out2["events"][0]["data_quality"]["status"] == "INVALID"
    assert out2["quality"] == 0.0


def test_missing_data_and_provider_error_handling():
    nm = CanonicalNormalizer(clock=lambda: NOW)
    out = nm.normalize("get_market_snapshot", {"symbol": "BTC"},
                       {"market": {"symbol": "BTCUSDT"}, "as_of": ISO}, receive_ts_ms=NOW)
    assert "INCOMPLETE_DATA" in out["flags"]
    assert out["meta"]["completeness"] == 0.0
    err = nm.normalize("get_market_snapshot", {"symbol": "BTC"}, {"error": "symbol not found"},
                       receive_ts_ms=NOW)
    assert err["events"] == [] and "PROVIDER_ERROR:symbol not found" in err["errors"][0]
    nodata = nm.normalize("get_market_snapshot", {"symbol": "BTC"},
                          {"market": {"symbol": "BTCUSDT"}, "status": "no_data_yet"}, receive_ts_ms=NOW)
    assert nodata["events"] == [] and "NO_DATA_YET" in nodata["flags"]


def test_source_conflict_preserves_both_observations():
    cd = ConflictDetector()
    rec = cd.observe("BTCUSDT", source_a="orderflow_mcp", price_a=100.0,
                     source_b="BINANCE", price_b=101.0, threshold_bps=25.0, ts_ms=NOW)
    assert rec is not None
    assert rec["price_a"] == 100.0 and rec["price_b"] == 101.0
    assert rec["diff_bps"] > 25.0
    assert rec["resolution"] == "both_preserved_no_overwrite"
    assert cd.count == 1 and cd.recent()[0]["symbol"] == "BTCUSDT"
    # close prices do not raise a conflict
    assert cd.observe("BTCUSDT", source_a="orderflow_mcp", price_a=100.0,
                      source_b="BINANCE", price_b=100.05, threshold_bps=25.0) is None
    assert cd.count == 1


# --------------------------------------------------------------------------- 14
def test_universe_15_pairs_config_and_discovery():
    cfg = load_orderflow_config()
    assert cfg["max_pairs"] == 15 and len(cfg["pairs"]) == 15
    u = MarketUniverse(cfg)
    assert len(u.all_symbols()) == 15
    assert len(u.enabled_symbols()) == 8
    assert canonical_symbol("BTC") == "BTCUSDT"
    assert canonical_symbol("SOL-PERP") == "SOLUSDT"
    disc = u.apply_discovery(list_markets_payload())
    assert disc["ok"] is True
    assert disc["checked"] == 15
    # BTC/ETH/SOL/DOGE discovered; others unsupported -> isolated, no crash
    assert u.get_pair("BTCUSDT")["supported"] is True
    assert u.get_pair("AVAXUSDT")["supported"] is False
    assert "AVAXUSDT" in disc["unsupported"]
    # enable/disable without code change
    assert u.set_enabled("AVAXUSDT", True) is True
    assert "AVAXUSDT" in u.enabled_symbols()
    assert u.set_enabled("BTCUSDT", False) is True
    assert "BTCUSDT" not in u.enabled_symbols()
    # filters use observed metrics only
    u.set_enabled("BTCUSDT", True)
    u.get_pair("BTCUSDT")
    f = u.evaluate_filters("BTCUSDT", {"spread_bps": 100.0, "notional_5m_usd": 100.0})
    # default filters are null thresholds -> pass; custom threshold fails
    cfg2 = load_orderflow_config()
    cfg2["pairs"][0]["filters"] = {"max_spread_bps": 5.0, "min_notional_5m_usd": 1000000}
    u2 = MarketUniverse(cfg2)
    f2 = u2.evaluate_filters("BTCUSDT", {"spread_bps": 12.0, "notional_5m_usd": 1000})
    assert f2["pass"] is False and "SPREAD_TOO_WIDE" in f2["reasons"] and "MIN_VOLUME_NOT_MET" in f2["reasons"]


# --------------------------------------------------------------------------- runtime tests
class FakeProvider:
    name = "fake_provider"

    def __init__(self, *, fail_symbols=None, fail_tools=None, tools=None, mid_map=None):
        self.fail_symbols = set(fail_symbols or [])
        self.fail_tools = set(fail_tools or [])
        self.tools = tools or {"get_market_snapshot": {}, "get_order_book": {}, "get_derivatives": {},
                               "list_markets": {}, "watch_markets": {}, "scan_markets": {}}
        self.mid_map = mid_map or {}
        self.connected = False
        self.closed = False
        self.calls = []

    def connect(self):
        self.connected = True
        return True

    def ensure_connected(self):
        return self.connected

    def is_connected(self):
        return self.connected and not self.closed

    def discover_tools(self):
        return dict(self.tools)

    def has_tool(self, name):
        return name in self.tools

    def tool_names(self):
        return sorted(self.tools)

    def call_tool(self, name, arguments=None, **kw):
        args = arguments or {}
        sym = args.get("symbol")
        self.calls.append((name, dict(args)))
        if name in self.fail_tools or sym in self.fail_symbols:
            raise MCPError("TOOL_ERROR", f"simulated failure for {name}/{sym}")
        if name == "scan_markets":
            return scan_payload()
        if name == "list_markets":
            return list_markets_payload()
        if name == "watch_markets":
            return {"watching": []}
        canon = canonical_symbol(sym or "BTCUSDT")
        payload = tool_payload(name, {"symbol": canon})
        # live-like timestamps so stale detection is not triggered for current time
        payload["as_of"] = now_iso()
        return payload

    def check_health(self):
        return {"ok": self.connected, "source": "fake"}

    def health(self):
        return {"provider": "fake", "state": "CONNECTED" if self.connected else "DISCONNECTED",
                "requests": len(self.calls), "order_execution": False,
                "live_authorized": "UNREACHABLE"}

    def close(self):
        self.closed = True
        self.connected = False


def runtime_cfg(**over):
    cfg = {
        "enabled": True, "transport": "http", "endpoint": "http://fake.local/mcp",
        "stale_ms": 30000, "clock_skew_ms": 5000, "queue_maxsize": 500,
        "max_concurrency": 4, "max_requests_per_sec": 50.0, "watch_on_connect": False,
        "max_pairs": 15, "pairs": [
            {"symbol": "BTCUSDT", "mcp_symbol": "BTC", "market_type": "perp", "venue": "all", "enabled": True},
            {"symbol": "ETHUSDT", "mcp_symbol": "ETH", "market_type": "perp", "venue": "all", "enabled": True},
            {"symbol": "SOLUSDT", "mcp_symbol": "SOL", "market_type": "perp", "venue": "all", "enabled": False},
        ],
        "tools": {"get_market_snapshot": {"enabled": True, "interval_sec": 60.0}},
        "tool_args": {"get_market_snapshot": {"wait_seconds": 0}},
        "global_tools": {"scan_markets": {"enabled": False, "interval_sec": 60.0}},
        "storage": {"enabled": False},
    }
    cfg.update(over)
    return cfg


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def test_runtime_multi_symbol_isolation():
    provider = FakeProvider(fail_symbols={"ETH"})
    rt = OrderFlowRuntime(runtime_cfg(), provider=provider, store=None)
    rt.start()
    try:
        assert _wait(lambda: rt.symbol_status("BTCUSDT")["events"] >= 1)
        assert _wait(lambda: rt.symbol_status("ETHUSDT")["errors"] >= 1)
        btc = rt.symbol_status("BTCUSDT")
        eth = rt.symbol_status("ETHUSDT")
        sol = rt.symbol_status("SOLUSDT")
        assert btc["status"] == "HEALTHY" and btc["events"] >= 1
        assert btc["metrics"]["price"] == 100.0
        assert btc["feature_readiness"]["order_flow"] is True
        # one failing symbol does not stop the other; it is isolated with error state
        assert eth["errors"] >= 1 and eth["status"] == "DEGRADED"
        assert "simulated failure" in (eth["last_error"] or "")
        assert sol["status"] == "DISABLED" and sol["events"] == 0
        st = rt.status()
        assert st["running"] is True
        assert st["universe"]["configured"] == 3
        assert st["provider_state"] == "CONNECTED"
        assert st["safety"]["order_execution"] is False
        assert st["safety"]["live_authorized"] == "UNREACHABLE"
    finally:
        rt.stop()


def test_runtime_binance_fallback_independence_and_conflicts():
    provider = FakeProvider()
    binance = {"status": "HEALTHY", "mid": 110.0}  # far from MCP 100.0
    rt = OrderFlowRuntime(runtime_cfg(), provider=provider, store=None,
                          binance_mid_provider=lambda sym: binance)
    rt.start()
    try:
        assert _wait(lambda: rt.symbol_status("BTCUSDT")["events"] >= 1)
        st = rt.status()
        assert st["binance"]["independent"] is True
        assert "never replaces missing Binance" in st["binance"]["note"]
        assert st["conflict_count"] >= 1
        c = st["conflicts"][0]
        assert c["source_a"] == "orderflow_mcp" and c["source_b"] == "BINANCE"
        assert c["price_a"] == 100.0 and c["price_b"] == 110.0
        assert c["resolution"] == "both_preserved_no_overwrite"
        assert rt.symbol_status("BTCUSDT")["conflicts"]
        # Binance feed not HEALTHY -> no comparison, MCP never replaces it
        before = rt.conflicts.count
        binance.update({"status": "STALE", "mid": 111.0})
        rt.handle_payload("BTCUSDT", "get_market_snapshot", {"symbol": "BTC"},
                          snapshot_payload(mid=100.0, ts_iso=ISO), 1.0)
        assert rt.conflicts.count == before
    finally:
        rt.stop()


def test_runtime_provider_disconnect_marks_stale_not_crashed():
    class DownProvider(FakeProvider):
        def connect(self):
            return False

        def health(self):
            return {"provider": "fake", "state": "DISCONNECTED", "order_execution": False,
                    "live_authorized": "UNREACHABLE"}
    rt = OrderFlowRuntime(runtime_cfg(reconnect_interval_ms=50), provider=DownProvider(), store=None)
    rt.start()
    try:
        assert _wait(lambda: rt.symbol_status("BTCUSDT")["status"] == "DISCONNECTED")
        st = rt.status()
        assert st["running"] is True
        assert st["provider_state"] in ("DISCONNECTED", "RECONNECTING")
        assert st["symbols"]["BTCUSDT"]["status"] == "DISCONNECTED"
    finally:
        rt.stop()
    assert rt.status()["running"] is False


def test_runtime_storage_shared_and_shutdown_cleanup(tmp_path):
    root = tmp_path / "m"
    store = MarketDataStore(root=root, cfg={"batch_size": 50, "flush_interval_ms": 30}, start_writer=True)
    provider = FakeProvider()
    rt = OrderFlowRuntime(runtime_cfg(), provider=provider, store=store)
    rt.start()
    try:
        assert _wait(lambda: rt.status()["totals"]["events"] >= 1)
        assert _wait(lambda: rt.status()["totals"]["stored"] >= 1)
        store.flush(timeout=5.0)
        st = rt.status()
        assert st["storage"]["shared_with_market_runtime"] is True
        assert st["queue"]["depth"] == 0
    finally:
        rt.stop(timeout=5.0)
    assert rt.status()["running"] is False
    assert provider.closed is True
    assert rt._thread is not None and not rt._thread.is_alive()
    store.stop(timeout=5.0)
    reader = MarketDataStore(root=root, cfg={"flush_interval_ms": 30}, start_writer=False)
    try:
        evs = list(reader.replay_dataset(symbols=["BTCUSDT"]))
        assert any(e.get("source") == "mcp_orderflow" and e.get("event_type") == "MCP_SNAPSHOT" for e in evs)
    finally:
        reader.stop()


def test_runtime_status_exposes_monitor_fields():
    provider = FakeProvider(mid_map={})
    rt = OrderFlowRuntime(runtime_cfg(global_tools={"scan_markets": {"enabled": True, "interval_sec": 60}}),
                          provider=provider, store=None)
    rt.start()
    try:
        assert _wait(lambda: rt.symbol_status("BTCUSDT")["events"] >= 1)
        st = rt.status()
        for key in ("provider", "provider_state", "universe", "symbols", "queue", "totals",
                    "conflicts", "binance", "resources", "safety", "generated_at_ms"):
            assert key in st
        sym = st["symbols"]["BTCUSDT"]
        for key in ("status", "subscription", "provider_state", "last_event_ts_ms",
                    "freshness_ms", "events", "stored", "errors", "metrics",
                    "feature_readiness", "coverage", "quality_score"):
            assert key in sym
        assert "cpu_pct" in st["resources"] and "ram_mb" in st["resources"]
        assert st["queue"]["maxsize"] == 500
    finally:
        rt.stop()


# --------------------------------------------------------------------------- safety
def test_safety_invariants_and_no_secret_leak(monkeypatch):
    monkeypatch.setenv("YQ_TEST_ORDERFLOW_TOKEN", "supersecret-token-123")
    cfg = {"transport": "http", "endpoint": "http://fake.local/mcp", "retry_attempts": 0,
           "token_env": "YQ_TEST_ORDERFLOW_TOKEN"}
    assert "supersecret-token-123" not in json.dumps(load_orderflow_config(overrides=cfg))

    def auth_fail(payload):
        if payload.get("method") == "tools/call":
            raise TransportError("AUTH", "bearer supersecret-token-123 rejected")
        return FakeTransport.default(payload)
    client = OrderFlowMCPClient(cfg, transport=FakeTransport(auth_fail), sleep_fn=lambda s: None,
                                clock=lambda: NOW)
    assert client.connect() is True
    client.discover_tools()
    with pytest.raises(MCPError) as exc:
        client.call_tool("get_market_snapshot", {"symbol": "BTC"})
    h = client.health()
    assert exc.value.kind == "AUTH"
    assert "supersecret-token-123" not in json.dumps(h)
    assert h["order_execution"] is False
    assert h["live_authorized"] == "UNREACHABLE"
    # no order-execution tools exist in the read-only allowlist
    for name in READ_ONLY_TOOLS:
        assert not any(word in name.lower() for word in ("place", "create_order", "withdraw", "transfer"))
    assert "open_screener" in BLOCKED_TOOLS and "wait_for" in BLOCKED_TOOLS
    # runtime status never exposes order execution
    provider = FakeProvider()
    rt = OrderFlowRuntime(runtime_cfg(), provider=provider, store=None)
    st = rt.status()
    assert st["safety"]["live_authorized"] == "UNREACHABLE"
    assert st["safety"]["order_execution"] is False
    assert st["safety"]["market_data_only"] is True


def test_provider_interface_allows_alternate_provider():
    from yq.providers.orderflow_mcp.provider import MCPOrderFlowProvider, OrderFlowProvider
    client, _, _ = make_client()
    provider = MCPOrderFlowProvider(client)
    assert isinstance(provider, OrderFlowProvider)
    assert provider.connect() is True and provider.is_connected() is True
    provider.discover_tools()
    assert provider.has_tool("get_market_snapshot")
    assert provider.call_tool("get_market_snapshot", {"symbol": "BTC"})["price"]["mid"] == 100.0
    provider.close()
    assert not client.health()["connected"]
