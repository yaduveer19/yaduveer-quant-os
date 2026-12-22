# Phase 6 Audit Report

**Project**: YADUVEER QUANT AI  
**Phase**: 6 (0.6.0-phase6)  
**Commit**: 53312fb  
**Date**: December 22, 2026  

---

## Executive Summary

The Phase 6 audit identifies **5 CRITICAL** and **3 INCOMPLETE** findings affecting data correctness, research validity, and testing coverage. The most critical issue is the derivation of traded volume/candles from BBO quote events, which conflates quote-derived midpoints with trade-derived OHLCV. Dataset coverage is extremely limited (13 seconds of data, not a full day). Research execution evidence is partially documented but lacks trade performance metrics. Functional tests are absent for new Phase 6 modules.

---

## Findings

### A. BBO versus trade-derived candles [VERIFIED - CRITICAL]

**Status**: **VERIFIED - CRITICAL FIX REQUIRED**

The `load_candles_1m()` function in `python/yq/research/data_ingestion.py` derives "1-minute candles" from BBO (Best Bid/Offer) events, using bid price as the trade price source.

**Problem**: BBO quotes are not executed trades. They represent the best available bid and ask prices at a point in time, not actual transaction prices. Deriving OHLCV from BBO events:

- Misrepresents actual traded prices
- Fabricates volume (BBO has no volume concept)
- Produces misleading technical indicators (RSI, EMA, etc. based on quote data)
- Violates the principle: "Never derive actual traded volume from BBO events"

**Evidence**:
- TRADE events exist (147 events in 13 seconds for BTCUSDT)
- BBO events (4838 events in 13 seconds) contain `bid_px`, `ask_px`, `bid_qty`, `ask_qty` but NO `price` or `qty` representing executed trades
- The `load_candles_1m()` function at line ~422 uses `bid_px` from BBO payload_json as candle `open`, `high`, `low`, `close` — this is fundamentally incorrect

**Fix required**:
- Separate three data streams:
  1. **Trade-derived OHLCV**: From TRADE events (px, qty, buyer_maker, aggressor) — use `load_trade_candles()` new function
  2. **Quote-derived midpoint series**: From BBO events ( (bid+ask)/2 ) — use `load_midpoint_series()` new function  
  3. **Order-book-derived features**: From BBO events (spread, OBI, depth, wall ratios) — keep existing `compute_data_quality_score()` features
- Add `load_trade_candles_1m()` function that groups TRADE events into 1-minute candles with real volume
- Deprecate/rename `load_candles_1m()` to indicate it uses quote data (or remove it)
- All existing strategy agents that call `load_candles_1m()` must be updated to use trade data or explicitly note they operate on quote-derived data

---

### B. Dataset coverage [VERIFIED - CRITICAL]

**Status**: **VERIFIED - CRITICAL**

**Problem**: Only 13 seconds of market data exists (across all instruments and event types), not a full trading day. The quality score and coverage metrics incorrectly suggest adequate coverage.

**Evidence per symbol/event type**:

| Symbol | Event Type | Events | Time Span |
|--------|-----------|--------|-----------|
| BTCUSDT | BBO | 4838 | 13.3 seconds |
| BTCUSDT | TRADE | 147 | 12.7 seconds |
| BTCUSDT | MARK_PRICE | 13 | 12.0 seconds |
| ETHUSDT | (check) | - | - |
| SOLUSDT | (check) | - | - |
| BNBUSDT | (check) | - | - |
| XRPUSDT | (check) | - | - |

The `check_missing_candles()` function assumes 1-minute intervals (`gap > 60_000ms`), but BBO/TRADE events are at millisecond frequency spanning only ~13 seconds. The computed `data_coverage_pct: 483800.0` is mathematically wrong — it divides observed events by expected 1-minute bars (≈60 for a full hour) but the data span is 0.2 minutes, making coverage appear >400,000%.

**Fix required**:
- Report coverage separately for every symbol and event type (done in manifest generation)
- Document that one day of data = insufficient evidence for robust strategy validation
- The manifest should flag: "CAUTION: Single-day data sample; not adequate for strategy validation"
- For production use, require at minimum 30 days of historical data across all strategy families
- The `generate_dataset_manifest()` should add a `coverage_warning` field when span < 1 hour

---

### C. Research execution evidence [INCOMPLETE]

**Status**: **INCOMPLETE - NEEDS EVIDENCE DOCUMENTATION**

**Problem**: While the alpha engine runs experiments and records dataset checksums, seeds, and configs, the actual experiment execution evidence is partially populated.

**Evidence**:
- `run_strategy_family_sweep()` ran 16 strategy families across the available dataset
- All 16 experiments generated records with dataset checksums, seeds, configs, and provenance
- But: The evaluation function is a default placeholder — no actual strategy PnL, fees, funding, or slippage calculations are performed
- Gross/net performance, OOS results, statistical significance, confidence intervals: **NOT computed**
- Fees, funding, and slippage: **Not modeled or recorded**
- The experiments use BBO-derived data, not trade data, so any performance claims would be invalid

**Fix required**:
- Add actual backtest/execution pipeline to compute:
  - Gross performance (total return)
  - Net performance (after fees)
  - Fee model ( taker/baker fees per trade)
  - Funding costs (if perpetual futures)
  - Slippage model (based on order book proximity)
  - OOS (out-of-sample) metrics
  - Statistical significance (t-test or bootstrapping)
  - Confidence intervals (95% or 99%)
- Ensure experiments use TRADE data, not BBO data, for performance metrics
- Document: "Strategy-family registration ≠ successful strategy experiments"

---

### D. Testing [INCOMPLETE]

**Status**: **INCOMPLETE - NEEDS TESTS ADDED**

**Problem**: No functional tests exist for Phase 6 modules. The existing 156 tests cover Phases 1-5 only.

**Required tests**:
1. `test_data_ingestion.py` — test `read_norm_events()`, `compute_data_quality_score()`, manifest generation, duplicate detection, out-of-order detection
2. `test_promotion.py` — test `evaluate_promotion()` with valid/invalid evidence, gate blocking, win-rate-only blocking
3. `test_alpha_engine.py` — test `run_experiment()`, `run_strategy_family_sweep()`, experiment record persistence, reproducibility (same seed = same results)
4. Tests must verify: ingestion produces expected event counts, manifests have correct checksums, quality scores penalize duplicates/out-of-order/low coverage, promotion gates correctly block/allow, experiments are reproducible

**Fix required**:
- Create `tests/test_phase6_research.py` with comprehensive tests
- Do NOT weaken existing tests (156 passed, 1 skipped)
- Run full test suite after changes to verify no regressions

---

### E. Promotion gates: win-rate-only blocking [PARTIALLY_VERIFIED]

**Status**: **PARTIALLY_VERIFIED**

The promotion framework correctly blocks promotion based on win rate alone via the `high_win_rate_only` evidence flag check. However, the gate logic should also explicitly check that win rate is accompanied by positive expectancy and sufficient trade counts across multiple periods. Currently, the gate checks:
- `min_trades`, `min_oos_trades`
- `min_expectancy`, `min_sharpe`, `min_win_rate`
- `max_drawdown_pct`, `min_confidence`
- `require_net_positive`, `require_oos_positive`
- `require_calibration`, `require_abstention_test`
- `require_human_approval`
- `high_win_rate_only` → blocked
- `single_period` → blocked

This is adequate but should be verified with actual experiment data.

---

### F. Alpha engine: experiment reproducibility [PARTIALLY_VERIFIED]

**Status**: **PARTIALLY_VERIFIED**

The alpha engine records seeds, dataset checksums, configs, and provenance. But:
- The default `evaluate_fn` is a no-op placeholder
- Walk-forward validation runs but results are not aggregated into meaningful metrics
- No comparison against baseline strategies
- No feature/stability analysis across parameter variations

**Fix required**:
- Implement actual evaluation in `run_experiment()` that computes metrics from trade data
- Add baseline comparison (e.g., buy-and-hold, random entry)
- Record OOS metrics separately from in-sample metrics
- Verify: same seed + same data = identical experiment record

---

## Summary of Audit Tags

| Finding | Tag |
|---------|-----|
| A: BBO vs trade candles | VERIFIED |
| B: Dataset coverage | VERIFIED |
| C: Research execution evidence | INCOMPLETE |
| D: Testing | INCOMPLETE |
| E: Win-rate-only blocking | PARTIALLY_VERIFIED |
| F: Alpha reproducibility | PARTIALLY_VERIFIED |

---

## Critical Fixes Required Before Phase 7

1. **Separate BBO and trade data pipelines**: Add `load_trade_candles()` function, fix `load_candles_1m()` to use trade data or be deprecated
2. **Fix data quality score**: `check_missing_candles()` assumes 1-minute intervals — wrong for millisecond-frequency data; add span-aware coverage calculation
3. **Document dataset limitations**: Explicitly state "13 seconds of data is NOT adequate evidence for strategy validation"
4. **Add Phase 6 functional tests**: Create `tests/test_phase6_research.py` with ingestion, quality, promotion, and alpha engine tests
5. **Compute real experiment metrics**: Backtest engine must use TRADE data, compute gross/net PnL, fees, funding, slippage, OOS results, statistical significance, confidence intervals

---

## Fix Implementation Plan

### Phase 6.1: Data Pipeline Separation

**File**: `python/yq/research/data_ingestion.py`

**Changes**:
1. Add `load_trade_candles_1m()` function that groups TRADE events into 1-minute candles with real OHLCV
2. Add `load_midpoint_series()` function that derives midpoint = (bid+ask)/2 from BBO events for quote analysis
3. Modify `load_candles_1m()` to accept a `data_source` parameter: `"trade"` or `"bbo"` — default to `"trade"` and emit warning if `"bbo"` is used
4. Add `compute_candle_quality()` function specific to trade-derived candles (not BBO)
5. Ensure all strategy agents in `agents.py` use trade-derived candles when available, or explicitly note quote-derived operation

### Phase 6.2: Data Quality Score Fix

**Changes**:
1. Fix `check_missing_candles()` to accept a `timeframe_ms` parameter instead of assuming 60_000ms
2. For BBO/TRADE data spanning short durations, report `data_coverage_pct` based on actual event density per hour, not expected 1-minute bars
3. Add `span_warning` to quality score when observed span < 1 minute

### Phase 6.3: Functional Tests

**File**: `tests/test_phase6_research.py`

**Tests to add**:
- `test_read_norm_events()` — verify correct event counts per symbol/event_type
- `test_compute_data_quality_score()` — verify scoring with known good/poor data
- `test_generate_dataset_manifest()` — verify manifest structure and checksums
- `test_check_duplicate_records()` — verify duplicate detection
- `test_check_out_of_order()` — verify out-of-order detection
- `test_evaluate_promotion()` — verify gate blocking/promotion with various evidence
- `test_create_strategy_record()` — verify record persistence
- `test_run_experiment()` — verify experiment execution and record
- `test_run_strategy_family_sweep()` — verify family sweep

### Phase 6.4: Version Bump

- Bump `APP_VERSION` from `0.6.0-phase6` to `0.6.1-fixed` (or keep at 0.6.0-phase6 if fixing in-place)

---

## Next Steps

1. Fix data ingestion pipeline (separate BBO/trade)
2. Fix data quality score
3. Add functional tests
4. Run full test suite to verify no regressions
5. Document findings in PHASE6_AUDIT_REPORT.md
6. Proceed to Phase 7 architecture