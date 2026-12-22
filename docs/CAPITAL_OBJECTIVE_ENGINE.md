# Capital Objective Engine

## Overview

The Capital Objective Engine calculates the probability of reaching the
$1,000,000 target within 10 calendar days. It uses only validated empirical
strategy data for projections. If no validated strategy exists, it reports
NO_VALIDATED_POSITIVE_EDGE.

## Configuration

- Target: USD $1,000,000 (configurable)
- Horizon: 10 calendar days (configurable)
- Starting capital: user-configurable
- Trading costs: configurable
- Maximum drawdown: configurable
- Risk-of-ruin tolerance: configurable

## Calculations

1. Required daily compounding: r = (T/C)^(1/N) - 1
2. Required per-trade compounding
3. Net return after costs
4. Target-reaching probability
5. Capital-loss probability
6. Risk of ruin
7. Maximum drawdown
8. Ending capital distribution
9. Sensitivity to trading frequency
10. Sensitivity to volatility
11. Sensitivity to fees and slippage
12. Sensitivity to strategy expectancy

## Required Returns (Mathematical, Not Forecast)

| Starting Capital | 5-Day Daily Return | 10-Day Daily Return |
|-----------------|-------------------|---------------------|
| $1,000 | 298.11% | 99.53% |
| $5,000 | 188.54% | 69.86% |
| $10,000 | 151.20% | 58.49% |
| $25,000 | 109.13% | 44.61% |
| $50,000 | 82.06% | 34.93% |
| $100,000 | 58.49% | 25.89% |

## Safety

- NO_VALIDATED_POSITIVE_EDGE reported when no validated edge exists
- No automatic leverage or risk increase to reach target
- Hypothetical simulations clearly distinguished from empirical projections
- LIVE_AUTHORIZED = UNREACHABLE
