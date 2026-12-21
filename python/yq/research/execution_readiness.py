"""Future Live Execution Readiness Architecture (Phase 4 — STRICTLY LOCKED).

Defines contracts, order state machine, idempotent client order IDs, precision/lot
validation, rate-limit budget tracking, reconciliation models and readiness checks.

LIVE_AUTHORIZED IS UNREACHABLE IN PHASE 4. No exchange keys are read and no live
orders can be transmitted.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

from .contracts import ExecutionMode

VALID_ORDER_STATES = (
    "NEW", "PENDING_SUBMIT", "SUBMITTED", "PARTIALLY_FILLED",
    "FILLED", "CANCEL_PENDING", "CANCELLED", "REJECTED", "EXPIRED", "UNKNOWN_RECONCILE",
)

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "NEW": frozenset({"PENDING_SUBMIT", "REJECTED", "CANCELLED"}),
    "PENDING_SUBMIT": frozenset({"SUBMITTED", "REJECTED", "UNKNOWN_RECONCILE"}),
    "SUBMITTED": frozenset({"PARTIALLY_FILLED", "FILLED", "CANCEL_PENDING", "CANCELLED", "REJECTED", "EXPIRED", "UNKNOWN_RECONCILE"}),
    "PARTIALLY_FILLED": frozenset({"PARTIALLY_FILLED", "FILLED", "CANCEL_PENDING", "CANCELLED", "UNKNOWN_RECONCILE"}),
    "CANCEL_PENDING": frozenset({"CANCELLED", "FILLED", "PARTIALLY_FILLED", "UNKNOWN_RECONCILE"}),
    "UNKNOWN_RECONCILE": frozenset({"SUBMITTED", "PARTIALLY_FILLED", "FILLED", "CANCELLED", "REJECTED", "EXPIRED"}),
    "FILLED": frozenset(),
    "CANCELLED": frozenset(),
    "REJECTED": frozenset(),
    "EXPIRED": frozenset(),
}


def make_client_order_id(strategy_id: str, symbol: str, side: str, bar_ts_ms: int, attempt: int = 1) -> str:
    """Deterministic idempotent client order ID (<=36 chars, Binance-safe alphanumeric + '-')."""
    raw = f"{strategy_id}|{symbol.upper()}|{side.upper()}|{int(bar_ts_ms)}|{int(attempt)}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"yq-{symbol.upper()[:8]}-{digest}"


@dataclass
class OrderRecord:
    client_order_id: str
    symbol: str
    side: str
    qty: float
    price: float | None = None
    state: str = "NEW"
    filled_qty: float = 0.0
    avg_fill_price: float | None = None
    history: list[str] = field(default_factory=lambda: ["NEW"])

    def transition(self, next_state: str) -> None:
        if next_state not in ALLOWED_TRANSITIONS.get(self.state, frozenset()):
            raise ValueError(f"Illegal order state transition: {self.state} -> {next_state}")
        self.state = next_state
        self.history.append(next_state)


def validate_exchange_precision(
    qty: float,
    price: float,
    *,
    step_size: float = 0.001,
    tick_size: float = 0.1,
    min_notional: float = 5.0,
) -> dict[str, Any]:
    """Validate and round order qty/price to exchange stepSize, tickSize and minNotional."""
    if qty <= 0 or price <= 0 or step_size <= 0 or tick_size <= 0:
        return {"ok": False, "reason": "INVALID_POSITIVE_INPUT"}
    rq = math.floor(qty / step_size + 1e-12) * step_size
    rp = round(round(price / tick_size) * tick_size, 10)
    notional = rq * rp
    if rq <= 0:
        return {"ok": False, "reason": "QTY_BELOW_STEP_SIZE"}
    if notional < min_notional:
        return {"ok": False, "reason": "BELOW_MIN_NOTIONAL", "notional": round(notional, 6)}
    return {"ok": True, "qty": round(rq, 10), "price": rp, "notional": round(notional, 6)}


def reconcile_positions(local_positions: dict[str, float], exchange_positions: dict[str, float],
                        *, tol: float = 1e-6) -> dict[str, Any]:
    """Compare local vs exchange signed quantities; any mismatch halts further entries."""
    syms = sorted(set(local_positions) | set(exchange_positions))
    mismatches: list[dict[str, Any]] = []
    for s in syms:
        loc = float(local_positions.get(s, 0.0))
        ex = float(exchange_positions.get(s, 0.0))
        if abs(loc - ex) > tol:
            mismatches.append({"symbol": s, "local": loc, "exchange": ex, "diff": round(loc - ex, 8)})
    return {"ok": len(mismatches) == 0, "mismatches": mismatches, "action": "OK" if not mismatches else "HALT_AND_RECONCILE"}


def readiness_assessment(phase3_status: dict[str, Any] | None = None) -> dict[str, Any]:
    """Honest Phase 4 readiness report for future live execution (NEVER enables live)."""
    checks = [
        {"item": "Deterministic Risk Engine independent veto", "status": "PASS", "blocking": True},
        {"item": "Idempotent client order ID + state machine contract", "status": "PASS_CONTRACT_ONLY", "blocking": False},
        {"item": "Binance USD-M live WS + L2 reconstruction + DQ gate", "status": "PASS_SINGLE_VENUE", "blocking": False},
        {"item": "Forced live disconnect drill", "status": "OPEN", "blocking": True},
        {"item": "Multi-hour soak test (24h+)", "status": "OPEN", "blocking": True},
        {"item": "Queue delay p95 < 100 ms (Phase 3 measured ~736 ms burst)", "status": "OPEN", "blocking": True},
        {"item": "Clock uncertainty < 20 ms (Phase 3 measured ~98 ms)", "status": "OPEN", "blocking": True},
        {"item": "Storage write latency samples >= 100 in DQ", "status": "OPEN", "blocking": False},
        {"item": "Desktop UI visual inspection", "status": "OPEN", "blocking": False},
        {"item": "Positive OOS net expectancy across regimes & symbols", "status": "OPEN", "blocking": True},
        {"item": "L3 individual order / queue data (current: aggregated L2)", "status": "NOT_AVAILABLE_PUBLIC", "blocking": False},
        {"item": "Testnet full order/cancel/fill reconciliation run", "status": "OPEN", "blocking": True},
        {"item": "Multi-venue redundancy (Bybit/OKX live WS)", "status": "OPEN", "blocking": False},
        {"item": "Separate restricted API key permissions + human sign-off", "status": "LOCKED", "blocking": True},
    ]
    open_blockers = [c["item"] for c in checks if c["blocking"] and not c["status"].startswith("PASS")]
    return {
        "mode": ExecutionMode.LIVE_LOCKED.value,
        "live_authorized_reachable": False,
        "ready_for_live": False,
        "open_blockers": len(open_blockers),
        "blockers": open_blockers,
        "checks": checks,
        "modes_defined": [m.value for m in ExecutionMode],
        "note": "LIVE_AUTHORIZED is hard-blocked in Phase 4. All listed blockers must pass before any future live validation.",
    }
