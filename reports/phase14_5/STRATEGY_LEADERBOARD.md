# Phase 14.5 — Order-Flow Strategy Walk-Forward Leaderboard

Generated: `2026-12-23T21:59:03.243959+00:00`  
Data Mode: `HISTORICAL_BINANCE_VISION` (5m aggTrades order-flow bars + metrics OI + funding)  
Safety: `LIVE_AUTHORIZED = UNREACHABLE`

| Rank | Strategy | Status | OOS Trades | Win Rate | Profit Factor | Expectancy ($) | Net PnL ($) | Max DD | Base Cost Avg % |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | `of_funding_basis_dislocation` | `INSUFFICIENT_DATA` | 67 | 35.8% | 0.43 | -1.720 | -115.23 | 11.95% | — |
| 2 | `of_cvd_price_divergence` | `INSUFFICIENT_DATA` | 74 | 28.4% | 0.33 | -1.922 | -142.24 | 14.26% | — |
| 3 | `of_oi_price_interaction` | `REJECTED_NO_EDGE` | 1401 | 19.3% | 0.30 | -1.956 | -2741.03 | 274.10% | — |
| 4 | `of_volume_profile_auction` | `INSUFFICIENT_DATA` | 14 | 28.6% | 0.37 | -2.072 | -29.00 | 3.77% | — |
| 5 | `of_vwap_mean_reversion` | `INSUFFICIENT_DATA` | 92 | 25.0% | 0.33 | -2.232 | -205.33 | 21.12% | — |
| 6 | `of_mtf_trend_continuation` | `INSUFFICIENT_DATA` | 43 | 20.9% | 0.33 | -2.483 | -106.77 | 11.64% | — |
| 7 | `of_momentum_continuation` | `INSUFFICIENT_DATA` | 6 | 16.7% | 0.18 | -3.192 | -19.15 | 2.33% | — |
| 8 | `of_absorption_reversal` | `INSUFFICIENT_DATA` | 9 | 11.1% | 0.12 | -3.630 | -32.67 | 3.69% | — |
| 9 | `of_volatility_breakout` | `INSUFFICIENT_DATA` | 1 | 0.0% | 0.00 | -7.766 | -7.77 | 0.78% | — |
| 10 | `of_liquidity_sweep_reclaim` | `INSUFFICIENT_DATA` | 0 | — | 0.00 | — | 0.00 | 0.00% | — |
| 11 | `of_obi_continuation` | `INSUFFICIENT_DATA` | 0 | — | — | — | 0.00 | 0.00% | — |
| 12 | `of_cross_venue_divergence` | `INSUFFICIENT_DATA` | 0 | — | — | — | 0.00 | 0.00% | — |

## Summary
- Total OOS trades across all strategies: **1707**
- Strategies with positive net OOS PnL: `[]`
- Strategies passing full `PAPER_ELIGIBLE` gates: `[]`
- Strategies unavailable in Vision archives (require live L2 / multi-venue): `['of_obi_continuation', 'of_cross_venue_divergence']`
