# Phase 14.1 — MCP Connection Report

Checked: 2026-12-23

## Server source and transport

| Item | Value |
|---|---|
| Repository | `https://github.com/zadescoxp/order-flow-mcp` |
| License | Apache-2.0 |
| Server version | `0.1.0` |
| Protocol version negotiated | `2025-06-18` |
| Server info | `{"name":"order-flow-mcp","version":"0.1.0"}` |
| Capabilities | `tools.listChanged=true`, `prompts.listChanged=true` |
| Transport 1 (primary) | HTTP Streamable: `POST /mcp`, JSON responses, no session id, `GET /health` |
| Transport 2 (fallback) | stdio (`npx -y github:zadescoxp/order-flow-mcp`), implemented in `transport.py` |
| Auth | Public data, no API keys. Optional Bearer token read from env `ORDERFLOW_HTTP_TOKEN` only (never hardcoded, redacted in logs) |

## Endpoint status

| Endpoint | Result | Status |
|---|---|---|
| Hosted `https://mcp.order-flow.zadescoxp.com/mcp` | HTTP 404 (hosting serves the website, not the MCP route) | **BLOCKED** |
| Local `http://127.0.0.1:3333/mcp` (`ORDERFLOW_TRANSPORT=http PORT=3333 ORDERFLOW_HOST=127.0.0.1 npx -y github:zadescoxp/order-flow-mcp`) | `initialize`, `tools/list`, `tools/call` all returned valid JSON-RPC results | **VERIFIED** |

Local `/health` response observed:

```json
{"ok":true,"version":"0.1.0","markets":["BTCUSDT|perpetual|all-perps","ETHUSDT|perpetual|all-perps"]}
```

Live evidence files: `reports/phase14_1/LIVE_SMOKE.json`, `reports/phase14_1/BENCHMARK.json`.

## Client implementation (`python/yq/providers/orderflow_mcp/`)

| Module | Responsibility |
|---|---|
| `config.py` | Loads `config/orderflow.json` with safe defaults; token from env only; `redact()` for logs/errors |
| `transport.py` | `HttpMCPTransport` (JSON or SSE responses, `429 Retry-After`, Bearer header from env) and `StdioMCPTransport`; `TransportError` classification (`CONNECTION`, `TIMEOUT`, `HTTP`, `PROTOCOL`, `AUTH`, `RATE_LIMIT`) |
| `client.py` | `OrderFlowMCPClient`: connect/initialize, capability discovery, paginated `tools/list`, request-id correlation, pending map, retries with backoff, reconnect backoff, allowlist + discovered-tool gating, health monitoring (`/health` + lightweight `list_markets` fallback), per-tool metrics, structured logging, graceful close |
| `provider.py` | `OrderFlowProvider` protocol + `MCPOrderFlowProvider` adapter so another order-flow provider can be added without touching the runtime |

Client features verified by deterministic unit tests: initialization, capability discovery, tool discovery, tool invocation, request/response ID correlation, malformed responses, timeout + retry, `429 Retry-After`, disconnect + exponential backoff reconnect, reconnect counter, graceful close.

## Tools discovered from the live server (22)

The Phase 14.0 design estimated 15 tools; the real server exposes **22**. Discovery is dynamic — the runtime only calls tools that appear in `tools/list` and are allowlisted.

| Tool | Params (from live schema) | Phase 14.1 usage |
|---|---|---|
| `list_markets` | query, kind, limit | Called (universe discovery) |
| `get_market_snapshot` | symbol, venue, market_type, wait_seconds | Called (poll) |
| `get_footprint` | symbol, venue, market_type, wait_seconds, timeframe, candles, max_rows, row_ticks, imbalance_ratio, stacked_levels, include_rows | Allowed, disabled in default config |
| `get_volume_profile` | symbol, venue, market_type, wait_seconds, rows, value_area_pct | Allowed, disabled in default config |
| `get_order_book` | symbol, venue, market_type, wait_seconds, depth, group_ticks, per_venue | Called (poll) |
| `get_trades` | symbol, venue, market_type, wait_seconds, limit, min_notional_usd, side, only_venue | Allowed, disabled in default config |
| `get_big_trades` | symbol, venue, market_type, wait_seconds, min_ratio, window_minutes, limit | Allowed, disabled in default config |
| `get_flow_series` | symbol, venue, market_type, wait_seconds, interval_seconds, bars, z_window | Allowed, disabled in default config |
| `get_derivatives` | symbol, venue, market_type, wait_seconds, history_minutes | Called (poll) |
| `get_liquidations` | symbol, venue, market_type, wait_seconds, window_minutes, limit | Called (poll) |
| `get_microstructure_events` | symbol, venue, market_type, wait_seconds, kind, window_minutes, limit | Allowed, disabled in default config |
| `get_venue_comparison` | symbol, venue, market_type, wait_seconds | Allowed, disabled in default config |
| `get_liquidity_heatmap` | symbol, venue, market_type, wait_seconds, minutes, rows, columns | Allowed, disabled in default config |
| `get_spot_perp_flow` | symbol, interval_seconds, bars, wait_seconds | Allowed, disabled in default config |
| `get_liquidation_levels` | symbol, window, levels, columns | Allowed, disabled in default config |
| `get_surface` | symbol, venue, market_type, wait_seconds, surface, minutes, columns, rows, extent | Allowed, disabled in default config |
| `scan_markets` | symbols, venue, market_type, sort_by, wait_seconds | Called (global poll) |
| `watch_markets` | symbols, venue, market_type | Called on connect |
| `list_active_markets` | — | Allowed, not called by default |
| `open_screener` | symbols, venue, market_type, open_browser | **Blocked — never called** |
| `wait_for` | (price/flow trigger params) | **Blocked — never called** |
| `unwatch_market` | symbol, venue, market_type | **Blocked — never called** |

## Actual exchanges and symbols

- `list_markets` returned 219 markets (first page 30 rows inspected live).
- Perp venues advertised by the server (10): `binance-futures`, `bybit-futures`, `okx-futures`, `hyperliquid`, `bitget-futures`, `deribit`, `gate-futures`, `kucoin-futures`, `kraken-futures`, `htx-futures`.
- Spot venues advertised (9): `binance-spot`, `coinbase-spot`, `okx-spot`, `bybit-spot`, `bitget-spot`, `gate-spot`, `kucoin-spot`, `kraken-spot`, `htx-spot`.
- Live `get_market_snapshot` for BTC and ETH: `connections_live=10`, `connections_total=10`, all 10 perp venues `live`.
- Universe discovery against the 15 configured pairs: **11 supported**, **4 unsupported** (`DOTUSDT`, `LTCUSDT`, `ATOMUSDT`, `APTUSDT`).

## Live call evidence

| Call | Result | Latency |
|---|---|---|
| `initialize` | OK, protocol `2025-06-18` | — |
| `tools/list` | 22 tools | — |
| `list_markets` | 219 markets | — |
| `get_market_snapshot BTC` | OK, mid 47266.4, spread 0.02 bps, 10/10 venues live, delta -744.15 | 33.7 ms |
| `get_market_snapshot ETH` | OK, mid 1521.22, spread 0.07 bps, 10/10 venues live, delta -21946 | 17.3 ms |
| Benchmark (59 request samples, 31.85 s) | p50 12.79 ms, p95 33.19 ms, max 42.05 ms, 0 errors | — |

## Blockers

1. Hosted endpoint `https://mcp.order-flow.zadescoxp.com/mcp` returns 404 → **BLOCKED**. Live verification was done against the same server code run locally at `127.0.0.1:3333`.
2. The local server process is not persistent; it must be started before live runs (command above). The integration is disabled by default (`config/orderflow.json` → `enabled: false`), so normal startup and tests do not depend on it.
