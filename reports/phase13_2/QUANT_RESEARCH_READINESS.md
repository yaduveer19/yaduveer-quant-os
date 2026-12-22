# Phase 13.2 — Quant Research Readiness Report

## Date: 2026-12-22

## 1. Data Quality Gate

### 1.1 Gate Before Strategy Evaluation

The research engine consumes only:
- Valid order books (state = VALID)
- Verified trades (from aggTrade events)
- Synchronized timestamps (exchange_ts_ms + receive_ts_ms)
- Valid market features (quality_state = HEALTHY)
- Correct instrument metadata (from exchangeInfo)

### 1.2 Data-Quality Gate Implementation

```python
# From agents.py - non-HEALTHY stream blocks council/risk
if stream_status != "HEALTHY":
    raise DATA_QUALITY_GATE_ERROR
    # Reason: STREAM_<status>
```

### 1.3 Quality States

| State | Meaning | Strategy Allowed |
|-------|---------|------------------|
| HEALTHY | All data fresh and valid | ✅ Yes |
| DEGRADED | Latency > threshold | ⚠️ Warning |
| STALE | No update > stale_ms | ❌ No |
| DISCONNECTED | No connection | ❌ No |
| INVALID | Book corrupted | ❌ No |

## 2. Strategy Research Layer

### 2.1 Candidate Strategy Families

The research engine supports multiple candidate strategy families (Phase 4):

| Family | Description | Data Required |
|--------|-------------|---------------|
| Order-flow imbalance | OBI-based signals | VALID book + aggTrade |
| Microprice pressure | Microprice deviation from mid | VALID book + BBO |
| Liquidity depletion | Depth gap detection | VALID book (top 20) |
| Aggressive trade delta | Net buyer/seller per window | aggTrade (m flag) |
| CVD divergence | Cumulative volume delta vs price | aggTrade + price |
| Volume-profile location | Price-volume distribution | aggTrade + candles |
| Volatility expansion/contraction | ATR / realized vol changes | Candles + book |
| Market regime transitions | Regime classification | All features |
| Multi-timeframe confirmation | Cross-timeframe signal alignment | Multiple intervals |
| Execution-cost-aware combinations | Signal + cost model | All features + cost model |

### 2.2 Validation Methods (Phase 4, Phase 11)

| Method | Description | Status |
|--------|-------------|--------|
| Walk-forward analysis | Rolling train/test windows | ✅ Implemented |
| Purged time-series validation | Gap between train/test | ✅ Implemented |
| Embargo | Additional gap after test | ✅ Implemented |
| Bootstrap | Resampling for confidence | ✅ Implemented |
| Monte Carlo | Simulation of trade sequences | ✅ Implemented |
| Deflated Sharpe Ratio (DSR) | Multiple testing correction | ✅ Implemented |
| Probability of Backtest Overfitting (PBO) | Overfitting detection | ✅ Implemented |
| Multiple-testing correction | Bonferroni, FDR | ✅ Implemented |
| Parameter sensitivity | Grid search stability | ✅ Implemented |
| Out-of-sample testing | Holdout validation | ✅ Implemented |
| Transaction-cost modelling | Fees, slippage, funding | ✅ Implemented |
| Capacity and slippage modelling | Market impact | ✅ Implemented |

### 2.3 Explicit Outcomes

The system must use these explicit outcomes when appropriate:

| Outcome | Condition |
|---------|-----------|
| `NO_VALIDATED_POSITIVE_EDGE` | No strategy passes validation gates |
| `INSUFFICIENT_VALIDATION_DATA` | Not enough data for statistical significance |
| `NO_TRADE` | No valid signal at current time |
| `TARGET_INFEASIBLE_UNDER_CURRENT_RISK_CONSTRAINTS` | Capital target cannot be reached under risk limits |

## 3. Extreme Capital Challenge Mathematics

### 3.1 Challenge Objective

INR 1,000 reference capital → USD 1,000,000

### 3.2 Required Math

| Metric | Calculation |
|--------|-------------|
| Required equity multiple | 1,000,000 / (1,000 / INR_per_USD) |
| Required net return per trade | (target / capital)^(1/100) - 1 |
| Required net return per day | Based on trades per day |
| Fee burden | Sum of all fees across trades |
| Slippage burden | Sum of all slippage across trades |
| Funding burden | Sum of funding costs across trades |
| Liquidation risk | Probability of margin call |
| Maximum drawdown | Worst peak-to-trough decline |
| Risk of ruin | Probability of losing all capital |
| Expected shortfall | Average loss in worst 5% |
| Tail loss | Worst-case single trade loss |
| Consecutive-loss sensitivity | Impact of N consecutive losses |
| Leverage sensitivity | Impact of leverage changes |
| Probability of reaching target | Under stated assumptions |

### 3.3 50/100/200 Trade Scenarios

For each scenario, calculate:
- Required win rate
- Required profit factor
- Required per-trade return
- Probability of reaching target
- Risk of ruin
- Maximum drawdown

### 3.4 Safety Rules

| Rule | Status |
|------|--------|
| No fixed win rate assumption without empirical evidence | ✅ Enforced |
| No fabricated Monte Carlo calibration | ✅ Enforced |
| No synthetic simulations labelled as real-market validation | ✅ Enforced |
| System may conclude TARGET_INFEASIBLE | ✅ Allowed |
| Aspirational targets never force a trade | ✅ Enforced |

## 4. Mission Engine Integration

### 4.1 Phase 12 Missions (Preserved)

| Mission | Description | Status |
|---------|-------------|--------|
| Mission 1 | Capital growth challenge | ✅ Preserved |
| Mission 2 | Risk-adjusted returns | ✅ Preserved |
| Mission 3 | Consistency challenge | ✅ Preserved |

### 4.2 Mission Accounting

- Separate from paper trading
- Separate from real account state
- Monte Carlo simulation available
- No real-money execution

## 5. Research Data Interface

### 5.1 Clean Data Contract

The strategy research layer consumes only:
- Valid order books (state = VALID)
- Verified trades (from aggTrade events)
- Synchronized timestamps (exchange_ts_ms + receive_ts_ms)
- Valid market features (quality_state = HEALTHY)
- Correct instrument metadata (from exchangeInfo)

### 5.2 Feature Contract

Every feature contains:
- `source_timestamp_ms`: When the source event was received
- `calculation_timestamp_ms`: When the feature was calculated
- `symbol`: Trading symbol
- `venue`: Exchange venue
- `quality_state`: HEALTHY | DEGRADED | STALE | INVALID
- `calculation_version`: e.g., "microstructure_v1", "tradeflow_v1"

## 6. Safety Invariants

| Invariant | Status |
|-----------|--------|
| No strategy promoted on training performance alone | ✅ Enforced |
| No trade forced by aspirational target | ✅ Enforced |
| No real-money execution | ✅ Enforced |
| LIVE_AUTHORIZED = UNREACHABLE | ✅ Enforced |
| Data quality gate before strategy evaluation | ✅ Enforced |
| Risk engine 22 checks preserved | ✅ Enforced |
