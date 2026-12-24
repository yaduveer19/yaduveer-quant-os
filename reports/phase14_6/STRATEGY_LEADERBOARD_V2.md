# Phase 14.6 — Multi-Timeframe Order-Flow Strategy Leaderboard (v2)

Generated: `2026-12-24T08:35:24.745768+00:00`  
Data: `HISTORICAL_BINANCE_VISION` — 15m/1h order-flow bars resampled causally from 5m aggTrades  
Protocol: chronological: first 70% walk-forward, final 30% untouched holdout; walk-forward n_folds=4, purge=6, embargo=6  
Safety: `LIVE_AUTHORIZED = UNREACHABLE`

## Verdict

**HOLDOUT_POSITIVE_CANDIDATES_NOT_VALIDATED** — criteria: untouched final holdout: net expectancy > 0 AND profit factor > 1.2 at base costs.

Rows passing the numeric holdout rule (expectancy > 0 and PF > 1.2 at base costs). These are CANDIDATES, not promoted strategies: samples are small and 40 strategy/timeframe/execution rows were compared.
- `of_volume_profile_auction` (1h, maker): holdout trades=2, expectancy=$2.6174, PF=inf, net=$5.2349, holdout base-cost avg return=0.2617%
- `of_volume_profile_auction` (1h, taker): holdout trades=2, expectancy=$2.3809, PF=inf, net=$4.7619, holdout base-cost avg return=0.2381%
- `of_cvd_price_divergence` (1h, maker): holdout trades=25, expectancy=$2.0655, PF=2.974, net=$51.6373, holdout base-cost avg return=0.8606%
- `of_cvd_price_divergence` (1h, taker): holdout trades=25, expectancy=$1.8808, PF=2.722, net=$47.0212, holdout base-cost avg return=0.7837%
- `of_oi_price_interaction` (15m, maker): holdout trades=33, expectancy=$1.1596, PF=1.697, net=$38.2657, holdout base-cost avg return=0.7653%
- `of_oi_price_interaction` (15m, taker): holdout trades=34, expectancy=$0.7199, PF=1.397, net=$24.4755, holdout base-cost avg return=0.4895%
- `of_oi_price_interaction` (1h, maker): holdout trades=16, expectancy=$0.2478, PF=1.221, net=$3.9643, holdout base-cost avg return=0.0661%
- `of_vwap_mean_reversion` (1h, maker): holdout trades=6, expectancy=$0.2187, PF=1.706, net=$1.312, holdout base-cost avg return=0.0262%
No passing row also has positive walk-forward expectancy with PF > 1.2 at base costs.
Validated positive edge (holdout + walk-forward + stress-cost confirmation): **False**.

## v2 Leaderboard — Walk-Forward (first 70%) and Untouched Holdout (final 30%)

| TF | Exec | Strategy | WF Trades | WF PF | WF Exp $ | WF Net $ | WF Base Cost Avg % | Holdout Trades | Holdout WR | Holdout PF | Holdout Exp $ | Holdout Net $ | Holdout Base Cost Avg % | Holdout Rule Pass? |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1h | maker | `of_volume_profile_auction` | 6 | 0.93 | -0.113 | -0.68 | -0.02% | 2 | 100.0% | ∞ | 2.617 | 5.23 | 0.26% | YES |
| 1h | taker | `of_volume_profile_auction` | 6 | 0.83 | -0.267 | -1.60 | -0.04% | 2 | 100.0% | ∞ | 2.381 | 4.76 | 0.24% | YES |
| 1h | maker | `of_cvd_price_divergence` | 58 | 0.74 | -0.536 | -31.08 | -0.43% | 25 | 56.0% | 2.97 | 2.066 | 51.64 | 0.86% | YES |
| 1h | taker | `of_cvd_price_divergence` | 58 | 0.68 | -0.670 | -38.87 | -0.56% | 25 | 56.0% | 2.72 | 1.881 | 47.02 | 0.78% | YES |
| 15m | maker | `of_oi_price_interaction` | 60 | 1.19 | 0.355 | 21.28 | 0.01% | 33 | 45.5% | 1.70 | 1.160 | 38.27 | 0.77% | YES |
| 15m | taker | `of_oi_price_interaction` | 60 | 1.07 | 0.142 | 8.53 | -0.18% | 34 | 44.1% | 1.40 | 0.720 | 24.48 | 0.49% | YES |
| 1h | maker | `of_oi_price_interaction` | 30 | 0.75 | -0.486 | -14.59 | -0.08% | 16 | 43.8% | 1.22 | 0.248 | 3.96 | 0.07% | YES |
| 1h | maker | `of_vwap_mean_reversion` | 11 | 0.55 | -1.322 | -14.54 | -0.24% | 6 | 33.3% | 1.71 | 0.219 | 1.31 | 0.03% | YES |
| 15m | maker | `of_volume_profile_auction` | 41 | 0.65 | -0.838 | -34.36 | -0.66% | 21 | 42.9% | 1.13 | 0.297 | 6.23 | 0.10% | no |
| 1h | taker | `of_oi_price_interaction` | 30 | 0.70 | -0.590 | -17.69 | -0.13% | 16 | 43.8% | 1.12 | 0.141 | 2.25 | 0.04% | no |
| 1h | taker | `of_vwap_mean_reversion` | 11 | 0.52 | -1.452 | -15.97 | -0.27% | 6 | 33.3% | 1.16 | 0.065 | 0.39 | 0.01% | no |
| 15m | maker | `of_absorption_reversal` | 6 | 3.08 | 1.784 | 10.70 | 0.36% | 4 | 50.0% | 1.02 | 0.035 | 0.14 | 0.01% | no |
| 15m | maker | `of_volatility_breakout` | 24 | 0.64 | -0.896 | -21.51 | -0.38% | 29 | 41.4% | 0.87 | -0.355 | -10.28 | -0.17% | no |
| 15m | taker | `of_volume_profile_auction` | 41 | 0.55 | -1.144 | -46.91 | -0.87% | 22 | 36.4% | 0.85 | -0.389 | -8.55 | -0.14% | no |
| 15m | taker | `of_absorption_reversal` | 6 | 2.24 | 1.307 | 7.84 | 0.26% | 4 | 25.0% | 0.77 | -0.507 | -2.03 | -0.10% | no |
| 15m | taker | `of_volatility_breakout` | 24 | 0.57 | -1.132 | -27.17 | -0.47% | 29 | 41.4% | 0.78 | -0.599 | -17.37 | -0.29% | no |
| 1h | maker | `of_mtf_trend_continuation` | 47 | 1.15 | 0.290 | 13.62 | -0.10% | 25 | 36.0% | 0.71 | -0.600 | -15.00 | -0.25% | no |
| 1h | maker | `of_volatility_breakout` | 7 | 0.00 | -3.287 | -23.01 | -0.27% | 5 | 40.0% | 0.54 | -0.696 | -3.48 | -0.09% | no |
| 1h | taker | `of_mtf_trend_continuation` | 47 | 1.09 | 0.167 | 7.87 | -0.20% | 25 | 36.0% | 0.66 | -0.713 | -17.81 | -0.30% | no |
| 1h | taker | `of_volatility_breakout` | 7 | 0.00 | -3.356 | -23.49 | -0.29% | 5 | 40.0% | 0.49 | -0.794 | -3.97 | -0.10% | no |
| 15m | maker | `of_mtf_trend_continuation` | 135 | 0.84 | -0.399 | -53.89 | -0.95% | 78 | 33.3% | 0.64 | -1.005 | -78.36 | -1.31% | no |
| 15m | maker | `of_cvd_price_divergence` | 131 | 0.60 | -1.110 | -145.41 | -2.36% | 71 | 31.0% | 0.65 | -1.041 | -73.93 | -1.23% | no |
| 15m | maker | `of_vwap_mean_reversion` | 92 | 0.59 | -1.140 | -104.86 | -1.90% | 54 | 35.2% | 0.62 | -1.061 | -57.30 | -0.95% | no |
| 15m | taker | `of_mtf_trend_continuation` | 135 | 0.75 | -0.658 | -88.83 | -1.53% | 79 | 32.9% | 0.56 | -1.262 | -99.68 | -1.66% | no |
| 15m | taker | `of_cvd_price_divergence` | 131 | 0.53 | -1.372 | -179.70 | -2.93% | 71 | 31.0% | 0.56 | -1.387 | -98.47 | -1.64% | no |
| 15m | taker | `of_vwap_mean_reversion` | 92 | 0.51 | -1.428 | -131.40 | -2.34% | 54 | 31.5% | 0.52 | -1.398 | -75.51 | -1.26% | no |
| 15m | taker | `of_momentum_continuation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 15m | taker | `of_liquidity_sweep_reclaim` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 15m | taker | `of_obi_continuation` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 15m | taker | `of_funding_basis_dislocation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 15m | taker | `of_cross_venue_divergence` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 15m | maker | `of_momentum_continuation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 15m | maker | `of_liquidity_sweep_reclaim` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 15m | maker | `of_obi_continuation` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 15m | maker | `of_funding_basis_dislocation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 15m | maker | `of_cross_venue_divergence` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 1h | taker | `of_momentum_continuation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | taker | `of_absorption_reversal` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | taker | `of_liquidity_sweep_reclaim` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | taker | `of_obi_continuation` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 1h | taker | `of_funding_basis_dislocation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | taker | `of_cross_venue_divergence` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 1h | maker | `of_momentum_continuation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | maker | `of_absorption_reversal` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | maker | `of_liquidity_sweep_reclaim` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | maker | `of_obi_continuation` | — | — | — | — | — | — | — | — | — | — | — | unavailable |
| 1h | maker | `of_funding_basis_dislocation` | 0 | 0.00 | — | 0.00 | —% | 0 | —% | 0.00 | — | 0.00 | —% | no |
| 1h | maker | `of_cross_venue_divergence` | — | — | — | — | — | — | — | — | — | — | — | unavailable |

## Phase 14.5 v1 (5m) Reference (read-only historical artifact)

| Strategy | Status | OOS Trades | Win Rate | PF | Expectancy $ | Net PnL $ | Max DD | Base Cost Avg % |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `of_funding_basis_dislocation` | `INSUFFICIENT_DATA` | 67 | 35.8% | 0.43 | -1.720 | -115.23 | 11.95% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_cvd_price_divergence` | `INSUFFICIENT_DATA` | 74 | 28.4% | 0.33 | -1.922 | -142.24 | 14.26% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_oi_price_interaction` | `REJECTED_NO_EDGE` | 1401 | 19.3% | 0.30 | -1.956 | -2741.03 | 274.10% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_volume_profile_auction` | `INSUFFICIENT_DATA` | 14 | 28.6% | 0.37 | -2.072 | -29.00 | 3.77% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_vwap_mean_reversion` | `INSUFFICIENT_DATA` | 92 | 25.0% | 0.33 | -2.232 | -205.33 | 21.12% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_mtf_trend_continuation` | `INSUFFICIENT_DATA` | 43 | 20.9% | 0.33 | -2.483 | -106.77 | 11.64% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_momentum_continuation` | `INSUFFICIENT_DATA` | 6 | 16.7% | 0.18 | -3.192 | -19.15 | 2.33% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_absorption_reversal` | `INSUFFICIENT_DATA` | 9 | 11.1% | 0.12 | -3.630 | -32.67 | 3.69% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_volatility_breakout` | `INSUFFICIENT_DATA` | 1 | 0.0% | 0.00 | -7.766 | -7.77 | 0.78% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_liquidity_sweep_reclaim` | `INSUFFICIENT_DATA` | 0 | — | 0.00 | — | 0.00 | 0.00% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_obi_continuation` | `INSUFFICIENT_DATA` | 0 | — | — | — | 0.00 | 0.00% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |
| `of_cross_venue_divergence` | `INSUFFICIENT_DATA` | 0 | — | — | — | 0.00 | 0.00% | — (Phase 14.5 reporting bug; fixed in Phase 14.6) |

## Baselines on the Untouched Holdout (same 30% window per timeframe, base costs)

| Timeframe | Baseline | Trades | Avg Net Return % | Avg Max DD % |
|---|---|---:|---:|---:|
| 15m | `buy_and_hold` | 6 | 0.006% | 0.05% |
| 15m | `flat` | 0 | 0.000% | 0.00% |
| 15m | `momentum` | 201 | -2.732% | 4.92% |
| 15m | `mean_reversion` | 156 | -2.087% | 2.82% |
| 15m | `random_entry` | 92 | -0.376% | 1.59% |
| 1h | `buy_and_hold` | 6 | 0.004% | 0.05% |
| 1h | `flat` | 0 | 0.000% | 0.00% |
| 1h | `momentum` | 51 | -0.869% | 2.45% |
| 1h | `mean_reversion` | 36 | -0.187% | 1.07% |
| 1h | `random_entry` | 19 | 1.093% | 0.78% |
| 5m | `buy_and_hold` | 6 | 0.096% | 0.17% |
| 5m | `flat` | 0 | 0.000% | 0.00% |
| 5m | `momentum` | 571 | -7.239% | 10.11% |
| 5m | `mean_reversion` | 511 | -11.631% | 12.09% |
| 5m | `random_entry` | 288 | -4.107% | 5.17% |

## Summary
- Total v2 rows (timeframe x execution x strategy): **48**
- Rows with walk-forward trades: **26**; total WF trades: **1296**
- Rows with holdout trades: **26**; total holdout trades: **741**
- Verdict: **HOLDOUT_POSITIVE_CANDIDATES_NOT_VALIDATED**
- `of_obi_continuation` and `of_cross_venue_divergence` are unavailable in Vision archives (no L2 depth / multi-venue quotes).
- `of_funding_basis_dislocation` only trades when a fresh basis is available; Vision archives have no 5m mark-price basis, so it abstains rather than use stale funding-time mark prices.
