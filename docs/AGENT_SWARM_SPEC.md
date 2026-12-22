# Agent Swarm Specification

## Version
- **Spec Version**: 0.7.0-phase7
- **Total Agent Roles**: 35 (across all swarms)

## Overview
The Agent Swarm provides a structured catalog of specialized agent swarms for the
YADUVEER QUANT OS. Each swarm has defined roles, responsibilities, and integration
points. No agent claims to be active when only registered; only RUNNING agents are
considered active.

## Swarm A: Market Data Swarm (10 agents)

| # | Agent | Role | Status | Contract Notes |
|---|-------|------|--------|----------------|
| 1 | Binance Market Data Agent | MARKET_DATA | ACTIVE | Public USD-M WS; code exists; unreachable from this network (IPv6 stall). Reports CONTRACT_ONLY for non-Binance. |
| 2 | Bybit Market Data Agent | MARKET_DATA | CODE_READY_UNREACHABLE | Code exists; HTTP 000 from this network. Reports CONTRACT_ONLY. |
| 3 | OKX Market Data Agent | MARKET_DATA | CODE_READY_UNREACHABLE | Code exists; unreachable. Reports CONTRACT_ONLY. |
| 4 | Hyperliquid Data Agent | MARKET_DATA | PLANNED | Phase 3; not yet implemented. |
| 5 | Deribit Data Agent | MARKET_DATA | PARTIAL | Public BTC/ETH index only; options chain and IV surface are Phase 8. |
| 6 | Vendor Data Agent | MARKET_DATA | PLANNED | Optional paid vendors (CoinGlass etc.); no subscription, no key in Phase 1. |
| 7 | Order Book Agent | ANALYSIS | ACTIVE | Book reconstruction: REST snapshot + diff-depth sync (U/u/pu rules); gap invalidation and resync. |
| 8 | Footprint Agent | ANALYSIS | PARTIAL | aggTrade stream gives buy/sell volume, delta and CVD (100ms aggregated fills). Per-price footprint bins not built. |
| 9 | CVD and Delta Agent | ANALYSIS | ACTIVE | Streaming aggTrade buy/sell volume, delta and CVD from exchange buyer-maker flag. |
| 10 | Absorption Agent | ANALYSIS | ACTIVE | Candle heuristic: high volume with small range (QF-014 proxy). Streaming trade+book absorption not built. |

**Key**: Only Binance is currently connected. Other agents clearly report CONTRACT_ONLY or NOT_CONNECTED
instead of pretending to operate.

## Swarm B: Quant Research Swarm (14 agents)

| # | Agent | Role | Status | Notes |
|---|-------|------|--------|-------|
| 1 | Statistical Research Agent | RESEARCH | ACTIVE | Z-score, RSI, ROC, VWAP deviation. Model probabilities not yet calibrated. |
| 2 | Volatility Agent | RESEARCH | ACTIVE | RV, Parkinson, Garman-Klass, EWMA, ATR, volatility regime (closed candles). |
| 3 | Momentum Research Agent | RESEARCH | ACTIVE | Multi-timeframe momentum analysis. |
| 4 | Mean Reversion Agent | RESEARCH | ACTIVE | Z-score + RSI extremes, damped in strong trends. |
| 5 | Microstructure Agent | RESEARCH | ACTIVE | Order book features, spread, OBI, microprice. |
| 6 | Order Flow Research Agent | RESEARCH | ACTIVE | CVD, delta, flow imbalance, trade intensity. |
| 7 | Liquidity Research Agent | RESEARCH | PARTIAL | Depth walls, OBI, liquidity gaps, sweep-and-reclaim proxy. Heatmap not built. |
| 8 | Volume Profile Agent | RESEARCH | ACTIVE | POC, VAH, VAL (70% value area). |
| 9 | Derivatives Research Agent | RESEARCH | ACTIVE | Funding, mark/index basis, OI change, long/short account ratio. Liquidations Phase 8. |
| 10 | Cross-Asset Research Agent | RESEARCH | ACTIVE | Cross-exchange basis, cointegration, relative value across symbols. |
| 11 | Regime Detection Agent | RESEARCH | ACTIVE | Rule-based trend/range/high-vol classification; HMM is Phase 10 research. |
| 12 | Machine Learning Agent | RESEARCH | HOOK_ONLY | Offline LLM review only; never in tick-to-order path. |
| 13 | Model Validation Agent | RESEARCH | ACTIVE | Statistical validation, confidence intervals, baseline comparison. |
| 14 | Alpha Discovery Agent | RESEARCH | ACTIVE | Sweeps 16 strategy families; records experiments with checksums, seeds, configs. |

## Swarm C: Trading Strategy Swarm (12 agents)

| # | Agent | Role | Status | Integrated From |
|---|-------|------|--------|-----------------|
| 1 | Momentum Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 22) |
| 2 | Mean Reversion Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 23) |
| 3 | Breakout Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 24) |
| 4 | VWAP Strategy Agent | STRATEGY | ACTIVE | Existing functionality in agents.py |
| 5 | Volume Profile Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 12 features) |
| 6 | Order Flow Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 20) |
| 7 | Liquidity Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 21) |
| 8 | Funding Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 25 derivatives) |
| 9 | Open Interest Strategy Agent | STRATEGY | ACTIVE | Reused from existing agents.py (agent 25 OI features) |
| 10 | Regime-Conditional Strategy Agent | STRATEGY | ACTIVE | Uses market_regime_agent (agent 18) signals |
| 11 | Cross-Asset Strategy Agent | STRATEGY | ACTIVE | Cross-exchange comparison (agent 17) |
| 12 | MTF Strategy Agent | STRATEGY | PLANNED | Multi-timeframe; Phase 8+ |

**Key**: Reuse the existing ten strategies wherever appropriate. Do not duplicate them under new names.

## Swarm D: Risk and Portfolio Swarm (10 agents)

| # | Agent | Role | Status | Notes |
|---|-------|------|--------|-------|
| 1 | Position Sizing Agent | RISK | ACTIVE | ATR-based sizing, stop-at-mult, target-at-mult |
| 2 | Drawdown Monitoring Agent | RISK | ACTIVE | Tracks running drawdown, recovery patterns, risk of ruin |
| 3 | Portfolio Exposure Agent | RISK | ACTIVE | Per-symbol exposure, correlation groups (Phase 13) |
| 4 | Correlation Agent | RISK | ACTIVE | Pairwise correlation matrix, concentration risk |
| 5 | Volatility Risk Agent | RISK | ACTIVE | Vol regime detection, ATR-based risk, EWMA |
| 6 | Funding Risk Agent | RISK | ACTIVE | Funding APR, basis risk, overnight risk |
| 7 | Liquidation Risk Agent | RISK | PARTIAL | Perpetual futures liquidation proximity; Phase 8 |
| 8 | Risk Validation Agent | RISK | ACTIVE | Validates strategy against risk gates; veto power |
| 9 | Portfolio Optimization Agent | PORTFOLIO | PLANNED | Mean-variance, risk-parity; Phase 10+ |
| 10 | Capital Allocation Agent | PORTFOLIO | PLANNED | Capital distribution across strategies; Phase 10+ |

## Swarm E: Execution Swarm (7 agents)

| # | Agent | Role | Status | Notes |
|---|-------|------|--------|-------|
| 1 | Order Routing Agent | EXECUTION | PAPER_ONLY | Paper order state machine with idempotent IDs. Live execution locked (Phase 19 gate). |
| 2 | Execution Quality Agent | EXECUTION | ACTIVE | Slippage estimation, fill quality, compare expected vs actual |
| 3 | Slippage Estimation Agent | EXECUTION | ACTIVE | Market-impact model, realized slippage, transaction cost analysis |
| 4 | Fill Reconciliation Agent | EXECUTION | NOT_APPLICABLE_PAPER | No exchange orders exist in paper mode |
| 5 | Order State Agent | EXECUTION | ACTIVE | Order lifecycle: submitted → filled → cancelled → expired |
| 6 | Exchange Connectivity Agent | EXECUTION | CONTRACT_ONLY | Reports exchange connection status; no live connectivity |
| 7 | Execution Monitoring Agent | EXECUTION | ACTIVE | Real-time monitoring, latency tracking, error rates |

**Key**: Execution agents remain paper-only or simulation-only in this phase.

## Swarm F: Development and Coding Swarm (8 agents)

| # | Agent | Role | Status | Isolation |
|---|-------|------|--------|-----------|
| 1 | Coding Supervisor Agent | CODING | ACTIVE | Oversees code proposals; approves/rejects |
| 2 | Repository Analysis Agent | CODING | ACTIVE | Repository health, dependencies, risk assessment |
| 3 | Code Generation Agent | CODING | ACTIVE | Generates code from specs; subject to human approval |
| 4 | Debugging Agent | CODING | ACTIVE | Log analysis, error investigation, fix suggestions |
| 5 | Testing Agent | CODING | ACTIVE | Pytest integration, test generation, coverage analysis |
| 6 | Code Review Agent | CODING | ACTIVE | Code quality review, style checks, security scan |
| 7 | Documentation Agent | CODING | ACTIVE | Auto-generated docs, API docs, reports |
| 8 | Security Review Agent | CODING | ACTIVE | Vulnerability scan, secret detection, compliance check |

**Key**: The coding subsystem must be isolated from the trading runtime. Code changes require
user approval before execution or integration. Never allow a trading agent to modify
source code or security controls.

## Swarm Coordination

### SupervisorAgent Responsibilities

1. **Observe all agents**: Health status, resource usage, task execution, error counts
2. **Assign tasks**: Based on permissions, resource budgets, scheduling policy
3. **Track dependencies**: Task dependency graph; prevent circular task creation
4. **Detect inactive or failed agents**: HealthMonitor; trigger recovery
5. **Coordinate recovery**: RecoveryManager; restart failed agents; reassign tasks
6. **Resolve task priorities**: TaskScheduler; PRIORITY/FIFO/ROUND_ROBIN/WEIGHTED
7. **Monitor system health**: get_system_state(); resource budget enforcement
8. **Prevent duplicate jobs**: Dependency graph + BoundedTaskQueue duplicate check
9. **Enforce resource budgets**: Global CPU/memory/token limits
10. **Escalate critical errors**: >20 failed agents → escalation; audit log

### Communication Channels (AgentBus message types)

| Channel | Direction | Message Type | Purpose |
|---------|-----------|--------------|---------|
| market_data → strategies | ← | TASK_ASSIGN | Assign strategy evaluation for symbol |
| strategies → supervisor | → | STATUS_UPDATE | Report PnL, signals, errors |
| supervisor → all | ←/→ | HEALTH_UPDATE | Heartbeat/status for all agents |
| supervisor → risk | → | RISK_VETO | Veto trading signal if risk gates not met |
| research ↔ supervisor | ←/→ | RESEARCH_RESULT | Share experiment results, checksums |
| coding ↔ supervisor | ←/→ | CODE_PROPOSE | Propose code changes; human approval required |
| execution → supervisor | → | STATUS_UPDATE | Order state, fill quality, slippage |
| all → supervisor | ← | ERROR_NOTIFICATION | Any agent error escalation |

### Anti-Patterns Prevented

1. **Circular agent calls**: Dependency graph checked before task assignment; task_id
   cannot depend on itself (directly or indirectly).

2. **Uncontrolled task spawning**: BoundedTaskQueue capacity (1000); put() returns False
   when full; backpressure applied.

3. **Agent claiming active status when only registered**: AgentStateMachine enforces
   valid transitions; only RUNNING agents are considered active for system stats.

4. **Unbounded message queues**: All queues have fixed capacity; seen message set bounded
   at 10000 entries.

5. **Trading agent modifying risk controls**: SupervisorAgent.enforce_constraint("RISK_LIMITS", ...)
   returns False; audit logged.

6. **Coding agent modifying security controls**: SupervisorAgent.enforce_constraint("CODE_MODIFICATION", ...)
   returns False; audit logged.

7. **Live order placement without authorization**: SUPERVISOR only; LIVE_AUTHORIZED
   unreachable; PAPER_ONLY mode enforced.

8. **LLM agents on every market tick**: LLM agents run on EVENT_DRIVEN or ON_DEMAND
   only; not in tick-to-order path.

## Agent Count Summary

| Swarm | Count | Roles |
|-------|-------|-------|
| Market Data | 10 | D (data analysis) |
| Quant Research | 14 | S/R (statistical/ML) |
| Trading Strategy | 12 | D/S (deterministic/stochastic) |
| Risk and Portfolio | 10 | R/P (risk/portfolio) |
| Execution | 7 | D (paper-only) |
| Development and Coding | 8 | C (coding) |
| **Total** | **61** | **All defined roles** |

**Note**: 35 unique agent *roles* across 61 *agent instances* (some roles have multiple instances).

## Status Classification

| Status | When It Applies | Visible In |
|--------|-----------------|------------|
| REGISTERED | Agent defined in registry, not yet initialized | Registry list |
| INITIALIZING | Agent loading dependencies, starting up | Transition state |
| READY | Agent initialized, waiting for tasks | System stats |
| RUNNING | Agent actively processing tasks | System stats, task queue |
| IDLE | Agent running but no current task | System stats |
| DEGRADED | Agent heartbeat stale or resources high | HealthMonitor |
| FAILED | Agent encountered unrecoverable error | HealthMonitor, audit |
| RECOVERING | Agent attempting recovery from FAILED | Transition state |
| STOPPED | Agent manually stopped or shutdown | Registry list |

Only RUNNING and IDLE are considered "active" for system health purposes. FAILED and
DEGRADED trigger supervisor intervention.

## Swarm Instantiation

Agents are dynamically instantiated from the registry at runtime. The framework provides:

```python
# Register a new agent
runtime = get_global_runtime()
agent = BaseAgent(
    name="custom_agent",
    role=AgentRole.STRATEGY,
    description="Custom strategy evaluation",
)
runtime.register_agent(agent)

# Start the agent
runtime.start_agent(agent.agent_id_str)

# Check status
status = runtime.get_agent_status(agent.agent_id_str)
print(status)  # AgentStatus.RUNNING
```

## Verification

All 35 role types are registered in the framework. Functional verification:

```bash
# Check all agent roles are available
PYTHONPATH=python .venv/Scripts/python.exe -c "
from yq.agents import get_global_runtime, AgentRole
rt = get_global_runtime()
for role in AgentRole:
    agents = rt.get_agents_by_role(role)
    print(f'{role.value}: {len(agents)} agents')
"
```