# Phase 14.1 — Storage and Replay Report

Checked: 2026-12-23

## Integration with existing storage

- Normalized Order Flow MCP events are written through the existing `MarketDataStore` (`python/yq/storage.py`): Parquet persistence, DuckDB querying, bounded write queue, batch writes, schema handling of unknown event types via common fields + `payload_json`.
- Provider provenance is preserved in every stored event (`provider=mcp_orderflow`, `venue=ORDERFLOW_MCP`, `source_ref` tool + request id).
- Writes use the existing batch writer configuration; the runtime feeds a bounded queue (`queue_maxsize: 5000`) and a single consumer thread so there is one writer per store.
- When attached to QuantOS, the runtime reuses the service's `MarketDataStore`; when standalone it creates its own store under `data/market_orderflow` (`storage.root_subdir`). Duplicate events are filtered by the normalizer before enqueue, and the store's own dedup/validation still applies.

## Live storage evidence (`BENCHMARK.json`)

Bounded 31.85 s live run with BTC/ETH/SOL, storage root = temporary directory (not part of the repository):

| Metric | Value |
|---|---|
| Events normalized | 63 |
| Events written (`events_written`) | 63 |
| Events rejected by storage | 0 |
| Events dropped (queue) | 0 |
| Raw events written | 0 (`raw_enabled: false`) |
| Parquet files written | 15 |
| Store status at end | `HEALTHY` |
| Write latency samples | 1 (batched flush at shutdown): 1744.8 ms |

Honest note: write latency has only one sample (the final batched flush during shutdown); p95/p99 are not statistically meaningful from this run. The 50-event batch / 400 ms flush interval meant events were flushed in the final batch at stop.

## Replay and determinism (unit-verified)

Test `test_storage_roundtrip_and_replay_determinism` writes normalized MCP events into a real `MarketDataStore` (temp dir), reads them back, runs the existing replay (`yq.replay.replay_dataset`), and checks:

- Stored events round-trip with symbol, event type, provider/venue provenance intact.
- Replay returns `ok`, `label = "REPLAY - NOT LIVE"`, `mode = "REPLAY"`, `source = "replay"`.
- Two replay runs produce the same `feature_digest_sha256` (deterministic feature calculation).
- Stored data is labelled replay, never live.

## Data-scope integrity

- Only live observations collected during this run are stored in the benchmark temp store. No historical data is claimed to exist beyond what was actually received.
- Existing historical Parquet data in the repository's `data/` folder is untouched.
- Benchmark temp storage lives outside the repository and is not committed.

Status: **PARTIAL** — storage write path live-verified (63/63 stored, 0 dropped); replay verified by deterministic unit test; live replay of captured MCP benchmark events was not executed (temp store); write-latency sample count is insufficient for percentile claims.
