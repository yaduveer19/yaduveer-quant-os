# DATA QUALITY SPEC — states, flags, reasons, latency, fail-closed gates

Status: implemented in Phase 2 (`python/yq/dataquality.py`, `python/yq/market_runtime.py`,
agent gate in `python/yq/agents.py`). Schema version `0.2.0`.

## 1. Principles

1. Data quality is explicit and visible; nothing is silently repaired or filled.
2. Only `HEALTHY` streaming data may be used as trusted evidence by agents, the Signal
   Council and the Risk Engine. Every other state is fail-closed.
3. Every counter is monotonic per session; flags are time-limited (`flag_ttl_ms`).
4. Exchange time and local receive time stay separate; latency is measured, not assumed.
5. A malformed message, disconnect, queue overflow or storage failure is an incident
   with a counter and, where possible, a reason code.

## 2. Symbol feed states

| State | Meaning | Trusted for signals? |
|---|---|---|
| `CONNECTING` | Connection starting, no events yet, or book `EMPTY`/`SYNCING` | No |
| `HEALTHY` | Connection up, book `VALID`, depth and trade feeds fresh within thresholds, no active invalidating/degrading flags | **Yes** |
| `DEGRADED` | Healthy core, but a non-blocking problem is active: mark-price or book-ticker stale, queue overflow/drops, malformed message, parse error, storage write failure, out-of-order event, trade sequence gap | No (fail-closed) |
| `STALE` | Depth or trades older than their thresholds, or missing | No |
| `DISCONNECTED` | WebSocket disconnected/stopped | No |
| `INVALID` | Book invalid, active `SEQUENCE_GAP`/`BOOK_INVALID`, or unknown symbol | No |

Status decision order (first match wins), from `DataQualityMonitor.symbol_status`:

1. Connection `DISCONNECTED`/`STOPPED` → `DISCONNECTED`, reason `WS_<STATE>`.
2. Book `INVALID` → `INVALID`, reason `BOOK_INVALID`.
3. Active flag `SEQUENCE_GAP` or `BOOK_INVALID` → `INVALID`, reasons = those flags.
4. Connection `CONNECTING` and no stream events yet → `CONNECTING`, reason
   `NO_EVENTS_YET`.
5. Book `EMPTY`/`SYNCING` → `CONNECTING`, reason `BOOK_EMPTY` / `BOOK_SYNCING`.
6. Depth age > `stale_ms.depth` (or no depth) / trades age > `stale_ms.trades` (or no
   trades) → `STALE`, reasons `DEPTH_STALE`, `NO_DEPTH_DATA`, `TRADES_STALE`,
   `NO_TRADE_DATA`.
7. Otherwise any degrading condition → `DEGRADED` with reasons (see below).
8. Else `HEALTHY`, reasons `[]`.

Feed age uses the exchange event timestamp when present, else receive time:
`age = now − last_event_ts_ms` (fallback `last_receive_ts_ms`). `feed_age_ms` in the API
is the depth age (or trades age when depth is missing).

## 3. Thresholds and configuration

| Key | Default | Used for |
|---|---|---|
| `stream.stale_ms.depth` | 5000 ms | Depth freshness (status `STALE`) |
| `stream.stale_ms.trades` | 10000 ms | Trades freshness (status `STALE`) |
| `stream.stale_ms.mark_price` | 12000 ms | Mark-price staleness (status `DEGRADED`, reason `MARK_PRICE_STALE`) |
| `stream.stale_ms.book_ticker` | 5000 ms | Book-ticker staleness (status `DEGRADED`, reason `BOOK_TICKER_STALE`) |
| `stream.flag_ttl_ms` | 15000 ms | Lifetime of counters-as-flags (`SEQUENCE_GAP`, `QUEUE_OVERFLOW`, `DROPPED_EVENTS`, `MALFORMED_MESSAGE`, `PARSE_ERROR`, `STORAGE_WRITE_FAILURE`, `OUT_OF_ORDER`) |
| `stream.resync.min_interval_ms` | 1500 ms | Rate limit of resync snapshot requests |
| `stream.reconnect.*` | base 500, max 30000, jitter 0.25 | Reconnect backoff |

Connection-level DQ states: DQ `connection.state` is one of `CONNECTED`, `CONNECTING`,
`DISCONNECTED`, `STOPPED`, with `since_ms` and `reason`. The runtime starts with
`DISCONNECTED` ("runtime not started") and never reports live data while not running.

## 4. Flags, reasons and incidents

**Active flags** (per symbol, with TTL; also reported in `flags` lists):

| Flag | Source | Effect |
|---|---|---|
| `SEQUENCE_GAP` | Depth gap / `pu` mismatch | `INVALID` while active; triggers resync |
| `BOOK_INVALID` | Book integrity failure | `INVALID` while active |
| `QUEUE_OVERFLOW` | Runtime event queue full or storage queue full | `DEGRADED` |
| `DROPPED_EVENTS` | Events dropped by runtime or storage | `DEGRADED` |
| `MALFORMED_MESSAGE`, `PARSE_ERROR` | Frame/payload cannot be parsed | `DEGRADED`; global malformed counter also increments for frames with no known symbol |
| `STORAGE_WRITE_FAILURE` | Store incident callback | `DEGRADED` |
| `OUT_OF_ORDER` | Out-of-order event detected | `DEGRADED` |
| `TRADE_SEQUENCE_GAP` | Aggregated trade ID gap | `DEGRADED` (does not invalidate the book) |

**Reason codes** seen in `reasons`: `WS_<STATE>`, `BOOK_INVALID`, `SEQUENCE_GAP`,
`NO_EVENTS_YET`, `BOOK_EMPTY`, `BOOK_SYNCING`, `DEPTH_STALE`, `NO_DEPTH_DATA`,
`TRADES_STALE`, `NO_TRADE_DATA`, `MARK_PRICE_STALE`, `BOOK_TICKER_STALE`,
`TRADE_SEQUENCE_GAP`, `QUEUE_OVERFLOW`, `DROPPED_EVENTS`, `MALFORMED_MESSAGE`,
`PARSE_ERROR`, `STORAGE_WRITE_FAILURE`, `OUT_OF_ORDER`, `UNKNOWN_SYMBOL`.

**Global totals** (`dq.totals`, cumulative since runtime start):

`events`, `sequence_gaps`, `malformed_messages` (includes global frames with no symbol),
`duplicate_messages`, `queue_overflow`, `dropped_events`, `book_resyncs`,
`storage_write_failures`. Per-symbol counts mirror these plus stream-level `gaps`,
`malformed`, `duplicates` and `book_status`.

**Incidents** (`dq.incidents`, newest first, bounded) are recorded for storage errors,
storage overflow/low disk, snapshot write failure, watchdog errors and similar
operational events; they appear on the Data screen. Snapshot provider/timeout failures
are surfaced through book state and resync counters.

## 5. Latency measurement

`LatencyTracker` keeps the most recent **20,000** samples per stage (bounded deque,
thread-safe) and reports `count, p50_ms, p95_ms, p99_ms, min_ms, max_ms, mean_ms`.
Percentiles are computed on the sorted retained sample (linear interpolation).

| Stage | Definition |
|---|---|
| `feed_exchange_to_receive` | `receive_ts_ms − exchange_ts_ms` per event (network + venue latency as seen locally; includes clock offset between exchange and this PC, so it is not a pure network RTT) |
| `processing` | Local time from event dequeue to state update finished (book/trade/features/DQ) |
| `exchange_ts_delay` | `now_receive_or_process − exchange_ts_ms` at ingestion (age of data when received) |

Storage write latency is tracked separately by the store (`write_latency_ms`, per batch).

Measured live 2026-12-21 (30 s smoke, 6 symbols, n=20,000 bounded samples):

| Stage | p50 | p95 | p99 | mean | max |
|---|---|---|---|---|---|
| feed_exchange_to_receive | 443.0 ms | 748.0 ms | 780.0 ms | 492.3 ms | 897.0 ms |
| processing | 0.01 ms | 1.66 ms | 4.58 ms | 0.375 ms | 350.3 ms |
| exchange_ts_delay | 462.0 ms | 796.0 ms | 911.0 ms | 529.8 ms | 1,070.0 ms |

Interpretation: the feed latency is dominated by the network path/region between this
machine and Binance plus clock offset; the local processing stage is sub-millisecond at
p50. The 350 ms processing max is a single scheduling outlier (likely the snapshot
write/GC); it is reported as measured.

## 6. Fail-closed gates (agents, Signal Council, Risk Engine)

`agents.build_features` (registry `v1.1`, calc version `agents_v1.1+microstructure_v1`)
attaches the runtime stream to the analysis input (`snap["stream"]`):

- If a stream snapshot exists and is `HEALTHY`, L2 book features and trade-flow metrics
  come from the live stream (book `source="ws_native_l2"`), overriding REST snapshot
  book/flow values. Book features carry `provenance` and `calc_version`.
- If a stream snapshot exists and is **not** `HEALTHY`, the symbol is treated as having
  no usable order book (`has_book=False`), the book feature block gets
  `book_status="STREAM_<STATUS>"`, and the data-quality flags add `DATA_QUALITY_GATE`
  and `STREAM_<STATUS>` (plus the stream reasons, e.g. `STREAM_BOOK_INVALID`).
- `council` adds `DATA_QUALITY_GATE` and `STREAM_<status>` to
  `decision.rationale_codes` and blocks/denies the decision when data quality is not
  acceptable.
- The Risk Engine receives the same data-quality status and can veto; existing Phase 1
  veto rules are unchanged.
- If **no** stream runtime is attached (`snap["stream"]` absent), the Phase 1 REST path
  and its data-quality logic are used unchanged. REST book features are labelled
  `source="rest_snapshot"`, `data_level="L2_AGGREGATED"`.

The UI applies the same rule: only a `HEALTHY` stream overrides the REST book/flow;
otherwise the terminal shows REST snapshot data and a red warning that the council and
risk engine are blocked for that symbol.

## 7. What is verified

Unit tests (`tests/test_dataquality.py`, `tests/test_market_runtime.py`,
`tests/test_agents.py`): status transitions for every state, stale thresholds, flag TTL
expiry, malformed global counting, overload/overflow degradation, unknown symbol,
latency tracker percentiles and bounded samples, stream overlay healthy vs degraded vs
invalid, `DATA_QUALITY_GATE` + `STREAM_*` rationale codes, council block and risk veto,
and Phase 1 REST path unchanged without a runtime.

Live: after fixes, both the 30 s smoke and the app server run reached overall `HEALTHY`
with 6/6 symbols `HEALTHY`, 0 malformed, 0 dropped, 0 gaps, 0 resyncs. Earlier in the
live work the DQ correctly showed `CONNECTING`/`EMPTY` books while REST snapshots were
slow, and `DATA_QUALITY_GATE` blocks were active until all checks passed.

## 8. Limitations

- Latency percentiles use a bounded 20,000-sample window (latest samples), so long
  sessions report recent latency, not a full-session percentile.
- `feed_exchange_to_receive` mixes network latency with local clock offset; no
  clock-offset estimator is applied yet. It is reproducible and monotone in the
  pipeline but not a pure network measurement.
- DQ is per symbol, not per connection for every rule: a route outage shows up as
  missing/stale stream classes for the affected symbols, plus global connection state.
- Malformed frames with no identifiable symbol only raise the global malformed counter
  and a global incident; they do not degrade any specific symbol (that requires a
  symbol hint).
- Flags expire after `flag_ttl_ms` (15 s). A repeated slow trickle of bad frames can
  therefore flicker between `HEALTHY` and `DEGRADED`; counters remain cumulative.
