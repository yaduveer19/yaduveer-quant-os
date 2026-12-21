# CLOCK AND LATENCY SPECIFICATION (Phase 3)

Status: implemented (`python/yq/clock.py`, `python/yq/dataquality.py`,
`python/yq/market_runtime.py`, `python/yq/storage.py`).

## 1. Why observed age is not network latency

In Phase 2, `feed_exchange_to_receive` reported `receive_ts_ms - exchange_ts_ms` directly.
Because the local Windows clock can drift from the exchange clock by tens to thousands of
milliseconds, that raw difference mixes true one-way network/exchange delay with local
clock skew. It can even be negative if the local clock lags behind Binance.

Phase 3 separates clock-dependent and local monotonic stages explicitly:

| Metric key (`latency_ms`) | Formula | Clock source | Depends on clock sync? |
|---|---|---|---|
| `observed_event_age` (`feed_exchange_to_receive` alias) | `receive_ts_ms - exchange_ts_ms` | Exchange wall vs local wall | No (includes skew) |
| `clock_corrected_one_way_delay` | `(receive_ts_ms - exchange_ts_ms) - offset_ms` | Adjusted using `ClockSync` | Yes — omitted (`count=0`) until synced |
| `queue_delay` | `(processing_start_mono_ns - receive_mono_ns) / 1e6` | Local monotonic | No |
| `processing` | `(processing_done_mono_ns - processing_start_mono_ns) / 1e6` | Local monotonic | No |
| `storage_write` | Wall duration of Parquet write cycle (`time.perf_counter`) | Local monotonic | No |
| `event_to_storage_write` | `max(0, storage_write_ts_ms - receive_ts_ms)` | Local wall | No (same host) |
| `exchange_ts_delay` (legacy alias) | `now_ms - exchange_ts_ms` | Exchange wall vs local wall | No (includes skew) |

## 2. Clock offset estimation (`min_rtt_midpoint_v1`)

- Endpoint: `GET https://fapi.binance.com/fapi/v1/time` (official Binance USD-M public REST,
  read-only, no key).
- Sampling: `stream.clock_sync.samples` (default `5`), spaced by `spacing_ms` (default `80 ms`),
  refreshed every `interval_sec` (default `300 s`).
- For each sample record local wall-clock nanoseconds `t0_ns` (before request), `t1_ns`
  (after response), and `server_ms` (`serverTime`):
  - `rtt_i = (t1_ns - t0_ns) / 1e6`
  - `offset_i = server_ms - ((t0_ns + t1_ns) / 2) / 1e6`  (positive means exchange clock is ahead of local clock)
- Selection: pick the sample with minimum RTT (`rtt_min_ms`), minimizing exposure to
  asymmetric network delay.
- Uncertainty: `max(0.5, rtt_min_ms / 2 + spread / 2)` where `spread` is the offset range
  across samples with `rtt <= max(rtt_min_ms * 1.5, rtt_min_ms + 0.5)`.
- Failure handling: if a refresh fails, the last valid offset remains active so corrected
  delay stays continuous, while `ok=False`, `error`, `attempted_at_ms`, and the original
  `updated_at_ms` are exposed honestly and a `CLOCK_SYNC_FAILED` incident is recorded.

### Assumptions and limitations

- Assumes a roughly symmetric network path between this host and `fapi.binance.com`.
- Assumes the exchange timestamp is generated near response send time.
- Assumes the local clock is stable during the ~0.4 s sampling burst.
- Corrected one-way delay is therefore an **estimate** with explicit `uncertainty_ms`,
  never a hardware-timestamped wire latency measurement.

## 3. Sample-count gating for percentiles

`LatencyTracker(max_samples=20000, min_samples=100)` only emits `p50_ms`, `p95_ms`, and
`p99_ms` when `count >= min_samples` (`sufficient=True`). Below that threshold, percentile
fields return `None` (`sufficient=False`) to avoid reporting noisy percentiles from a
handful of events. Configurable via `stream.latency_min_samples` (default `100` in
`config/default.json`).

## 4. Per-event timestamp columns (additive, schema `0.2.0`)

Normalized Parquet files (`data/market/norm/...`) add optional nullable columns without
breaking `0.2.0` readers:

- `receive_mono_ns` (`int64`) — local `time.monotonic_ns()` when WS frame was received (or snapshot applied)
- `processing_start_mono_ns` (`int64`) — before `_process_event_inner`
- `processing_done_mono_ns` (`int64`) — after `_process_event_inner`
- `storage_write_ts_ms` (`int64`) — local wall-clock ms when the Parquet file was finalized

Raw Parquet files (`data/market/raw/...`) add `storage_write_ts_ms`.

Monotonic ordering invariant checked by tests:
`receive_mono_ns <= processing_start_mono_ns <= processing_done_mono_ns`.
