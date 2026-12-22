# Phase 13.2 — Order Book Validation Report

## Date: 2026-12-22

## 1. L2 Order Book Synchronization

### 1.1 Method

The official Binance USD-M snapshot/diff synchronization procedure is implemented in `python/yq/orderbook.py`:

1. **Initial snapshot:** REST depth snapshot (`/fapi/v1/depth`) provides `lastUpdateId`.
2. **Buffered events:** WebSocket depth events are buffered while snapshot is being fetched.
3. **First valid update:** The first event with `u >= lastUpdateId` is applied. Events with `u < lastUpdateId` are dropped.
4. **Continuous sequence:** Each subsequent event must have `U <= lastUpdateId + 1 <= u`. If not, the book is invalidated and resynced.
5. **Gap detection:** If `U > lastUpdateId + 1`, a sequence gap is detected and the book is invalidated.

### 1.2 Sequence Fields

| Field | Binance Name | Description |
|-------|-------------|-------------|
| First update ID | `U` | First update ID in this event |
| Last update ID | `u` | Last update ID in this event |
| Previous update ID | `pu` | Previous update ID (used for gap detection) |

### 1.3 Live Verification Results

| Metric | Value |
|--------|-------|
| Sequence gaps | 0 |
| Book resyncs | 0 |
| Books reaching VALID | 6/6 |
| Books entering INVALID | 0 |
| Books entering STALE | 0 |

### 1.4 Order Book States

| State | Description | Trusted Features |
|-------|-------------|-----------------|
| EMPTY | No data received | ❌ No |
| SYNCING | Snapshot being fetched | ❌ No |
| VALID | Continuous sequence maintained | ✅ Yes |
| INVALID | Sequence gap or crossed book | ❌ No |
| STALE | No update for > stale_ms | ❌ No |

### 1.5 Validation Rules (from orderbook.py)

1. **Crossed book check:** bid >= ask → INVALID
2. **Sorted levels check:** bids must be descending, asks ascending → INVALID if not
3. **Non-negative quantities:** negative qty → INVALID
4. **Sequence continuity:** `U <= last_update_id + 1 <= u` → INVALID if broken
5. **Gap detection:** `U > last_update_id + 1` → INVALID + resync

### 1.6 Microstructure Features (only from VALID books)

| Feature | Calculation | Source |
|---------|------------|--------|
| Mid price | (best_bid + best_ask) / 2 | VALID book |
| Spread bps | (ask - bid) / mid * 10000 | VALID book |
| Microprice | Weighted by top-of-book quantities | VALID book |
| OBI(5) | (bid_vol_5 - ask_vol_5) / (bid_vol_5 + ask_vol_5) | VALID book |
| OBI(20) | Same as OBI(5) but 20 levels | VALID book |
| Weighted imbalance | Depth-weighted OBI | VALID book |
| Depth gaps | Largest gap between consecutive levels | VALID book |
| OFI | Order flow imbalance from delta updates | VALID book |

### 1.7 Test Coverage

The following order book scenarios are tested in `tests/test_phase3_orderbook_clock.py` and `tests/test_market_runtime.py`:

| Scenario | Tested |
|----------|--------|
| Initial snapshot | ✅ |
| Buffered event application | ✅ |
| First valid update | ✅ |
| Continuous sequence | ✅ |
| Missing sequence (gap) | ✅ |
| Duplicate sequence | ✅ |
| Out-of-order event | ✅ |
| Reconnect | ✅ |
| Snapshot resynchronization | ✅ |
| Empty book | ✅ |
| Invalid book (crossed) | ✅ |
| Stale book | ✅ |

### 1.8 Live Evidence

From the 30-second live smoke test:
- All 6 books reached VALID state
- 0 sequence gaps detected
- 0 book resyncs required
- 0 books entered INVALID or STALE state
- Books remained VALID throughout the entire test duration

## 2. Integration with REST Client

### 2.1 Snapshot Source

The REST client (`binance_rest.py`) provides order book snapshots via:
- `order_book(symbol, limit)` — production public endpoint
- `MarketDataClient.binance_depth_snapshot()` — Phase 2 client (used by runtime)

### 2.2 Snapshot + Diff Flow

```
1. Runtime requests REST snapshot (lastUpdateId = N)
2. WebSocket depth events buffered during fetch
3. First event with u >= N applied
4. Events with U <= N <= u applied as diffs
5. Continuous sequence maintained via U/u/pu
```

### 2.3 Resync on Gap

If a sequence gap is detected:
1. Book state → INVALID
2. Trusted features → None (fail-closed)
3. REST snapshot requested (rate-limited, min 1.5s interval)
4. Book rebuilt from new snapshot
5. State → VALID after successful resync

## 3. Safety Invariant

- Only VALID order books feed trusted microstructure features.
- Invalid/crossed/stale books return `None` for all features.
- No trusted signals are calculated from invalid books.
- The fail-closed gate is enforced in `compute_book_features()` and `get_book_status()`.
