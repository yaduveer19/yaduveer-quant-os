# MARKET DATA STORAGE — Parquet datasets + DuckDB queries

Status: implemented in Phase 2 (`python/yq/storage.py`). Schema version **`0.2.0`**,
writer version `yq-marketdata-store/0.2.0`. Design decisions: D-009, D-023..D-027.

## 1. Goals

- Persist every normalized stream event and (optionally) the raw WebSocket frames.
- Never block or crash the live data path: bounded queues, single writer thread,
  explicit drop counters and data-quality incidents.
- Crash-safe files: write to `*.tmp`, then atomic rename; on start-up remove leftover
  temp files and quarantine unreadable Parquet files.
- Answer research queries with DuckDB over Parquet without loading the dataset into RAM.
- Historical data is never labelled live: stored `source` stays `ws_native` /
  `rest_snapshot`; replay output is labelled `REPLAY - NOT LIVE`.

## 2. On-disk layout

Default root: `data/market/` (config `stream.storage`, git-ignored). Override with
`store_root=` or env `YQ_DATA_DIR` (the data dir's parent is used by the app; the smoke
script uses a temp dir).

```
data/market/
  manifest.json
  norm/event_type=TRADE/venue=BINANCE/symbol=BTCUSDT/date=2026-12-21/part-<ts>-<id>.parquet
  norm/event_type=BOOK_DELTA/venue=BINANCE/symbol=BTCUSDT/date=2026-12-21/part-....parquet
  norm/event_type=BOOK_SNAPSHOT/venue=BINANCE/symbol=BTCUSDT/date=.../part-....parquet
  norm/event_type=BBO/venue=BINANCE/symbol=BTCUSDT/date=.../part-....parquet
  norm/event_type=MARK_PRICE/venue=BINANCE/symbol=BTCUSDT/date=.../part-....parquet
  raw/venue=BINANCE/date=2026-12-21/part-....parquet
  quarantine/<relative-path>            (corrupt files found during recovery)
```

- Partition key for normalized events: `event_type / venue / symbol / date` (UTC date
  taken from `exchange_ts_ms`; `receive_ts_ms` if exchange time is missing).
- Raw messages are partitioned only by `venue / date` (they include the payload text and
  ingest timestamps).
- `manifest.json` records schema version, writer version, partition layout and creation
  time. A schema-version mismatch is recorded as a data-quality incident (a warning, not
  a crash) so old datasets stay readable for replay.
- File names start with `part-`, use one row group per batch, Snappy compression by
  default, and are written via `.<name>.tmp` then `os.replace`.

## 3. Row schema

Common columns (`COMMON_FIELDS`):

| Column | Type | Notes |
|---|---|---|
| `schema_version` | string | `0.2.0` |
| `event_id` | string | envelope event id |
| `event_type` | string | `TRADE`, `BOOK_DELTA`, `BOOK_SNAPSHOT`, `BBO`, `MARK_PRICE` |
| `venue`, `market_type`, `symbol` | string | e.g. `BINANCE`, `PERP_USDT`, `BTCUSDT` |
| `instrument_id` | string | `BINANCE:PERP_USDT:BTCUSDT` |
| `exchange_ts_ms`, `receive_ts_ms`, `ingest_ts_ms` | int64 | kept separate, never merged |
| `sequence_id`, `prev_sequence_id` | int64 | update id / aggregate trade id where supplied |
| `stream`, `source` | string | e.g. `btcusdt@depth@100ms`, `ws_native` / `rest_snapshot` |
| `quality_status`, `quality_flags`, `quality_confidence` | string/string/float | envelope quality |
| `payload_json` | string | canonical JSON of the event payload |
| `ingest_seq` | int64 | writer's monotonic recording order; breaks replay ties |

Per-type extra columns (`EXTRA_FIELDS`):

- `TRADE`: `trade_id`, `first_trade_id`, `last_trade_id`, `px`, `qty`, `quote_qty`,
  `aggressor`, `buyer_maker`, `aggressor_source`, `transaction_ts_ms`.
- `BOOK_DELTA`: `first_update_id`, `last_update_id`, `prev_update_id`, `bids_json`,
  `asks_json`.
- `BOOK_SNAPSHOT`: `last_update_id`, `depth`, `bids_json`, `asks_json`, plus snapshot
  metadata columns (see `storage.py`).
- `BBO`: best bid/ask price and qty, update id, timestamps.
- `MARK_PRICE`: mark/index price, funding rate, next funding time, timestamps.

Raw dataset columns: `recv_ts_ms`, `route`, `stream`, `raw_json` (truncated at
`MAX_RAW_CHARS = 65536` characters), `source`, `symbol_hint`, `ingest_seq` and related
raw-capture metadata.

## 4. Writer model (single writer, bounded queues)

- `MarketDataStore` owns one background writer thread. All disk writes (batch build,
  Parquet write, rename, prune, manifest) happen on that thread only.
- Callers enqueue with `write_event(event)` / `write_raw(record)` (non-blocking by
  default). The runtime's storage callback calls from its event loop thread; the queue
  decouples it from disk latency.
- Batching: flush when `batch_size` (default 500) items are pending **or**
  `flush_interval_ms` (default 2000 ms) has elapsed since the first pending item.
  Events are grouped by partition and each group is one Parquet file per flush.
- Dedupe: normalized events are deduplicated by a key derived from the event
  (`event_type`, venue, market type, symbol, exchange time, sequence id / stream and
  payload hash) in a bounded in-memory seen-key cache. Duplicates are counted in
  `duplicates_ignored` and not written. The cache is bounded so memory cannot grow
  without limit (old keys are evicted; dedupe is best-effort across process restarts).
- Overflow: when a queue is full, the new item is dropped (never blocks the live path),
  `dropped_events` is incremented, a `QUEUE_OVERFLOW` incident is recorded once per
  episode, and the storage status becomes `DEGRADED`. The runtime watchdog mirrors this
  into the Data Quality monitor (`DROPPED_EVENTS` flag for the affected symbols /
  global overflow).
- Write failures are caught, counted (`errors`, `consecutive_errors`), retried on later
  flushes, and reported as `STORAGE_WRITE_FAILURE` incidents; the writer never silently
  loses data without a counter.

Config (`config/default.json` → `stream.storage`):

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Open the store and start the writer thread |
| `batch_size` | `500` | Max queued items before an early flush |
| `flush_interval_ms` | `2000` | Max time before an early flush |
| `queue_maxsize` | `50000` | Bounded pending queues (events and raw separately) |
| `raw_enabled` | `true` | Also persist raw WS frames |
| `compression` | `"snappy"` | Parquet compression |
| `retention_days` | `7` | Prune partitions older than N days (writer store only) |
| `max_bytes` | `2147483648` | Prune oldest partitions above this dataset size (writer store only) |
| `min_free_disk_mb` | `1024` | Below this free disk, status `LOW_DISK` and incident |
| `prune_interval_sec` | `300` | Prune check interval in the writer thread |

## 5. Recovery and retention

- On open (writer mode): scan for `*.tmp`, delete them, and read Parquet metadata of
  each data file (`pq.read_metadata`, no full data load). Unreadable files are moved to
  `quarantine/` and counted in `recovery.corrupt_quarantined`. Results are exposed in
  `status.recovery`.
- Prune: removes whole `date=` partitions older than `retention_days` and, if the
  dataset still exceeds `max_bytes`, removes the oldest partitions until under the cap.
  **Prune runs only when the store owns a writer (`start_writer=True`).** Read-only
  readers (`MarketDataStore(root=..., start_writer=False)`, used by `/api/storage/status`
  when the runtime does not own a store, replay and tests) never delete data.
- Status values: `HEALTHY`, `DEGRADED` (queue ≥ 90% or drops), `ERROR` (writer
  consecutive errors), `LOW_DISK`, `STOPPED`, `DISABLED`.

## 6. Read path (DuckDB)

- DuckDB runs in-process with `SET memory_limit='256MB'`, reading only the matching
  Parquet files (partition pruning from the glob path + WHERE filters). It is never used
  to load the whole dataset into Python memory.
- `query_events(event_type=None, symbol=None, start_ms=None, end_ms=None, limit=1000,
  offset=0, order="asc")` → rows with decoded `payload` (limit 1..200000).
- `query_features(...)` → feature/snapshot rows when present.
- `replay_dataset(event_types=None, symbols=None, start_ms=None, end_ms=None,
  batch_size=2000)` → iterator in **`exchange_ts_ms ASC, ingest_seq ASC`** order. Rows
  are fetched in batches, so replay of a large dataset streams.
- `get_storage_status()` → the payload exposed at `GET /api/storage/status` and embedded
  in `/api/state` and `/api/stream/status`: writer counters, queue depths, bytes, file
  count, latency stats, disk, retention settings, recovery info, recent incidents.

## 7. Measured behaviour (live smoke, 2026-12-21, 6 symbols, 30.28 s)

From `PHASE2_SMOKE_RESULTS.json`:

| Metric | Value |
|---|---|
| Status | `HEALTHY` |
| Normalized events written | 28,936 |
| Raw frames written | 28,460 |
| Batches | 60 |
| Files created | 1,092 |
| Dataset size | 15.202 MB (≈ 550 bytes/event normalized; raw adds more) |
| Dropped / duplicates / errors | 0 / 0 / 0 |
| Storage queue pending at end | 36 of 50,000 (0.07%) |
| Write latency (per batch) | p50 199.7 ms, p95 757.9 ms, p99 1,969.9 ms, max 1,969.9 ms (n=60) |
| Events processed by runtime | 28,001 (before the 1 s final flush, 28,936 written) |

Replay of the same dataset read 29,003 rows (including 6 `BOOK_SNAPSHOT` events written
by the runtime when it applied REST snapshots) and produced the same SHA-256 feature
digest on two runs (see `EVENT_REPLAY_SPEC.md` and `PHASE2_REPORT.md`).

## 8. Known limitations

- **Small files.** A 2 s flush interval with 5 event types × 6 symbols produces many
  small Parquet files (1,092 in 30 s, mostly `BBO` and raw). For long sessions, raise
  `batch_size` / `flush_interval_ms` or add a compaction job; not needed for Phase 2
  research volumes but should be improved before multi-day storage on this laptop.
- **In-memory dedupe cache is bounded** (LRU-style). Duplicates after the cache evicts
  an old key, or across restarts, are not detected. Replay output is still
  deterministic for a given dataset.
- **No hourly sub-partitions and no checksums on data files**; the manifest records the
  schema and layout only. Integrity is checked by Parquet metadata, not per-row hashes.
- **Single process / single writer.** Two writers pointing at the same root are not
  supported (no file lock). Use one runtime per store root.
- **Retention default is 7 days / 2 GB**; research datasets need explicit config and
  export before prune.
- **Disk guard is advisory:** `LOW_DISK` + incident, writes continue unless the OS
  fails; there is no hard stop on disk full.
- Metadata-sidecar files per `_schema.json` from the Phase 0 draft were not implemented;
  the schema version lives in the manifest and in every Parquet row.
