# Phase 24 — Top-15 Universe, Quant Signals v2, Sentiment Guard, Challenge Analyzer & Clean-Room Tools

Status: **COMPLETE**
Safety: Default mode `SHADOW_DRY_RUN`; `LIVE_AUTHORIZED = UNREACHABLE` in research/signal modules; 2-step `LIVE_ARMED` guard and kill-switch preserved; `config/local_secrets.json` remains gitignored and untracked; no L3 data claims (all public feeds labeled `L1` or `L2_AGGREGATED`).

## Deliverables

1. **Top-15 Universe & Free L1/L2 Reference Venues**
   - `config/top15_universe.json` (15 liquid crypto perpetual pairs: 6 default-enabled + 9 tier-2 optional; venue symbol hints for Binance, Bybit, Hyperliquid, Delta Exchange India, Coinbase Exchange, Deribit, Kraken Futures; `l3_available: false`)
   - `python/yq/data/world_data_hub.py` (`load_top15_universe`, `fetch_coinbase_l2_data`, `fetch_deribit_data`, `fetch_kraken_futures_data`, `fetch_reference_venues_data`, `build_top15_reference_snapshot`, `VENUE_DATA_LEVELS`; backward-compatible with Binance/Bybit/Hyperliquid/Delta India)
   - `scripts/phase24_data_probe.py` (dry-run by default; opt-in `--live`)
   - `tests/test_phase24_world_data.py`

2. **Microstructure Signal Engine v2 (Rank #1–#4, Zero Look-Ahead)**
   - `python/yq/research/quant_signals_v2.py`
     - Rank 1: Multi-level OFI (Cont, Kukanov & Stoikov 2014) + causal rolling z-score + Trade Imbalance (Lee-Ready 1991 fallback)
     - Rank 2: Stoikov (2018) L1 microprice/queue imbalance + L2 depth-weighted microprice
     - Rank 3: Realized-only Liquidation Cascade detector (`CONTINUATION` / `POST_CASCADE_RECLAIM`; modeled heatmaps rejected/labeled `NON_REALIZED`)
     - Rank 4: Cross-venue Lead-Lag with clock-skew guard and two-leg taker fee hurdle
     - Strict `t -> t+1` net-of-fee evaluator (default Hyperliquid Tier-0: 4.5 bps taker / 1.5 bps maker, slippage, funding drag, 2x cost stress test)
   - `tests/test_phase24_signals_v2.py`

3. **High-Leverage Challenge & Risk-of-Ruin Analyzer**
   - `python/yq/quant_math/challenge_analyzer.py` (`analyze_challenge`, `simulate_challenge_monte_carlo`, `run_standard_scenarios`)
   - Closed-form compounding, liquidation buffer (`1/L - m`), fee drag (`2 * fee * L`), break-even win rate after fees, Kelly / quarter-Kelly, seeded Monte Carlo with liquidation absorption, and honest feasibility verdicts (never guarantees profit)
   - `tests/test_phase24_challenge_math.py`

4. **Sentiment-Reversal Auto-Exit Guard, Dynamic ATR SL/TP & Clean-Room Agent Tools**
   - `python/yq/harness/sentiment_guard.py` (`evaluate_position_health` -> `HOLD` / `TIGHTEN_SL` / `EMERGENCY_EXIT`, monotonic SL tightening, `compute_dynamic_atr_sl_tp`, `SENTIMENT_REVERSAL_EXIT`)
   - `python/yq/harness/clean_room_tools.py` (sandboxed read-only tool registry: `list_repo_files`, `read_repo_file_safe`, `repo_health_summary`, blocked `propose_file_patch` with `approval_required=True`; strictly blocks `..`, `.git`, `.env`, `config/local_secrets.json`, keys/certs; redacts secrets; no shell execution)
   - `python/yq/harness/autopilot_loop.py` (`load_autopilot_universe`, integrated guard + dynamic ATR SL/TP + `CRITIC_VETO` entry skip; `SHADOW_DRY_RUN` default preserved)
   - `tests/test_phase24_autopilot_guard.py`

5. **Additive FastAPI Routes & Desktop OS UI Panels**
   - `python/yq/api.py`: `GET /api/world/top15`, `GET /api/signals/v2/catalog`, `GET /api/challenge/scenarios`, `POST /api/challenge/analyze`, `GET /api/harness/tools`, `POST /api/harness/tools/run` (HTTP 403 on blocked tools/secrets/traversal)
   - `desktop/index.html` & `desktop/app.js`: Challenge Math Lab (`#view-arena`), Top 15 Multi-Venue L1/L2 Matrix & Signal Engine v2 Catalog (`#view-world`), Clean-Room Agent Tools (`#view-harness`)
   - `tests/test_phase24_api_ui.py`

6. **Launcher Clean-Shutdown Fix (`desktop/launcher.py`)**
   - Fixed Python 3.14 interpreter-shutdown stdout/stderr buffer-lock race (`Fatal Python error: _enter_buffered_busy: could not acquire lock for <_io.BufferedWriter name='<stdout>'>`, exit `3221226505`) caused by `QuantOS`'s background `yq-scan-loop` daemon thread logging to stdout during finalization (`service.py:414`).
   - Updated `shutdown_backend()` and `--headless --no-wait` to stop Auto-Pilot, set `server.should_exit = True`, wait up to `5.0s` (`thread.join(timeout=5.0)` with `force_exit` fallback if still alive), stop/join `yq-scan-loop` via `_stop_service_scan_loop(timeout=5.0)`, flush stdout/stderr safely via `_flush_std_streams()`, and guard final exit with `os._exit(0)` only if daemon threads still linger after clean shutdown.

## Verification

- `python scripts/phase24_data_probe.py`: exit `0` (dry-run verified, `l3_available: False`, all 7 venues `L1`/`L2_AGGREGATED`).
- Targeted Phase 23 + Phase 24 pytest (`test_phase23_native_desktop.py`, `test_phase24_api_ui.py`, `test_phase24_autopilot_guard.py`, `test_phase24_challenge_math.py`, `test_phase24_signals_v2.py`, `test_phase24_world_data.py`): **89 passed, 0 failed** (`TARGETED_EXIT=0`, `24s`).
- Independent swarm QA/security audit (`verifier`): **140 passed, 0 failed**, `0` secret leaks, `0` safety violations, `node --check desktop/app.js` exit `0`.
- Full `pytest -q --tb=short`: **1,072 passed, 1 skipped, 0 failed** (`FULL_PYTEST_EXIT=0`, `10m32s`, `1,073` total tests).
- Known Phase 25 follow-ups identified during live Browser QA (non-blocking for Phase 24): `Market Terminal` REST loader stuck on `"loading live public data…"`; `Challenge Math Lab` `1k_40x` UI preset uses `risk_frac: 100` (all-in margin) which inflates median wildly vs `run_standard_scenarios()`; unstyled white `<input type="password">` boxes on dark theme; top-bar/toolbar button wrapping; raw epoch ms / float formatting.
