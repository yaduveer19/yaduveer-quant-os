# LIVE EXECUTION READINESS SPECIFICATION (Phase 4 — STRICTLY LOCKED)

Module: `python/yq/research/execution_readiness.py`.

## Operational modes
1. `HISTORICAL` — offline bars/events, not live.
2. `REPLAY` — recorded stream replay, labelled `REPLAY - NOT LIVE`.
3. `PAPER` — simulated account on live public data, default mode.
4. `TESTNET` — reserved future sandbox mode.
5. `LIVE_LOCKED` — hard-disabled safe state.
6. `LIVE_AUTHORIZED` — **UNREACHABLE IN PHASE 4** (`assert_mode_allowed` raises `PermissionError`; Risk Engine rejects `LIVE_AUTHORIZED_FORBIDDEN`).

## Prepared architecture contracts
- **Order State Machine (`OrderRecord`):** explicit allowed transitions across `NEW`,
  `PENDING_SUBMIT`, `SUBMITTED`, `PARTIALLY_FILLED`, `FILLED`, `CANCEL_PENDING`,
  `CANCELLED`, `REJECTED`, `EXPIRED`, `UNKNOWN_RECONCILE`; illegal transitions raise `ValueError`.
- **Idempotency (`make_client_order_id`):** deterministic SHA-256 client order ID `<= 36` chars.
- **Exchange precision (`validate_exchange_precision`):** rounds to `step_size` / `tick_size`
  and enforces `min_notional`.
- **Position reconciliation (`reconcile_positions`):** flags any local vs exchange mismatch
  with `HALT_AND_RECONCILE`.

## Carried-forward Phase 3 limitations (NOT silently marked resolved)
- Forced live disconnect drill: **OPEN** (blocking)
- Multi-hour soak test (24h+): **OPEN** (blocking)
- Queue delay p95 < 100 ms (Phase 3 burst measured ~736 ms): **OPEN** (blocking)
- Clock uncertainty < 20 ms (Phase 3 measured ~98 ms): **OPEN** (blocking)
- Storage write latency samples >= 100 in DQ: **OPEN**
- Desktop UI visual inspection: **OPEN**
- Positive OOS net expectancy across regimes & symbols: **OPEN** (blocking)
- L3 order-by-order queue data: **NOT_AVAILABLE_PUBLIC** (aggregated L2 only)
- Testnet full order/cancel/fill reconciliation run: **OPEN** (blocking)
- Multi-venue WS redundancy (Bybit/OKX): **OPEN**
- Separate restricted API key permissions + explicit human sign-off: **LOCKED** (blocking)

No secrets or exchange credentials exist in source code, config, logs, or reports.
