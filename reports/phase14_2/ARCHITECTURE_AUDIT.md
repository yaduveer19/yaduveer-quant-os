# Phase 14.2 — Architecture Audit

Date: 2026-12-23 (UTC)
Repository: `yaduveer19/yaduveer-quant-os`
Phase status: **VERIFIED (integration); hosted MCP endpoint BLOCKED**

## 1. Scope

This audit checks the Phase 14.2 path:

```
Exchange data -> Order Flow MCP provider -> normalized events
  -> shared MarketDataStore (Parquet + DuckDB)
  -> order-flow feature fusion -> 12-label regime engine
  -> 12 strategy research hypotheses -> signal council
  -> read-only research API -> Ops Center
```

No order execution path exists. All research outputs have `research_only=true`,
`live_authorized="UNREACHABLE"`, `order_execution=false`.

## 2. Reuse Audit (no duplicated runtime, storage, or features)

| Layer | Existing component reused | Phase 14.2 addition | Duplicate created? |
|---|---|---|---|
| Provider | `python/yq/providers/orderflow_mcp/` (client, runtime, normalizer, config) | payload reconciliation for 15 tools, TRADE normalizer, runtime status fields | No |
| Storage | `MarketDataStore` Parquet + DuckDB in `python/yq/storage.py` | none; MCP events write to `root_subdir=market_orderflow` via existing store | No |
| Data context | Existing Binance klines client (`binance_klines`, `closed_candles`) | read-only `price_context` group with separate provenance | No |
| Features | Base Phase 6 `compute_feature_vector` untouched | `python/yq/research/orderflow_features.py` (order-flow fusion, catalog, quality gate) | No |
| Regime | Existing `classify_regime` kept | additive `classify_orderflow_regime` (`regime_v2_orderflow`, 12 labels) in `regime.py` | No |
| Strategies | Existing strategies and council kept | additive 12 specs in `orderflow_strategies.py`; additive `REGIME_SUITABILITY` keys in `council.py` | No |
| Research API | Existing `service.py` / `api.py` patterns | 5 read-only GET endpoints + catalog/status already present | No |
| Ops Center | `scripts/phase13_3_1_ops_integration.py` + `desktop/ops_center/index.html` | research bundle, endpoint proxy, section G | No |

## 3. Data Flow Evidence

- Live script `scripts/phase14_2_live_research.py` starts the existing service with the
  local Order Flow MCP server, attaches the runtime to the shared `MarketDataStore`,
  captures 32 MCP tool calls across the 8 default-enabled pairs, keeps the runtime
  attached for research calls, flushes once, then stops the runtime, queries DuckDB,
  replays captured events, restarts the store, and checks the API with `TestClient`.
- Final live result (`LIVE_RESEARCH.json`): `ok=true`, elapsed 77.41 s, provider
  `CONNECTED`, 22 tools discovered, 137 events stored, storage `HEALTHY`, 0 errors,
  0 dropped queue, 0 conflicts.
- 137 events were queried back from DuckDB (`duckdb_all_events.total=137`).
- Restart recovery: 64 BTC rows before and after, `row_hash_equal=true`,
  replay digest equal after restart.
- Shutdown: runtime stopped in 73.83 ms; `orderflow_runtime_after_shutdown=false`.

## 4. Freshness / Mode Gate Audit

`infer_data_mode` returns one of: `LIVE_PUBLIC`, `HISTORICAL`, `REPLAY`, `SYNTHETIC`,
`PAPER`, `UNAVAILABLE`. In the final live run, all symbol responses were labelled
`HISTORICAL` or `UNAVAILABLE` because the local MCP stream sample age (`stream_age_s=633`
in the BTC scan row) exceeded the 30 s freshness window. The system did not claim
`LIVE_PUBLIC` for old events. Earlier in the same engineering session, a run with fresh
events returned `LIVE_PUBLIC`; that is not used as the primary evidence here.

## 5. Findings and Limits

| Item | Status | Evidence |
|---|---|---|
| Provider -> storage -> features -> regime -> strategies -> signals -> API path | VERIFIED | live script + 22 dedicated tests |
| Reuse of single storage/runtime | VERIFIED | same `MarketDataStore`; `docs`/storage files evidence |
| Hosted MCP endpoint `https://mcp.order-flow.zadescoxp.com/mcp` | BLOCKED | live probe returned HTTP 404 |
| Local MCP server `npx -y github:zadescoxp/order-flow-mcp` v0.1.0 | VERIFIED | `/health` ok, 22 tools, 32 calls in 70 s |
| L3 order-book claims | NOT CLAIMED | aggregated payload has `cross_venue_crossed=true`; engine uses provider OBI/depth bands and `microprice=None` when crossed |
| True live executable market state | NOT CLAIMED | `LIVE_AUTHORIZED=UNREACHABLE`; research only |

No secrets were found in new or modified files. No LLM is called in the hot path.
