# YADUVEER QUANT AI

A multi-exchange cryptocurrency quantitative research and paper-trading platform for Windows.
Phase 0 (audit, plugin research, specifications), Phase 1 (working foundation + vertical slice)
the **Phase 2 event-driven market data plane** (WebSocket-first public Binance USD-M streams,
L2 book, microstructure/flow features, Parquet + DuckDB storage, deterministic replay, data
quality, agent integration, UI, tests) are complete, and **Phase 5 adds a production reliability
layer** (health model, event-loss accounting, queue backpressure, clock-jump detection,
storage/restart recovery, Reliability Center UI). No trading code places real orders.
No exchange keys were requested.

> **Honest status:** every target in this project is a research objective, not a promise.
> The 100-trade compounding challenge (INR 1,000 -> USD 1,000,000) needs about
> **90,000x equity growth**, or **12.0837% net account growth per trade, 100 times in a row**
> (at 90 INR per USD). See `docs/PROJECT_VISION.md` and the Challenge Arena screen.
> There is no 99.9% accuracy claim and no guaranteed profit.

## Current status

| Phase | Name | Status |
|---|---|---|
| 0 | Environment audit, plugin research, documentation | **Complete** |
| 1 | Repository foundation, working Python core, desktop dashboard, tests, Rust workspace skeleton | **Complete (vertical slice)** |
| 2 | Event-driven public market data: WebSocket streams, L2 book, microstructure/flow, Parquet + DuckDB storage, replay, data quality, agent gate, UI | **Complete** (Python; report: `docs/PHASE2_REPORT.md`) |
| 3 | Hardening: storage compaction/rotation, clock offset & latency separation, order-book invariants + `heapq` top-N, WS reconnect invalidation & optional streams, agent defense-in-depth | **Complete** (`0.3.0-phase3`; report: `docs/PHASE3_REPORT.md`) |
| 4 | Quant Research & Strategy Intelligence Engine (`python/yq/research/`): features, footprint/absorption, regime, 10 strategies + MTF, Council v4, research backtest, purged validation/DSR/PBO, sklearn ML, portfolio/challenge sim, locked readiness, Quant Research UI | **Complete** (`0.4.0-phase4`; report: `docs/PHASE4_REPORT.md`) |
| 5 | Production reliability: health model, event-loss ledger, queue backpressure, clock-jump detection, DQ gate with feature dependencies, storage/restart recovery, venue contract, reliability API + Reliability Center UI, soak & benchmark tooling | **Complete** (`0.5.0-phase5`; report: `docs/PHASE5_REPORT.md`) |
| 3 (roadmap) | Desktop application shell (Tauri packaging) | Partially started (local web app + pywebview/Edge window; Tauri deferred) |
| 6 | Autonomous Quant Research Factory | **Complete** | Alpha discovery, feature engineering, experiment tracking, research planner |
| 7 | Quant OS Master Architecture & Agent Runtime Core | **Complete** | Agent runtime, quant agents, coding agents |
| 8 | Autonomous Coding Harness & Intelligence Acquisition | **Complete** | Coding harness, intelligence acquisition |
| 9 | Autonomous Self-Operating Quant OS | **Complete** | Autopilot, capital engine, mission engine, paper autopilot |
| 10 | Advanced Quant Intelligence | **Complete** | Quant intelligence, alpha factory, microstructure intelligence |
| 11 | Strategy Validation & Research | **Complete** | Strategy validation, research reports |
| 12 | Triple Mission & Capital Optimization | **Complete** | Triple mission engine, capital optimization, Monte Carlo |
| 13 | Live Trading Infrastructure | **Complete** | Exchange adapters, order manager, risk engine, account reconciliation, execution quality, strategy bridge, authorization gate, market data engine |
| 13.1 | Real Exchange Connectivity & Testnet | **Complete** | Binance USD-M REST verified (7 endpoints, ~200-500ms). Testnet auth requires credentials. WebSocket verified (Phase 13.2). Desktop not wired. Reports: `reports/phase13_1/` |
| 13.2 | Live Market Data Verification & Testnet Safety | **In Progress** | WebSocket verified (48,730 msgs, 0 gaps, 6/6 VALID). L2 sync verified. REST safety fixed. Testnet BLOCKED (no credentials). 2h/24h soak NOT_RUN. Reports: `reports/phase13_2/` |
| 21 | Exchange/risk/mode settings UI, 2-step LIVE_ARMED guard, v1.0 verification | **Complete** | Report: `reports/phase21/PHASE21_REPORT.md` |
| 22 | Final release: Delta Exchange India, live NVIDIA 25+ model hub, dual-pass critic brain, exchange-native safety, logo & Windows install | **Complete** | Report: `reports/phase22/PHASE22_REPORT.md` |

Details: `docs/PHASE_STATUS.md`, `reports/phase13/`, `reports/phase13_1/`.

Details: `docs/PHASE_STATUS.md`, `docs/PHASE1_REPORT.md`, `docs/PHASE2_REPORT.md`.

## Run the app (Windows)

```bat
start_yaduveer.bat
```

Or double-click the installed **YADUVEER QUANT OS** Desktop / Start Menu shortcut. The shortcut
runs `LAUNCH_YADUVEER_OS.bat`, which starts the local backend on `127.0.0.1:8765` with
`desktop/launcher.py --headless --autopilot` and opens the Desktop UI.

```bash
.venv/Scripts/python.exe desktop/launcher.py --headless --port 8765 --autopilot
```

### Phase 22 (final production release)
- **Delta Exchange India (Primary #1)** adapter (`python/yq/execution/delta_india.py`): official
  India API `https://api.india.delta.exchange` (Global `api.delta.exchange` is blocked), demo
  `https://cdn-ind.testnet.deltaex.org`, HMAC-SHA256 signing, symbol mapping (`BTCUSDT` ->
  `BTCUSD`), exchange-native `stop_market_order` / `take_profit_market` (`reduce_only=True`),
  fail-safe rollback if the protective stop fails, and exchange-side Kill-Switch flatten with
  `verified_flat`. `WorldDataHub` now includes a 4th venue (`delta_india`) next to Binance, Bybit
  and Hyperliquid.
- **Live multi-provider LLM hub**: per-provider saved keys (`llm.provider_keys`), live
  `GET /api/settings/llm/models?provider=nvidia` model discovery (25+ NVIDIA chat models ranked
  with MiniMax, Kimi, GLM, DeepSeek, Qwen, Llama, Mistral first, cached 10 minutes), and
  `POST /api/settings/llm/verify-all` provider verification that switches to a working NVIDIA
  model if the active one fails.
- **Dual-Pass Adversarial Brain**: Proposer pass plus a Skeptic / Risk-Officer Critic pass that
  vetoes weak R:R, low confidence, wide spread, venue divergence and extreme funding traps and
  downgrades the decision to FLAT.
- **Risk Profiles**: `CONSERVATIVE`, `BALANCED` (default), `CHALLENGE_AGGRESSIVE` (15x, ATR
  trailing stop, mandatory exchange-native SL/TP).
- **Brand logo & Windows install**: `desktop/assets/yaduveer_logo.svg` + multi-resolution
  `yaduveer_logo.ico`, installed as Desktop and Start Menu `.lnk` shortcuts by
  `scripts/install_windows_shortcut.ps1`.
- **Auto-Pilot auto-start**: `desktop/launcher.py --autopilot` starts the Auto-Pilot loop in
  safe `SHADOW_DRY_RUN` mode automatically.

Screens: Command Center, Market Terminal, Agent Swarm, Backtest Lab, Paper Trading, Risk Center,
Challenge Arena, Data & Settings. Default mode is **PAPER**; live trading is locked in config,
in the Python risk engine, and in the Rust risk crate. The streaming runtime starts with the app
when `stream.enabled` is true (default); set `stream.enabled=false` in `config/default.json` to
run the REST-only Phase 1 path.

## What exists in Phase 2 (event-driven market data)

| Area | Files | What it does |
|---|---|---|
| WebSocket connector | `python/yq/ws_connector.py` | Binance USD-M public routes `/public` (depth@100ms + bookTicker) and `/market` (aggTrade + markPrice@1s); 2 combined-stream connections for up to 6 symbols; normalization to the v0.2.0 envelope; raw capture; backoff + jitter, 24 h rotation, Happy Eyeballs IPv4 fallback |
| L2 order book | `python/yq/orderbook.py` | Decimal aggregated L2 book; official snapshot + diff sync rules (`U`/`u`/`pu`); EMPTY/SYNCING/VALID/INVALID state machine; gap -> INVALID -> rate-limited REST resync; invalid book yields no trusted features |
| Microstructure + flow | `python/yq/microstructure.py`, `tradeflow.py` | `microstructure_v1`: mid/spread/microprice/OBI(5,20)/weighted imbalance/depth gaps/OFI/update rate; `tradeflow_v1`: aggTrade aggressor from exchange flag, 1s/5s/60s windows, delta, CVD |
| Data quality | `python/yq/dataquality.py` | Explicit states CONNECTING/HEALTHY/DEGRADED/STALE/DISCONNECTED/INVALID, reasons, time-limited flags, bounded latency percentiles (p50/p95/p99), fail-closed gates |
| Runtime | `python/yq/market_runtime.py` | One asyncio event loop in a thread; bounded event queue; single processor; watchdog; snapshot resync; persists snapshot events; read APIs for status/symbol snapshots |
| Storage | `python/yq/storage.py` | Single writer thread; bounded queues; Parquet `norm/` (event_type/venue/symbol/date) + `raw/`; atomic writes, recovery/quarantine, dedupe, retention; DuckDB queries with 256 MB limit; schema `0.2.0` |
| Replay | `python/yq/replay.py` | Deterministic replay of recorded events through the same book/trade/feature code; SHA-256 feature digest; labelled `REPLAY - NOT LIVE`; speed pacing never changes outputs |
| Agent integration | `python/yq/agents.py` | Registry v1.1; provenance + calc version on features, proposals, council; healthy stream overrides REST book/flow; non-HEALTHY blocks council/risk with `DATA_QUALITY_GATE` + `STREAM_<status>`; no runtime = Phase 1 REST path unchanged |
| Service / API | `python/yq/service.py`, `api.py` | Optional runtime start per config; `GET /api/stream/status`, `/api/stream/symbol?symbol=`, `/api/storage/status`; `stream`/`storage` in `/api/state` |
| Desktop UI | `desktop/index.html`, `app.js`, `styles.css` | Terminal Live Stream card (status, book, features, flow, depth, recent trades, provenance) + Data screen Stream / per-symbol feed / Storage / DQ incidents cards |
| Tests / scripts | `tests/`, `scripts/phase2_live_smoke.py` | 60 new Python tests (total 101 collected, 100 run + 1 opt-in live smoke skipped by default); opt-in read-only 30 s live smoke with measurements |

Phase 1 still exists unchanged: REST market data (Binance USD-M/spot, Bybit, Deribit), 35-agent
registry with Signal Council, deterministic risk engine + live lock, paper broker, candle
backtest, challenge tracker, SQLite ledger, FastAPI server, 8-screen dark dashboard, Rust
reference crates (`yq-core`, `yq-quant`, `yq-risk`).

## Checks

```bash
bash scripts/run_checks.sh                                  # formula checks + pytest + cargo test
YQ_RUN_LIVE_SMOKE=1 .venv/Scripts/python.exe -m pytest tests/test_live_smoke.py -q -s   # opt-in, needs network
.venv/Scripts/python.exe scripts/phase2_live_smoke.py --seconds 30                      # opt-in, read-only, writes docs/PHASE2_SMOKE_RESULTS.json
```

Last verified run (2026-12-21): Phase 0 formula checks 28/28, Python `pytest` 100 passed,
1 skipped (opt-in live smoke), Rust `cargo test --workspace` 10 passed. The opt-in live smoke
was also run separately against Binance public streams; results are in
`docs/PHASE2_SMOKE_RESULTS.json` and `docs/PHASE2_REPORT.md`. Tests do not use the network.

## Repository layout

```
yaduveer-quant-ai/
  README.md
  start_yaduveer.bat        Windows launcher (starts backend + desktop window)
  requirements.txt, pyproject.toml, Cargo.toml, .gitignore
  docs/                     Phase 0, Phase 1 and Phase 2 documents (English)
  scripts/                  phase0_formula_check.py, run_checks.sh, phase2_live_smoke.py
  crates/                   Rust workspace skeleton (yq-core, yq-quant, yq-risk)
  python/yq/                Python core: quant, exchange, agents, risk, paper, backtest, service, api,
                            orderbook, microstructure, tradeflow, dataquality, storage, replay,
                            ws_connector, market_runtime
  desktop/                  index.html, app.js, styles.css, launcher.py
  tests/                    pytest suite (no network in tests)
  config/                   default.json + agent catalog notes (no secrets)
  data/                     local runtime data (SQLite, paper state, market Parquet) - ignored by git
```

## Safety rules for this repository

- Live trading stays disabled until all validation gates pass and a human approves it in writing.
- Never commit API keys, exchange secrets, credentials or cookies.
- Never use a backtest, paper result or simulated equity as a live/withdrawable result.
- Never use leverage or martingale to replace a measured edge.
- Data comes only from public official APIs. No reverse engineering of paid software, no paywall/WAF bypass,
  no unlicensed scraping. Reverse engineering is allowed only on explicit, authorized targets.
- L2 aggregated data is never labelled L3; replay data is always labelled `REPLAY - NOT LIVE`.
