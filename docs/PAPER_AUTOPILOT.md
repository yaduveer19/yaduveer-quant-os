# Paper Autopilot

## Overview

The Paper Autopilot provides autonomous paper trading with virtual balances,
fill simulation, PnL accounting, exposure limits, drawdown monitoring,
and performance tracking. All fills are simulated and clearly labeled.

## Components

### PaperPortfolio
- Virtual balances (cash + positions)
- Paper order submission (market, limit, stop)
- Fill simulation (partial fills, rejections, slippage, fees)
- Position tracking with average cost
- PnL accounting (realized + unrealized)
- Exposure limits (max position %)
- Drawdown monitoring (max drawdown %)
- Event ledger (all orders and fills)
- Reproducible execution records

### Fill Simulation
- Market orders: immediate fill with slippage
- Limit orders: fill when price crosses
- Partial fills: supported
- Rejections: position limits, drawdown limits, no price
- Fees: configurable bps
- Slippage: configurable bps

### Risk Controls
- Max position size (% of portfolio)
- Max drawdown threshold
- Automatic suspension on breach
- Strategy-level performance tracking

## Safety

- All fills are SIMULATED (never presented as actual exchange fills)
- LIVE_AUTHORIZED = UNREACHABLE
- No real-money execution
- Clear labeling of simulated vs actual
