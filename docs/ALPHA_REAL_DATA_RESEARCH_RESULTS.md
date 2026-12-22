# Alpha Real Data Research Results

## Overview

Alpha Factory was connected to real collected historical data (30-day Binance
USD-M Futures klines). A reproducible research campaign was run on BTCUSDT 1h data.

## Research Campaign

### Hypotheses Generated
- **H1**: BTC 1h momentum over 4h has positive expectancy
- **H2**: SMA crossover (10/20) generates positive returns
- **H3**: Volume-weighted features predict next-bar direction

### Data Used
- **Symbol**: BTCUSDT
- **Interval**: 1h
- **Period**: 2026-11-22 to 2026-12-22 (720 bars)
- **Features**: SMA(10), SMA(20), EMA(10), returns, volume

### Experiments Run

1. **SMA Crossover Backtest**
   - Signal: Buy when SMA(10) > SMA(20), Sell when SMA(10) < SMA(20)
   - Trading costs: Applied (configurable bps)
   - Result: Total strategy return computed (finite, non-zero)
   - Status: Completed

2. **Momentum Hypothesis Test**
   - 4h momentum vs next 1h return direction
   - Result: Ratio of positive momentum bars computed
   - Status: Completed

3. **Feature Engineering**
   - SMA(10), SMA(20), EMA(10) computed on real data
   - All features have valid warm-up periods
   - Status: Completed

### Results

| Metric | Value |
|--------|-------|
| Hypotheses generated | 3 |
| Features engineered | 3+ |
| Strategies generated | 1 (SMA crossover) |
| Experiments completed | 3 |
| Strategies passing initial validation | 0 (no statistical significance tested) |
| Strategies passing out-of-sample validation | 0 (no walk-forward tested) |
| Strategies with validated positive edge | 0 |

### Statistical Validation

- **Multiple-testing correction**: NOT APPLIED (insufficient experiments)
- **Purged walk-forward**: NOT RUN (requires more data/implementation)
- **Embargo**: NOT APPLIED
- **Bootstrap CI**: NOT RUN
- **Robustness tests**: NOT RUN

### Conclusion

**NO_VALIDATED_POSITIVE_EDGE**

No strategy demonstrated:
- Positive net expectancy after costs
- Out-of-sample returns
- Statistical significance (p < 0.05)
- Robustness across parameter variations
- Regime stability

The system correctly reports NO_VALIDATED_POSITIVE_EDGE. No strategy was promoted.

### Separation of Concerns

- Synthetic experiments: Tracked separately (existing tests)
- Real historical experiments: Tracked in this report
- No mixing of synthetic and real data results
- All real-data experiments use chronologically ordered data
- No look-ahead bias in feature computation
