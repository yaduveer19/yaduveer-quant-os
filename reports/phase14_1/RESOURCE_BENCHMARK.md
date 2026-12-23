# Phase 14.1 — Resource Benchmark (Measured)

Checked: 2026-12-23
Hardware target: Windows 11, AMD Ryzen 3 7320U (4C/8T), 8 GB RAM, NVMe SSD
Runtime: Python 3.14.5, Node v24.15.0
Environment: local order-flow-mcp HTTP server at `127.0.0.1:3333`; benchmark process also includes the Python harness and psutil sampling.

All values below are **measured** from `scripts/phase14_1_benchmark.py --seconds 30 --symbols BTC,ETH,SOL`; raw data is in `reports/phase14_1/BENCHMARK.json` (30 one-second samples). A prior 45 s run gave 93 events, 1.991 events/sec, CPU mean 2.4 %, RAM max 80.3 MB.

## Summary

| Metric | Measured |
|---|---|
| Duration | 31.85 s |
| Live connectivity | VERIFIED (provider state `CONNECTED` at stop) |
| Events received | 63 |
| Events/sec | 1.978 |
| Events stored | 63 (0 rejected) |
| Tool calls / requests | 55 / 55 |
| Provider errors | 0 |
| Invalid events | 0 |
| Duplicates | 0 |
| Queue dropped | 0 |
| Conflicts (vs Binance mid) | 0 (no Binance mid attached in standalone benchmark) |
| Reconnects during run | 0 (no disconnect occurred) |

## CPU and RAM (psutil, process-wide)

| Metric | Value |
|---|---|
| CPU mean | 3.03 % |
| CPU max | 51.5 % (first sample, process startup/interpreter warm-up) |
| CPU steady-state range | 0.0 % – 6.2 % |
| RAM mean | 74.7 MB |
| RAM max | 79.4 MB (end-of-run samples dropped to ~52–61 MB after GC) |
| RAM min (samples) | 52.1 MB |

## Request latency (client-measured, 59 samples)

| p50 | p95 | max |
|---|---|---|
| 12.79 ms | 33.19 ms | 42.05 ms |

Per-tool last latency: `list_markets` 4.78 ms, `watch_markets` 9.05 ms, `scan_markets` 12.74 ms, `get_market_snapshot` 6.59 ms, `get_order_book` 11.62 ms, `get_derivatives` 5.87 ms, `get_liquidations` 7.87 ms. All 0 errors.

## Per-symbol throughput (31.85 s)

| Symbol | Events | Events/sec | Status | Quality | Last freshness |
|---|---|---|---|---|---|
| BTCUSDT | 21 | 0.659 | HEALTHY | 0.914 | 1803 ms |
| ETHUSDT | 21 | 0.659 | HEALTHY | 0.914 | 1790 ms |
| SOLUSDT | 21 | 0.659 | HEALTHY | 0.914 | 1060 ms |

Per-symbol tool calls: `scan_markets` 4, `get_market_snapshot` 7, `get_order_book` 4, `get_derivatives` 3, `get_liquidations` 3.

## Queue lag and storage latency

- Queue depth: max 0, mean 0.0 (bounded queue 5000 never backed up). Events were consumed immediately; queue lag ≈ 0 s at 1 s sampling resolution.
- Storage write latency: 1 sample, 1744.8 ms (batched flush during shutdown with 50-event batch / 400 ms flush interval). Insufficient samples for p50/p95 — reported as measured, not extrapolated.
- Storage dropped events: 0.

## Reconnect behavior

- Not triggered during the live run (0 disconnects, 0 reconnects). Reconnect logic is covered by deterministic unit tests (`test_provider_disconnect_and_reconnection_backoff`, `test_reconnect_after_connected_counts_reconnect`, `test_runtime_provider_disconnect_marks_stale_not_crashed`): initial connect failure schedules backoff (base 5 s, doubles up to 60 s); `ensure_connected()` skips attempts inside the backoff window and reconnects afterwards; a reconnect after a prior connection increments the reconnect counter.
- Backoff/resource limits configured: `max_requests_per_sec: 4`, `max_concurrency: 4`, retries 2 (300/800 ms), timeouts 8 s (`connect_timeout_sec` 3 s).

## Measurement limitations

- Short bounded run (~32 s) due to the 3-minute tool-call limit; no multi-hour soak was executed in this phase.
- Process CPU/RAM include the test harness (Python, psutil, MCP client) in the same process; the MCP server itself runs in a separate Node process and is excluded.
- Idle poll rates gave ~2 events/sec with the 4-second snapshot / 8-second order-book intervals; throughput scales with configured intervals and enabled tools.

Status: **VERIFIED** (measured, bounded run).
