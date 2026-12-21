# MARKET DATA SCHEMA

Status: Phase 0 design baseline (v0 draft). Final field names are frozen in Phase 1
together with the Rust types. Schema version starts at `0.1.0`.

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
  "schema_version": "0.1.0",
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

### 4.1 `BBO` (L1)
```json
{ "bid_px": "100.00", "bid_qty": "2.0", "ask_px": "100.10", "ask_qty": "1.0",
  "bid_count": 3, "ask_count": 2 }
```
Derived downstream: spread, mid, microprice.

### 4.2 `BOOK_SNAPSHOT` (L2)
```json
{ "last_update_id": 987654000, "depth": 400,
  "bids": [["100.00", "2.0"], ["99.90", "5.0"]],
  "asks": [["100.10", "1.0"], ["100.20", "4.0"]] }
```

### 4.3 `BOOK_DELTA` (L2)
```json
{ "first_update_id": 987654001, "last_update_id": 987654321,
  "bids": [["100.00", "0.0"], ["99.90", "6.5"]],
  "asks": [["100.10", "1.8"]] }
```
Zero qty means remove the level. A delta spanning multiple update IDs is applied only
if it connects to the previous state (`prev_last_update_id + 1 <= first_update_id`).

### 4.4 `L3_ADD` / `L3_MODIFY` / `L3_CANCEL` / `L3_EXECUTE` (reserved)
```json
{ "order_id": "venue-order-id", "side": "BID", "price": "100.00", "qty": "2.0",
  "new_price": null, "new_qty": null }
```
Reserved for a venue that officially publishes individual order data. Not used by any
current adapter.

### 4.5 `TRADE`
```json
{ "trade_id": "123456789", "px": "100.05", "qty": "0.75",
  "aggressor": "BUY", "aggressor_source": "exchange_flag", "quote_qty": "75.04" }
```
`aggressor_source` is `exchange_flag` when the venue supplies it, otherwise `inferred`
(see tick/quote rule in the formula catalog) or `unknown`. `unknown` trades must not
silently count as buys or sells; they carry a lower confidence flag.

### 4.6 `MARK_PRICE`, `INDEX_PRICE`, `FUNDING`
```json
{ "mark_px": "60100.5", "index_px": "60050.2" }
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

## 6. Storage layout

Parquet root: `data/parquet/`

```
data/parquet/
  raw/venue=BINANCE/market_type=PERP_USDT/symbol=BTCUSDT/date=2026-12-21/*.parquet
  norm/event_type=TRADE/venue=BINANCE/market_type=PERP_USDT/date=2026-12-21/*.parquet
  norm/event_type=BOOK_DELTA/venue=BINANCE/market_type=PERP_USDT/date=2026-12-21/*.parquet
  features/feature_set=microstructure_v1/date=2026-12-21/*.parquet
  events/orders/date=2026-12-21/*.parquet
```

- Partition by low-cardinality columns only (venue, market_type, event_type, date).
- Row group size target 128-512 MB uncompressed per file; rotate by time/size.
- Each file writes a sidecar `_schema.json` with schema version and row count.
- Raw capture can be disabled by config to save disk on this 512 GB-class drive;
  default for Phase 3-5: raw ON for selected symbols only.

## 7. Timestamp and ordering policy

- Storage order: `receive_ts_ms`, then `sequence_id`, then `event_id`.
- Replay order: configurable: `receive` (live-like, default) or `exchange` (research).
- Latency metrics use `receive_ts_ms - exchange_ts_ms` when `exchange_ts_ms` exists and
  the clock offset estimate is applied.
- All persist times are UTC epoch milliseconds. UI shows local time.

## 8. Versioning

- Envelope and payload changes: bump `schema_version`; never reuse a field name with a
  new meaning.
- A schema registry file (Phase 1) lists every event type, required fields and example JSON.
- Tests in Phase 3: snapshot tests for each adapter parser with recorded raw messages.
