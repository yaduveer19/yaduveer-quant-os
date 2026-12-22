"""Paper portfolio for Phase 11 paper autopilot.

Provides virtual balances, position tracking, PnL accounting,
exposure limits, and drawdown monitoring for paper trading.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from ..paper import PaperBroker


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


@dataclass
class PaperOrder:
    """A paper trading order."""
    order_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16].upper())
    symbol: str = ""
    side: OrderSide = OrderSide.BUY
    order_type: OrderType = OrderType.MARKET
    quantity: float = 0.0
    price: float = 0.0
    filled_quantity: float = 0.0
    filled_price: float = 0.0
    status: OrderStatus = OrderStatus.PENDING
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    filled_ms: int = 0
    fees: float = 0.0
    slippage: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.side.value,
            "order_type": self.order_type.value,
            "quantity": self.quantity,
            "price": self.price,
            "filled_quantity": self.filled_quantity,
            "filled_price": self.filled_price,
            "status": self.status.value,
            "created_ms": self.created_ms,
            "filled_ms": self.filled_ms,
            "fees": self.fees,
            "slippage": self.slippage,
            "metadata": self.metadata,
        }


@dataclass
class PaperPosition:
    """A paper trading position."""
    symbol: str
    quantity: float = 0.0
    avg_cost: float = 0.0
    current_price: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    total_fees: float = 0.0
    open_time_ms: int = 0
    last_update_ms: int = field(default_factory=lambda: int(time.time() * 1000))

    @property
    def market_value(self) -> float:
        return self.quantity * self.current_price

    @property
    def cost_basis(self) -> float:
        return self.quantity * self.avg_cost

    @property
    def total_pnl(self) -> float:
        return self.unrealized_pnl + self.realized_pnl

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "quantity": self.quantity,
            "avg_cost": self.avg_cost,
            "current_price": self.current_price,
            "market_value": self.market_value,
            "cost_basis": self.cost_basis,
            "unrealized_pnl": self.unrealized_pnl,
            "realized_pnl": self.realized_pnl,
            "total_pnl": self.total_pnl,
            "total_fees": self.total_fees,
            "open_time_ms": self.open_time_ms,
            "last_update_ms": self.last_update_ms,
        }


class PaperPortfolio:
    """Paper trading portfolio with virtual balances and PnL tracking."""

    def __init__(self, initial_capital: float = 10000.0,
                 max_position_pct: float = 0.25,
                 max_drawdown_pct: float = 0.20,
                 fee_bps: float = 5.0,
                 slippage_bps: float = 2.0):
        self.initial_capital = initial_capital
        self.max_position_pct = max_position_pct
        self.max_drawdown_pct = max_drawdown_pct
        self.fee_bps = fee_bps
        self.slippage_bps = slippage_bps
        
        self.cash = initial_capital
        self.positions: Dict[str, PaperPosition] = {}
        self.orders: Dict[str, PaperOrder] = {}
        self.order_history: List[PaperOrder] = []
        self.event_ledger: List[Dict[str, Any]] = []
        
        self.peak_value = initial_capital
        self.max_drawdown = 0.0
        self.total_realized_pnl = 0.0
        self.total_fees = 0.0
        self.total_trades = 0
        self.win_count = 0
        self.loss_count = 0

    @property
    def total_value(self) -> float:
        return self.cash + sum(p.market_value for p in self.positions.values())

    @property
    def total_unrealized_pnl(self) -> float:
        return sum(p.unrealized_pnl for p in self.positions.values())

    @property
    def total_pnl(self) -> float:
        return self.total_realized_pnl + self.total_unrealized_pnl - self.total_fees

    @property
    def current_drawdown(self) -> float:
        if self.peak_value <= 0:
            return 0.0
        return (self.peak_value - self.total_value) / self.peak_value

    @property
    def exposure_pct(self) -> float:
        if self.total_value <= 0:
            return 0.0
        invested = sum(p.market_value for p in self.positions.values())
        return invested / self.total_value

    def update_prices(self, prices: Dict[str, float]) -> None:
        """Update current prices and recalculate unrealized PnL."""
        for symbol, price in prices.items():
            if symbol in self.positions:
                pos = self.positions[symbol]
                pos.current_price = price
                pos.unrealized_pnl = (price - pos.avg_cost) * pos.quantity
                pos.last_update_ms = int(time.time() * 1000)
        
        # Update peak and drawdown
        if self.total_value > self.peak_value:
            self.peak_value = self.total_value
        self.max_drawdown = max(self.max_drawdown, self.current_drawdown)

    def submit_order(self, symbol: str, side: OrderSide, quantity: float,
                     order_type: OrderType = OrderType.MARKET,
                     price: float = 0.0) -> PaperOrder:
        """Submit a paper order."""
        order = PaperOrder(
            symbol=symbol,
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
        )
        self.orders[order.order_id] = order
        
        # Simulate immediate fill for market orders
        if order_type == OrderType.MARKET:
            self._fill_market_order(order)
        
        return order

    def _fill_market_order(self, order: PaperOrder) -> None:
        """Simulate filling a market order."""
        # Get current price from positions or assume last price
        current_price = order.price
        if current_price <= 0:
            # Try to get from existing position
            if order.symbol in self.positions:
                current_price = self.positions[order.symbol].current_price
            else:
                # Cannot fill without price
                order.status = OrderStatus.REJECTED
                self._record_event("order_rejected", {"order_id": order.order_id, "reason": "no_price"})
                return
        
        # Apply slippage
        if order.side == OrderSide.BUY:
            fill_price = current_price * (1 + self.slippage_bps / 10000.0)
        else:
            fill_price = current_price * (1 - self.slippage_bps / 10000.0)
        
        # Calculate fees
        notional = order.quantity * fill_price
        fees = notional * (self.fee_bps / 10000.0)
        
        # Check position limits
        if order.side == OrderSide.BUY:
            if not self._check_position_limit(order.symbol, order.quantity, fill_price):
                order.status = OrderStatus.REJECTED
                self._record_event("order_rejected", {"order_id": order.order_id, "reason": "position_limit"})
                return
        
        # Check drawdown limits
        if self.current_drawdown > self.max_drawdown_pct:
            order.status = OrderStatus.REJECTED
            self._record_event("order_rejected", {"order_id": order.order_id, "reason": "drawdown_limit"})
            return
        
        # Execute fill
        order.filled_quantity = order.quantity
        order.filled_price = fill_price
        order.status = OrderStatus.FILLED
        order.filled_ms = int(time.time() * 1000)
        order.fees = fees
        order.slippage = abs(fill_price - current_price)
        
        self.total_fees += fees
        self.total_trades += 1
        
        # Update position
        self._update_position(order)
        
        # Update cash
        if order.side == OrderSide.BUY:
            self.cash -= notional + fees
        else:
            self.cash += notional - fees
        
        # Record event
        self._record_event("order_filled", {
            "order_id": order.order_id,
            "symbol": order.symbol,
            "side": order.side,
            "quantity": order.quantity,
            "fill_price": fill_price,
            "fees": fees,
        })
        
        self.order_history.append(order)

    def _update_position(self, order: PaperOrder) -> None:
        """Update position after a fill."""
        symbol = order.symbol
        if symbol not in self.positions:
            self.positions[symbol] = PaperPosition(
                symbol=symbol,
                open_time_ms=order.filled_ms,
            )
        
        pos = self.positions[symbol]
        
        if order.side == OrderSide.BUY:
            new_qty = pos.quantity + order.filled_quantity
            if new_qty > 0:
                pos.avg_cost = (pos.quantity * pos.avg_cost + order.filled_quantity * order.filled_price) / new_qty
            pos.quantity = new_qty
        else:
            # Selling
            if pos.quantity > 0:
                # Calculate realized PnL
                sold_qty = min(order.filled_quantity, pos.quantity)
                realized = (order.filled_price - pos.avg_cost) * sold_qty
                pos.realized_pnl += realized
                pos.total_fees += order.fees
                pos.quantity -= sold_qty
                
                if realized > 0:
                    self.win_count += 1
                elif realized < 0:
                    self.loss_count += 1
                
                self.total_realized_pnl += realized
            
            if pos.quantity <= 0:
                # Position closed
                if symbol in self.positions:
                    del self.positions[symbol]
        
        pos.last_update_ms = int(time.time() * 1000)

    def _check_position_limit(self, symbol: str, quantity: float, price: float) -> bool:
        """Check if adding this position exceeds limits."""
        current_value = self.positions.get(symbol, PaperPosition(symbol=symbol)).market_value
        new_value = quantity * price
        total_new = current_value + new_value
        max_allowed = self.total_value * self.max_position_pct
        return total_new <= max_allowed

    def _record_event(self, event_type: str, data: Dict[str, Any]) -> None:
        """Record an event in the ledger."""
        self.event_ledger.append({
            "event_type": event_type,
            "timestamp_ms": int(time.time() * 1000),
            "data": data,
        })

    def get_position(self, symbol: str) -> Optional[PaperPosition]:
        return self.positions.get(symbol)

    def get_all_positions(self) -> List[PaperPosition]:
        return list(self.positions.values())

    def get_summary(self) -> Dict[str, Any]:
        """Get portfolio summary."""
        return {
            "initial_capital": self.initial_capital,
            "cash": self.cash,
            "total_value": self.total_value,
            "total_pnl": self.total_pnl,
            "total_realized_pnl": self.total_realized_pnl,
            "total_unrealized_pnl": self.total_unrealized_pnl,
            "total_fees": self.total_fees,
            "total_trades": self.total_trades,
            "win_count": self.win_count,
            "loss_count": self.loss_count,
            "win_rate": self.win_count / max(1, self.total_trades),
            "exposure_pct": self.exposure_pct,
            "current_drawdown": self.current_drawdown,
            "max_drawdown": self.max_drawdown,
            "peak_value": self.peak_value,
            "positions": {s: p.to_dict() for s, p in self.positions.items()},
            "open_orders": len([o for o in self.orders.values() if o.status == OrderStatus.PENDING]),
        }

    def reset(self) -> None:
        """Reset portfolio to initial state."""
        self.cash = self.initial_capital
        self.positions.clear()
        self.orders.clear()
        self.order_history.clear()
        self.event_ledger.clear()
        self.peak_value = self.initial_capital
        self.max_drawdown = 0.0
        self.total_realized_pnl = 0.0
        self.total_fees = 0.0
        self.total_trades = 0
        self.win_count = 0
        self.loss_count = 0
