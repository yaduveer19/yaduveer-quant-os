# Phase 17 Report — Open-Source CCXT World Data Hub, Multi-Scenario LLM Trading Harness Brain, and Desktop OS Cockpit

## Summary

Phase 17 adds three major capabilities on top of Phase 16:

1. **World Data Hub** (`python/yq/data/world_data_hub.py`) — Multi-exchange ccxt snapshot across Binance and Bybit (OKX supported but unreachable from this network; graceful fallback). Fetches Fear & Greed Index and CoinGecko global market data. 5-minute TTL in-memory cache. Graceful offline fallback for unreachable venues.

2. **Multi-Scenario LLM Trading Harness Brain** (`python/yq/harness/trading_brain.py`) — 4 parallel scenario scorers (TREND_BREAKOUT, CROWDED_SQUEEZE, MEAN_REVERSION, RISK_OFF_CHOP). Pluggable LLM adapter with strict JSON schema. Deterministic Quant Synthesizer fallback when no LLM API key. Appends every evaluation + scenario breakdown to `data/harness_audit/decisions.jsonl`.

3. **Unified CCXT Execution Engine** (`python/yq/execution/ccxt_executor.py`) — 3 modes: SHADOW_DRY_RUN (default), TESTNET_READY, LIVE_ARMED. LIVE_ARMED hard-blocked unless `YQ_ALLOW_LIVE_TRADING=1` AND live keys AND `kill_switch_active == False`. Risk guard: canonical symbols, notional cap, daily loss breaker. Kill-switch flatten + audit log.

4. **Desktop OS Cockpit** — New "World Data & Harness" nav item. `#view-world` and `#view-harness` sections in `desktop/index.html`. JS functions: `loadWorldSnapshot`, `renderWorld`, `loadHarnessHistory`, `runHarnessEvaluation`, `renderHarness`, `renderHarnessHistory`. Wired to `setView`, `bindEvents`, `DOMContentLoaded`.

## New API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/world/snapshot` | Live multi-exchange ccxt + macro Fear & Greed snapshot |
| POST | `/api/harness/evaluate` | Run TradingHarnessBrain on live snapshot; returns 4 scenario scores + HarnessDecision |
| GET | `/api/harness/history` | Recent decisions from harness audit |
| GET | `/api/execution/unified/status` | Unified execution engine status |
| POST | `/api/execution/unified/order` | Unified execution order (SHADOW_DRY_RUN by default) |

## Smoke Test Results

`reports/phase17/PHASE17_SMOKE_STATUS.json`:

- Exchanges reached: `["binance", "bybit"]` (OKX unreachable; graceful fallback)
- Macro data fetched: `true` (Fear & Greed Index = 13.0)
- Harness decision: `RISK_OFF_CHOP` (confidence 1.0)
- Live lock verified: `true` (LIVE_ARMED raises `LiveExecutionBlockedError`)
- Shadow dry-run order: `SIM-1` FILLED at $50,010.00
- Kill switch verified: `true` (subsequent order blocked with `KILL_SWITCH_ACTIVE`)
- Errors: `[]`
- Status: `OK`

## Test Results

- Phase 17 tests: 16 passed
- Full suite: 891 passed, 1 skipped, 0 failed

## Setup Instructions

1. Ensure `ccxt` is installed: `pip install ccxt`
2. Set environment variables (optional):
   - `YQ_LLM_API_BASE`, `YQ_LLM_API_KEY`, `YQ_LLM_MODEL` — for LLM-powered brain decisions
   - `YQ_EXECUTION_MODE` — `SHADOW_DRY_RUN` (default), `TESTNET_READY`, `LIVE_ARMED`
   - `BINANCE_TESTNET_API_KEY`, `BINANCE_TESTNET_API_SECRET` — for testnet mode
   - `YQ_ALLOW_LIVE_TRADING=1` — **only** for live trading (requires live keys)
3. Run smoke test: `python scripts/phase17_harness_smoke.py`
4. Launch Desktop OS: `python desktop/launcher.py` (add `--headless` for background)

## Desktop Launch Command

```
python desktop/launcher.py
```

## Live Trading Safety

- Default execution mode: `SHADOW_DRY_RUN` (no real orders)
- `LIVE_ARMED` hard-blocked unless all three conditions met:
  1. `YQ_ALLOW_LIVE_TRADING=1` environment variable set
  2. Live API keys present (`BINANCE_LIVE_API_KEY` + `BINANCE_LIVE_API_SECRET`)
  3. `kill_switch_active == False`
- `LIVE_AUTHORIZED` remains `UNREACHABLE` in all default configurations
- Kill-switch can flatten all positions and block subsequent orders

## Files Added/Modified

### New Files
- `python/yq/data/world_data_hub.py` — Multi-exchange ccxt snapshot + macro data
- `python/yq/harness/__init__.py` — Package init
- `python/yq/harness/trading_brain.py` — 4-scenario LLM trading harness brain
- `python/yq/execution/ccxt_executor.py` — Unified 3-mode execution engine
- `scripts/phase17_harness_smoke.py` — Phase 17 smoke test
- `tests/test_phase17_harness_os.py` — Phase 17 tests (16 tests)
- `reports/phase17/PHASE17_REPORT.md` — This report
- `reports/phase17/PHASE17_SMOKE_STATUS.json` — Smoke test status

### Modified Files
- `python/yq/api.py` — Phase 17 routes + lazy getters
- `desktop/index.html` — World Data & Harness nav + view sections
- `desktop/app.js` — World/harness JS functions + wiring

## Excluded Files (not staged)
- `.jetro/`
- `docs/HISTORICAL_MARKET_DATA_EVIDENCE.md`
- `docs/L1_L2_L3_*`
- `config/dual_profile_7500_arena.json`
- `python/yq/research/l1_l2_l3_scalp_engine.py`
- `python/yq/research/test_write.py`
