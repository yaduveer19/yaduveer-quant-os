"""Order Management System for live trading infrastructure.

Implements a deterministic order lifecycle with:
- Order state machine (CREATED -> VALIDATED -> AWAITING_APPROVAL -> SUBMITTED -> ACKNOWLEDGED -> PARTIALLY_FILLED -> FILLED)
- Alternative states (REJECTED, CANCEL_PENDING, CANCELLED, EXPIRED, UNKNOWN, RECONCILIATION_REQUIRED)
- Tick-size, quantity-step, minimum-notional validation
- Duplicate-order protection and idempotency
- Partial fill handling
- Cancel and replace
- Reconciliation and unknown-state recovery
- Network-timeout handling

All order submission is DISABLED by default (LIVE_AUTHORIZED = UNREACHABLE).
"""
from __future__ import annotations

import hashlib
import math
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from .. import LIVE_AUTHORIZED


class OrderState(str, Enum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    SUBMITTED = "SUBMITTED"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


# Deterministic state transitions
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    OrderState.CREATED.value: {OrderState.VALIDATED.value, OrderState.REJECTED.value},
    OrderState.VALIDATED.value: {OrderState.AWAITING_APPROVAL.value, OrderState.REJECTED.value, OrderState.CANCELLED.value},
    OrderState.AWAITING_APPROVAL.value: {OrderState.SUBMITTED.value, OrderState.REJECTED.value, OrderState.CANCELLED.value, OrderState.EXPIRED.value},
    OrderState.SUBMITTED.value: {OrderState.ACKNOWLEDGED.value, OrderState.REJECTED.value, OrderState.UNKNOWN.value, OrderState.RECONCILIATION_REQUIRED.value},
    OrderState.ACKNOWLEDGED.value: {OrderState.PARTIALLY_FILLED.value, OrderState.FILLED.value, OrderState.CANCEL_PENDING.value, OrderState.CANCELLED.value, OrderState.REJECTED.value, OrderState.EXPIRED.value, OrderState.UNKNOWN.value, OrderState.RECONCILIATION_REQUIRED.value},
    OrderState.PARTIALLY_FILLED.value: {OrderState.PARTIALLY_FILLED.value, OrderState.FILLED.value, OrderState.CANCEL_PENDING.value, OrderState.CANCELLED.value, OrderState.UNKNOWN.value, OrderState.RECONCILIATION_REQUIRED.value},
    OrderState.CANCEL_PENDING.value: {OrderState.CANCELLED.value, OrderState.FILLED.value, OrderState.PARTIALLY_FILLED.value, OrderState.UNKNOWN.value, OrderState.RECONCILIATION_REQUIRED.value},
    OrderState.UNKNOWN.value: {OrderState.SUBMITTED.value, OrderState.ACKNOWLEDGED.value, OrderState.PARTIALLY_FILLED.value, OrderState.FILLED.value, OrderState.CANCELLED.value, OrderState.REJECTED.value, OrderState.EXPIRED.value, OrderState.RECONCILIATION_REQUIRED.value},
    OrderState.RECONCILIATION_REQUIRED.value: {OrderState.SUBMITTED.value, OrderState.ACKNOWLEDGED.value, OrderState.PARTIALLY_FILLED.value, OrderState.FILLED.value, OrderState.CANCELLED.value, OrderState.REJECTED.value, OrderState.EXPIRED.value},
    OrderState.FILLED.value: set(),
    OrderState.CANCELLED.value: set(),
    OrderState.REJECTED.value: set(),
    OrderState.EXPIRED.value: set(),
}


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    POST_ONLY = "POST_ONLY"
    IOC = "IOC"
    FOK = "FOK"
    STOP_MARKET = "STOP_MARKET"
    STOP_LIMIT = "STOP_LIMIT"
    REDUCE_ONLY = "REDUCE_ONLY"
    TAKE_PROFIT = "TAKE_PROFIT"
    STOP_LOSS = "STOP_LOSS"


@dataclass
class Order:
    """Represents a single order in the lifecycle."""
    order_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16].upper())
    client_order_id: str = ""
    exchange: str = ""
    symbol: str = ""
    side: str = ""
    order_type: str = ""
    qty: float = 0.0
    price: Optional[float] = None
    stop_price: Optional[float] = None
    state: str = OrderState.CREATED.value
    filled_qty: float = 0.0
    avg_fill_price: Optional[float] = None
    remaining_qty: float = 0.0
    fee_paid: float = 0.0
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    updated_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    exchange_order_id: Optional[str] = None
    reject_reason: Optional[str] = None
    history: list[str] = field(default_factory=lambda: [OrderState.CREATED.value])
    idempotency_key: str = ""
    approval_id: Optional[str] = None
    approval_expires_ms: Optional[int] = None
    metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.client_order_id:
            self.client_order_id = self._generate_client_order_id()
        if not self.idempotency_key:
            self.idempotency_key = self.client_order_id
        self.remaining_qty = self.qty - self.filled_qty

    def _generate_client_order_id(self) -> str:
        raw = f"{self.exchange}|{self.symbol}|{self.side}|{self.order_type}|{self.qty}|{self.price}|{self.created_ms}"
        digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
        return f"yq-{self.symbol[:8]}-{digest}"

    def transition(self, next_state: str, reason: str = "") -> bool:
        """Transition to next state. Returns True if successful."""
        if next_state not in ALLOWED_TRANSITIONS.get(self.state, set()):
            return False
        self.state = next_state
        self.history.append(next_state)
        self.updated_ms = int(time.time() * 1000)
        if reason:
            self.metadata["last_transition_reason"] = reason
        if next_state == OrderState.FILLED.value:
            self.remaining_qty = 0.0
        else:
            self.remaining_qty = self.qty - self.filled_qty
        return True

    def to_dict(self) -> dict:
        return {
            "order_id": self.order_id,
            "client_order_id": self.client_order_id,
            "exchange": self.exchange,
            "symbol": self.symbol,
            "side": self.side,
            "order_type": self.order_type,
            "qty": self.qty,
            "price": self.price,
            "stop_price": self.stop_price,
            "state": self.state,
            "filled_qty": self.filled_qty,
            "avg_fill_price": self.avg_fill_price,
            "remaining_qty": self.remaining_qty,
            "fee_paid": self.fee_paid,
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
            "exchange_order_id": self.exchange_order_id,
            "reject_reason": self.reject_reason,
            "history": self.history,
            "approval_id": self.approval_id,
            "live_authorized": LIVE_AUTHORIZED,
        }


@dataclass
class OrderValidationResult:
    ok: bool
    reason: str = ""
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "reason": self.reason, "details": self.details}


class OrderValidator:
    """Validates orders against exchange constraints."""

    @staticmethod
    def validate_qty_step(qty: float, step_size: float) -> bool:
        if step_size <= 0:
            return False
        remainder = qty % step_size
        return remainder < 1e-9 or (step_size - remainder) < 1e-9

    @staticmethod
    def validate_tick_size(price: float, tick_size: float) -> bool:
        if tick_size <= 0:
            return False
        remainder = price % tick_size
        return remainder < 1e-9 or (tick_size - remainder) < 1e-9

    @staticmethod
    def validate_min_notional(qty: float, price: float, min_notional: float) -> bool:
        return (qty * price) >= min_notional

    @classmethod
    def validate(cls, order: Order, constraints: dict) -> OrderValidationResult:
        """Validate an order against exchange constraints."""
        step_size = constraints.get("step_size", 0.001)
        tick_size = constraints.get("tick_size", 0.1)
        min_notional = constraints.get("min_notional", 5.0)
        max_qty = constraints.get("max_qty", float("inf"))
        min_qty = constraints.get("min_qty", 0.0)
        max_price = constraints.get("max_price", float("inf"))
        min_price = constraints.get("min_price", 0.0)

        if order.qty <= 0:
            return OrderValidationResult(ok=False, reason="INVALID_QTY", details={"qty": order.qty})
        if order.qty < min_qty:
            return OrderValidationResult(ok=False, reason="QTY_BELOW_MIN", details={"qty": order.qty, "min_qty": min_qty})
        if order.qty > max_qty:
            return OrderValidationResult(ok=False, reason="QTY_ABOVE_MAX", details={"qty": order.qty, "max_qty": max_qty})

        if not cls.validate_qty_step(order.qty, step_size):
            return OrderValidationResult(ok=False, reason="QTY_STEP_VIOLATION", details={"qty": order.qty, "step_size": step_size})

        if order.price is not None:
            if order.price <= 0:
                return OrderValidationResult(ok=False, reason="INVALID_PRICE", details={"price": order.price})
            if order.price < min_price:
                return OrderValidationResult(ok=False, reason="PRICE_BELOW_MIN", details={"price": order.price, "min_price": min_price})
            if order.price > max_price:
                return OrderValidationResult(ok=False, reason="PRICE_ABOVE_MAX", details={"price": order.price, "max_price": max_price})
            if not cls.validate_tick_size(order.price, tick_size):
                return OrderValidationResult(ok=False, reason="TICK_SIZE_VIOLATION", details={"price": order.price, "tick_size": tick_size})
            if not cls.validate_min_notional(order.qty, order.price, min_notional):
                return OrderValidationResult(ok=False, reason="BELOW_MIN_NOTIONAL", details={"notional": order.qty * order.price, "min_notional": min_notional})

        if order.stop_price is not None:
            if order.stop_price <= 0:
                return OrderValidationResult(ok=False, reason="INVALID_STOP_PRICE", details={"stop_price": order.stop_price})

        # Side validation
        if order.side not in (OrderSide.BUY.value, OrderSide.SELL.value):
            return OrderValidationResult(ok=False, reason="INVALID_SIDE", details={"side": order.side})

        # Order type validation
        valid_types = [t.value for t in OrderType]
        if order.order_type not in valid_types:
            return OrderValidationResult(ok=False, reason="INVALID_ORDER_TYPE", details={"order_type": order.order_type})

        # Post-only requires limit price
        if order.order_type == OrderType.POST_ONLY.value and order.price is None:
            return OrderValidationResult(ok=False, reason="POST_ONLY_REQUIRES_PRICE", details={})

        # Stop orders require stop price
        if order.order_type in (OrderType.STOP_MARKET.value, OrderType.STOP_LIMIT.value) and order.stop_price is None:
            return OrderValidationResult(ok=False, reason="STOP_ORDER_REQUIRES_STOP_PRICE", details={})

        # Stop-limit requires both price and stop price
        if order.order_type == OrderType.STOP_LIMIT.value and order.price is None:
            return OrderValidationResult(ok=False, reason="STOP_LIMIT_REQUIRES_PRICE", details={})

        # Reduce-only validation
        if order.order_type == OrderType.REDUCE_ONLY.value:
            if order.price is None and order.order_type != OrderType.MARKET.value:
                pass  # reduce-only market is valid

        return OrderValidationResult(ok=True, reason="VALID", details={"qty": order.qty, "price": order.price})


class OrderManager:
    """Manages order lifecycle, idempotency, and reconciliation."""

    def __init__(self):
        self._orders: dict[str, Order] = {}
        self._client_order_index: dict[str, str] = {}  # client_order_id -> order_id
        self._idempotency_index: dict[str, str] = {}  # idempotency_key -> order_id
        self._submitted_keys: set[str] = set()
        self._duplicate_count = 0
        self._reconciliation_required = False

    def create_order(self, exchange: str, symbol: str, side: str, order_type: str,
                     qty: float, price: Optional[float] = None, stop_price: Optional[float] = None,
                     metadata: Optional[dict] = None) -> Order:
        """Create a new order in CREATED state."""
        order = Order(
            exchange=exchange,
            symbol=symbol.upper(),
            side=side.upper(),
            order_type=order_type.upper(),
            qty=qty,
            price=price,
            stop_price=stop_price,
            metadata=metadata or {},
        )
        self._orders[order.order_id] = order
        self._client_order_index[order.client_order_id] = order.order_id
        return order

    def validate_order(self, order: Order, constraints: dict) -> OrderValidationResult:
        """Validate an order against exchange constraints."""
        result = OrderValidator.validate(order, constraints)
        if result.ok:
            order.transition(OrderState.VALIDATED.value, "validation_passed")
        else:
            order.transition(OrderState.REJECTED.value, result.reason)
            order.reject_reason = result.reason
        return result

    def check_duplicate(self, idempotency_key: str) -> Optional[Order]:
        """Check if an order with this idempotency key already exists."""
        existing_id = self._idempotency_index.get(idempotency_key)
        if existing_id:
            self._duplicate_count += 1
            return self._orders.get(existing_id)
        return None

    def submit_for_approval(self, order: Order, approval_id: str, expires_ms: int) -> bool:
        """Move order to AWAITING_APPROVAL state."""
        if order.state != OrderState.VALIDATED.value:
            return False
        order.approval_id = approval_id
        order.approval_expires_ms = expires_ms
        return order.transition(OrderState.AWAITING_APPROVAL.value, "awaiting_human_approval")

    def mark_submitted(self, order: Order) -> bool:
        """Mark order as submitted (only after approval). Always disabled for real submission."""
        if order.state != OrderState.AWAITING_APPROVAL.value:
            return False
        # Check approval expiry
        if order.approval_expires_ms and int(time.time() * 1000) > order.approval_expires_ms:
            order.transition(OrderState.EXPIRED.value, "approval_expired")
            return False
        # Check duplicate
        dup = self.check_duplicate(order.idempotency_key)
        if dup and dup.order_id != order.order_id:
            order.transition(OrderState.REJECTED.value, "DUPLICATE_ORDER_DETECTED")
            order.reject_reason = "DUPLICATE_ORDER_DETECTED"
            return False
        # Register idempotency
        self._idempotency_index[order.idempotency_key] = order.order_id
        self._submitted_keys.add(order.idempotency_key)
        return order.transition(OrderState.SUBMITTED.value, "submitted_to_exchange")

    def mark_acknowledged(self, order: Order, exchange_order_id: str) -> bool:
        """Mark order as acknowledged by exchange."""
        if order.state != OrderState.SUBMITTED.value:
            return False
        order.exchange_order_id = exchange_order_id
        return order.transition(OrderState.ACKNOWLEDGED.value, "exchange_acknowledged")

    def record_partial_fill(self, order: Order, fill_qty: float, fill_price: float, fee: float = 0.0) -> bool:
        """Record a partial fill."""
        if order.state not in (OrderState.ACKNOWLEDGED.value, OrderState.PARTIALLY_FILLED.value):
            return False
        order.filled_qty += fill_qty
        # Update avg fill price
        if order.avg_fill_price is None:
            order.avg_fill_price = fill_price
        else:
            total_cost = (order.avg_fill_price * (order.filled_qty - fill_qty)) + (fill_price * fill_qty)
            order.avg_fill_price = total_cost / order.filled_qty if order.filled_qty > 0 else fill_price
        order.fee_paid += fee
        order.remaining_qty = order.qty - order.filled_qty

        if order.filled_qty >= order.qty - 1e-9:
            return order.transition(OrderState.FILLED.value, "fully_filled")
        return order.transition(OrderState.PARTIALLY_FILLED.value, "partial_fill")

    def record_fill(self, order: Order, fill_qty: float, fill_price: float, fee: float = 0.0) -> bool:
        """Record a complete fill."""
        return self.record_partial_fill(order, fill_qty, fill_price, fee)

    def request_cancel(self, order: Order) -> bool:
        """Request cancellation of an order."""
        if order.state in (OrderState.FILLED.value, OrderState.CANCELLED.value, OrderState.REJECTED.value):
            return False
        if order.state in (OrderState.ACKNOWLEDGED.value, OrderState.PARTIALLY_FILLED.value):
            return order.transition(OrderState.CANCEL_PENDING.value, "cancel_requested")
        if order.state == OrderState.SUBMITTED.value:
            return order.transition(OrderState.CANCEL_PENDING.value, "cancel_requested")
        return False

    def mark_cancelled(self, order: Order) -> bool:
        """Mark order as cancelled (confirmed by exchange)."""
        if order.state not in (OrderState.CANCEL_PENDING.value, OrderState.SUBMITTED.value, OrderState.ACKNOWLEDGED.value):
            return False
        return order.transition(OrderState.CANCELLED.value, "exchange_confirmed_cancel")

    def mark_rejected(self, order: Order, reason: str) -> bool:
        """Mark order as rejected."""
        if order.state in (OrderState.FILLED.value, OrderState.CANCELLED.value):
            return False
        order.reject_reason = reason
        if order.state == OrderState.CREATED.value:
            return order.transition(OrderState.REJECTED.value, reason)
        # For other states, force to rejected via unknown first if needed
        if order.state in (OrderState.SUBMITTED.value, OrderState.ACKNOWLEDGED.value, OrderState.PARTIALLY_FILLED.value):
            order.transition(OrderState.UNKNOWN.value, "rejected_by_exchange")
        return order.transition(OrderState.REJECTED.value, reason)

    def mark_expired(self, order: Order, reason: str = "expired") -> bool:
        """Mark order as expired."""
        if order.state in (OrderState.FILLED.value, OrderState.CANCELLED.value):
            return False
        return order.transition(OrderState.EXPIRED.value, reason)

    def handle_unknown_state(self, order: Order, reason: str = "unknown_state") -> bool:
        """Handle unknown order state (requires reconciliation)."""
        if order.state in (OrderState.FILLED.value, OrderState.CANCELLED.value, OrderState.REJECTED.value):
            return False
        self._reconciliation_required = True
        return order.transition(OrderState.UNKNOWN.value, reason)

    def require_reconciliation(self, order: Order, reason: str = "reconciliation_required") -> bool:
        """Mark order as requiring reconciliation."""
        self._reconciliation_required = True
        if order.state in (OrderState.FILLED.value, OrderState.CANCELLED.value, OrderState.REJECTED.value, OrderState.EXPIRED.value):
            return False
        return order.transition(OrderState.RECONCILIATION_REQUIRED.value, reason)

    def reconcile_order(self, order: Order, exchange_state: dict) -> dict:
        """Reconcile local order state with exchange state.

        Returns dict with 'matched' bool and 'actions' list.
        """
        actions = []
        ex_state = exchange_state.get("state", "").upper()
        ex_filled = exchange_state.get("filled_qty", 0.0)
        ex_avg_price = exchange_state.get("avg_fill_price")

        if ex_state == "FILLED" and order.state != OrderState.FILLED.value:
            order.filled_qty = ex_filled
            order.avg_fill_price = ex_avg_price
            order.transition(OrderState.FILLED.value, "reconciled_filled")
            actions.append("MARKED_FILLED")
        elif ex_state == "CANCELLED" and order.state != OrderState.CANCELLED.value:
            order.transition(OrderState.CANCELLED.value, "reconciled_cancelled")
            actions.append("MARKED_CANCELLED")
        elif ex_state in ("NEW", "PARTIALLY_FILLED") and ex_filled > order.filled_qty:
            order.record_partial_fill(ex_filled - order.filled_qty, ex_avg_price or order.price or 0, 0)
            actions.append("UPDATED_FILL")
        elif ex_state == "REJECTED" and order.state not in (OrderState.REJECTED.value, OrderState.FILLED.value, OrderState.CANCELLED.value):
            order.mark_rejected("reconciled_rejected")
            actions.append("MARKED_REJECTED")

        matched = order.state == ex_state or (ex_state in ("NEW", "PARTIALLY_FILLED") and order.state in (OrderState.ACKNOWLEDGED.value, OrderState.PARTIALLY_FILLED.value))
        self._reconciliation_required = False
        return {"matched": matched, "actions": actions, "local_state": order.state, "exchange_state": ex_state}

    def get_order(self, order_id: str) -> Optional[Order]:
        return self._orders.get(order_id)

    def get_order_by_client_id(self, client_order_id: str) -> Optional[Order]:
        oid = self._client_order_index.get(client_order_id)
        return self._orders.get(oid) if oid else None

    def get_all_orders(self) -> list[Order]:
        return list(self._orders.values())

    def get_orders_by_state(self, state: str) -> list[Order]:
        return [o for o in self._orders.values() if o.state == state]

    def get_orders_by_symbol(self, symbol: str) -> list[Order]:
        return [o for o in self._orders.values() if o.symbol == symbol.upper()]

    def get_pending_orders(self) -> list[Order]:
        return [o for o in self._orders.values() if o.state in (
            OrderState.SUBMITTED.value, OrderState.ACKNOWLEDGED.value,
            OrderState.PARTIALLY_FILLED.value, OrderState.CANCEL_PENDING.value,
            OrderState.AWAITING_APPROVAL.value,
        )]

    def get_duplicate_count(self) -> int:
        return self._duplicate_count

    def is_reconciliation_required(self) -> bool:
        return self._reconciliation_required

    def clear_reconciliation_flag(self) -> None:
        self._reconciliation_required = False

    def cancel_and_replace(self, order: Order, new_price: Optional[float] = None,
                           new_qty: Optional[float] = None) -> Optional[Order]:
        """Cancel an existing order and create a replacement.

        Returns the new order if successful, None if cancel failed.
        """
        if order.state in (OrderState.FILLED.value, OrderState.CANCELLED.value, OrderState.REJECTED.value):
            return None

        # Request cancel
        if not self.request_cancel(order):
            return None

        # Mark cancelled (simulated exchange confirmation)
        self.mark_cancelled(order)

        # Create replacement
        new_order = self.create_order(
            exchange=order.exchange,
            symbol=order.symbol,
            side=order.side,
            order_type=order.order_type,
            qty=new_qty if new_qty is not None else order.qty,
            price=new_price if new_price is not None else order.price,
            stop_price=order.stop_price,
            metadata={"replaced_order_id": order.order_id},
        )
        return new_order

    def get_stats(self) -> dict:
        states = {}
        for o in self._orders.values():
            states[o.state] = states.get(o.state, 0) + 1
        return {
            "total_orders": len(self._orders),
            "by_state": states,
            "duplicate_count": self._duplicate_count,
            "reconciliation_required": self._reconciliation_required,
            "pending_count": len(self.get_pending_orders()),
            "live_authorized": LIVE_AUTHORIZED,
        }
