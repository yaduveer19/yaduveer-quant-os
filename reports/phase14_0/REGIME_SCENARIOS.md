# Phase 14.0 — Market Regime and Scenario Engine Report

## 1. Regime Classifier Design

### Overview

Regime classifier distinguishes between market states where evidence supports it. For each symbol, evaluates strategies under multiple regimes.

### Regime Definitions

| Regime | Description | Evidence Required |
|--------|-------------|-------------------|
| Trending market | Price moving directionally, higher highs/lower lows | ADX > 25, higher highs ≥ 3, lower lows ≥ 3 |
| Ranging market | Price oscillating between levels, no clear direction | ADX < 20, price within bands |
| High volatility | Volatility above normal range | Realized vol > 80th percentile historical |
| Low volatility | Volatility below normal range | Realized vol < 20th percentile historical |
| Liquidity expansion | Volume and order flow increasing | 24h volume ↑, order book depth ↑ |
| Liquidity contraction | Volume and order flow decreasing | 24h volume ↓, order book depth ↓ |
| Strong aggressive buying | Net aggressive buy flow, delta > 0 sustained | Delta > 0 for N consecutive bars |
| Strong aggressive selling | Net aggressive sell flow, delta < 0 sustained | Delta < 0 for N consecutive bars |
| Absorption | Passive side holds against aggressive flow | Microstructure events show absorption |
| Liquidation-driven movement | Price move accompanied by liquidation cascade | Liquidation events correlate with price |
| Uncertain/poor-quality data | Insufficient or noisy data | < Min data threshold, high noise ratio |

### Classifier Logic

For each symbol, classifier outputs:
- Primary regime (highest confidence evidence)
- Secondary regime (supporting evidence)
- Regime confidence score (0-1)
- Data quality score (0-1)
- Insufficient data flag if below minimum thresholds

## 2. Strategy-to-Regime Matrix

| Strategy | Trending | Ranging | High Vol | Low Vol | Liquidity Expansion | Liquidity Contraction | Strong Buy | Strong Sell | Absorption | Liquidation | Uncertain |
|----------|----------|---------|----------|---------|---------------------|----------------------|------------|-------------|------------|-------------|-----------|
| 1. Liquidity sweep | ✅ | ❌ | ⚠️ | ❌ | ✅ | ❌ | ⚠️ | ❌ | ⚠️ | ❌ | ❌ |
| 2. Order-flow imbalance | ✅ | ❌ | ⚠️ | ❌ | ✅ | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| 3. Absorption reversal | ⚠️ | ✅ | ❌ | ⚠️ | ✅ | ❌ | ❌ | ❌ | ✅ | ❌ | ❌ |
| 4. VWAP deviation | ⚠️ | ✅ | ❌ | ⚠️ | ⚠️ | ❌ | ⚠️ | ⚠️ | ❌ | ❌ | ❌ |
| 5. Value-area rejection | ⚠️ | ✅ | ⚠️ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ⚠️ |
| 6. Breakout + delta | ✅ | ❌ | ⚠️ | ❌ | ✅ | ❌ | ✅ | ❌ | ❌ | ❌ | ❌ |
| 7. CVD divergence | ✅ | ❌ | ⚠️ | ❌ | ⚠️ | ❌ | ⚠️ | ⚠️ | ❌ | ✅ | ❌ |
| 8. OI expansion | ✅ | ⚠️ | ⚠️ | ❌ | ✅ | ❌ | ✅ | ❌ | ❌ | ✅ | ❌ |
| 9. Liquidation cascade | ⚠️ | ⚠️ | ✅ | ❌ | ❌ | ❌ | ✅ | ✅ | ❌ | ✅ | ❌ |
| 10. Failed breakout | ❌ | ✅ | ❌ | ✅ | ⚠️ | ⚠️ | ❌ | ❌ | ❌ | ❌ | ✅ |
| 11. Multi-timeframe pullback | ✅ | ⚠️ | ⚠️ | ❌ | ⚠️ | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ |
| 12. Microstructure scalping | ⚠️ | ✅ | ⚠️ | ⚠️ | ✅ | ❌ | ⚠️ | ⚠️ | ❌ | ❌ | ❌ |

- ✅ = Suitable
- ❌ = Unsuitable
- ⚠️ = Conditional (depends on evidence strength)

## 3. Scenario Engine Capabilities

For each symbol, engine evaluates:
- Regime suitability per strategy
- Data quality gate (minimum thresholds before any trade)
- Expected net edge (after fees, spread, slippage, funding)
- Cost elimination check (if spread + fees > edge, no trade)
- Quality-of-data reasons to reject trade

Engine output:
```
Strategy A: SUITABLE for Trending regime, edge = +0.15% per trade
Strategy B: UNSUITABLE for Ranging regime, data quality INSUFFICIENT
No trade: Spread + fees eliminate edge entirely
No trade: Insufficient evidence (< 20 trades in sample period)
```

## 4. No Forced Trading

Engine never forces a trade just to reach a daily trade count. Conditions:
- Suitable regime + sufficient evidence + positive net edge + costs covered = trade
- Any condition missing = no trade

## 5. Honest Assessment

- Regime classifier design complete; implementation pending
- 11 regimes defined with evidence requirements
- Strategy-to-regime matrix provides guidance, not guarantees
- Data quality gates enforce minimum thresholds
- No forced trading — "no trade" is valid output
- All classifications backed by measurable criteria
