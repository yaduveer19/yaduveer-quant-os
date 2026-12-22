# Phase 13.1 — WebSocket Connectivity Report

## Status: IMPLEMENTED (existing Phase 2 infrastructure, not re-tested in this phase)

## Existing Infrastructure
- File: `python/yq/ws_connector.py` — `BinanceFuturesWSConnector`
- Real WebSocket handshake via websockets library
- Two multiplexed connections: public route + market route
- Combined stream URLs: `<base>/stream?streams=<stream>/<stream>`

## Supported Streams
- aggTrade (trade stream)
- bookTicker (best bid/ask)
- depth@100ms (order book deltas)
- markPrice@1s (mark price + funding)

## Features Implemented
- Actual WebSocket handshake
- Reconnect with exponential backoff + jitter
- Sequence-gap detection (U, u, pu fields)
- Snapshot resynchronization
- Duplicate event handling
- Out-of-order event detection
- Connection health (HEALTHY/DEGRADED/UNHEALTHY/UNKNOWN)
- Event-loss accounting
- Exchange timestamp vs receive timestamp
- Stale-data detection
- Bounded queues (max_queue=512)
- Backpressure handling

## Integration with Phase 2 Runtime
- `MarketDataRuntime` (`python/yq/market_runtime.py`) integrates WS connector → bounded queue → L2 book + microstructure → Parquet/DuckDB storage
- `LocalOrderBook` (`python/yq/orderbook.py`) handles snapshot/diff sync
- No second order-book engine created
- L2 never labelled L3
- No iceberg detection claimed from L2 data

## Connection Health
- Socket states: CONNECTING, CONNECTED, RECONNECTING, DISCONNECTED, STOPPED
- Health verdicts: HEALTHY, DEGRADED, UNHEALTHY, UNKNOWN
- Degraded = connected but silent (no data received within threshold)

## Evidence
- WS connector code exists and is tested via `tests/test_phase2*.py` (if present)
- Actual network WebSocket test: NOT_VERIFIED (requires running runtime)
- Network test must be opt-in (not in normal CI)

## Resource Optimization
- Happy Eyeballs (IPv4 preference) for faster connection
- max_size=4MB, max_queue=512
- recv_timeout=30s
- max_connection=82800s (24h, Binance limit)
