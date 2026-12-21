# PHASE 5 — RECOVERY SPECIFICATION

Covers restart, crash, interrupted flush, disconnects and network/API failures. The
rule is conservative: uncertain state is never presented as current market state.

## 1. Recovery matrix

| Failure | Detected by | Action | Evidence |
|---|---|---|---|
| WebSocket drop | recv error/`None`/`RECV_TIMEOUT` | state `DISCONNECTED`; public-route loss marks every book `INVALID` (`WS_DISCONNECT`), clears buffered deltas and path state | `test_phase3_*`, lifecycle log |
| Reconnect | connection loop | backoff+jitter, state `RECONNECTING → CONNECTED`; book stays `INVALID`; fresh REST snapshot requested (`WS_RECONNECT`) | `test_phase5_reliability.py::test_connector_retry_limit_lifecycle_and_health` |
| Retry cap reached | `max_retries` | loop stops, `MAX_RETRIES_EXCEEDED`, `retries_exhausted` counter, error callback | same test |
| Sequence gap | `pu != last_update_id` | book `INVALID`, `sequence_gap` counter, snapshot resync (min interval 1.5 s) | `test_phase3_orderbook_clock`, Phase 2 tests |
| Snapshot rejected | malformed/crossed snapshot | stays `EMPTY`/`INVALID`, reason recorded, no trusted values | orderbook tests |
| Clock jump | consecutive offsets differ ≥ `clock_jump_ms` | `CLOCK_JUMP` incident + ledger record; offset still exposed with uncertainty | `test_clock_health_and_jump_detection` |
| Storage write failure | exception in write cycle | events counted in `dropped_events` and ledger `STORAGE_WRITE_FAILURE`; status `ERROR`; writer retries next cycle | `test_storage_write_failure_is_recorded_as_drop_not_success` |
| Low disk | `shutil.disk_usage` < `min_free_disk_mb` | status `LOW_DISK` → reliability `UNHEALTHY`; no silent writes | `test_storage_low_disk_status_and_flush_confirmation` |
| Interrupted flush | leftover `.tmp` | removed on next open (`recovery.tmp_removed`) | `test_storage_restart_recovery_and_replay_determinism` |
| Corrupt Parquet | `pq.read_metadata` fails | moved to `quarantine/` (`corrupt_quarantined`) and excluded from replay | same test |
| Process restart | new process | streams reinitialize; books start `EMPTY`; a fresh snapshot is required; storage reopened and recovered | same test + `recovery.books_need_snapshot` in the report |
| Exchange REST failure | client error/timeout | runtime records incident, retries snapshot; DQ stays `CONNECTING`/`STALE`; strategies abstain | Phase 2/3 runtime tests |

## 2. Ordering of recovery

1. Stop accepting new events into the book path for the affected symbol.
2. Invalidate the book immediately (never continue with a possibly corrupt book).
3. Clear buffered deltas and derived path state (top-of-book, OFI steps, update rate).
4. Request a REST snapshot (rate-limited).
5. Buffer incoming diffs while the snapshot is in flight.
6. Apply snapshot, drop `u < lastUpdateId`, require `U <= lastUpdateId <= u`.
7. Publish `VALID` only after the bridge delta applies and the structure check passes.

## 3. Restart semantics

- Pre-crash book state is never treated as current. Books restart `EMPTY`.
- DQ restarts `CONNECTING`/`DISCONNECTED` with `runtime not started` until the loop runs.
- Storage reopens existing partitions, removes `.tmp` files, quarantines corrupt files,
  regenerates the manifest, and continues appending (no history deletion).
- Ledger counters reset per process; the report states "since process start".
- Paper account state is restored by the existing Phase 1 store (unchanged).
- No orders are possible during recovery: there is no order route at all.

## 4. Shutdown semantics

`MarketDataRuntime.stop()` / `shutdown()`: stop the connector, signal the async loop,
drain queued events for up to 2 s, cancel tasks, then flush storage for up to 5 s. The
storage flush forces all buffered partitions to disk and confirms completion; pending
counters are exposed, so an unfinished flush is visible rather than assumed.

## 5. Replay after recovery

Recorded data (normalized events + `BOOK_SNAPSHOT`) can rebuild the same books without
network access. Runtime persists each applied REST snapshot as a `BOOK_SNAPSHOT` event
(`stream="rest_snapshot"`), which is what makes post-crash replay deterministic.

## 6. What is not covered

- No forced real disconnect was injected during a live 45 s smoke (unit tests cover the
  state machine with stub connectors and frames).
- No multi-hour soak or power-loss test was run in this phase.
- File-system journal behaviour is trusted (atomic rename), not tested against hardware
  failure.
