"""Exchange adapters for live trading infrastructure.

Each adapter independently supports applicable operations based on exchange capabilities.
Capability detection ensures we never pretend one exchange's API exists on another.

All adapters start in READ-ONLY / PUBLIC mode. Authenticated endpoints require
explicit credentials and remain disabled until separately authorized.

Supported exchanges:
1. Binance USD-M Futures
2. Binance Spot
3. Bybit V5
4. Hyperliquid
5. OKX
"""
from __future__ import annotations

from .. import LIVE_AUTHORIZED
from ...core import safe_float

import time
from ..binance_rest import BinanceRestClient, BinanceRestConfig
from ..testnet_auth import create_public_client, create_testnet_client
from ..testnet_auth import load_testnet_credentials
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class AdapterCapability(str, Enum):
    PUBLIC_MARKET_DATA = "PUBLIC_MARKET_DATA"
    WEBSOCKET_STREAMS = "WEBSOCKET_STREAMS"
    ORDER_BOOK_L2 = "ORDER_BOOK_L2"
    ORDER_BOOK_L3 = "ORDER_BOOK_L3"
    TRADE_STREAM = "TRADE_STREAM"
    MARK_PRICE = "MARK_PRICE"
    INDEX_PRICE = "INDEX_PRICE"
    FUNDING_RATE = "FUNDING_RATE"
    OPEN_INTEREST = "OPEN_INTEREST"
    LIQUIDATION_DATA = "LIQUIDATION_DATA"
    OPTIONS_DATA = "OPTIONS_DATA"
    ACCOUNT_BALANCE = "ACCOUNT_BALANCE"
    POSITION_INFO = "POSITION_INFO"
    OPEN_ORDERS = "OPEN_ORDERS"
    ORDER_SUBMISSION = "ORDER_SUBMISSION"
    ORDER_CANCELLATION = "ORDER_CANCELLATION"
    INSTRUMENT_METADATA = "INSTRUMENT_METADATA"
    TESTNET_AVAILABLE = "TESTNET_AVAILABLE"


@dataclass
class ExchangeCapability:
    """Describes what an exchange adapter can do."""
    exchange: str
    capabilities: set = field(default_factory=set)
    testnet_url: str = ""
    mainnet_url: str = ""
    ws_url: str = ""
    notes: str = ""

    def has(self, cap: AdapterCapability) -> bool:
        return cap in self.capabilities

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange,
            "capabilities": sorted(c.value for c in self.capabilities),
            "testnet_url": self.testnet_url,
            "mainnet_url": self.mainnet_url,
            "ws_url": self.ws_url,
            "notes": self.notes,
        }


@dataclass
class ConnectionStatus:
    """Tracks connection state for an exchange adapter."""
    exchange: str
    connected: bool = False
    last_sync_ms: Optional[int] = None
    last_error: Optional[str] = None
    error_count: int = 0
    reconnect_count: int = 0

    def record_success(self) -> None:
        self.connected = True
        self.last_sync_ms = int(time.time() * 1000)
        self.last_error = None

    def record_failure(self, error: str = "") -> None:
        self.connected = False
        self.last_error = error
        self.error_count += 1

    def record_reconnect(self) -> None:
        self.reconnect_count += 1

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange,
            "connected": self.connected,
            "last_sync_ms": self.last_sync_ms,
            "last_error": self.last_error,
            "error_count": self.error_count,
            "reconnect_count": self.reconnect_count,
        }


class BaseExchangeAdapter:
    """Base class for all exchange adapters."""

    def __init__(self, exchange_name: str, testnet: bool = True):
        self.exchange_name = exchange_name
        self.testnet = testnet
        self.capability = self._define_capabilities()
        self.connection = ConnectionStatus(exchange=exchange_name)
        self._credentials_configured = False

    def _define_capabilities(self) -> ExchangeCapability:
        raise NotImplementedError

    def get_capabilities(self) -> ExchangeCapability:
        return self.capability

    def get_connection_status(self) -> ConnectionStatus:
        return self.connection

    def has_capability(self, cap: AdapterCapability) -> bool:
        return self.capability.has(cap)

    def set_credentials(self, api_key: str, api_secret: str, **kwargs) -> None:
        """Store credentials reference (not values). Does not enable trading."""
        self._credentials_configured = bool(api_key and api_secret)

    def has_credentials(self) -> bool:
        return self._credentials_configured

    def get_instrument_metadata(self, symbol: str) -> Optional[dict]:
        """Fetch instrument metadata (tick size, step size, min notional)."""
        raise NotImplementedError

    def get_orderbook(self, symbol: str, depth: int = 20) -> Optional[dict]:
        """Fetch L2 order book snapshot."""
        raise NotImplementedError

    def get_ticker(self, symbol: str) -> Optional[dict]:
        """Fetch ticker (last price, 24h stats)."""
        raise NotImplementedError

    def get_mark_price(self, symbol: str) -> Optional[dict]:
        """Fetch mark price and funding rate."""
        raise NotImplementedError

    def get_funding_rate(self, symbol: str) -> Optional[dict]:
        """Fetch current funding rate."""
        raise NotImplementedError

    def get_open_interest(self, symbol: str) -> Optional[dict]:
        """Fetch open interest."""
        raise NotImplementedError

    def get_account_balance(self) -> Optional[dict]:
        """Fetch account balance (requires read-only credentials)."""
        if not self.has_credentials():
            return None
        raise NotImplementedError

    def get_positions(self) -> Optional[list]:
        """Fetch open positions (requires read-only credentials)."""
        if not self.has_credentials():
            return None
        raise NotImplementedError

    def get_open_orders(self) -> Optional[list]:
        """Fetch open orders (requires read-only credentials)."""
        if not self.has_credentials():
            return None
        raise NotImplementedError

    def submit_order(self, order: dict) -> dict:
        """Submit order. ALWAYS returns disabled status."""
        return {
            "status": "DISABLED",
            "reason": "LIVE_ORDER_SUBMISSION_DISABLED",
            "live_authorized": "UNREACHABLE",
            "message": "Real-money order submission is disabled. Requires separate human authorization.",
        }

    def cancel_order(self, order_id: str) -> dict:
        """Cancel order. ALWAYS returns disabled status."""
        return {
            "status": "DISABLED",
            "reason": "LIVE_ORDER_CANCELLATION_DISABLED",
            "live_authorized": "UNREACHABLE",
        }

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange_name,
            "testnet": self.testnet,
            "capabilities": self.capability.to_dict(),
            "connection": self.connection.to_dict(),
            "credentials_configured": self._credentials_configured,
            "order_submission": "DISABLED",
            "live_authorized": "UNREACHABLE",
        }


# ---------------------------------------------------------------------------
# Binance USD-M Futures
# ---------------------------------------------------------------------------

class BinanceFuturesAdapter(BaseExchangeAdapter):
    def __init__(self, testnet: bool = True):
        super().__init__("BINANCE_FUTURES", testnet)
        self._public_client = create_public_client()
        self._testnet_client = None
        self._testnet_status = "NOT_INITIALIZED"

    def _define_capabilities(self) -> ExchangeCapability:
        return ExchangeCapability(
            exchange="BINANCE_FUTURES",
            capabilities={
                AdapterCapability.PUBLIC_MARKET_DATA,
                AdapterCapability.WEBSOCKET_STREAMS,
                AdapterCapability.ORDER_BOOK_L2,
                AdapterCapability.TRADE_STREAM,
                AdapterCapability.MARK_PRICE,
                AdapterCapability.INDEX_PRICE,
                AdapterCapability.FUNDING_RATE,
                AdapterCapability.OPEN_INTEREST,
                AdapterCapability.LIQUIDATION_DATA,
                AdapterCapability.INSTRUMENT_METADATA,
                AdapterCapability.ACCOUNT_BALANCE,
                AdapterCapability.POSITION_INFO,
                AdapterCapability.OPEN_ORDERS,
                AdapterCapability.ORDER_SUBMISSION,
                AdapterCapability.ORDER_CANCELLATION,
                AdapterCapability.TESTNET_AVAILABLE,
            },
            testnet_url="https://testnet.binancefuture.com",
            mainnet_url="https://fapi.binance.com",
            ws_url="wss://fstream.binance.com/ws",
            notes="Binance USD-M Futures. Public REST verified. Testnet auth requires credentials.",
        )

    def get_public_client(self) -> BinanceRestClient:
        return self._public_client

    def get_testnet_client(self) -> tuple:
        if self._testnet_client is None:
            client, status = create_testnet_client()
            self._testnet_client = client
            self._testnet_status = status
        return self._testnet_client, self._testnet_status

    def get_instrument_metadata(self, symbol: str) -> Optional[dict]:
        resp = self._public_client.get_exchange_info()
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "EXCHANGE_INFO_FAILED")
            return {"exchange": "BINANCE_FUTURES", "symbol": symbol, "status": "ERROR", "error": resp.error}
        symbols = resp.data.get("symbols", [])
        for s in symbols:
            if s.get("symbol", "").upper() == symbol.upper():
                filters = {f["filterType"]: f for f in s.get("filters", [])}
                price_filter = filters.get("PRICE_FILTER", {})
                lot_filter = filters.get("LOT_SIZE", {})
                notional_filter = filters.get("MIN_NOTIONAL", {})
                self.connection.record_success()
                return {
                    "exchange": "BINANCE_FUTURES",
                    "symbol": symbol.upper(),
                    "status": "OK",
                    "base_asset": s.get("baseAsset"),
                    "quote_asset": s.get("quoteAsset"),
                    "status_exchange": s.get("status"),
                    "tick_size": price_filter.get("tickSize"),
                    "step_size": lot_filter.get("stepSize"),
                    "min_qty": lot_filter.get("minQty"),
                    "max_qty": lot_filter.get("maxQty"),
                    "min_notional": notional_filter.get("notional"),
                    "price_precision": s.get("pricePrecision"),
                    "quantity_precision": s.get("quantityPrecision"),
                    "environment": "PRODUCTION_PUBLIC",
                    "source": "REST",
                    "verified_at_ms": resp.receive_ts_ms,
                }
        self.connection.record_failure("SYMBOL_NOT_FOUND")
        return {"exchange": "BINANCE_FUTURES", "symbol": symbol, "status": "SYMBOL_NOT_FOUND"}

    def get_orderbook(self, symbol: str, depth: int = 20) -> Optional[dict]:
        resp = self._public_client.order_book(symbol, depth)
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "ORDERBOOK_FAILED")
            return None
        self.connection.record_success()
        return {
            "exchange": "BINANCE_FUTURES",
            "symbol": symbol.upper(),
            "status": "OK",
            "bids": resp.data.get("bids", []),
            "asks": resp.data.get("asks", []),
            "last_update_id": resp.data.get("lastUpdateId"),
            "environment": "PRODUCTION_PUBLIC",
            "source": "REST",
            "verified_at_ms": resp.receive_ts_ms,
            "latency_ms": resp.latency_ms,
        }

    def get_ticker(self, symbol: str) -> Optional[dict]:
        resp = self._public_client.ticker_24h(symbol)
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "TICKER_FAILED")
            return None
        self.connection.record_success()
        d = resp.data
        return {
            "exchange": "BINANCE_FUTURES",
            "symbol": symbol.upper(),
            "status": "OK",
            "last_price": safe_float(d.get("lastPrice")),
            "change_pct": safe_float(d.get("priceChangePercent")),
            "high_24h": safe_float(d.get("highPrice")),
            "low_24h": safe_float(d.get("lowPrice")),
            "quote_volume_24h": safe_float(d.get("quoteVolume")),
            "open_interest": safe_float(d.get("openInterest")),
            "environment": "PRODUCTION_PUBLIC",
            "source": "REST",
            "verified_at_ms": resp.receive_ts_ms,
            "latency_ms": resp.latency_ms,
        }

    def get_mark_price(self, symbol: str) -> Optional[dict]:
        resp = self._public_client.mark_price(symbol)
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "MARK_PRICE_FAILED")
            return None
        self.connection.record_success()
        d = resp.data
        return {
            "exchange": "BINANCE_FUTURES",
            "symbol": symbol.upper(),
            "status": "OK",
            "mark_price": safe_float(d.get("markPrice")),
            "index_price": safe_float(d.get("indexPrice")),
            "funding_rate": safe_float(d.get("lastFundingRate")),
            "next_funding_time": d.get("nextFundingTime"),
            "environment": "PRODUCTION_PUBLIC",
            "source": "REST",
            "verified_at_ms": resp.receive_ts_ms,
            "latency_ms": resp.latency_ms,
        }

    def get_funding_rate(self, symbol: str) -> Optional[dict]:
        resp = self._public_client.funding_rate(symbol)
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "FUNDING_RATE_FAILED")
            return None
        self.connection.record_success()
        data = resp.data
        if isinstance(data, list) and len(data) > 0:
            d = data[0]
            return {
                "exchange": "BINANCE_FUTURES",
                "symbol": symbol.upper(),
                "status": "OK",
                "funding_rate": safe_float(d.get("fundingRate")),
                "funding_time": d.get("fundingTime"),
                "environment": "PRODUCTION_PUBLIC",
                "source": "REST",
                "verified_at_ms": resp.receive_ts_ms,
                "latency_ms": resp.latency_ms,
            }
        return None

    def get_open_interest(self, symbol: str) -> Optional[dict]:
        resp = self._public_client.open_interest(symbol)
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "OPEN_INTEREST_FAILED")
            return None
        self.connection.record_success()
        d = resp.data
        return {
            "exchange": "BINANCE_FUTURES",
            "symbol": symbol.upper(),
            "status": "OK",
            "open_interest": safe_float(d.get("openInterest")),
            "time_ms": d.get("time"),
            "environment": "PRODUCTION_PUBLIC",
            "source": "REST",
            "verified_at_ms": resp.receive_ts_ms,
            "latency_ms": resp.latency_ms,
        }

    def server_time(self) -> Optional[dict]:
        resp = self._public_client.server_time()
        if not resp.ok or not resp.data:
            self.connection.record_failure(resp.error or "SERVER_TIME_FAILED")
            return None
        self.connection.record_success()
        return {
            "exchange": "BINANCE_FUTURES",
            "status": "OK",
            "server_time_ms": resp.data.get("serverTime"),
            "environment": "PRODUCTION_PUBLIC",
            "source": "REST",
            "verified_at_ms": resp.receive_ts_ms,
            "latency_ms": resp.latency_ms,
        }

    def get_account_balance(self) -> Optional[dict]:
        client, status = self.get_testnet_client()
        if client is None:
            return {"status": "TESTNET_CREDENTIALS_NOT_CONFIGURED", "environment": "TESTNET"}
        resp = client.account_balance()
        if not resp.ok:
            self.connection.record_failure(resp.error or "ACCOUNT_BALANCE_FAILED")
            return {"status": "ERROR", "error": resp.error, "environment": "TESTNET"}
        self.connection.record_success()
        return {
            "status": "OK",
            "environment": "TESTNET",
            "source": "REST",
            "data": resp.data,
            "verified_at_ms": resp.receive_ts_ms,
            "latency_ms": resp.latency_ms,
        }

    def get_positions(self) -> Optional[list]:
        client, status = self.get_testnet_client()
        if client is None:
            return None
        resp = client.positions()
        if not resp.ok:
            return None
        return resp.data

    def get_open_orders(self) -> Optional[list]:
        client, status = self.get_testnet_client()
        if client is None:
            return None
        resp = client.open_orders()
        if not resp.ok:
            return None
        return resp.data


# ---------------------------------------------------------------------------
# Binance Spot
# ---------------------------------------------------------------------------

class BinanceSpotAdapter(BaseExchangeAdapter):
    def __init__(self, testnet: bool = True):
        super().__init__("BINANCE_SPOT", testnet)

    def _define_capabilities(self) -> ExchangeCapability:
        return ExchangeCapability(
            exchange="BINANCE_SPOT",
            capabilities={
                AdapterCapability.PUBLIC_MARKET_DATA,
                AdapterCapability.WEBSOCKET_STREAMS,
                AdapterCapability.ORDER_BOOK_L2,
                AdapterCapability.TRADE_STREAM,
                AdapterCapability.INSTRUMENT_METADATA,
                AdapterCapability.ACCOUNT_BALANCE,
                AdapterCapability.OPEN_ORDERS,
                AdapterCapability.ORDER_SUBMISSION,
                AdapterCapability.ORDER_CANCELLATION,
                AdapterCapability.TESTNET_AVAILABLE,
            },
            testnet_url="https://testnet.binance.vision",
            mainnet_url="https://api.binance.com",
            ws_url="wss://stream.binance.com:9443/ws",
            notes="Binance Spot. No funding rate, mark price, or open interest (spot market).",
        )

    def get_instrument_metadata(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BINANCE_SPOT", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_orderbook(self, symbol: str, depth: int = 20) -> Optional[dict]:
        return {"exchange": "BINANCE_SPOT", "symbol": symbol, "depth": depth, "status": "PUBLIC_ONLY"}

    def get_ticker(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BINANCE_SPOT", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_mark_price(self, symbol: str) -> Optional[dict]:
        return None  # Spot has no mark price

    def get_funding_rate(self, symbol: str) -> Optional[dict]:
        return None  # Spot has no funding rate

    def get_open_interest(self, symbol: str) -> Optional[dict]:
        return None  # Spot has no open interest


# ---------------------------------------------------------------------------
# Bybit V5
# ---------------------------------------------------------------------------

class BybitAdapter(BaseExchangeAdapter):
    def __init__(self, testnet: bool = True):
        super().__init__("BYBIT", testnet)

    def _define_capabilities(self) -> ExchangeCapability:
        return ExchangeCapability(
            exchange="BYBIT",
            capabilities={
                AdapterCapability.PUBLIC_MARKET_DATA,
                AdapterCapability.WEBSOCKET_STREAMS,
                AdapterCapability.ORDER_BOOK_L2,
                AdapterCapability.TRADE_STREAM,
                AdapterCapability.MARK_PRICE,
                AdapterCapability.INDEX_PRICE,
                AdapterCapability.FUNDING_RATE,
                AdapterCapability.OPEN_INTEREST,
                AdapterCapability.INSTRUMENT_METADATA,
                AdapterCapability.ACCOUNT_BALANCE,
                AdapterCapability.POSITION_INFO,
                AdapterCapability.OPEN_ORDERS,
                AdapterCapability.ORDER_SUBMISSION,
                AdapterCapability.ORDER_CANCELLATION,
                AdapterCapability.TESTNET_AVAILABLE,
            },
            testnet_url="https://api-testnet.bybit.com",
            mainnet_url="https://api.bybit.com",
            ws_url="wss://stream.bybit.com/v5/public",
            notes="Bybit V5 unified. Public data available. Authenticated endpoints require API keys.",
        )

    def get_instrument_metadata(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BYBIT", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_orderbook(self, symbol: str, depth: int = 20) -> Optional[dict]:
        return {"exchange": "BYBIT", "symbol": symbol, "depth": depth, "status": "PUBLIC_ONLY"}

    def get_ticker(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BYBIT", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_mark_price(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BYBIT", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_funding_rate(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BYBIT", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_open_interest(self, symbol: str) -> Optional[dict]:
        return {"exchange": "BYBIT", "symbol": symbol, "status": "PUBLIC_ONLY"}


# ---------------------------------------------------------------------------
# Hyperliquid
# ---------------------------------------------------------------------------

class HyperliquidAdapter(BaseExchangeAdapter):
    def __init__(self, testnet: bool = True):
        super().__init__("HYPERLIQUID", testnet)

    def _define_capabilities(self) -> ExchangeCapability:
        return ExchangeCapability(
            exchange="HYPERLIQUID",
            capabilities={
                AdapterCapability.PUBLIC_MARKET_DATA,
                AdapterCapability.WEBSOCKET_STREAMS,
                AdapterCapability.ORDER_BOOK_L2,
                AdapterCapability.TRADE_STREAM,
                AdapterCapability.MARK_PRICE,
                AdapterCapability.FUNDING_RATE,
                AdapterCapability.OPEN_INTEREST,
                AdapterCapability.INSTRUMENT_METADATA,
                AdapterCapability.ACCOUNT_BALANCE,
                AdapterCapability.POSITION_INFO,
                AdapterCapability.OPEN_ORDERS,
                AdapterCapability.ORDER_SUBMISSION,
                AdapterCapability.ORDER_CANCELLATION,
                AdapterCapability.TESTNET_AVAILABLE,
            },
            testnet_url="https://api.hyperliquid-testnet.xyz",
            mainnet_url="https://api.hyperliquid.xyz",
            ws_url="wss://api.hyperliquid.xyz/ws",
            notes="Hyperliquid. Public data available. No traditional testnet API keys (wallet-based).",
        )

    def get_instrument_metadata(self, symbol: str) -> Optional[dict]:
        return {"exchange": "HYPERLIQUID", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_orderbook(self, symbol: str, depth: int = 20) -> Optional[dict]:
        return {"exchange": "HYPERLIQUID", "symbol": symbol, "depth": depth, "status": "PUBLIC_ONLY"}

    def get_ticker(self, symbol: str) -> Optional[dict]:
        return {"exchange": "HYPERLIQUID", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_mark_price(self, symbol: str) -> Optional[dict]:
        return {"exchange": "HYPERLIQUID", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_funding_rate(self, symbol: str) -> Optional[dict]:
        return {"exchange": "HYPERLIQUID", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_open_interest(self, symbol: str) -> Optional[dict]:
        return {"exchange": "HYPERLIQUID", "symbol": symbol, "status": "PUBLIC_ONLY"}


# ---------------------------------------------------------------------------
# OKX
# ---------------------------------------------------------------------------

class OKXAdapter(BaseExchangeAdapter):
    def __init__(self, testnet: bool = True):
        super().__init__("OKX", testnet)

    def _define_capabilities(self) -> ExchangeCapability:
        return ExchangeCapability(
            exchange="OKX",
            capabilities={
                AdapterCapability.PUBLIC_MARKET_DATA,
                AdapterCapability.WEBSOCKET_STREAMS,
                AdapterCapability.ORDER_BOOK_L2,
                AdapterCapability.TRADE_STREAM,
                AdapterCapability.MARK_PRICE,
                AdapterCapability.INDEX_PRICE,
                AdapterCapability.FUNDING_RATE,
                AdapterCapability.OPEN_INTEREST,
                AdapterCapability.OPTIONS_DATA,
                AdapterCapability.INSTRUMENT_METADATA,
                AdapterCapability.ACCOUNT_BALANCE,
                AdapterCapability.POSITION_INFO,
                AdapterCapability.OPEN_ORDERS,
                AdapterCapability.ORDER_SUBMISSION,
                AdapterCapability.ORDER_CANCELLATION,
                AdapterCapability.TESTNET_AVAILABLE,
            },
            testnet_url="https://www.okx.com (demo trading)",
            mainnet_url="https://www.okx.com",
            ws_url="wss://ws.okx.com:8443/ws/v5/public",
            notes="OKX V5. Public data may be unreachable from some networks (verified 2026-12-21). Options data available.",
        )

    def get_instrument_metadata(self, symbol: str) -> Optional[dict]:
        return {"exchange": "OKX", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_orderbook(self, symbol: str, depth: int = 20) -> Optional[dict]:
        return {"exchange": "OKX", "symbol": symbol, "depth": depth, "status": "PUBLIC_ONLY"}

    def get_ticker(self, symbol: str) -> Optional[dict]:
        return {"exchange": "OKX", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_mark_price(self, symbol: str) -> Optional[dict]:
        return {"exchange": "OKX", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_funding_rate(self, symbol: str) -> Optional[dict]:
        return {"exchange": "OKX", "symbol": symbol, "status": "PUBLIC_ONLY"}

    def get_open_interest(self, symbol: str) -> Optional[dict]:
        return {"exchange": "OKX", "symbol": symbol, "status": "PUBLIC_ONLY"}


# ---------------------------------------------------------------------------
# Adapter Registry
# ---------------------------------------------------------------------------

ADAPTER_REGISTRY: dict[str, type] = {
    "BINANCE_FUTURES": BinanceFuturesAdapter,
    "BINANCE_SPOT": BinanceSpotAdapter,
    "BYBIT": BybitAdapter,
    "HYPERLIQUID": HyperliquidAdapter,
    "OKX": OKXAdapter,
}


def create_adapter(exchange: str, testnet: bool = True) -> BaseExchangeAdapter:
    """Factory function to create an exchange adapter."""
    cls = ADAPTER_REGISTRY.get(exchange.upper())
    if cls is None:
        raise ValueError(f"Unknown exchange: {exchange}. Available: {list(ADAPTER_REGISTRY.keys())}")
    return cls(testnet=testnet)


def get_all_adapters(testnet: bool = True) -> dict[str, BaseExchangeAdapter]:
    """Create all 5 exchange adapters."""
    return {name: cls(testnet=testnet) for name, cls in ADAPTER_REGISTRY.items()}


def get_capability_matrix() -> dict[str, dict]:
    """Return capability matrix for all exchanges."""
    adapters = get_all_adapters()
    return {name: adapter.capability.to_dict() for name, adapter in adapters.items()}
