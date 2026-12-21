# PHASE 5 — OBSERVABILITY SPECIFICATION

One report, one endpoint, one screen. Memory is bounded; monitoring is cached so it
cannot become a CPU source.

## 1. Data path

```
Connector → Runtime (ledger, rates, queue) → DataQualityMonitor
          → build_reliability_report(stream, dq, storage, clock, ledger, resources)
          → GET /api/reliability → Reliability Center (desktop/app.js)
```

`MarketDataRuntime.reliability()` is pure aggregation over existing payloads; it does
not start timers and does not touch the network. Resource sampling is cached for
`resource_sample_cache_ms` (2 s) and shared process-wide.

## 2. Metric definitions and boundaries

| Metric | Definition | Boundary / caveat |
|---|---|---|
| `connection.health` | `CONNECTED` + recent messages + events emitted | an open socket alone is DEGRADED |
| `connection.reconnects` | connect attempts after the first | per process |
| `connection.downtime_ms` | sum of (connected_at − last_disconnected_at) | wall clock |
| `throughput.messages_per_sec` | delta of connector messages between two API calls ÷ elapsed | sampling-dependent; `null` on first call |
| `throughput.events_per_sec` | same for normalized events | excludes malformed frames |
| `queue.occupancy_pct` | depth ÷ capacity at sample time | instantaneous |
| `queue.p95_delay_ms` | p95 of `processing_start_mono_ns − receive_mono_ns` | local monotonic, no clock offset |
| `latency.processing_ms` | `processing_done − processing_start` | local monotonic |
| `latency.feed_ms` | `receive_ts_ms − exchange_ts_ms` | includes local clock offset |
| `latency.corrected_one_way_ms` | `feed_ms − estimated_offset` | **estimate**, see `uncertainty_ms` |
| `latency.storage_write_ms` | batch Parquet write duration after rename | per write cycle, not per event |
| `latency.event_to_storage_ms` | `storage_write_ts_ms − receive_ts_ms` | includes buffer/rotation wait |
| `storage.pending_events` | queue + buffer length | instantaneous |
| `storage.files`, `avg_file_bytes` | dataset statistics (cached counters) | includes all dates on disk |
| `clock.offset_ms` | exchange clock − local clock (min-RTT midpoint) | estimate |
| `clock.uncertainty_ms` | half min RTT + half offset spread (floor 0.5 ms) | conservative, not a guarantee |
| `clock.age_ms` | time since last successful sync | wall clock |
| `accounting.*` | received/queued/processed/persisted/rejected/dropped | since process start, bounded |
| `resources.cpu_pct` | `psutil.cpu_percent()` (system) | point sample, cached 2 s |
| `resources.rss_mb` | process RSS | point sample |
| `resources.disk_free_mb` | free space on the storage volume | sampler target |

Percentiles come from `LatencyTracker`: bounded deques (max 20 000 samples by default),
nearest-rank percentiles, `sufficient=false` until `latency_min_samples`.

## 3. Report shape

`GET /api/reliability` returns:

```
version, overall, label, blockers[],
subsystems: { connection, data_quality, orderbook, queue, storage, clock, replay, resources, latency, throughput },
accounting: { counts, by_event_type, by_symbol, loss_reasons[], boundary },
thresholds, data_modes, evaluated_at_ms, clock_jumps, recovery, definitions
```

`blockers` lists required subsystems that are `UNHEALTHY` or `UNKNOWN`.

## 4. Reliability Center (UI)

New sidebar entry **Reliability** (`data-view="reliability"`), polls every 3 s while
visible:

- Overall verdict badge + banner explaining DEGRADED/UNHEALTHY/UNKNOWN.
- Subsystem tiles: connection, data quality, order books, queue, storage, clock,
  throughput, CPU/RAM.
- Order-book integrity table: symbol, book state, update id, gaps, resyncs, depth age.
- Event accounting: received → persisted with the written boundary note.
- Latency table: queue delay, processing, feed, corrected one-way, storage write,
  event→storage (p50/p95/p99 + sample counts).
- Connections: socket state, health, reconnects, downtime, message age, streams, last
  error; lifecycle transitions; clock jumps.
- Dropped/rejected reasons with event type, symbol, count and time range.
- Recent errors, recovery counters and books needing a snapshot.

States use `HEALTHY / DEGRADED / UNHEALTHY / UNKNOWN` badges. Missing data renders as
`UNKNOWN`, never `HEALTHY`. Every timestamp renders through the existing `timeStr`.

## 5. Integration with existing surfaces

- `/api/state.stream` now includes `throughput`, `ledger`, `reliability_overall`.
- `/api/stream/status.connector` includes `retries_exhausted`, `max_retries`,
  `downtime_ms`, `lifecycle`, `connection_health`, `subscription_acks`.
- `/api/venues/contract` exposes the capability matrix (Binance implemented; others
  contract-only and clearly labelled).
- `/api/health` remains `mode=PAPER`, `live_locked=true`.
