# Phase 25 — UI Polish, Functional Bug Fixes, Honest Challenge Presets & Launcher Bind-Race Fix

Status: **COMPLETE**
Safety: Default mode `SHADOW_DRY_RUN`; `LIVE_AUTHORIZED = UNREACHABLE` preserved; 2-step `LIVE_ARMED` guard and kill-switch untouched; `config/local_secrets.json` gitignored and untracked; no L3 data claims; no guaranteed-profit promises.

## Fixes Delivered

1. **Dark-Theme Visual Polish (`desktop/styles.css`, `desktop/index.html`)**
   - Styled `input[type="password"]`, `url`, `email`, `search`, and `textarea` for the dark theme (fixes all 11 harsh white password inputs in `LLM Trading Brain`).
   - Compacted `.p16-banner` onto a single row (`Kill-Switch` no longer wraps) and styled `LIVE_AUTHORIZED: UNREACHABLE` as a calm amber safety lock badge.
   - Balanced `#dash-kpis` into a 4×2 grid (eliminated orphan KPI tile) and tuned `.kpi-grid` / `.small table` padding (`#dash-trades`) to reduce horizontal clipping and ellipsis truncation.
   - Aligned `Start Auto-Pilot`, `Stop Auto-Pilot`, and `Run Single Cycle` onto one clean row (`.ap-controls`).
   - Unified sidebar icons (replaced mixed emojis with crisp monochrome symbols), synced `<h1>` to `LLM Trading Brain`, removed hardcoded `"145.5k events"` HTML fallback, and updated footer version to `v1.0 · Phase 25`.

2. **Functional JS Bug Fixes (`desktop/app.js`)**
   - **Market Terminal timeout & fallback:** Added `AbortController` timeout (`25s` default, `18s` for `/api/market`) to `api()`, automatic fallback to cached `/api/analysis?symbol=...`, and guaranteed `finally` unlock of `Refresh`.
   - **Challenge Math Lab presets:** Replaced the misleading `risk_frac: 100, rr: 3.0` preset (`$2.56T` median) with exact `challenge_analyzer.run_standard_scenarios()` presets (`₹1k → $1M @40x (Realistic Liq)` -> `0.00%` hit / `100.00%` ruin / `NEGATIVE_EXPECTANCY_HOSTILE`; plus `Optimistic Stop` -> `0.00%` hit / `$9,601.77` median). Added `Avg Win %`, `Avg Loss %`, and `Funding/8h bps` inputs.
   - **Raw data formatting:** Added `fmtEpoch()` for human-readable `HH:MM:SS (age)` timestamps in Auto-Pilot & Harness History, and `fmtBasis()` to render clean `bin/byb +5.58 bps` strings instead of raw `JSON.stringify` output.
   - **Live WS banner telemetry:** Updated `updatePhase16Banner()` to read live `S.reliability` / `S.state.stream` metrics instead of stale Phase 14.7 `ws_health` snapshots, and explicitly labeled the Phase 14.7 leaderboard note as `Phase 14.7 2m WS baseline`.
   - **Auto-Pilot button states:** Disabled `Start Auto-Pilot` when running and `Stop Auto-Pilot` when stopped.

3. **Launcher Bind-Race Guard (`desktop/launcher.py`)**
   - Updated `wait_health()` to require `thread.is_alive()` and `server.started == True` before trusting `/api/health`, preventing a second launcher instance from hijacking another process already listening on the same port.
   - Applied the `_has_live_daemon_threads()` clean-exit guard consistently across `--browser` and native-window exit paths as well.

4. **Tests (`tests/test_phase25_ui_fixes.py`)**
   - Covers dark password CSS, monochrome icons, no hardcoded `145.5k` / `ws_health` in banner, `AbortController` + cached fallback, `fmtEpoch` / `fmtBasis`, honest Challenge preset outputs (`0.0%` hit / `100.0%` ruin), and `wait_health()` bind-race guard.

## Verification

- `node --check desktop/app.js`: exit `0`
- Targeted Phase 23–25 `pytest` (`test_phase25_ui_fixes.py`, `test_phase24_api_ui.py`, `test_phase24_challenge_math.py`, `test_phase23_native_desktop.py`): **39 passed, 0 failed**
- Live Browser QA (`http://127.0.0.1:8765`, 1280×800):
  - All 14 navigation views loaded with **0 JS console errors** and **0 HTTP 4xx/5xx errors**.
  - Visually verified dark password inputs, single-row top banner, single-row Auto-Pilot controls, 4×2 KPI grid, Market Terminal chart & Refresh unlock via cached fallback (`18s` timeout guard), Challenge Lab honest presets (`0.00%` hit / `100.00%` ruin realistic; `$9,601.77` median optimistic), and formatted `last_tick` (`11:49:29 (2m ago)`).
- Follow-up after Browser QA: replaced stale `ws_health` banner read with live `S.reliability` / `S.state.stream`, cleaned `_vs_` in `fmtBasis()`, and tightened `#dash-trades` table padding; unit-tested green.
