# PHASE 5 — DATA INTEGRITY SPECIFICATION

Scope: every rule that decides whether a market event, book state or feature may be
used. Integrity failures invalidate data; they never degrade into zero values.

## 1. Ingestion validation (per frame)

`WsConnector._handle_message` → `normalize_ws_message`:

- Frame must be valid UTF-8 JSON and an object.
- Combined-stream wrapper requires `stream` (string) and `data` (object).
- Unknown `e` → `MALFORMED_MESSAGE` (counted, raw captured with `parsed=false`).
- Required integer fields must be ints (not bools); missing/floats → rejected.
- Numeric fields must be finite; `NaN`/`inf` → rejected.
- Symbol must be non-empty alphanumeric; uppercased.
- `depthUpdate`: `U <= u`; levels parsed as positive price, non-negative qty; at least
  one level present.
- `aggTrade`: `p > 0`, `q > 0`, `m` must be a boolean (aggressor flag).
- `bookTicker`: bid/ask `> 0`, `bid < ask`, quantities `>= 0`.
- Exchange error frames (`code` + `msg`, no `e`) → rejected with code.
- Symbol outside the configured set → counted (`unknown_symbol_messages`), raw kept,
  not normalized.

Rejected frames increment `malformed_messages` and produce a `MALFORMED_MESSAGE`
incident. A frame without a resolvable symbol still counts globally.

## 2. Order-book sequencing (aggregated L2 only)

Official Binance USD-M rules implemented in `LocalOrderBook`:

1. Buffer diffs while a REST snapshot is requested.
2. Drop diffs with `u < snapshot.lastUpdateId` (`STALE_DELTA`).
3. First applied diff must satisfy `U <= lastUpdateId <= u` (`BRIDGED_SNAPSHOT`).
4. Afterwards `pu == previous u`; mismatch → `SEQUENCE_GAP` → `INVALID`.
5. Diff quantities are absolute; `0` removes a level; removing an absent level is a
   normal no-op.
6. `last_id <= last_update_id` is `DUPLICATE_OR_STALE` (counted, ignored).
7. Missing `pu` on a live diff → `MISSING_PREV_ID` → `INVALID`.

Structural checks after every applied update: empty bid side, empty ask side, or
`max(bid) >= min(ask)` → `INVALID` with reason (`EMPTY_BID_SIDE`, `EMPTY_ASK_SIDE`,
`CROSSED_BOOK`). INVALID books expose no bids, asks, mid, spread, imbalance or
microprice.

New in Phase 5: `STALE`. `mark_stale(reason)` keeps levels for diagnostics but publishes
nothing; `is_stale(now_ms, max_age_ms)` is available for callers. The runtime keeps DQ
`STALE` as the authoritative freshness gate; the book-level STALE state is explicit and
tested so a future caller cannot silently reuse an old book.

Counters: `sequence_gaps`, `resync_requests`, `duplicates_ignored`, `stale_transitions`,
`applied_updates`.

## 3. Data-quality gate

`reliability.evaluate_data_quality_gate(symbol_status, required_sources=("depth","trades"), features=None)`

- `ALLOW` only when DQ is `HEALTHY`, every required source has an age inside its
  `stale_ms` limit, and the book is `VALID`.
- `NO_TRADE` when DQ is `INVALID`/`DISCONNECTED`.
- `ABSTAIN` for every other case (`STALE`, `CONNECTING`, missing source).
- Missing/stale sources force the dependent features into `blocked_features`; they are
  never zero-filled.

Feature dependencies are declared in `FEATURE_DEPENDENCIES`
(`microprice`, `spread`, `obi_*`, `ofi`, `liquidity_gaps`, `best_bid/ask` → `depth`;
`cvd`, `trade_delta`, `vwap`, `volume_profile`, returns/volatility → `trades`;
`mark_price`, `funding_rate` → `mark_price`; `funding_basis` → both).

The existing fail-closed path is unchanged: non-`HEALTHY` stream status sets
`has_book=False`, adds `DATA_QUALITY_GATE` and `STREAM_<status>` to the council
rationale, and the deterministic Risk Engine still holds the final veto.

## 4. Timestamps and provenance

Kept separate and never merged:

`exchange_ts_ms` (exchange event time) · `receive_ts_ms` (local wall clock) ·
`receive_mono_ns` (local monotonic) · `processing_start_mono_ns` ·
`processing_done_mono_ns` · `storage_write_ts_ms` (file finalized).

`feed_ms = receive_ts_ms − exchange_ts_ms` includes local clock offset.
`corrected_one_way_ms = feed_ms − estimated_offset` is an **estimate** and is labelled as
such with `uncertainty_ms`. No nanosecond precision is claimed.

Every event carries `schema_version`, `source`, `venue`, `market_type`,
`instrument_id`, `sequence_id`, `prev_sequence_id`, `data_quality`.

## 5. Storage integrity

- Single writer thread; atomic `.tmp` write then `os.replace` (no partial file under a
  final Parquet name).
- Recovery on open: stray `.tmp` removed, unreadable Parquet quarantined to
  `quarantine/`, counted in `recovery.tmp_removed` / `recovery.corrupt_quarantined`.
- Dedupe key per event (`event_dedupe_key`) with bounded memory.
- `events_written` is incremented only after the file write succeeds; a failed cycle
  counts its events in `dropped_events` and now also in the ledger as
  `STORAGE_WRITE_FAILURE`.
- Retention pruning only deletes data older than `retention_days` / above `max_bytes`
  and never runs in read-only (`start_writer=False`) readers.
- Replay never modifies source files (verified by comparing file names/sizes before and
  after two replay runs).

## 6. Duplicate and replay integrity

- Replay order: `exchange_ts_ms ASC, ingest_seq ASC`.
- Digest: SHA-256 over all feature snapshots plus final books; two runs on the same
  dataset must match (Phase 5 test + benchmark digest).
- `out_of_order_events`, `invalid_events`, `missing_timestamp_events`,
  `book_sequence_gaps`, `trade_sequence_gaps` are reported, not hidden.
- Replay output is labelled `REPLAY - NOT LIVE`, `mode=REPLAY`, `source=replay`.
