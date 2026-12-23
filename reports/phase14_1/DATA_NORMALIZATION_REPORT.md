# Phase 14.1 — Data Normalization Report

Checked: 2026-12-23

## Implementation

`python/yq/providers/orderflow_mcp/normalizer.py` provides:

- `CanonicalNormalizer` — converts raw MCP tool payloads into canonical event envelopes and per-symbol metric updates.
- `canonical_symbol()` — maps provider symbol forms (`BTC`, `BTCUSDT`, `BTC-USDT`, `btcusdt`) to canonical `BTCUSDT`.
- `parse_timestamp_ms()` — parses ISO-8601 (`as_of`, `ts`, `updated_at`) and epoch ms/s values.
- `DataQualityScorer` — per-event and per-symbol quality scoring.
- `EventDeduplicator`, `OutOfOrderTracker` — duplicate and ordering detection.
- `ConflictDetector` — source-vs-source comparison (MCP vs Binance healthy mid) preserving both observations.

Every normalized event contains: `provider`, `venue` (`ORDERFLOW_MCP`), `symbol` (canonical), `raw_symbol` (original), `event_ts_ms` (provider time), `receive_ts_ms` (local receive time), `event_type`, `source_ref` (tool name and call id), `payload` (normalized), `validation` (status + flags) and schema/data-quality fields, compatible with `yq.core.make_event` and the existing `MarketDataStore` schema.

## Supported normalized event types

| MCP tool / data | Canonical `event_type` | Notes |
|---|---|---|
| `get_market_snapshot` | `MCP_SNAPSHOT` | Price, spread, VWAP, delta, CVD, venues/connections, order-book and derivatives sections when present |
| `get_order_book` | `MCP_ORDER_BOOK` | Bids/asks depth, spread, imbalance |
| `get_footprint` | `MCP_FOOTPRINT` | Footprint rows / deltas |
| `get_volume_profile` | `MCP_VOLUME_PROFILE` | POC / value area / rows |
| `get_flow_series` | `MCP_FLOW_SERIES` | Delta / CVD time series |
| `get_derivatives` | `MCP_DERIVATIVES` | Open interest, funding rate/history, basis/mark price where present |
| `get_liquidations` | `MCP_LIQUIDATIONS` | Liquidation windows / totals / levels |
| `get_big_trades` | `MCP_BIG_TRADES` | Large prints |
| `get_trades` | `TRADE` | Individual trades |
| `get_microstructure_events` | `MCP_MICROSTRUCTURE_EVENTS` | **Labelled `inferred: true`** — inferred absorption/iceberg/liquidity activity is never stored as confirmed hidden orders |
| `get_venue_comparison` | `MCP_VENUE_COMPARISON` | Cross-venue metrics |
| `scan_markets` rows | `MCP_SCAN_ROW` | Per-symbol summary rows |

## Validation and quality

- **Schema validation**: missing/non-object payloads, missing symbol, missing price/book fields → event rejected as invalid (`validation.status = "INVALID"`), counted in `invalid` totals; the symbol records the error and stays isolated.
- **Timestamp validation**: accepts ISO strings and epoch ms/s; unparseable timestamps flagged `BAD_TIMESTAMP`; future timestamps beyond `clock_skew_ms` (default 5000 ms) flagged `FUTURE_TIMESTAMP`; older than `stale_ms` (default 30000 ms) flagged `STALE`; events older than the last seen event are flagged `OUT_OF_ORDER` and tracked by `OutOfOrderTracker`.
- **Duplicate detection**: `EventDeduplicator` hashes provider + symbol + event type + event timestamp + payload digest; duplicates are dropped and counted (`duplicates`), never re-stored.
- **Missing-data handling**: missing optional sections (e.g. no derivatives section) are not fabricated; the event carries only present data and the availability is reflected in per-symbol coverage and quality.
- **Stale-data detection at runtime**: per-symbol freshness is computed from `receive_ts_ms`; symbols with `freshness_ms > stale_ms` or provider errors move to `STALE` / `DEGRADED` independently.
- **Source conflict detection**: when the runtime has an attached healthy Binance mid price (`_binance_mid_for_conflict`), the MCP event remains stored under its own provider/venue. If deviation exceeds `conflict_threshold_bps` (default 25 bps), a conflict record `{symbol, mcp_mid, binance_mid, deviation_bps, threshold_bps, resolution: "PRESERVED_BOTH", ...}` is added. Observations are never silently merged.
- **Data quality scoring**: weighted score from validation flags, timestamp sanity, freshness and field completeness; clamped to `[0, 1]`.
- **Source provenance**: `provider = "mcp_orderflow"`, `venue = "ORDERFLOW_MCP"`, `source_ref` includes the MCP tool name and client request id.

## Live observations (actual)

- Smoke (`LIVE_SMOKE.json`): BTC and ETH `MCP_SNAPSHOT` events normalized with `quality = 1.0`, `flags = []`, `errors = []`.
- Benchmark (`BENCHMARK.json`, 31.85 s, BTC/ETH/SOL): 63 events normalized, 63 stored, 0 invalid, 0 duplicates, 0 provider errors, 0 conflicts; symbol quality score `0.914` for each of BTCUSDT, ETHUSDT, SOLUSDT.
- Normalized metric examples from the live run: BTCUSDT price 47304.9, spread 0.02 bps, OI 405560, funding 0.01048%; ETHUSDT price 1522.15, spread 0.07 bps, OI 6635500, funding 0.00408%; SOLUSDT price 59.08, spread 1.69 bps, OI 36436000, funding 0.00333%.

## Tested behaviors (unit tests, deterministic mocks)

- Snapshot + provenance normalization; microstructure inferred labelling; trades + scan-row normalization; duplicate detection; out-of-order flagging; stale/future timestamps; missing data and provider error handling; source conflict preserves both observations; malformed responses.

Status: **VERIFIED** (live normalization + unit tests).
