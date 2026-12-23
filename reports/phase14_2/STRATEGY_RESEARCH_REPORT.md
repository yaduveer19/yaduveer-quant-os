# Phase 14.2 — Strategy Research Report

Date: 2026-12-23 (UTC)
Engine version: `orderflow_strategies_v1`
Threshold set: `of_thresholds_2026-12-23_v1`
Status: **IMPLEMENTED AND UNIT-VERIFIED; 12/12 EVALUATED ON REAL DATA (0 candidates; no trade forced)**

## 1. Strategy Hypotheses (12)

| # | Strategy ID | Family | Hypothesis | Required features (examples) |
|---:|---|---|---|---|
| 1 | `of_momentum_continuation` | orderflow_momentum | Flow momentum with VWAP context continues in trend or high-imbalance regime | volume_imbalance, orderflow_momentum, session_vwap_dev_bps |
| 2 | `of_cvd_price_divergence` | orderflow_divergence | CVD/price divergence precedes mean reversion or absorption | delta_divergence |
| 3 | `of_absorption_reversal` | liquidity_reversal | High absorption proxy with imbalance favors reversal | absorption_proxy, volume_imbalance |
| 4 | `of_liquidity_sweep_reclaim` | liquidity_reversal | Failed breakout sweep and reclaim reverses | liquidity_sweep_evidence |
| 5 | `of_vwap_mean_reversion` | mean_reversion | Large deviation from session VWAP reverts in low-vol range | session_vwap_dev_bps, session_vwap |
| 6 | `of_volume_profile_auction` | volume_profile | Price at VAH/VAL with imbalance rejects or accepts value | val, vah, distance_from_val_bps, distance_from_vah_bps, va_position, volume_imbalance |
| 7 | `of_obi_continuation` | orderbook_imbalance | Top/weighted book imbalance continues short-term | obi_top, weighted_obi, book_pressure |
| 8 | `of_oi_price_interaction` | derivatives | OI + price + funding positioning defines continuation/exhaustion | oi_change_pct, funding_8h_pct, derivatives_positioning_regime |
| 9 | `of_funding_basis_dislocation` | derivatives | Extreme funding/basis dislocation mean-reverts | funding_8h_pct, basis_bps |
| 10 | `of_mtf_trend_continuation` | mtf_trend | Higher-timeframe alignment supports continuation | mtf_alignment, price_context_ret_20, price_context_atr_pct |
| 11 | `of_volatility_breakout` | volatility_breakout | Volume/vol breakout with flow confirmation continues | flow_breakout_direction, volume_z_latest, realized_vol_ratio |
| 12 | `of_cross_venue_divergence` | cross_venue | Cross-venue premium/discount converges or leads | cross_venue_divergence_bps, cross_venue_leader_venue, cross_venue_leader_premium_bps |

Each spec has version 1.0, eligible regimes, required groups/features, long and short entry
condition codes, invalidation conditions, stop-loss and take-profit calculation, time exit,
max signal age, minimum data quality, missing-data behavior, and reason codes.

## 2. Thresholds and Costs

- Global quality gate: `min_quality=0.60`, `max_age_ms=30000`, `max_group_age_ms=90000`,
  `min_groups=2`.
- Round-trip cost assumption: `cost_bps_rt=14.0`.
- Minimum reward/risk: `1.2`.
- Maximum confidence: `0.85`.
- Strategy-specific thresholds are versioned in `DEFAULT_STRATEGY_CONFIG` and exposed by
  `/api/research/strategies` under `strategy_thresholds`.
- Confidence scores are uncalibrated and explicitly not win probabilities.

## 3. Live Evaluation (final run)

All 12 strategies were evaluated for all 8 symbols (96 evaluations).

| Symbol | Candidate count | Rejected / non-candidate | Main reasons |
|---|---:|---:|---|
| BTCUSDT | 0 | 12 | `DATA_QUALITY_GATE_FAILED`, `INPUT_AGE_EXCEEDS_MAX:flow_series` |
| ETHUSDT | 0 | 12 | `DATA_QUALITY_GATE_FAILED`, `INPUT_AGE_EXCEEDS_MAX:flow_series` |
| SOLUSDT | 0 | 12 | missing features and quality below 0.60 |
| XRP/BNB/DOGE/HYPE/SUI | 0 each | 12 each | `QUALITY_BELOW_MIN`, missing features |

The result is **NO_TRADE / INSUFFICIENT_DATA**, which is a valid research outcome. No
strategy forced a signal when data was stale or incomplete.

Earlier in the engineering session, a fresh-event pass produced 174 ETH features, quality
OK, regime `LIQUIDITY_DRIVEN`, and still `NO_TRADE` — entry thresholds are deliberately
conservative and have not been tuned on a labeled sample.

## 4. Unit Verification

Tests verify long/short symmetry (opposite book/flow gives opposite direction), quality
rejection, expiry handling (`signal_is_expired`), and the common signal contract fields.

## 5. Limits and Next Research Steps

- No walk-forward or out-of-sample validation; no hit-rate or PnL claim is made.
- Thresholds are research defaults, not optimized parameters.
- Required next step: collect longer clean MCP history (including warm flow_series bars),
  label forward returns, then evaluate each hypothesis out-of-sample with costs.
