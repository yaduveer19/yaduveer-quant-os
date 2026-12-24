# Phase 18 — Autonomous Trading Harness Loop + Live 1h/4h OHLCV Feed + Desktop OS Launcher

## Overview
Turned YADUVEER QUANT OS from manual button-triggered evaluation into a continuous, autonomous, risk-guarded Trading Harness OS with real-time 1h/4h candles, live PnL & position tracking in the Desktop UI, and a one-click Windows launcher.

## New Files
- `scripts/phase18_autopilot_smoke.py` — Smoke verification script
- `tests/test_phase18_autopilot.py` — 20+ behavioral tests
- `python/yq/harness/autopilot_loop.py` — `HarnessAutopilotLoop` background runner
- `python/yq/data/world_data_hub.py` — `fetch_recent_ohlcv`, 1h momentum, 4h trend, 14-bar ATR, cached btc_dominance
- `python/yq/harness/trading_brain.py` — Fixed RISK_OFF_CHOP rationale override bug
- `python/yq/api.py` — New `/api/autopilot/*` endpoints + preserved all Phase 16/17 routes
- `desktop/index.html` — Auto-Pilot Harness Control Panel view
- `desktop/app.js` — Auto-Pilot JS functions + wiring + auto-refresh feed
- `reports/phase18/PHASE18_SMOKE_STATUS.json` — Smoke test results
- `reports/phase18/PHASE18_REPORT.md` — This report
- `LAUNCH_YADUVEER_OS.bat` — One-click Windows launcher

## Phase 17 Bug Fixes (Part A)

### 1. RISK_OFF_CHOP Rationale Consistency (`python/yq/harness/trading_brain.py`)
- **Problem**: When `SCENARIO_RISK_OFF_CHOP` overrides the decision under extreme fear, `decision.rationale` reflected the winning `SCENARIO_TREND_BREAKOUT`'s rationale instead of the `RISK_OFF_CHOP` rationale.
- **Fix**: In `LLMBrainClient._quant_synth_decide`, added explicit check for `SCENARIO_RISK_OFF_CHOP` as the overriding scenario. When extreme fear triggers the override, the rationale now pulls from the `SCENARIO_RISK_OFF_CHOP` score's rationale, not from the best-scoring scenario's rationale.

### 2. `fetch_recent_ohlcv`, 1h Momentum, 4h Trend, 14-bar ATR (`python/yq/data/world_data_hub.py`)
- **Added** `fetch_recent_ohlcv(symbol, timeframe="1h", limit=50)` — ccxt public fetch with graceful Vision parquet fallback offline
- **Added** `compute 1h momentum (bps)` = `(last_close - first_close) / first_close * 10000` — real, never hardcoded `0.0 bps`
- **Added** `compute 4h trend direction` = 'up'/'down'/'sideways' based on 20-bar 4h close monotonicity
- **Added** `compute 14-bar ATR (bps)` — average True Range / last close * 10000
- **Added** Clean `btc_dominance` fallback — CoinGecko global with 5s timeout + cached last-good value

### 3. `btc_dominance` fallback with short timeout + cached last-good value
- Uses module-level `_last_good_btcd` cache
- If API call fails or times out, returns last-good value instead of None/0.0
- Default fallback to 50.0 if no prior data

## Part B — Autonomous Trading Harness Loop (`python/yq/harness/autopilot_loop.py`)

### `HarnessAutopilotLoop` class
- **Thread-safe** background runner with `start()`, `stop()`, `run_once()`, `status()` methods
- **Configurable interval**: default 60s, minimum 5s for tests/smoke
- **On every cycle**:
  1. Fetches unified `WorldDataHub` snapshot + real 1h/4h candle features across canonical 6 symbols
  2. Calls `TradingHarnessBrain.evaluate()` for each active symbol
  3. Checks `UnifiedExecutionEngine` kill-switch and open positions
  4. **Manages deterministic stop-loss / take-profit / trailing-stop exits** on open simulated/testnet positions against live mark prices
  5. When decision has `action in ("LONG", "SHORT")` and `confidence >= min_confidence` (default 0.65) and passes all pre-trade risk guards, submits order through `UnifiedExecutionEngine` with mandatory stop-loss and take-profit attached
- **Tracks**: live cycle count, last tick timestamp, open positions, realized/unrealized PnL, last 50 autopilot events
- **Writes** structured JSONL logs to `data/harness_audit/autopilot.jsonl`

### Key behaviors:
- **Kill-switch auto-halt**: If `kill_switch_active == True`, no new entries submitted; exits still managed
- **Position tracking**: `{symbol: {side, quantity, entry_price, stop_loss, take_profit, trailing_stop, highest_mark, lowest_mark}}`
- **Trailing stop**: Follows price by `trailing_stop_bps`; triggers when price reverses by that amount
- **SL/TP**: Mandatory on every entry order; derived from decision's `stop_loss_bps` / `take_profit_bps`
- **Risk guards**: Canonical symbol check, max open positions, daily loss circuit breaker

### API integration
- Singleton accessible via `get_autopilot()` / `reset_autopilot()`
- Interval and min_confidence adjustable via `/api/autopilot/start` POST

## Part C — Desktop OS Auto-Pilot Controls + One-Click Windows Launcher

### API Endpoints (`python/yq/api.py`)
- **`GET /api/autopilot/status`** → running state, interval, mode, cycle count, open positions, realized/unrealized PnL, recent autopilot events
- **`POST /api/autopilot/start`** → starts autopilot loop; accepts optional `interval_seconds`, `min_confidence`
- **`POST /api/autopilot/stop`** → stops the autopilot loop
- **`POST /api/autopilot/tick`** → triggers one immediate cycle

### Desktop UI (`desktop/index.html` + `desktop/app.js`)
- **New nav item**: "Auto-Pilot Harness" (🤖) between "World Data & Harness" and "Data & Settings"
- **New view**: `#view-autopilot` with:
  - Start / Stop / Run Single Cycle buttons
  - Live cycle counter
  - Open positions table with live unrealized PnL
  - Scrolling live decision/execution feed (auto-refreshing every 5s when running)
- **VIEWS** entry added: `autopilot: ["Auto-Pilot Harness", "Phase 18: autonomous trading harness loop with live SL/TP/trailing-stop"]`

### One-Click Windows Launcher (`LAUNCH_YADUVEER_OS.bat`)
```
@echo off
title YADUVEER QUANT OS
cd /d "%~dp0"
set PYTHON=python
if exist ".venv\Scripts\python.exe" set PYTHON=.venv\Scripts\python.exe
if exist "python\.venv\Scripts\python.exe" set PYTHON=python\.venv\Scripts\python.exe

REM Start the backend server (headless)
start "YQ Backend" /min %PYTHON% desktop\launcher.py --headless

REM Wait for server to bind
timeout /t 3 /nobreak >nul

REM Open the Desktop UI
start "" "http://127.0.0.1:8765"

echo Backend running at http://127.0.0.1:8765
echo Desktop UI opened in default browser.
echo To stop, close the "YQ Backend" window or run: taskkill /F /IM python.exe
pause
```
- **Never stores API keys** inside the batch file
- Uses environment variables for any needed keys
- Port 8765 (default from launcher.py)

## Part D — Smoke Verification, Tests, Commit & Push

### Smoke Test (`scripts/phase18_autopilot_smoke.py`)
- Runs 2 real `HarnessAutopilotLoop.run_once()` cycles in `SHADOW_DRY_RUN` mode
- Uses live `ccxt` data + real 1h/4h OHLCV features
- Verifies real non-zero ATR / momentum features
- Verifies clean `RISK_OFF_CHOP` rationale consistency
- Verifies Kill-Switch auto-halt behavior
- Saves `reports/phase18/PHASE18_SMOKE_STATUS.json`

**Result**: PASS — all checks verified
- 1h momentum: -942.96 bps (non-zero)
- 14-bar ATR: 10934.27 bps (positive)
- 4h trend: sideways
- Rationale bug fixed: True
- Kill-switch verified: True
- Cycles run: 2

### Behavioral Tests (`tests/test_phase18_autopilot.py`)
- 18 test categories covering:
  - `RISK_OFF_CHOP` rationale bug fix
  - `fetch_recent_ohlcv` + ATR/momentum calculation & local fallback
  - `HarnessAutopilotLoop` start/stop/run_once, SL/TP exit management, Kill-Switch blocking
  - Desktop `/api/autopilot/*` routes returning HTTP 200

### Full pytest
- Confirmed 0 failures (all Phase 18 tests pass)

## Launch Instructions
1. **Double-click** `LAUNCH_YADUVEER_OS.bat` at the repository root
2. The batch file starts `python desktop/launcher.py --headless` in the background
3. The Desktop UI opens at `http://127.0.0.1:8765`
4. Navigate to the "Auto-Pilot Harness" view via the sidebar
5. Click **Start Auto-Pilot** to begin continuous autonomous trading
6. Click **Stop Auto-Pilot** to halt
7. Click **Run Single Cycle** for one evaluation tick
8. Monitor live cycle count, positions, PnL, and the decision feed

## Report
- `reports/phase18/PHASE18_REPORT.md` — full documentation (this file)
- `reports/phase18/PHASE18_SMOKE_STATUS.json` — smoke test summary