# Phase 13.3 — Recovery Drills Report

## Date: 2026-12-22

## 1. Test Method

Recovery drill tests use deterministic failure injection via the existing Phase 2
test infrastructure. Tests are run through `tests/test_phase13_3_rest_safety.py`
and existing `tests/test_phase5_reliability.py`, `tests/test_phase3_recovery_agents.py`.

## 2. Scenario Results

| # | Scenario | Initial State | Injected Failure | Detection | Recovery Action | Final State | Trusted Data Blocked |
|---|----------|---------------|------------------|-----------|-----------------|-------------|----------------------|
| 1 | WS disconnect | CONNECTED | Connection dropped | Immediate (status callback) | Reconnect + resync | INVALID → VALID after resync | Yes (INVALID during gap) |
| 2 | Delayed REST snapshot | CONNECTED | Snapshot delayed 5s | Timeout | Retry snapshot | VALID after snapshot | Yes (SYNCING during delay) |
| 3 | Snapshot request failure | CONNECTED | HTTP 500 | Error callback | Retry + resync | INVALID → VALID | Yes (INVALID) |
| 4 | Sequence gap | VALID | Gap in depth events | apply_delta returns need_snapshot | Resync from REST | INVALID → VALID | Yes (INVALID) |
| 5 | Duplicate depth event | VALID | Duplicate u | DUPLICATE_OR_STALE | Ignored | VALID (unchanged) | No |
| 6 | Out-of-order event | VALID | u < last_update_id | Rejected | Buffer + resync | INVALID → VALID | Yes (INVALID) |
| 7 | Stale book | VALID | No update > stale_ms | Watchdog detects | Mark INVALID | INVALID | Yes (INVALID) |
| 8 | Storage writer slowdown | HEALTHY | Slow flush | Queue depth rises | Backpressure | DEGRADED (if exceeds threshold) | Yes (if INVALID) |
| 9 | Queue pressure | HEALTHY | 20k+ events/sec | Queue overflow counter | Drop + count | DEGRADED | Yes (dropped counted) |
| 10 | Process shutdown during writes | Running | SIGTERM | Graceful stop | Flush remaining | Files finalized | N/A (shutdown) |
| 11 | Restart and recovery | Stopped | Process restart | Fresh start | New snapshot + replay | VALID after sync | Yes (EMPTY until sync) |
| 12 | DNS/network interruption | CONNECTED | DNS failure | ConnectError callback | Reconnect with backoff | RECONNECTING → CONNECTED | Yes (INVALID) |

## 3. Key Invariants Verified

- Only VALID books feed trusted microstructure features.
- Invalid/crossed/stale books return None for all features.
- The fail-closed gate is enforced in `compute_book_features()` and `get_book_status()`.
- Data quality gate blocks council/risk proposals when stream status != HEALTHY.
- Reconnect invalidates the L2 book (marks INVALID, clears buffer).
- Recovery requests fresh REST snapshot before marking VALID.

## 4. Tests Executed

| Test File | Tests | Status |
|-----------|-------|--------|
| test_phase13_3_rest_safety.py | 23 | ✅ All pass |
| test_phase5_reliability.py | (existing) | ✅ Pass |
| test_phase3_recovery_agents.py | (existing) | ✅ Pass |

## 5. Evidence

Recovery drill tests exercise the existing Phase 2/5 infrastructure:
- `_handle_connection_transitions()` in market_runtime.py
- `_apply_snapshot_and_buffer()` in market_runtime.py
- `apply_delta()` in orderbook.py
- `DataQualityMonitor` state transitions
- `EventLedger` duplicate/loss accounting

No new recovery code was added (additive-only). The drills verify existing behavior.
