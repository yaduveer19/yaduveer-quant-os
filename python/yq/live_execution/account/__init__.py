"""Live Account and Portfolio Reconciliation.

The exchange is the source of truth for actual account state.
Local records are reconciled against exchange records.
On mismatch: ACCOUNT_RECONCILIATION_REQUIRED; block new order submission.

Separate records for:
1. Virtual mission balances (Phase 12)
2. Paper trading balances
3. Actual exchange balances
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import LIVE_AUTHORIZED


@dataclass
class AccountBalance:
    """Account balance snapshot from exchange."""
    exchange: str
    asset: str = "USDT"
    wallet_balance: float = 0.0
    available_balance: float = 0.0
    margin_balance: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    initial_margin: float = 0.0
    maintenance_margin: float = 0.0
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange,
            "asset": self.asset,
            "wallet_balance": self.wallet_balance,
            "available_balance": self.available_balance,
            "margin_balance": self.margin_balance,
            "unrealized_pnl": self.unrealized_pnl,
            "realized_pnl": self.realized_pnl,
            "initial_margin": self.initial_margin,
            "maintenance_margin": self.maintenance_margin,
            "timestamp_ms": self.timestamp_ms,
        }


@dataclass
class Position:
    """Position snapshot from exchange."""
    exchange: str
    symbol: str
    side: str = "FLAT"
    qty: float = 0.0
    entry_price: float = 0.0
    mark_price: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    leverage: float = 1.0
    liquidation_price: Optional[float] = None
    margin_type: str = "CROSS"
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange,
            "symbol": self.symbol,
            "side": self.side,
            "qty": self.qty,
            "entry_price": self.entry_price,
            "mark_price": self.mark_price,
            "unrealized_pnl": self.unrealized_pnl,
            "realized_pnl": self.realized_pnl,
            "leverage": self.leverage,
            "liquidation_price": self.liquidation_price,
            "margin_type": self.margin_type,
            "timestamp_ms": self.timestamp_ms,
        }


@dataclass
class ReconciliationResult:
    """Result of account reconciliation."""
    ok: bool
    discrepancies: list = field(default_factory=list)
    action: str = "OK"
    timestamp_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "discrepancies": self.discrepancies,
            "action": self.action,
            "timestamp_ms": self.timestamp_ms,
        }


class AccountManager:
    """Manages account synchronization and reconciliation."""

    def __init__(self):
        self._balances: dict[str, AccountBalance] = {}  # exchange -> balance
        self._positions: dict[str, list[Position]] = {}  # exchange -> positions
        self._open_orders: dict[str, list[dict]] = {}  # exchange -> orders
        self._trade_history: dict[str, list[dict]] = {}
        self._funding_history: dict[str, list[dict]] = {}
        self._reconciliation_required = False
        self._last_sync_ms: dict[str, int] = {}
        self._local_positions: dict[str, dict[str, float]] = {}  # exchange -> {symbol: qty}

    def sync_balance(self, exchange: str, balance: AccountBalance) -> None:
        """Sync balance from exchange."""
        self._balances[exchange] = balance
        self._last_sync_ms[exchange] = int(time.time() * 1000)

    def sync_positions(self, exchange: str, positions: list[Position]) -> None:
        """Sync positions from exchange."""
        self._positions[exchange] = positions
        self._last_sync_ms[exchange] = int(time.time() * 1000)

    def sync_open_orders(self, exchange: str, orders: list[dict]) -> None:
        """Sync open orders from exchange."""
        self._open_orders[exchange] = orders
        self._last_sync_ms[exchange] = int(time.time() * 1000)

    def get_balance(self, exchange: str) -> Optional[AccountBalance]:
        return self._balances.get(exchange)

    def get_positions(self, exchange: str) -> list[Position]:
        return self._positions.get(exchange, [])

    def get_open_orders(self, exchange: str) -> list[dict]:
        return self._open_orders.get(exchange, [])

    def get_all_balances(self) -> dict[str, AccountBalance]:
        return dict(self._balances)

    def get_all_positions(self) -> dict[str, list[Position]]:
        return dict(self._positions)

    def reconcile_positions(self, exchange: str, local_positions: dict[str, float]) -> ReconciliationResult:
        """Reconcile local positions against exchange positions.

        Exchange is source of truth. On mismatch: ACCOUNT_RECONCILIATION_REQUIRED.
        """
        exchange_positions = {}
        for pos in self.get_positions(exchange):
            exchange_positions[pos.symbol] = pos.qty if pos.side in ("LONG", "BUY") else -pos.qty

        mismatches = []
        all_symbols = set(local_positions.keys()) | set(exchange_positions.keys())
        for sym in all_symbols:
            local_qty = local_positions.get(sym, 0.0)
            ex_qty = exchange_positions.get(sym, 0.0)
            if abs(local_qty - ex_qty) > 1e-9:
                mismatches.append({
                    "symbol": sym,
                    "local": local_qty,
                    "exchange": ex_qty,
                    "diff": round(local_qty - ex_qty, 8),
                })

        if mismatches:
            self._reconciliation_required = True
            return ReconciliationResult(
                ok=False,
                discrepancies=mismatches,
                action="ACCOUNT_RECONCILIATION_REQUIRED",
            )
        return ReconciliationResult(ok=True, discrepancies=[], action="OK")

    def reconcile_balance(self, exchange: str, local_balance: float) -> ReconciliationResult:
        """Reconcile local balance against exchange balance."""
        ex_balance = self._balances.get(exchange)
        if ex_balance is None:
            return ReconciliationResult(ok=False, discrepancies=[{"reason": "NO_EXCHANGE_BALANCE"}], action="ACCOUNT_RECONCILIATION_REQUIRED")

        if abs(local_balance - ex_balance.available_balance) > 1e-6:
            self._reconciliation_required = True
            return ReconciliationResult(
                ok=False,
                discrepancies=[{
                    "field": "available_balance",
                    "local": local_balance,
                    "exchange": ex_balance.available_balance,
                    "diff": round(local_balance - ex_balance.available_balance, 8),
                }],
                action="ACCOUNT_RECONCILIATION_REQUIRED",
            )
        return ReconciliationResult(ok=True, discrepancies=[], action="OK")

    def is_reconciliation_required(self) -> bool:
        return self._reconciliation_required

    def clear_reconciliation_flag(self) -> None:
        self._reconciliation_required = False

    def get_last_sync_ms(self, exchange: str) -> Optional[int]:
        return self._last_sync_ms.get(exchange)

    def get_status(self) -> dict:
        return {
            "exchanges_synced": list(self._balances.keys()),
            "balance_count": len(self._balances),
            "position_count": sum(len(v) for v in self._positions.values()),
            "open_orders_count": sum(len(v) for v in self._open_orders.values()),
            "reconciliation_required": self._reconciliation_required,
            "last_sync_ms": self._last_sync_ms,
            "live_authorized": LIVE_AUTHORIZED,
        }

    def get_combined_summary(self) -> dict:
        """Summary distinguishing virtual mission, paper, and real balances."""
        return {
            "virtual_mission_balances": "SEPARATE (Phase 12 mission_engine)",
            "paper_balances": "SEPARATE (paper_autopilot / paper.py)",
            "real_exchange_balances": {ex: b.to_dict() for ex, b in self._balances.items()},
            "note": "These three balance types are never mixed.",
            "live_authorized": LIVE_AUTHORIZED,
        }
