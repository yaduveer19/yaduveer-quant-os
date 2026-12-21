# ARCHITECTURE MASTER

Status: Phase 0 proposal. Final crate and package names are fixed in Phase 1.

## 1. Architectural style

Start as a **modular monolith**: one Rust core with clear internal module boundaries,
one desktop shell, one offline Python research environment. Extract a separate process
or service only after a benchmark shows a real need. No Kubernetes, no Kafka cluster,
no distributed infrastructure on this laptop.

Reasons:
- 5.83 GB usable RAM and 4 cores / 8 threads on the target machine.
- A single process gets lower latency and simpler consistency for the order book and risk state.
- Modular boundaries still allow later extraction.

## 2. Runtime topology

```
+--------------------------------------------------------------+
|  Tauri desktop shell (React + TypeScript, WebView2)          |
|  Command Center, Market Terminal, Labs, Risk, Arena, ...     |
+--------------------------- IPC ------------------------------+
|  Rust core process (Tokio)                                    |
|                                                              |
|  Exchange adapters (native WS + REST)                        |
|        -> Raw event capture (timestamp, seq, provenance)      |
|        -> Normalization + Data Quality gate                  |
|        -> Bounded event bus (per-symbol queues)               |
|             |-> Order book engine (L1/L2/L3-if-real)         |
|             |-> Trade/Flow engine (footprint, delta, CVD)     |
|             |-> Liquidity engine (depth, absorption, sweeps)  |
|             |-> Derivatives engine (OI, funding, basis, liq.) |
|             |-> Options engine (chain, IV, greeks, GEX model) |
|             |-> Feature store (ring buffers, per timeframe)  |
|                                                              |
|  Agent layer (deterministic modules, typed I/O)               |
|        -> Signal Council (weighted, calibrated, regime-aware) |
|        -> Risk Engine (deterministic veto)                    |
|        -> Execution Engine (paper / shadow / live-gated)      |
|        -> Reconciliation + Audit Log + Metrics                |
|                                                              |
|  Storage writers: Parquet (events), SQLite (state/audit)      |
+--------------------------------------------------------------+
|  Python research (offline / on demand)                        |
|  Raw -> validate -> clean -> align -> features -> labels ->   |
|  split -> train -> walk-forward -> calibrate -> registry      |
|  DuckDB + Parquet reads; writes model artifacts with hashes   |
+--------------------------------------------------------------+
```

The LLM layer (DeepSeek Harness / agent tools) sits **outside** this diagram. It
performs research, coding, documentation and periodic review. It never receives a
tick stream and never sends an order.

## 3. Core modules (proposed Rust workspace layout)

| Crate / module | Responsibility | Key rules |
|---|---|---|
| `yq-core` | Shared types, event envelope, clock, config, error types | No I/O; versioned schema; deterministic |
| `yq-exchange` | Venue traits + native adapters (Binance, Bybit, OKX, Hyperliquid, Deribit) | Capability declarations per venue; REST snapshots + WS deltas |
| `yq-bus` | Bounded queues, fan-out, backpressure, metrics | Never silently drop; overflow increments quality flags |
| `yq-dq` | Data quality: gaps, duplicates, out-of-order, staleness, clock skew | Publishes quality state; can veto trading |
| `yq-book` | L1/L2/L3 book state, sequence checks, resync state machine | Invalid book never feeds signals |
| `yq-flow` | Aggressor classification, footprint, delta, CVD, VPIN | Uses exchange aggressor flag when available |
| `yq-liquidity` | Depth imbalance, slope, walls, absorption, replenishment, sweeps | Iceberg is a probabilistic estimate only |
| `yq-deriv` | OI, funding, mark/index, basis, long/short, liquidations | Distinguish observed vs derived |
| `yq-options` | Chain, BS reference, IV solver, greeks, skew, term structure, GEX | Dealer sign is an explicit assumption |
| `yq-quant` | Rolling stats, volatility estimators, regime, changes, Hurst/Kalman/Hawkes helpers | Formula IDs from the catalog; unit tests per formula |
| `yq-agents` | Specialist deterministic agents with typed I/O | Timeout, quality, confidence, provenance fields |
| `yq-council` | Signal aggregation | Correlation-aware weights, calibration, abstain |
| `yq-risk` | Limits, sizing, liquidation check, SL/TP validation, kill switch | Final veto; independent of all agents |
| `yq-exec` | Order state machine, idempotency, paper/shadow/live router, reconciliation | Duplicate-order guard; live locked by default |
| `yq-store` | Parquet writer, SQLite state, DuckDB query bridge | Partitioned files; checksums; schema version records |
| `yq-replay` | Deterministic event replay (tick/L2/L3) for tests and backtests | Same code path as live where possible |
| `yq-ipc` | Desktop IPC protocol, subscriptions, throttling | UI never blocks the data plane |

## 4. Threading and queue model (hot path)

- One Tokio runtime; I/O tasks per connection (WS read/write split).
- Parsing and normalization happen in the connection task; normalized events are
  pushed to per-symbol bounded queues.
- Book and feature workers are CPU-bound sync tasks (pinned to a worker pool); they
  never await network I/O.
- Consumers with different speeds are decoupled by bounded rings. Slow consumers
  trigger backpressure rules:
  - Order book and trading decisions: mark stale, veto trading if lag exceeds threshold.
  - Storage writer: buffer to disk queue; if full, record loss in the quality log and alert.
- UI updates are coalesced (snapshot + diff at <= 10-20 Hz); raw ticks never cross IPC.

## 5. Event and time model

- Every raw event stores venue timestamp and local receive timestamp; normalized
  events inherit both plus sequence ID, source, schema version, quality flags.
- Clock: monotonic clock for latency measurement; UTC wall clock for storage.
  Track `clock_offset_estimate` per venue (exchange time vs local time on heartbeats).
- Order book updates are applied strictly in sequence per symbol. On a gap:
  book state -> `INVALID`, emit quality event, request REST snapshot, buffer deltas,
  rebuild, then `VALID`. While `INVALID`, dependent signals are suppressed.
- Duplicate events are dropped and counted. Out-of-order deltas during sync are
  buffered, not applied blindly.

## 6. Storage

| Store | Data | Retention / layout |
|---|---|---|
| Parquet | Raw captured events (optional compressed), normalized trades, book deltas, snapshots, derived features, order/fill records | Partition: `venue/market_type/symbol/date/hour` or compacted daily for low-rate data |
| DuckDB | Analytical views over Parquet for research, backtests, reports | Opened read-mostly; memory limit set (e.g. 512 MB) |
| SQLite | Config, instrument catalog cache, model registry index, order state, audit trail, challenge ledger | WAL mode; backed up; schema migrations |
| In-memory rings | Hot feature windows, recent trades, book top-N, candle builders | Fixed capacity; no unbounded growth |

No event broker in v1. Add one only if benchmarks show cross-process fan-out is the bottleneck.

## 7. Deterministic analytics and formula governance

- Every metric carries a formula ID (for example `QF-004`), version, inputs, units,
  sampling frequency and quality flags.
- Formula code lives in `yq-quant`/`yq-*` with unit tests and property tests; the
  catalog in `QUANT_FORMULA_CATALOG.md` is the source of truth.
- The same analytics code runs in live and replay modes. Any difference must be
  explained in the backtest/live discrepancy report.

## 8. Agent layer and signal council

- 35 agent roles are defined in `AGENT_SWARM_SPEC.md`; most are pure functions over
  feature snapshots (Rust) with typed input/output structs.
- Agents run on independent tasks only where inputs are independent and measured CPU
  cost is acceptable. Otherwise they run sequentially in a single decision cycle.
- The Signal Council combines proposals using regime-aware, correlation-adjusted,
  calibrated weights. It does not use simple majority voting.
- The Risk Engine can veto any proposal. The Execution Engine refuses unapproved orders.

## 9. Execution modes

| Mode | What it does | Gate |
|---|---|---|
| Replay | Replays recorded events through the same pipeline | Default test mode |
| Paper | Simulated fills against live or recorded book with cost model | Always available |
| Shadow | Generates orders without sending them; compares with live market | After paper metrics pass |
| Live small-size | Real orders below a cap | Requires all validation gates + explicit human approval + kill switch test |
| Live | Full risk-approved size | Separate approval, not part of Phase 0-18 |

## 10. Resource budget on this machine (5.83 GB usable RAM)

| Process | Idle target | Working target | Hard cap |
|---|---|---|---|
| Rust core (3 venues, 20 symbols, L2) | 250 MB | 700 MB | 1.2 GB |
| Tauri shell + WebView2 | 150 MB | 300 MB | 500 MB |
| Python research (only when running) | 0 | 500 MB | 1.5 GB |
| DuckDB query memory | 0 | 256 MB | 512 MB |
| OS and background | - | ~2 GB | - |
| Total project working set | ~400 MB | ~1.5 GB | 3.7 GB |

Design rules: fixed-size ring buffers, no per-tick heap churn in hot loops, `serde`
with zero-copy where measured, compact numeric types, bounded channels, no storing
all L2 history in RAM, lazy-load heavy UI screens.

## 11. Latency model (to be measured, not assumed)

Pipeline stages and the metrics recorded per stage:
`exchange_ts -> receive_ts` (feed latency), `receive_ts -> parsed`, `parsed -> book applied`,
`book applied -> feature ready`, `signal ready -> risk verdict`, `verdict -> order sent`,
`order sent -> ack`, `ack -> fill`.

Acceptance for Phase 4-6 on this machine: p50/p99 for each stage stored in the
Performance Monitor and in latency reports. Targets in `SYSTEM_REQUIREMENTS.md`.

## 12. Failure handling

| Failure | Detection | Behavior |
|---|---|---|
| WS disconnect | Socket error, heartbeat timeout | Reconnect with backoff, resubscribe, snapshot resync, quality event |
| Sequence gap / bad checksum | Book engine | Mark book invalid, resync, block trading on that symbol |
| Out-of-order / duplicate | Sequence tracking | Buffer or drop with counters; never apply blindly |
| Stale feed | Staleness threshold per stream | Data staleness veto on dependent signals |
| Clock drift | Heartbeat time comparison | Record offset estimate, warn above threshold |
| Queue overflow | Bounded queue | Backpressure; mark data loss; veto trading if hot path affected |
| Exchange maintenance / error code | REST/WS error + status | Pause venue, alert, never retry orders blindly |
| Order state uncertainty | No ack / timeout | Reconcile by order ID / user stream; block new orders until resolved |
| Risk engine unavailable | Health check | Fail-closed: no new orders |
| App crash | Watchdog on restart | Restore state from SQLite; reconcile open orders with exchange before trading |

## 13. Replay and backtest

- The replay engine feeds recorded events through the live pipeline with a configurable
  clock. Fill models range from idealized to realistic (queue position, partial fills,
  latency, impact, maker/taker fees, funding).
- HftBacktest and NautilusTrader are candidates for cross-validation, not blindly
  adopted. See `BACKTESTING_SPEC.md`.

## 14. Desktop UI architecture

- Tauri commands + event channels; typed request/response; read-mostly UI state store.
- Heavy screens (Heatmap, Footprint, Order Book Lab) use canvas/WebGL rendering with
  throttled updates; charts use TradingView Lightweight Charts (license review in Phase 1).
- UI never computes trading logic that the risk engine depends on; it displays state
  published by the core.

## 15. As-built Phase 2 (2026-12-21): Python streaming data plane

The target topology above (Rust core + Tauri + multi-venue) is still the long-term plan.
The executable Phase 2 build runs the streaming data plane in Python inside the existing
local FastAPI app, replacing polling with WebSocket-first public market data for one venue:

```
Binance USD-M public WS (2 connections: /public + /market, 24 streams for 6 symbols)
   -> BinanceFuturesWSConnector (asyncio tasks, normalization, raw capture, backoff/rotation)
   -> MarketDataRuntime (dedicated thread + event loop)
        bounded asyncio.Queue(20000) -> single processor
        -> LocalOrderBook (Decimal L2, official U/u/pu rules, resync)   [python/yq/orderbook.py]
        -> TradeWindow (aggTrade, 1s/5s/60s delta, CVD)                 [python/yq/tradeflow.py]
        -> microstructure_v1 features (OBI, microprice, OFI, gaps, ...) [python/yq/microstructure.py]
        -> DataQualityMonitor (states, flags, latency p50/p95/p99)      [python/yq/dataquality.py]
        -> storage fan-out (non-blocking) -> MarketDataStore writer     [python/yq/storage.py]
        -> REST snapshot resync (rate-limited, persisted as BOOK_SNAPSHOT)
   -> read APIs: /api/stream/status, /api/stream/symbol, /api/storage/status, /api/state
   -> agents.build_features overlay (HEALTHY only) -> Signal Council -> Risk Engine (fail-closed)
   -> desktop UI (Terminal Live Stream card, Data screen stream/storage/DQ cards)

Research path (separate, read-only): MarketDataStore -> DuckDB/Parquet -> ReplayEngine
   -> same book/trade/microstructure code -> SHA-256 feature digest (REPLAY - NOT LIVE)
```

- The Phase 1 REST client (`exchange.py`) is unchanged and still drives scans, the
  Terminal snapshot fallback and derivatives data. If the runtime is absent or
  `stream.enabled=false`, behaviour is the Phase 1 REST path.
- Storage is separate from SQLite (audit/paper state): Parquet datasets under
  `data/market/norm` and `data/market/raw`, queried by DuckDB with a 256 MB memory cap.
- Agent registry is v1.1 with provenance and fail-closed data-quality gates; see
  `DATA_QUALITY_SPEC.md` section 6.
- Rust crates remain the reference math/risk workspace and are not wired into the
  streaming path yet. Moving the hot path to Rust, Tauri packaging and multi-venue
  adapters are later phases.

## Phase 4 — Quant Research & Strategy Intelligence Engine (`python/yq/research/`)
- Added modular research layers (schema `0.4.0`, calc `quant_research_v4.0`): `contracts`,
  `features`, `orderflow`, `regime`, `strategies`, `council`, `backtest`, `validation`, `ml`,
  `portfolio`, and locked `execution_readiness`. See `docs/QUANT_RESEARCH_ARCHITECTURE.md` and
  `docs/PHASE4_REPORT.md`.
- FastAPI exposes `/api/research/{catalog,overview,portfolio,readiness,challenge-sim}`; desktop
  app adds the **Quant Research** screen.
- Nothing in `yq.research` places orders; `LIVE_AUTHORIZED` is unreachable in Phase 4.

## Phase 5 — Reliability & resilience layer (`python/yq/reliability.py`)
- Aggregation only: `build_reliability_report()` combines existing payloads into one verdict
  (`HEALTHY / DEGRADED / UNHEALTHY / UNKNOWN`), with required subsystems gating and a
  missing-measurement rule that never reports HEALTHY.
- New deterministic components: `EventLedger` (received→queued→processed→persisted→rejected/
  dropped, bounded loss reasons), `QueueMonitor` (occupancy, overload, slow consumer, recovery),
  `ClockJumpDetector`, `evaluate_data_quality_gate()` with explicit `FEATURE_DEPENDENCIES`, and
  cached `resource_snapshot()` (CPU/RAM/RSS/disk).
- Connector adds a retry cap, lifecycle log, per-connection health (open-but-silent = DEGRADED)
  and downtime accounting; the order book adds an explicit `STALE` state; storage failures are
  now recorded as drops in the ledger, never as persisted events.
- `python/yq/venue_contract.py` declares the multi-venue contract (Binance implemented; Bybit,
  OKX, Hyperliquid, Deribit contract-only, no L3 anywhere). One venue stays connected.
- API: `/api/reliability`, `/api/venues/contract`; UI: **Reliability Center** screen.
- No new execution path; live trading remains locked.
- Specs: `docs/PHASE5_RELIABILITY_SPEC.md`, `PHASE5_DATA_INTEGRITY_SPEC.md`,
  `PHASE5_RECOVERY_SPEC.md`, `PHASE5_OBSERVABILITY_SPEC.md`, `PHASE5_SOAK_TEST_SPEC.md`,
  `PHASE5_REPORT.md`.
