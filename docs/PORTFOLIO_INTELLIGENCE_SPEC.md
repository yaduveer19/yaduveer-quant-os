# Portfolio Intelligence Specification

## Phase 10 Part 10G: Portfolio Intelligence and Allocation Research

### Capabilities

1. **Cross-strategy correlation** — Correlation matrix between strategies
2. **Cross-symbol correlation** — Correlation between traded symbols
3. **Exposure aggregation** — Total exposure across all positions
4. **Portfolio volatility** — Portfolio-level volatility computation
5. **Risk contribution** — Individual strategy risk contributions
6. **Drawdown contribution** — Individual strategy drawdown contributions
7. **Risk parity** — Equal risk contribution allocation
8. **Robust allocation** — Allocation robust to estimation error
9. **Liquidity-aware sizing** — Position sizing based on liquidity
10. **Fractional Kelly research** — Kelly-based allocation research
11. **Dynamic risk budgets** — Adaptive risk allocation
12. **Capital allocation simulation** — Simulated allocation outcomes

### Allocation Methods

| Method | Description |
|--------|-------------|
| Equal weight | 1/N allocation |
| Inverse volatility | Weight by 1/vol |
| Mean-variance | Markowitz optimization |
| Risk parity | Equal risk contribution |
| Fractional Kelly | Kelly-based with safety factor |

### Portfolio Metrics

- Portfolio expected return
- Portfolio variance
- Portfolio standard deviation
- Sharpe ratio
- Diversification benefit
- Risk concentration (Herfindahl)
- Maximum drawdown
- Risk of ruin

### Correlation Detection

Detects when several strategies are effectively expressing the same risk:
- Correlation > 0.7 between strategies → flag
- Risk contribution > 50% from one strategy → flag
- Drawdown contribution > 50% from one strategy → flag

### Safety

- No automatic capital allocation to unvalidated strategies
- All proposed allocations must pass deterministic Risk Engine
- LIVE_AUTHORIZED = UNREACHABLE
- No real-money execution