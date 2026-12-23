# Phase 14.2 — Resource and Latency Benchmark

Date: 2026-12-23 (UTC)
Artifact: `reports/phase14_2/BENCHMARK.json`
Host: Windows (win32), Python 3.14.5, 8 logical CPUs / 4 physical CPUs, 5.83 GB RAM total
(0.35–0.50 GB available during run; system RAM 91–94% used).
Input: 64 real BTCUSDT events captured from local Order Flow MCP server
(`CAPTURED_MCP_EVENTS.json`, captured 2026-12-23T10:10:43Z); 162 features per fused record
in the benchmark (no Binance price-context candles).

## 1. Feature Calculation (300 iterations, 1 record each)

| Metric | Value |
|---|---:|
| Wall time | 0.384 s |
| Throughput | 780.58 calculations/s |
| Latency mean / p50 | 1.2745 ms / 1.1886 ms |
| Latency p95 / p99 | 1.7947 ms / 2.0765 ms |
| Latency min / max | 0.9266 ms / 2.1391 ms |
| CPU avg / max (single process) | 82.78% / 100.6% of one core |
| RSS avg / max | 73.06 MB / 73.16 MB |
| System RAM avg | 94.12% |

Per-group feature calculation p95 (ms): total 1.6717, flow_series 0.2772, trades 0.2181,
orderbook 0.1686, volume_profile 0.0963, footprint 0.0806, venue_comparison 0.0597,
spot_perp_flow 0.0556, snapshot 0.0497, derivatives 0.0344, microstructure 0.0288,
liquidity_heatmap 0.0173, scan 0.0169, liquidations 0.0145, big_trades 0.0110.

## 2. Strategy + Council Pipeline (200 iterations)

| Metric | Value |
|---|---:|
| Wall time | 0.129 s |
| Throughput | 1,547.76 evaluations/s |
| Latency mean / p50 | 0.6449 ms / 0.5895 ms |
| Latency p95 / p99 | 1.0054 ms / 1.4852 ms |
| RSS avg / max | 73.2 MB / 73.2 MB |

## 3. Concurrent Multi-Symbol Capacity

Note: 8-symbol inputs are cloned from the real BTC capture with symbol renamed; this
measures concurrency capacity only, not eight independent market feeds.

| Workers | Tasks | Wall | Throughput | p50 | p95 | p99 | RSS max |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 64 | 0.130 s | 493.55/s | 1.7719 ms | 18.3312 ms | 46.4058 ms | 74.63 MB |
| 8 | 64 | 0.127 s | 501.97/s | 1.6968 ms | 6.2860 ms | 17.7539 ms | 74.83 MB |

Concurrency is limited by Python GIL/thread contention (p95 rises above single-thread
1.8 ms). Process-level parallelism would be required for higher multi-core throughput.

## 4. Storage Write (temporary MarketDataStore)

| Metric | Value |
|---|---:|
| Events enqueued | 256 |
| Enqueue latency mean / p50 / p95 / p99 | 0.0031 / 0.0025 / 0.0046 / 0.0157 ms |
| Unique events written | 106 |
| Flush wall time | 1,581.01 ms |
| Write + flush per enqueued event | 6.1758 ms |
| Storage errors | 0 |

256 enqueued clones produced 106 unique rows because TRADE dedupe keys use `trade_id`, and
200 cloned TRADE rows repeated the same trade IDs (50 kept). This confirms storage
deduplication works; the per-event flush number includes Parquet write/flush overhead.

## 5. MCP Request Latency (real local server)

Connected: true; 22 tools discovered; 6 tools x 3 calls = 18 requests; 0 errors.

| Metric | ms |
|---|---:|
| Mean | 8.0211 |
| p50 | 6.6370 |
| p95 | 13.3341 |
| p99 / max | 16.3491 / 17.1028 |

Per-tool mean (ms): get_order_book 13.95, get_venue_comparison 8.27, get_footprint 7.12,
get_derivatives 6.63, get_flow_series 6.17, get_volume_profile 5.99.

Note: the live capture loop made only 32 tool calls in 70 s (~0.46 calls/s) because the
script used concurrent per-symbol tool loops against the local server; benchmark single
calls are much faster (6–14 ms). The live capture rate is dominated by client/server
scheduling and response waits, not local fusion.

## 6. Live Operational Snapshot

- Provider state CONNECTED; 22 tools discovered; 0 errors; 0 conflicts.
- Queue depth 0 / max 5000; dropped 0.
- Final live research script elapsed 77.41 s total (including 70 s capture, flush, queries,
  replay, restart, API checks); feature calc per symbol 3.2–9.7 ms; all five research calls
  per symbol 270–774 ms (including DuckDB read and Binance context/fetch overhead).
- BTC pure feature calculation `feature_calc_ms = 9.71 ms` in that live pass.

## 7. Caveats

- Measured on a loaded 5.83 GB laptop with only ~0.35–0.50 GB free RAM; CPU percentages
  include background system load.
- No long-duration soak test (hours) or multi-day storage growth test was performed.
