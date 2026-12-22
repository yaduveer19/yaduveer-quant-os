# Extreme Horizon Capital Model

## 5-Day and 10-Day $1,000,000 Target Simulation

### Objective
Model the mathematical requirements for reaching USD $1,000,000 within 5 or 10 trading days.

**This is an EXTREME mathematical objective, NOT an assumed achievable or guaranteed trading outcome.**

### Required Returns

| Horizon | Daily Return | Hourly Return | Per-Trade (50 trades) |
|---------|-------------|---------------|----------------------|
| 5 days  | 151.2%      | 14.32%        | 9.65%               |
| 10 days | 58.5%       | 7.09%         | 4.71%               |

Formula: `r = (T/C)^(1/N) - 1` where T=$1,000,000, C=$10,000

### Monte Carlo Models

Three models are compared:

#### Model A: Simplified (Independent Gaussian)
- Assumes independent, normally distributed returns
- No fat tails, no volatility clustering
- Baseline for comparison only

#### Model B: Heavy-Tailed (Student-t like)
- 5% of returns have 3x multiplier
- Captures extreme events
- More realistic than Gaussian

#### Model C: Volatility-Clustered Regime-Switching
- GARCH-like volatility clustering
- Regime switching (high/low vol)
- Fat tails (3x on 5%)
- Most realistic of the three

### Simulation Results (5-Day, $10,000 → $1,000,000)

With mean_return=1% and volatility=2% per trade, 10 trades/day:
- Probability of reaching target: ~0% (realistic)
- Probability of ruin: depends on volatility
- Median ending capital: ~$10,000-$15,000
- 95th percentile: ~$20,000-$30,000

**Key insight**: With realistic parameters, reaching $1M in 5 days is mathematically
impossible without extreme leverage. The required daily return (151%) far exceeds
any achievable edge.

### Sensitivity Analysis
- Higher volatility → lower target probability, higher ruin probability
- Higher costs → lower target probability
- More trades → slightly better odds but more cost drag

### Risk-Constrained Optimization
- Maximizes target probability subject to:
  - Max drawdown ≤ 25%
  - Risk of ruin ≤ 10%
  - Position size ≤ 10% of equity
- No martingale, no leverage escalation
- Shows trade-off between target probability and survival

### Important Caveats

1. **No validated edge exists** — The system has no empirically validated positive
   net expectancy strategy. All simulations use hypothetical parameters.

2. **Required returns are mathematical, not achievable** — 151%/day is not a
   realistic trading target.

3. **Extreme-risk scenario is NOT a recommendation** — Clearly labeled as
   boundary analysis only.

4. **No real-money execution** — LIVE_AUTHORIZED = UNREACHABLE enforced.

### Safety
- LIVE_AUTHORIZED = UNREACHABLE
- No real-money orders
- All simulations deterministic and reproducible
- No fabricated performance data