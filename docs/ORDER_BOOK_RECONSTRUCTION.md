# ORDER BOOK RECONSTRUCTION — aggregated L2 book, sync state machine, microstructure features

Status: implemented in Phase 2 (`python/yq/orderbook.py`, `python/yq/microstructure.py`,
`python/yq/tradeflow.py`, orchestration in `python/yq/market_runtime.py`). Decisions:
D-004 (L2 is not L3), D-025, D-026.

## 1. Data level

- Source: Binance USD-M `<symbol>@depth@100ms` (diff depth) plus
  `GET /fapi/v1/depth?symbol=<symbol>&limit=1000` (REST snapshot).
- This is **aggregated L2 (market by price)**. No order IDs, no individual queue
  position, no L3. The word "L3" is never used for any field or UI label.
- Prices and quantities are kept as `Decimal` inside the book; zero quantity removes a
  level. Outputs are converted to floats for features/API only after the book is valid.

## 2. Official sync rules (as implemented)

The official Binance "How to manage a local order book correctly" procedure:

1. Open the depth stream and buffer events.
2. Request the REST snapshot (`lastUpdateId`, `bids`, `asks`).
3. Drop events with `u < snapshot.lastUpdateId`.
4. The first processed event must satisfy `U <= snapshot.lastUpdateId <= u`.
5. Every subsequent event must have `pu` equal to the previous event's `u`.
6. Apply each event's levels as absolute quantities; `0` removes; removing a level that
   does not exist locally is normal and ignored (counted as duplicates/ignored).

## 3. Book state machine (`LocalOrderBook`)

States: `EMPTY` → `SYNCING` → `VALID`; `INVALID` on any integrity failure.

| Transition | Trigger |
|---|---|
| `EMPTY` → `SYNCING` | Deltas arrive with no snapshot; deltas are buffered in a bounded deque (`delta_buffer_max = 5000`) |
| `SYNCING` → `VALID` | Snapshot applied, stale events (`u < lastUpdateId`) dropped, first bridging event satisfies `U <= snapshot id <= u`, book is non-crossed and sorted |
| `VALID` → `VALID` | Next event has `pu == previous u`; levels updated in place, `last_update_id = u` |
| `VALID` → `INVALID` | Sequence gap (`pu != prev u` or `U > prev u + 1`), crossed book (best bid ≥ best ask), unsorted/invalid levels, or an impossible event |
| `SYNCING` → `INVALID` | Snapshot cannot be bridged, snapshot itself is crossed/invalid, or buffered data fails validation |
| any → `INVALID` | Explicit invalidation by the runtime on resync failure |

Snapshot application (performed by the runtime, then handed to the book):

1. Parse bids (sorted descending) and asks (sorted ascending) with strict validation:
   prices > 0, quantities ≥ 0, finite, no duplicate price levels; crossing is rejected.
2. Drop buffered deltas with `u < snapshot.lastUpdateId`.
3. Validate the remaining buffer against the official rule 4 and `pu` chaining. If a
   valid bridge exists, apply the bridge and all following valid deltas; otherwise the
   book stays `INVALID` and a new snapshot will be requested.
4. The book is stored in `Decimal` with at most `book_max_levels = 2000` levels per side
   (`book_snapshot_limit = 1000` from REST).

Gap handling / resync (`MarketDataRuntime`):

- A gap marks the book `INVALID`, increments `sequence_gaps`, records a `SEQUENCE_GAP`
  flag in DQ and schedules a REST snapshot. Snapshot requests are rate-limited to one
  per `resync.min_interval_ms = 1500` per symbol; at most one request is in flight per
  symbol (the request runs in a thread executor and returns to the loop).
- Deltas arriving while the snapshot is in flight are buffered (bounded).
- A successful snapshot resets the path state, and the book replays the buffer according
  to the official rules. Each snapshot is also persisted as a `BOOK_SNAPSHOT` event,
  making recorded sessions replayable.
- Crossed or unsorted books are marked `INVALID`; the microstructure module
  (`compute_book_features`) returns an all-null feature set with `book_status="INVALID"`
  when any validation flag is present, so **no trusted feature is produced from an
  invalid book**.

Trusted getters: `get_best_bid()`, `get_best_ask()`, `get_order_book(view_depth)`,
`get_book_status()`, `get_depth()`, `mid_price()`, `spread()` return `None`/empty when
the state is not `VALID` or the book is crossed. `get_book_status()` returns `VALID`
only for a valid, non-crossed, correctly ordered book.

Book status payload (exposed in `/api/stream/symbol`):

```
status, valid, reason, last_update_id, snapshot_update_id, applied_updates,
sequence_gaps, resync_requests, duplicates_ignored, levels_bid, levels_ask,
last_event_ts_ms, last_receive_ts_ms, last_snapshot_ts_ms, data_level="L2_AGGREGATED"
```

## 4. Microstructure features (`microstructure_v1`)

Pure functions over `(price, qty)` levels; `CALC_VERSION = "microstructure_v1"`.
Units: prices in quote currency, quantities in base units, ratios dimensionless, bps
for rates/gaps. All functions are deterministic and tested in
`tests/test_microstructure.py`. Formula IDs refer to `QUANT_FORMULA_CATALOG.md` where a
matching formula exists; the implemented function is the source of truth.

| Feature | Definition / notes |
|---|---|
| `best_bid`, `best_bid_qty`, `best_ask`, `best_ask_qty` | Top of book from the validated L2 view |
| `mid` | `(best_bid + best_ask) / 2` |
| `spread` | `best_ask - best_bid` |
| `spread_bps` | `spread / mid * 10000` |
| `microprice` | `(best_ask * best_bid_qty + best_bid * best_ask_qty) / (best_bid_qty + best_ask_qty)` (size-weighted, QF microprice family); `None` if top sizes are zero |
| `microprice_dev_bps` | `(microprice - mid) / mid * 10000` |
| `bid_depth_5`, `ask_depth_5`, `bid_depth_20`, `ask_depth_20` | Sum of quantities in top 5 / 20 levels per side |
| `obi_5`, `obi_20` | Order book imbalance `(bid_depth - ask_depth) / (bid_depth + ask_depth)` over top 5 / 20 levels (range −1..1) |
| `weighted_imbalance_20` | Depth-weighted imbalance over top 20 levels: each level weighted by `1/rank` (deeper levels count less); see `weighted_depth_imbalance` |
| `levels_bid`, `levels_ask` | Number of levels in the validated view |
| `bid_gap_max_bps`, `bid_gap_avg_bps`, `ask_gap_max_bps`, `ask_gap_avg_bps`, `gap_max_bps`, `gap_count_over_threshold`, `gap_threshold_bps` | Liquidity gaps: relative distance between consecutive price levels inside the top 20 (default threshold 10 bps) |
| `ofi_last`, `ofi_steps_20`, `ofi_cumulative` | Order Flow Imbalance from top-of-book changes (price/size rule of Cont–Kukanov–Stoikov, computed in `ofi_from_top`/runtime): per-update contribution, rolling 20-step sum and session cumulative |
| `update_rate_per_sec` | Book update rate over a rolling window (`update_rate`) |
| `depth_changes_*` | Top-N depth change metrics from `depth_changes` (net bid/ask size changes between snapshots) |

Missing/invalid handling: if the book is not valid, `compute_book_features` returns the
full feature dict with `None` values, `book_status="INVALID"`, and validation flags
(`NO_BOOK`, `BAD_LEVEL`, `UNSORTED`, `CROSSED`, `EMPTY_BOOK`). Depth sum ignores
non-positive sizes; it never fills missing data silently.

`agents.py` reports `calc_version = "agents_v1.1+microstructure_v1"` and attaches a
provenance block (`source`, `venue`, `symbol`, `event_ts_ms`, `receive_ts_ms`,
`feature_ts_ms`, `book_status`, `calc_version`) to feature snapshots, agent proposals and
council decisions.

## 5. Trade flow (`tradeflow_v1`, separate from book OFI)

Source: `aggTrade`. `CALC_VERSION = "tradeflow_v1"`. Aggressor side uses the exchange
flag (`m`), never inferred: `m=false` → `BUY`, `m=true` → `SELL`, missing → `UNKNOWN`
(not counted as buy or sell; counted as `unknown_side_trades`).

Rolling windows: 1 s, 5 s, 60 s (`windows_ms`). Per window: `buy_volume`,
`sell_volume`, `delta = buy - sell`, `trade_count`, `buy_trade_count`,
`sell_trade_count`, `trade_intensity_per_sec`, `buy_sell_ratio`, `vwap`-style averages
where computed. Session totals: `buy_volume_total`, `sell_volume_total`, `delta_total`,
`cvd` (cumulative volume delta = cumulative signed aggressor volume), `trade_count_total`,
`unknown_side_trades`, `large_trades` count where seeded.

Trade dedupe: aggregate trade IDs (`a`) are remembered in a bounded set; a duplicate or
out-of-order ID is counted (`duplicate_trades` / `trade_gaps`) and not double-counted.
A missing ID between two trades is counted as `trade_sequence_gaps` and raises a DQ
flag (`TRADE_SEQUENCE_GAP` / `SEQUENCE_GAP` with its TTL) but does not invalidate the
book. Trade delta/CVD are shown separately from book OFI everywhere; they are never
summed together.

## 6. Verified against live data (2026-12-21)

- 30 s smoke, 6 symbols: all books `VALID` from the first snapshot; 0 sequence gaps,
  0 resyncs, 0 duplicate/invalid levels; 1,745 `BOOK_DELTA` events applied across 6
  books; book update ids matched the exchange `u`/`pu` chain throughout.
- Example snapshot at the end of the smoke (BTCUSDT): bid 44,793.6 / ask 44,793.7,
  spread 0.0223 bps, OBI(20) −0.029, 1,689 bid / 1,845 ask levels, feed age 502 ms.
- Unit tests cover: official bridge rule, `u < snapshot` drop, `pu` chain, zero-qty
  removal, removing absent level, crossed book, unsorted levels, negative/invalid
  levels, buffer overflow, snapshot failure, gap → INVALID → resync → VALID, duplicate
  delta, malformed frames, and every microstructure edge case.

## 7. Limitations

- Aggregated L2 only, 100 ms depth push; no true tick-by-tick book state between pushes.
- Snapshot depth is 1,000 levels per side; the book holds at most 2,000 per side. Levels
  beyond the snapshot are unknown until the next resync.
- The stale-level heuristic (levels outside the snapshot range) is not implemented;
  official rule-only maintenance is used, matching the documented procedure.
- During a resync the book is INVALID/SYNCING and no trusted features are produced for
  that symbol; this is intentional (fail-closed) but means brief unavailability on
  network hiccups.
- OFI is computed from top-of-book changes seen at the 100 ms push rate, not from
  individual order arrivals.
- Iceberg/hidden-liquidity inference is not part of Phase 2.
