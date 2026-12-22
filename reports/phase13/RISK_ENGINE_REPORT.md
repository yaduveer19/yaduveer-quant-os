# Phase 13 — Risk Engine Report

## Status: IMPLEMENTED (code), TESTED

## Risk Engine
- Location: python/yq/live_execution/risk/__init__.py
- Classes: RiskEngine, RiskLimits, RiskCheckResult, RiskVerdict, KillSwitchState

## Pre-Trade Checks (22 checks)
1. Kill switch status
2. Lock status
3. Data freshness
4. Exchange status (connected)
5. Reconciliation status
6. Sufficient balance
7. Sufficient margin
8. Max order notional
9. Max position size
10. Max leverage
11. Max risk per trade
12. Max daily loss (USD)
13. Max daily loss (percentage)
14. Max drawdown
15. Symbol exposure
16. Correlation exposure
17. Minimum liquidity
18. Max spread
19. Max slippage estimate
20. Max open orders
21. Max daily trades
22. Liquidation distance

## Post-Trade Checks
- Actual position size vs expected
- Actual average fill vs expected
- Realized PnL
- Unrealized PnL
- Margin usage
- Liquidation distance
- Stop-loss status
- Take-profit status
- Exposure drift
- Reconciliation discrepancies

## Safety Mechanisms
- Hard risk veto (cannot be overridden by strategy/LLM/optimization agents)
- Daily loss lock
- Drawdown lock
- Stale-data lock
- Exchange disconnect lock
- Position mismatch lock
- Emergency cancel-all procedure
- Emergency reduce-risk procedure
- Persistent kill switch
- No martingale, no loss chasing, no unlimited leverage
- Prefers NO TRADE over unsafe trade

## Test Coverage
- 15+ test methods covering pre-trade pass/block, kill switch, emergency procedures, post-trade, locks, daily loss tracking, drawdown tracking
