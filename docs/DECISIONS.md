# DECISIONS (Architecture Decision Records)

Format: ID, date, status, decision, rationale, consequences.
Status values: Accepted, Proposed, Superseded.

## D-001 Modular monolith with Rust core and Tauri desktop
- Date: 2026-12-21. Status: Accepted.
- Decision: Build a Rust + Tokio core (data plane, analytics, risk, execution) with a
  Tauri + React + TypeScript desktop shell and an offline Python research environment.
  No microservices, no Kafka, no Kubernetes.
- Rationale: 5.83 GB usable RAM, 4 cores / 8 threads. Lowest latency and simplest
  consistency for book and risk state. Modular boundaries allow later extraction.
- Consequences: single-process hot path; bounded queues; storage writers separated by threads.

## D-002 Native exchange adapters first, CCXT secondary
- Date: 2026-12-21. Status: Accepted.
- Decision: Use native WebSocket/REST adapters for latency-sensitive feeds and
  venue-specific data. Use CCXT where it genuinely simplifies and does not hide
  required fields.
- Rationale: unified libraries omit venue-specific streams (SBE binary, seqId rules,
  liquidation streams, options data).
- Consequences: more adapter code; capability matrix required per venue.

## D-003 Initial venue order (proposal)
- Date: 2026-12-21. Status: Proposed.
- Decision: First adapters: Binance USD-M and Bybit linear perps. Then OKX. Then
  Hyperliquid. Deribit for options.
- Rationale: deep liquidity and rich public derivatives data; OKX verified L2 channels;
  Deribit is options-native.
- Consequences: final choice confirmed in Phase 3 after rate-limit and terms review.

## D-004 L2 is not L3
- Date: 2026-12-21. Status: Accepted.
- Decision: Build L1/L2 from aggregated depth. Reserve L3 event types only for a venue
  that officially publishes individual order data. Never label L2 as L3; iceberg and
  hidden liquidity are always probabilistic estimates.
- Rationale: no venue in scope publicly provides order-level books at check time.

## D-005 LLM outside the tick-to-order path
- Date: 2026-12-21. Status: Accepted.
- Decision: All live numeric computation is deterministic Rust/Python. LLMs handle
  research, coding, explanation and periodic review only.
- Rationale: latency, determinism, auditability, security.

## D-006 Deterministic risk engine with final veto; live trading locked
- Date: 2026-12-21. Status: Accepted.
- Decision: Risk engine is independent of all agents, fail-closed, and the only
  authority that can approve an order. Live trading requires Phases 15-18 gates plus
  explicit human approval.
- Rationale: protect capital; no agent can bypass risk controls.

## D-007 Formula catalog and verified examples as source of truth
- Date: 2026-12-21. Status: Accepted.
- Decision: `docs/QUANT_FORMULA_CATALOG.md` defines every metric with ID, units,
  inputs, limits and tests. `scripts/phase0_formula_check.py` verifies 28 numeric
  examples; run in CI from Phase 1.
- Rationale: rules require auditable, tested mathematics.

## D-008 Event envelope v0.1.0
- Date: 2026-12-21. Status: Accepted (draft version 0.1.0).
- Decision: `MARKET_DATA_SCHEMA.md` envelope with venue, instrument, type, exchange
  and receive timestamps, sequence IDs, source, schema version, quality flags and payload.
- Rationale: provenance and replayability from day one.

## D-009 Storage: Parquet + DuckDB + SQLite; no event broker in v1
- Date: 2026-12-21. Status: Accepted.
- Decision: Parquet for event history, DuckDB for analytics, SQLite for state and audit.
  Add a broker only if benchmarks justify it.
- Rationale: low resource use; existing packages already installed (DuckDB 1.5.4, PyArrow 24).

## D-010 Plugin and MCP decisions for Phase 0
- Date: 2026-12-21. Status: Accepted.
- Decision:
  - Do not install any DSH plugin in Phase 0.
  - Hold `Fanqi89/dsh-craft-anything` v0.7.3 until compatibility with installed DSH
    0.3.0-rc.4 is verified in an isolated profile.
  - Defer Playwright MCP (`@playwright/mcp` 0.0.88) to Phase 2.
  - Defer GitHub MCP (`github/github-mcp-server` v2.4.1) to Phase 1 with read-only token;
    do not use the deprecated `@modelcontextprotocol/server-github`.
  - Reject `borncode-app/reverse-api-engineer` (no license; WAF/anti-bot bypass content).
  - Defer `morluto/rea` (Node 24.15.0 below 24.22.1 requirement; overlaps Craft Anything).
- Rationale: compatibility not proven, security and license policy, minimal tool set.

## D-011 No Ghidra, no PyTorch by default
- Date: 2026-12-21. Status: Accepted.
- Decision: Skip Ghidra (~570 MB) and PyTorch unless a specific, measured need appears.
- Rationale: RAM/disk budget and no current use case.

## D-012 GEX dealer-position assumption is explicit and configurable
- Date: 2026-12-21. Status: Accepted.
- Decision: Default convention C1: dealers assumed long call gamma (+1) and short put
  gamma (-1); alternative C2 derives dealer sign from taker flow. Every GEX value stores
  convention, source and timestamp. Open interest alone is never treated as dealer direction.
- Rationale: avoids presenting model assumptions as observed fact.

## D-013 Challenge target is a research tracker, not a promise
- Date: 2026-12-21. Status: Accepted.
- Decision: Treat 100 trades / INR 1,000 -> USD 1,000,000 as an experimental tracker with
  honest math (90,000x; 12.0837% net per trade). No forced trades, no leverage escalation,
  no martingale. Tracker separates simulated, paper, exchange and withdrawable equity.
- Rationale: the scenario tables show 100-trade completion is very unlikely at normal
  risk (e.g. 85% win rate with 1% risk at RR 1:3 needs ~483 trades for 90,000x).

## D-014 Project isolation
- Date: 2026-12-21. Status: Accepted.
- Decision: All project files live in `yaduveer-quant-ai/`. Do not initialize Git in the
  home directory or modify unrelated files there. Phase 0 docs are in `docs/`,
  `README.md` at the project root.
- Rationale: workspace root is a personal home directory with many unrelated projects.

## D-015 No large placeholder codebase in Phase 0
- Date: 2026-12-21. Status: Accepted.
- Decision: Phase 0 creates documentation, empty package folders and one verification
  script only.
- Rationale: project directive; avoid fake features.

## D-016 Phase 1 delivery order: Python-first working slice, Rust reference workspace, Tauri deferred

Date: 2026-12-21. Phase 1 built a working vertical slice in Python (FastAPI + vanilla JS dashboard)
because Rust/Tauri were not installed at session start and the machine has 5.83 GB usable RAM. Rust
was installed (cargo 1.100.1) and three dependency-free reference crates were added (`yq-core`,
`yq-quant`, `yq-risk`) with tests. The full 17-crate workspace, Tauri shell and Rust hot path remain
for Phase 2-4. The Python core is the executable reference for formulas and risk rules until then.

## D-017 Force IPv4 for exchange REST connections

Date: 2026-12-21. Measured on this machine: the first httpx request to Binance took 15-20 s with the
default transport (IPv6 attempt stalls, then falls back), while curl took ~0.4 s. Forcing
`local_address="0.0.0.0"` in `httpx.HTTPTransport` cut the first request to ~0.4 s and scan time from
39 s to ~1.7-4 s. All exchange clients use this transport.

## D-018 Data scope: official public APIs only; no reverse engineering of paid software

Date: 2026-12-21. The user asked for reverse API engineering of paid software. That is not done:
it would bypass licenses/paywalls and is not an authorized target. Phase 1 uses only official public
endpoints (Binance USD-M/spot, Bybit V5, Deribit index). OKX code exists but was unreachable from
this network. No vendor subscription, no credential scraping, no WAF bypass.

## D-019 Fee-aware sizing and uncalibrated confidence warning

Date: 2026-12-21. Risk sizing divides the risk budget by (stop distance + round-trip cost per unit)
so fees/slippage do not silently exceed the risk budget. The EV check uses agent confidence, which is
not calibrated; the UI and risk notes label it as screening only. At 5m the cost check often rejects
trades (14 bps round trip vs small ATR), which is the intended cost-aware behaviour; default scan
interval is 15m.

## D-020 Paper auto-trading on by default, live hard-locked

Date: 2026-12-21. The scan loop may open paper positions automatically, but only after council
approval AND risk approval, at most one entry per symbol per bar, with stops/targets checked on every
scan. Live trading is locked in config, default.json, the Python risk engine and the Rust risk crate;
no exchange keys are read and no order endpoint exists.

## D-021 Data quality is decided by core feeds; optional feeds are non-blocking

Date: 2026-12-21. Core Binance feeds (klines, ticker, book ticker, depth, premium) decide a symbol's
data quality. Bybit/Deribit cross-checks, spot reference and slow ratio endpoints are optional; their
failure is reported separately and does not put the symbol into DEGRADED. Core feeds get one retry.

## D-022 Backtest execution assumptions

Date: 2026-12-21. Candle backtest uses closed-bar signals, next-bar-open entry with adverse slippage,
fees on both sides, conservative STOP-first fills when stop and target are both inside one bar, gap
fills at the open, and END_OF_DATA exit. Walk-forward folds are sequential segments with no fitted
parameters. Monte Carlo resamples observed R multiples; it is labelled as not predictive.

