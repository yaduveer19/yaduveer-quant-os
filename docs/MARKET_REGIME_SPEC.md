# MARKET REGIME SPECIFICATION (Phase 4)

Module: `python/yq/research/regime.py` (`regime_v1`).

## Regimes & priority rules (rule-based deterministic baseline)
Evaluated strictly from past closed bars + optional L2/flow features in priority order:
1. `CONFLICTING` — when `data_quality` is not `OK`/`HEALTHY` (confidence `0.0`).
2. `EVENT_SHOCK` — when `|last_log_ret| / vol_long >= 4.0`.
3. `LIQUIDITY_STRESS` — when `spread_bps >= 12.0` or book gap `> 25 bps`.
4. `HIGH_VOL` — when `vol_ratio >= 1.60` and `atr_pct >= 0.8%`.
5. `VOL_EXPANSION` — when `vol_ratio >= 1.35`.
6. `VOL_CONTRACTION` — when `vol_ratio <= 0.65`.
7. `TREND_UP` / `TREND_DOWN` — when `|slope_norm| >= 0.18` and `|ret_20| >= 0.8%` with matching sign (else `CONFLICTING`).
8. `LOW_VOL` — when `atr_pct <= 0.25%` and variance ratio is near random walk (`[0.7, 1.3]`).
9. `RANGE` — default baseline.

Every output contains `regime`, `coarse_regime` (`TREND`/`RANGE`/`HIGH_VOL`), `confidence`,
`evidence`, `feature_ts_ms`, `model_version`, `data_quality`, `transition_reason`
(`PREV->NEXT:REASON` or `STAY_REGIME:REASON`), and full `provenance`.

## Optional candidate: `bayesian_regime_filter`
Lightweight 3-state (`TREND_DOWN`, `RANGE`, `TREND_UP`) sticky Markov Gaussian filter using
pure Python/math (no external HMM package). Retained as a research candidate only; never
replaces the rule-based baseline without demonstrated out-of-sample improvement.
