# YADUVEER QUANT AI

A multi-exchange cryptocurrency quantitative research and paper-trading platform for Windows.
Phase 0 (audit, plugin research, specifications) and Phase 1 (working foundation + vertical slice)
are complete. No trading code places real orders. No exchange keys were requested.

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
| 2 | Desktop application shell (Tauri packaging) | Partially started (local web app + pywebview/Edge window; Tauri deferred) |
| 3-19 | Streaming data plane, storage, advanced analytics, ML, live execution, validation gates | Not started |

Details: `docs/PHASE_STATUS.md` and `docs/PHASE1_REPORT.md`.

## Run the app (Windows)

```bat
start_yaduveer.bat
```

It starts the local backend on `127.0.0.1:8765` and opens a desktop window (pywebview, or an
Edge/Chrome app window). For a server-only run:

```bash
.venv/Scripts/python.exe desktop/launcher.py --headless --port 8765
```

Screens: Command Center, Market Terminal, Agent Swarm, Backtest Lab, Paper Trading, Risk Center,
Challenge Arena, Data & Settings. Default mode is **PAPER**; live trading is locked in config,
in the Python risk engine, and in the Rust risk crate.

## What exists in Phase 1

| Area | Files | What it does |
|---|---|---|
| Core / config | `python/yq/core.py`, `config/default.json` | Settings, event envelope, atomic JSON helpers |
| Quant library | `python/yq/quant.py` | QF-001..069 subset: microprice, OBI, OFI, CVD, VWAP, RV/Parkinson/GK/EWMA, RSI/ATR/EMA, volume profile, BS price/greeks/IV, GEX, basis/funding, expectancy/Kelly/risk-of-ruin, position and challenge math, Monte Carlo, walk-the-book |
| Market data | `python/yq/exchange.py` | Public read-only REST snapshots: Binance USD-M (klines, ticker, book ticker, depth, premium/funding, OI, OI history, long/short ratio, taker ratio), Binance spot, Bybit V5 linear, Deribit index; OKX code ready but unreachable from this network |
| Agent swarm | `python/yq/agents.py` | 35-agent registry with honest status; 15 analysis roles, 6 strategy agents, Signal Council (regime-aware weights, conflict + abstain rules) |
| Risk engine | `python/yq/risk.py` | Deterministic final veto: data quality, staleness, spread, RR after costs, EV screening, fee-aware sizing, notional/leverage/liquidation caps, daily loss/drawdown/loss-streak halts, kill switch, live lock |
| Paper broker | `python/yq/paper.py` | Simulated fills with fees/slippage, stop/target exits, one entry per bar per symbol, cooldown after losses, kill switch flatten, persistent state |
| Backtest | `python/yq/backtest.py` | Closed-bar signals, next-bar-open entries, stop-first conservative intrabar exits, fees/slippage, walk-forward folds, bootstrap Monte Carlo, "BACKTEST - NOT LIVE" label |
| Challenge tracker | `python/yq/challenge.py` | 90,000x math, required win tables, growth tables, fixed-seed Monte Carlo, paper-only progress tracker |
| Orchestrator + API | `python/yq/service.py`, `api.py`, `server.py` | Scan loop, SQLite audit/trade ledger, FastAPI endpoints, input validation |
| Desktop UI | `desktop/index.html`, `app.js`, `styles.css`, `launcher.py` | Dark 8-screen dashboard, canvas charts, order book, agent cards, backtest lab, paper, risk, challenge, data/safety pages; no external CDN |
| Rust workspace | `crates/yq-core`, `crates/yq-quant`, `crates/yq-risk` | Dependency-free Phase 1 reference crates: event envelope, quant formulas, risk verdict; unit tests |
| Tests / checks | `tests/`, `scripts/run_checks.sh` | 41 Python tests + 10 Rust tests + Phase 0 formula check |

See `docs/PHASE1_REPORT.md` for verified evidence and the honest limits of this build.

## Checks

```bash
bash scripts/run_checks.sh
```

Last verified run (2026-12-21): Phase 0 formula checks 28/28, Python `pytest` 41 passed,
Rust `cargo test --workspace` 10 passed.

## Repository layout

```
yaduveer-quant-ai/
  README.md
  start_yaduveer.bat        Windows launcher (starts backend + desktop window)
  requirements.txt, pyproject.toml, Cargo.toml, .gitignore
  docs/                     Phase 0 + Phase 1 documents (English)
  scripts/                  phase0_formula_check.py, run_checks.sh
  crates/                   Rust workspace skeleton (yq-core, yq-quant, yq-risk)
  python/yq/                Python core: quant, exchange, agents, risk, paper, backtest, service, api
  desktop/                  index.html, app.js, styles.css, launcher.py
  tests/                    pytest suite (no network in tests)
  config/                   default.json + agent catalog notes (no secrets)
  data/                     local runtime data (SQLite, paper state, logs) - ignored by git
```

## Safety rules for this repository

- Live trading stays disabled until all validation gates pass and a human approves it in writing.
- Never commit API keys, exchange secrets, credentials or cookies.
- Never use a backtest, paper result or simulated equity as a live/withdrawable result.
- Never use leverage or martingale to replace a measured edge.
- Data comes only from public official APIs. No reverse engineering of paid software, no paywall/WAF bypass,
  no unlicensed scraping. Reverse engineering is allowed only on explicit, authorized targets.
