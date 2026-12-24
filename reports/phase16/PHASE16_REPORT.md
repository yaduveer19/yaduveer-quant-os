# Phase 16 — Binance Futures Testnet Execution Adapter + Desktop OS Wiring

## Summary

Phase 16 delivers a testnet-only execution adapter for Binance USD-M Futures and
wires the local Desktop app to real Phase 14.4–15 telemetry, leaderboards, and
Testnet execution controls. `LIVE_AUTHORIZED` remains `UNREACHABLE`.

## Safety invariants (verified)

- `LIVE_AUTHORIZED = "UNREACHABLE"` (unchanged).
- Testnet adapter hard-blocks any non-testnet base URL (`https://testnet.binancefuture.com`
  only). `LiveExecutionBlockedError` is raised for `fapi.binance.com` or any other host.
- Credentials read ONLY from `BINANCE_TESTNET_API_KEY` / `BINANCE_TESTNET_API_SECRET`.
  When absent, the adapter runs cleanly in `SHADOW_DRY_RUN` mode.
- No keys are hardcoded, printed, or committed.
- All prior `reports/phase14_*` and `reports/phase15/` are untouched.

## Deliverables

- `python/yq/execution/__init__.py`
- `python/yq/execution/binance_testnet.py` — `BinanceFuturesTestnetClient`
  - Strict endpoint allowlist
  - HMAC-SHA256 signed request helper (`timestamp`, `recvWindow`, `signature`)
  - `get_server_time()`, `get_account_summary()`, `get_open_positions()`,
    `place_order(...)`, `cancel_order(...)`, `cancel_all_orders(symbol)`,
    `flatten_all_positions()` (emergency kill-switch)
  - Pre-trade risk guard: canonical 6 symbols, $100 notional cap, max open positions,
    2.0% daily loss circuit breaker, sticky `KILL_SWITCH_ACTIVE` lock
  - JSONL audit log at `data/testnet_audit/orders.jsonl`
- `scripts/phase16_testnet_smoke.py` — public connectivity + shadow dry-run cycle
- Desktop API endpoints in `python/yq/api.py`:
  - `GET /api/system/governance`
  - `GET /api/research/leaderboards`
  - `GET /api/execution/testnet/status`
  - `POST /api/execution/testnet/kill-switch`
  - `POST /api/execution/testnet/dry-run-order`
- `tests/test_phase16_testnet_and_desktop.py` — 15 behavioral tests
- `reports/phase16/TESTNET_SMOKE_STATUS.json`

## Smoke test result

- Testnet ping (`/fapi/v1/time`): OK (serverTime returned)
- BTCUSDT ticker price: OK
- Mainnet block (`fapi.binance.com`): verified (`LiveExecutionBlockedError`)
- SHADOW_DRY_RUN order: FILLED (SIM-1)
- Kill-switch flatten: OK, position zeroed, subsequent orders blocked
- Audit log: 3 entries written
- Mode: `SHADOW_DRY_RUN`
- Errors: none

## Test suite

- New Phase 16 tests: 15 passed
- Full pytest: 875 passed, 1 skipped, 0 failed

## How to launch the Desktop OS

```bash
python desktop/launcher.py
```

The backend binds to `127.0.0.1` only. The UI opens via pywebview or a browser
app window. `LIVE_AUTHORIZED` stays `UNREACHABLE`; trading is paper/testnet only.

## How to enable Testnet execution later

Set environment variables before launching (never commit these):

```bash
set BINANCE_TESTNET_API_KEY=your_testnet_api_key
set BINANCE_TESTNET_API_SECRET=your_testnet_api_secret
```

The adapter will switch from `SHADOW_DRY_RUN` to `TESTNET_READY` automatically.
All orders remain on `https://testnet.binancefuture.com` only.
