# Quant Mathematical Library Specification

## Version
- **Spec Version**: 0.7.0-phase8
- **Math Library Version**: quant_math_library_v1

## Overview
A structured mathematical research library for YADUVEER QUANT OS. Organized into
6 categories with complete documentation, variable definitions, input validation,
numerical stability considerations, reference tests, edge-case tests, and known
limitations.

Every formula must have: mathematical definition, variable definitions, unit
conventions, input validation, numerical stability considerations, independent
reference tests, edge-case tests, documentation, and known limitations.

The objective is correctness, reproducibility, and statistical validity — not
trading profitability or mathematical superiority.

## 1. Probability and Statistics

### Formulas and Definitions

#### Probability Distributions

**Gaussian (Normal) Distribution**
```
f(x | μ, σ²) = 1/√(2πσ²) × exp(-(x-μ)²/(2σ²))
```
- μ: mean, units same as x
- σ²: variance, units of x²
- σ: standard deviation, same units as x
- Input validation: σ > 0, -∞ < μ < ∞, -∞ < x < ∞
- Numerical stability: use log-sum-exp for extreme values
- Reference test: scipy.stats.norm.pdf matches within 1e-10
- Edge cases: σ → 0 (degenerate), σ → ∞ (uniform-like)
- Limitation: assumes finite variance; Cauchy distribution has undefined variance

**Bernoulli Distribution**
```
P(X=x) = pˣ × (1-p)¹⁻ˣ, x ∈ {0,1}
```
- p: probability of success, 0 ≤ p ≤ 1
- Input validation: 0 ≤ p ≤ 1
- Reference test: mean = p, var = p(1-p)

**Binomial Distribution**
```
P(X=k) = (n choose k) × pᵏ × (1-p)ⁿ⁻ᵏ, k ∈ {0,...,n}
```
- n: number of trials, n ≥ 0 integer
- p: success probability, 0 ≤ p ≤ 1
- Input validation: n ≥ 0 integer, 0 ≤ p ≤ 1
- Reference test: scipy.stats.binomial.pmf matches
- Edge cases: k > n (probability = 0), p = 0 or p = 1

**Poisson Distribution**
```
P(X=k) = (λᵏ × e⁻ˡ) / k!, k ∈ {0,1,2,...}
```
- λ: rate parameter, λ > 0
- Input validation: λ > 0
- Reference test: scipy.stats.poisson.pmf matches
- Edge cases: λ → 0 (approaches Bernoulli), large λ (approaches Gaussian)

#### Conditional Probability
```
P(A|B) = P(A∧B) / P(B), where P(B) > 0
```
- Input validation: P(B) > 0
- Numerical stability: use log probabilities if P(B) is very small

#### Bayesian Inference
```
P(θ|D) ∝ P(D|θ) × P(θ)
```
- Prior: P(θ) — subjective or conjugate
- Likelihood: P(D|θ) — model likelihood
- Posterior: P(θ|D) — updated belief
- Input validation: proper prior (integrates to 1)

#### Hypothesis Testing
```
H₀: null hypothesis (no effect)
H₁: alternative hypothesis (effect exists)
test statistic: T = (x̄ - μ₀) / (s/√n)
p-value = P(T ≥ t_observed | H₀ true)
reject H₀ if p-value < α (typically α = 0.05)
```
- α: significance level, typically 0.05
- p-value: probability of observing extreme result if H₀ true
- Input validation: n ≥ 1, s² > 0 (for t-test), α ∈ (0,1)
- Reference test: scipy.stats.ttest matches results
- Edge cases: n = 1 (undefined variance), s² ≈ 0

#### Confidence Interval
```
x̄ ± z_{α/2} × σ/√n  (normal approx.)
or  t_{α/2, n-1} × s/√n  (t-approximation)
```
- x̄: sample mean, units same as data
- s: sample standard deviation
- n: sample size, n ≥ 2 for t-interval
- z: standard normal quantile
- t: t-distribution quantile with n-1 degrees of freedom
- Input validation: n ≥ 2, s² > 0
- Reference test: scipy.stats.t.interval matches

#### Bootstrap
- Resample with replacement B times (default B=1000)
- Calculate statistic of interest for each resample
- Use percentile method for confidence intervals
- Input validation: B ≥ 1, data length ≥ 2
- Numerical stability: use vectorized operations
- Edge cases: small data length (B large relative to n)

#### Monte Carlo
- Random sampling for numerical integration
- N samples, estimate = (1/N) × Σ f(xᵢ)
- Input validation: N ≥ 1
- Reference test: compare π estimate with known value 3.14159...
- Edge cases: N very small, deterministic seed for reproducibility

#### Multiple-Testing Correction
**Bonferroni**: α_corrected = α / m, where m = number of tests
**Benjamini-Hochberg**: 
1. Sort p-values: p_(1) ≤ p_(2) ≤ ... ≤ p_(m)
2. Find largest k such that p_(k) ≤ (k/m) × α
3. Reject H₀ for all i ≤ k

#### Sequential Testing (SPRT)
- Sequential Probability Ratio Test
- Continue sampling while likelihood ratio in intermediate region
- Stop and decide H₀ or H₁ when likelihood ratio exits boundaries
- Input validation: α ∈ (0,1), error probabilities β ∈ (0,1)

## 2. Time Series

### Stationarity Tests

#### Augmented Dickey-Fuller (ADF) Test
```
ΔYₜ = α + βt + γYₜ₋₁ + δΔYₜ₋₁ + ... + εₜ
t-statistic for γ = 0 follows non-standard distribution
```
- Null hypothesis: unit root present (non-stationary)
- Alternative: stationery
- Input validation: time series length ≥ 3, at least 2 differences
- Reference test: compare adfuller() result with critical values
- Edge cases: trend-stationary vs difference-stationary

#### KPSS Test
```
H₀: level-stationary
H₁: trend-stationary or difference-stationary
```
- Opposite null of ADF
- Input validation: same as ADF

### Autocorrelation

#### Autocorrelation Function (ACF)
```
ρₖ = Cov(Xₜ, Xₜ₊ₖ) / Var(Xₜ) = E[(Xₜ - μ)(Xₜ₊ₖ - μ)] / σ²
```
- k: lag, k ≥ 0
- Input validation: k < n/2 for reliable estimation
- Reference test: compare with stats.acf() results
- Edge cases: k = 0 → ρ₀ = 1

#### Partial Autocorrelation Function (PACF)
- Yule-Walker equations for AR model coefficients
- Input validation: same ACF assumptions

### ARIMA Model

#### AR(p) Autoregressive
```
Xₜ = ϕ₁Xₜ₋₁ + ϕ₂Xₜ₋₂ + ... + ϕₚXₜ₋ₚ + εₜ
```
- ϕᵢ: AR coefficients
- εₜ: white noise, εₜ ~ N(0, σ²)
- Input validation: stationarity requirement |ϕ₁ + ... + ϕₚ| < 1
- Reference test: compare with stats.arima.ARIMA().fit()
- Edge cases: non-stationary → difference first

#### MA(q) Moving Average
```
Xₜ = εₜ + θ₁εₜ₋₁ + θ₂εₜ₋₂ + ... + θqεₜ₋q
```
- θᵢ: MA coefficients
- εₜ: white noise
- Invertibility: |θ₁ + ... + θⱼzʲ| > 0 for |z| ≤ 1
- Reference test: compare with stats.sarima.MAQ().fit()

#### GARCH(p,q) Conditional Variance
```
σ²ₜ = ω + α₁ε²ₜ₋₁ + ... + αₚε²ₜ₋ₚ + β₁σ²ₜ₋₁ + ... + β_qσ²ₜ₋q
```
- ω > 0, αᵢ ≥ 0, βⱼ ≥ 0
- Input validation: constraints satisfied
- Reference test: compare with arch() package results
- Edge cases: α + β → 1 (integrated GARCH)

### Regime Switching

#### Hidden Markov Model (HMM) Regimes
- N hidden states, each with own distribution parameters
- Transition matrix A where aᵢⱼ = P(stateₙ₊₁=j | stateₙ=i)
- Emission distributions for each state
- Input validation: transition matrix row sums = 1
- Reference test: compare with stats.hmm() package results
- Edge cases: well-separated regimes vs overlapping

### Change-Point Detection

#### PELT Algorithm (Pruned Exact Linear Time)
- Minimize total cost: Σ c(Xᵢ:ⱼ) + penalty
- Dynamic programming with pruning
- Input validation: at least 2 data points, penalty > 0
- Reference test: compare withruptures() package results

### Cointegration

#### Engle-Granger Two-Step
1. OLS: Xₜ = α + βYₜ + εₜ, get residuals ëₜ
2. Test ëₜ for unit root (ADF test)
3. If stationery → cointegrated with cointegrating vector (α, β)

#### Johansen Test
- Trace statistic: -T × Σᵣ₌₁ʳ⁺¹ λᵢ (eigenvalues of Ω)
- Max-eigenvalue statistic: -T × λᵣ₊₁
- Input validation: at least 2 time series, cointegration rank 0 ≤ r < n
- Reference test: compare with jcitest() results

### Kalman Filtering

#### Predict-Update Cycle
```
# Predict
x̂ₜ|ₜ₋₁ = Aₜ × x̂ₜ₋₁|ₜ₋₁ + Bₜ × uₜ
Pₜ|ₜ₋₁ = Aₜ × Pₜ₋₁|ₜ₋₁ × Aₜᵀ + Qₜ

# Update
Kₜ = Pₜ|ₜ₋₁ × Hₜᵀ × (Hₜ × Pₜ|ₜ₋₁ × Hₜᵀ + Rₜ)⁻¹
x̂ₜ|ₜ = x̂ₜ|ₜ₋₁ + Kₜ × (zₜ - Hₜ × x̂ₜ|ₜ₋₁)
Pₜ|ₜ = (I - Kₜ × Hₜ) × Pₜ|ₜ₋₁
```
- A: state transition matrix
- B: control-input matrix
- Q: process noise covariance
- H: observation matrix
- R: observation noise covariance
- K: Kalman gain
- x̂: state estimate
- P: estimate covariance
- z: observation
- Input validation: matrix dimensions compatible, Q ≻ 0, R ≻ 0
- Reference test: compare with stats.calfilter() results

## 3. Market Microstructure

### Bid-Ask Spread
```
spread = ask_price - bid_price
spread_bps = spread / mid_price × 10000
mid_price = (bid_price + ask_price) / 2
```
- Input validation: ask_price ≥ bid_price ≥ 0
- Numerical stability: avoid division by zero if mid_price = 0
- Reference test: matches exchange WS data
- Edge cases: crossed book (ask < bid), zero book depth

### Microprice
```
microprice = (bid_price × ask_size + ask_price × bid_size) / (bid_size + ask_size)
```
- Input validation: bid_size + ask_size > 0
- Numerical stability: handle zero sizes
- Reference test: microstructure package comparison
- Edge cases: one side has zero size

### Order Book Imbalance
```
OBI = (bid_qty - ask_qty) / (bid_qty + ask_qty)
```
- Input validation: bid_qty + ask_qty > 0
- Range: [-1, 1]
- Numerical stability: handle near-zero total qty
- Reference test: consistent with order book depth
- Edge cases: one side empty (OBI → ±1)

### Order Flow Imbalance
```
OFI = Σ sign(trade_price - mid_price) × volume
CVD = Σ (volume_sell - volume_buy)
```
- Input validation: volume ≥ 0
- Reference test: consistent with trade flow data
- Edge cases: all trades on one side

## 4. Derivatives and Risk

### Funding Rate
```
funding_apr_pct = funding_payment / mark_price × period_days / 365 × 100
```
- Input validation: mark_price > 0, period_days > 0
- Reference test: exchange funding data comparison
- Edge cases: funding = 0 (no funding period)

### Basis
```
basis = mark_price - index_price
basis_bps = basis / index_price × 10000
```
- Input validation: index_price > 0
- Reference test: exchange data comparison
- Edge cases: basis = 0 (mark = index)

### Greeks

#### Delta (δ)
```
δ_call = N(d₁), δ_put = N(d₁) - 1
where d₁ = (ln(S/K) + (r + σ²/2)τ) / (σ√τ)
```
- S: underlying price, K: strike, r: risk-free rate, τ: time to expiry, σ: volatility
- N(): standard normal CDF
- Input validation: S > 0, K > 0, τ ≥ 0, σ > 0
- Numerical stability: d₁ avoiding extreme values
- Reference test: compare with scipy.stats.norm.cdf()
- Edge cases: τ → 0 (delta → step function), σ → ∓∞

#### Gamma (Γ)
```
Γ = N'(d₁) / (S × σ × √τ)
where N'(): standard normal PDF
```
- Input validation: same as delta
- Numerical stability: denominator avoiding zero
- Reference test: scipy.stats.norm.pdf()
- Edge cases: τ → 0, S → 0

####Theta (θ)
```
θ = -∂V/∂τ  (time decay)
```
- Input validation: τ > 0 for meaningful theta
- Reference test: finite-difference approximation
- Edge cases: τ → 0

#### Vega (ν)
```
ν = ∂V/∂σ = S × N'(d₁) × √τ
```
- Input validation: same as delta
- Reference test: compare with quantlib() results
- Edge cases: τ → ∞

#### Rho (ρ)
```
ρ_call = K × τ × e^(-rτ) × N(d₂), ρ_put = ρ_call - K × τ × e^(-rτ)
where d₂ = d₁ - σ√τ
```
- Input validation: same as delta, r ≥ 0, τ ≥ 0
- Numerical stability: exponential term
- Reference test: compare with quantlib() results
- Edge cases: τ → 0, r → ∞

### Options Payoff

#### Call Option
```
payoff_call = max(S_T - K, 0)
```
- S_T: underlying price at expiry, K: strike
- Input validation: K > 0
- Reference test: binomial tree comparison
- Edge cases: S_T = K (payoff = 0), S_T → 0 or ∞

#### Put Option
```
payoff_put = max(K - S_T, 0)
```
- Input validation: K > 0
- Reference test: binomial tree comparison
- Edge cases: S_T = K, S_T → 0 or ∞

### Liquidation Risk
```
liquidation_price = entry_price × (1 - maintenance_margin / initial_margin)
margin_ratio = equity / maintenance_margin
liquidation_probability ≈ f(volatility, time, position_size)
```
- Input validation: initial_margin > 0, maintenance_margin > 0, initial_margin > maintenance_margin
- Reference test: exchange liquidation data comparison
- Edge cases: maintenance_margin → initial_margin (liquidation price → 0)

## 5. Portfolio and Optimization

### Mean-Variance Optimization
```
w* = Σ⁻¹(μ - r_f × 1) / (1ᵀΣ⁻¹(μ - r_f × 1))
```
- w*: optimal portfolio weights, Σ⁻¹ × 1 = 1 (weights sum to 1)
- μ: vector of expected returns
- Σ: covariance matrix, Σ ≻ 0 (positive definite)
- r_f: risk-free rate
- Input validation: Σ positive definite, μ compatible dimensions, r_f ≥ 0
- Numerical stability: Σ near-singular → use pseudo-inverse with regularization
- Reference test: compare with optim() or quadprog() results
- Edge cases: Σ singular (use shrinkage estimator), μ estimated from limited data

### Risk Parity
- Equal risk contribution across assets
- Target risk contribution: RCᵢ = 1/N for N assets
- Optimization: minimize Σᵢ (RCᵢ - target)² subject to wᵀΣw = 1, 1ᵀw = 1
- Input validation: Σ positive definite, N ≥ 2
- Reference test: compare with riskParity() package
- Edge cases: correlated assets (risk concentration), ill-conditioned Σ

### Kelly Criterion (Fractional)
```
f* = (bp - q) / b
where b = odds received, p = win probability, q = lose probability = 1-p
f* ≤ f_max (fractional constraint, e.g., f_max = 0.25)
```
- f*: fraction of bankroll to wager
- Input validation: 0 ≤ p ≤ 1, b > 0, f* ≤ f_max
- Reference test: compare with Monte Carlo simulation results
- Edge cases: p = 0 or p = 1 (certainty), edge → 0 (f* → 0)

### Drawdown-Aware Allocation
- Maximize expected return subject to max drawdown constraint
- Use historical simulation for drawdown estimation
- Input validation: max_drawdown ∈ (0, 1), expected returns vector, covariance matrix
- Reference test: compare with historical drawdown simulations
- Edge cases: very conservative max_drawdown → near-cash allocation

### Correlation and Covariance
```
ρᵢⱼ = Cov(Rᵢ, Rⱼ) / (σᵢ × σⱼ)
where Cov(Rᵢ, Rⱼ) = E[(Rᵢ - μᵢ)(Rⱼ - μⱼ)]
σᵢ² = Var(Rᵢ) = E[(Rᵢ - μᵢ)²]
```
- Input validation: σᵢ > 0 for all i, matrix symmetric, Σ ≻ 0
- Numerical stability: shrinkage covariance, regularization
- Reference test: compare with numpy.cov() results
- Edge cases: n < p (more assets than observations), use Ledoit-Wolf shrinkage

### Robust Optimization
- Optimization under uncertainty set
- Worst-case return: min_{μ∈U} μᵀw
- Input validation: uncertainty set U defined, w compatible dimensions
- Reference test: compare with robustopt() package
- Edge cases: uncertainty set too conservative → overly conservative portfolio

### Transaction-Cost-Aware Allocation
- Minimize: -μᵀw + γ‖Δw‖₁
- where γ: transaction cost coefficient, Δw: weight change from prior
- Input validation: γ ≥ 0, w compatible, Δw defined
- Reference test: compare with transaction cost empirical results
- Edge cases: γ → 0 (no costs → mean-variance), γ → ∞ (all cash)

## 6. Strategy Validation

### Purged Walk-Forward Validation
- Expanding training window
- Purge/embargo bars between in-sample and out-of-sample
- Prevent look-ahead bias from serial correlation
- Input validation: purge length ≥ 0, OOS period > 0
- Reference test: compare with pywtf() or custom implementation
- Edge cases: very long purge → very little in-sample data

### Deflated Sharpe Ratio (DSR)
```
dsr = (SR - μ_SR) / σ_SR
where SR = annualized Sharpe ratio, μ_SR = E[SR], σ_SR = SD[SR]
```
- Estimated via bootstrap over walk-forward runs
- Input validation: at least 2 walk-forward runs, annualized SR computed
- Reference test: compare with bootstrap implementation
- Edge cases: single run (σ_SR undefined → DSR undefined)

### Probability of Backtest Overfitting (PBO)
```
PBO > 50% → significant overfitting risk
```
- Based on bootstrap distribution of Sharpe ratios
- Input validation: B ≥ 100 bootstrap replications
- Reference test: known PBO thresholds from literature
- Edge cases: very short backtest → high PBO

### Parameter Sensitivity (OAT)
- One-factor-at-a-time perturbation
- Δmetric = metric(w₊Δw) - metric(w)
- Input validation: valid parameter range, Δ within sensible range
- Reference test: compare with SALib or similar
- Edge cases: discontinuous response surfaces

### Regime Robustness
- Performance across identified regimes: TREND, RANGE, HIGH_VOL
- Input validation: regime labels assigned, sufficient data per regime
- Reference test: stratify by regime, compare metrics
- Edge cases: one regime dominates → limited comparison

### Net Expectancy
```
E = (W × P_win) - (L × P_loss)
where: W = win amount, L = loss amount, P_win = win probability, P_loss = loss probability
```
- Input validation: P_win + P_loss ≤ 1, W, L ≥ 0
- Reference test: compare with backtest equity curve
- Edge cases: P_win = 0 or P_loss = 0

### Profit Factor
```
PF = Gross Win / Gross Loss
```
- Gross Win: sum of all winning trade PnL
- Gross Loss: sum of absolute values of all losing trade PnL
- Input validation: Gross Loss > 0 (else PF → ∞)
- Reference test: compare with backtest aggregate PnL
- Edge cases: all trades winning → PF → ∞, all losing → PF = 0 (undefined)

### Risk of Ruin
```
ruin_probability ≈ f(capital, edge, volatility, time)
```
- Based on Kelly criterion and Brownian motion approximations
- Input validation: capital > 0, edge > 0 (positive expected value), volatility > 0, time > 0
- Reference test: compare with Monte Carlo ruin simulations
- Edge cases: edge → 0 → ruin_probability → 1, capital → ∞ → ruin_probability → 0

## Documentation Requirements for Every Formula

1. **Mathematical definition**: Equation number if applicable
2. **Variable definitions**: Symbol, unit, valid range
3. **Unit conventions**: Consistent units throughout
4. **Input validation**: Bounds checking, NaN/Inf handling
5. **Numerical stability considerations**: Avoid division by zero, log(0), etc.
6. **Independent reference tests**: pytest test functions verifying correctness
7. **Edge-case tests**: Boundary conditions, extreme values, degenerate cases
8. **Documentation**: Reference, citation, use-case description
9. **Known limitations**: When formula breaks down, assumptions, data requirements

## Implementation Notes

### Numerical Stability
- Avoid division by zero: check denominators > epsilon
- Avoid log(0): check arguments > epsilon
- Avoid overflow: clamp extreme values
- Use stable algorithms where available (e.g., Cholesky vs. eigendecomposition for Σ⁻¹)

### Reference Implementations
- Prefer established Python packages: scipy, numpy, statsmodels, quantlib, arch
- When package not available, implement and test against known results
- Document any deviations from package behavior

### Edge-Case Testing
Test these scenarios explicitly:
- Zero values where non-zero expected
- Negative values where positive expected
- Very large values (approaching infinity)
- Very small values (approaching zero)
- NaN and Inf propagation
- Correlated vs independent inputs
- Single vs multiple observations

### Independent Verification
- Implement formula twice independently
- Compare results with package implementations
- Document any differences and reasons
- Prefer package implementations when available

## Known Limitations

1. **No trading profitability claims**: Formulas are mathematically correct but
   may not produce profitable strategies without proper risk management
2. **Assumption dependence**: All formulas have underlying assumptions (stationarity,
   normality, i.i.d., etc.) that must be verified
3. **Finite data limitations**: All statistical estimates have finite-sample properties
4. **Python floating-point**: Double precision limits; extreme values may overflow
5. **No colocation or HFT claims**: Designed for research/dev hardware, not microsecond execution
6. **Single-threaded**: Python GIL limits true parallelism for Monte Carlo

## Quant Math Module Structure

```
python/yq/quant_math/
├── __init__.py          # Package init, exports, version
├── probability.py       # Distributions, hypothesis testing
├── time_series.py       # Stationarity, ARIMA, GARCH, HMM
├── microstructure.py    # Spread, OBI, OFI, market impact
├── derivatives.py       # Greeks, options, funding, risk
├── portfolio.py         # MVO, risk parity, Kelly, optimization
└── strategy_validation.py  # Purged WF, DSR, PBO, expectancy
```

## Testing Requirements

### Formula Tests (per formula)
- Unit test: basic functionality with known inputs/outputs
- Edge-case test: boundary conditions, degenerate cases
- Numerical stability test: extreme values, near-threshold inputs
- Comparison test: vs package implementation (scipy, numpy, etc.)

### Integration Tests
- Full pipeline: data → formula → output → comparison
- Regression test: existing formulas unchanged after modifications
- Performance test: execution time within budget

### Regression Tests
- Full suite (187 tests) passes after every change
- No existing tests weakened or removed
- Phase 6 and 7 findings addressed

## Launch

```bash
# Quant math library standalone test
cd yaduveer-quant-ai
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.quant_math import *
print('Quant math library ready')
# Test a simple formula
from yq.quant_math.probability import gaussian_pdf
import numpy as np
result = gaussian_pdf(0.0, mu=0.0, sigma=1.0, x=0.0)
print(f'Gaussian PDF at 0: {result}')
"

# Run full test suite
cd yaduveer-quant-ai
python -m pytest -q -o addopts=""  # 187 passed, 1 skipped
```