# Quant Event Pipeline Specification

## Version
- **Spec Version**: 0.7.0-phase7
- **Pipeline Version**: quant_event_pipeline_v1

## Overview
The Quant Event Pipeline processes market data from exchange WebSocket through to
paper execution, with explicit separation between deterministic quant processing and
slow AI orchestration. Market-data processing remains deterministic and separate
from agent orchestration.

## Pipeline Architecture

```
Exchange WebSocket
  ↓
[1] Raw Event Capture
  ↓
[2] Normalization (canonical schema v0.2.0)
  ↓
[3] Sequence Validation (gap detection, duplicate removal)
  ↓
[4] Order Book Reconstruction (REST snapshot + diff-depth sync)
  ↓
[5] Data Quality Gate (BBO/trade separation, timestamp integrity)
  ↓
[6] Feature Computation (candles, technical indicators, derivatives)
  ↓
[7] Strategy Evaluation (all 10+ strategy agents)
  ↓
[8] Strategy Council (weighted aggregation, regime-aware)
  ↓
[9] Deterministic Risk Gate (sizing, caps, veto, kill switch)
  ↓
[10] Paper Execution (idempotent order IDs, paper-only)
  ↓
[11] Fill Reconciliation (audit trail, PnL calculation)
  ↓
[12] Audit and Telemetry (persistent records)
```

## Component Details

### [1] Raw Event Capture

**Source**: Binance public WebSocket streams
- `btcusdt@depth@100ms` — order book updates (100ms)
- `btcusdt@aggTrade` — aggregated trades
- `btcusdt@markPrice@1s` — mark price + funding (1s)
- `btcusdt@bookTicker` — best bid/offer (100ms)

**Capture includes**:
- `receive_ts_ms` — local receive timestamp (before parsing)
- `ingest_seq` — monotonic ingest sequence number
- `raw_json` — raw exchange payload
- `parsed` — whether the event was successfully parsed
- `error` — parse error if any

**Storage**: `data/market/raw/venue=BINANCE/date=YYYY-MM-DD/`

### [2] Normalization

**Canonical schema**: v0.2.0 (from MARKET_DATA_SCHEMA.md)

```python
{
    "schema_version": "0.2.0",
    "event_id": "unique 26-char hex",
    "venue": "BINANCE",
    "market_type": "PERP_USDT",
    "instrument_id": "BINANCE:PERP_USDT:BTCUSDT",
    "symbol": "BTCUSDT",
    "event_type": "BBO|TRADE|BOOK_SNAPSHOT|BOOK_DELTA|MARK_PRICE",
    "exchange_ts_ms": 1797883579186,
    "receive_ts_ms": 1797883579564,
    "ingest_ts_ms": 1797883579564,
    "sequence_id": 12509997157179,
    "prev_sequence_id": None,
    "stream": "btcusdt@bookTicker",
    "source": "ws_native",
    "data_quality": {
        "status": "OK",
        "flags": [],
        "confidence": 1.0,
        "latency_ms": 378
    },
    "payload": {
        "bid_px": 44763.1,
        "bid_qty": 2.578,
        "ask_px": 44763.2,
        "ask_qty": 18.09
    }
}
```

### [3] Sequence Validation

**Checks performed**:
1. **Gap detection**: `sequence_id - prev_sequence_id > 1` → sequence gap
2. **Duplicate detection**: same `sequence_id` → duplicate event
3. **Ordering**: `exchange_ts_ms` must be non-decreasing
4. **Completeness**: No missing events within valid sequence range

**On gap detected**:
- Mark feed as DEGRADED
- Log gap in audit trail
- Optionally trigger REST snapshot resync (if gap > threshold)

**On duplicate detected**:
- Drop duplicate event
- Log in audit trail
- Increment duplicate counter

**On out-of-order detected**:
- Drop out-of-order event
- Log in audit trail
- Increment out-of-order counter
- Mark feed as DEGRADED if frequent

### [4] Order Book Reconstruction

**Algorithm**:
1. **REST snapshot**: Fetch initial depth (1000 levels) via REST API
2. **WebSocket diff stream**: Subscribe to depth@100ms updates
3. **Sync algorithm (U/u/pu rules)**:
   - `U` (update id) > `u` (last processed) → apply update
   - `u` == `pu` (previous update id) → apply update
   - `U` < `u` → drop update (stale)
   - `U` > `u+1` → gap detected; trigger REST resync
4. **Gap invalidation**: If gap detected, invalidate book; fetch new REST snapshot
5. **Resync**: Apply REST snapshot + buffered diffs

**Output**: Validated order book with:
- `bids`: [(price, qty), ...] sorted descending
- `asks`: [(price, qty), ...] sorted ascending
- `mid`: (best_bid + best_ask) / 2
- `spread_bps`: (ask - bid) / mid * 10000
- `microprice`: weighted mid price
- `obi5`: order book imbalance (top 5 levels)
- `obi20`: order book imbalance (top 20 levels)
- `valid`: boolean (book passed validation)
- `last_update_id`: exchange sequence ID

### [5] Data Quality Gate

**Separation of concerns**:

| Data Source | Used For | NOT Used For |
|-------------|----------|--------------|
| **BBO (Best Bid/Offer)** | Spread, OBI, microprice, quote-derived midpoint | Trade prices, volume, OHLCV |
| **TRADE (Aggregated)** | Trade-derived OHLCV, volume, CVD, delta, taker buy ratio | Quote-derived features |
| **MARK_PRICE** | Funding rate, mark price, index price, basis | Trade prices |
| **BOOK_SNAPSHOT** | Order book depth, wall detection, liquidity gaps | Real-time features (REST only) |
| **BOOK_DELTA** | Incremental book updates, OFI, depth changes | Historical analysis |

**Quality checks**:
- **BBO vs TRADE separation**: BBO events must NOT be used to derive trade OHLCV
- **Timestamp integrity**: exchange_ts_ms must be non-null and non-decreasing
- **Duplicate detection**: same exchange_ts_ms counted as duplicate
- **Out-of-order detection**: exchange_ts_ms goes backward → out-of-order
- **Coverage check**: events span must be documented (13s = insufficient for strategy validation)

**Quality gate decision**:
- `OK`: All checks pass; data trusted for feature computation
- `DEGRADED`: Minor issues (stale feed, sequence gaps); features computed with reduced confidence
- `INVALID`: Critical issues (crossed book, missing data, replay mode detected); features blocked

### [6] Feature Computation

**Feature categories** (all carry provenance):

1. **Candle features** (from TRADE data only):
   - OHLCV (open, high, low, close, volume) from trade events
   - EMA(9, 21, 50), RSI(14), ATR(14), z-score(20), ROC(10)
   - Trend classification (UP/DOWN/MIXED), trend strength
   - Realized volatility (short/long), EWMA, Parkinson, Garman-Klass
   - VWAP deviation, Donchian channels

2. **Order book features** (from BBO data):
   - Spread (bps), microprice, micro-deviation
   - OBI(5, 20), weighted imbalance
   - Bid/ask depth, wall ratios
   - OFI (order flow imbalance), depth changes

3. **Trade flow features** (from TRADE data):
   - Delta(12 bars), CVD slope, taker buy ratio
   - Volume z-score, absorption detection
   - Trade intensity, buy/sell ratio

4. **Derivatives features** (from MARK_PRICE data):
   - Funding rate, funding APR
   - Mark/index basis
   - Open interest change
   - Long/short account ratio
   - Taker buy/sell ratio

5. **Cross-exchange features** (from multiple venues):
   - Bybit diff bps
   - Binance spot-perp basis
   - Deribit index diff

**Provenance attached to every feature**:
```python
{
    "source": "ws_native" | "rest_snapshot" | "replay",
    "venue": "BINANCE",
    "symbol": "BTCUSDT",
    "event_ts_ms": 1797883579186,
    "receive_ts_ms": 1797883579564,
    "data_quality": "OK",
    "stream_status": "HEALTHY",
    "feature_ts_ms": 1797883579564,
    "calc_version": "agents_v1.1+microstructure_v1"
}
```

### [7] Strategy Evaluation

**Deterministic strategy agents** (10+):
1. Momentum Strategy Agent
2. Mean Reversion Strategy Agent
3. Breakout Strategy Agent
4. VWAP Strategy Agent
5. Volume Profile Strategy Agent
6. Order Flow Strategy Agent
7. Liquidity Strategy Agent
8. Funding Strategy Agent
9. Open Interest Strategy Agent
10. Regime-Conditional Strategy Agent

**Each strategy outputs**:
```python
{
    "agent": "momentum_strategy_agent",
    "number": 22,
    "agent_version": "1.1.0",
    "signal": "BUY" | "SELL" | "ABSTAIN",
    "score": 0.72,  # [-1.0, 1.0]
    "confidence": 0.85,  # [0.0, 1.0]
    "rationale_codes": ["EMA_ALIGNED_UP", "POSITIVE_ROC"],
    "provenance": {...},
    "latency_ms": 0.34
}
```

**Execution**: Each strategy runs independently; exceptions caught and logged; never cross boundary.

### [8] Strategy Council (Agent 27)

**Aggregation method**: Regime-aware weighted aggregation (not majority voting)

**Weights by regime**:
```python
REGIME_WEIGHTS = {
    "TREND": {
        "momentum_strategy_agent": 0.30,
        "breakout_strategy_agent": 0.25,
        "order_flow_strategy_agent": 0.15,
        "liquidity_strategy_agent": 0.15,
        "derivatives_strategy_agent": 0.05,
        "mean_reversion_strategy_agent": 0.10,
    },
    "RANGE": {...},
    "HIGH_VOL": {...},
}
```

**Decision rules**:
- Net score = weighted sum of strategy scores
- Direction = sign(net score)
- Confidence = |net| * 2.4 * (0.65 + 0.12 * min(3, supporters)) * dq_confidence
- Supporters: strategies with direction-aligned score ≥ 0.20
- Opponents: strategies with direction-opposing score ≤ -0.20
- **Conflict**: If supporters ≥ 3 and opponents ≥ 2 → signal degraded
- **Abstain**: If max supporter score < 0.25 → no trade
- **Data quality gate**: If DQ status != OK or no book → block all signals

**Output**:
```python
{
    "side": "BUY" | "SELL" | "NO_TRADE",
    "action": "OPEN" | "CLOSE" | "FLAT",
    "confidence": 0.72,
    "score": 0.34,
    "regime": "TREND_UP",
    "entry": 44763.1,
    "stop": 44757.3,   # entry - 1.2 * ATR
    "target": 44775.6, # entry + 1.8 * ATR
    "stop_distance": 5.8,
    "target_distance": 12.5,
    "rr_gross": 2.16,
    "rationale_codes": ["EMA_ALIGNED_UP", "POSITIVE_ROC", "DATA_QUALITY_OK"],
    "votes": [list of all strategy proposals],
    "weights": {agent: weight},
    "supporters": 3,
    "opponents": 1,
    "notes": [],
    "latency_ms": 1.2,
    "provenance": {...}
}
```

### [9] Deterministic Risk Gate

**Risk engine (Agent 29) veto power**:
- Position sizing: ATR-based, configurable multiplier
- Caps: max position size, max total exposure, max per-symbol
- Veto rules: drawdown threshold, correlation limit, volatility regime
- Kill switch: manual; blocks all new orders when active
- **No strategy agent can increase risk after losses**
- **No martingale recovery**
- **No automatic leverage escalation**

**Risk decision**:
```python
{
    "allowed": True | False,
    "reason": "OK" | "POSITION_SIZE_EXCEEDED" | "MAX_EXPOSURE" | "DRAWDOWN_LIMIT" | "KILL_SWITCH_ACTIVE",
    "max_position_size": 0.1,  # % of equity
    "recommended_size": 0.05,
    "stop_loss": 44757.3,
    "risk_amount": 50.0,  # $ risk per trade
}
```

### [10] Paper Execution

**Paper-only execution**:
- Idempotent order IDs (no duplicate orders)
- Order state machine: submitted → filled → cancelled → expired
- Fill reconciliation: auto-reconciled in paper mode
- **No live orders**: PAPER_ONLY; LIVE_AUTHORIZED unreachable
- Audit trail: every order logged with timestamp, price, quantity, fees

**Order schema**:
```python
{
    "order_id": "PAPER-ABC123",
    "symbol": "BTCUSDT",
    "side": "BUY" | "SELL",
    "qty": 0.002,
    "price": 44763.1,
    "order_type": "MARKET" | "LIMIT",
    "status": "SUBMITTED" | "FILLED" | "CANCELLED" | "EXPIRED",
    "filled_qty": 0.002,
    "filled_price": 44763.1,
    "fees": 0.0895,  # taker fee
    "slippage": 0.0,  # paper: no slippage
    "timestamp_ms": 1797883579186,
}
```

### [11] Fill Reconciliation

**Paper mode**: Auto-reconciled (no exchange orders to reconcile)
- Trade recorded in SQLite audit log
- PnL computed: (exit - entry) * qty - fees - slippage
- Equity updated: equity_after = equity_before + pnl
- Position closed; trade added to performance stats

**Live mode**: Not available (LIVE_AUTHORIZED unreachable)

### [12] Audit and Telemetry

**Every trading decision records**:
- `source_data`: exchange_ts_ms, receive_ts_ms, venue, symbol
- `feature_version`: calc_version (e.g., "agents_v1.1+microstructure_v1")
- `strategy_version`: AGENT_VERSION (e.g., "1.1.0")
- `timestamp`: decision timestamp (ms)
- `risk_decision`: allowed/rejected, reason, sizing
- `execution_result`: order_id, fill price, fees, slippage, PnL

**Storage**: SQLite audit log + JSON trade journal
**Immutability**: Audit entries cannot be modified after writing
**Retention**: Configurable; default 30 days

## Backpressure and Queue Management

### BoundedTaskQueue
- **Capacity**: 1000 tasks (configurable)
- **Behavior when full**: Drop oldest task (FIFO); log QUEUE_FULL event
- **Backpressure signal**: `put()` returns False; supervisor notified
- **Prevention**: Task submission rejected if would exceed capacity

### Queue Priority
- Tasks have priority 1-10 (1=highest)
- TaskScheduler uses priority-based ordering
- High-priority tasks (risk, execution) preempt low-priority (research, documentation)

### Queue Isolation
- Each agent has its own task queue (via BoundedTaskQueue)
- Global task queue for unassigned tasks
- Supervisor manages task distribution across agents

## Latency Separation

The pipeline explicitly separates latency components:

| Component | Measurement | Typical Value |
|-----------|-------------|---------------|
| Exchange/network latency | receive_ts_ms - exchange_ts_ms | 100-500ms |
| Local queue latency | task enqueue → dequeue | < 1ms |
| Feature calculation latency | feature computation time | < 5ms |
| Strategy decision latency | strategy evaluation → council decision | < 2ms |
| Order routing latency | risk gate → paper execution | < 1ms |
| Exchange acknowledgement latency | N/A (paper mode) | N/A |

**Total pipeline latency**: ~100-500ms (dominated by exchange/network; local processing < 10ms)

## Determinism Guarantees

1. **Same input = same output**: Given identical market data and seeds, the pipeline produces
   identical strategy signals, council decisions, and (in paper mode) identical orders.

2. **No hidden state**: All state is explicit (current_task, last_execution_ts_ms, etc.).

3. **No race conditions**: Event-driven processing with deterministic ordering; no concurrent
   mutation of shared state without locks.

4. **Replay determinism**: HISTORICAL mode replays from parquet with same sequence; results
   identical across runs.

## Event Sourcing

Every event in the pipeline is recorded with:
- event_id (unique)
- venue, market_type, symbol
- exchange_ts_ms, receive_ts_ms, ingest_ts_ms
- sequence_id, prev_sequence_id
- source, data_quality status
- payload (event-specific data)
- provenance (source, venue, symbol, timestamps, quality, calc version)

**Replay**: Given the same event sequence, the pipeline produces identical feature vectors,
strategy signals, and council decisions.

## High-Throughput Architecture

### Optimization Strategies
1. **Minimal memory allocation**: Reuse objects where possible; avoid per-event allocations
2. **Efficient data structures**: Deques for queues; sets for duplicate detection
3. **Efficient serialization**: JSON with sort_keys for deterministic checksums
4. **Bounded concurrency**: Max concurrent tasks per agent; global resource budgets
5. **Low unnecessary context switching**: Event-driven (not polling) for market data

### Performance Characteristics
- **Event throughput**: ~100-1000 events/sec (Python, single-threaded)
- **Feature computation**: < 5ms per snapshot
- **Strategy evaluation**: < 2ms per agent
- **Council decision**: < 1ms
- **Total local processing**: < 10ms (excluding exchange/network latency)

### Honest Limitations
- **Python GIL**: Limits true parallelism; single-threaded processing
- **No microsecond HFT claims**: Latency dominated by exchange/network (100-500ms)
- **No colocation**: Development hardware; no dedicated infrastructure
- **No Kafka/Kubernetes/Redis**: Unnecessary complexity for current scale

## Testing

### Pipeline Tests
- Raw event capture: events stored in parquet with correct schema
- Normalization: canonical schema applied correctly
- Sequence validation: gaps/duplicates detected and logged
- Order book reconstruction: U/u/pu sync algorithm works
- Data quality gate: BBO/trade separation enforced
- Feature computation: all features computed with provenance
- Strategy evaluation: all 10+ strategies produce valid proposals
- Council decision: weighted aggregation, conflict/abstain rules
- Risk gate: veto power, sizing, kill switch
- Paper execution: idempotent orders, fill reconciliation
- Audit trail: every decision recorded with full provenance

### Safety Tests
- Test that BBO events are NOT used to derive trade OHLCV
- Test that trade events ARE used for trade-derived candles
- Test that no agent can bypass the risk gate
- Test that LLM failures don't halt market-data processing
- Test that LIVE_AUTHORIZED remains unreachable
- Test that paper execution is idempotent (no duplicate orders)

## Revision History

| Date | Version | Changes |
|------|---------|---------|
| 2026-12-22 | 0.7.0-phase7 | Initial event pipeline spec |