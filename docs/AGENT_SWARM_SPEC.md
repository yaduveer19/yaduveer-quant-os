# AGENT SWARM SPEC

Status: Phase 0 specification. Implementation is Phase 11-12.
Core rule: **most agents are deterministic code modules, not LLM calls.** No LLM sits
in the tick-to-order path. Any agent output is evidence, never an order. The
deterministic Risk Engine has the final veto.

## 1. Agent contract (all agents)

Every agent, deterministic or not, implements this contract:

| Field | Requirement |
|---|---|
| `agent` | stable name, e.g. `order_flow_agent` |
| `agent_version` | semver, bumped on logic change |
| `symbol`, `venue`, `market_type`, `instrument_id` | target identity |
| `as_of_ts_ms` | decision time; only inputs with `receive_ts_ms <= as_of_ts_ms` allowed |
| `inputs` | references + hashes of the feature snapshot / event window used |
| `features` | typed numeric outputs |
| `data_quality` | status + flags inherited from inputs; `confidence` in [0,1] |
| `signal` | enum: `BUY`, `SELL`, `ABSTAIN`, `NO_TRADE` (or agent-specific enum) |
| `confidence` | calibrated confidence if the agent votes; raw score otherwise |
| `rationale_codes` | machine-readable reason codes (no free text needed for live path) |
| `latency_ms` | measured runtime |
| `error` | null or structured error; never exceptions across the boundary |

Rules:
- Deterministic: same inputs + same config => same output (no wall-clock randomness; seeded RNG only).
- Timeout per agent; on timeout -> `ABSTAIN` with `error=TIMEOUT` and quality `DEGRADED`.
- Resource limit per agent (max window, max symbols, max CPU per cycle).
- Missing/stale inputs -> `ABSTAIN` (never invent a value).
- Backpressure: if the snapshot is not ready, skip the cycle; do not use old data silently.
- Observation: every run logs agent name, version, duration, output signal and quality.
- Unit tests: known inputs -> expected signal; stale input -> ABSTAIN; malformed input -> structured error.

### 1.1 Example message (illustrative values only)

```json
{
  "agent": "order_flow_agent",
  "agent_version": "1.0.0",
  "symbol": "ETHUSDT",
  "venue": "BINANCE",
  "market_type": "PERP_USDT",
  "instrument_id": "BINANCE:PERP_USDT:ETHUSDT",
  "as_of_ts_ms": 1797750000000,
  "features": {
    "buy_volume": 125.5,
    "sell_volume": 91.2,
    "delta": 34.3,
    "cvd_change": 82.4,
    "imbalance": 0.158
  },
  "inputs": {
    "feature_set": "orderflow_v1",
    "window_ms": 5000,
    "last_event_receive_ts_ms": 1797749999980,
    "book_status": "OK"
  },
  "data_quality": { "status": "OK", "flags": [], "confidence": 0.99 },
  "signal": "BUY",
  "confidence": 0.76,
  "rationale_codes": ["POSITIVE_DELTA", "BID_DOMINANT_DEPTH"],
  "latency_ms": 1.8,
  "error": null
}
```

## 2. The 35 agents

Ownership classes: **D** = deterministic module (default), **S** = statistical/ML
model producing calibrated probabilities (deterministic inference), **O** = offline
orchestrator/LLM-assisted review (never in the hot path).

### 2.1 Data agents (1-6)

| # | Agent | Class | Responsibility | Key inputs | Outputs |
|---|---|---|---|---|---|
| 1 | Binance Data Agent | D | Connect to Binance Spot / USD-M / COIN-M public feeds, normalize, track sequence, reconnect, resync | WS + REST | Normalized events + feed health |
| 2 | Bybit Data Agent | D | Same for Bybit V5 (spot, linear, inverse, options) | WS + REST | Normalized events + feed health |
| 3 | OKX Data Agent | D | Same for OKX V5 (incl. seqId/prevSeqId continuity, SBE where useful) | WS + REST | Normalized events + feed health |
| 4 | Hyperliquid Data Agent | D | Same for Hyperliquid spot/perps | WS + REST | Normalized events + feed health |
| 5 | Deribit Data Agent | D | Same for Deribit options/futures/perp | WS + REST | Normalized events + feed health |
| 6 | Optional Vendor Data Agent | D | Normalize optional vendor feeds (e.g. CoinGlass) when subscribed; tag source clearly | Vendor API | Normalized events with vendor provenance |

Sub-agents inside data agents: trade stream, order book stream, derivatives stream,
cross-exchange normalization. All follow the same quality rules (MARKET_DATA_SCHEMA.md Q-01..Q-12).

### 2.2 Analysis agents (7-19)

| # | Agent | Class | Responsibility | Key inputs | Outputs (confidence + quality) |
|---|---|---|---|---|---|
| 7 | Order Book Agent | D | BBO/L2 state summary: spread, mid, microprice, imbalance, slope, gaps, walls | L1/L2 | `book_features_v1` |
| 8 | Footprint Agent | D | Bid/ask volume by price bin and candle; imbalances per bin | Trades + classification | `footprint_v1` |
| 9 | CVD and Delta Agent | D | Delta, CVD, CVD slope, delta divergence | Trades | `delta_v1` |
| 10 | Absorption Agent | D | Absorption score (QF-014) per side/window | Trades, BBO, tick size | `absorption_v1` |
| 11 | Liquidity Agent | D | Depth changes, sweeps, replenishment, heatmap features | L2 + trades | `liquidity_v1` |
| 12 | Volume Profile Agent | D | Session/FRVP profile, POC, VAH/VAL, HVN/LVN, VWAP/AVWAP | Trades | `volume_profile_v1` |
| 13 | Derivatives Agent | D | OI, OI change, funding, basis, mark/index, long/short ratios (observed) | Derivatives streams | `derivatives_v1` |
| 14 | Options and GEX Agent | D | Chain summary, IV, skew, term structure, GEX under stated dealer assumption, gamma flip | Options chain + spot | `options_gex_v1` |
| 15 | Volatility Agent | D | RV/Parkinson/GK/YZ/EWMA, volatility regime | Candles/trades | `volatility_v1` |
| 16 | Statistical Quant Agent | S | Rolling stats, z-scores, cointegration/basis stats, probability estimates with calibration | Feature history | `quant_stats_v1` |
| 17 | Cross-Exchange Agent | D | Price/basis differences across venues, latency-aware comparison | Multi-venue books | `cross_exchange_v1` |
| 18 | Market Regime Agent | S | Trend/range/expansion/crisis classification (HMM/vol/trend rules) | Returns, vol, breadth | `regime_v1` |
| 19 | Data Quality Agent | D | Aggregates feed health, book validity, staleness, gaps, clock drift; can raise global veto | Quality events | `dq_v1` (pass/block per symbol) |

### 2.3 Strategy agents (20-26)

Each strategy proposes trades with entry/exit conditions, expected RR, confidence and
the features it used. They never size positions or send orders.

| # | Agent | Class | Strategy family | Typical features |
|---|---|---|---|---|
| 20 | Order-Flow Strategy Agent | D/S | Imbalance/delta/absorption-based continuation or fade | order flow, book |
| 21 | Liquidity Strategy Agent | D | Sweep and reclaim, liquidity wall rejection | liquidity, book, footprint |
| 22 | Momentum Strategy Agent | D | Trade velocity and price expansion | delta, intensity, structure |
| 23 | Mean-Reversion Strategy Agent | D/S | Statistical deviation from VWAP/AVWAP/fair value | VWAP bands, z-score, regime |
| 24 | Volatility Breakout Strategy Agent | D | Volatility expansion from compression | vol regime, range edges |
| 25 | Derivatives Strategy Agent | D | Funding/OI/basis/liquidation extremes | derivatives, liquidations |
| 26 | Statistical Strategy Agent | S | Cross-exchange basis and statistical arb (research-first) | cross-exchange, cointegration |

### 2.4 System agents (27-35)

| # | Agent | Class | Responsibility | Outputs |
|---|---|---|---|---|
| 27 | Signal Aggregation Agent (Signal Council) | D | Combine proposals with correlation-aware, regime-aware, calibrated weights; output decision + size hint + confidence | `Decision` struct |
| 28 | Portfolio Agent | D | Exposure, allocation, correlated-exposure checks across symbols/venues | `PortfolioState`, allocation targets |
| 29 | Risk Agent (Risk Engine) | D | Independent limits, sizing, SL/TP validation, liquidation buffer, kill switch; final VETO | `RiskVerdict` (APPROVE / REJECT / REDUCE + reason codes) |
| 30 | Execution Agent | D | Order state machine, idempotency, routing, partial fills, SL/TP placement, reconciliation | `OrderState` events |
| 31 | Reconciliation Agent | D | Compare local order/position state with exchange state; block trading if uncertain | `ReconciliationReport` |
| 32 | Performance Monitoring Agent | D | Tracks PnL, costs, slippage, win rate, expectancy, drawdown, latency; detects degradation | Metrics + alerts |
| 33 | Model Drift Agent | S | Monitors calibration, feature drift, signal decay; flags models for retraining | `DriftReport` |
| 34 | Research Agent | O | Offline: builds features/labels, trains and validates models, writes registry entries; LLM-assisted review | Model artifacts with hashes |
| 35 | Security and Audit Agent | D | Verifies config/permission state, writes/validates audit log, checks secret handling, raises on anomalies | `AuditReport` + audit events |

## 3. Signal Council (agent 27) rules

Inputs per candidate: proposals with confidence + calibration status, market regime,
correlation between contributing strategies (from rolling signal correlation), historical
performance of each strategy in the current regime, data freshness/quality, expected
execution costs (spread + fees + slippage estimate), expected net value, conflicting evidence.

Rules:
1. **No naive majority voting.** Weights are a function of calibrated reliability,
   correlation-adjusted independence (correlated strategies are grouped and contribute
   as one factor), regime fit and data quality.
2. Uncalibrated confidence is not used as probability. Calibration is checked with
   reliability curves and Brier score from out-of-sample history.
3. Abstain when: data quality below threshold, conflicting top factors, expected net
   value after costs <= 0, or regime out of the strategy's validated set.
4. Output one of: `LONG`, `SHORT`, `FLAT`, `NO_TRADE`, with a size hint (fraction of
   risk budget) and explanation codes.
5. The council cannot override the Risk Engine. The Risk Engine can only approve,
   reduce or reject.

Decision flow (deterministic, event-driven):

```
features (validated) -> strategy proposals -> council decision
      -> portfolio check -> risk engine verdict -> execution agent -> exchange / paper
      -> reconciliation -> performance + audit logs
```

## 4. Orchestration model

- **Live path:** deterministic event-driven pipeline. No supervisor LLM, no dynamic
  agent spawning, no network calls to LLMs.
- **Research path:** supervisor/handoff workflows where an orchestrator (human or LLM)
  coordinates research agents to build a hypothesis, run reproducible experiments and
  register models.
- Parallelism only where tasks are independent (per-symbol features, per-venue adapters).
  The shared risk state and portfolio state are single-writer.
- Budget per decision cycle: bounded agents, fixed order, measured total time; record
  per-agent latency.

## 5. Failure and safety behavior

| Situation | Behavior |
|---|---|
| Agent timeout | Abstain; mark decision degraded; log |
| Agent error | Abstain; count toward error budget; alert after threshold |
| Stale features | Abstain; quality 0 for affected inputs |
| Book invalid | All book/flow-dependent agents abstain; risk engine blocks symbol |
| Conflicting signals with no dominant factor | `NO_TRADE` |
| Risk engine rejects | No order; reason code logged; no retry loop with altered size |
| Exchange state uncertain | Reconciliation blocks new orders until resolved |
| Kill switch active | All agents pause; execution cancels working orders (if live approved); flat/no new risk |

## 6. Observability

Per agent: runs, latency p50/p99, abstain rate, error count, last output, confidence
history. Per decision: full trail (feature snapshot hash, proposals, council weights,
risk verdict, order IDs, fills, fees, PnL). UI: Agent Swarm Monitor and Strategy Monitor
show live status without blocking the core.

## Phase 4 research Strategy Council upgrade
See `python/yq/research/council.py` and `docs/STRATEGY_COUNCIL_SPEC.md`. Replaces fixed-weight
voting in research evaluation with evidence quality, regime suitability, OOS performance,
Brier calibration, pairwise correlation/redundancy penalties, expected net return vs MAE,
MTF disagreement penalties, and explicit `LONG_CANDIDATE` / `SHORT_CANDIDATE` / `NO_TRADE` /
`INSUFFICIENT_DATA` verdicts. Existing `yq.agents.council_decision` remains compatible.
