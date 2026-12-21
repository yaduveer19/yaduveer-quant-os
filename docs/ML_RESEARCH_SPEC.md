# ML RESEARCH SPECIFICATION (Phase 4)

Module: `python/yq/research/ml.py` (`ml_research_v1`).

## Environment & dependency discipline
Uses only the already-installed lightweight Windows-compatible stack:
`numpy 2.4.6`, `pandas 2.3.3`, `scipy 1.17.1`, `scikit-learn 1.9.0`.
`polars`, `statsmodels`, `xgboost`, `lightgbm`, and `torch` are intentionally NOT installed
in Phase 4 to keep laptop RAM/disk footprint low.

## Pipeline
1. `build_tabular_dataset`: causal OHLCV features, cost-threshold binary label, explicit
   `label_end_idx` for purging, deterministic `dataset_hash`.
2. Chronological split (`60/20/20`) with `purge_bars = embargo_bars = horizon`.
3. Imputation (`median`) and `StandardScaler` fit strictly on training rows.
4. Baseline vs candidates: `logistic_baseline` (primary), `gaussian_nb`, `random_forest`
   (shallow depth=4), `hist_gradient_boosting` (shallow depth=3).
5. Platt scaling calibration fit strictly on validation logits; evaluated OOS with
   Brier score, ROC-AUC, log-loss, and ECE.
6. Promotion gate: complex model sets `beats_baseline=True` **only** if it improves both
   OOS Brier score (`-0.002`) and ROC-AUC (`+0.01`) over `logistic_baseline`.
7. Unsupervised diagnostics: `KMeans(3)` + `IsolationForest(0.05)` fit on train only.
8. Drift monitoring: `population_stability_index` (PSI) + `ks_drift_check` (2-sample KS).
9. Registry: `register_model_record` stores SHA-256-hashed **JSON-only** model cards in
   `data/research/models/` (no untrusted pickle deserialization).

## Execution authority
**NONE.** No ML model can transmit orders or override the deterministic Risk Engine.
