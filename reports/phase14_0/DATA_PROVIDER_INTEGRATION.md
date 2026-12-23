# Phase 14.0 — Data Provider Integration Report

## 1. Integration Architecture

### MCP Transport Selection

| Transport | Use Case | Recommendation |
|-----------|----------|----------------|
| Stdio | Development only | Server dies with agent process |
| HTTP (Streamable) | Production | Persistent via Docker, `--restart unless-stopped` |

**Recommendation**: HTTP transport for persistent operation. Stdio for development/testing.

### Connection Configuration

```json
{
  "orderflow_mcp": {
    "transport": "http",
    "endpoint": "http://127.0.0.1:3333/mcp",
    "token": "${ORDERFLOW_HTTP_TOKEN}",
    "timeout_ms": 5000,
    "retry_attempts": 3,
    "retry_backoff_ms": [1000, 2000, 4000],
    "reconnect_interval_ms": 10000,
    "max_markets": 20,
    "watchlist": ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "HYPE", "SUI"]
  }
}
```

## 2. Module Structure

```
python/yq/providers/
  orderflow_mcp/
    __init__.py
    client.py          # HTTP/stdio MCP client wrapper
    normalizer.py      # Normalize MCP output to canonical schema
    schema.py          # Canonical market data schema
    health.py          # Provider health and per-symbol coverage
    cache.py           # Bounded cache for provider responses
    config.py          # Provider configuration
```

## 3. Canonical Market Data Schema

All provider output is normalized into the existing YADUVEER QUANT OS canonical schema:

```json
{
  "source": "orderflow_mcp",
  "exchange": "binance",
  "symbol": "BTCUSDT",
  "market_type": "perp",
  "event_ts_ms": 1700000000000,
  "receive_ts_ms": 1700000000100,
  "data": {
    "price": {},
    "volume": {},
    "order_book": {},
    "derivatives": {},
    "liquidations": {},
    "microstructure": {}
  },
  "provenance": {
    "provider": "orderflow_mcp",
    "tool": "get_market_snapshot",
    "transport": "http",
    "endpoint": "http://127.0.0.1:3333/mcp"
  }
}
```

## 4. Data Freshness & Quality

| Metric | Threshold | Action if Violated |
|--------|-----------|-------------------|
| Data age | < 10s | Mark as STALE, do not feed trusted features |
| Missing fields | Any required field | Mark as INCOMPLETE, skip computation |
| Duplicate events | Same event_ts_ms | Deduplicate, log warning |
| Out-of-order events | event_ts_ms < last event_ts_ms | Reorder or reject, log |
| Provider offline | No response in 30s | Mark DISCONNECTED, fallback to existing Binance feed |

## 5. Integration Rules

1. **MCP failure does not crash primary engine** — Existing Binance REST/WebSocket continues independently
2. **No duplicate runtimes** — MCP data supplements, does not replace, existing market data
3. **Explicit source attribution** — Every data point carries `source` and `venue` fields
4. **Conflict resolution** — Preserve both observations, record discrepancy, do not silently overwrite
5. **Bounded queues** — All MCP data goes through existing bounded queue infrastructure
6. **Incremental computation** — Features computed incrementally, not full recompute

## 6. Health & Coverage Tracking

Per-symbol coverage report:

```json
{
  "symbol": "BTCUSDT",
  "exchange": "binance",
  "provider": "orderflow_mcp",
  "status": "CONNECTED",
  "last_update_ms": 1700000000000,
  "data_age_ms": 500,
  "freshness": "FRESH",
  "available_tools": ["get_market_snapshot", "get_footprint", ...],
  "missing_tools": [],
  "discrepancies": []
}
```

## 7. Safety Invariants

- MCP is market-data only — no order execution
- LIVE_AUTHORIZED = UNREACHABLE
- No API secrets in source code or reports
- Credentials from env only
- MCP failure does not disable existing Binance data feed
- No duplicate market-data runtime

## 8. Honest Assessment

- Integration module design complete; implementation pending
- Requires Node.js 20+ and MCP server running for live data
- HTTP transport recommended for persistent operation
- Binance public REST/WebSocket remains primary data source
- MCP supplements with multi-exchange order flow data
- All integration must be additive-only (no existing tracked files modified)
