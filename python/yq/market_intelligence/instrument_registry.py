"""Instrument registry for Phase 11 market intelligence.

Manages tradable instruments/symbols with validation, metadata, and availability checks.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

from . import ExchangeName


class InstrumentStatus(str, Enum):
    """Status of an instrument."""
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    DELISTED = "DELISTED"
    UNKNOWN = "UNKNOWN"


class InstrumentType(str, Enum):
    """Type of instrument."""
    SPOT = "SPOT"
    PERPETUAL = "PERPETUAL"
    FUTURES = "FUTURES"
    OPTIONS = "OPTIONS"


@dataclass
class Instrument:
    """A tradable instrument."""
    symbol: str
    exchange: ExchangeName = ExchangeName.BINANCE
    instrument_type: InstrumentType = InstrumentType.PERPETUAL
    status: InstrumentStatus = InstrumentStatus.ACTIVE
    base_asset: str = ""
    quote_asset: str = ""
    price_precision: int = 8
    quantity_precision: int = 8
    min_quantity: float = 0.0
    max_quantity: float = 0.0
    tick_size: float = 0.0
    step_size: float = 0.0
    min_notional: float = 0.0
    max_leverage: int = 1
    funding_interval_hours: int = 8
    last_price: Optional[float] = None
    last_updated_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "exchange": self.exchange.value,
            "instrument_type": self.instrument_type.value,
            "status": self.status.value,
            "base_asset": self.base_asset,
            "quote_asset": self.quote_asset,
            "price_precision": self.price_precision,
            "quantity_precision": self.quantity_precision,
            "min_quantity": self.min_quantity,
            "max_quantity": self.max_quantity,
            "tick_size": self.tick_size,
            "step_size": self.step_size,
            "min_notional": self.min_notional,
            "max_leverage": self.max_leverage,
            "funding_interval_hours": self.funding_interval_hours,
            "last_price": self.last_price,
            "last_updated_ms": self.last_updated_ms,
            "metadata": self.metadata,
        }

    def is_tradeable(self) -> bool:
        return self.status == InstrumentStatus.ACTIVE

    def validate_quantity(self, qty: float) -> bool:
        if qty < self.min_quantity:
            return False
        if self.max_quantity > 0 and qty > self.max_quantity:
            return False
        return True

    def validate_price(self, price: float) -> bool:
        if price <= 0:
            return False
        if self.tick_size > 0:
            remainder = price % self.tick_size
            # Use tolerance for floating point comparison
            if remainder > 1e-9 and (self.tick_size - remainder) > 1e-9:
                return False
        return True


# Default instruments for Phase 11
DEFAULT_INSTRUMENTS = [
    Instrument(symbol="BTCUSDT", base_asset="BTC", quote_asset="USDT", instrument_type=InstrumentType.PERPETUAL, max_leverage=125),
    Instrument(symbol="ETHUSDT", base_asset="ETH", quote_asset="USDT", instrument_type=InstrumentType.PERPETUAL, max_leverage=100),
    Instrument(symbol="SOLUSDT", base_asset="SOL", quote_asset="USDT", instrument_type=InstrumentType.PERPETUAL, max_leverage=50),
    Instrument(symbol="BNBUSDT", base_asset="BNB", quote_asset="USDT", instrument_type=InstrumentType.PERPETUAL, max_leverage=50),
    Instrument(symbol="XRPUSDT", base_asset="XRP", quote_asset="USDT", instrument_type=InstrumentType.PERPETUAL, max_leverage=75),
    Instrument(symbol="PAXGUSDT", base_asset="PAXG", quote_asset="USDT", instrument_type=InstrumentType.PERPETUAL, max_leverage=25),
]


class InstrumentRegistry:
    """Registry for instruments."""

    def __init__(self):
        self._instruments: Dict[str, Instrument] = {}
        self._by_exchange: Dict[ExchangeName, Set[str]] = {}
        for inst in DEFAULT_INSTRUMENTS:
            self.register(inst)

    def register(self, instrument: Instrument) -> None:
        self._instruments[instrument.symbol] = instrument
        self._by_exchange.setdefault(instrument.exchange, set()).add(instrument.symbol)

    def get(self, symbol: str) -> Optional[Instrument]:
        return self._instruments.get(symbol)

    def get_all(self) -> List[Instrument]:
        return list(self._instruments.values())

    def get_by_exchange(self, exchange: ExchangeName) -> List[Instrument]:
        symbols = self._by_exchange.get(exchange, set())
        return [self._instruments[s] for s in symbols if s in self._instruments]

    def get_active(self) -> List[Instrument]:
        return [i for i in self._instruments.values() if i.is_tradeable()]

    def validate_symbol(self, symbol: str) -> bool:
        inst = self._instruments.get(symbol)
        return inst is not None and inst.is_tradeable()

    def update_price(self, symbol: str, price: float) -> bool:
        inst = self._instruments.get(symbol)
        if inst:
            inst.last_price = price
            inst.last_updated_ms = int(time.time() * 1000)
            return True
        return False

    def get_summary(self) -> Dict[str, Any]:
        total = len(self._instruments)
        active = len(self.get_active())
        return {
            "total_instruments": total,
            "active_instruments": active,
            "inactive_instruments": total - active,
            "symbols": [i.symbol for i in self._instruments.values()],
        }


DEFAULT_INSTRUMENT_REGISTRY = InstrumentRegistry()
