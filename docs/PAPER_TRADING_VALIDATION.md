# Paper Trading Validation

## Phase 10 Part 10H: Autonomous Paper Trading Integration

### Overview
Paper trading connects validated research candidates to the existing paper broker for real-time observation.

### Paper Account Lifecycle

1. **Account creation** — Initial paper account with configured starting equity
2. **Position tracking** — Real-time position reconciliation
3. **Fee accounting** — Maker/taker fees applied per trade
4. **Funding accounting** — Funding rate payments applied
5. **Order state transitions** — Pending → Filled → Closed
6. **Partial fills** — Partial fill handling
7. **Portfolio snapshots** — Periodic portfolio snapshots
8. **Strategy attribution** — P&L attribution by strategy
9. **Drawdown monitoring** — Real-time drawdown tracking
10. **Risk events** — Risk limit breach events
11. **Daily reports** — Daily P&L and risk reports

### Strategy Shutdown Conditions

A strategy is suspended when:
- Data quality deteriorates
- Execution behavior degrades
- Risk limits breached
- Drawdown exceeds threshold
- Slippage exceeds expected
- Win rate drops below threshold

### Paper Trading Data Sources

- Actual market data (Binance, Bybit, OKX, Hyperliquid)
- Deterministic replay (for reproducible testing)
- No fabricated fills or prices

### Risk Events

- Max drawdown breach
- Position limit breach
- Daily loss limit breach
- Margin call
- Liquidation proximity

### Integration Points

- Existing paper broker (paper_broker.py)
- Existing risk engine (risk_engine.py)
- Strategy lifecycle (strategy_lifecycle.py)
- Alpha memory (alpha_memory.py)

### Safety

- LIVE_AUTHORIZED = UNREACHABLE
- Paper trading only — no real-money execution
- All fills from actual market data or deterministic replay
- Strategy suspension is automatic on risk breach