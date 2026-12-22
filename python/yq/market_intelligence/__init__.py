"""YADUVEER QUANT OS Market Intelligence Package."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

import uuid


class ProviderStatus(str, Enum):
    """Provider authorization status."""
    PUBLIC_FREE = "PUBLIC_FREE"
    PUBLIC_LIMITED = "PUBLIC_LIMITED"
    AUTHENTICATED = "AUTHENTICATED"
    PAID = "PAID"
    NOT_AVAILABLE = "NOT_AVAILABLE"
    NOT_AUTHORIZED = "NOT_AUTHORIZED"


class DataQualityStatus(str, Enum):
    """Data quality status."""
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    MISSING = "MISSING"
    CORRUPTED = "CORRUPTED"
    DISCONNECTED = "DISCONNECTED"


class DataType(str, Enum):
    """Types of market data."""
    TRADE = "TRADE"
    BBO = "BBO"
    L2_ORDERBOOK = "L2_ORDERBOOK"
    L3_ORDERBOOK = "L3_ORDERBOOK"
    MARK_PRICE = "MARK_PRICE"
    INDEX_PRICE = "INDEX_PRICE"
    FUNDING_RATE = "FUNDING_RATE"
    OPEN_INTEREST = "OPEN_INTEREST"
    LIQUIDATION = "LIQUIDATION"
    CANDLE = "CANDLE"
    INSTRUMENT_METADATA = "INSTRUMENT_METADATA"
    OPTIONS_CHAIN = "OPTIONS_CHAIN"
    IMPLIED_VOLATILITY = "IMPLIED_VOLATILITY"
    GREEKS = "GREEKS"
    VOLATILITY_SURFACE = "VOLATILITY_SURFACE"
    BASIS = "BASIS"
    SPREAD = "SPREAD"
    EXCHANGE_STATUS = "EXCHANGE_STATUS"


class VenueType(str, Enum):
    """Types of trading venues."""
    SPOT = "SPOT"
    FUTURES = "FUTURES"
    OPTIONS = "OPTIONS"
    DERIVATIVES = "DERIVATIVES"
    PERPETUAL = "PERPETUAL"


class ExchangeName(str, Enum):
    """Supported exchange names."""
    BINANCE = "BINANCE"
    BYBIT = "BYBIT"
    OKX = "OKX"
    HYPERLIQUID = "HYPERLIQUID"
    DERIBIT = "DERIBIT"
    COINGECKO = "COINGECKO"
    COINMARKETCAP = "COINMARKETCAP"
    DEFILLAMA = "DEFILLAMA"
    GLASSNODE = "GLASSNODE"
    CRYPTOQUANT = "CRYPTOQUANT"
    COINMETRICS = "COINMETRICS"
    KAIKO = "KAIKO"
    AMBERDATA = "AMBERDATA"
    CCXT = "CCXT"
    CUSTOM = "CUSTOM"


@dataclass
class MarketDataSource:
    """A market data source registry entry."""
    source_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16].upper())
    name: str = ""
    exchange: ExchangeName = ExchangeName.CUSTOM
    venue_type: VenueType = VenueType.SPOT
    provider_status: ProviderStatus = ProviderStatus.PUBLIC_FREE
    data_types: List[DataType] = field(default_factory=list)
    base_url: str = ""
    ws_url: str = ""
    api_version: str = ""
    rate_limit_per_min: int = 1200
    auth_required: bool = False
    paid_only: bool = False
    notes: str = ""
    instruments_supported: List[str] = field(default_factory=list)
    max_history_days: Optional[int] = None
    supports_realtime: bool = True
    supports_historical: bool = True
    quality_status: DataQualityStatus = DataQualityStatus.HEALTHY
    last_checked_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    last_success_ms: Optional[int] = None
    last_failure_ms: Optional[int] = None
    error_count: int = 0
    success_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_id": self.source_id,
            "name": self.name,
            "exchange": self.exchange.value,
            "venue_type": self.venue_type.value,
            "provider_status": self.provider_status.value,
            "data_types": [dt.value for dt in self.data_types],
            "base_url": self.base_url,
            "ws_url": self.ws_url,
            "api_version": self.api_version,
            "rate_limit_per_min": self.rate_limit_per_min,
            "auth_required": self.auth_required,
            "paid_only": self.paid_only,
            "notes": self.notes,
            "instruments_supported": self.instruments_supported,
            "max_history_days": self.max_history_days,
            "supports_realtime": self.supports_realtime,
            "supports_historical": self.supports_historical,
            "quality_status": self.quality_status.value,
            "last_checked_ms": self.last_checked_ms,
            "last_success_ms": self.last_success_ms,
            "last_failure_ms": self.last_failure_ms,
            "error_count": self.error_count,
            "success_count": self.success_count,
        }

    def record_success(self) -> None:
        """Record a successful data fetch."""
        self.last_success_ms = int(time.time() * 1000)
        self.success_count += 1
        if self.error_count > 0:
            self.error_count = max(0, self.error_count - 1)

    def record_failure(self, reason: str = "") -> None:
        """Record a data fetch failure."""
        self.last_failure_ms = int(time.time() * 1000)
        self.error_count += 1
        self.notes = f"Failure: {reason}" if reason else self.notes
        if self.error_count >= 5:
            self.quality_status = DataQualityStatus.DEGRADED
        elif self.error_count >= 10:
            self.quality_status = DataQualityStatus.STALE

    def is_healthy(self) -> bool:
        """Check if the data source is healthy."""
        return self.quality_status == DataQualityStatus.HEALTHY

    def get_success_rate(self) -> float:
        """Get the success rate for this data source."""
        total = self.success_count + self.error_count
        if total == 0:
            return 0.0
        return self.success_count / total


@dataclass
class DataQualityReport:
    """Report on data quality for a source."""
    source_id: str
    overall_status: DataQualityStatus
    staleness_ms: Optional[int] = None
    missing_events: int = 0
    duplicate_events: int = 0
    sequence_gaps: int = 0
    timestamp_errors: int = 0
    disconnections: int = 0
    reconnects: int = 0
    schema_changes: int = 0
    last_check_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_id": self.source_id,
            "overall_status": self.overall_status.value,
            "staleness_ms": self.staleness_ms,
            "missing_events": self.missing_events,
            "duplicate_events": self.duplicate_events,
            "sequence_gaps": self.sequence_gaps,
            "timestamp_errors": self.timestamp_errors,
            "disconnections": self.disconnections,
            "reconnects": self.reconnects,
            "schema_changes": self.schema_changes,
            "last_check_ms": self.last_check_ms,
            "details": self.details,
        }

    def needs_attention(self) -> bool:
        """Check if this data quality report requires attention."""
        return self.overall_status in (
            DataQualityStatus.DEGRADED,
            DataQualityStatus.STALE,
            DataQualityStatus.MISSING,
            DataQualityStatus.CORRUPTED,
            DataQualityStatus.DISCONNECTED,
        )


class MarketDataSourceRegistry:
    """Registry for market data sources."""

    def __init__(self):
        self.sources: Dict[str, MarketDataSource] = {}
        self.quality_reports: Dict[str, DataQualityReport] = {}

    def register_source(self, source: MarketDataSource) -> None:
        """Register a new market data source."""
        self.sources[source.source_id] = source

    def get_source(self, source_id: str) -> Optional[MarketDataSource]:
        """Get a market data source by ID."""
        return self.sources.get(source_id)

    def get_sources_by_exchange(self, exchange: ExchangeName) -> List[MarketDataSource]:
        """Get all sources for a specific exchange."""
        return [s for s in self.sources.values() if s.exchange == exchange]

    def get_sources_by_status(self, status: ProviderStatus) -> List[MarketDataSource]:
        """Get all sources with a specific provider status."""
        return [s for s in self.sources.values() if s.provider_status == status]

    def get_healthy_sources(self) -> List[MarketDataSource]:
        """Get all healthy data sources."""
        return [s for s in self.sources.values() if s.is_healthy()]

    def get_degraded_sources(self) -> List[MarketDataSource]:
        """Get all degraded data sources."""
        return [s for s in self.sources.values() if not s.is_healthy()]

    def get_all_sources(self) -> List[MarketDataSource]:
        """Get all registered sources."""
        return list(self.sources.values())

    def classify_source(self, source_id: str, new_status: ProviderStatus) -> None:
        """Classify/reclassify a data source."""
        source = self.sources.get(source_id)
        if source:
            source.provider_status = new_status
            source.auth_required = new_status in (ProviderStatus.AUTHENTICATED, ProviderStatus.PAID)
            source.paid_only = new_status == ProviderStatus.PAID

    def get_registry_summary(self) -> Dict[str, Any]:
        """Get registry summary."""
        total = len(self.sources)

        by_status: Dict[str, int] = {}
        by_exchange: Dict[str, int] = {}
        by_quality: Dict[str, int] = {}

        for source in self.sources.values():
            s = source.provider_status.value
            by_status[s] = by_status.get(s, 0) + 1

            e = source.exchange.value
            by_exchange[e] = by_exchange.get(e, 0) + 1

            q = source.quality_status.value
            by_quality[q] = by_quality.get(q, 0) + 1

        healthy = len(self.get_healthy_sources())
        degraded = len(self.get_degraded_sources())

        return {
            "total_sources": total,
            "by_provider_status": by_status,
            "by_exchange": by_exchange,
            "by_quality": by_quality,
            "healthy": healthy,
            "degraded": degraded,
            "health_rate": round(healthy / max(1, total), 2),
        }

    def create_quality_report(self, source_id: str) -> Optional[DataQualityReport]:
        """Create a data quality report for a source."""
        source = self.sources.get(source_id)
        if not source:
            return None

        report = DataQualityReport(
            source_id=source_id,
            overall_status=source.quality_status,
            details={
                "success_count": source.success_count,
                "error_count": source.error_count,
                "success_rate": source.get_success_rate(),
                "last_checked_ms": source.last_checked_ms,
            },
        )
        self.quality_reports[source_id] = report
        return report

    def get_quality_report(self, source_id: str) -> Optional[DataQualityReport]:
        """Get a data quality report for a source."""
        return self.quality_reports.get(source_id)

    def get_all_quality_reports(self) -> List[DataQualityReport]:
        """Get all quality reports."""
        return list(self.quality_reports.values())

    def get_sources_needing_attention(self) -> List[MarketDataSource]:
        """Get sources that need attention (degraded or worse)."""
        return self.get_degraded_sources()


DEFAULT_MARKET_REGISTRY = MarketDataSourceRegistry()

# Pre-populate with known exchanges (default: PUBLIC_FREE or PUBLIC_LIMITED)
_DEFAULT_SOURCES = [
    MarketDataSource(
        name="Binance Spot",
        exchange=ExchangeName.BINANCE,
        venue_type=VenueType.SPOT,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.TRADE, DataType.BBO, DataType.L2_ORDERBOOK, DataType.CANDLE, DataType.INSTRUMENT_METADATA],
        base_url="https://api.binance.com",
        ws_url="wss://stream.binance.com:9443/ws",
        api_version="v3",
        rate_limit_per_min=1200,
        auth_required=False,
        paid_only=False,
        supports_realtime=True,
        supports_historical=True,
        max_history_days=365,
    ),
    MarketDataSource(
        name="Binance USD-M Futures",
        exchange=ExchangeName.BINANCE,
        venue_type=VenueType.FUTURES,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.TRADE, DataType.BBO, DataType.L2_ORDERBOOK, DataType.CANDLE, DataType.MARK_PRICE, DataType.INDEX_PRICE, DataType.FUNDING_RATE, DataType.OPEN_INTEREST, DataType.LIQUIDATION],
        base_url="https://fapi.binance.com",
        ws_url="wss://fstream.binance.com/ws",
        api_version="v1",
        rate_limit_per_min=1200,
        auth_required=False,
        paid_only=False,
        supports_realtime=True,
        supports_historical=True,
        max_history_days=365,
    ),
    MarketDataSource(
        name="Bybit Spot and Derivatives",
        exchange=ExchangeName.BYBIT,
        venue_type=VenueType.DERIVATIVES,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.TRADE, DataType.BBO, DataType.L2_ORDERBOOK, DataType.CANDLE, DataType.MARK_PRICE, DataType.FUNDING_RATE, DataType.OPEN_INTEREST],
        base_url="https://api.bybit.com",
        ws_url="wss://stream.bybit.com/v5/public",
        api_version="v5",
        rate_limit_per_min=600,
        auth_required=False,
        paid_only=False,
        supports_realtime=True,
        supports_historical=True,
        max_history_days=365,
    ),
    MarketDataSource(
        name="OKX Spot and Derivatives",
        exchange=ExchangeName.OKX,
        venue_type=VenueType.DERIVATIVES,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.TRADE, DataType.BBO, DataType.L2_ORDERBOOK, DataType.CANDLE, DataType.MARK_PRICE, DataType.FUNDING_RATE, DataType.OPEN_INTEREST],
        base_url="https://www.okx.com",
        ws_url="wss://ws.okx.com:8443/ws/v5/public",
        api_version="v5",
        rate_limit_per_min=600,
        auth_required=False,
        paid_only=False,
        supports_realtime=True,
        supports_historical=True,
        max_history_days=365,
    ),
    MarketDataSource(
        name="Hyperliquid",
        exchange=ExchangeName.HYPERLIQUID,
        venue_type=VenueType.PERPETUAL,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.TRADE, DataType.BBO, DataType.L2_ORDERBOOK, DataType.CANDLE, DataType.MARK_PRICE, DataType.FUNDING_RATE, DataType.OPEN_INTEREST],
        base_url="https://api.hyperliquid.xyz",
        ws_url="wss://api.hyperliquid.xyz/ws",
        api_version="v1",
        rate_limit_per_min=100,
        auth_required=False,
        paid_only=False,
        supports_realtime=True,
        supports_historical=True,
        max_history_days=30,
    ),
    MarketDataSource(
        name="Deribit",
        exchange=ExchangeName.DERIBIT,
        venue_type=VenueType.OPTIONS,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.TRADE, DataType.BBO, DataType.L2_ORDERBOOK, DataType.CANDLE, DataType.MARK_PRICE, DataType.INDEX_PRICE, DataType.OPTIONS_CHAIN, DataType.IMPLIED_VOLATILITY, DataType.GREEKS, DataType.VOLATILITY_SURFACE],
        base_url="https://www.deribit.com/api/v2",
        ws_url="wss://www.deribit.com/ws/api/v2",
        api_version="v2",
        rate_limit_per_min=100,
        auth_required=False,
        paid_only=False,
        supports_realtime=True,
        supports_historical=True,
        max_history_days=365,
    ),
    MarketDataSource(
        name="CoinGecko Public API",
        exchange=ExchangeName.COINGECKO,
        venue_type=VenueType.SPOT,
        provider_status=ProviderStatus.PUBLIC_LIMITED,
        data_types=[DataType.CANDLE, DataType.INSTRUMENT_METADATA],
        base_url="https://api.coingecko.com/api/v3",
        ws_url="",
        api_version="v3",
        rate_limit_per_min=30,
        auth_required=False,
        paid_only=False,
        supports_realtime=False,
        supports_historical=True,
        max_history_days=365,
    ),
    MarketDataSource(
        name="CoinMarketCap Public Docs",
        exchange=ExchangeName.COINMARKETCAP,
        venue_type=VenueType.SPOT,
        provider_status=ProviderStatus.PUBLIC_LIMITED,
        data_types=[DataType.CANDLE, DataType.INSTRUMENT_METADATA],
        base_url="https://pro-api.coinmarketcap.com/v1",
        ws_url="",
        api_version="v1",
        rate_limit_per_min=30,
        auth_required=True,
        paid_only=False,
        supports_realtime=False,
        supports_historical=True,
        max_history_days=365,
        notes="Requires API key for full access",
    ),
    MarketDataSource(
        name="DefiLlama",
        exchange=ExchangeName.DEFILLAMA,
        venue_type=VenueType.SPOT,
        provider_status=ProviderStatus.PUBLIC_FREE,
        data_types=[DataType.CANDLE, DataType.INSTRUMENT_METADATA],
        base_url="https://api.llama.fi",
        ws_url="",
        api_version="v1",
        rate_limit_per_min=100,
        auth_required=False,
        paid_only=False,
        supports_realtime=False,
        supports_historical=True,
        max_history_days=365,
    ),
]

for source in _DEFAULT_SOURCES:
    DEFAULT_MARKET_REGISTRY.register_source(source)


MARKET_INTELLIGENCE_VERSION = "market_intelligence_v1"
MARKET_REGISTRY_VERSION = "1.0.0"

# Export key classes for convenience
from .market_data_supervisor import MarketDataSupervisor, SupervisorConfig
from .exchange_registry import ExchangeRegistry, ExchangeAdapter, ExchangeConnectivityStatus
from .instrument_registry import InstrumentRegistry, Instrument, InstrumentStatus, InstrumentType
from .market_data_normalizer import MarketDataNormalizer, NormalizedEvent, NormalizationStatus
from .data_quality_monitor import DataQualityMonitor, QualityCheckResult
from .data_gap_detector import DataGapDetector, Gap
from .data_recovery import DataRecovery, RecoveryCheckpoint
from .market_data_storage import MarketDataStorage, StoragePartition
from .market_data_catalog import MarketDataCatalog, CatalogEntry
from .market_data_replay import MarketDataReplay, ReplayConfig, ReplayState
from .market_data_health import MarketDataHealth, StreamHealth, HealthAlert, HealthAlertLevel
from .market_data_reporter import MarketDataReporter, CollectionReport
from .market_data_scheduler import MarketDataScheduler, ScheduledTask, ScheduleType, TaskStatus
from .historical_data_collector import HistoricalDataCollector, CollectionConfig, CollectionProgress, CollectionStatus
from .websocket_data_collector import WebSocketCollector, WebSocketConfig, WebSocketState

__all__ = [
    "MarketDataSupervisor", "SupervisorConfig",
    "ExchangeRegistry", "ExchangeAdapter", "ExchangeConnectivityStatus",
    "InstrumentRegistry", "Instrument", "InstrumentStatus", "InstrumentType",
    "MarketDataNormalizer", "NormalizedEvent", "NormalizationStatus",
    "DataQualityMonitor", "QualityCheckResult",
    "DataGapDetector", "Gap",
    "DataRecovery", "RecoveryCheckpoint",
    "MarketDataStorage", "StoragePartition",
    "MarketDataCatalog", "CatalogEntry",
    "MarketDataReplay", "ReplayConfig", "ReplayState",
    "MarketDataHealth", "StreamHealth", "HealthAlert", "HealthAlertLevel",
    "MarketDataReporter", "CollectionReport",
    "MarketDataScheduler", "ScheduledTask", "ScheduleType", "TaskStatus",
    "HistoricalDataCollector", "CollectionConfig", "CollectionProgress", "CollectionStatus",
    "WebSocketCollector", "WebSocketConfig", "WebSocketState",
]