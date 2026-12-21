# SYSTEM REQUIREMENTS

Checked: 2026-12-21. Status: Phase 0 baseline.

## 1. Target and actual hardware baseline

| Item | Target baseline | This machine (audited 2026-12-21) | Result |
|---|---|---|---|
| OS | Windows 11 | Windows 11 Pro, 10.0.26300, 64-bit | Meets |
| CPU | AMD Ryzen 3 class | AMD Ryzen 3 7320U, 4 cores / 8 logical processors | Meets |
| RAM | 8 GB | 5.83 GB usable reported by Windows | **Below nominal 8 GB** |
| Disk | 512 GB SSD | C: 318.1 GB free of 475.8 GB total | Meets |
| Display | Desktop | Windows desktop session | Meets |

Consequence of 5.83 GB usable RAM: the application must stay lean. Budget below.

## 2. Software stack (chosen) and current status

| Layer | Choice | Status on this machine |
|---|---|---|
| Desktop shell | Tauri (Rust) + React + TypeScript | Not installed (Rust missing) |
| Charting | TradingView Lightweight Charts (license review in Phase 1) | Not installed |
| Core data plane | Rust + Tokio, WebSocket clients, order book engine, risk gate | Rust not installed |
| Research | Python 3.13/3.14 + NumPy, Pandas, SciPy, scikit-learn, statsmodels, Polars | Python + most libs installed; Polars, statsmodels missing |
| Storage | Parquet + DuckDB + SQLite | DuckDB 1.5.4, PyArrow 24.0.0 installed |
| Exchange abstraction | Native adapters first; CCXT where it fits | CCXT 4.5.65 installed |
| Backtest / replay | HftBacktest and NautilusTrader as candidates after review | Not installed |
| LLM/research layer | Harness + MCP tools on demand | DeepSeek Harness 0.3.0-rc.4 installed; no plugins yet |

## 3. Functional requirements

### 3.1 Market data
- FR-MD-01: Connect to Binance, Bybit, OKX, Hyperliquid and Deribit public feeds for
  supported instruments. Use REST for metadata and snapshots, WebSocket for real-time.
- FR-MD-02: Normalize every venue message into the common event envelope
  (`docs/MARKET_DATA_SCHEMA.md`).
- FR-MD-03: Support L0 (metadata), L1 (BBO), L2 (aggregated depth). L3 only where the
  venue officially provides individual orders; never relabel L2 as L3.
- FR-MD-04: Reject or invalidate a local book when a sequence gap, duplicate or stale
  update is detected; resync from snapshot.
- FR-MD-05: Record exchange timestamp, receive timestamp, sequence ID, source and schema version.
- FR-MD-06: Multiplex symbols per connection where the venue supports it.
- FR-MD-07: Store raw events and normalized events to Parquet for replay.

### 3.2 Analytics
- FR-AN-01: Order book features: spread, mid, microprice, depth imbalance, book slope,
  cumulative depth, liquidity gaps, depth changes.
- FR-AN-02: Trade features: aggressor classification, trade intensity, large trades,
  footprint clusters, bid/ask volume candles, delta, CVD, divergence.
- FR-AN-03: Liquidity features: walls, sweeps, replenishment rate, probabilistic
  iceberg/replenishment estimate, absorption.
- FR-AN-04: Volume features: session and fixed-range volume profile, POC, VAH, VAL,
  HVN/LVN, VWAP, anchored VWAP.
- FR-AN-05: Derivatives: open interest, OI change, funding, mark/index, perp and
  futures basis, long/short ratios where disclosed, liquidation events.
- FR-AN-06: Options: chain, IV, IV rank/percentile, Greeks, skew, term structure,
  put/call OI, GEX and gamma flip as modeled estimates with explicit assumptions.
- FR-AN-07: Every metric exposes formula version, units, inputs, confidence and stale flag.

### 3.3 Agents and signals
- FR-AG-01: 35 specialist agents (`docs/AGENT_SWARM_SPEC.md`), deterministic modules
  as the default; typed input/output; declared data provenance and confidence.
- FR-AG-02: Signal council uses calibrated confidence, regime, correlation, costs and
  historical performance; never naive majority voting; supports ABSTAIN / NO_TRADE.
- FR-AG-03: Every agent has a timeout, failure mode, resource limit and unit test.
- FR-AG-04: LLMs are not in the tick-to-order path.

### 3.4 Risk and execution
- FR-RK-01: Deterministic risk engine with final veto (`docs/RISK_ENGINE_SPEC.md`).
- FR-RK-02: Veto on stale data, invalid book sequence, missing risk data, inadequate
  liquidation buffer, unverifiable SL/TP, uncertain exchange state, limit breach, or
  negative net expected value after costs.
- FR-RK-03: No martingale, no automatic leverage increase after losses.
- FR-RK-04: Order state machine, idempotency keys, duplicate-order protection,
  exchange reconciliation.
- FR-RK-05: Emergency stop and kill switch; live mode locked behind explicit approval.

### 3.5 Research and validation
- FR-RS-01: Reproducible pipeline: raw -> validate -> clean -> align -> features ->
  labels -> split -> train -> walk-forward -> calibrate -> registry -> shadow -> monitor.
- FR-RS-02: Models record dataset version, feature version, periods, hyperparameters,
  metrics, calibration, limitations and artifact hash.
- FR-RS-03: No look-ahead, target leakage, survivorship bias, data snooping or repainting.
- FR-RS-04: Backtesting ladder: idealized -> realistic -> event replay -> paper ->
  small live validation (`docs/BACKTESTING_SPEC.md`).

### 3.6 Challenge tracker
- FR-CH-01: 100-trade tracker with equity, realized/unrealized PnL, fees, funding,
  slippage, win rate, average win/loss, actual RR, leverage, margin, liquidation
  distance, drawdown, goal progress.
- FR-CH-02: Clearly separate simulated, paper, exchange and withdrawable equity.
- FR-CH-03: Scenario tables for win rates 65-95% and RR 1:1 to 1:4.

## 4. Non-functional requirements

| ID | Requirement | Target |
|---|---|---|
| NFR-01 | Idle RAM (app shell + data plane, 10 symbols, 1 venue) | <= 600 MB |
| NFR-02 | Working RAM (3 venues, 20 symbols, L2 depth, analytics) | <= 1.5 GB |
| NFR-03 | Hard memory ceiling that triggers backpressure | 2.5 GB |
| NFR-04 | Local event processing latency (parse -> normalized -> book -> features) | p99 <= 5 ms measured |
| NFR-05 | UI refresh latency for hot screens | <= 100 ms |
| NFR-06 | Cold start to usable command center | <= 5 s |
| NFR-07 | Data loss on crash | Zero acknowledged trades/orders; bounded event loss documented |
| NFR-08 | Determinism | Same inputs + same config => same risk decision; tests must show it |
| NFR-09 | Observability | Structured logs, metrics for feed lag, queue depth, gaps, veto counts |
| NFR-10 | Security | No hardcoded secrets; secrets in Windows credential storage; audit log for orders and vetoes |
| NFR-11 | Portability | Windows 11 x64 first; keep core crates OS-neutral |
| NFR-12 | Testability | Unit tests per formula and per risk rule; golden replay tests |

## 5. Desktop screens (Phase 2+, 22 screens)

1. Command Center
2. Market Terminal
3. Multi-Exchange Watchlist
4. Order Book Lab
5. Footprint Lab
6. Delta and CVD Lab
7. Liquidity Lab
8. Volume Profile Lab
9. Derivatives Terminal
10. Options and GEX Terminal
11. Quant Research
12. Machine Learning Lab
13. Agent Swarm Monitor
14. Strategy Monitor
15. Portfolio Manager
16. Risk Control
17. Execution Center
18. Challenge Tracker
19. Backtest Center
20. Data Quality Center
21. Performance and Latency Monitor
22. Security and System Settings

UI shell concept (Command Center header): feed health and latency, AI Brain status,
Strategy Engine status, Execution mode (PAPER / LIVE, permission controlled).
Navigation groups: Trading Terminal, AI Brain, Order Flow Lab, Liquidity Engine,
Quant Research, Strategy Arena, Risk Manager, Autonomous Trading, Data Center,
Performance Analytics.

## 6. Constraints and assumptions

- LLM output is never a market-data source and never triggers an order.
- Exchange features differ. The capability table in `DATA_SOURCE_CATALOG.md` controls
  what the UI may promise per venue.
- Free/public data tiers have limits; any paid vendor (CoinGlass, TapeSurf, etc.) needs
  explicit user purchase before integration.
- Phase gates are mandatory: a later phase starts only after the prior phase exit
  criteria pass and the user approves.
