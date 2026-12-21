# DEVELOPMENT ROADMAP

Phases are sequential. Do not skip phases. Each phase ends with exit criteria, a
status update in `PHASE_STATUS.md`, and user review before the next phase starts.

> **Naming note (2026-12-21):** the project brief's "Phase 2" (event-driven public market
data: WebSocket streams, L2 book, microstructure/flow, Parquet storage, replay, data
quality) was delivered early as a cross-cutting slice of roadmap items **Phase 3
(exchange adapter framework), Phase 4 (WebSocket event pipeline), Phase 5 (normalization
and storage), Phase 6 (L1/L2 book and data quality)** and part of Phase 7/15 for Binance
USD-M in Python. The Phase 2 entry below still refers to the desktop shell work. Full
status and evidence: `PHASE2_REPORT.md` and `PHASE_STATUS.md`.

## Phase 0 — Environment audit, tool compatibility, project specification (COMPLETE)
Deliverables: 19 documents + formula check script + folder skeleton; environment audit;
plugin/MCP research; security audit.
Exit criteria: all Phase 0 docs exist; formula examples pass; no plugin installed
without compatibility; no secrets in files; user reviews the report. **Met on 2026-12-21.**

## Phase 1 — Repository foundation, architecture and coding standards (COMPLETE 2026-12-21)
- `git init` inside `yaduveer-quant-ai/`, `.gitignore`, initial commit (no secrets).
- Install Rust toolchain; verify `rustc`/`cargo`; create Cargo workspace with the
  crate skeleton from `ARCHITECTURE_MASTER.md` (empty modules, not a placeholder app).
- Create Python `.venv`, pinned `requirements.txt` (numpy, pandas, scipy, scikit-learn,
  polars, statsmodels, duckdb, pyarrow, pytest, httpx, websockets), README for setup.
- Coding standards: Rust (`rustfmt`, `clippy`), Python (`ruff`, `mypy` optional),
  TypeScript (`eslint`, `prettier`), commit rules, ADR process.
- Schema registry file for event types; config file template (no secrets).
- Run `phase0_formula_check.py` inside the venv; add CI-style local check script.
- Optional: GitHub MCP read-only setup after DSH MCP config verification; Craft bridge
  compatibility test in an isolated profile (only after approval).
Exit criteria: workspace builds (`cargo check`), Python checks pass, repo has no secrets.

**Delivered on 2026-12-21 (see `PHASE1_REPORT.md`):** git repo + `.gitignore`; Rust installed and
three dependency-free reference crates (`yq-core`, `yq-quant`, `yq-risk`) with 10 passing tests;
Python `.venv` + pinned `requirements.txt`; working vertical slice (public REST market data,
35-agent registry, Signal Council, deterministic risk engine, paper broker, candle backtest,
challenge tracker, SQLite ledger, FastAPI local server, 8-screen dark dashboard + Windows launcher);
41 Python tests passing; `scripts/run_checks.sh`; secret-free config; live trading locked.
**Adjusted/deferred (D-016):** full 17-crate Rust list, Tauri/React/TS shell, polars/statsmodels,
WebSocket streaming, ML, plugins/MCP. These move to the phases below; the current desktop shell is
a local web app opened by pywebview/Edge.

## Phase 2 — Desktop application skeleton (PARTIAL: local dashboard + launcher exist; Tauri deferred)
- Tauri + React + TypeScript project; window, navigation shell, Command Center placeholder
  with honest "not connected" states; theme (dark professional); route list for 22 screens.
- IPC skeleton to Rust core (health, version, config).
- Memory and startup benchmarks against NFR-01..NFR-06.
- Optional: Playwright MCP for UI tests (isolated profile).
Exit criteria: app builds and starts within 5 s; RAM idle measured and recorded.

## Phase 3 — Exchange adapter framework (PARTIAL via brief Phase 2: Binance USD-M public WS + REST depth snapshot)
- Exchange trait + capability matrix; L0 metadata loading for Binance USD-M, Bybit
  linear (first), then OKX, Hyperliquid, Deribit; REST snapshots; rate limiter;
  error mapping; credential loader stub (public data only).
- Verify rate limits, stream settings, update frequencies from official docs.
Exit criteria: metadata + REST snapshots normalized for at least 2 venues with tests.
- Delivered early (brief Phase 2): Binance USD-M public WS routes `/public` + `/market`,
  depth@100ms, bookTicker, aggTrade, markPrice@1s; REST depth snapshot; documented in
  `PHASE2_DATA_SOURCE_RESEARCH.md`. Second venue (Bybit) not yet added.

## Phase 4 — WebSocket event pipeline (DELIVERED for Binance USD-M in brief Phase 2)
- Native WS clients, subscribe/unsubscribe, heartbeat, reconnect/backoff, multiplexing.
- Raw capture + normalization into the event envelope; bounded queues; backpressure.
- Latency metrics per stage; Data Quality events.
Exit criteria: live capture of trades + book + BBO for selected symbols; recorded to Parquet;
reconnect test and latency report produced.
- Delivered: `ws_connector.py`, `market_runtime.py`, `dataquality.py`, `storage.py`;
  live 30 s smoke measured latency and recorded 6 symbols to Parquet; reconnect/backoff
  covered by unit tests. Not yet delivered: multi-venue, Rust implementation.

## Phase 5 — Market data normalization and storage (DELIVERED for single-node Parquet + DuckDB in brief Phase 2)
- Parquet writer, DuckDB views, SQLite state; schema version checks; dataset versioning.
- Replay reader for stored events.
Exit criteria: restart-safe storage; replay of a recorded session reproduces the same feature values.
- Delivered: `storage.py` (single writer, raw + norm Parquet, recovery/quarantine, dedupe,
  retention), `replay.py` (deterministic digest, live smoke: 29,003 events, identical
  digest on two runs). Not yet delivered: compaction, hourly partitions, dataset
  versioning/export tooling.

## Phase 6 — L1/L2 order book and data quality (DELIVERED for Binance USD-M in brief Phase 2)
- Book reconstruction per venue rules; snapshot/delta sync; gap detection; resync;
  crossed/checksum checks; invalid book blocks features.
- L3 schema reserved; not used.
Exit criteria: book validated against exchange snapshots across reconnects; gap injection tests pass.
- Delivered: `orderbook.py` (official U/u/pu rules, EMPTY/SYNCING/VALID/INVALID, resync),
  `dataquality.py` (states, flags, latency percentiles, fail-closed gates); gap injection,
  crossed/unsorted books and resync are tested. Not yet delivered: live reconnect drill
  validation against exchange snapshots across real disconnects (unit-tested only),
  L2 checksum (Binance USD-M diff depth has no checksum).

## Phase 7 — Footprint, delta, CVD and liquidity analytics (PARTIAL: microstructure_v1 + tradeflow_v1 live in brief Phase 2)
- Implement QF-009..QF-029 with unit/property tests and confidence propagation.
Exit criteria: catalog entries implemented in Rust + Python reference, tests pass, live frame rate meets budget.
- Delivered: aggregated L2 microstructure features (microprice, OBI 5/20, weighted
  imbalance, depth gaps, OFI) and aggTrade flow (windows, delta, CVD, intensity) in
  Python with tests. Not delivered: tick footprint/heatmap, absorption/sweeps from
  stream data, Rust versions, VPIN.

## Phase 8 — Derivatives, funding, OI and options analytics
- OI, funding, basis, liquidations, long/short ratios (observed only), options chain,
  IV solver, greeks, skew, term structure, GEX (explicit dealer assumption).
Exit criteria: formulas tested (including put-call parity and IV round trip); live adapters for at least one derivatives venue.

## Phase 9 — Quant mathematics library
- Implement QF-030..QF-069; volatility estimators, statistics, Kalman, CUSUM, Hawkes,
  EVT, bootstrap, Monte Carlo; documentation and tests.
Exit criteria: all catalog items have implementations and tests; no look-ahead in rolling features.

## Phase 10 — Python research and machine learning
- Reproducible research pipeline; feature/label builders; walk-forward harness;
  calibration; model registry with hashes; baseline models (logistic regression,
  random forest, gradient boosting) only where justified.
Exit criteria: one full reproducible experiment with out-of-sample report and model registry entry.

## Phase 11 — Specialist quant agent swarm
- Implement deterministic agents 1-19 and system agents 27-35 interfaces; typed contracts;
  timeouts; observability; unit tests.
Exit criteria: agent replay run on recorded data produces stable, logged outputs.

## Phase 12 — Signal aggregation and strategy engine
- Strategy agents 20-26; Signal Council with correlation-aware weighting and calibration;
  abstain logic; strategy registry.
Exit criteria: council decisions are reproducible and never use naive majority voting; unit tests for conflict/abstain cases.

## Phase 13 — Portfolio and deterministic risk engine
- QF-069 sizing; limits; liquidation simulation; veto rules; kill switch; audit log.
Exit criteria: every veto condition has a test; risk engine is independent of agents; fail-closed verified.

## Phase 14 — Execution and exchange reconciliation
- Order state machine, idempotency, paper execution, reconciliation, SL/TP handling.
- Live execution path exists only behind the gate and stays disabled.
Exit criteria: paper orders go through the full state machine; unknown-state reconciliation tests pass.

## Phase 15 — Backtesting and event replay (PARTIAL: deterministic market-data replay delivered in brief Phase 2)
- Replay engine using the live pipeline; cost models; queue position; latency injection;
  walk-forward; Monte Carlo; HftBacktest/NautilusTrader evaluation benchmarks.
- Backtest Center UI and reports.
Exit criteria: same strategy compared across idealized/realistic/replay; discrepancy report template works.
- Delivered: `replay.py` replays recorded events through the same book/trade/feature
  code and produces a deterministic SHA-256 feature digest. Not delivered: strategy
  replay on top of recorded events, queue-position/latency-injection cost models,
  HftBacktest/NautilusTrader cross-checks.

## Phase 16 — Challenge tracker
- 100-trade ledger, scenario tables, Monte Carlo, separate simulated/paper/exchange/withdrawable equity.
Exit criteria: scenario tables reproduce the verified Phase 0 numbers; no theoretical equity shown as withdrawable.

## Phase 17 — Paper trading and shadow validation
- Continuous paper trading with live data; shadow mode; discrepancy reports; performance monitoring UI.
Exit criteria: defined sample period completed with honest metrics; no live orders.

## Phase 18 — Security, stress testing and performance optimization
- Secret handling verification, permission checks, stress tests (feed bursts, disconnects,
  clock jumps), memory/CPU profiling, latency tuning, UI polish.
Exit criteria: security checklist passes; performance targets measured and recorded.

## Phase 19 — Explicitly approved limited live validation
- Small-size live with strict caps, manual approval, daily review, kill switch drill.
Exit criteria: only with written approval; separate scope for any broader live use.

## Phase 1 recommendation (from Phase 0)

Start Phase 1 with: git init and `.gitignore`; Rust toolchain install; Cargo workspace
skeleton; Python venv with pinned requirements; standards and schema registry. Keep
plugin changes out of Phase 1 unless the user approves the DSH 0.3.0-rc.4 compatibility
test for the Craft bridge and the GitHub MCP read-only setup.

## Phase 4 (project brief) — Quant Research & Strategy Intelligence Engine (COMPLETE 2026-12-22)
Delivered in `python/yq/research/` (app `0.4.0-phase4`, schema `0.4.0`): contracts/provenance,
mathematical feature engineering, footprint + probabilistic absorption + signal validation,
deterministic regime engine + Bayesian candidate, 10 strategies + strict closed-bar MTF,
evidence-based Strategy Council, research-grade backtester, purged/embargoed validation +
DSR/PBO, sklearn ML pipeline + calibration + drift + JSON registry, portfolio analytics +
challenge simulator, strengthened Risk Engine, locked execution readiness contracts, APIs,
Quant Research UI tab, offline tests, and 12 spec docs. See `docs/PHASE4_REPORT.md`.

**Phase 5 (project brief) — production reliability:** health model with `HEALTHY/DEGRADED/
UNHEALTHY/UNKNOWN`, event-loss ledger, queue backpressure + slow-consumer detection, clock-jump
detection, data-quality gate with declared feature dependencies, storage/restart recovery tests,
multi-venue capability contract, `/api/reliability`, Reliability Center UI, soak and benchmark
tooling. Evidence: 45.02 s live public smoke (6/6 VALID books, 0 dropped, queue p95 86.4 ms) and an
offline 6 006-event benchmark (deterministic replay digest, 6/6 VALID books). See
`docs/PHASE5_REPORT.md`. Not done: 24 h soak, forced live disconnect drill, second venue.
