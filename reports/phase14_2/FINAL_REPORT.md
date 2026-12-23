# Phase 14.2 — Final Report

Date: 2026-12-23 (UTC)
Project: YADUVEER QUANT OS (`yaduveer19/yaduveer-quant-os`)
Scope: Live Order-Flow Quant Feature Engine, Data Integration & Strategy Research Engine
Evidence files: `LIVE_RESEARCH.json`, `CAPTURED_MCP_EVENTS.json`, `BENCHMARK.json`

## 1. Implemented

- Order-flow feature engine and fusion (`orderflow_features.py`, `orderflow_features_v1`):
  198 catalog entries in 16 groups, CONFIRMED/PROXY/INFERRED labels, provenance,
  staleness, timestamp alignment, dedupe, symbol isolation, look-ahead prevention,
  quality gate, data-mode inference.
- 12-label order-flow regime engine (`regime_v2_orderflow`, 12 versioned thresholds).
- 12 versioned strategy research hypotheses (`orderflow_strategies_v1`, threshold set
  `of_thresholds_2026-12-23_v1`) with complete measurable specs and common signal contract.
- Deterministic signal council (`orderflow_council_v1`) with quality gate, expiry,
  correlations, contradictions, accepted/rejected signals, and no-trade outcomes.
- Service integration (`service.py`) and 5 read-only API routes (`api.py`).
- Ops Center backend research bundle/proxy routes and frontend Section G with 10 display
  items and 6 data-mode badges.
- MCP provider reconciliation for 15 read-only tools, TRADE normalizer fix, shared storage
  flush-before-read, live verification script and benchmark script.
- Phase 6 test fixture fix: 7 failures closed; 31/31 tests pass.

## 2. Files Created / Modified (delivery scope)

Created:
- `python/yq/research/orderflow_features.py`
- `python/yq/research/orderflow_strategies.py`
- `tests/test_phase14_2_orderflow_research.py`
- `scripts/phase14_2_live_research.py`
- `scripts/phase14_2_benchmark.py`
- `reports/phase14_2/` (13 reports + `LIVE_RESEARCH.json`, `CAPTURED_MCP_EVENTS.json`, `BENCHMARK.json`)

Modified:
- `python/yq/research/regime.py`, `python/yq/research/council.py`
- `python/yq/service.py`, `python/yq/api.py`
- `python/yq/providers/orderflow_mcp/{normalizer.py,runtime.py,config.py}`, `config/orderflow.json`
- `tests/test_phase6_research.py`
- `scripts/phase13_3_1_ops_integration.py`, `desktop/ops_center/index.html`

Not staged: `.jetro/` logs/state, `docs/HISTORICAL_MARKET_DATA_EVIDENCE.md` (unrelated
working-tree change).

## 3. Phase 14.1 Gaps Closed / Remaining

Closed: app integration, 8-pair evaluation harness (all 8 pairs received data), 15-tool
provider wiring, live storage/DuckDB/replay/restart evidence, Phase 6 7 failures,
TRADE persistence overflow, flush-before-research visibility, metadata completeness,
quality score clamp.

Remaining/blocked:
- Hosted MCP endpoint `https://mcp.order-flow.zadescoxp.com/mcp` returns HTTP 404.
- Full 15-tool coverage only for BTC/ETH in 70 s; SOL 4 types; XRP/BNB/DOGE/HYPE/SUI
  scan-only (not full feature coverage).
- Final run data was stale (`stream_age_s=633`) so all research responses correctly
  labelled `HISTORICAL`; `LIVE_PUBLIC` was seen only in an earlier engineering pass.

## 4. MCP Symbols and Tools Tested

Symbols (8 default-enabled): BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT, BNBUSDT, DOGEUSDT,
HYPEUSDT, SUIUSDT. All 8 received events; provider CONNECTED; 22 tools discovered;
32 requests/32 tool calls made during the 70 s capture; 137 events stored.
Tools exercised for BTC/ETH (15 paths): `scan_markets`, `get_market_snapshot`,
`get_order_book`, `get_derivatives`, `get_footprint`, `get_liquidations`, `get_trades`,
`get_big_trades`, `get_volume_profile`, `get_flow_series`, `get_spot_perp_flow`,
`get_venue_comparison`, `get_microstructure_events`, `get_liquidation_levels`,
`get_liquidity_heatmap`.

## 5. Real Features Calculated

- BTCUSDT: 179 features (166 CONFIRMED / 5 INFERRED / 8 PROXY), 179/179 metadata,
  quality 0.9479 OK, mode HISTORICAL, regime LIQUIDITY_DRIVEN, verdict NO_TRADE.
- ETHUSDT: 178 features, quality 0.9479 DEGRADED, regime DERIVATIVES_DRIVEN, NO_TRADE.
- SOLUSDT: 77 features, quality 0.2813 DEGRADED, UNKNOWN, INSUFFICIENT_DATA.
- XRP/BNB/DOGE/HYPE/SUI: 33 features each, quality 0.0, UNKNOWN, INSUFFICIENT_DATA.
- Real examples: `trade_count=50`, `trade_tape_intensity=50.0`, `trade_delta=-0.384273`,
  `scan_last=47261.6`, `scan_buy_pct_5m=70.4`, `scan_obi=-0.29`,
  `spot_perp_delta_imbalance_1m=0.998022`, `spot_perp_leader_1m=perp`.

## 6. Strategy Hypotheses and Live Outcomes

12 hypotheses implemented (momentum continuation, CVD-price divergence, absorption
reversal, liquidity sweep reclaim, VWAP mean reversion, volume-profile auction, OBI
continuation, OI-price interaction, funding/basis dislocation, MTF trend continuation,
volatility breakout, cross-venue divergence). All 12 were evaluated for all 8 symbols.
0 candidates were accepted in the final run; all were rejected by quality/input-age gates.
Verdicts: Bitcoin/Ether `NO_TRADE`; other six `INSUFFICIENT_DATA`. No trade was forced.
No out-of-sample validation or calibrated confidence exists yet.

## 7. Data-Mode Distinctions

Modes implemented and displayed: `LIVE PUBLIC MARKET DATA`, `HISTORICAL DATA`,
`REPLAY DATA`, `SYNTHETIC DATA`, `PAPER RESEARCH`, `UNAVAILABLE DATA`. The final live run
used `HISTORICAL` because stored events were older than the freshness window; missing
symbols/groups were `UNAVAILABLE`/flagged, never zero-filled. Replay outputs are labelled
`REPLAY - NOT LIVE`.

## 8. Tests

- Full suite: **770 passed, 1 skipped, 0 failed**, 10 warnings, 87.04 s, exit 0.
- Phase 14.2 dedicated: 22 passed.
- Phase 6: 31 passed.
- Live script: `ok=true`, exit 0. Benchmark: `ok=true`, exit 0.
- Ops JS: `node --check` exit 0; Ops proxy smoke check passed (backend down case).

## 9. CPU / RAM / Latency / Throughput (measured)

- Host: Windows, Python 3.14.5, 8 logical CPUs (4 physical), 5.83 GB RAM.
- Feature fusion (64 real events, 162 features): 780.58 calc/s, p50 1.1886 ms,
  p95 1.7947 ms, p99 2.0765 ms; CPU avg 82.78% of one core; RSS 73.1 MB.
- Strategy + council pipeline: 1,547.76 eval/s, p50 0.5895 ms, p95 1.0054 ms.
- Concurrent cloned-symbol capacity: 4 workers 493.55/s (p95 18.33 ms); 8 workers
  501.97/s (p95 6.29 ms); RSS max 74.83 MB.
- Storage enqueue: p50 0.0025 ms, p95 0.0046 ms; 106 unique rows written from 256
  enqueued (200 duplicate TRADE rows deduped); flush 1,581 ms; 0 errors.
- Local MCP requests (18): mean 8.02 ms, p50 6.64 ms, p95 13.33 ms, 0 errors.
- Live research loop: 77.41 s end-to-end; feature calc 3.2–9.7 ms per symbol;
  5 research calls 270–774 ms per symbol.

## 10. Safety

`LIVE_AUTHORIZED=UNREACHABLE`; `research_only=true` everywhere; no order execution;
default provider disabled; no LLM in hot path; no secrets; crossed book does not produce
fake microprice/L3; missing data is not zero-filled; runtime shutdown verified.

## 11. Git Delivery

See the final response for the commit SHA and remote verification. Explicit paths were
staged; `.jetro/`, unrelated docs change, and temporary files are excluded; no force-push
or history rewrite.

## 12. Remaining Blockers

1. Hosted MCP endpoint is HTTP 404 (BLOCKED).
2. MCP stream data was stale in the final pass; live-mode evidence needs a fresh provider
   stream window.
3. Full tool coverage for the 6 non-BTC/ETH pairs needs longer capture time or a faster
   MCP server.
4. Flow-series warmup limits multi-bar flow features; longer history needed.
5. No out-of-sample strategy validation, calibrated confidence, or PnL evidence.
6. Ops Center UI was not visually inspected in a browser.

## 13. Next Phase Recommendation

1. Restore/verify the hosted MCP endpoint or run the local server with a long-lived fresh
   stream; capture at least 10–15 minutes per pair with all 15 tools.
2. Persist a clean labeled dataset and run walk-forward out-of-sample evaluation of the
   12 hypotheses with costs; calibrate confidence.
3. Add multi-process/worker execution for broader symbol coverage if latency requires it.
4. Perform browser-level Ops Center validation with the backend running.
