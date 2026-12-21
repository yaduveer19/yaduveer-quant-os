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

## D-023 Phase 2 scope: event-driven public market data in Python, Binance USD-M first

Date: 2026-12-21. Status: Accepted. Phase 2 (project brief) implements the market data plane in
Python inside the existing local app: WS connector, runtime, L2 book, microstructure/trade flow,
data quality, Parquet + DuckDB storage, deterministic replay, agent gate, UI and tests. No new
frameworks (websockets, duckdb, pyarrow already in requirements), official public APIs only, no
keys, no orders, live trading stays locked. Rust core/Tauri/multi-venue remain later phases.

## D-024 WebSocket routed paths + Happy Eyeballs + IPv4 for REST

Date: 2026-12-21. Status: Accepted. Use `wss://fstream.binance.com/public` for depth@100ms and
bookTicker and `/market` for aggTrade and markPrice@1s, combined streams `/stream?streams=...`:
2 connections for up to 6 symbols (24 streams). This machine's IPv6 route to fstream stalls
(handshake TimeoutError; raw TCP IPv6 > 6 s, IPv4 ~0.17 s), so `websockets.connect` is called with
`happy_eyeballs_delay=0.25, interleave=1`; handshake measured ~1 s. REST keeps the D-017 IPv4
transport. fapi.binance.com showed intermittent stalls (one 24 s timeout); runtime retries snapshots.

## D-025 Official local-book synchronization only; invalid book produces no trusted features

Date: 2026-12-21. Status: Accepted. L2 book follows the official rules exactly: buffer diffs,
drop u < snapshot.lastUpdateId, first event U <= lastUpdateId <= u, then pu == previous u; absolute
quantities, 0 removes, removing absent is ignored. Decimal prices/quantities; statuses
EMPTY/SYNCING/VALID/INVALID; crossed/unsorted/invalid books are INVALID; `compute_book_features`
returns an all-null INVALID set when any validation flag is present. Gaps trigger rate-limited REST
resync (min interval 1.5 s, bounded delta buffer 5000). Aggregated L2 is never relabelled L3.

## D-026 Data quality is fail-closed for stream data; REST path unchanged when no runtime

Date: 2026-12-21. Status: Accepted. DQ states are CONNECTING/HEALTHY/DEGRADED/STALE/DISCONNECTED/
INVALID with reasons, TTL flags and bounded latency percentiles. Only HEALTHY stream data may
override REST book/flow in `build_features`; any other state sets has_book=False and adds
DATA_QUALITY_GATE + STREAM_<status> to agent/council rationale, blocking council/risk. With no
runtime attached, Phase 1 REST logic and labels remain. Runtime starts only when stream.enabled
AND start_loop/start_stream; disabled config is never overridden.

## D-027 Storage: single writer thread, Parquet norm/raw, atomic writes, DuckDB read cap, readers never prune

Date: 2026-12-21. Status: Accepted. Schema 0.2.0. Parquet is partitioned by
event_type/venue/symbol/date for normalized events and venue/date for raw frames under
`data/market/`; manifest.json holds schema/writer version. One writer thread owns writes through
bounded queues; overflow is dropped and counted plus DQ incident; dedupe keys; `.tmp` + atomic
rename; recovery removes tmp files and quarantines unreadable Parquet; DuckDB reads only matching
files with `memory_limit='256MB'`. Prune runs only when the store owns a writer
(`start_writer=True`); read-only readers never delete data. Runtime persists each applied REST
snapshot as a BOOK_SNAPSHOT event so recorded sessions replay deterministically.

## D-028 Replay is deterministic and always labelled REPLAY - NOT LIVE

Date: 2026-12-21. Status: Accepted. Replay reads recorded events in `exchange_ts_ms ASC,
ingest_seq ASC`, applies the same book/trade/microstructure code as live, never fetches network
snapshots, and hashes all feature snapshots + final state (SHA-256) so two runs/different replay
speeds produce the same digest. Output label `REPLAY - NOT LIVE`, mode REPLAY, source replay;
speed affects only wall-clock pacing. Live smoke: 29,003 events, identical digest twice.

## D-029 Agent registry v1.1 with provenance and stream-aware data quality

Date: 2026-12-21. Status: Accepted. Registry v1.1; calc version `agents_v1.1+microstructure_v1`.
Microstructure calc version `microstructure_v1`, trade flow `tradeflow_v1`. Provenance (source,
venue, symbol, event/feature timestamps, book status, calc version) is attached to feature
snapshots, agent proposals and council decisions. Agent statuses updated honestly (order_book
agent ACTIVE for streaming L2; footprint and liquidity remain PARTIAL).

## D-030 Phase 2 live smoke is opt-in, read-only, and measured

Date: 2026-12-21. Status: Accepted. Normal tests never use the network; `tests/test_live_smoke.py`
runs only with `YQ_RUN_LIVE_SMOKE=1`. `scripts/phase2_live_smoke.py` runs a 30 s read-only capture
on official public endpoints with a temp store and records CPU/RAM/message rate/latency/storage/
replay metrics to `docs/PHASE2_SMOKE_RESULTS.json`. No keys, no orders, no vendor data.

## D-031 Phase 3 storage: buffered per-partition rotation, bounded memory, drain-before-force flush

Date: 2026-12-22. Status: Accepted. `MarketDataStore` accumulates rows in per-partition buffers
and rotates Parquet files by `min_file_bytes` (1 MB est), `rotation_max_rows` (50,000), or
`rotation_max_age_ms` (600 s), bounded by `max_buffer_bytes` (64 MB) and `max_buffer_rows`
(250,000). On `flush()`/`stop()`, `_writer_loop` drains pending queues into buffers before applying
`force=True` so shutdown does not emit one tiny file per partition per batch. Schema stays `0.2.0`
with additive nullable monotonic/write timestamp columns. Live 30 s smoke: 1,092 -> 54 files
(23 live), 15.202 MB -> 6.563 MB.

## D-032 Phase 3 clock offset and separated latency stages

Date: 2026-12-22. Status: Accepted. `python/yq/clock.py` estimates exchange-minus-local clock
offset using `GET https://fapi.binance.com/fapi/v1/time` (`min_rtt_midpoint_v1`) with explicit
`uncertainty_ms` and symmetric-path assumptions. DataQuality separates `observed_event_age`,
`clock_corrected_one_way_delay` (omitted until synced), and monotonic `queue_delay`, `processing`,
`storage_write`, `event_to_storage_write`. DQ percentiles require `stream.latency_min_samples`
(default 100).

## D-033 Phase 3 WS recovery & optional subscriptions

Date: 2026-12-22. Status: Accepted. `bookTicker` and `markPrice@1s` can be disabled cleanly via
`book_ticker_enabled` / `mark_price_enabled`. On `public` route disconnect/reconnect,
`MarketDataRuntime` immediately marks L2 books `INVALID`, clears buffers/path state, and requests
a fresh REST snapshot (staying non-`VALID` until a bridge delta syncs it). `market` route
disconnects do not invalidate L2 books.

## D-034 Phase 3 agent gating defense in depth

Date: 2026-12-22. Status: Accepted. `agents.build_features` never trusts a `HEALTHY` stream label
alone: it blocks `REPLAY` mode/label/source, non-live sources/modes, missing/mismatched provenance,
symbol mismatch, non-`VALID` books, and empty depth with `STREAM_INVALID` + `STREAM_<reason>` and
council `DATA_QUALITY_GATE` / `NO_TRADE`. No REST fallback substitution is permitted when a stream
is attached and untrusted.

## D-035 Phase 4 modular Quant Research package (`python/yq/research/`)

Date: 2026-12-22. Status: Accepted. Separate research engine from live/paper execution across
explicit layers (`contracts`, `features`, `orderflow`, `regime`, `strategies`, `council`,
`backtest`, `validation`, `ml`, `portfolio`, `execution_readiness`). Schema `0.4.0`, calc
`quant_research_v4.0`. Uses only installed lightweight libraries (`numpy`, `pandas`, `scipy`,
`scikit-learn`, `duckdb`, `pyarrow`); no `polars`/`statsmodels`/`xgboost`/`lightgbm`/`torch` added.

## D-036 Footprint & absorption honesty rules

Date: 2026-12-22. Status: Accepted. Footprint reconstructs from 100 ms `aggTrade` groups (not
individual fills). Absorption is strictly probabilistic; `iceberg_quantity_estimated` is always
`None` because hidden orders are unobservable in aggregated L2.

## D-037 Anti-leakage, purged validation & baseline-first ML

Date: 2026-12-22. Status: Accepted. Time-series splits are chronological with purge + embargo.
`detect_lookahead_leakage` and `detect_label_overlap` verify causality. ML compares shallow
candidates against `logistic_baseline`, calibrates via Platt scaling on validation, monitors PSI/KS
drift, stores JSON-only SHA-256 model cards (no untrusted pickle), and retains complex models only
with dual OOS Brier + ROC-AUC improvement.

## D-038 Strategy Council v4 without majority voting

Date: 2026-12-22. Status: Accepted. Council weights active strategies by regime suitability, OOS
expectancy, Brier calibration, and pairwise correlation/redundancy penalty, with MTF disagreement
penalties and explicit `LONG_CANDIDATE`/`SHORT_CANDIDATE`/`NO_TRADE`/`INSUFFICIENT_DATA` verdicts.

## D-039 Capital Challenge is a theoretical simulator, never a target-chasing rule

Date: 2026-12-22. Status: Accepted. `simulate_challenge` models fees/slippage/funding/leverage
cost drag and drawdown halts honestly (`THEORETICAL SIMULATION`). Position sizing and leverage are
never escalated to chase the 90,000× target.

## D-040 `LIVE_AUTHORIZED` remains hard-blocked in Phase 4

Date: 2026-12-22. Status: Accepted. Six operational modes are defined; `LIVE_AUTHORIZED` raises
`PermissionError` in `assert_mode_allowed` and triggers `LIVE_AUTHORIZED_FORBIDDEN` in `risk.py`.
Readiness assessment reports `7` open blockers; no live execution code is activated.

## D-041 Reliability verdict is separate from socket state

Date: 2026-12-22. Status: Accepted. Socket states stay `STOPPED/CONNECTING/CONNECTED/RECONNECTING/DISCONNECTED`;
`DEGRADED` is a health verdict computed from message recency and required measurements. This avoids
fake state transitions while still refusing to call an open-but-silent socket healthy.

## D-042 A missing required measurement is never HEALTHY

Date: 2026-12-22. Status: Accepted. `worst_health()` ranks `UNHEALTHY > DEGRADED > HEALTHY > UNKNOWN`,
and an `UNKNOWN` required subsystem caps `overall` at `DEGRADED`. `UNKNOWN` is shown in the UI rather
than a green badge.

## D-043 Event loss is explicitly accounted, persisted means confirmed

Date: 2026-12-22. Status: Accepted. `EventLedger` tracks received/queued/processed/persisted/rejected/
dropped with bounded loss-reason rows. `persisted` increments only after the storage write cycle
renames the Parquet file; a failed cycle increments `dropped` (`STORAGE_WRITE_FAILURE`).

## D-044 Reliability thresholds are configuration, not code

Date: 2026-12-22. Status: Accepted. `stream.reliability` in `config/default.json` holds every threshold
(queue, latency, clock, storage, disk, CPU/RAM). Defaults mirror `DEFAULT_THRESHOLDS` in
`python/yq/reliability.py`; no threshold is hidden in the UI.

## D-045 Data-quality gate uses declared feature dependencies

Date: 2026-12-22. Status: Accepted. `FEATURE_DEPENDENCIES` maps features to `depth`/`trades`/
`mark_price` sources; missing or stale sources mark dependent features blocked and force
`ABSTAIN`/`NO_TRADE`. Missing data is never converted to zero.

## D-046 Order book gains an explicit STALE state

Date: 2026-12-22. Status: Accepted. `mark_stale()` keeps levels for diagnostics but publishes no
derived value; runtime DQ `STALE` remains the authoritative freshness gate. `is_stale(now_ms, max_age_ms)`
is available to callers. Book levels only ever come from aggregated L2; no L3 claim.

## D-047 Multi-venue contract is metadata-only in Phase 5

Date: 2026-12-22. Status: Accepted. `python/yq/venue_contract.py` declares capabilities for Binance,
Bybit, OKX, Hyperliquid and Deribit. Only Binance is connected; other venues are marked
`CONTRACT_ONLY_NOT_CONNECTED` and `UNSUPPORTED` where not implemented. No venue is claimed to offer L3.

## D-048 Soak results must state their real duration and coverage

Date: 2026-12-22. Status: Accepted. `phase5_soak_test.py` marks a run `COMPLETE` only at ≥95% coverage;
otherwise `INCOMPLETE` with a reason. The Phase 5 evidence is a 45.02 s development smoke, not a 24 h
soak, and is labelled as such in every report. A synthetic benchmark is never described as live.

