"""Exchange registry for Phase 11 market intelligence.

Wraps and extends the existing MarketDataSourceRegistry from __init__.py
with exchange-level operations, connectivity status, and adapter patterns.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from . import ExchangeName, MarketDataSource, MarketDataSourceRegistry, ProviderStatus, DEFAULT_MARKET_REGISTRY


class ExchangeConnectivityStatus(str, Enum):
    """Connectivity status for an exchange."""
    NOT_CONNECTED = "NOT_CONNECTED"
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    ERROR = "ERROR"


@dataclass
class ExchangeAdapter:
    """Adapter descriptor for an exchange."""
    exchange: ExchangeName
    name: str = ""
    base_url: str = ""
    ws_url: str = ""
    api_version: str = ""
    connectivity_status: ExchangeConnectivityStatus = ExchangeConnectivityStatus.NOT_CONNECTED
    last_connected_ms: Optional[int] = None
    last_disconnected_ms: Optional[int] = None
    error_count: int = 0
    supports_historical: bool = True
    supports_realtime: bool = True
    max_history_days: Optional[int] = None
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "exchange": self.exchange.value,
            "name": self.name,
            "base_url": self.base_url,
            "ws_url": self.ws_url,
            "api_version": self.api_version,
            "connectivity_status": self.connectivity_status.value,
            "last_connected_ms": self.last_connected_ms,
            "last_disconnected_ms": self.last_disconnected_ms,
            "error_count": self.error_count,
            "supports_historical": self.supports_historical,
            "supports_realtime": self.supports_realtime,
            "max_history_days": self.max_history_days,
            "notes": self.notes,
        }

    def record_connected(self) -> None:
        self.connectivity_status = ExchangeConnectivityStatus.CONNECTED
        self.last_connected_ms = int(time.time() * 1000)
        self.error_count = 0

    def record_disconnected(self, reason: str = "") -> None:
        self.connectivity_status = ExchangeConnectivityStatus.DISCONNECTED
        self.last_disconnected_ms = int(time.time() * 1000)
        self.error_count += 1
        if reason:
            self.notes = f"Disconnected: {reason}"

    def record_error(self, error: str = "") -> None:
        self.error_count += 1
        if self.error_count >= 5:
            self.connectivity_status = ExchangeConnectivityStatus.ERROR
        if error:
            self.notes = f"Error: {error}"


class ExchangeRegistry:
    """Registry for exchanges and their adapters."""

    def __init__(self, base_registry: MarketDataSourceRegistry = None):
        self._base = base_registry or DEFAULT_MARKET_REGISTRY
        self._adapters: Dict[ExchangeName, ExchangeAdapter] = {}
        self._initialize_adapters()

    def _initialize_adapters(self) -> None:
        """Initialize adapters from base registry sources."""
        for source in self._base.get_all_sources():
            if source.exchange not in self._adapters:
                self._adapters[source.exchange] = ExchangeAdapter(
                    exchange=source.exchange,
                    name=source.name,
                    base_url=source.base_url,
                    ws_url=source.ws_url,
                    api_version=source.api_version,
                    supports_historical=source.supports_historical,
                    supports_realtime=source.supports_realtime,
                    max_history_days=source.max_history_days,
                )

    def get_adapter(self, exchange: ExchangeName) -> Optional[ExchangeAdapter]:
        return self._adapters.get(exchange)

    def get_all_adapters(self) -> List[ExchangeAdapter]:
        return list(self._adapters.values())

    def get_connected_exchanges(self) -> List[ExchangeAdapter]:
        return [a for a in self._adapters.values()
                if a.connectivity_status == ExchangeConnectivityStatus.CONNECTED]

    def get_available_exchanges(self) -> List[ExchangeName]:
        """Return exchanges that are registered and available."""
        return list(self._adapters.keys())

    def register_adapter(self, adapter: ExchangeAdapter) -> None:
        self._adapters[adapter.exchange] = adapter

    def mark_connected(self, exchange: ExchangeName) -> bool:
        adapter = self._adapters.get(exchange)
        if adapter:
            adapter.record_connected()
            return True
        return False

    def mark_disconnected(self, exchange: ExchangeName, reason: str = "") -> bool:
        adapter = self._adapters.get(exchange)
        if adapter:
            adapter.record_disconnected(reason)
            return True
        return False

    def get_summary(self) -> Dict[str, Any]:
        total = len(self._adapters)
        connected = len(self.get_connected_exchanges())
        return {
            "total_exchanges": total,
            "connected_exchanges": connected,
            "disconnected_exchanges": total - connected,
            "exchanges": [a.to_dict() for a in self._adapters.values()],
        }


# Future exchange adapters (placeholder descriptors - not connected)
FUTURE_EXCHANGE_ADAPTERS = {
    ExchangeName.BYBIT: "Bybit V5 API - adapter planned",
    ExchangeName.OKX: "OKX V5 API - adapter planned",
    ExchangeName.HYPERLIQUID: "Hyperliquid API - adapter planned",
    ExchangeName.DERIBIT: "Deribit API v2 - adapter planned",
}

DEFAULT_EXCHANGE_REGISTRY = ExchangeRegistry()
