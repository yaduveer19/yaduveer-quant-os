# Phase 14.0 — Strategy Research Report

## 1. Research Engine Design

### Overview

An independent research engine tests multiple strategy families against historical data. These are research hypotheses, not approved trading signals. No strategy is assumed profitable before independent validation.

### Initial Research Families

| # | Strategy Family | Entry Conditions | Invalidation | Stop-loss | Target | Max Holding Time |
|---|----------------|------------------|--------------|-----------|--------|------------------|
| 1 | Liquidity sweep and reclaim | Price breaks key level, then reclaims it | Price fails to return | Fixed % of entry | Fixed % of entry | 4h |
| 2 | Order-flow imbalance continuation | Delta exceeds threshold, continues in same direction | Delta reverses | Fixed % of entry | 1.5× risk | 3h |
| 3 | Absorption reversal | Absorption detected, then price reverses | Price continues in original direction | Fixed % of entry | 2× risk | 4h |
| 4 | VWAP deviation and mean reversion | Price deviates > N bps from VWAP, reverts | Price extends deviation | VWAP + 2× deviation | VWAP - 2× deviation | 3h |
| 5 | Volume-profile value-area rejection | Price trades outside value area, rejects | Price enters value area | Fixed % of entry | Fixed % of entry | 4h |
| 6 | Breakout with delta confirmation | Price breaks level + delta confirms direction | Delta fails to confirm | Fixed % of entry | 2× risk | 4h |
| 7 | Spot/perpetual CVD divergence | Spot CVD and perp CVD diverge, then converge | Divergence widens | Fixed % of entry | 1.5× risk | 4h |
| 8 | OI expansion and price confirmation | OI expands + price confirms direction | OI contracts without price | Fixed % of entry | 2× risk | 4h |
| 9 | Liquidation-cascade continuation | Liquidation cascade detected, follow direction | Cascade reverses | Fixed % of entry | 2× risk | 3h |
| 10 | Failed breakout and liquidity trap | Price breaks level, reverses quickly | Breakout sustains | Fixed % of entry | None | 2h |
| 11 | Multi-timeframe trend pullback | 1m trend against 1h/4h trend | Trend resumes | Fixed % of entry | 1.5× risk | 5h |
| 12 | Spread/depth-aware microstructure scalping | Tight spread + depth in favor + small move | Spread widens / depth disappears | Fixed % of entry | Fixed % of entry | 1h |

## 2. Mathematical Entry Definitions

For every strategy:

```python
# Example: Liquidity sweep
def entry_conditions(market_data):
    """
    Liquidity sweep: price breaks level L, then closes back above/below L
    """
    price = market_data['price']
    levels = market_data['liquidity_levels']
    
    # Sweep below support
    if price < levels['support'] and market_data['volume'] > min_volume:
        # Check if price reclaims
        if price > levels['support'] + min_reclaim:
            return True, "liquidity_sweep_support"
    
    # Sweep above resistance
    if price > levels['resistance'] and market_data['volume'] > min_volume:
        if price < levels['resistance'] - min_reclaim:
            return True, "liquidity_sweep_resistance"
    
    return False, None
```

## 3. Invalidation & Stop-loss Logic

For every strategy:
- **Invalidation**: Condition that means thesis is wrong; exit immediately
- **Stop-loss**: Risk management; protects capital if trade goes against
- Both defined mathematically, no discretionary overrides

Stop-loss examples:
- Fixed % of entry (e.g., 1% risk)
- ATR-based (e.g., 1.5× ATR)
- Level-based (e.g., below/above key level)

## 4. Target Logic

For every strategy:
- **Fixed % of entry** (e.g., 2× risk)
- **Level target** (e.g., next support/resistance)
- **Trailing stop** activates after trade moves in favor

No martingale, no doubling down, no auto leverage escalation.

## 5. Fee, Spread, Slippage & Funding

For every strategy:
- **Fees**: taker fee × trade size (configurable, e.g., 0.02% Binance)
- **Spread**: Current spread in bps, added to entry cost
- **Slippage**: Estimated as % of order size / market depth
- **Funding**: For perp pairs, funding rate × holding time
- All explicitly included in expectancy calculation

## 6. Net Expectancy Calculation

For every strategy:
```
Expectancy = (Win % × Avg Win) - (Loss % × Avg Loss)
```
- Includes fees, spread, slippage, funding
- Not annualized; per-trade expectancy
- 90% win rate with negative expectancy classified as FAIL

## 7. Trade Recording

For every strategy:
- Every trade recorded: entry, exit, P&L, reason
- Every rejected opportunity recorded: why rejected
- No look-ahead bias or future data
- Chronological train/validation/test splits

## 8. Parameter Sensitivity

For every strategy:
- Parameters NOT optimized on final out-of-sample period
- Sensitivity analysis across parameter ranges
- If too sensitive → likely overfitted, reject

## 9. Sample Size & Evidence Thresholds

| Condition | Action |
|-----------|--------|
| < 20 trades | Mark INSUFFICIENT_EVIDENCE |
| 20-50 trades | Report with caveats, not actionable |
| 50-100 trades | Preliminary, needs more data |
| 100-200 trades | Substantial, but validate out-of-sample |
| 200+ trades | Significant, can inform paper trading |

## 10. Honest Assessment

- Research engine design complete; implementation pending
- 12 strategy families defined as hypotheses
- All entries/invalidation/targets mathematically defined
- Fee/spread/slippage/funding included in expectancy
- No strategy approved until independent validation
- Sample size thresholds enforce evidentiary standards
