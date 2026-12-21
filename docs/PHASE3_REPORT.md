# PHASE 3 REPORT — hardening, storage compaction, clock/latency separation, recovery & agent gating

Date: 2026-12-22. Scope: Phase 3 hardening of the Phase 2 Binance USD-M public market
data plane. No new frameworks, no reverse engineering, no social-media scraping, no API
keys, no real orders; live trading remains hard-locked. No push to remote.

**Status in one line:** all Phase 3 hardening changes, 19 new Phase 3 tests, all 100
existing Phase 1/2 tests, 28/28 formula checks, 10/10 Rust tests, and a 30.7 s live
public-stream smoke benchmark pass; desktop UI remains unchanged from Phase 2 (not
visually inspected in a browser).

## 1. Summary of changes

| Area | Files | What changed |
|---|---|---|
| Storage buffering & compaction | `python/yq/storage.py`, `config/default.json` | Per-partition write buffers rotated by `min_file_bytes` (1 MB est), `rotation_max_rows` (50,000), or `rotation_max_age_ms` (600 s); bounded memory (`max_buffer_bytes` 64 MB, `max_buffer_rows` 250,000); additive `receive_mono_ns`, `processing_start_mono_ns`, `processing_done_mono_ns`, `storage_write_ts_ms` columns (schema stays `0.2.0`); cached `_file_count`/`_dataset_bytes`; `on_write` callback; fixed `rotation_max_rows` clamp (`max(1, ...)`) and fixed `flush()`/`stop()` so pending items drain into buffers before final forced flush (no tiny-file explosion or 50 ms wait per batch on shutdown) |
| Clock offset & latency separation | `python/yq/clock.py` (new), `python/yq/exchange.py`, `python/yq/dataquality.py`, `python/yq/market_runtime.py` | Official `GET https://fapi.binance.com/fapi/v1/time` min-RTT midpoint offset estimator (`min_rtt_midpoint_v1`) with explicit `uncertainty_ms` and assumptions; separates `observed_event_age`, `clock_corrected_one_way_delay` (omitted until synced), and local monotonic `queue_delay`, `processing`, `storage_write`, `event_to_storage_write`; `LatencyTracker` min-sample gate (`latency_min_samples=100` in DQ) |
| Order-book integrity & perf | `python/yq/orderbook.py` | Rejects bool/negative snapshot IDs and malformed levels without raising; enforces valid shape after snapshot, bridge delta, and every live delta (empty side or crossed book → `INVALID`, `need_snapshot=True`); top-N selection via `heapq` instead of sorting 1,000–2,000 levels on every tick |
| WebSocket options & reconnect recovery | `python/yq/ws_connector.py`, `python/yq/market_runtime.py` | Optional `book_ticker_enabled` / `mark_price_enabled` flags (or `"off"`/`"none"`/`"disabled"`); tracks `attempts`, `subscriptions_restored`, `last_backoff_ms`, `last_disconnected_at_ms`; runtime `_handle_connection_transitions` invalidates L2 books immediately on `public` route disconnect/reconnect, clears buffers/path state, and requests a fresh REST snapshot (`market` disconnect leaves books `VALID`) |
| Agent fail-closed defense in depth | `python/yq/agents.py` | A `HEALTHY` label alone is insufficient: rejects `REPLAY` mode/label/source, non-live `source`/`mode`, missing/mismatched provenance, symbol mismatch, non-`VALID` book, or empty depth; blocks REST fallback with `STREAM_INVALID` + `STREAM_<reason>` flags and council `DATA_QUALITY_GATE` / `NO_TRADE` |
| Version bump & docs | `python/yq/__init__.py`, `python/yq/core.py`, `config/default.json`, `docs/CLOCK_AND_LATENCY_SPEC.md`, `docs/PHASE3_SMOKE_RESULTS.json`, this report, `docs/PHASE_STATUS.md`, `docs/DECISIONS.md`, `README.md` | App version `0.3.0-phase3`; schema version remains `0.2.0` (additive nullable columns) |
| Tests & benchmark | `tests/test_phase3_storage.py`, `tests/test_phase3_orderbook_clock.py`, `tests/test_phase3_recovery_agents.py`, `tests/p2_helpers.py`, `scripts/phase3_live_smoke.py` | 19 new offline tests (storage rotation/bounding/errors/concurrent reader/long-run, randomized order-book invariants, clock sync/DQ gating/timestamps, WS subscription toggles/reconnect/book invalidation, agent defense-in-depth); opt-in 30 s live smoke benchmark |

## 2. Bugs found and fixed during Phase 3 verification

1. **`storage.py` `rotation_max_rows` clamp:** `max(100, ...)` silently ignored configured values `< 100` (e.g. `20` in tests); relaxed to `max(1, ...)` and `rotation_max_age_s` to `max(0.05, ...)`.
2. **`storage.py` `flush()` / `stop()` tiny-file explosion:** `_writer_loop` passed `force=stop_or_force` even while `_pending` still had thousands of events, causing it to flush all partitions after every `batch_size` pop (116 tiny files for 3,000 events in `test_long_run_simulation_no_loss_bounded_files`) and sleep 50 ms between batches. Fixed to pass `force=stop_or_force and drain_done` and skip sleeping while draining ready batches.
3. **`test_phase3_orderbook_clock.py` randomized gap injection:** `bad_pu = last_u + rng.randint(1, 3)` generated `prev_update_id == last_u` (no gap) whenever `randint` returned `1`; changed to `rng.randint(2, 4)`.
4. **`test_phase3_orderbook_clock.py` Hive-partition read:** `pq.read_table(delta_files[0])` triggered PyArrow Hive dictionary merging against the parent `event_type=BOOK_DELTA` folder; switched to `pq.ParquetFile(...).read()`.
5. **`test_phase3_storage.py` file-count expectation:** Updated the long-run assertion from `<= 30` to `<= 48` with math explaining that 4 partitions × (1,000 BBO at ~400 B est + 2,000 TRADE at ~540 B est) at `min_file_bytes=32768` naturally rotates in ~42–48 files (actual run: 42 files).

## 3. Automated test results

- `tests/test_phase3_storage.py`: **6 passed**
- `tests/test_phase3_orderbook_clock.py`: **9 passed**
- `tests/test_phase3_recovery_agents.py`: **4 passed**
- Full Python suite (`pytest`): **119 passed, 1 skipped** (120 collected; the skipped test is the opt-in live smoke)
- Phase 0 formula checks: **28/28 passed**
- Rust `cargo test --workspace`: **10 passed** (3 + 3 + 4; 0 failed)

## 4. Phase 2 vs Phase 3 live public-stream benchmark (30 s, 6 symbols, read-only)

Source files: `docs/PHASE2_SMOKE_RESULTS.json` vs `docs/PHASE3_SMOKE_RESULTS.json`.
Both runs used official Binance USD-M public routes (`depth@100ms`, `bookTicker`,
`aggTrade`, `markPrice@1s`), `raw_enabled=True`, `snappy`, temp store, Python 3.14.5 on
Windows 11 (8 logical CPUs, 5.83 GB RAM).

| Metric | Phase 2 (30.28 s) | Phase 3 (30.70 s) | Delta |
|---|---|---|---|
| Overall status / healthy symbols | `HEALTHY` (6/6) | `HEALTHY` (6/6) | Same |
| WS messages received (rate) | 28,005 (924.87/s) | 31,591 (1,029.02/s) | +12.8% |
| Events processed (rate) | 28,001 (924.74/s) | 31,588 (1,028.93/s) | +12.8% |
| Malformed / dropped / overflow / gaps / resyncs | 0 / 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 / 0 | Same |
| Storage files (post-stop) | **1,092** | **54** (23 live) | **−95.1%** |
| Dataset size (post-stop) | **15.202 MB** | **6.563 MB** | **−56.8%** |
| Average Parquet file size (post-stop) | ~14.3 KB | **127.4 KB** (183.4 KB live) | **~8.9× larger** |
| Write cycles / batches | 60 batches | 22 write cycles | −63.3% |
| Process CPU mean / peak (1 core %) | **83.23% / 115.4%** | **50.52% / 92.7%** | **−39.3% mean** |
| Process RSS mean / peak | **157.46 MB / 170.31 MB** | **131.49 MB / 181.42 MB** | −16.5% mean |
| Replay events / duration (run 1) | 29,003 / 7,180 ms | 31,597 / 4,851 ms | −32.4% time |
| Replay determinism (2 runs) | Identical SHA-256 | Identical SHA-256 (`1dac3aa8...`) | Same |
| Replay final books VALID / gaps | 6/6 / 0 | 6/6 / 0 | Same |

### Clock offset & separated latency (Phase 3 live smoke)

- **Clock sync (`GET /fapi/v1/time`, `min_rtt_midpoint_v1`, 5 samples):**
  `offset_ms = -162.339 ms` (local clock ahead of exchange), `uncertainty_ms = 98.293 ms`,
  `rtt_min_ms = 191.863 ms`, `offset_spread_ms = 4.723 ms`.
- **Separated latency stages:**

| Stage | Count | Sufficient (DQ gate ≥ 100) | p50 ms | p95 ms | p99 ms | max ms |
|---|---:|---|---:|---:|---:|---:|
| `observed_event_age` (includes clock skew) | 20,000 | Yes | 295.0 | 580.0 | 625.0 | 888.0 |
| `clock_corrected_one_way_delay` (estimate) | 20,000 | Yes | 457.339 | 742.339 | 787.339 | 1,050.339 |
| `queue_delay` (monotonic) | 20,000 | Yes | 30.421 | 736.487 | 759.268 | 796.954 |
| `processing` (monotonic) | 20,000 | Yes | 0.009 | 1.455 | 4.383 | 40.157 |
| `storage_write` (DQ monitor) | 21 | **No** | `null` | `null` | `null` | 1,606.272 |
| `storage_write` (store internal tracker) | 22 | Yes (min=1) | 94.3 | 764.257 | 1,606.272 | 1,606.272 |
| `event_to_storage_write` (buffered) | 20,000 | Yes | 3,722.0 | 17,460.0 | 22,596.0 | 25,204.0 |

Note how `observed_event_age` (295 ms p50) looked artificially ~162 ms faster than
`clock_corrected_one_way_delay` (457 ms p50) because the local clock was ~162 ms ahead
of Binance. That validates Phase 3's separation of observed age vs clock-corrected
estimate.

## 5. Honest limitations & open items

- **Queue delay burst (`max_queue_depth_observed=1104`, p95 `736.5 ms`):** during the 30 s
  run, bursts of `bookTicker` (~92% of events) + initial sync temporarily queued events
  inside Python's single processor task (no events dropped, queue cap 20,000). Disabling
  `bookTicker` (`book_ticker_enabled=false`) is available as an option but was kept ON in
  the default benchmark to compare apples-to-apples with Phase 2.
- **Storage internal tracker `min_samples`:** `MarketDataStore._write_latency` uses
  `LatencyTracker`'s default `min_samples=1`, whereas `DataQualityMonitor` enforces
  `stream.latency_min_samples=100` (so `dq.latency_ms.storage_write` correctly returned
  `null` percentiles at `count=21`).
- **Clock offset uncertainty is ~98 ms:** RTT to `fapi.binance.com` was ~192 ms from this
  network, so `clock_corrected_one_way_delay` remains an estimate assuming symmetric routing.
- **No forced live disconnect drill or multi-hour soak test:** reconnect, subscription
  restore, and book invalidation are unit-tested with mocked sockets/transitions; live
  smoke ran cleanly with 0 reconnects over 30.7 s.
- **UI not visually verified:** no frontend changes in Phase 3; Phase 2 UI visual check
  remains open.
- **Single venue, aggregated L2 only, paper/research only:** no Bybit/OKX streaming, no
  strategy-on-replay engine, no ML, no Rust hot path yet; live trading stays hard-locked.

## 6. Run instructions

```bash
bash scripts/run_checks.sh
.venv/Scripts/python.exe scripts/phase3_live_smoke.py --seconds 30
.venv/Scripts/python.exe scripts/phase3_live_smoke.py --seconds 30 --book-ticker off
```
