# STATISTICAL VALIDATION SPECIFICATION (Phase 4)

Module: `python/yq/research/validation.py`.

## Anti-leakage & split rules
- Time-series data is **never** randomly shuffled.
- `chronological_split`: sequential `train / val / test` with `purge_bars` + `embargo_bars` gaps.
- `purged_walk_forward_splits`: expanding or rolling sequential folds with purge + embargo.
- `detect_lookahead_leakage`: multiplies strictly future bars (`candles[t+1:]`) by `shock_mult`
  and asserts feature output at `t` is unchanged.
- `detect_label_overlap`: checks if any training label end index overlaps the test start index.

## Robustness & multiple-testing tools
- `bootstrap_ci`: deterministic seeded percentile bootstrap CI (`mean` or `median`).
- `monte_carlo_trade_sequence`: resamples observed R-multiples to inspect DD & ruin spread.
- `parameter_sensitivity`: sweeps parameter grids and reports `min`/`max`/`mean`/`std`/`positive_fraction`.
- `multiple_testing_correction`: Bonferroni and Benjamini-Hochberg FDR adjustments.
- `deflated_sharpe_ratio`: Bailey & Lopez de Prado DSR approximation penalizing `n_trials`.
- `estimate_pbo`: simplified CSCV Probability of Backtest Overfitting across chronological half-splits.
