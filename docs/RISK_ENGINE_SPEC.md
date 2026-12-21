# RISK ENGINE SPEC

Status: Phase 0 specification. Implementation: Phase 13-14. The Risk Engine is a
mandatory, deterministic module independent of every AI agent and strategy.

## 1. Authority and principles

- Final veto: only the Risk Engine approves, reduces or rejects a trade proposal.
- No LLM, strategy agent, UI shortcut or config toggle inside an agent can bypass risk rules.
- Fail-closed: missing required input, stale data, uncertain state -> REJECT / NO NEW RISK.
- No martingale, no averaging down by default, no automatic leverage increase to recover
  losses, no forced trades to meet a challenge deadline.
- Leverage is a margin parameter, never an edge. All sizing is derived from risk budget
  and stop distance.
- Live trading is disabled by default and requires explicit human approval plus all gates.

## 2. Inputs

- `Decision` from Signal Council (side, symbol, venue, confidence, size hint, invalidation).
- `PortfolioState` (open positions, margin used, exposure per symbol/venue/side, correlation groups).
- `MarketState` (book snapshot or BBO, tick size, lot size, min notional, leverage limits, margin tiers).
- `AccountState` (equity, available margin, unrealized PnL, daily realized PnL; paper or live source).
- `DataQualityState` (feed status, book validity, last event age, clock offset, overflow flags).
- `ExchangeState` (trading status, maintenance, reconcile status, open order count).
- `CostModel` (maker/taker fees, spread, slippage estimate, funding estimate, conversion costs).

## 3. Position sizing (QF-069)

1. `risk_amount = equity * risk_per_trade_pct` (hard cap, e.g. default 0.5% paper, 0.25% small live).
2. `stop_distance = |entry_px - stop_px|` in quote currency; must be > 0 and > spread.
3. `raw_qty = risk_amount / stop_distance`.
4. Apply all caps and take the minimum:
   - notional cap: `qty * entry_px <= max_notional_per_trade` and `<= max_notional_total * share`;
   - leverage cap: notional / equity <= min(strategy leverage, exchange limit, project cap);
   - margin cap: initial margin required + fee buffer <= available margin * safety_factor;
   - liquidation buffer: `|entry_px - est_liq_px| >= L_min * stop_distance` (default L_min = 5)
     and `>= min_liq_distance_pct` of price;
   - daily loss budget: potential loss <= remaining daily loss allowance;
   - duplicate/correlation cap: combined exposure in the same correlation group <= group cap.
5. Round size DOWN to lot size; reject if below min qty or min notional.
6. Add fee-aware check: expected net value after fees/slippage/funding must be > 0.

Every rejected trade records the binding constraint code.

## 4. Hard limits (configurable, stored in SQLite, audit-logged on change)

| Limit | Default proposal | Notes |
|---|---|---|
| Risk per trade | 0.5% paper / 0.25% small live | Never above 1% without explicit design review |
| Max daily loss | 2% of start-of-day equity | Breach -> trading paused for the day |
| Max total drawdown | 10% of peak equity | Breach -> full stop, manual review required |
| Max notional per trade | configurable | |
| Max total notional / leverage | configurable, <= exchange limit | 25x/50x/75x only evaluated as simulations until explicitly approved |
| Max open positions | configurable (e.g. 3) | |
| Max correlated exposure | configurable by group | Groups from rolling correlation + sector/asset class |
| Min liquidation distance | 5x stop distance and >= 2% price (proposal) | Prevents liquidation before stop |
| Max funding cost per expected hold | fraction of expected edge | Reject if funding eats the edge |
| Max spread at entry | bps cap per instrument class | Reject wide-spread entries |
| Staleness thresholds | per stream class (ms) | Exceeded -> veto |
| Max slippage estimate | bps cap | Reject if walk-the-book cost exceeds |
| Min RR after costs | configurable (e.g. 1.2) | |
| Cooldown after loss streak | e.g. 2 consecutive losses -> pause 15 min | Configurable; never increases size |

## 5. Veto conditions (mandatory rejects)

The system must reject a trade if any of these is true:

1. Market data is stale (last book/trade age > threshold, per symbol/stream).
2. Order book sequence invalid, resyncing, crossed, or checksum failed.
3. Required risk data missing (equity, margin tiers, tick/lot size, stop price, costs).
4. Liquidation buffer inadequate (QF-069 check fails).
5. Stop-loss or take-profit cannot be validated (wrong side, too close to market,
   below tick, inside spread, exceeds exchange price band).
6. Exchange state uncertain (reconciliation pending, maintenance, unknown position,
   unacknowledged order, trading status not TRADING).
7. Position, notional, leverage, correlation or daily loss limits exceeded.
8. Expected value after costs <= 0 (fees + spread + slippage + funding estimate).
9. Data quality below threshold for the symbol (queue overflow, parse errors, clock drift above limit).
10. Kill switch active, daily loss halt active, or drawdown halt active.
11. Instrument not in the approved allowlist, or strategy not approved for the current regime/mode.
12. Duplicate order detected (same idempotency key or an active order with same intent).
13. Account mode mismatch (paper decision in live mode or live decision in paper mode without switch flag).
14. Live mode without a valid, fresh human approval token.

## 6. Liquidation simulation

- Compute estimated liquidation price from exchange margin tiers, leverage, fees and
  position side (venue-specific formula in adapter, unit-tested with exchange examples).
- Stress check: worst expected adverse move within `N` bars or `k * ATR` must not reach
  liquidation before stop. If it can, reject or reduce size.
- For high-leverage research scenarios (25x/50x/75x), the Challenge Tracker must show
  liquidation probability and stop-out distance before the scenario is allowed.

## 7. Order state machine

```
CREATED -> VALIDATED -> SUBMITTED -> ACKNOWLEDGED -> PARTIALLY_FILLED -> FILLED
                  |            |              |                |
                  v            v              v                v
               REJECTED    SUBMIT_FAILED   CANCEL_PENDING   CANCELED
                                                               ^
                      any state with unknown exchange reply -> UNKNOWN -> RECONCILE
```

Rules:
- Each order has a unique client order ID (idempotency key). Retries reuse the same ID.
- `PENDING` states must reconcile against exchange order status/user stream before
  any resubmission.
- Any state `UNKNOWN` blocks new orders on that symbol until resolved.
- Terminal states are immutable; corrections are new events.
- SL/TP orders are attached or placed immediately per venue capability and verified
  by reconciliation.

## 8. Duplicate-order protection

- Client order ID registry in SQLite with unique constraint.
- In-flight intent lock per (symbol, side, strategy).
- Minimum re-submit interval and max order rate per symbol.
- On timeout: query exchange by client order ID; never blind resubmit.

## 9. Kill switch and emergency stop

- UI button (always visible in Command Center) + hotkey + CLI flag + file-based trigger.
- Action: block all new orders; cancel working orders (live mode, if approved); flatten
  positions only on explicit second confirmation; set mode to PAUSED; write audit event.
- Kill switch state persists across restart until manually cleared with confirmation.
- Health watchdog: if risk engine or data plane stops responding, execution fail-closed.

## 10. Exchange reconciliation (with agent 31)

- On startup, reconnect, after any unknown state, and periodically:
  fetch open orders, positions, balances; compare with local state.
- Mismatch -> trading paused for affected symbols/account; report difference; no auto-fix
  for positions without explicit rule.
- Record reconciliation reports with timestamps and hashes.

## 11. Live-trading approval gate (Phase 19)

Live mode requires all of:
1. Phase 15 backtests, replay and cost model reports signed off.
2. Phase 17 paper trading results over a sufficient sample with honest metrics.
3. Shadow-mode agreement report.
4. Kill switch and reconciliation tests passed.
5. Secrets stored in Windows credential storage; API key permissions verified (trade-only,
   no withdrawal; IP allowlist where available).
6. Human approval recorded in `DECISIONS.md` and the audit log with date and scope
   (venue, symbols, max size, expiry of approval).
7. Size cap for first live validation (e.g. tiny fixed notional) and a review date.

## 12. Audit requirements

Log every: decision, risk verdict + reason codes, limit state, order state transition,
fill, fee, funding payment, config change, mode change, kill switch event, approval.
Logs are append-only in SQLite (and exportable), include UTC timestamp and schema version.
Never log secrets or full API keys.

## Phase 4 additions (`python/yq/risk.py`)
Backward-compatible fail-closed gates added without weakening existing limits:
- `LIVE_AUTHORIZED_FORBIDDEN` (`LIVE_AUTHORIZED` hard-blocked)
- `MANUAL_TRADING_LOCK`, `EXCHANGE_UNAVAILABLE`, `ORDER_BOOK_INVALID`, `INVALID_DRAWDOWN`
- `SLIPPAGE_TOO_HIGH` (`max_slippage_bps`), `FUNDING_RATE_EXTREME` (`max_funding_rate_bps`)
- `MAX_ACCOUNT_LEVERAGE` (`max_account_leverage`), `MAX_CORRELATED_EXPOSURE` (`max_correlated_exposure_pct`)
Details: `docs/PORTFOLIO_RISK_SPEC.md`.

## Phase 5 additions (reliability inputs, no gate weakened)
- The deterministic Risk Engine stays independent of LLMs and strategy agents and keeps the
  final veto. Phase 5 adds **inputs**, not bypasses:
  - `evaluate_data_quality_gate()` returns `ALLOW` only for `HEALTHY` status with a `VALID` book
    and fresh required sources; `ABSTAIN`/`NO_TRADE` otherwise. Blocked features are listed, never
    zero-filled.
  - Reliability blockers (`UNHEALTHY` connection, data quality, book, storage or clock) are
    visible at `/api/reliability`; a non-`HEALTHY` feed continues to add `DATA_QUALITY_GATE` and
    `STREAM_<status>` to the council rationale.
  - No new order route, no hidden override, no environment shortcut. `LIVE_AUTHORIZED` remains
    unreachable and `live_locked` stays `true`.
- Reliability health is not a risk approval: a `HEALTHY` infrastructure report does not authorize
  a trade and does not imply an edge.
