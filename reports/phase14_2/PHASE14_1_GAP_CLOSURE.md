# Phase 14.2 — Phase 14.1 Gap Closure

Date: 2026-12-23 (UTC)

## 1. Gap Summary

| # | Phase 14.1 gap | Action in Phase 14.2 | Status | Evidence |
|---|---|---|---|---|
| 1 | Full app integration | Service methods + 5 API routes + Ops Center section G and proxy routes | **VERIFIED** | `LIVE_RESEARCH.json` API checks all 200; ops proxy smoke check; 22 tests |
| 2 | Only BTC/ETH tested | All 8 default-enabled pairs polled and evaluated with per-symbol metrics | **VERIFIED (partial tool depth)** | 8/8 received data; BTC/ETH 15 normalized types each, SOL 4 types, XRP/BNB/DOGE/HYPE/SUI 1 type each in 70 s |
| 3 | 13 MCP feature tools + `get_market_snapshot` not integrated | Config/runtime/normalizer now cover 15 read-only tools (14 tools + `scan_markets`/`get_trades` path) | **VERIFIED** | 15 tool keys in BTC coverage; 22 tools discovered; 137 events |
| 4 | Live storage + DuckDB + replay + restart not shown | Same store, flush before read, `query_events`, replay digest, restart hash | **VERIFIED** | DuckDB total 137; replay 50 TRADE BTC deterministic; restart 64 rows hash equal |
| 5 | 7 failing `tests/test_phase6_research.py` | Deterministic generated fixture date `2026-12-21` | **VERIFIED** | 31/31 passed |
| 6 | Hosted MCP endpoint | Probed again | **BLOCKED** | HTTP 404 from `https://mcp.order-flow.zadescoxp.com/mcp` |
| 7 | MCP TRADE rows failed to persist (`OverflowError: int too big to convert`) | Hash-derived trade ID masked to signed 63-bit | **VERIFIED** | 100 TRADE rows persisted in earlier run; 50 in final run; storage 0 errors |
| 8 | Research read missed buffered events | Bounded `store.flush(2.0)` before DuckDB read; live script flushes once before loop | **VERIFIED** | First features call used full 64 BTC events, 0 stale due buffer miss |
| 9 | BTC feature metadata incomplete | Catalog expanded to 198 entries; 14 missing keys added | **VERIFIED** | BTC API 179 features, 179 metadata entries, `missing_catalog_features=[]` |
| 10 | Quality score could exceed 1.0 (price context weighted in) | Score uses only required MCP groups, clamped to [0,1] | **VERIFIED** | Tests pass; final live scores 0.9479 / 0.2813 / 0.0 |

## 2. Per-Symbol Results (final live run)

| Symbol | DB events | Event types | Features | Confirmed / Inferred / Proxy | Quality | Mode | Regime | Signal verdict |
|---|---:|---:|---:|---|---:|---|---|---|
| BTCUSDT | 64 | 15 | 179 | 166 / 5 / 8 | 0.9479 OK | HISTORICAL | LIQUIDITY_DRIVEN | NO_TRADE |
| ETHUSDT | 64 | 15 | 178 | 165 / 5 / 8 | 0.9479 DEGRADED | HISTORICAL | DERIVATIVES_DRIVEN | NO_TRADE |
| SOLUSDT | 4 | 4 | 77 | 75 / 0 / 2 | 0.2813 DEGRADED | HISTORICAL | UNKNOWN | INSUFFICIENT_DATA |
| XRPUSDT | 1 | 1 | 33 | 32 / 0 / 1 | 0.0 DEGRADED | HISTORICAL | UNKNOWN | INSUFFICIENT_DATA |
| BNBUSDT | 1 | 1 | 33 | 32 / 0 / 1 | 0.0 DEGRADED | HISTORICAL | UNKNOWN | INSUFFICIENT_DATA |
| DOGEUSDT | 1 | 1 | 33 | 32 / 0 / 1 | 0.0 DEGRADED | HISTORICAL | UNKNOWN | INSUFFICIENT_DATA |
| HYPEUSDT | 1 | 1 | 33 | 32 / 0 / 1 | 0.0 DEGRADED | HISTORICAL | UNKNOWN | INSUFFICIENT_DATA |
| SUIUSDT | 1 | 1 | 33 | 32 / 0 / 1 | 0.0 DEGRADED | HISTORICAL | UNKNOWN | INSUFFICIENT_DATA |

All 8 symbols are enabled, supported and subscribed in the runtime. BTC and ETH received
15 normalized types (all 14 feature tools plus scan). The other 6 pairs only received
`scan_markets`/snapshot-level rows within the 70 s capture cap because the local MCP
server answered only 32 calls in 70 s (about 0.46 calls/s). They are **not** claimed as
fully feature-covered.

## 3. Remaining Phase 14.1 Gaps

1. Hosted MCP endpoint is still 404 (BLOCKED; local server only).
2. Tool coverage is not yet equal for all 8 pairs; a longer capture window or faster MCP
   server is needed for full 15-tool coverage on XRP/BNB/DOGE/HYPE/SUI.
3. The local MCP stream sample in the final run was old (`stream_age_s=633`), so all live
   research responses were correctly labelled `HISTORICAL`, not `LIVE_PUBLIC`.
4. `get_liquidation_levels` payloads were marked `INVALID` earlier because `exchange_ts_ms`
   was `None`; data quality gate flags this group as missing/partial, not zero-filled.
