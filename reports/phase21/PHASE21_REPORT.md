# Phase 21 Report — v1.0 Polish: Exchange API & Risk Settings UI, 2-Step Live Mode Switch, Release Verification

## Summary

Phase 21 adds the final user-facing controls. The user can configure the LLM provider, Exchange API keys, Risk Limits, and Execution Mode from the Desktop OS UI. The full Desktop OS now boots cleanly end to end.

## What Was Added

### Backend
- `python/yq/execution/exchange_settings.py`
  - Stores exchange keys under `"exchange"` and risk limits under `"risk"` in gitignored `config/local_secrets.json`.
  - Preserves the existing `"llm"` block on every write.
  - Atomic file writes with restrictive permissions.
  - Blank key fields keep the saved key.
  - Defaults: `max_order_notional_usd=100.0`, `max_leverage=5` (hard cap 20), `max_daily_loss_pct=2.0`, `max_open_positions=3`.
  - Bounds validation raises clear errors.
  - `LIVE_ARMED` requires all three: `confirm_phrase == "ARM LIVE TRADING"`, saved Binance Live keys, and an inactive kill-switch.
  - `force_shadow_mode()` reverts the stored mode to `SHADOW_DRY_RUN`.
  - GET payload masks all keys and returns only presence flags (`has_testnet_keys`, `has_live_keys`, `has_bybit_keys`).
  - `test_exchange_connection()`: `SHADOW_DRY_RUN` pings public Binance and Hyperliquid; `BINANCE_TESTNET` and `LIVE_ARMED` read account balance only (no order).
- `python/yq/execution/ccxt_executor.py`
  - Reads stored mode, risk limits, and exchange keys (env overrides still take precedence).
  - `reload_settings()` re-syncs limits/mode/credentials.
  - `LIVE_ARMED` is authorized by `YQ_ALLOW_LIVE_TRADING=1` or the saved 2-step UI arming.
  - `activate_kill_switch()` reverts mode to `SHADOW_DRY_RUN` and persists the safe mode.
- `python/yq/harness/autopilot_loop.py`
  - Engine now reads the active mode/risk/keys from settings and reloads them each cycle.
- `python/yq/api.py`
  - `GET /api/settings/exchange`
  - `POST /api/settings/exchange` (HTTP 400 on failed `LIVE_ARMED` guard or invalid risk bounds)
  - `POST /api/settings/exchange/test`

### Desktop OS UI
- `desktop/index.html` + `desktop/app.js`
  - New **Exchange, Risk & Mode Control** card next to **LLM Brain & Provider Settings** in the LLM Trading Brain view.
  - Mode selector with warning panel and confirmation input (`Type: ARM LIVE TRADING`).
  - Password-masked Binance Testnet, Binance Live, and Bybit key inputs.
  - Save Exchange & Mode, Save Risk Limits, and Test Exchange Connection buttons.
  - **Live System Indicator** badge: active LLM provider/model, active Execution Mode, and playbook `trend_breakout_4h_1d (1d) + Live OFI/Microprice`.

### Release Docs & Tests
- `HOW_TO_RUN_YADUVEER_OS.md` — Windows quick-start guide.
- `scripts/phase21_release_smoke.py` — end-to-end boot smoke test (temp secrets file, real FastAPI app).
- `tests/test_phase21_release_readiness.py` — 20 behavioral tests.

## Verification Results

- `python scripts/phase21_release_smoke.py`: exit 0, `all_checks_passed: true`
  - All 9 Desktop OS routes returned HTTP 200.
  - 2-step `LIVE_ARMED` guard: missing phrase → HTTP 400, wrong phrase → HTTP 400, correct phrase + keys → HTTP 200 (`LIVE_ARMED`).
  - No raw key appeared in any response.
  - Kill-Switch: engine mode `LIVE_ARMED` → `SHADOW_DRY_RUN`, stored mode `SHADOW_DRY_RUN`, order blocked with `KILL_SWITCH_ACTIVE`.
  - Peak RSS: `213.38 MB` (limit 400 MB).
- `python -m pytest tests/test_phase21_release_readiness.py -q`: 20 passed.
- Full `pytest`: **957 passed, 1 skipped, 0 failed** (exit 0).

## Safety Notes

- Default mode stays `SHADOW_DRY_RUN`.
- Secrets stay only in gitignored `config/local_secrets.json` and are masked in all GET/POST responses.
- The smoke test used a temporary secrets file and did not touch the user's real configuration.
- Prior reports `reports/phase14_*` through `reports/phase20/` were not changed.
