# Phase 14.2 — Feature Validation

Date: 2026-12-23 (UTC)
Status: **VERIFIED (unit fixtures + real captured MCP payload fusion)**

## 1. Hand-Calculated Fixture Coverage

`tests/test_phase14_2_orderflow_research.py` (22 tests, all passed) contains hand-calculated
checks for:

| Area | Checks |
|---|---|
| Order flow | CVD, delta, volume imbalance, flow momentum, divergence, breakout |
| Order book | OBI top/weighted, depth-band imbalance, spread bps, crossed-book safety (microprice None) |
| Volume profile | POC, VAH, VAL, value-area position, distance to VAH/VAL |
| Derivatives | OI change, funding 8h %, basis bps, positioning regime |
| Trades / tape | trade count, buy/sell volume, delta, imbalance, size median/p95/max, tape intensity |
| Footprint | row imbalance, price-level imbalance, aggregated buy/sell |
| Snapshot / scan | snapshot fields, scan row mapping, venue counts |
| Fusion | timestamp alignment, duplicate removal, symbol isolation, look-ahead exclusion, stale handling, missing-value omission, provenance and conflict propagation |
| Quality gate | warmup, missing required features, invalid values, stale groups, quality threshold, quality score clamp (0..1) |
| Regime | all 12 extended labels, low-quality -> UNKNOWN, conflict -> UNCERTAIN, threshold boundaries |
| Strategies / council | 12 strategies, long/short symmetry, quality rejection, signal expiry, signal contract, council accept, correlation clusters, contradictions, INSUFFICIENT_DATA |
| Persistence | storage write/read, DuckDB query, replay determinism, restart recovery |
| API / safety | 5 endpoints contract, invalid symbol 400, multi-symbol isolation, graceful shutdown, `research_only`, `LIVE_AUTHORIZED=UNREACHABLE`, no execution fields |

## 2. Real Payload Validation (captured MCP data)

Final live run captured 64 BTC events (15 event types) and 64 ETH events; a total of 137
events across 8 symbols were stored in DuckDB with 0 storage errors.

- BTCUSDT: 179 features (166 CONFIRMED, 5 INFERRED, 8 PROXY), 179/179 catalog metadata,
  quality score 0.9479 OK, 0 catalog misses.
- ETHUSDT: 178 features (165 CONFIRMED, 5 INFERRED, 8 PROXY), quality 0.9479 DEGRADED.
- SOLUSDT: 77 features from 4 event types, quality 0.2813 DEGRADED.
- XRP/BNB/DOGE/HYPE/SUI: 33 features from 1 scan row each, quality 0.0 DEGRADED;
  these are reported as insufficient data, not hidden.

## 3. Data-Quality Gate

Config defaults: `min_quality=0.60`, `max_age_ms=30000`, `max_group_age_ms=90000`,
`min_groups=2`. The gate requires quality score >= min_quality, no missing required
features, valid values, and fresh inputs. In the final run:
- BTC: quality OK (0.9479) but active strategies still returned `NO_TRADE` because
  strategy input-age checks (30 s) rejected stale `flow_series` inputs.
- ETH: DEGRADED (stale scan/group flags); strategies rejected by quality.
- SOL and the 5 scan-only pairs: INSUFFICIENT_DATA.

## 4. Warmup and Limits

- `flow_series` returned one bar in the earlier probe snapshot (warming up); flow momentum
  and divergence need at least 3–6 bars. The engine reports missing features instead of
  inventing values when warmup is not met.
- `get_spot_perp_flow` bars were partially stale in earlier probe data; provider quality
  flag `SPOT_PERP_FLOW_STALE_DATA` is preserved and surfaced.
- No out-of-sample statistical calibration was performed. Feature values are descriptive
  calculations, not validated alpha signals.
