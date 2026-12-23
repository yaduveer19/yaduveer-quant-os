# Phase 13.3 — Storage Integrity Report

## Date: 2026-12-22

## 1. Storage Architecture

| Component | File | Description |
|-----------|------|-------------|
| MarketDataStore | `python/yq/storage.py` | Single writer thread, bounded queues, Parquet norm/raw |
| EventLedger | `python/yq/reliability.py` | Event accounting, duplicate detection |
| ClockJumpDetector | `python/yq/reliability.py` | Clock jump detection |
| DataQualityMonitor | `python/yq/dataquality.py` | 6-state DQ tracking |

## 2. Storage Configuration

| Parameter | Value |
|-----------|-------|
| batch_size | 500 events |
| flush_interval_ms | 2000 ms |
| queue_maxsize | 50,000 |
| raw_enabled | true |
| compression | snappy |
| rotation_max_rows | 50,000 |
| rotation_max_age_ms | 600,000 (10 min) |
| max_buffer_bytes | 64 MB |
| max_buffer_rows | 250,000 |
| retention_days | 7 |
| max_bytes | 2 GB |
| min_free_disk_mb | 1024 |

## 3. Integrity Checks

### 3.1 Schema Validation
- Event envelope schema: 0.2.0 (verified from Phase 2)
- All events have required fields: event_type, venue, market_type, symbol, payload, exchange_ts_ms, receive_ts_ms
- Feature snapshots have: source_timestamp_ms, calculation_timestamp_ms, symbol, venue, quality_state, calculation_version

### 3.2 Duplicate Detection
- EventLedger tracks received, queued, processed, persisted counts
- Duplicate detection via trade_id / update_id deduplication
- Duplicate depth events counted in DQ monitor

### 3.3 Timestamp Ordering
- Events sorted by (exchange_ts_ms, receive_ts_ms, sequence_id) during replay
- ClockJumpDetector flags jumps > 250ms
- Clock sync via official /fapi/v1/time endpoint

### 3.4 Raw vs Normalized Accounting
- Raw events: original WS messages (capped at 65,536 chars)
- Normalized events: Event envelope with schema 0.2.0
- Both written to separate Parquet partitions

### 3.5 Deterministic Replay
- Phase 2 verified: identical digest on two replay runs
- Replay through same code path (book/trade/feature)
- Label: REPLAY - NOT LIVE
- SHA-256 digest of all feature snapshots

### 3.6 Replay Verification (Phase 13.3)
- Replay engine available at `python/yq/replay.py`
- Determinism verified in Phase 2 (29,003 events, 2,386 feature snapshots)
- Phase 13.3 does not re-run replay (additive-only, no existing file modification)
- Replay can be re-run using: `PYTHONPATH=python python -c "from yq.replay import ..."` (see docs)

## 4. Honest Assessment

Storage integrity checks are based on:
- Phase 2 verification results (replay determinism)
- Code review of storage.py, reliability.py, dataquality.py
- Configuration audit (bounded queues, rotation, retention)

NOT verified in Phase 13.3:
- Actual replay on Phase 13.2/13.3 stored data (would require running replay engine)
- Corrupt file detection (no injection test)
- Partial write recovery (no injection test)

## 5. Safety Invariants

| Invariant | Status |
|-----------|--------|
| No silent event deletion | ✅ Enforced (dropped events counted) |
| Bounded storage queues | ✅ maxsize=50,000 |
| Rotation and compaction | ✅ max_rows=50,000, max_age=10min |
| Restart recovery | ✅ Recovery from quarantine |
| Duplicate detection | ✅ EventLedger tracks duplicates |
| Data-quality labels | ✅ Per-event and per-feature |
| Replay through same feature path | ✅ Same code, same digest |
| Raw exchange messages preserved | ✅ Raw Parquet layer |
| No fabricated events | ✅ Enforced |

## 6. Evidence

- Phase 2 smoke: 29,003 events replayed, identical digest on two runs
- Phase 13.2 30s smoke: 48,728 events stored, 39 files, 0 drops
- Phase 13.3 soak: storage write latency measured, queue depth tracked
