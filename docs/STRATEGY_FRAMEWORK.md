# STRATEGY FRAMEWORK & MULTI-TIMEFRAME SPEC (Phase 4)

Module: `python/yq/research/strategies.py` (`strategies_v1`).

## Common interface
- `StrategySpec`: ID, version, name, required data/features, eligible regimes, entry/exit/SL/TP
  logic, `time_exit_bars`, invalidations, `expected_cost_bps_rt`, `max_risk_pct`.
- `StrategySignal`: `LONG | SHORT | ABSTAIN | INSUFFICIENT_DATA`, `score [-1,1]`, `confidence`,
  `entry/stop/target`, `expected_gross_bps`, `expected_net_bps`, `reasons`, `abstain_reason`,
  `evidence`, `provenance`.

## 10 research strategy implementations
1. `stat_momentum` — volatility-normalized 10/20-bar return z-score alignment.
2. `mean_reversion` — z-score(20) + RSI(14) extremes, blocked in trend/shock regimes.
3. `vol_breakout` — Donchian(20) on prior closed bars gated by `vol_ratio >= 1.05`.
4. `orderflow_imbalance` — L2 `obi_5`, `obi_20`, and `microprice_dev_bps` alignment (returns `INSUFFICIENT_DATA` without valid L2 book).
5. `liquidity_pressure` — top-of-book L2 queue pressure proxy + depth change (not L3).
6. `vwap_reversion` — `>= 2 * ATR` deviation from rolling VWAP in non-trending regimes.
7. `volume_profile` — rejection outside VAH/VAL back toward POC.
8. `delta_cvd_divergence` — trade-flow delta vs price divergence (requires trade flow).
9. `regime_conditional` — momentum in `TREND_*`, mean reversion in `RANGE`/`LOW_VOL`.
10. `cross_sectional_rs` — top/bottom quartile peer return dispersion `>= 1.5%` (requires `>= 4` peers).

None are assumed profitable; `ABSTAIN` and `INSUFFICIENT_DATA` are normal outcomes.

## Multi-timeframe analysis (`1m, 3m, 5m, 15m, 30m, 1h, 4h`)
`resample_closed_candles(candles, target_tf, as_of_ts_ms)` strictly includes only HTF bars
with `bucket_start + tf_ms <= as_of_ts_ms` — preventing higher-timeframe look-ahead.
Disagreements across timeframes emit explicit `MTF_CONFLICT:...` flags rather than hiding conflict.
