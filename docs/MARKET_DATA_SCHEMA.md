# MARKET DATA SCHEMA

Status: Phase 0 design baseline, updated for the Phase 2 as-built envelope.
**Current schema version: `0.2.0`** (`python/yq/core.py`, `python/yq/storage.py`;
app version `0.2.0-phase2`). Phase 1 used envelope `0.1.0`; old readers remain valid
for replay because the envelope field names below are unchanged and new fields are
additive. Sections 4, 6 and 7 describe what the Phase 2 code actually emits and stores
(see `PHASE2_REPORT.md`, `MARKET_DATA_STORAGE.md`, `ORDER_BOOK_RECONSTRUCTION.md`).

## 1. Design rules

1. Every event carries venue, instrument, type, timestamps, sequence, source, schema
   version, quality and payload.
2. Exchange timestamp and local receive timestamp are both preserved. They are never
   merged into one field.
3. Units are explicit in field names where ambiguity is possible (`_px`, `_qty`,
   `_ms`, `_usd`).
4. Normalized values use base/quote units declared in the instrument record. For
   inverse contracts, the adapter converts to a canonical base-quantity form and
   records the raw payload.
5. Missing or invalid data is flagged, never filled silently.
6. Aggregated L2 and individual-order L3 are different event types.
7. Every schema change increments the version and keeps old readers working for replay.

## 2. Common event envelope

```json
{
  "schema_version": "0.2.0",
  "event_id": "01J9Z3K7Q8V6Y5X4W3T2S1R0P9",
  "venue": "BINANCE",
  "market_type": "PERP_USDT",
  "instrument_id": "BINANCE:PERP_USDT:BTCUSDT",
  "symbol": "BTCUSDT",
  "event_type": "BOOK_DELTA",
  "exchange_ts_ms": 1797750000123,
  "receive_ts_ms": 1797750000197,
  "ingest_ts_ms": 1797750000199,
  "sequence_id": 987654321,
  "prev_sequence_id": 987654320,
  "stream": "btcusdt@depth@100ms",
  "source": "ws_native",
  "data_quality": {
    "status": "OK",
    "flags": [],
    "confidence": 1.0,
    "latency_ms": 74
  },
  "payload": {}
}
```

### Field definitions

| Field | Type | Required | Description |
|---|---|---|---|
| `schema_version` | string (semver) | yes | Envelope/payload schema version |
| `event_id` | string (ULID) | yes | Locally generated; deterministic in replay when seeded |
| `venue` | enum | yes | `BINANCE`, `BYBIT`, `OKX`, `HYPERLIQUID`, `DERIBIT`, `VENDOR_COINGLASS`, ... |
| `market_type` | enum | yes | `SPOT`, `PERP_USDT`, `PERP_USDC`, `PERP_INVERSE`, `FUTURES_USDT`, `FUTURES_INVERSE`, `OPTION`, ... |
| `instrument_id` | string | yes | Canonical key `VENUE:MARKET_TYPE:SYMBOL` or option key (see section 3) |
| `symbol` | string | yes | Venue symbol as published (normalized case per venue) |
| `event_type` | enum | yes | See section 4 |
| `exchange_ts_ms` | int64 | if provided | Venue event time in epoch milliseconds (UTC). Use `null` if venue does not provide it |
| `receive_ts_ms` | int64 | yes | Local wall-clock receive time (UTC ms) |
| `ingest_ts_ms` | int64 | yes | Time normalization finished |
| `sequence_id` | int64 | if provided | Venue sequence / update ID, monotonic per stream rules |
| `prev_sequence_id` | int64 | optional | Previous sequence where the venue exposes it (for example OKX `prevSeqId`) |
| `stream` | string | yes | Raw subscription name |
| `source` | enum | yes | `ws_native`, `ws_sbe`, `rest_snapshot`, `rest_poll`, `vendor_ws`, `replay` |
| `data_quality.status` | enum | yes | `OK`, `DEGRADED`, `STALE`, `GAP`, `INVALID`, `PARTIAL` |
| `data_quality.flags` | string[] | yes | Machine-readable flags, e.g. `OUT_OF_ORDER`, `DUPLICATE`, `QUEUE_OVERFLOW`, `CLOCK_DRIFT`, `CHECKSUM_FAIL` |
| `data_quality.confidence` | float 0-1 | yes | Derived from status/flags (1.0 = clean) |
| `data_quality.latency_ms` | int64 | optional | `receive_ts_ms - exchange_ts_ms` when exchange time exists |
| `payload` | object | yes | Type-specific body (section 4) |

## 3. Canonical instrument record (L0)

```json
{
  "instrument_id": "BINANCE:PERP_USDT:BTCUSDT",
  "venue": "BINANCE",
  "market_type": "PERP_USDT",
  "symbol": "BTCUSDT",
  "base": "BTC",
  "quote": "USDT",
  "settlement": "USDT",
  "contract_multiplier": 1.0,
  "tick_size": "0.10",
  "lot_size": "0.001",
  "min_qty": "0.001",
  "min_notional": "100",
  "price_precision": 2,
  "qty_precision": 3,
  "trading_status": "TRADING",
  "funding_interval_hours": 8,
  "margin_asset": "USDT",
  "liquidation_risk_tiers": [],
  "option_strike": null,
  "option_expiry_ms": null,
  "option_type": null,
  "updated_ts_ms": 1797750000000
}
```

Rules: prices and sizes are stored as strings (decimals) in metadata, and as scaled
integers or decimal strings in hot paths where exactness matters. Never use binary
floating point for order prices or quantities in the risk/execution path.

## 4. Event types and payloads

### 4.1 `BBO` (L1, from `<symbol>@bookTicker`, as-built)
```json
{ "bid_px": "44766.80", "bid_qty": "7.844", "ask_px": "44766.90", "ask_qty": "0.977",
  "update_id": 12509998072639, "event_ts_ms": 1797883591808, "transaction_ts_ms": 1797883591808,
  "symbol": "BTCUSDT", "stream": "btcusdt@bookTicker" }
```
`sequence_id` in the envelope is `update_id`. `bid_count`/`ask_count` are reserved and
not published by the USD-M bookTicker stream. Derived downstream from the L2 book:
spread, mid, microprice.

### 4.2 `BOOK_SNAPSHOT` (L2, as-built)
```json
{ "last_update_id": 12509997176553, "depth": 1000,
  "bids": [["44766.80", "7.844"], ["44766.70", "1.2"]],
  "asks": [["44766.90", "0.977"], ["44767.00", "3.4"]],
  "source": "rest_depth_snapshot" }
```
Emitted when the runtime applies a REST depth snapshot during initial sync or resync:
`stream="rest_snapshot"`, `source="rest_snapshot"`, `sequence_id=last_update_id`,
`exchange_ts_ms` = snapshot event time (`E`) if present, else receive time. Persisting
the snapshot makes recorded sessions self-contained for replay.

### 4.3 `BOOK_DELTA` (L2, from `<symbol>@depth@100ms`, as-built)
```json
{ "first_update_id": 987654001, "last_update_id": 987654321, "prev_update_id": 987654299,
  "bids": [["100.00", "0.0"], ["99.90", "6.5"]],
  "asks": [["100.10", "1.8"]],
  "event_ts_ms": 1797883591841, "transaction_ts_ms": 1797883591841 }
```
Mapped from Binance fields `U` (`first_update_id`), `u` (`last_update_id`), `pu`
(`prev_update_id`), `b`/`a` (string price/qty pairs). `sequence_id` in the envelope is
`u`. Zero qty means remove the level. Aggregated L2 only, never L3.

### 4.4a `TRADE` (from `<symbol>@aggTrade`, as-built)
```json
{ "trade_id": 3643631570, "first_trade_id": 3643631570, "last_trade_id": 3643631570,
  "px": 44766.8, "qty": 0.048, "quote_qty": 2148.8064,
  "aggressor": "SELL", "buyer_maker": true, "aggressor_source": "exchange_flag",
  "event_ts_ms": 1797883591389, "transaction_ts_ms": 1797883591389 }
```
`aggressor = "SELL"` when buyer-maker `m=true`, `"BUY"` when `m=false`, else `UNKNOWN`
(never counted as buy or sell). `sequence_id` is the aggregate trade id `a`. Fields are
numeric floats/ints in the normalized payload (the raw dataset keeps the exact JSON
strings).

### 4.6a `MARK_PRICE` (from `<symbol>@markPrice@1s`, as-built)
```json
{ "mark_px": 44766.9, "index_px": 44782.2, "funding_rate": 0.00006858,
  "next_funding_ts_ms": 1797897600000, "event_ts_ms": 1797883591001 }
```

### 4.4 `L3_ADD` / `L3_MODIFY` / `L3_CANCEL` / `L3_EXECUTE` (reserved)
```json
{ "order_id": "venue-order-id", "side": "BID", "price": "100.00", "qty": "2.0",
  "new_price": null, "new_qty": null }
```
Reserved for a venue that officially publishes individual order data. Not used by any
current adapter.

### 4.5 (reserved) `TRADE` — planned Phase 3 multi-venue form
```json
{ "trade_id": "123456789", "px": "100.05", "qty": "0.75",
  "aggressor": "BUY", "aggressor_source": "exchange_flag", "quote_qty": "75.04" }
```
The Phase 2 Binance form is 4.4a. `aggressor_source` is `exchange_flag` when the venue
supplies it, otherwise `inferred` (see tick/quote rule in the formula catalog) or
`unknown`. `unknown` trades must not silently count as buys or sells; they carry a
lower confidence flag.

### 4.6 (reserved) `INDEX_PRICE`, `FUNDING` — standalone events
The Phase 2 Binance markPrice stream carries mark, index and funding in one `MARK_PRICE`
event (4.6a). Separate `INDEX_PRICE`/`FUNDING` events are reserved for venues/streams
that publish them separately:
```json
{ "index_px": "60050.2" }
{ "funding_rate": "0.0001", "next_funding_ts_ms": 1797763200000,
  "predicted_rate": null }
```

### 4.7 `OPEN_INTEREST`
```json
{ "oi": "123456.789", "oi_ccy": "123456.789", "oi_usd": "7400000000", "interval": "5m" }
```

### 4.8 `LIQUIDATION`
```json
{ "side": "SELL", "px": "59800.0", "qty": "1.25", "status": "FILLED",
  "source_note": "venue_liquidation_stream" }
```

### 4.9 `OPTION_QUOTE` / `OPTION_TRADE` / `OPTION_CHAIN_SNAPSHOT`
```json
{ "instrument_id": "DERIBIT:OPTION:BTC-27DEC26-60000-C",
  "strike": "60000", "expiry_ms": 1798761600000, "option_type": "CALL",
  "bid_px": "0.045", "bid_qty": "3.0", "ask_px": "0.049", "ask_qty": "5.0",
  "mark_iv": "0.58", "delta": "0.54", "gamma": "0.000038",
  "vega": "68.2", "theta": "-72.1", "rho": null,
  "open_interest": "1000", "volume_24h": "250", "underlying_px": "60000.0" }
```
Exchange-published greeks/IV are marked `source: exchange`; model-computed values are
marked `source: model:{model_id}:{version}`. Both are never mixed in one field.

### 4.10 `FEATURE_SNAPSHOT` (internal, emitted by analytics)
```json
{ "feature_set": "microstructure_v1", "window_ms": 1000,
  "values": { "obi_l5": 0.21, "microprice": 100.0667, "cvd_1m": 12.4 },
  "quality": { "status": "OK", "inputs_age_ms": 43 } }
```

### 4.11 `DATA_QUALITY_EVENT`
```json
{ "state": "BOOK_INVALID", "reason": "SEQUENCE_GAP",
  "expected_seq": 987654322, "got_seq": 987654330, "action": "RESYNC_REQUESTED" }
```

## 5. Data quality rules (normative)

| Rule | Condition | Action |
|---|---|---|
| Q-01 | Event arrives before instrument metadata is loaded | Buffer or drop; flag `NO_METADATA`; do not emit features |
| Q-02 | Duplicate `(stream, sequence_id)` or duplicate trade ID | Drop; increment `duplicate_count` |
| Q-03 | Sequence gap in book delta | Book `INVALID`; emit `DATA_QUALITY_EVENT`; request REST snapshot; buffer new deltas |
| Q-04 | Delta older than snapshot (`last_update_id < snapshot_id`) | Drop delta |
| Q-05 | Out-of-order trade/BBO | Reorder within a small time window where possible; otherwise flag `OUT_OF_ORDER` |
| Q-06 | No data for > `stale_after_ms` (per stream class) | Status `STALE`; data staleness veto for dependent strategies |
| Q-07 | `latency_ms` above threshold (configurable) | Flag `HIGH_LATENCY`; record, degrade confidence |
| Q-08 | Checksum mismatch (venue provides checksum) | Book `INVALID`; resync (OKX note: its `checksum` is deprecated, use `seqId/prevSeqId`) |
| Q-09 | Queue overflow on hot path | Flag `QUEUE_OVERFLOW`; mark affected window `DEGRADED`/`INVALID`; veto trading on affected symbols |
| Q-10 | Clock offset vs exchange heartbeat > threshold | Flag `CLOCK_DRIFT`; raise alert; never adjust stored exchange timestamps |
| Q-11 | Message parse failure | Flag `PARSE_ERROR`; record raw bytes hash and count; never crash the feed |
| Q-12 | Exchange status not `TRADING` | Suppress signals; block new orders on that instrument |

## 6. Storage layout (as-built Phase 2, schema `0.2.0`)

Parquet root: `data/market/` (configurable; git-ignored). Full specification:
`MARKET_DATA_STORAGE.md`.

```
data/market/
  manifest.json                                   schema/writer version, partition layout
  norm/event_type=TRADE/venue=BINANCE/symbol=BTCUSDT/date=2026-12-21/part-<ts>-<id>.parquet
  norm/event_type=BOOK_DELTA/venue=BINANCE/symbol=BTCUSDT/date=2026-12-21/part-....parquet
  norm/event_type=BOOK_SNAPSHOT/venue=BINANCE/symbol=BTCUSDT/date=.../part-....parquet
  norm/event_type=BBO/venue=BINANCE/symbol=BTCUSDT/date=.../part-....parquet
  norm/event_type=MARK_PRICE/venue=BINANCE/symbol=BTCUSDT/date=.../part-....parquet
  raw/venue=BINANCE/date=2026-12-21/part-....parquet
  quarantine/<path>                               corrupt files found during recovery
```

- Partition keys (normalized): `event_type`, `venue`, `symbol`, `date` (UTC date from
  `exchange_ts_ms`, else `receive_ts_ms`). Raw: `venue`, `date`.
- Every row repeats the common envelope columns plus per-type flat columns (TRADE: px,
  qty, aggressor, trade ids, ...; BOOK_DELTA/SNAPSHOT: update ids, bids_json, asks_json;
  BBO/MARK_PRICE: prices/quantities/funding) and `payload_json` + `ingest_seq`.
- Files are written through `.<name>.tmp` and atomically renamed; one row group per
  flush batch; Snappy compression by default. Single writer thread; readers never prune.
- DuckDB reads only matching files (partition/pruning) with `memory_limit='256MB'`.
- No `_schema.json` sidecars and no `features/` dataset yet (reserved: features and
  orders are not persisted to Parquet in Phase 2; SQLite holds audit/paper state).
- Raw capture is on by default (`stream.storage.raw_enabled=true`), separate from norm.

## 7. Timestamp and ordering policy (as-built)

- Storage order: writer `ingest_seq` (recording order). Files are grouped per flush
  batch; no cross-file global sort is promised.
- Replay order: `exchange_ts_ms ASC, ingest_seq ASC` (deterministic; `ingest_seq` breaks
  timestamp ties in recording order). Configurable alternative orders are not implemented.
- Latency metrics use `receive_ts_ms - exchange_ts_ms` when `exchange_ts_ms` exists
  (raw, no clock-offset correction): `feed_exchange_to_receive`, `processing` (local
  dequeue → state update), `exchange_ts_delay` (receive/process time − exchange time).
- All persisted times are UTC epoch milliseconds. UI shows local time.
- Event IDs: generated locally per event; replay output is labelled `REPLAY - NOT LIVE`
  and `source="replay"`; feature digest is over feature snapshots + final books.

## 8. Versioning

- Envelope and payload changes: bump `schema_version`; never reuse a field name with a
  new meaning.
- A schema registry file (Phase 1) lists every event type, required fields and example JSON.
- Tests in Phase 3: snapshot tests for each adapter parser with recorded raw messages.

## 9. Phase 4 research provenance & mode separation
- Research schema `0.4.0` (`python/yq/research/contracts.py`) preserves `venue`, `symbol`,
  `market_type`, `source`, `event_ts_ms`, `receive_ts_ms`, `feature_ts_ms`, `data_quality`,
  `data_mode` (`HISTORICAL`, `REPLAY`, `PAPER`, `TESTNET`, `LIVE_LOCKED`; `LIVE_AUTHORIZED`
  blocked), `schema_version`, and `calc_version`.
- `check_mode_mixing()` prevents silently combining historical/replay/paper/live batches.
- Phase 3 additive Parquet columns (`receive_mono_ns`, `processing_start_mono_ns`,
  `processing_done_mono_ns`, `storage_write_ts_ms`) remain nullable and compatible with `0.2.0` readers.

## 10. Phase 5 reliability metadata (no schema break)
- Persisted schema stays `0.2.0`; Phase 5 adds no Parquet columns. Reliability information lives
  in runtime/API payloads (`/api/reliability`, `/api/stream/status`) and is derived from the
  existing envelope fields.
- Event accounting uses `event_type` + `symbol` from the envelope plus the storage dedupe key;
  it never re-labels or rewrites stored events.
- Book state vocabulary gains `STALE` (runtime DQ `STALE` remains the authoritative freshness
  gate). `data_level` stays `L2_AGGREGATED`; no L3 is claimed.
- All timestamps remain separate; `feed_ms` includes local clock offset and
  `corrected_one_way_ms` is explicitly an estimate with `uncertainty_ms`.
