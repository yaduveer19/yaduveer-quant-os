# Phase 14.1 — Pipeline Integration Report

Checked: 2026-12-23

## Architecture: additive provider inside the existing runtime

The Order Flow MCP integration is a separate provider/runtime (`OrderFlowRuntime`) that shares the existing `MarketDataStore` and existing service lifecycle. It does **not** create a second market runtime and does **not** replace or modify the Binance WebSocket/REST pipeline.

| Existing infrastructure | Reused how |
|---|---|
| `python/yq/core.py` (`make_event`, config loader, `DATA_DIR`) | Event envelope and config loading |
| `MarketDataStore` (Parquet + DuckDB, bounded queue, batch writer) | Shared store when the service attaches one; otherwise the runtime creates its own store at `data/market_orderflow` (single writer) |
| `python/yq/service.py` (QuantOS service) | Optional `orderflow_runtime` attribute; `start_orderflow()`, `stop_orderflow()`, `orderflow_status()`; stop in service shutdown |
| `python/yq/api.py` | New read-only `GET /api/orderflow/status` |
| `scripts/phase13_3_1_ops_integration.py` + `desktop/ops_center/index.html` | Existing Ops Center API reads `/api/orderflow/status` and renders the MCP multi-pair panel |
| Binance WS/REST adapters | Untouched; continue running independently |
| `python/yq/replay.py` | Normalized events use the existing store schema and replay path |

## Files modified (all additive)

- `python/yq/service.py`: optional orderflow lifecycle + `_binance_mid_for_conflict` (read-only lookup of a healthy Binance mid for conflict detection).
- `python/yq/api.py`: `GET /api/orderflow/status`.
- `scripts/phase13_3_1_ops_integration.py`: reads orderflow status and exposes it as `/api/orderflow` in the Ops Center server.
- `desktop/ops_center/index.html`: Order Flow MCP panel (provider state, tools discovered, per-symbol status/freshness/queue/errors/resources).

## Fault isolation and fallback behavior

- **MCP disconnected**: the runtime stays alive, marks symbols `DISCONNECTED`/`STALE` and retries with exponential backoff (base 5 s, max 60 s). The Binance pipeline is unaffected.
- **Binance disconnected**: MCP data keeps its own `provider=mcp_orderflow`, `venue=ORDERFLOW_MCP` provenance. No code path maps MCP data into Binance fields, so MCP data is never presented as Binance data or as a replacement for missing Binance observations.
- **Conflicting observations**: when both sources report a price and the deviation exceeds `conflict_threshold_bps`, the runtime records a conflict with both values and `resolution: "PRESERVED_BOTH"`; the MCP observation is still stored under its own source. No silent merge. Unit test: `test_runtime_binance_fallback_independence_and_conflicts`.
- **Per-symbol isolation**: errors are recorded on the symbol object; scheduling continues for other symbols.
- **Resource bounds**: bounded queue (`queue_maxsize: 5000`), bounded tool concurrency (4), rate limit (4 req/s), tool timeouts + limited retries (2, backoff 300/800 ms), no unbounded retries.
- **Graceful shutdown**: `OrderFlowRuntime.stop()` stops health/poll threads, closes the provider transport (`close()`), drains the consumer queue into the store within the timeout, flushes and stops its own store; when attached to QuantOS the shared store is flushed but not stopped by the runtime. Unit test: `test_runtime_storage_shared_and_shutdown_cleanup`.
- **No LLM calls** in the market-data processing path.

## Default-disabled behavior

`config/orderflow.json` has `"enabled": false`. With default config, `service.start_orderflow()` is a no-op unless the config is enabled, so existing startup, tests and the Binance pipeline behave exactly as before. Enabling requires editing the config file or passing an enabled config; no code change.

## Status interface fields (`GET /api/orderflow/status` / `runtime.status()`)

`provider` (state, health, latency percentiles, tool metrics, discovered tools, reconnect/error counters), `provider_state`, `tools_discovered`, `universe` (15 pairs, supported/enabled), `symbols` (per-symbol state, subscription, events, stored, errors, freshness, quality, coverage, spread/liquidity metrics, status), `queue` (depth, max, dropped, enqueued), `totals` (requests, tool calls, events, stored, invalid, duplicates, provider errors, storage rejected), `conflict_count`, `conflicts`, `binance` (availability, mid), `resources` (CPU %, RAM MB via psutil), `safety` (`live_authorized: "UNREACHABLE"`, `order_execution: false`, read-only), `storage` (backend status), `generated_at_ms`.

## Verification status

- Unit tests: multi-symbol isolation, Binance independence + conflict recording, shared storage + shutdown cleanup, monitor fields exposed, safety invariants. All passed.
- API/Ops Center wiring: additive changes compile; existing API tests pass as part of the full suite.
- Live service startup with QuantOS attached to the local MCP was not run end-to-end (local server + scripted runtime run were verified instead).

Status: **IMPLEMENTED_NOT_LIVE_VERIFIED** (runtime/provider live-verified standalone; full QuantOS service + Ops Center live session not run).
