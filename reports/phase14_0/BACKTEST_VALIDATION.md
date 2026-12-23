# Phase 14.0 — Backtest Validation Report

## 1. Performance Evaluation Framework

### Metrics Calculated for Every Strategy and Symbol

| Metric | Definition |
|--------|-----------|
| Win rate | Winning trades / Total trades |
| Average win | Mean P&L of winning trades |
| Average loss | Mean P&L of losing trades |
| Profit factor | Gross profit / Gross loss |
| Net expectancy | (Win% × Avg Win) - (Loss% × Avg Loss) - Fees - Spread - Slippage - Funding |
| Average holding time | Mean duration of all trades |
| Maximum drawdown | Peak-to-trough equity decline |
| Sharpe ratio | (Mean return - Risk-free rate) / Std deviation of returns |
| Sortino ratio | (Mean return - Risk-free rate) / Std deviation of downside returns |
| Fees contribution | Total fees as % of gross P&L |
| Slippage contribution | Total slippage as % of gross P&L |
| Funding contribution | Total funding as % of gross P&L |
| MAE (Max Adverse Excursion) | Maximum adverse price movement before exit |
| MFE (Max Favorable Excursion) | Maximum favorable price movement before exit |
| Consecutive losses | Maximum consecutive losing trades |
| Tail loss | 95th percentile worst trade loss |
| Risk of ruin | Probability of losing X% of capital |
| Trade count | Total trades in sample |
| Confidence intervals | Bootstrap CI for key metrics |

## 2. Validation Methods

| Method | Description | Purpose |
|--------|-------------|---------|
| Chronological train/validation/test | 60/20/20 chronological split | Prevent look-ahead bias |
| Walk-forward validation | Rolling window with out-of-sample test | Detect overfitting over time |
| Purged time-series validation | Gap between train and test to prevent leakage | Prevent data leakage |
| Out-of-sample testing | Test on data not used in development | True performance estimate |
| Bootstrap analysis | Resample trades to estimate CI | Statistical confidence |
| Parameter sensitivity | Test across parameter ranges | Detect overfitting to params |
| Multiple-testing correction | Adjust p-values for multiple strategies | Prevent false positives |
| PBO (Probability of Backtest Overfitting) | Probability that in-sample best is out-of-sample worst | Overfitting detection |
| DSR (Deflated Sharpe Ratio) | Sharpe adjusted for multiple testing and non-normality | Realistic performance |

## 3. Classification Rules

| Result | Condition | Action |
|--------|-----------|--------|
| PASS | Net expectancy > 0, sufficient trades, out-of-sample holds | Candidate for paper trading |
| FAIL | Net expectancy ≤ 0, even with high win rate | Reject strategy |
| INSUFFICIENT_EVIDENCE | < 20 trades in any period | Cannot evaluate, need more data |
| PARTIAL | Mixed results across periods | Investigate further |
| BLOCKED | Data quality insufficient | Fix data, re-run |

## 4. Key Rules

1. **90% win rate with negative expectancy = FAIL** — Win rate alone is meaningless
2. **No future data** — All calculations use data available at trade time
3. **No look-ahead bias** — No knowledge of future prices
4. **No survivorship bias** — All symbols included, no cherry-picking
5. **No optimization on final OOS period** — Final test is truly blind
6. **No synthetic data** — Only real, recorded market data
7. **Sample size thresholds** — Enforced minimum trades for significance

## 5. Trade & Opportunity Recording

For every strategy:
- Every trade recorded: entry, exit, P&L, reason, regime, features
- Every rejected opportunity recorded: why rejected, what conditions were met
- Full audit trail for reproducibility
- No selective recording

## 6. Honest Assessment

- Validation framework design complete; implementation pending
- 19 metrics calculated for every strategy/symbol
- 9 validation methods available
- Classification rules enforce evidentiary standards
- No strategy approved without independent out-of-sample validation
- Sample size thresholds prevent premature conclusions
