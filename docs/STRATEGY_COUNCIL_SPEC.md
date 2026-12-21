# STRATEGY COUNCIL SPECIFICATION (Phase 4)

Module: `python/yq/research/council.py` (`council_v4.0`).

## Verdicts
- `LONG_CANDIDATE`
- `SHORT_CANDIDATE`
- `NO_TRADE`
- `INSUFFICIENT_DATA`

No majority voting. Final paper-trade authorization belongs strictly to the independent
deterministic Risk Engine (`python/yq/risk.py`).

## Weighting & gating rules
1. **Hard data gates:** non-`OK`/`HEALTHY` DQ or `data_age_ms > max_age_ms` → `INSUFFICIENT_DATA`.
2. **Hard regime veto:** `EVENT_SHOCK`, `LIQUIDITY_STRESS`, `CONFLICTING` → `NO_TRADE`.
3. **Composite weight per active strategy:**
   `w = w_regime * w_oos * w_calibration * w_redundancy`
   - `w_regime`: suitability table per market regime.
   - `w_oos`: `1.25` if OOS `trades >= 30` and `expectancy > 0`, `0.35` if negative, `0.75` if unvalidated.
   - `w_calibration`: derived from Brier score (discounts poorly calibrated strategies).
   - `w_redundancy`: `max(0.35, 1.0 - 0.5 * max_abs_corr)` penalizes correlated peers.
4. **Conflict & MTF penalties:** opposing weighted score ratio `>= max_oppose_ratio` → `NO_TRADE`;
   MTF disagreements apply a `0.82` confidence penalty and remain recorded in `disagreements`.
5. **Conservative price synthesis:** tightest stop and nearest target among supporting strategies.
6. **Expected net return screening:** blocks if mean `expected_net_bps < min_expected_net_bps`.
