# Phase 14.5 Audit & Verification (Phase 14.6, Part A)

Audited commit: `87b016bd29211bdfe68d48677bcde2231ab9b044` (`feat(phase14.5): Binance Data Vision backfill, real 4-fold walk-forward validation & WS reconnect hardening`)

Scope reviewed:
- `python/yq/research/vision_walkforward.py`
- `python/yq/data/binance_vision.py`
- `python/yq/research/orderflow_backtest.py` (contract of `orderflow_cost_sensitivity()`)
- `reports/phase14_5/*` (read-only historical artifacts; not modified)

All Phase 14.5 reports (`reports/phase14_5/evidence.json`, `PHASE14_5_STATUS.json`, `PHASE14_5_REPORT.md`, `STRATEGY_LEADERBOARD.md`, `vision_backfill.json`) are preserved unchanged.
`LIVE_AUTHORIZED` remains `UNREACHABLE`.

## Findings and fixes

### A1 (FIXED) `Base Cost Avg %` was `—` for every strategy

- `orderflow_cost_sensitivity()` in `orderflow_backtest.py` returns:
  - `"rows"`: per-cost metric rows (`label`, `trades`, `net_return_pct`, `profit_factor_net`, ...)
  - `"cost_grid"`: the cost tier settings (no metrics)
- `vision_walkforward.py` read `cs.get("grid")`, a key that does not exist. The loop was empty and `cost_base_avg_return_pct` was `None` for all 12 strategies, so `STRATEGY_LEADERBOARD.md` printed `—` for `Base Cost Avg %`.
- Fix: added `extract_cost_grid_rows(cs)` in `vision_walkforward.py` (prefers `"rows"`, accepts legacy metric rows under `"grid"`), and used it in `run_vision_walk_forward`.
- Also fixed `cost_high_avg`: it was guarded by `if base_rets else None`; it now uses `high_rets`.
- Regression tests:
  - `tests/test_phase14_6_edge_redesign.py::test_extract_cost_grid_rows_reads_backtester_rows_key` (4 tiers, trades > 0, numeric `net_return_pct`, monotonic cost drag)
  - `tests/test_phase14_6_edge_redesign.py::test_walkforward_leaderboard_populates_numeric_cost_base_avg` (synthetic Vision archive with trades; `cost_base_avg_return_pct` and `cost_high_avg_return_pct` are numeric and non-null)

### A2 (FIXED) Baseline net return was `null` in Phase 14.5 evidence

- `vision_walkforward.py` read `m.get("net_return_pct")` from `run_baseline_backtest()` metrics, but `compute_performance_metrics()` returns `total_net_return_pct` (as used correctly by `baseline_cost_sensitivity()`). As a result `baselines_5m` in `reports/phase14_5/evidence.json` had `net_return_pct: null` for all baselines.
- Fix: read `total_net_return_pct` first and fall back to `net_return_pct`. Phase 14.6 baseline tables use the corrected code.

### A3 (FIXED) Funding backfill was not resumable and had no retry

- `BinanceVisionBackfiller.backfill_symbol()` fetched funding via REST every run with one attempt, no retry, and overwrote `funding/<SYMBOL>/latest.parquet` on success only. The Phase 14.5 run hit one timeout for `BTCUSDT`, leaving its Vision funding file missing (`funding_rows: 0`, one error).
- Fix in `binance_vision.py`:
  - `fetch_funding_rest(..., retries=2)` retries with exponential backoff (3 attempts total, 30 s timeout in the backfill path).
  - The funding step now checks whether a verified cached file exists. If REST fails and a verified cache exists, it preserves the cache and records `funding_cached_preserved: true` / `funding_errors`; a failed fetch no longer destroys or hides prior data.
- Result in the Phase 14.6 14-day backfill: all 6 symbols have `funding_rows: 200` and `errors: []`, including `BTCUSDT`.

### A4 (FINDING) Stale funding-time mark price was used as a live basis in v1

- v1 `build_pit_fused_snapshot()` computed `basis_bps = (close - funding.mark_price) / mark_price * 10000` using the funding event's `mark_price` regardless of its age (funding is every 8 hours).
- Measured on the Phase 14.5 5-day `BTCUSDT` archive (bars 60-400, every 5th bar): median `|basis_bps|` was **76.34 bps**, max **267.54 bps**, far above the regime threshold `basis_bps_high = 10.0`. Combined with the 0.05% OI trigger, this is the real cause of `DERIVATIVES_DRIVEN` on 1,052-1,159 of 1,440 bars (**73-80%**) in every symbol. The Phase 14.5 report attributed it to "OI/funding dislocation"; the dominant trigger was the stale mark price.
- The fix is in the v2 snapshot (`vision_redesign.py`): `basis_bps` is only populated when the funding mark price is at most 5 minutes old; otherwise it is `None` with provenance `STALE_FUNDING_MARK_IGNORED_AGE_MS_*`. The v2 regime classifier also ignores non-fresh basis values.
- With this fix, `DERIVATIVES_DRIVEN` drops to **6.5%** of 15m bars and **7.1%** of 1h bars (see Phase 14.6 report), and trends/volatility/range regimes are no longer masked.

### A5 (AUDIT NOTE, not changed in v1) Silent funding fallback

- `run_vision_walk_forward()` catches every exception from `dataset_engine.load_funding()` and sets `funding = []` without recording the error. Strategies that require funding then silently abstain. v2 records `dataset.load_errors` and `dataset.per_symbol[*].funding_source`.

### A6 (OTHER EDGE CASES / LIMITATIONS)

- `binance_vision.py` docstring mentions monthly funding archives, but the code only uses the public REST endpoint (`/fapi/v1/fundingRate`, limit 200). This is sufficient for 14 days and read-only; the docstring is optimistic.
- `load_vision_bars()` loads all Parquet rows for a symbol/kind into memory. At 14 days this is 4,032 rows per symbol/kind (small, safe for 8 GB RAM). A multi-month archive would need chunked loading.
- `parse_metrics_csv_stream()` reads the first 8 columns (current USD-M metrics layout). Older Binance Vision metrics files can have a different column layout; verify the schema before backfilling older dates.
- In `run_vision_walk_forward()`, the combined OOS cost sensitivity uses `bt_bars[first_oos_idx:]` while signals are collected from fold test ranges. The walk-forward test ranges are contiguous after `min_train_obs`, so this remains causal; the per-fold simulations are the primary OOS results.
- `aggregate_aggtrades_stream_to_5m_bars()` keeps one day of 5m buckets (price bins) in memory and streams the CSV; observed RSS during the 14-day backfill was about 49 MB, well below the 350 MB target.

## Test suite verification

Command: `PYTHONPATH=python python -m pytest tests/ -o addopts="" -q --disable-warnings`

- Result: **844 passed, 1 skipped, 0 failed** in 96.81s (warnings only).
- New Phase 14.6 tests: **13 passed**.
- Combined Phase 14.3-14.6 suites (new + Phase 14.5 + Phase 14.4 + Phase 14.3 validation lab): **74 passed** in 5.69s.

## Phase 14.5 report status after audit

- Phase 14.5's own honest conclusion (`NO_VALIDATED_POSITIVE_EDGE` on 5m, 1,707 OOS trades, all strategies net negative) is not contradicted by this audit. Its cost-grid and baseline columns were blank/null due to A1/A2, and the `DERIVATIVES_DRIVEN` diagnosis was caused by A4 (stale basis), not genuine derivative dislocation.
