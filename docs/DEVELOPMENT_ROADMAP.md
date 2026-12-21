# DEVELOPMENT ROADMAP

Phases are sequential. Do not skip phases. Each phase ends with exit criteria, a
status update in `PHASE_STATUS.md`, and user review before the next phase starts.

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

## Phase 3 — Exchange adapter framework
- Exchange trait + capability matrix; L0 metadata loading for Binance USD-M, Bybit
  linear (first), then OKX, Hyperliquid, Deribit; REST snapshots; rate limiter;
  error mapping; credential loader stub (public data only).
- Verify rate limits, stream settings, update frequencies from official docs.
Exit criteria: metadata + REST snapshots normalized for at least 2 venues with tests.

## Phase 4 — WebSocket event pipeline
- Native WS clients, subscribe/unsubscribe, heartbeat, reconnect/backoff, multiplexing.
- Raw capture + normalization into the event envelope; bounded queues; backpressure.
- Latency metrics per stage; Data Quality events.
Exit criteria: live capture of trades + book + BBO for selected symbols; recorded to Parquet;
reconnect test and latency report produced.

## Phase 5 — Market data normalization and storage
- Parquet writer, DuckDB views, SQLite state; schema version checks; dataset versioning.
- Replay reader for stored events.
Exit criteria: restart-safe storage; replay of a recorded session reproduces the same feature values.

## Phase 6 — L1/L2 order book and data quality
- Book reconstruction per venue rules; snapshot/delta sync; gap detection; resync;
  crossed/checksum checks; invalid book blocks features.
- L3 schema reserved; not used.
Exit criteria: book validated against exchange snapshots across reconnects; gap injection tests pass.

## Phase 7 — Footprint, delta, CVD and liquidity analytics
- Implement QF-009..QF-029 with unit/property tests and confidence propagation.
Exit criteria: catalog entries implemented in Rust + Python reference, tests pass, live frame rate meets budget.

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

## Phase 15 — Backtesting and event replay
- Replay engine using the live pipeline; cost models; queue position; latency injection;
  walk-forward; Monte Carlo; HftBacktest/NautilusTrader evaluation benchmarks.
- Backtest Center UI and reports.
Exit criteria: same strategy compared across idealized/realistic/replay; discrepancy report template works.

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
