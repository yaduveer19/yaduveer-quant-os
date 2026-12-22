# Phase 13.1 — Performance Report

## Status: PARTIALLY_MEASURED

## Actual Measurements (from REST connectivity test 2026-12-22)
- Server time endpoint: ~500 ms
- Ticker endpoint: ~200 ms
- Order book (5 levels): ~200 ms
- Mark price: ~200 ms
- Funding rate: ~200 ms
- Open interest: ~200 ms
- Instrument metadata: ~500 ms

## Target Environment
- Windows 11, AMD Ryzen 3 7320U, 8 GB RAM, 512 GB SSD

## Resource Optimization
- Async I/O via httpx
- Bounded queues (max_queue=512)
- Connection pooling (max_connections=24, max_keepalive=12)
- IPv4 preference (Happy Eyeballs, 0.25s delay)
- Efficient Parquet writes via existing storage
- DuckDB for analytics (no heavy infrastructure)
- No Kafka, Kubernetes, or unnecessary processes

## Not Measured
- CPU usage during live smoke test: NOT_MEASURED
- RAM usage during live smoke test: NOT_MEASURED
- WebSocket latency: NOT_MEASURED
- Order execution latency: NOT_MEASURED (no Testnet credentials)
- Full runtime memory footprint: NOT_MEASURED
